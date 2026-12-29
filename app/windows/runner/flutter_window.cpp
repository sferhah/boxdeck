#include "flutter_window.h"

#include <flutter/standard_method_codec.h>

#include <cstdint>
#include <optional>
#include <string>

#include "flutter/generated_plugin_registrant.h"
#include "store_update.h"

// The Store's answer
static constexpr UINT kStoreAnswer = WM_APP + 0x5D;

FlutterWindow::FlutterWindow(const flutter::DartProject& project)
    : project_(project) {}

FlutterWindow::~FlutterWindow() {}

bool FlutterWindow::OnCreate() {
  if (!Win32Window::OnCreate()) {
    return false;
  }

  RECT frame = GetClientArea();

  // The size here must match the window dimensions to avoid unnecessary surface
  // creation / destruction in the startup path.
  flutter_controller_ = std::make_unique<flutter::FlutterViewController>(
      frame.right - frame.left, frame.bottom - frame.top, project_);
  // Ensure that basic setup of the controller was successful.
  if (!flutter_controller_->engine() || !flutter_controller_->view()) {
    return false;
  }
  RegisterPlugins(flutter_controller_->engine());
  store_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
      flutter_controller_->engine()->messenger(), "boxdeck/store",
      &flutter::StandardMethodCodec::GetInstance());
  store_->SetMethodCallHandler([this](const auto& call, auto result) {
    if (call.method_name() != "update") {
      result->NotImplemented();
    } else if (asked_ || !AskStoreForUpdate(GetHandle(), kStoreAnswer)) {
      result->Success();
    } else {
      asked_ = std::move(result);
    }
  });
  screen_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
      flutter_controller_->engine()->messenger(), "boxdeck/screen",
      &flutter::StandardMethodCodec::GetInstance());
  screen_->SetMethodCallHandler([](const auto& call, auto result) {
    if (call.method_name() != "awake") {
      result->NotImplemented();
      return;
    }
    const auto* on = std::get_if<bool>(call.arguments());
    // Until the next call; Windows forgets it by itself when the app ends
    SetThreadExecutionState(
        on && *on ? ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED
                  : ES_CONTINUOUS);
    result->Success();
  });
  SetChildContent(flutter_controller_->view()->GetNativeWindow());

  flutter_controller_->engine()->SetNextFrameCallback([&]() {
    this->Show();
  });

  // Flutter can complete the first frame before the "show window" callback is
  // registered. The following call ensures a frame is pending to ensure the
  // window is shown. It is a no-op if the first frame hasn't completed yet.
  flutter_controller_->ForceRedraw();

  return true;
}

void FlutterWindow::OnDestroy() {
  asked_ = nullptr;
  store_ = nullptr;
  screen_ = nullptr;
  if (flutter_controller_) {
    flutter_controller_ = nullptr;
  }

  Win32Window::OnDestroy();
}

LRESULT
FlutterWindow::MessageHandler(HWND hwnd, UINT const message,
                              WPARAM const wparam,
                              LPARAM const lparam) noexcept {
  // Give Flutter, including plugins, an opportunity to handle window messages.
  if (flutter_controller_) {
    std::optional<LRESULT> result =
        flutter_controller_->HandleTopLevelWindowProc(hwnd, message, wparam,
                                                      lparam);
    if (result) {
      return *result;
    }
  }

  switch (message) {
    case kStoreAnswer:
      if (asked_) {
        const auto version = static_cast<int64_t>(lparam);
        if (version == 0) {
          asked_->Success();
        } else {
          asked_->Success(flutter::EncodableValue(
              std::to_string(version >> 32) + "." +
              std::to_string((version >> 16) & 0xFFFF) + "." +
              std::to_string(version & 0xFFFF)));
        }
        asked_ = nullptr;
      }
      return 0;
    case WM_FONTCHANGE:
      flutter_controller_->engine()->ReloadSystemFonts();
      break;
  }

  return Win32Window::MessageHandler(hwnd, message, wparam, lparam);
}
