import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:fvp/fvp.dart' as fvp;
import 'package:fvp/mdk.dart' as mdk;

import '../trace.dart';
import 'engine.dart';
import 'mdk_native.dart';

/// fvp (libmdk). Each stream gets its own player: nothing late from the one before can reach it.
class FvpEngine extends PlayerEngine {
  /// What turns the stream into pictures, in the order they are tried: the graphics card or the phone's own chip first, then the
  /// processor (FFmpeg, dav1d). The library alone would only use the processor.
  static List<String> decoders = switch (defaultTargetPlatform) {
    TargetPlatform.android => const ['AMediaCodec', 'FFmpeg', 'dav1d'],
    TargetPlatform.windows => const ['MFT:d3d=11', 'D3D11', 'FFmpeg', 'dav1d'],
    TargetPlatform.linux => const ['VAAPI', 'FFmpeg', 'dav1d'],
    TargetPlatform.iOS || TargetPlatform.macOS => const ['VT', 'FFmpeg', 'dav1d'],
    _ => const ['FFmpeg', 'dav1d'],
  };

  /// What plays the sound, in the order they are tried; empty: the library's own choice. On Linux that is PulseAudio with 8 ms of sound
  /// ahead, which nothing can change: it runs dry about once a second, and the sound crackles.
  static List<String> sound = defaultTargetPlatform == TargetPlatform.linux ? const ['OpenAL', 'PulseAudio', 'ALSA'] : const [];

  /// Corrects interlaced pictures (1080i in Original), whose moving parts have small teeth otherwise. Off unless the app is started with
  /// --deinterlace: it takes more than one processor core. README, "Interlaced channels", says what was tried.
  static bool deinterlace = false;

  static const _processor = ['FFmpeg', 'dav1d'];

  /// What [deinterlace] needs: with MFT the teeth stay, and pictures left in the graphics card's memory come out black.
  static const deinterlacingDecoders = _processor;

  FvpEngine() {
    // gives libmdk the licence key that comes with fvp. Flutter does it by itself on Windows and Linux only; without it the library calls
    // itself outdated 44 days after it was built, and shows a QR code. First, since it also takes the log for itself
    fvp.registerWith();
    // the library's own words: which decoder, the graphics card, the sound device
    final noise = RegExp(r'buffering progress|FrameReader::stop');
    mdk.setLogHandler((level, text) => noise.hasMatch(text) ? null : trace('mdk ${level.name}: $text'));
    mdk.setGlobalOption('logLevel', mdk.LogLevel.info);
  }

  final ValueNotifier<mdk.Player?> _player = ValueNotifier(null);
  double _volume = 1;

  /// Where the pictures are counted, to notice a graphics card or a chip that gets stuck.
  static final _counts = const [TargetPlatform.android, TargetPlatform.windows].contains(defaultTargetPlatform);

  /// Where the library was seen waiting for ever when told to stop, and the whole app with it: with Android's chips, and on a Mac for a
  /// signal that never came. iPhone and Apple TV have the Mac's library.
  static final _stopsElsewhere = const [TargetPlatform.android, TargetPlatform.iOS, TargetPlatform.macOS].contains(defaultTargetPlatform);
  PictureCount? _count;

  /// The kinds of picture this device's own chip got stuck on, until the app is closed: each time costs some seconds, and leaves a
  /// player behind that can't be stopped.
  final _stuckOn = <String>{};
  bool _processorNext = false, _byProcessor = false;

  static String? _kind(mdk.Player p) {
    final v = p.mediaInfo.video?.firstOrNull?.codec;
    return v == null || v.width <= 0 ? null : '${v.codec} ${v.width}x${v.height}';
  }

  @override
  bool leaveChip() {
    final p = _player.value;
    if (p == null || _byProcessor) return false;
    final kind = _kind(p);
    if (kind != null) _stuckOn.add(kind);
    trace('fvp ${p.hashCode}: stuck on $kind, the processor makes these pictures from now on');
    return _processorNext = true;
  }

  bool _hasPictures = false, _held = false;
  int _length = 0;

  /// The place asked for, and not the nearest whole picture as the library does otherwise: where there is none near, an MP4 ran to its end.
  static const _exact = mdk.SeekFlag(mdk.SeekFlag.fromStart | mdk.SeekFlag.inCache);

