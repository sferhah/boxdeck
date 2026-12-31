/// The window on a computer, the whole screen on a phone or tablet.
// The package's new interface is only months old; the one before still works. Only this file uses it.
// ignore_for_file: deprecated_member_use
library;

import 'dart:async';
import 'dart:io';
import 'dart:ui' show AppExitResponse;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:nativeapi/nativeapi.dart' as native;
import 'package:window_manager/legacy.dart';

import '../i18n.dart';
import '../players/engine.dart';
import '../trace.dart';
import 'theme.dart';

/// A television: a remote with arrows, OK and Back, seen from the sofa. Known before the first screen.
bool tv = false;

/// An Apple TV. Its engine opens the keyboard by itself, when OK is pressed on a field that can already be written.
bool appleTv = Platform.operatingSystem == 'tvos';

/// A phone, a tablet or a television: no window, and other apps come in front.
bool get touch => defaultTargetPlatform == TargetPlatform.android || defaultTargetPlatform == TargetPlatform.iOS;

/// A Mac: its windows keep their own bar and buttons, so WindowBar isn't shown.
bool get mac => defaultTargetPlatform == TargetPlatform.macOS;

/// Android's Back: a phone's, a tablet's, a remote's.
bool get hasBack => tv || defaultTargetPlatform == TargetPlatform.android;

class _Closing with WindowListener {
  _Closing(this.onClose);
  final VoidCallback onClose;

  @override
  void onWindowClose() {
    onClose();
    AppWindow._endIfStuck();
    windowManager.destroy();
  }

  // a Mac's green button, and its menu
  @override
  void onWindowEnterFullScreen() => _changed(true);
  @override
  void onWindowLeaveFullScreen() => _changed(false);

  void _changed(bool full) {
    if (!mac) return;
    AppWindow._full = full;
    AppWindow.onFull?.call(full);
  }
}

abstract final class AppWindow {
  static const _screen = MethodChannel('boxdeck/screen');
  /// Apple TV's own keyboard is on the screen: the system says so.
  static bool keyboardOpen = false;
  /// A Mac's window went into full screen or left it, whoever asked for it.
  static void Function(bool full)? onFull;
  static AppLifecycleListener? _quit;
  static bool _awake = false, _opened = false, _full = false;

  /// A player that is stuck would keep the app from closing, for ever: it ends at once instead. Everything is saved by then.
  static void _endIfStuck() {
    if (PlayerEngine.stopping > 0) Process.killPid(pid, ProcessSignal.sigkill);
  }

  static bool get _phone {
    final view = WidgetsBinding.instance.platformDispatcher.views.first;
    return view.physicalSize.shortestSide / view.devicePixelRatio < 600;
  }

