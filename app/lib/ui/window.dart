/// The window on a computer, the whole screen on a phone or tablet.
// The package's new interface is only months old; the one before still works. Only this file uses it.
// ignore_for_file: deprecated_member_use
library;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:window_manager/legacy.dart';

import 'theme.dart';

/// A television: a remote with arrows, OK and Back, seen from the sofa. Known before the first screen.
bool tv = false;

/// A phone, a tablet or a television: no window, and other apps come in front.
bool get touch => defaultTargetPlatform == TargetPlatform.android || defaultTargetPlatform == TargetPlatform.iOS;

class _Closing with WindowListener {
  _Closing(this.onClose);
  final VoidCallback onClose;

  @override
  void onWindowClose() {
    onClose();
    windowManager.destroy();
  }
}

abstract final class AppWindow {
  static const _screen = MethodChannel('boxdeck/screen');
  static bool _awake = false, _opened = false, _full = false;

  static bool get _phone {
    final view = WidgetsBinding.instance.platformDispatcher.views.first;
    return view.physicalSize.shortestSide / view.devicePixelRatio < 600;
  }

  /// Asks Android whether this is a television.
  static Future<bool> isTv() async {
    if (defaultTargetPlatform != TargetPlatform.android) return false;
    try {
      return await _screen.invokeMethod<bool>('tv') ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<void> open({required VoidCallback onClose}) async {
    if (touch) return setFull(tv);
    _opened = true;
    await windowManager.ensureInitialized();
    windowManager.addListener(_Closing(onClose));
    await windowManager.setPreventClose(true); // so that onClose has its turn
    const options = WindowOptions(size: Size(1440, 860), minimumSize: Size(960, 580), center: true, title: 'BoxDeck TV', backgroundColor: Look.back,
        titleBarStyle: TitleBarStyle.hidden); // WindowBar instead
    await windowManager.waitUntilReadyToShow(options, () async {
      await windowManager.show();
      await windowManager.focus();
    });
  }

  static Future<void> setTitle(String title) async => touch ? null : await windowManager.setTitle(title);

  /// A phone is held upright for the lists, and turned for the whole picture; a tablet as one likes.
  static Future<void> setFull(bool on) async {
    _full = on;
    if (!touch) return windowManager.setFullScreen(on);
    await SystemChrome.setEnabledSystemUIMode(on ? SystemUiMode.immersiveSticky : SystemUiMode.edgeToEdge);
    if (tv) return; // it can't be turned
    await SystemChrome.setPreferredOrientations(on
        ? const [DeviceOrientation.landscapeLeft, DeviceOrientation.landscapeRight]
        : _phone ? const [DeviceOrientation.portraitUp] : const []);
  }

  /// The screen stays on while a channel plays.
  static Future<void> setAwake(bool on) async {
    if (on == _awake || defaultTargetPlatform != TargetPlatform.android) return;
    _awake = on;
    try {
      await _screen.invokeMethod<void>('awake', on);
    } on MissingPluginException {
      // the tests have no such screen
    }
  }
}

/// The window's own bar, in place of Windows' white one: nothing but its three buttons, over what is under it. The rest
/// of it moves the window. The picture says what is on, and the taskbar has the title.
class WindowBar extends StatelessWidget {
  const WindowBar({super.key});
  static const height = kWindowCaptionHeight;

  @override
  Widget build(BuildContext context) => SizedBox(
        height: height,
        // the tests have no window. Not const: the compiler refuses that
        child: !AppWindow._opened ? null : WindowCaption(brightness: Brightness.dark, backgroundColor: const Color(0x00000000)),
      );
}

/// What also moves the window when it is dragged, as its bar does; not in full screen.
class MovesWindow extends StatelessWidget {
  const MovesWindow({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) => AppWindow._opened && !AppWindow._full ? DragToMoveArea(child: child) : child;
}
