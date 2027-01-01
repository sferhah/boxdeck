import 'dart:async';
import 'dart:io';
import 'dart:ui';

import 'package:material_ui/material_ui.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'i18n.dart';
import 'logins.dart';
import 'players/engine.dart';
import 'players/fvp_engine.dart';
import 'ui/connect_page.dart';
import 'ui/theme.dart';
import 'ui/tv_page.dart';
import 'ui/update_card.dart';
import 'ui/watch_page.dart';
import 'ui/window.dart';
import 'trace.dart';
import 'updates.dart';
import 'watch.dart';

/// Arguments, to try things: --player=media_kit (the first of PlayerEngine.names otherwise), --decoders=FFmpeg (the processor only; see fvp_engine.dart),
/// --sound=PulseAudio (what plays the sound; same file),
/// --deinterlace (fvp: no teeth on what moves in 1080i, for more than one processor core), --deinterlace=no (media_kit: leaves the teeth),
/// --server="ADDRESS USER", --muted, --tv (a television's screens),
/// --version=0.9.0 (as if the app were that old, to see what it says of a newer one).
/// The player is chosen on the screen too, and remembered. --dart-define=player=media_kit, when it is built, is for who hasn't chosen.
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
  await loadTexts();
  trace('in $language');
  tv = args.contains('--tv') || await AppWindow.isTv();
  if (tv) {
    trace('a television');
    // Flutter takes it for a phone, and wouldn't show where the remote is
    FocusManager.instance.highlightStrategy = FocusHighlightStrategy.alwaysTraditional;
  }
  if (args.contains('--deinterlace')) {
    FvpEngine.deinterlace = true;
    FvpEngine.decoders = FvpEngine.deinterlacingDecoders;
  }
  if (given('deinterlace') == 'no') PlayerEngine.deinterlace = false;
  if (given('decoders') case final names?) FvpEngine.decoders = names.split(',');
  if (given('sound') case final names?) FvpEngine.sound = names.split(',');
  final logins = Logins(settings);
  await logins.load();
  HttpOverrides.global = TrustedCertificates(logins);
  unawaited(AppWindow.open(onClose: appLog.close));
  final version = given('version') ?? appVersion;
  final players = PlayerEngine.names, asked = given('player') ?? settings.getString('player') ?? const String.fromEnvironment('player');
  runApp(BoxDeckApp(settings, logins, player: players.containsKey(asked) ? asked : players.keys.first, server: given('server'), muted: args.contains('--muted'),
      updates: Updates(tv ? null : UpdateSource.here(), current: versionOf(version) == null ? appVersion : version)));
}

class BoxDeckApp extends StatefulWidget {
  const BoxDeckApp(this.settings, this.logins, {super.key, required this.player, required this.updates, this.server, this.muted = false});
  final SharedPreferences settings;
  final Logins logins;
  final String player; // until another one is chosen
  final String? server;
  final bool muted;
  final Updates updates;

  @override
  State<BoxDeckApp> createState() => _BoxDeckAppState();
}

class _BoxDeckAppState extends State<BoxDeckApp> with WidgetsBindingObserver {
  WatchController? _watch;
  Place? _place, _again;
  String? _player; // the one chosen, with the user before
  Uri? _from;
  AppLifecycleListener? _life;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    // a computer's window plays on when it is minimised
    if (touch) _life = AppLifecycleListener(onHide: () => _watch?.leave(), onShow: () => _watch?.comeBack());
    final given = widget.server == null ? null : Place.read(widget.server!);
    final place = given ?? widget.logins.places.firstOrNull;
    if (place != null) _start(place);
    unawaited(widget.updates.check());
  }

  /// Another language was chosen in the system's settings.
  @override
  void didChangeLocales(List<Locale>? locales) => unawaited(loadTexts().then((changed) => changed && mounted ? setState(() {}) : null));

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _life?.dispose();
    super.dispose();
  }

  void _start(Place place) {
    final player = _watch?.player ?? _player ?? widget.player;
    final watch = WatchController(widget.logins.api(place), PlayerEngine.create(player), widget.settings, place: '$place', player: player, players: PlayerEngine.names);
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
    if (widget.server == null) unawaited(widget.logins.opened(place));
    setState(() => _start(place));
  }

  /// To the first screen, to choose another user of this server, or another one; [again]: the one to ask for a password.
  void _leave({Place? again}) {
    _player = _watch?.player;
    final old = _watch, from = _place?.base, logins = widget.logins..group();
    setState(() {
      _watch = null;
      _again = again == null ? null : Place(logins.serverOf(again.base), again.user);
      _from = from == null ? null : logins.serverOf(from);
    });
    WidgetsBinding.instance.addPostFrameCallback((_) => old?.dispose());
  }

  /// On a computer, with the window's buttons; the watching screen has its own.
  Widget _framed(Widget page) => touch || mac ? page : Stack(children: [page, const Positioned(top: 0, left: 0, right: 0, child: WindowBar())]);

  @override
  Widget build(BuildContext context) {
    final watch = _watch;
    return MaterialApp(
      key: ValueKey(language),
      locale: locale,
      supportedLocales: [locale],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      title: 'BoxDeck TV',
      debugShowCheckedModeBanner: false,
      theme: Look.theme(tv: tv),
      builder: (_, page) => TvSized(child: UpdateCard(widget.updates, child: page!)),
      home: watch == null
          ? _framed(ConnectPage(widget.logins, again: _again, from: _from, onConnected: _connected))
          : tv
              ? _framed(TvPage(watch, _place!, key: ObjectKey(watch), onSwitch: _leave))
              : WatchPage(watch, _place!, key: ObjectKey(watch), onSwitch: _leave),
    );
  }
}
