import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import '../trace.dart';
import 'engine.dart';

/// ExoPlayer (AndroidX Media3), on Android only. Its other half is android/app/src/main/kotlin/.../Exo.kt.
class ExoEngine extends PlayerEngine {
  ExoEngine() {
    _all[_id] = this;
    _channel.setMethodCallHandler(_told);
  }

  static const _channel = MethodChannel('boxdeck/exo');
  static final _all = <int, ExoEngine>{};
  static int _last = 0;
  final int _id = ++_last;

  /// Goes up with each [open] and [stop]: what is told of an older one is late.
  int _turn = 0;
  bool _open = false, _fresh = false;
  double _volume = 1;
  final ValueNotifier<int?> _texture = ValueNotifier(null);

  int _at = 0, _ahead = 0, _length = 0;
  int? _pictures;
  double _rate = 0;

  /// The kinds of picture this device's own chip got stuck on, until the app is closed ("video/avc").
  final _stuckOn = <String>{};
  String? _kind;

  Future<T?> _ask<T>(String what, [Map<String, Object?> more = const {}]) => _channel.invokeMethod<T>(what, {'id': _id, ...more});

  static Future<void> _told(MethodCall call) async {
    final [id as int, turn as int, value] = call.arguments as List;
    final e = _all[id];
    if (e != null && turn == e._turn) e._hear(call.method, value);
  }

  void _hear(String what, Object? value) {
    if (what == 'log') return trace('exo: $value');
    if (!_open) return;
    switch (what) {
      case 'at':
        final [at as int, ahead as int, length as int, pictures as int?, rate as double] = value! as List;
        _at = at;
        _ahead = ahead;
        _length = length;
        _pictures = pictures;
        _rate = rate;
      case 'size':
        final [w as double, h as double] = value! as List;
        picture.value = w > 0 && h > 0 ? Size(w, h) : null;
      case 'texture': // another one from now on
        _texture.value = value! as int;
      case 'kind':
        _kind = value as String?;
      case 'read' when hasEnd(): // what has an end is still to be played
        break;
      case 'read' || 'end':
        _open = false;
        onEnded?.call();
    }
  }

  @override
  Future<void> open(String url, {int from = 0}) async {
    await stop();
    final turn = ++_turn;
    _open = true;
    final fresh = _fresh;
    _fresh = false;
    try {
      final texture = await _ask<int>('open', {'turn': turn, 'url': url, 'from': from, 'volume': _volume, 'processor': [..._stuckOn], 'fresh': fresh});
      if (turn == _turn) _texture.value = texture;
    } on PlatformException catch (e) {
      trace('exo: ${e.message}');
      if (turn == _turn) _hear('end', null);
    }
  }

  @override
  Future<void> stop() async {
    _turn++;
    _open = false;
    _at = _ahead = _length = 0;
    _pictures = _kind = null;
    _rate = 0;
    picture.value = null;
    await _ask<void>('stop');
  }

  @override
  bool leaveChip() {
    final kind = _kind;
    if (kind == null || !_stuckOn.add(kind)) return false;
    trace('exo: stuck on $kind, the processor makes these pictures from now on');
    return _fresh = true;
  }

  @override
  String get state {
    final size = picture.value;
    return 'at $_at ms, $_ahead ms ahead, ${_pictures ?? '?'} pictures, video ${_kind ?? 'none'}, '
        'picture ${size == null ? 'none' : '${size.width.round()}x${size.height.round()}'}';
  }

  @override
  int get position => _at;

  @override
  int get ahead => _ahead;

  @override
  int get length => _length;

  @override
  int? get pictures => _pictures;

  @override
  double get rate => _rate;

  @override
  Future<void> seek(int ms) async {
    await _ask<void>('seek', {'ms': ms});
    _at = ms;
  }

  @override
  set held(bool on) => unawaited(_ask<void>('held', {'on': on}));

  @override
  set volume(double value) {
    _volume = value;
    unawaited(_ask<void>('volume', {'volume': value}));
  }

  @override
  Widget view() => ListenableBuilder(
        listenable: Listenable.merge([_texture, picture]),
        builder: (_, _) {
          final id = _texture.value, size = picture.value;
          return id == null || size == null
              ? const SizedBox.expand()
              : Center(child: AspectRatio(aspectRatio: size.aspectRatio, child: Texture(textureId: id, filterQuality: FilterQuality.medium)));
        },
      );

  @override
  Future<void> dispose() async {
    _turn++;
    _open = false;
    _all.remove(_id);
    await _ask<void>('close');
  }
}
