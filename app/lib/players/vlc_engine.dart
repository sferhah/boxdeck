import 'native_engine.dart';

/// VLC (libVLC). Its other half is Vlc.kt, and Vlc.swift on Apple TV.
class VlcEngine extends NativeEngine {
  VlcEngine() : super('vlc');
}
