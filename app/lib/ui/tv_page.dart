import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../logins.dart';
import '../models.dart';
import '../watch.dart';
import 'log_panel.dart';
import 'logo.dart';
import 'number.dart';
import 'stage.dart';
import 'press_back_again.dart';
import 'privacy.dart';
import 'theme.dart';
import 'track.dart';
import 'window.dart';

/// Where the remote is. The settings take the place of the lists and the channels; [gear], above the lists, opens them.
enum _Column { settings, gear, lists, channels }

/// On a television, with its remote only: the picture fills the screen, and the lists come over it.
///
/// In the lists, where it starts: the arrows move, OK plays a channel, and once more puts the lists away; right does
/// both at once; Back twice leaves the app.
/// In a language written from right to left, all of it is mirrored, left and right too.
/// The settings are out of the way of who only watches: left of the lists is their button, and OK opens them.
/// Full screen: up and down change the channel, OK, left and Back show the channels, right says what is on.
/// In a recording or a song, right also selects its bar: until it goes, left and right are its own, and OK pauses. See [TrackKeys].
/// Everywhere, play/pause stops the channel and starts it again (Google asks for it); OK does too, once it is paused.
/// Everywhere, OK held down makes the channel a favourite, or no longer one; so OK alone acts when it is let go.
/// Everywhere, a channel's number plays it, after a moment or with OK; Back forgets the number.
class TvPage extends StatefulWidget {
  const TvPage(this.watch, this.place, {super.key, required this.onSwitch});
  final WatchController watch;
  final Place place;
  final VoidCallback onSwitch;

  @override
  State<TvPage> createState() => _TvPageState();
}

class _TvPageState extends State<TvPage> with TrackKeys {
  static const _listHeight = 44.0, _channelHeight = 60.0, _sectionHeight = 36.0;
  static const _edge = EdgeInsets.symmetric(horizontal: 40, vertical: 24); // some televisions cut the borders

  final _listScroll = ScrollController(), _channelScroll = ScrollController(), _remote = FocusNode();

  /// The column the arrows move in; null: full screen.
  _Column? _open = _Column.channels;

  /// The line chosen among the lists, and among the settings; and the channel, by its reference: the list is read
  /// again now and then.
  int _line = 0, _option = 0;
  String? _channel;

  bool _info = false, _offered = false, _privacy = false;
  Timer? _hide;

  /// Back was pressed in the lists: once more leaves the app.
  bool _leaving = false;
  Timer? _stay;
  String? _shown;
  Phase? _phase;
  late int _touched = widget.watch.touched;

  /// OK is down, on a channel: for this long, it is about the favourites.
  static const _long = Duration(milliseconds: 600);
  Timer? _held;

  /// What was just done, in place of what OK held down does.
  String? _done;
  Timer? _doneGoes;

  @override
  WatchController get watch => widget.watch;

  List<({IconData icon, String Function() text, VoidCallback run})> get _options => [
    if (watch.choosesQuality) (icon: Icons.high_quality_rounded, text: _quality, run: _nextQuality),
    if (watch.choosesPlayer) (icon: Icons.smart_display_outlined, text: () => watch.players[watch.player] ?? watch.player, run: _nextPlayer),
    (icon: Icons.swap_horiz_rounded, text: () => tr('Another user or server'), run: widget.onSwitch),
    (icon: Icons.article_outlined, text: () => watch.showLog ? tr('Hide the log') : tr('Show the log'), run: watch.toggleLog),
    (icon: Icons.privacy_tip_outlined, text: () => tr('Privacy'), run: () => setState(() => _privacy = !_privacy)),
  ];

