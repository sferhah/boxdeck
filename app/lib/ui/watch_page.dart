import 'dart:async';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../logins.dart';
import '../watch.dart';
import 'lists.dart';
import 'log_panel.dart';
import 'number.dart';
import 'press_back_again.dart';
import 'stage.dart';
import 'theme.dart';
import 'track.dart';
import 'window.dart';

class WatchPage extends StatefulWidget {
  const WatchPage(this.watch, this.place, {super.key, required this.onSwitch});
  final WatchController watch;
  final Place place;
  final VoidCallback onSwitch;

  @override
  State<WatchPage> createState() => _WatchPageState();
}

class _WatchPageState extends State<WatchPage> with TrackKeys {
  final _search = FocusNode(), _stage = GlobalKey(), _page = GlobalKey<ScaffoldState>();
  final _channels = GlobalKey<ChannelsPanelState>();
  bool _full = false, _lists = false;

  /// Android's Back was pressed with nothing left to close: once more leaves the app.
  bool _leaving = false;
  Timer? _stay;

  /// On a computer, as on a television: the lists are over the picture, which fills the window. Whether they are there.
  bool _over = true;

  /// The picture alone: the arrows change the channel.
  bool get _bare => touch ? _full : !_over;
  String _title = '';

  @override
  WatchController get watch => widget.watch;

  @override
  void initState() {
    super.initState();
    HardwareKeyboard.instance.addHandler(_key);
    FocusManager.instance.addEarlyKeyEventHandler(_number);
    watch.addListener(_changed);
    AppWindow.onFull = _fullChanged;
  }

  void _fullChanged(bool on) => on == _full ? null : setState(() => _full = on);

  @override
  void dispose() {
    HardwareKeyboard.instance.removeHandler(_key);
    FocusManager.instance.removeEarlyKeyEventHandler(_number);
    watch.removeListener(_changed);
    if (AppWindow.onFull == _fullChanged) AppWindow.onFull = null;
    _stay?.cancel();
    _search.dispose();
    AppWindow.setAwake(false);
    AppWindow.setTitle('BoxDeck TV');
    super.dispose();
  }

  void _changed() {
    if (!watch.isTrack) leaveBar(); // another channel
    final name = watch.current?.title, title = name == null ? 'BoxDeck TV' : '$name — BoxDeck TV';
    if (title != _title) AppWindow.setTitle(_title = title);
    AppWindow.setAwake(const [Phase.tuning, Phase.playing, Phase.reconnecting].contains(watch.phase));
  }

  Future<void> _setFull(bool on) async {
    if (on == _full) return;
    setState(() => _full = on);
    await AppWindow.setFull(on);
  }

