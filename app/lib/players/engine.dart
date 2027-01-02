/// What the app needs from a video library: the rest of the app knows nothing else about it.
library;

import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'av_engine.dart';
import 'exo_engine.dart';
import 'fvp_engine.dart';
import 'media_kit_engine.dart';
import 'vlc_engine.dart';

abstract class PlayerEngine {
  /// The players to choose from on this system, by what the settings and the arguments call them, and their names on the screen. The first is the
  /// one it starts with.
  static Map<String, String> get names => {
    if (defaultTargetPlatform == TargetPlatform.android) 'exoplayer': 'ExoPlayer',
    'fvp': 'fvp',
    // on Linux its library is left out (linux/CMakeLists.txt)
    if (defaultTargetPlatform != TargetPlatform.linux) 'media_kit': 'media_kit',
    if (appleTv) 'avplayer': 'AVPlayer',
    if (appleTv || defaultTargetPlatform == TargetPlatform.android) 'vlc': 'VLC',
  };

  /// Flutter takes it for an iPhone.
  static bool appleTv = Platform.operatingSystem == 'tvos';
  static PlayerEngine create(String name) => switch (name) {
        'media_kit' => MediaKitEngine(),
        'exoplayer' => ExoEngine(),
        'avplayer' => AvEngine(),
        'vlc' => VlcEngine(),
        _ => FvpEngine(),
      };

  /// Corrects interlaced pictures (1080i in Original), whose moving parts have small teeth otherwise, where that costs next to
  /// nothing: media_kit only (interlaced.dart). fvp has a switch of its own. README, "Interlaced channels".
  static bool deinterlace = true;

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

  /// How many a second the stream says it has; 0: it doesn't say.
  double get rate => 0;

  /// What makes the pictures is stuck: from the next [open] on, the processor makes those of this kind. False if it did already.
  bool leaveChip() => false;

  /// It has said that it can't show pictures here, whatever the stream: only its sound goes on.
  bool get blind => false;

  /// It takes a live stream only in pieces (cutter.dart).
  bool get inPieces => false;

  /// How the player is doing, for the log.
  String get state => 'at $position ms';

  /// Whether what plays has an end. Then [onEnded] is called once it is played to there; else as soon as nothing more comes.
  bool Function() hasEnd = () => false;

  /// How long the whole of it is, in milliseconds; 0: not known. Of a live channel it means nothing: see [hasEnd].
  int get length => 0;

  /// Goes to a place of what has an end; done once it is there.
  Future<void> seek(int ms) async {}

  /// Waits where it is, or goes on. Only for what has an end.
  set held(bool on) {}

  /// [from]: where to start, in milliseconds, in what has an end.
  Future<void> open(String url, {int from = 0});
  Future<void> stop();

  /// From 0 to 1.
  set volume(double value);

  Widget view();
  Future<void> dispose();
}
