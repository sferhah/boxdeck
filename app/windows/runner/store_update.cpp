#include "store_update.h"

#include <windows.applicationmodel.h>
#include <windows.foundation.h>
#include <windows.services.store.h>
#include <wrl/client.h>
#include <wrl/event.h>
#include <wrl/wrappers/corewrappers.h>

#include <cstdint>

using ABI::Windows::Foundation::IAsyncOperation;
using ABI::Windows::Foundation::IAsyncOperationCompletedHandler;
using ABI::Windows::Foundation::Collections::IVectorView;
using Microsoft::WRL::Callback;
using Microsoft::WRL::ComPtr;
using Microsoft::WRL::Wrappers::HStringReference;
namespace store = ABI::Windows::Services::Store;
namespace model = ABI::Windows::ApplicationModel;

using Found = IVectorView<store::StorePackageUpdate*>;

static LPARAM VersionOf(IAsyncOperation<Found*>* operation) {
  ComPtr<Found> found;
  unsigned count = 0;
  if (FAILED(operation->GetResults(&found)) || !found ||
      FAILED(found->get_Size(&count)) || count == 0) {
    return 0;
  }
  ComPtr<store::IStorePackageUpdate> update;
  ComPtr<model::IPackage> package;
  ComPtr<model::IPackageId> id;
  model::PackageVersion version = {};
  if (FAILED(found->GetAt(0, &update)) ||
      FAILED(update->get_Package(&package)) || FAILED(package->get_Id(&id)) ||
      FAILED(id->get_Version(&version))) {
    return 0;
  }
  return static_cast<LPARAM>((static_cast<int64_t>(version.Major) << 32) |
                             (static_cast<int64_t>(version.Minor) << 16) |
                             version.Build);
}

bool AskStoreForUpdate(HWND window, UINT message) {
  ComPtr<store::IStoreContextStatics> statics;
  ComPtr<store::IStoreContext> context;
  ComPtr<IAsyncOperation<Found*>> operation;
  if (FAILED(::RoGetActivationFactory(
          HStringReference(RuntimeClass_Windows_Services_Store_StoreContext)
              .Get(),
          IID_PPV_ARGS(&statics))) ||
      FAILED(statics->GetDefault(&context)) ||
      FAILED(context->GetAppAndOptionalStorePackageUpdatesAsync(&operation))) {
    return false;
  }
  // called on a thread of Windows' own, so only a message goes to the window
  auto done = Callback<IAsyncOperationCompletedHandler<Found*>>(
      [window, message](IAsyncOperation<Found*>* finished,
                        AsyncStatus status) -> HRESULT {
        ::PostMessage(window, message, 0,
                      status == AsyncStatus::Completed ? VersionOf(finished)
                                                       : 0);
        return S_OK;
      });
  return done && SUCCEEDED(operation->put_Completed(done.Get()));
}
