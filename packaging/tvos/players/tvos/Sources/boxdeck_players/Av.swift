import AVFoundation
import Flutter
import UIKit

/// AVPlayer, Apple's own. A live channel reaches it in pieces (lib/cutter.dart).
class Av: NSObject, NativePlayer {
  private let textures: FlutterTextureRegistry
  private let tell: Tell
  private let picture = Picture()
  let texture: Int64
  private let player = AVPlayer()
  private var item: AVPlayerItem?
  private var output: AVPlayerItemVideoOutput?
  private var link: CADisplayLink?
  private var timer: Timer?
  private var watching: [NSKeyValueObservation] = []
  private var heard: [NSObjectProtocol] = []
  private var turn = 0, pictures = 0, kind: String?

  init(_ textures: FlutterTextureRegistry, _ tell: @escaping Tell) {
    self.textures = textures
    self.tell = tell
    texture = textures.register(picture)
    super.init()
    player.allowsExternalPlayback = false
  }

  func open(turn: Int, url: URL, from: Int, volume: Double, processor: [String]) {
    stop()
    self.turn = turn
    pictures = 0
    let item = AVPlayerItem(url: url)
    // blue, green and red, so that the system turns the colours: this engine takes every picture's for those of the old standard
    let output = AVPlayerItemVideoOutput(pixelBufferAttributes: [
      kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
      kCVPixelBufferMetalCompatibilityKey as String: true,
      kCVPixelBufferIOSurfacePropertiesKey as String: [String: Any](),
    ])
    item.add(output)
    self.item = item
    self.output = output
    watching = [
      item.observe(\.status) { [weak self] _, _ in DispatchQueue.main.async { self?.status(turn) } },
      item.observe(\.presentationSize) { [weak self] item, _ in
        let size = item.presentationSize
        DispatchQueue.main.async { if size.width > 0 { self?.say(turn, "size", [Double(size.width), Double(size.height)]) } }
      },
      player.observe(\.timeControlStatus) { [weak self] player, _ in
        let why = player.reasonForWaitingToPlay?.rawValue
        let now = ["paused", "waits", "plays"][player.timeControlStatus.rawValue]
        DispatchQueue.main.async { self?.say(turn, "log", why.map { "\(now): \($0)" } ?? now) }
      },
    ]
    let center = NotificationCenter.default
    heard = [
      center.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: item, queue: .main) { [weak self] _ in self?.say(turn, "end", nil) },
      center.addObserver(forName: .AVPlayerItemFailedToPlayToEndTime, object: item, queue: .main) { [weak self] n in
        self?.say(turn, "log", "broke off: \(String(describing: n.userInfo?[AVPlayerItemFailedToPlayToEndTimeErrorKey]))")
        self?.say(turn, "end", nil)
      },
      center.addObserver(forName: .AVPlayerItemNewErrorLogEntry, object: item, queue: .main) { [weak self, weak item] _ in
        guard let e = item?.errorLog()?.events.last else { return }
        self?.say(turn, "log", "error \(e.errorStatusCode) \(e.errorDomain): \(e.errorComment ?? "")")
      },
    ]
    player.volume = Float(volume)
    player.replaceCurrentItem(with: item)
    if from > 0 { item.seek(to: Av.time(from), toleranceBefore: .zero, toleranceAfter: .zero, completionHandler: nil) }
    player.play()
    let link = CADisplayLink(target: self, selector: #selector(draw))
    link.add(to: .main, forMode: .common)
    self.link = link
    timer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in self?.tick() }
  }

  private static func time(_ ms: Int) -> CMTime { CMTime(value: CMTimeValue(ms), timescale: 1000) }

  private func say(_ turn: Int, _ what: String, _ value: Any?) {
    if turn == self.turn { tell(what, turn, value) }
  }

  private func status(_ turn: Int) {
    guard turn == self.turn, let item = item else { return }
    if item.status == .readyToPlay { say(turn, "log", "ready") }
    guard item.status == .failed else { return }
    let error = item.error as NSError?, under = error?.userInfo[NSUnderlyingErrorKey] as? NSError
    say(turn, "log", "failed: \(error?.domain ?? "") \(error?.code ?? 0) \(error?.localizedDescription ?? ""), \(under?.domain ?? "") \(under?.code ?? 0)")
    // what it has no way to play, it never will: another player takes over (the server's fault: it can't give a part of a file)
    let never: [AVError.Code] = [.fileFormatNotRecognized, .decoderNotFound, .formatUnsupported, .failedToParse, .undecodableMediaData, .serverIncorrectlyConfigured]
    if error?.domain == AVFoundationErrorDomain, let code = error?.code, never.contains(where: { $0.rawValue == code }) { say(turn, "blind", nil) }
    say(turn, "end", nil)
  }

  @objc private func draw() {
    guard let output = output else { return }
    let time = output.itemTime(forHostTime: CACurrentMediaTime())
    guard output.hasNewPixelBuffer(forItemTime: time), let buffer = output.copyPixelBuffer(forItemTime: time, itemTimeForDisplay: nil) else { return }
    pictures += 1
    picture.show(buffer)
    textures.textureFrameAvailable(texture)
  }

  private func tick() {
    guard let item = item else { return }
    let at = item.currentTime().seconds, whole = item.duration.seconds
    let ahead = item.loadedTimeRanges.map(\.timeRangeValue).filter { $0.start.seconds <= at + 0.5 }.map { $0.end.seconds - at }.max() ?? 0
    var rate = 0.0
    for track in item.tracks {
      guard let type = track.assetTrack?.mediaType, type == .video else { continue }
      rate = Double(track.assetTrack?.nominalFrameRate ?? 0)
      if let d = track.assetTrack?.formatDescriptions.first {
        let code = CMFormatDescriptionGetMediaSubType(d as! CMFormatDescription)
        let name = String((0..<4).map { Character(UnicodeScalar(UInt8(code >> (24 - 8 * $0) & 0xFF))) })
        if name != kind {
          kind = name
          say(turn, "kind", name)
        }
      }
    }
    let seen: Any = item.presentationSize.width > 0 ? pictures : NSNull()
    say(turn, "at", [at.isFinite && at > 0 ? Int(at * 1000) : 0, max(0, Int(ahead * 1000)), whole.isFinite ? Int(whole * 1000) : 0, seen, rate])
  }

  func stop() {
    turn = 0
    kind = nil
    link?.invalidate()
    timer?.invalidate()
    link = nil
    timer = nil
    watching = []
    heard.forEach(NotificationCenter.default.removeObserver)
    heard = []
    if let item = item, let output = output { item.remove(output) }
    item = nil
    output = nil
    player.replaceCurrentItem(with: nil)
  }

  func close() {
    stop()
    textures.unregisterTexture(texture)
    picture.show(nil)
  }

  func held(_ on: Bool) { on ? player.pause() : player.play() }

  func volume(_ value: Double) { player.volume = Float(value) }

  func seek(_ ms: Int, done: @escaping () -> Void) {
    guard let item = item else { return done() }
    item.seek(to: Av.time(ms), toleranceBefore: .zero, toleranceAfter: .zero) { _ in DispatchQueue.main.async(execute: done) }
  }
}