  /// Asks Android whether this is a television.
  static Future<bool> isTv() async {
    if (appleTv) return true;
    if (defaultTargetPlatform != TargetPlatform.android) return false;
    try {
      return await _screen.invokeMethod<bool>('tv') ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<void> open({required VoidCallback onClose}) async {
    if (appleTv) _screen.setMethodCallHandler((call) async => call.method == 'keyboard' ? keyboardOpen = call.arguments == true : null);
    if (touch) return setFull(tv);
    _opened = true;
    await windowManager.ensureInitialized();
    windowManager.addListener(_Closing(onClose));
    await windowManager.setPreventClose(true); // so that onClose has its turn
    if (mac) { // Quit, in its menu, doesn't close the window first
      _quit ??= AppLifecycleListener(onExitRequested: () async {
        onClose();
        _endIfStuck();
        return AppExitResponse.exit;
      });
    }
    final options = WindowOptions(size: const Size(1440, 860), minimumSize: const Size(960, 580), center: true, title: 'BoxDeck TV', backgroundColor: Look.back,
        titleBarStyle: mac ? TitleBarStyle.normal : TitleBarStyle.hidden); // WindowBar instead
    await windowManager.waitUntilReadyToShow(options, () async {
      await windowManager.show();
      await windowManager.focus();
    });
  }

  /// Where the mouse is in the window, asked to Windows: over the maximise button (its own, for the choice of layouts)
  /// and the edge that resizes, it tells the app that the mouse has left. Replaced by the tests.
  static Offset? Function() mouse = _mouse;

  static Offset? _mouse() {
    final content = _opened ? native.WindowManager.instance.getCurrent()?.contentBounds : null;
    if (content == null) return null;
    final at = native.DisplayManager.instance.getCursorPosition();
    return Offset(at.x - content.x, at.y - content.y);
  }

  static bool mouseIn(Rect area) => switch (mouse()) { final at? => area.contains(at), null => false };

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

  /// Opens a page of the internet in the browser; false where there is none, as on a television. Replaced by the tests.
  static Future<bool> Function(String page) browse = _browse;

  static Future<bool> _browse(String page) async {
    if (tv) return false;
    try {
      if (defaultTargetPlatform == TargetPlatform.windows || defaultTargetPlatform == TargetPlatform.linux) {
        await Process.start(defaultTargetPlatform == TargetPlatform.windows ? 'explorer.exe' : 'xdg-open', [page], mode: ProcessStartMode.detached);
        return true;
      }
      return await _screen.invokeMethod<bool>('browse', page) ?? false;
    } on Object catch (e) {
      trace('the browser can\'t be opened: $e');
      return false;
    }
  }

  /// The screen stays on, and a computer doesn't go to sleep, while a channel plays.
  static Future<void> setAwake(bool on) async {
    if (on == _awake) return;
    _awake = on;
    try {
      await _screen.invokeMethod<void>('awake', on);
    } on MissingPluginException {
      // the tests have no such screen
    }
  }
}

/// Apple TV counts 1920 points across, where Android TV counts 960: the television's screens are drawn for the second.
class TvSized extends StatelessWidget {
  const TvSized({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) {
    if (!appleTv) return child;
    final screen = MediaQuery.of(context), by = screen.size.width / 960;
    return FittedBox(
      child: SizedBox.fromSize(
        size: screen.size / by,
        child: MediaQuery(
          data: screen.copyWith(
              size: screen.size / by,
              devicePixelRatio: screen.devicePixelRatio * by,
              padding: screen.padding / by,
              viewPadding: screen.viewPadding / by,
              viewInsets: screen.viewInsets / by),
          child: child,
        ),
      ),
    );
  }
}

/// The window's own bar, in place of Windows' white one: nothing but its three buttons, over what is under it. The rest
/// of it moves the window. The picture says what is on, and the taskbar has the title.
class WindowBar extends StatefulWidget {
  const WindowBar({super.key});
  static const height = kWindowCaptionHeight;

  @override
  State<WindowBar> createState() => _WindowBarState();
}

class _WindowBarState extends State<WindowBar> {
  static const _button = 46.0;

  /// The mouse is on the maximise button: looked at while it is, since nobody tells when it leaves.
  Timer? _maximise;

  void _enter() => setState(() {
        _maximise ??= Timer.periodic(const Duration(milliseconds: 100), (timer) {
          final box = context.findRenderObject()! as RenderBox;
          final at = box.localToGlobal(Offset(rtl ? _button : box.size.width - 2 * _button, 0)); // the buttons are mirrored too
          if (AppWindow.mouseIn(Rect.fromLTWH(at.dx, at.dy, _button, WindowBar.height))) return;
          timer.cancel();
          setState(() => _maximise = null);
        });
      });

  @override
  void dispose() {
    _maximise?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox(
        height: WindowBar.height,
        child: Stack(children: [
          PositionedDirectional(
            end: _button,
            width: _button,
            top: 0,
            bottom: 0,
            child: ColoredBox(color: _maximise == null ? const Color(0x00000000) : const Color(0x1FFFFFFF)),
          ),
          // the tests have no window. Not const: the compiler refuses that
          if (AppWindow._opened) WindowCaption(brightness: Brightness.dark, backgroundColor: const Color(0x00000000)),
          PositionedDirectional(
            end: _button,
            width: _button,
            top: 0,
            bottom: 0,
            child: MouseRegion(opaque: false, hitTestBehavior: HitTestBehavior.translucent, onEnter: (_) => _enter()),
          ),
        ]),
      );
}

/// What also moves the window when it is dragged, as its bar does; not in full screen.
class MovesWindow extends StatelessWidget {
  const MovesWindow({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) => AppWindow._opened && !AppWindow._full ? DragToMoveArea(child: child) : child;
}
