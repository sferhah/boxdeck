import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../logins.dart';
import '../watch.dart';
import 'lists.dart';
import 'log_panel.dart';
import 'stage.dart';
import 'theme.dart';
import 'window.dart';

class WatchPage extends StatefulWidget {
  const WatchPage(this.watch, this.place, {super.key, required this.onSwitch});
  final WatchController watch;
  final Place place;
  final VoidCallback onSwitch;

  @override
  State<WatchPage> createState() => _WatchPageState();
}

class _WatchPageState extends State<WatchPage> {
  final _search = FocusNode(), _stage = GlobalKey(), _page = GlobalKey<ScaffoldState>();
  bool _full = false, _lists = false;
  String _title = '';

  WatchController get watch => widget.watch;

  @override
  void initState() {
    super.initState();
    HardwareKeyboard.instance.addHandler(_key);
    watch.addListener(_changed);
  }

  @override
  void dispose() {
    HardwareKeyboard.instance.removeHandler(_key);
    watch.removeListener(_changed);
    _search.dispose();
    AppWindow.setAwake(false);
    super.dispose();
  }

  void _changed() {
    final name = watch.current?.title, title = name == null ? 'BoxDeck TV' : '$name — BoxDeck TV';
    if (title != _title) AppWindow.setTitle(_title = title);
    AppWindow.setAwake(const [Phase.tuning, Phase.playing, Phase.reconnecting].contains(watch.phase));
  }

  Future<void> _setFull(bool on) async {
    if (on == _full) return;
    setState(() => _full = on);
    await AppWindow.setFull(on);
  }

  /// The keys that work everywhere but in the search. Arrows and Enter move in the lists; in full screen, where
  /// there are none, up and down change the channel.
  bool _key(KeyEvent e) {
    if (e is KeyUpEvent) return false;
    final key = e.logicalKey, typing = _search.hasFocus;
    if (key == LogicalKeyboardKey.escape) {
      if (_full) _setFull(false);
      if (typing) _search.unfocus();
      return _full || typing;
    }
    if (key == LogicalKeyboardKey.pageDown || _full && key == LogicalKeyboardKey.arrowDown) return _did(() => watch.zap(1));
    if (key == LogicalKeyboardKey.pageUp || _full && key == LogicalKeyboardKey.arrowUp) return _did(() => watch.zap(-1));
    if (key == LogicalKeyboardKey.f11) return _did(() => _setFull(!_full));
    if (typing || HardwareKeyboard.instance.isControlPressed && key != LogicalKeyboardKey.keyF) return false;
    if (HardwareKeyboard.instance.isControlPressed) return _did(() => _full ? null : _search.requestFocus());
    if (key == LogicalKeyboardKey.keyF) return _did(() => _setFull(!_full));
    if (key == LogicalKeyboardKey.keyM) return _did(watch.toggleMute);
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
        canPop: !_full && !_lists,
        onPopInvokedWithResult: (left, _) => left ? null : _lists ? _page.currentState?.closeDrawer() : _setFull(false),
        child: _watching(),
      );

  Widget _watching() => Scaffold(
        key: _page,
        drawerEdgeDragWidth: 28,
        onDrawerChanged: (open) => setState(() => _lists = open),
        drawer: _full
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
              NowPlaying(watch, small: true),
              if (watch.qualities.isNotEmpty && !watch.current!.isIptv) ...[const SizedBox(height: 8), _Qualities(watch)],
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
                final choice = watch.qualities.isNotEmpty && !watch.current!.isIptv ? _Qualities(watch) : null;
                if (size.maxWidth >= 560 || choice == null) {
                  return Row(children: [Expanded(child: NowPlaying(watch)), if (choice != null) ...[const SizedBox(width: 20), choice]]);
                }
                return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [NowPlaying(watch), const SizedBox(height: 12), choice]);
              }),
            ),
          if (watch.showLog) LogPanel(watch),
        ]),
      );
}

class _Qualities extends StatelessWidget {
  const _Qualities(this.watch);
  final WatchController watch;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(3),
        decoration: BoxDecoration(color: Look.raised, borderRadius: BorderRadius.circular(10)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          for (final q in watch.qualities)
            Tooltip(
              message: 'Quality: ${q.label}',
              child: Material(
                color: q.id == watch.quality ? Look.accent : Colors.transparent,
                borderRadius: BorderRadius.circular(8),
                child: InkWell(
                  borderRadius: BorderRadius.circular(8),
                  onTap: () => watch.setQuality(q.id),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 7),
                    child: Text(q.label.split(' ').first,
                        style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: q.id == watch.quality ? const Color(0xFF07101F) : Look.muted)),
                  ),
                ),
              ),
            ),
        ]),
      );
}
