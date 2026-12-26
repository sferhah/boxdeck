import 'dart:async';
import 'dart:io';
import 'dart:ui';

import 'package:material_ui/material_ui.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'logins.dart';
import 'players/engine.dart';
import 'ui/connect_page.dart';
import 'ui/theme.dart';
import 'ui/tv_page.dart';
import 'ui/watch_page.dart';
import 'ui/window.dart';
import 'trace.dart';
import 'watch.dart';

/// Arguments, to try things: --player=media_kit (fvp otherwise), --receiver="ADDRESS USER", --muted, --tv (a television's screens).
Future<void> main(List<String> args) async {
  WidgetsFlutterBinding.ensureInitialized();
  String? given(String name) => args.where((a) => a.startsWith('--$name=')).firstOrNull?.substring(name.length + 3);
  final settings = await SharedPreferences.getInstance();
  try {
    final folder = await getApplicationSupportDirectory();
    appLog.open(File('${folder.path}${Platform.pathSeparator}log.txt'));
  } on Object catch (e) {
    trace('no log file: $e');
  }
  trace('BoxDeck TV $appVersion on ${Platform.operatingSystem} ${Platform.operatingSystemVersion}');
  final shown = FlutterError.onError;
  FlutterError.onError = (e) {
    trace('error: ${e.exceptionAsString()}\n${e.stack}');
    shown?.call(e);
  };
  PlatformDispatcher.instance.onError = (e, stack) {
    trace('error: $e\n$stack');
    return true;
  };
  tv = args.contains('--tv') || await AppWindow.isTv();
  if (tv) {
    trace('a television');
    // Flutter takes it for a phone, and wouldn't show where the remote is
    FocusManager.instance.highlightStrategy = FocusHighlightStrategy.alwaysTraditional;
  }
  final logins = Logins(settings);
  await logins.load();
  HttpOverrides.global = TrustedCertificates(logins);
  unawaited(AppWindow.open(onClose: appLog.close));
  runApp(BoxDeckApp(settings, logins, player: given('player') ?? 'fvp', receiver: given('receiver'), muted: args.contains('--muted')));
}

class BoxDeckApp extends StatefulWidget {
  const BoxDeckApp(this.settings, this.logins, {super.key, required this.player, this.receiver, this.muted = false});
  final SharedPreferences settings;
  final Logins logins;
  final String player;
  final String? receiver;
  final bool muted;

  @override
  State<BoxDeckApp> createState() => _BoxDeckAppState();
}

class _BoxDeckAppState extends State<BoxDeckApp> {
  WatchController? _watch;
  Place? _place, _again;
  AppLifecycleListener? _life;

  @override
  void initState() {
    super.initState();
    // a computer's window plays on when it is minimised
    if (touch) _life = AppLifecycleListener(onHide: () => _watch?.leave(), onShow: () => _watch?.comeBack());
    final given = widget.receiver == null ? null : Place.read(widget.receiver!);
    final place = given ?? widget.logins.places.firstOrNull;
    if (place != null) _start(place);
  }

  @override
  void dispose() {
    _life?.dispose();
    super.dispose();
  }

  void _start(Place place) {
    final watch = WatchController(widget.logins.api(place), PlayerEngine.create(widget.player), widget.settings, place: '$place');
    if (widget.muted) {
      watch.muted = true;
      watch.engine.volume = 0;
    }
    watch.onShutOut = () => watch == _watch ? _leave(again: place) : null;
    unawaited(watch.start());
    _watch = watch;
    _place = place;
  }

  void _connected(Place place) {
    if (widget.receiver == null) unawaited(widget.logins.opened(place));
    setState(() => _start(place));
  }

  /// To the first screen, to choose another user or receiver; [again]: the one to ask for a password.
  void _leave({Place? again}) {
    final old = _watch;
    setState(() {
      _watch = null;
      _again = again;
    });
    WidgetsBinding.instance.addPostFrameCallback((_) => old?.dispose());
  }

  /// On a computer, with the window's buttons; the watching screen has its own.
  Widget _framed(Widget page) => touch ? page : Stack(children: [page, const Positioned(top: 0, left: 0, right: 0, child: WindowBar())]);

  @override
  Widget build(BuildContext context) {
    final watch = _watch;
    return MaterialApp(
      title: 'BoxDeck TV',
      debugShowCheckedModeBanner: false,
      theme: Look.theme(tv: tv),
      home: watch == null
          ? _framed(ConnectPage(widget.logins, again: _again, onConnected: _connected))
          : tv
              ? _framed(TvPage(watch, _place!, key: ObjectKey(watch), onSwitch: _leave))
              : WatchPage(watch, _place!, key: ObjectKey(watch), onSwitch: _leave),
    );
  }
}
