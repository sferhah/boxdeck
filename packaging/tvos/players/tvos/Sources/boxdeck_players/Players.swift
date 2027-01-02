import Flutter
import UIKit

/// What lib/players/native_engine.dart asks for. All of it on the main thread.
protocol NativePlayer: AnyObject {
  var texture: Int64 { get }
  func open(turn: Int, url: URL, from: Int, volume: Double, processor: [String])
  func stop()
  func close()
  func held(_ on: Bool)
  func volume(_ value: Double)
  func seek(_ ms: Int, done: @escaping () -> Void)
}

/// Tells the Dart half something of what plays: what, which turn, the value.
typealias Tell = (String, Int, Any?) -> Void

@objc public class BoxDeckPlayersPlugin: NSObject, FlutterPlugin {
  private static var all: [Players] = []

  public static func register(with registrar: FlutterPluginRegistrar) {
    all = [
      Players(registrar, "av") { Av($0, $1) },
      Players(registrar, "vlc") { Vlc($0, $1) },
    ]
  }
}

/// The players of one kind, by the numbers the Dart half gave them.
private class Players {
  private var open: [Int: NativePlayer] = [:]
  private let channel: FlutterMethodChannel

  init(_ registrar: FlutterPluginRegistrar, _ name: String, make: @escaping (FlutterTextureRegistry, @escaping Tell) -> NativePlayer) {
    channel = FlutterMethodChannel(name: "boxdeck/\(name)", binaryMessenger: registrar.messenger())
    let textures = registrar.textures()
    channel.setMethodCallHandler { [unowned self] call, result in
      guard let args = call.arguments as? [String: Any], let id = args["id"] as? Int else { return result(FlutterMethodNotImplemented) }
      switch call.method {
      case "open":
        guard let turn = args["turn"] as? Int, let text = args["url"] as? String, let url = URL(string: text) else {
          return result(FlutterError(code: "url", message: "no address", details: nil))
        }
        if args["fresh"] as? Bool == true { self.open.removeValue(forKey: id)?.close() }
        let player = self.open[id] ?? make(textures) { [weak self] what, turn, value in
          self?.channel.invokeMethod(what, arguments: [id, turn, value ?? NSNull()])
        }
        self.open[id] = player
        player.open(turn: turn, url: url, from: args["from"] as? Int ?? 0, volume: args["volume"] as? Double ?? 1, processor: args["processor"] as? [String] ?? [])
        return result(player.texture)
      case "stop": self.open[id]?.stop()
      case "close": self.open.removeValue(forKey: id)?.close()
      case "held": self.open[id]?.held(args["on"] as? Bool ?? false)
      case "volume": self.open[id]?.volume(args["volume"] as? Double ?? 1)
      case "seek":
        guard let player = self.open[id] else { break }
        return player.seek(args["ms"] as? Int ?? 0) { result(nil) }
      default: return result(FlutterMethodNotImplemented)
      }
      result(nil)
    }
  }
}

/// The last picture, for Flutter to draw: it asks for it on a thread of its own.
class Picture: NSObject, FlutterTexture {
  private let lock = NSLock()
  private var last: CVPixelBuffer?

  func show(_ buffer: CVPixelBuffer?) {
    lock.lock()
    last = buffer
    lock.unlock()
  }

  func copyPixelBuffer() -> Unmanaged<CVPixelBuffer>? {
    lock.lock()
    defer { lock.unlock() }
    return last.map { Unmanaged.passRetained($0) }
  }
}
