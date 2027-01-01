import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

import 'engine.dart';

/// media_kit (libmpv).
class MediaKitEngine extends PlayerEngine {
  MediaKitEngine() {
    MediaKit.ensureInitialized();
    _player = Player();
    _video = VideoController(_player);
    _player.stream.position.listen((p) => _position = p.inMilliseconds);
    _player.stream.completed.listen((done) {
      if (done) _ended();
    });
    _player.stream.error.listen((_) => _ended());
    _player.stream.videoParams.listen((v) {
      final w = v.dw ?? v.w, h = v.dh ?? v.h;
      picture.value = _open && w != null && h != null ? Size(w.toDouble(), h.toDouble()) : null;
    });
  }

  late final Player _player;
  late final VideoController _video;
  bool _open = false;
  int _position = 0;

  void _ended() {
    if (_open) onEnded?.call();
  }

  @override
  Future<void> open(String url, {int from = 0}) async {
    _position = 0;
    _open = true;
    final native = _player.platform;
    if (native is NativePlayer) {
      await native.setProperty('demuxer-lavf-analyzeduration', '1');
      await native.setProperty('demuxer-lavf-probesize', '1000000');
    }
    await _player.open(Media(url, start: from > 0 ? Duration(milliseconds: from) : null));
  }

  @override
  Future<void> stop() async {
    _open = false;
    _position = 0;
    picture.value = null;
    await _player.stop();
  }

  @override
  int get position => _position;

  @override
  int get length => _open ? _player.state.duration.inMilliseconds : 0;

  @override
  Future<void> seek(int ms) => _player.seek(Duration(milliseconds: ms));

  @override
  set held(bool on) => unawaited(on ? _player.pause() : _player.play());

  @override
  int get ahead => _open ? _player.state.buffer.inMilliseconds - _position : 0;

  @override
  set volume(double value) => _player.setVolume(value * 100);

  @override
  Widget view() => Video(controller: _video, controls: NoVideoControls, fill: const Color(0x00000000));

  @override
  Future<void> dispose() async {
    _open = false;
    await _player.dispose();
  }
}
