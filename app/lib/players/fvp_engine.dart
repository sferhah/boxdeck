import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:fvp/mdk.dart' as mdk;

import '../trace.dart';
import 'engine.dart';

/// fvp (libmdk). Each stream gets its own player: nothing late from the one before can reach it.
class FvpEngine extends PlayerEngine {
  /// What turns the stream into pictures, in the order they are tried: the graphics card or the phone's own chip first, then the
  /// processor (FFmpeg, dav1d). The library alone would only use the processor.
  static List<String> decoders = switch (defaultTargetPlatform) {
    TargetPlatform.android => const ['AMediaCodec', 'FFmpeg', 'dav1d'],
    TargetPlatform.windows => const ['MFT:d3d=11', 'D3D11', 'FFmpeg', 'dav1d'],
    TargetPlatform.linux => const ['VAAPI', 'FFmpeg', 'dav1d'],
    _ => const ['FFmpeg', 'dav1d'],
  };

  /// What plays the sound, in the order they are tried; empty: the library's own choice. On Linux that is PulseAudio with 8 ms of sound
  /// ahead, which nothing can change: it runs dry about once a second, and the sound crackles.
  static List<String> sound = defaultTargetPlatform == TargetPlatform.linux ? const ['OpenAL', 'PulseAudio', 'ALSA'] : const [];

  /// Corrects interlaced pictures (1080i in Original), whose moving parts have small teeth otherwise. Off unless the app is started with
  /// --deinterlace: it takes more than one processor core. README, "Interlaced channels", says what was tried.
  static bool deinterlace = false;

  /// What [deinterlace] needs: with MFT the teeth stay, and pictures left in the graphics card's memory come out black.
  static const deinterlacingDecoders = ['FFmpeg', 'dav1d'];

  FvpEngine() {
    // the library's own words: which decoder, the graphics card, the sound device
    final noise = RegExp(r'buffering progress|FrameReader::stop');
    mdk.setLogHandler((level, text) => noise.hasMatch(text) ? null : trace('mdk ${level.name}: $text'));
    mdk.setGlobalOption('logLevel', mdk.LogLevel.info);
  }

  final ValueNotifier<mdk.Player?> _player = ValueNotifier(null);
  double _volume = 1;

  @override
  Future<void> open(String url) async {
    await stop();
    final p = mdk.Player();
    _player.value = p;
    bool current() => _player.value == p;
    if (sound.isNotEmpty) p.audioBackends = sound;
    p.volume = _volume;
    p.videoDecoders = decoders;
    // a live stream: little is read before it starts, and up to 8 s are kept. On Linux a bit more: a receiver's converted stream starts
    // with sound alone, and VAAPI gives up if it is opened before the picture's size is known (MFT, first on Windows, doesn't)
    p.setProperty('avformat.analyzeduration', defaultTargetPlatform == TargetPlatform.linux ? '3000000' : '1000000');
    p.setProperty('avformat.probesize', '1000000');
    // one picture out for each one in; those not marked as interlaced are left alone
    if (deinterlace) p.setProperty('video.avfilter', 'yadif=mode=send_frame:deint=interlaced');
    p.setBufferRange(min: 500, max: 8000);
    p.onMediaStatus.listen((s) {
      trace('fvp ${p.hashCode}: ${s.newValue}');
      if (current() && (s.newValue.test(mdk.MediaStatus.end) || s.newValue.test(mdk.MediaStatus.invalid))) onEnded?.call();
    });
    p.media = url;
    trace('fvp ${p.hashCode}: prepare');
    final result = await p.prepare();
    trace('fvp ${p.hashCode}: prepared, $result');
    if (!current()) return;
    if (result < 0) return onEnded?.call();
    // once its first picture is ready the library pauses, now and then after being told to play: nobody pauses here
    p.onStateChanged.listen((s) {
      if (!current() || s.newValue != mdk.PlaybackState.paused) return;
      trace('fvp ${p.hashCode}: paused by itself, plays again');
      p.state = mdk.PlaybackState.playing;
    });
    p.state = mdk.PlaybackState.playing;
    unawaited(p.updateTexture());
    unawaited(p.textureSize.then((size) {
      trace('fvp ${p.hashCode}: picture ${size?.width}x${size?.height}');
      if (current()) picture.value = size;
    }));
  }

  @override
  Future<void> stop() async {
    final p = _player.value;
    if (p == null) return;
    _player.value = null;
    picture.value = null;
    p.state = mdk.PlaybackState.stopped;
    trace('fvp ${p.hashCode}: stopped');
    await p.disposeAsync();
    trace('fvp ${p.hashCode}: disposed');
  }

  @override
  String get state {
    final p = _player.value;
    if (p == null) return 'no player';
    final m = p.mediaInfo;
    final size = picture.value;
    return 'at ${p.position} ms, ${p.buffered()} ms ahead, ${p.state.name}, ${p.mediaStatus}, '
        'video ${m.video?.map((v) => '${v.codec.codec} ${v.codec.width}x${v.codec.height}').join('+') ?? 'none'}, '
        'audio ${m.audio?.map((a) => a.codec.codec).join('+') ?? 'none'}, texture ${p.textureId.value}, picture ${size == null ? 'none' : '${size.width.round()}x${size.height.round()}'}';
  }

  @override
  int get position => _player.value?.position ?? 0;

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