  @override
  void initState() {
    super.initState();
    watch.addListener(_changed);
    _changed();
    // not autofocus: it does nothing while the screen before still has the focus
    WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _remote.requestFocus() : null);
  }

  @override
  void dispose() {
    watch.removeListener(_changed);
    for (final t in [_hide, _stay, _held, _doneGoes]) {
      t?.cancel();
    }
    AppWindow.setAwake(false);
    _listScroll.dispose();
    _channelScroll.dispose();
    _remote.dispose();
    super.dispose();
  }

  String _quality() => tr('Quality: {0}', [watch.choices.where((q) => q.id == watch.usedQuality).firstOrNull?.label ?? watch.quality]);

  void _nextQuality() {
    final all = watch.choices;
    if (all.isNotEmpty) watch.setQuality(all[(all.indexWhere((q) => q.id == watch.usedQuality) + 1) % all.length].id);
  }

  void _nextPlayer() {
    final all = [...watch.players.keys];
    watch.setPlayer(all[(all.indexOf(watch.player) + 1) % all.length]);
  }

  void _changed() {
    if (!watch.isTrack) leaveBar(); // another channel
    final channel = watch.current?.ref;
    if (channel != _shown) _done = null;
    // another channel says its name, and once more when its picture comes
    if (channel != _shown || watch.phase == Phase.playing && _phase == Phase.tuning) {
      if (channel != null) _say();
    }
    if (_touched != watch.touched) {
      _touched = watch.touched;
      _say();
    }
    if (_open != null && channel != null && channel != _shown && channel != _channel) {
      // chosen by its number: the lists follow
      _channel = channel;
      _line = watch.lists.indexWhere((b) => b.id == watch.list).clamp(0, 1 << 30);
      _follow(jump: true);
    }
    // no server, no lists: another one can still be chosen
    if (watch.lists.isEmpty && watch.trouble != null && (_open == _Column.lists || _open == _Column.channels)) _open = _Column.gear;
    _shown = channel;
    _phase = watch.phase;
    AppWindow.setAwake(const [Phase.tuning, Phase.playing, Phase.reconnecting].contains(watch.phase));
    if (!_offered && watch.lists.isNotEmpty && !watch.loadingList) {
      _offered = true;
      // on the last channel; the first time there is none, and the lists are the way to one
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _open != null && _open != _Column.settings) _show(watch.current == null ? _Column.lists : _Column.channels, afresh: true);
      });
    }
  }

  void _say() {
    _hide?.cancel();
    _hide = Timer(const Duration(seconds: 5), () => setState(() => _info = false));
    _info = true;
  }

  // ---------------------------------------------------------------- moving

  void _show(_Column column, {bool afresh = false}) => setState(() {
        leaveBar();
        if (_open == null || afresh) {
          _line = watch.lists.indexWhere((b) => b.id == watch.list).clamp(0, 1 << 30);
          _channel = watch.current?.ref;
        }
        _open = column;
        _follow(jump: true);
      });

  /// From the settings or their button, to the list one was on.
  void _toLists() {
    setState(() => _open = watch.lists.isEmpty ? _Column.gear : _Column.lists);
    _follow(jump: true); // they were not on the screen
  }

  void _close() => setState(() {
        _open = null;
        _stop();
      });

  void _stop() {
    _stay?.cancel();
    _leaving = false;
  }

  /// From the picture to the lists; from there out of the app, but not by one press too many.
  void _back() {
    if (watch.typed.isNotEmpty) return watch.forgetNumber();
    if (_open == null && barSelected) {
      _info = false;
      return leaveBar();
    }
    if (_open == null) return _show(_Column.channels);
    if (_open == _Column.settings || _open == _Column.gear && watch.lists.isNotEmpty) return _toLists();
    _stay?.cancel();
    _stay = Timer(const Duration(seconds: 4), () => setState(() => _leaving = false));
    setState(() => _leaving = true);
  }

  /// The chosen channel, or the first one where it isn't in the list.
  int _at(List<Entry> shown) {
    final at = shown.indexWhere((e) => e is Channel && e.ref == _channel);
    return at >= 0 ? at : shown.indexWhere((e) => e is Channel);
  }

  void _move(int step, {required bool again}) {
    // held down, it stops at the end; pressed there once more, it goes round
    int moved(int from, int count) => again || step.abs() > 1 ? (from + step).clamp(0, count - 1) : (from + step) % count;
    if (_open == _Column.settings) {
      _option = moved(_chosenOption, _options.length);
      _privacy = false;
    } else if (_open == _Column.gear) {
      if (step > 0 && watch.lists.isNotEmpty) _open = _Column.lists;
    } else if (_open == _Column.lists) {
      if (watch.lists.isEmpty) return;
      _line = moved(_line, watch.lists.length);
    } else {
      final channels = watch.shown.whereType<Channel>().toList();
      if (channels.isEmpty) return;
      final at = channels.indexWhere((c) => c.ref == _channel);
      _channel = channels[moved(at < 0 ? 0 : at, channels.length)].ref;
      _done = null;
    }
    setState(() {});
    _follow(jump: again);
  }

  /// Keeps the chosen line in the middle, so one sees where one is going.
  void _follow({bool jump = false}) => WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || _open == null) return;
        if (_line < watch.lists.length) _bring(_listScroll, _line * _listHeight, _listHeight, jump);
        final shown = watch.shown, at = _at(shown);
        if (at < 0) return;
        _bring(_channelScroll, shown.take(at).fold(0.0, (y, e) => y + _height(e)), _channelHeight, jump);
      });

  static double _height(Entry e) => e is Section ? _sectionHeight : _channelHeight;

  void _bring(ScrollController scroll, double top, double height, bool jump) {
    if (!scroll.hasClients) return;
    final view = scroll.position, to = (top - (view.viewportDimension - height) / 2).clamp(0.0, view.maxScrollExtent);
    if (jump) return scroll.jumpTo(to);
    unawaited(scroll.animateTo(to, duration: const Duration(milliseconds: 140), curve: Curves.easeOut));
  }

  Future<void> _openList(ChannelList b) async {
    if (b.id != watch.list || watch.trouble != null) {
      final opened = watch.openList(b.id);
      setState(() {
        _open = _Column.channels;
        _channel = watch.current?.ref;
      });
      await opened;
      if (!mounted) return;
    }
    setState(() => _open = _open == null ? null : _Column.channels);
    _follow(jump: true);
  }

  void _choose() {
    if (_open == _Column.gear) {
      return setState(() {
        _option = 0;
        _privacy = false;
        _open = _Column.settings;
      });
    }
    if (_open == _Column.settings) return _options[_chosenOption].run();
    if (_open == _Column.lists) {
      if (_line < watch.lists.length) unawaited(_openList(watch.lists[_line]));
      return;
    }
    final shown = watch.shown, at = _at(shown);
    if (at < 0) return;
    final channel = shown[at] as Channel;
    // the channel being watched: full screen; one that failed or is paused is started again
    if (channel.ref == watch.current?.ref && !const [Phase.failed, Phase.idle, Phase.paused, Phase.ended].contains(watch.phase)) return _close();
    _channel = channel.ref;
    watch.play(channel);
  }

  /// The channel OK is about: the highlighted one, or the one being watched.
  Channel? get _meant {
    if (_open == null) return watch.current;
    final shown = watch.shown, at = _open == _Column.channels ? _at(shown) : -1;
    return at < 0 ? null : shown[at] as Channel;
  }

  void _press() {
    if (_open != null) {
      _choose();
    } else if (barSelected) {
      pauseOrGoOn();
      selectBar();
    } else if (const [Phase.failed, Phase.paused, Phase.ended].contains(watch.phase)) {
      watch.tryAgain();
    } else {
      _show(_Column.channels);
    }
  }

  void _favourite() {
    final channel = _meant;
    if (channel == null) return;
    if (_open != null && watch.list == WatchController.favourites) {
      // it goes from this list: the remote is then on the next one, or on the one before
      final all = watch.shown.whereType<Channel>().toList(), at = all.indexWhere((c) => c.ref == channel.ref);
      _channel = (at + 1 < all.length ? all[at + 1] : at > 0 ? all[at - 1] : channel).ref;
    } else if (_open != null) {
      _channel = channel.ref;
    }
    _open == null ? watch.toggleFavourite() : watch.toggleFavourite(channel);
    _doneGoes?.cancel();
    _doneGoes = Timer(const Duration(seconds: 4), () => setState(() => _done = null));
    setState(() {
      _done = watch.isFavourite(channel) ? tr('Added to My favourites') : tr('Removed from My favourites');
      _line = watch.lists.indexWhere((b) => b.id == watch.list).clamp(0, 1 << 30); // their list may have come, or gone
      if (_open == null) _say();
    });
    _follow();
  }

  /// The quality goes away with the channel that had it.
  int get _chosenOption => _option.clamp(0, _options.length - 1);

  static final _ok = {LogicalKeyboardKey.select, LogicalKeyboardKey.enter, LogicalKeyboardKey.numpadEnter, LogicalKeyboardKey.gameButtonA};

  static final _media = {LogicalKeyboardKey.mediaPlayPause, LogicalKeyboardKey.mediaPlay, LogicalKeyboardKey.mediaPause, LogicalKeyboardKey.mediaStop};

  KeyEventResult _key(FocusNode _, KeyEvent e) {
    if (e is KeyUpEvent) {
      if (!_ok.contains(e.logicalKey) || !(_held?.isActive ?? false)) return KeyEventResult.ignored;
      _held!.cancel();
      _press();
      return KeyEventResult.handled;
    }
    final key = e.logicalKey, again = e is KeyRepeatEvent;
    if (!again) _held?.cancel(); // another key meanwhile
    if (key == LogicalKeyboardKey.goBack) return KeyEventResult.ignored; // comes by PopScope
    if (_leaving) setState(_stop); // another key: staying
    if (digitOf(e) case final digit?) {
      if (!again) watch.type(digit);
    } else if (watch.typed.isNotEmpty && _ok.contains(key)) {
      if (!again) unawaited(watch.goToNumber());
    } else if (key == LogicalKeyboardKey.escape || key == LogicalKeyboardKey.backspace) {
      if (!again) _back(); // with a keyboard
    } else if (_ok.contains(key)) {
      if (again) return KeyEventResult.handled; // held down since the screen before
      _meant == null ? _press() : _held = Timer(_long, _favourite);
    } else if (key == LogicalKeyboardKey.arrowUp || key == LogicalKeyboardKey.arrowDown) {
      final step = key == LogicalKeyboardKey.arrowDown ? 1 : -1;
      _open == null ? watch.zap(step) : _move(step, again: again);
    } else if (key == LogicalKeyboardKey.channelUp || key == LogicalKeyboardKey.channelDown) {
      final up = key == LogicalKeyboardKey.channelUp;
      _open == null ? watch.zap(up ? 1 : -1) : _move(up ? -7 : 7, again: again); // a page of the list
    } else if (key == LogicalKeyboardKey.pageUp || key == LogicalKeyboardKey.pageDown) {
      final step = key == LogicalKeyboardKey.pageDown ? 1 : -1;
      _open == null ? watch.zap(step) : _move(step * 7, again: again);
    } else if (watch.canSeek && (key == LogicalKeyboardKey.mediaRewind || key == LogicalKeyboardKey.mediaFastForward)) {
      watch.skip(key == LogicalKeyboardKey.mediaRewind ? -1 : 1, again: again);
    } else if (_open == null && barSelected && (key == LogicalKeyboardKey.arrowLeft || key == LogicalKeyboardKey.arrowRight)) {
      skipOnBar(key, again: again);
    } else if (key == (rtl ? LogicalKeyboardKey.arrowRight : LogicalKeyboardKey.arrowLeft)) {
      if (_open == null) {
        _show(_Column.channels);
      } else if (_open == _Column.channels) {
        _show(watch.lists.isEmpty ? _Column.gear : _Column.lists);
      } else if (_open == _Column.settings) {
        _toLists();
      } else if (_open == _Column.lists && !again) {
        setState(() => _open = _Column.gear); // held down, it stays in the lists
      }
    } else if (key == (rtl ? LogicalKeyboardKey.arrowLeft : LogicalKeyboardKey.arrowRight)) {
      if (_open == null) {
        if (watch.isTrack && !again) selectBar();
        setState(_say);
      } else if (_open == _Column.settings || _open == _Column.gear) {
        _toLists();
      } else if (_open == _Column.lists && _line < watch.lists.length) {
        unawaited(_openList(watch.lists[_line]));
      } else if (_open == _Column.channels && !again) {
        _choose(); // the highlighted channel, in full screen at once
        if (_open != null && watch.current != null) _close();
      }
    } else if (_media.contains(key)) {
      if (again) return KeyEventResult.handled;
      final paused = watch.phase == Phase.paused || watch.phase == Phase.ended;
      if (paused && (key == LogicalKeyboardKey.mediaPlay || key == LogicalKeyboardKey.mediaPlayPause)) {
        watch.tryAgain();
      } else if (!paused && key != LogicalKeyboardKey.mediaPlay) {
        watch.hold();
      }
    } else if (key == LogicalKeyboardKey.info) {
      setState(_say);
    } else if (key == LogicalKeyboardKey.contextMenu || key == LogicalKeyboardKey.guide) {
      _open == null ? _show(_Column.lists) : _close();
    } else {
      return KeyEventResult.ignored; // Back, the sound: the television's
    }
    return KeyEventResult.handled;
  }

  // ---------------------------------------------------------------- the screen

  @override
  Widget build(BuildContext context) => PopScope(
        canPop: _leaving,
        onPopInvokedWithResult: (left, _) => left ? null : _back(),
        child: Focus(
          focusNode: _remote,
          onKeyEvent: _key,
          child: Scaffold(
            backgroundColor: Colors.black,
            body: ListenableBuilder(
              listenable: watch,
              builder: (_, _) => Stack(fit: StackFit.expand, children: [
                watch.engine.view(),
                Padding(
                  padding: EdgeInsetsDirectional.only(start: _open == null ? 0 : _panelWidth),
                  child: StageStatus(watch, remote: true),
                ),
                if (watch.current != null) _bar(),
                if (watch.showLog)
                  Align(
                    alignment: AlignmentDirectional.topEnd,
                    child: Padding(padding: _edge, child: SizedBox(width: _open == null ? 480 : 250, child: LogPanel(watch, copy: false))),
                  ),
                _panel(),
                TypedNumber(watch),
                if (_leaving) const PressBackAgain(),
              ]),
            ),
          ),
        ),
      );

  static const _panelWidth = 640.0;

  Widget _bar() => AnimatedOpacity(
        opacity: (_info || barSelected || watch.isTrack && watch.phase == Phase.paused) && _open == null ? 1 : 0,
        duration: const Duration(milliseconds: 200),
        child: Align(
          alignment: Alignment.bottomCenter,
          child: Container(
            padding: _edge.copyWith(top: 70),
            decoration: const BoxDecoration(
                gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, stops: [0, .5, 1], colors: [Color(0x00000000), Color(0xA6000000), Color(0xEB000000)])),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Expanded(child: NowPlaying(watch, big: true)),
                const SizedBox(width: 24),
                _hint(watch.current),
              ]),
              if (watch.isTrack) TrackBar(watch, buttons: false, remote: true, selected: barSelected),
            ]),
          ),
        ),
      );

  /// What OK held down does, or has just done.
  Widget _hint(Channel? channel) {
    final starred = watch.isFavourite(channel);
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Icon(starred ? Icons.star_rounded : Icons.star_border_rounded, size: 17, color: starred ? favouriteColor : Look.muted),
      const SizedBox(width: 7),
      Flexible(
        child: Line(_done ?? (starred ? tr('Hold OK: remove from favourites') : tr('Hold OK: add to favourites')),
            style: TextStyle(fontSize: 13, color: _done == null ? const Color(0xFFAAB2BF) : Look.ink, fontWeight: _done == null ? FontWeight.w400 : FontWeight.w600)),
      ),
    ]);
  }

  Widget _panel() => AnimatedPositionedDirectional(
        duration: const Duration(milliseconds: 160),
        curve: Curves.easeOut,
        start: _open == null ? -_panelWidth : 0,
        top: 0,
        bottom: 0,
        width: _panelWidth,
        child: _open == _Column.settings ? _settings() : Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Container(width: 270, color: const Color(0xF50E1217), padding: const EdgeInsetsDirectional.fromSTEB(28, 24, 8, 20), child: _lists()),
          Expanded(child: Container(color: const Color(0xEB12161C), padding: const EdgeInsetsDirectional.fromSTEB(12, 24, 14, 0), child: _channels())),
        ]),
      );

  Widget _settings() => Container(
        color: const Color(0xF50E1217),
        padding: const EdgeInsetsDirectional.fromSTEB(28, 24, 28, 20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(10, 4, 10, 18),
            child: Row(children: [
              const Icon(Icons.settings_rounded, color: Look.accent, size: 24),
              const SizedBox(width: 12),
              Expanded(child: Line(tr('Settings'), style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700))),
            ]),
          ),
          for (final (i, o) in _options.indexed)
            SizedBox(
              height: 54,
              child: _Row(
                chosen: _chosenOption == i,
                child: Row(children: [
                  Icon(o.icon, size: 21, color: _chosenOption == i ? Colors.white : Look.muted),
                  const SizedBox(width: 14),
                  Expanded(child: Line(o.text(), style: const TextStyle(fontSize: 16.5))),
                ]),
              ),
            ),
          if (_privacy) const Padding(padding: EdgeInsets.fromLTRB(10, 16, 10, 0), child: PrivacyPanel()),
        ]),
      );

  /// Beside the app's name, which gives way to its own while the remote is on it.
  Widget _gear() => Container(
        width: 38,
        height: 38,
        decoration: BoxDecoration(color: _open == _Column.gear ? Look.chosen : null, borderRadius: BorderRadius.circular(9)),
        child: Icon(Icons.settings_rounded, size: 20, color: _open == _Column.gear ? Colors.white : Look.muted),
      );

  Widget _lists() => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsetsDirectional.fromSTEB(10, 0, 6, 12),
          child: Row(children: [
            const Icon(Icons.live_tv_rounded, color: Look.accent, size: 22),
            const SizedBox(width: 10),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Line(_open == _Column.gear ? tr('Settings') : widget.place.user.isEmpty ? 'BoxDeck TV' : widget.place.user, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                const VersionLine(),
              ]),
            ),
            _gear(),
          ]),
        ),
        Expanded(
          child: ListView.builder(
            controller: _listScroll,
            padding: EdgeInsets.zero,
            itemExtent: _listHeight,
            itemCount: watch.lists.length,
            itemBuilder: (_, i) {
              final b = watch.lists[i], here = b.id == watch.list, chosen = _open == _Column.lists && _line == i;
              return _Row(
                chosen: chosen,
                current: here,
                child: Row(children: [
                  Icon(drawn(b.icon).icon, size: 16, color: chosen ? Colors.white : drawn(b.icon).color ?? (here ? Look.accent : Look.faint)),
                  const SizedBox(width: 10),
                  Expanded(child: Line(b.title, style: TextStyle(fontSize: 14.5, fontWeight: here ? FontWeight.w600 : FontWeight.w400))),
                ]),
              );
            },
          ),
        ),
      ]);

  Widget _channels() {
    final shown = watch.shown, at = _at(shown), time = DateTime.now();
    final list = watch.lists.where((b) => b.id == watch.list).firstOrNull;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(10, 1, 10, 12),
        child: Line(list?.title ?? tr('Lists'), style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
      ),
      Expanded(
        child: shown.isEmpty
            ? Center(
                child: watch.loadingList
                    ? const SizedBox.square(dimension: 26, child: CircularProgressIndicator(strokeWidth: 2.4))
                    : Text(watch.trouble ?? tr('No channel of this list can be received'), textAlign: TextAlign.center, style: const TextStyle(fontSize: 15, color: Look.muted)))
            : ListView.builder(
                controller: _channelScroll,
                padding: EdgeInsets.zero,
                itemCount: shown.length,
                itemExtentBuilder: (i, _) => i >= shown.length ? null : _height(shown[i]),
                itemBuilder: (_, i) => switch (shown[i]) {
                  final Section s => Padding(
                      padding: const EdgeInsets.fromLTRB(10, 13, 10, 0),
                      child: Line(s.title.toUpperCase(), style: const TextStyle(fontSize: 12, color: Look.muted, fontWeight: FontWeight.w600, letterSpacing: .8)),
                    ),
                  final Channel c => _Row(
                      chosen: _open == _Column.channels && i == at,
                      current: c.ref == watch.current?.ref,
                      child: _channelLine(c, time, listIcon: list?.icon ?? '', chosen: _open == _Column.channels && i == at),
                    ),
                },
              ),
      ),
      if (at >= 0)
        Visibility.maintain( // the channels don't move when the remote goes to the lists
          visible: _open == _Column.channels,
          child: Padding(padding: const EdgeInsets.fromLTRB(10, 9, 10, 20), child: _hint(shown[at] as Channel)),
        ),
    ]);
  }

  Widget _channelLine(Channel c, DateTime time, {required String listIcon, required bool chosen}) => Row(children: [
        SizedBox(
          width: 34,
          child: Text('${c.number ?? ''}',
              style: TextStyle(fontSize: 13.5, color: chosen ? const Color(0xFFD6E2F7) : Look.muted, fontFeatures: const [FontFeature.tabularFigures()])),
        ),
        ChannelLogo(c, watch.api.base, width: 60, height: 40),
        const SizedBox(width: 12),
        Expanded(
          child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Expanded(child: Line(c.title, style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w600))),
              if (c.badge case final badge? when c.icon != listIcon) Padding(padding: const EdgeInsetsDirectional.only(start: 8), child: SourceBadge(badge, c.icon)),
              if (watch.isFavourite(c)) const FavouriteMark(size: 17),
            ]),
            if (c.now case final now?) ...[
              Line(now.title, style: TextStyle(fontSize: 12.5, color: chosen ? const Color(0xFFD6E2F7) : const Color(0xFFAAB2BF))),
              const SizedBox(height: 4),
              ProgressLine(now.progress(time), height: 2),
            ],
          ]),
        ),
      ]);
}

/// A line of a column: [chosen] by the remote (seen from the sofa), or [current], the one in use.
class _Row extends StatelessWidget {
  const _Row({required this.chosen, this.current = false, required this.child});
  final bool chosen, current;
  final Widget child;

  @override
  Widget build(BuildContext context) => Container(
        margin: const EdgeInsets.symmetric(vertical: 1.5),
        padding: const EdgeInsets.symmetric(horizontal: 10),
        decoration: BoxDecoration(
          color: chosen ? Look.chosen : current ? Look.selected : null,
          borderRadius: BorderRadius.circular(9),
        ),
        child: child,
      );
}
