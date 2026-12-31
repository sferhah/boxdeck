/// What the app needs from a video library: the rest of the app knows nothing else about it.
library;

import 'package:flutter/widgets.dart';

import 'fvp_engine.dart';
import 'media_kit_engine.dart';

abstract class PlayerEngine {
  static const names = ['fvp', 'media_kit'];

  static PlayerEngine create(String name) => name == 'media_kit' ? MediaKitEngine() : FvpEngine();

  /// The players being stopped on a thread of their own, those stuck there included: an app that is closed in the usual way waits for them.
  static int stopping = 0;

  /// The stream ended, or could not be opened. Never called after [stop].
  VoidCallback? onEnded;

  /// The picture's size; null while there is none (a radio has none).
  final ValueNotifier<Size?> picture = ValueNotifier(null);

  /// How far it has played, in milliseconds: it only moves while something plays.
  int get position;

  /// How much is received and not played yet, in milliseconds.
  int get ahead => 0;

  /// How many pictures it has decoded; null if it can't tell, or if there are none to show (a radio).
  int? get pictures => null;

  /// What makes the pictures is stuck: from the next [open] on, the processor makes those of this kind. False if it did already.
  bool leaveChip() => false;

  /// How the player is doing, for the log.
  String get state => 'at $position ms';

  Future<void> open(String url);
  Future<void> stop();

  /// From 0 to 1.
  set volume(double value);

  Widget view();
  Future<void> dispose();
}