  /// [find]: for the search, else the arrows start from the channel being watched.
  void _setOver(bool on, {bool find = false}) {
    if (on == _over) return;
    leaveBar();
    if (!on) FocusManager.instance.primaryFocus?.unfocus();
    setState(() => _over = on);
    if (on && !find) WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _channels.currentState?.focusPlaying() : null);
  }

  void _find() {
    if (touch) return _full ? null : _search.requestFocus();
    _setOver(true, find: true);
    WidgetsBinding.instance
      ..addPostFrameCallback((_) => mounted ? _search.requestFocus() : null)
      ..scheduleFrame();
  }

  /// One step back: from the search, the lists, the full screen; then the lists again.
  void _escape() {
    if (_search.hasFocus) return _search.unfocus();
    if (touch) return _full ? unawaited(_setFull(false)) : null;
    if (barSelected) return leaveBar();
    if (_over && watch.current != null) return _setOver(false);
    _full ? unawaited(_setFull(false)) : _setOver(true);
  }

  static final _arrows = {LogicalKeyboardKey.arrowLeft, LogicalKeyboardKey.arrowRight, LogicalKeyboardKey.arrowUp, LogicalKeyboardKey.arrowDown};
  static final _enter = {LogicalKeyboardKey.enter, LogicalKeyboardKey.numpadEnter};

  bool _numberKey(KeyEvent e) =>
      !_search.hasFocus && (digitOf(e) != null || watch.typed.isNotEmpty && (_enter.contains(e.logicalKey) || e.logicalKey == LogicalKeyboardKey.escape));

  /// A channel's number, Enter to go there at once, Esc to forget it. Before the lists get the key: Enter would choose there.
  KeyEventResult _number(KeyEvent e) {
    // over the picture these are the page's alone: [_key] has done what they do, and a button or the volume would take them too
    if (_bare && !touch && e is! KeyUpEvent && (_arrows.contains(e.logicalKey) || barSelected && _enter.contains(e.logicalKey) || watch.isTrack && e.logicalKey == LogicalKeyboardKey.space)) return KeyEventResult.handled;
    if (e is KeyUpEvent || !_numberKey(e)) return KeyEventResult.ignored;
    if (e is KeyRepeatEvent) return KeyEventResult.handled;
    final digit = digitOf(e);
    if (digit != null) {
      watch.type(digit);
    } else if (_enter.contains(e.logicalKey)) {
      unawaited(watch.goToNumber());
    } else {
      watch.forgetNumber();
    }
    return KeyEventResult.handled;
  }

  /// The keys that work everywhere but in the search. Arrows and Enter move in the lists; where there are
  /// none, up and down change the channel, left and Enter bring them, and right says what is on. Once it has selected a track's bar: see [TrackKeys].
  bool _key(KeyEvent e) {
    if (e is KeyUpEvent || _numberKey(e)) return false; // a number's: comes to _number next
    final key = e.logicalKey, typing = _search.hasFocus;
    if (key == LogicalKeyboardKey.escape) return e is KeyRepeatEvent ? true : _did(_escape);
    if (_bare && !touch && barSelected) {
      if (key == LogicalKeyboardKey.arrowLeft || key == LogicalKeyboardKey.arrowRight) return _did(() => skipOnBar(key, again: e is KeyRepeatEvent));
      if (_enter.contains(key)) {
        if (e is! KeyRepeatEvent) pauseOrGoOn();
        return _did(selectBar);
      }
    }
    if (_bare && !touch && key == (rtl ? LogicalKeyboardKey.arrowLeft : LogicalKeyboardKey.arrowRight)) {
      if (e is KeyRepeatEvent) return true;
      if (watch.isTrack) selectBar();
      return _did(watch.showInfo);
    }
    if (_bare && !touch && watch.isTrack && key == LogicalKeyboardKey.space) {
      return e is KeyRepeatEvent ? true : _did(pauseOrGoOn);
    }
    if (!touch && _bare && (key == (rtl ? LogicalKeyboardKey.arrowRight : LogicalKeyboardKey.arrowLeft) || _enter.contains(key))) {
      return e is KeyRepeatEvent ? true : _did(() => _setOver(true));
    }
    if (key == LogicalKeyboardKey.pageDown || _bare && key == LogicalKeyboardKey.arrowDown) return _did(() => watch.zap(1));
    if (key == LogicalKeyboardKey.pageUp || _bare && key == LogicalKeyboardKey.arrowUp) return _did(() => watch.zap(-1));
    if (key == LogicalKeyboardKey.f11) return _did(() => _setFull(!_full));
    final control = HardwareKeyboard.instance.isControlPressed, command = HardwareKeyboard.instance.isMetaPressed;
    // with both, F is a Mac's own full screen
    if (typing || control && command || (control || command) && key != LogicalKeyboardKey.keyF) return false;
    if (control || command) return _did(_find);
    if (key == LogicalKeyboardKey.keyF) return _did(() => _setFull(!_full));
    if (key == LogicalKeyboardKey.keyM) return _did(watch.toggleMute);
    if (key == LogicalKeyboardKey.keyB) return e is KeyRepeatEvent ? true : _did(watch.toggleFavourite);
    if (key == LogicalKeyboardKey.add || key == LogicalKeyboardKey.numpadAdd) return _did(() => watch.setVolume(watch.volume + .05));
    if (key == LogicalKeyboardKey.minus || key == LogicalKeyboardKey.numpadSubtract) return _did(() => watch.setVolume(watch.volume - .05));
    return false;
  }

  bool _did(void Function() action) {
    action();
    return true;
  }

  @override
  Widget build(BuildContext context) => PopScope(
        // a phone's back button. Android is told beforehand whether the app has a use for it: the open lists too
        canPop: !_full && !_lists && (_leaving || !hasBack),
        onPopInvokedWithResult: (left, _) => left ? null : _back(),
        child: Stack(fit: StackFit.expand, children: [_watching(), if (_leaving && !_full && !_lists) const PressBackAgain()]),
      );

  void _back() {
    if (_lists) return _page.currentState?.closeDrawer();
    if (_full) return unawaited(_setFull(false));
    _stay?.cancel();
    _stay = Timer(const Duration(seconds: 4), () => setState(() => _leaving = false));
    setState(() => _leaving = true);
  }

  Widget _watching() => Scaffold(
        key: _page,
        drawerEdgeDragWidth: 28,
        onDrawerChanged: (open) {
          if (open) _search.unfocus(); // else it gets the focus back when they go, and a phone's keyboard opens
          setState(() => _lists = open);
        },
        drawer: _full || !touch
            ? null
            : Drawer(
                backgroundColor: Look.panel,
                shape: const RoundedRectangleBorder(),
                child: SafeArea(
                  child: ListenableBuilder(
                    listenable: watch,
                    builder: (_, _) => ListsPanel(watch, widget.place, onSwitch: widget.onSwitch, onChosen: () => _page.currentState?.closeDrawer()),
                  ),
                ),
              ),
        body: ListenableBuilder(
          listenable: watch,
          builder: (context, _) {
            if (!touch) return LayoutBuilder(builder: (_, size) => _computer(size.maxWidth));
            final stage = Stage(watch, key: _stage, full: _full, onFull: () => _setFull(!_full));
            if (_full) return stage;
            return LayoutBuilder(
              builder: (_, size) => size.maxWidth < 900 ? (size.maxHeight < 480 && size.maxWidth > size.maxHeight ? stage : _upright(stage)) : SafeArea(child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                SizedBox(width: size.maxWidth < 1150 ? 200 : 244, child: ListsPanel(watch, widget.place, onSwitch: widget.onSwitch)),
                SizedBox(width: size.maxWidth < 1150 ? 300 : 360, child: ChannelsPanel(watch, _search, onFull: () => _setFull(true))),
                Expanded(child: _picture(stage)),
              ])),
            );
          },
        ),
      );

  Widget _computer(double width) {
    final lists = width < 1150 ? 200.0 : 244.0, panels = lists + (width < 1150 ? 300 : 360), over = _over ? panels : 0.0;
    return Stack(fit: StackFit.expand, children: [
      Stage(watch,
          key: _stage,
          full: _full,
          onFull: () => _setFull(!_full),
          over: over,
          onLists: () => _setOver(!_over),
          selected: barSelected,
          choice: watch.current == null ? null : _choices(watch)),
      if (watch.showLog)
        PositionedDirectional(top: WindowBar.height, end: 20, width: min(640, width - over - 40), child: LogPanel(watch)),
      AnimatedPositionedDirectional(
        duration: const Duration(milliseconds: 160),
        curve: Curves.easeOut,
        start: _over ? 0 : -panels,
        top: 0,
        bottom: 0,
        width: panels,
        child: ExcludeFocus(
          excluding: !_over,
          child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SizedBox(width: lists, child: ListsPanel(watch, widget.place, over: true, onSwitch: widget.onSwitch)),
            Expanded(child: ChannelsPanel(watch, _search, key: _channels, over: true, onFull: () => _setOver(false))),
          ]),
        ),
      ),
    ]);
  }

  /// A phone, or a tablet held upright: the picture, then the channels; the lists come from the side. (A phone that is
  /// just being turned has room for the picture only.)
  Widget _upright(Widget stage) {
    final typing = MediaQuery.viewInsetsOf(context).bottom > 0; // its keyboard leaves little room
    return SafeArea(
      bottom: false,
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        AspectRatio(aspectRatio: 16 / 9, child: stage),
        if (watch.current != null && !typing)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [Expanded(child: NowPlaying(watch, small: true)), FavouriteButton(watch)]),
              if (_choices(watch) case final choices?) ...[const SizedBox(height: 8), choices],
            ]),
          ),
        if (watch.showLog && !typing) LogPanel(watch),
        Expanded(child: ChannelsPanel(watch, _search, onFull: () => _setFull(true), onLists: () => _page.currentState?.openDrawer())),
      ]),
    );
  }

  Widget _picture(Widget stage) => Padding(
        padding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
        child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
          Flexible(
            child: AspectRatio(aspectRatio: 16 / 9, child: ClipRRect(borderRadius: BorderRadius.circular(14), child: stage)),
          ),
          if (watch.current != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(4, 18, 4, 4),
              child: LayoutBuilder(builder: (_, size) {
                final choice = _choices(watch);
                if (size.maxWidth >= 560 || choice == null) {
                  return Row(children: [Expanded(child: NowPlaying(watch)), const SizedBox(width: 8), FavouriteButton(watch), if (choice != null) ...[const SizedBox(width: 20), choice]]);
                }
                return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [Row(children: [Expanded(child: NowPlaying(watch)), FavouriteButton(watch)]), const SizedBox(height: 12), choice]);
              }),
            ),
          if (watch.showLog) LogPanel(watch),
        ]),
      );
}

