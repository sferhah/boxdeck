import 'dart:async';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import 'package:path_provider/path_provider.dart';

import '../trace.dart';
import 'engine.dart';
import 'interlaced.dart';

/// media_kit (libmpv). One player for every stream, unless it gets stuck.
class MediaKitEngine extends PlayerEngine {
  MediaKitEngine() {
    MediaKit.ensureInitialized();
    _new();
  }

  final ValueNotifier<VideoController?> _video = ValueNotifier(null);
  late Player _player;
  final _listening = <StreamSubscription<void>>[];

  /// Goes up with each [open] and [stop]: what belongs to an older one is late.
  int _turn = 0;
  bool _open = false, _busy = false, _held = false, _interlaced = false, _blind = false, _closed = false;
  double _volume = 1;
  Timer? _looks;
  String _said = '';

  NativePlayer get _native => _player.platform! as NativePlayer;

  void _new() {
    final p = _player = Player(configuration: const PlayerConfiguration(title: 'BoxDeck TV', logLevel: MPVLogLevel.info));
    _video.value = VideoController(p);
    _listening
      ..add(p.stream.log.listen((l) {
        final line = '${l.level} ${l.prefix}: ${l.text}';
        if (line != _said) trace('mpv $line'); // a damaged stream says the same many times
        _said = line;
        // one picture that can't be decoded is an error too, and the channel goes on: only these are the end
        if (l.prefix == 'cplayer' && l.level == 'error' && l.text.startsWith('Failed to ')) _ended();
        // it goes on with the sound alone, and trying again changes nothing (the television emulator refuses what it asks for)
        if (l.prefix == 'cplayer' && l.level == 'fatal' && l.text.contains('initializing the VO')) _blind = _open;
      }))
      ..add(p.stream.completed.listen((done) => done ? _ended() : null))
      ..add(p.stream.videoParams.listen((v) {
        final w = v.dw ?? 0, h = v.dh ?? 0, onSide = (v.rotate ?? 0) % 180 != 0;
        picture.value = !_open || w <= 0 || h <= 0 ? null : onSide ? Size(h.toDouble(), w.toDouble()) : Size(w.toDouble(), h.toDouble());
      }));
    p.setVolume(_volume * 100);
    unawaited(_set(p, const {
      'cache-on-disk': 'no', // the library's own choice is to write all that is watched on the disk
      'sid': 'no',
      // it waits for half a second of stream before it starts, and again when it has run dry
      'cache-pause-initial': 'yes',
      'cache-pause-wait': '0.5',
      // pictures that can't be decoded before the first whole one: after 3 the library would leave the graphics card for good (two names: mpv changed it)
      'vd-lavc-software-fallback': '150',
      'hwdec-software-fallback': '150',
      'demuxer-lavf-analyzeduration': '1',
      'demuxer-lavf-probesize': '1000000',
    }));
    // nothing to play any more, after there was: it couldn't be opened, or has nothing that can be played
    unawaited((p.platform! as NativePlayer).observeProperty('idle-active', (idle) async {
      if (p != _player) return;
      if (idle == 'no') _busy = _open;
      if (idle == 'yes' && _busy) _ended();
    }));
  }

  static Future<void> _set(Player p, Map<String, String> properties) async {
    for (final MapEntry(:key, :value) in properties.entries) {
      await (p.platform! as NativePlayer).setProperty(key, value);
    }
  }

  void _ended() {
    if (!_open) return;
    _open = _busy = false;
    onEnded?.call();
  }

  @override
  Future<void> open(String url, {int from = 0}) async {
    await stop();
    final turn = ++_turn;
    _held = _interlaced = _blind = false;
    final p = _player;
    await _native.command(const ['change-list', 'glsl-shaders', 'clr', '']);
    if (turn != _turn) return;
    _open = true;
    trace('mpv: open');
    await p.open(Media(url, start: from > 0 ? Duration(milliseconds: from) : null), play: !_held);
    if (turn != _turn) return;
    if (_held) unawaited(p.pause());
    _looks = Timer.periodic(const Duration(milliseconds: 500), (_) => unawaited(_look(turn)));
  }

