#ifndef RUNNER_FLUTTER_WINDOW_H_
#define RUNNER_FLUTTER_WINDOW_H_

#include <flutter/dart_project.h>
#include <flutter/encodable_value.h>
#include <flutter/flutter_view_controller.h>
#include <flutter/method_channel.h>

#include <memory>

#include "win32_window.h"

// A window that does nothing but host a Flutter view.
class FlutterWindow : public Win32Window {
 public:
  // Creates a new FlutterWindow hosting a Flutter view running |project|.
  explicit FlutterWindow(const flutter::DartProject& project);
  virtual ~FlutterWindow();

 protected:
  // Win32Window:
  bool OnCreate() override;
  void OnDestroy() override;
  LRESULT MessageHandler(HWND window, UINT const message, WPARAM const wparam,
                         LPARAM const lparam) noexcept override;

 private:
  // The project to run.
  flutter::DartProject project_;

  // The Flutter instance hosted by this window.
  std::unique_ptr<flutter::FlutterViewController> flutter_controller_;

  // Keeps the screen on while a channel plays (lib/ui/window.dart).
  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> screen_;

  // Asks the Microsoft Store for a newer version (lib/updates.dart), one
  // question at a time.
  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> store_;
  std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>> asked_;
};

#endif  // RUNNER_FLUTTER_WINDOW_H_
