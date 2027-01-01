/// What fvp's own Dart code doesn't offer, asked of its library (libmdk) directly. The pictures are counted on Android and Windows only.
library;

import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';

// ignore: implementation_imports
import 'package:fvp/src/generated_bindings.dart';

final _pictures = DynamicLibrary.open(Platform.isWindows ? 'pictures.dll' : 'libpictures.so'); // android/app/src/main/cpp
final _new = _pictures.lookupFunction<Pointer<Void> Function(), Pointer<Void> Function()>('pictures_new');
final _read = _pictures.lookupFunction<Int Function(Pointer<Void>), int Function(Pointer<Void>)>('pictures_count');
final _free = _pictures.lookupFunction<Void Function(Pointer<Void>), void Function(Pointer<Void>)>('pictures_free');

/// Counts the pictures a player decodes. (The library's setRenderCallback is never called on Android, where it draws by itself.)
class PictureCount {
  PictureCount(int player) {
    final p = Pointer<mdkPlayerAPI>.fromAddress(player).ref;
    p.onVideo.asFunction<void Function(Pointer<mdkPlayer>, mdkVideoCallback)>()(
        p.object,
        Struct.create<mdkVideoCallback>()
          ..cb = _pictures.lookup('pictures_seen')
          ..opaque = _count);
  }

  final Pointer<Void> _count = _new();
  int get count => _read(_count);

  /// Once the player is gone: it must not count any more.
  void close() => _free(_count);
}

/// Stops a player from another thread, and ends when it has stopped: never, if it is stuck. On the app's own thread everything
/// would wait with it: Android closes an app that doesn't answer, on a Mac it stays frozen.
Future<void> stopElsewhere(int player) => Isolate.run(() {
      final p = Pointer<mdkPlayerAPI>.fromAddress(player).ref;
      p.setState.asFunction<void Function(Pointer<mdkPlayer>, int)>()(p.object, 0);
      p.waitFor.asFunction<bool Function(Pointer<mdkPlayer>, int, int)>()(p.object, 0, -1);
    }, debugName: 'stop');