  /// Whether the pictures are interlaced: known once some are decoded, and a channel may change.
  Future<void> _look(int turn) async {
    if (!PlayerEngine.deinterlace || picture.value == null) return;
    final said = await _native.getProperty('video-frame-info/interlaced');
    if (turn != _turn || said.isEmpty || _interlaced || said != 'yes') return;
    _interlaced = true;
    trace('mpv: interlaced, corrected from now on');
    final file = await (_shader ??= _written());
    if (turn == _turn && file != null) await _native.command(['change-list', 'glsl-shaders', 'set', file]);
  }

  /// mpv only takes it from a file.
  static Future<String?>? _shader;
  static Future<String?> _written() async {
    try {
      final file = File('${(await getApplicationSupportDirectory()).path}${Platform.pathSeparator}interlaced.glsl');
      await file.writeAsString(interlacedShader, flush: true);
      return file.path;
    } on Object catch (e) {
      trace('mpv: interlaced pictures stay as they are: $e');
      return null;
    }
  }

  @override
  Future<void> stop() async {
    _turn++;
    _open = _busy = false;
    _looks?.cancel();
    picture.value = null;
    final p = _player;
    try {
      await p.stop().timeout(_patience);
    } on TimeoutException {
      if (p != _player || _closed) return;
      // the next channel doesn't wait for it, and an app that is closed mustn't either
      trace('mpv: does not stop, left behind');
      PlayerEngine.stopping++;
      _deaf();
      _new();
    }
  }

  static const _patience = Duration(seconds: 2);

  void _deaf() {
    for (final l in _listening) {
      unawaited(l.cancel());
    }
    _listening.clear();
  }

  @override
  String get state {
    final s = _player.state;
    return 'at $position ms, $ahead ms ahead, ${s.playing ? 'playing' : 'paused'}${s.buffering ? ', waiting for more' : ''}, '
        'video ${s.track.video.codec ?? s.videoParams.hwPixelformat ?? s.videoParams.pixelformat ?? 'none'}${_interlaced ? ', interlaced' : ''}, '
        'audio ${s.audioParams.format ?? 'none'}, picture ${picture.value == null ? 'none' : '${picture.value!.width.round()}x${picture.value!.height.round()}'}';
  }

  @override
  bool get blind => _blind;

  @override
  int get position => _open ? _player.state.position.inMilliseconds : 0;

  @override
  int get length => _open ? _player.state.duration.inMilliseconds : 0;

  @override
  Future<void> seek(int ms) async {
    final turn = _turn;
    await _player.seek(Duration(milliseconds: ms));
    // the library is done once it has asked
    while (turn == _turn && await _native.getProperty('seeking') == 'yes') {
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
    trace('mpv: asked for $ms ms, at $position');
  }

  @override
  set held(bool on) {
    _held = on;
    unawaited(on ? _player.pause() : _player.play());
  }

  @override
  int get ahead {
    final ms = _open ? _player.state.buffer.inMilliseconds - position : 0;
    return ms < 0 ? 0 : ms;
  }

  @override
  set volume(double value) {
    _volume = value;
    unawaited(_player.setVolume(value * 100));
  }

  @override
  Widget view() => ValueListenableBuilder(
        valueListenable: _video,
        builder: (_, video, _) => video == null
            ? const SizedBox.expand()
            // the app itself keeps the screen on, and stops in the background
            : Video(
                key: ObjectKey(video),
                controller: video,
                controls: NoVideoControls,
                fill: const Color(0x00000000),
                filterQuality: FilterQuality.medium,
                wakelock: false,
                pauseUponEnteringBackgroundMode: false,
                subtitleViewConfiguration: const SubtitleViewConfiguration(visible: false),
              ),
      );

  @override
  Future<void> dispose() async {
    _closed = true;
    await stop();
    _deaf();
    await _player.dispose().timeout(_patience, onTimeout: () => PlayerEngine.stopping++);
  }
}
