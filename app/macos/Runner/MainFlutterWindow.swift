import Cocoa
import FlutterMacOS

class MainFlutterWindow: NSWindow {
  /// What keeps the screen on; nil: nothing does.
  private var awake: NSObjectProtocol?

  override func awakeFromNib() {
    let flutterViewController = FlutterViewController()
    self.contentViewController = flutterViewController
    self.setContentSize(NSSize(width: 1440, height: 860))
    self.center()
    self.appearance = NSAppearance(named: .darkAqua)  // the app is always dark, so its bar too

    RegisterGeneratedPlugins(registry: flutterViewController)
    let screen = FlutterMethodChannel(name: "boxdeck/screen", binaryMessenger: flutterViewController.engine.binaryMessenger)
    screen.setMethodCallHandler { [weak self] call, result in
      if call.method == "browse", let page = URL(string: call.arguments as? String ?? "") {
        return result(NSWorkspace.shared.open(page))
      }
      guard call.method == "awake" else { return result(FlutterMethodNotImplemented) }
      self?.keepAwake(call.arguments as? Bool ?? false)
      result(nil)
    }

    super.awakeFromNib()
  }

  /// The screen stays on, and the Mac doesn't go to sleep, while a channel plays.
  private func keepAwake(_ on: Bool) {
    if on, awake == nil {
      awake = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleDisplaySleepDisabled], reason: "A channel is playing")
    } else if !on, let activity = awake {
      ProcessInfo.processInfo.endActivity(activity)
      awake = nil
    }
  }
}