/// The qualities, and under them the players; null if there is nothing to choose.
Widget? _choices(WatchController watch) => !watch.choosesQuality && !watch.choosesPlayer
    ? null
    : Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, spacing: 6, children: [
        if (watch.choosesQuality)
          _Choice([for (final q in watch.choices) (id: q.id, text: q.label.split(' ').first, tip: tr('Quality: {0}', [q.label]))], watch.usedQuality, watch.setQuality),
        if (watch.choosesPlayer) _Choice([for (final MapEntry(:key, :value) in watch.players.entries) (id: key, text: value, tip: null)], watch.player, watch.setPlayer),
      ]);

/// One of a few, side by side; smaller where there is no room for them (a narrow phone, large letters).
class _Choice extends StatelessWidget {
  const _Choice(this.all, this.chosen, this.onChosen);
  final List<({String id, String text, String? tip})> all;
  final String chosen;
  final void Function(String id) onChosen;

  @override
  Widget build(BuildContext context) => FittedBox(
        fit: BoxFit.scaleDown,
        child: Container(
          padding: const EdgeInsets.all(3),
          decoration: BoxDecoration(color: Look.raised, borderRadius: BorderRadius.circular(10)),
          child: Row(mainAxisSize: MainAxisSize.min, children: [for (final c in all) c.tip == null ? _button(c.id, c.text) : Tooltip(message: c.tip, child: _button(c.id, c.text))]),
        ),
      );

  Widget _button(String id, String text) => Material(
        color: id == chosen ? Look.accent : Colors.transparent,
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          borderRadius: BorderRadius.circular(8),
          onTap: () => onChosen(id),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 7),
            child: Text(text, style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: id == chosen ? const Color(0xFF07101F) : Look.muted)),
          ),
        ),
      );
}
