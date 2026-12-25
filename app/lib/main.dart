import 'dart:async';
import 'dart:io';
import 'dart:ui';

import 'package:material_ui/material_ui.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'players/engine.dart';
import 'ui/connect_page.dart';
import 'ui/theme.dart';
import 'ui/watch_page.dart';
import 'ui/window.dart';
import 'trace.dart';
import 'watch.dart';

/// Arguments, to try things: --player=media_kit (fvp otherwise), --receiver=ADDRESS, --muted.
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
  trace('BoxDeck app $appVersion on ${Platform.operatingSystem} ${Platform.operatingSystemVersion}');
  final shown = FlutterError.onError;
  FlutterError.onError = (e) {
    trace('error: ${e.exceptionAsString()}\n${e.stack}');
    shown?.call(e);
  };
  PlatformDispatcher.instance.onError = (e, stack) {
    trace('error: $e\n$stack');
    return true;
  };
  unawaited(AppWindow.open(onClose: appLog.close));
  runApp(BoxDeckApp(settings, player: given('player') ?? 'fvp', receiver: given('receiver'), muted: args.contains('--muted')));
}

class BoxDeckApp extends StatefulWidget {
  const BoxDeckApp(this.settings, {super.key, required this.player, this.receiver, this.muted = false});
  final SharedPreferences settings;
  final String player;
  final String? receiver;
  final bool muted;

  @override
  State<BoxDeckApp> createState() => _BoxDeckAppState();
}

class _BoxDeckAppState extends State<BoxDeckApp> {
  WatchController? _watch;

  String get _address => widget.receiver ?? widget.settings.getString('receiver') ?? '';

  @override
  void initState() {
    super.initState();
    final base = parseAddress(_address);
    if (base != null) _start(base);
  }

  void _start(Uri base) {
    final watch = WatchController(BoxDeckApi(base), PlayerEngine.create(widget.player), widget.settings);
    if (widget.muted) {
      watch.muted = true;
      watch.engine.volume = 0;
    }
    unawaited(watch.start());
    _watch = watch;
  }

  void _connected(Uri base) {
    if (widget.receiver == null) unawaited(widget.settings.setString('receiver', '$base'));
    setState(() => _start(base));
  }

  void _disconnect() {
    final old = _watch;
    setState(() => _watch = null);
    WidgetsBinding.instance.addPostFrameCallback((_) => old?.dispose());
  }

  @override
  Widget build(BuildContext context) {
    final watch = _watch;
    return MaterialApp(
      title: 'BoxDeck',
      debugShowCheckedModeBanner: false,
      theme: Look.theme(),
      home: watch == null ? ConnectPage(address: _address, onConnected: _connected) : WatchPage(watch, key: ObjectKey(watch), onDisconnect: _disconnect),
    );
  }
}
