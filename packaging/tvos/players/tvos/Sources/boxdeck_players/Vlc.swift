import Flutter
import VlcCore

/// VLC (libVLC 3). The library is asked on a thread of its own: it can take long to stop, or never come back.
class Vlc: NSObject, NativePlayer {
  private let textures: FlutterTextureRegistry
  private let tell: Tell
  private let picture = Picture()
  let texture: Int64
  private var core: VlcCore?
  private var timer: Timer?
  private var turn = 0, loud = 1.0, holding = false, first = -1, size = "", over = false, kind: String?

  init(_ textures: FlutterTextureRegistry, _ tell: @escaping Tell) {
    self.textures = textures
    self.tell = tell
    texture = textures.register(picture)
  }

  func open(turn: Int, url: URL, from: Int, volume: Double, processor: [String]) {
    stop()
    self.turn = turn
    loud = volume
    holding = false
    first = -1
    size = ""
    over = false
    kind = nil
    // one for each stream: nothing of the one before can reach it, nor make it wait
    let core = VlcCore { [weak self] buffer in
      guard let self = self else { return }
      self.picture.show(buffer)
      DispatchQueue.main.async { if turn == self.turn { self.textures.textureFrameAvailable(self.texture) } }
    }
    self.core = core
    core.log = { [weak self] line in DispatchQueue.main.async { if turn == self?.turn { self?.tell("log", turn, line) } } }
    core.play(url.absoluteString, from: from, onProcessor: !processor.isEmpty, volume: Int32(volume * 100))
    timer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in self?.tick() }
  }

  private func tick() {
    guard let core = core, !over else { return }
    let now = core.look()
    if now.width > 0 && now.height > 0 {
      let said = "\(now.width)x\(now.height), pixels \(now.pixel)"
      if said != size {
        size = said
        tell("log", turn, "pictures \(said)")
        tell("size", turn, [Double(now.width) * now.pixel, Double(now.height)])
      }
      let name = now.kind ?? "picture"
      if name != kind {
        kind = name
        tell("kind", turn, name)
      }
    }
    if first < 0 && now.time > 0 { first = Int(now.time) }
    // a live channel may begin at any time of its own
    let at = now.length > 0 || first < 0 ? max(0, Int(now.time)) : Int(now.time) - first + 1
    let seen: Any = now.width > 0 ? now.pictures : NSNull()
    tell("at", turn, [at, 0, Int(now.length), seen, now.rate])
    if now.ended {
      over = true
      tell("end", turn, nil)
    }
  }

  func stop() {
    turn = 0
    timer?.invalidate()
    timer = nil
    core?.close()
    core = nil
  }

  func close() {
    stop()
    textures.unregisterTexture(texture)
    picture.show(nil)
  }

  func held(_ on: Bool) { core?.held(on) }

  func volume(_ value: Double) { core?.volume(Int32(value * 100)) }

  func seek(_ ms: Int, done: @escaping () -> Void) {
    guard let core = core else { return done() }
    core.seek(ms) { DispatchQueue.main.async(execute: done) }
  }
}
