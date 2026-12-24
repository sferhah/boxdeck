/// The window, on a computer.
// The package's new interface is only months old; the one before still works. Only this file uses it.
// ignore_for_file: deprecated_member_use
library;

import 'package:flutter/widgets.dart';
import 'package:window_manager/legacy.dart';

import 'theme.dart';

abstract final class AppWindow {
  static Future<void> open() async {
    await windowManager.ensureInitialized();
    const options = WindowOptions(size: Size(1440, 860), minimumSize: Size(960, 580), center: true, title: 'BoxDeck', backgroundColor: Look.back);
    await windowManager.waitUntilReadyToShow(options, () async {
      await windowManager.show();
      await windowManager.focus();
    });
  }

  static Future<void> setTitle(String title) => windowManager.setTitle(title);
  static Future<void> setFull(bool on) => windowManager.setFullScreen(on);
}
