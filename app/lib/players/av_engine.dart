import 'native_engine.dart';

/// AVPlayer, Apple's own, on Apple TV. Its other half is packaging/tvos/players/tvos/Classes/Av.swift.
class AvEngine extends NativeEngine {
  AvEngine() : super('av');

  @override
  bool get inPieces => true;
}
