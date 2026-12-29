import AVFoundation
import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    // a channel's sound is heard even when the phone is set to silent, as a film's is
    try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback)
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    let screen = FlutterMethodChannel(name: "boxdeck/screen", binaryMessenger: engineBridge.applicationRegistrar.messenger())
    screen.setMethodCallHandler { call, result in
      guard call.method == "awake" else { return result(FlutterMethodNotImplemented) }
      // the screen stays on while a channel plays
      UIApplication.shared.isIdleTimerDisabled = call.arguments as? Bool ?? false
      result(nil)
    }
  }
}