  @override
  Future<void> open(String url, {int from = 0}) async {
    await stop();
    _held = false;
    final p = mdk.Player();
    _player.value = p;
    bool current() => _player.value == p;
    if (sound.isNotEmpty) p.audioBackends = sound;
    p.volume = _volume;
    _byProcessor = _processorNext;
    _processorNext = false;
    p.videoDecoders = _byProcessor ? _processor : decoders;
    if (_counts) _count = PictureCount(p.nativeHandle);
    // a live stream: little is read before it starts, and up to 8 s are kept. On Linux a bit more: a receiver's converted stream starts
    // with sound alone, and VAAPI gives up if it is opened before the picture's size is known (MFT, first on Windows, doesn't)
    p.setProperty('avformat.analyzeduration', defaultTargetPlatform == TargetPlatform.linux ? '3000000' : '1000000');
    p.setProperty('avformat.probesize', '1000000');
    // one picture out for each one in; those not marked as interlaced are left alone
    if (deinterlace) p.setProperty('video.avfilter', 'yadif=mode=send_frame:deint=interlaced');
    p.setBufferRange(min: 500, max: 8000);
    p.onMediaStatus.listen((s) {
      trace('fvp ${p.hashCode}: ${s.newValue}');
      if (!current()) return;
      // "end" is when all is read: of what has a length, seconds are still to be played
      final read = s.newValue.test(mdk.MediaStatus.end) && !hasEnd();
      if (read || s.newValue.test(mdk.MediaStatus.invalid)) onEnded?.call();
    });
    p.media = url;
    trace('fvp ${p.hashCode}: prepare');
    final result = await p.prepare(position: from, flags: _exact);
    trace('fvp ${p.hashCode}: prepared, $result');
    if (!current()) return;
    if (result < 0) return onEnded?.call();
    _length = p.mediaInfo.duration;
    if (!_byProcessor && _stuckOn.isNotEmpty) {
      final kind = _kind(p);
      if (kind == null || _stuckOn.contains(kind)) { // before it plays: the chip isn't stuck yet
        trace('fvp ${p.hashCode}: $kind, by the processor');
        _byProcessor = true;
        p.videoDecoders = _processor;
      }
    }
    // once its first picture is ready the library pauses, now and then after being told to play: nobody asked for it, unless [held]
    p.onStateChanged.listen((s) {
      if (current() && hasEnd() && s.newValue == mdk.PlaybackState.stopped) return onEnded?.call(); // played to its end
      if (!current() || _held || s.newValue != mdk.PlaybackState.paused) return;
      trace('fvp ${p.hashCode}: paused by itself, plays again');
      p.state = mdk.PlaybackState.playing;
    });
    if (!_held) p.state = mdk.PlaybackState.playing;
    unawaited(p.updateTexture());
    unawaited(p.textureSize.then((size) {
      trace('fvp ${p.hashCode}: picture ${size?.width}x${size?.height}');
      if (!current()) return;
      picture.value = size;
      _hasPictures = p.mediaInfo.video?.isNotEmpty ?? false;
    }));
  }

  @override
  Future<void> stop() async {
    final p = _player.value;
    if (p == null) return;
    final count = _count;
    _player.value = _count = null;
    _hasPictures = false;
    _length = 0;
    picture.value = null;
    if (!_stopsElsewhere) {
      p.state = mdk.PlaybackState.stopped;
      return _dispose(p, count);
    }
    PlayerEngine.stopping++;
    final stopped = stopElsewhere(p.nativeHandle).whenComplete(() => PlayerEngine.stopping--).then((_) => _dispose(p, count));
    // one that is stuck is left behind: the next channel doesn't wait for it
    await stopped.timeout(_patience, onTimeout: () => trace('fvp ${p.hashCode}: does not stop, left behind'));
  }

  static const _patience = Duration(seconds: 2);

  static Future<void> _dispose(mdk.Player p, PictureCount? count) async {
    trace('fvp ${p.hashCode}: stopped');
    await p.disposeAsync();
    count?.close();
    trace('fvp ${p.hashCode}: disposed');
  }

  @override
  String get state {
    final p = _player.value;
    if (p == null) return 'no player';
    final m = p.mediaInfo;
    final size = picture.value;
    return 'at ${p.position} ms, ${p.buffered()} ms ahead, ${pictures ?? '?'} pictures, ${p.state.name}, ${p.mediaStatus}, '
        'video ${m.video?.map((v) => '${v.codec.codec} ${v.codec.width}x${v.codec.height}').join('+') ?? 'none'}, '
        'audio ${m.audio?.map((a) => a.codec.codec).join('+') ?? 'none'}, texture ${p.textureId.value}, picture ${size == null ? 'none' : '${size.width.round()}x${size.height.round()}'}';
  }

  @override
  int? get pictures => _hasPictures ? _count?.count : null;

  @override
  double get rate => _player.value?.mediaInfo.video?.firstOrNull?.codec.frameRate ?? 0;

  @override
  int get position => _player.value?.position ?? 0;

  @override
  int get length => _length;

  @override
  Future<void> seek(int ms) async {
    final p = _player.value;
    if (p == null) return;
    final got = await p.seek(position: ms, flags: _exact);
    trace('fvp ${p.hashCode}: asked for $ms ms, at $got');
  }

  @override
  set held(bool on) {
    _held = on;
    _player.value?.state = on ? mdk.PlaybackState.paused : mdk.PlaybackState.playing;
  }

  @override
  int get ahead => _player.value?.buffered() ?? 0;

  @override
  set volume(double value) {
    _volume = value;
    _player.value?.volume = value;
  }

  @override
  Widget view() => ValueListenableBuilder(
        valueListenable: _player,
        builder: (_, player, _) => player == null
            ? const SizedBox.expand()
            : ValueListenableBuilder(
                valueListenable: player.textureId,
                builder: (_, id, _) => ValueListenableBuilder(
                  valueListenable: picture,
                  builder: (_, size, _) => id == null || size == null || size.isEmpty
                      ? const SizedBox.expand()
                      : Center(child: AspectRatio(aspectRatio: size.aspectRatio, child: Texture(textureId: id, filterQuality: FilterQuality.medium))),
                ),
              ),
      );

  @override
  Future<void> dispose() => stop();
}
