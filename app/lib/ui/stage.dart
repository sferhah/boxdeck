import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../watch.dart';
import 'logo.dart';
import 'number.dart';
import 'theme.dart';
import 'track.dart';
import 'window.dart';

/// The picture, what is happening to it, and its controls, which hide while nobody moves the mouse.
class Stage extends StatefulWidget {
  const Stage(this.watch, {super.key, required this.full, required this.onFull, this.over, this.onLists, this.choice, this.selected = false});
  final WatchController watch;
  final bool full;
  final VoidCallback onFull;

  /// On a computer the picture fills the window, and the lists come over it: how much of its left they hide.
  final double? over;

  /// Shows those lists, or puts them away: a click on the picture does it too.
  final VoidCallback? onLists;

  /// The arrows are the time bar's: the controls stay meanwhile.
  final bool selected;

  /// The choice of quality, among the controls.
  final Widget? choice;

  /// Nothing beside or under the picture: the controls say what is on.
  bool get alone => full || over != null;

  @override
  State<Stage> createState() => _StageState();
}

class _StageState extends State<Stage> {
  bool _controls = false;
  Timer? _hide;
  String? _channel;
  bool _starred = false;
  late int _touched;

  WatchController get watch => widget.watch;

  @override
  void initState() {
    super.initState();
    _touched = watch.touched;
  }

  void _show([Duration time = const Duration(seconds: 3)]) {
    _hide?.cancel();
    _hide = Timer(time, _rest);
    if (!_controls) setState(() => _controls = true);
  }

  /// The mouse no longer moves: the controls go, but not from under it when it is on the window's buttons.
  void _rest() {
    if (!mounted) return;
    if (_onTop || widget.selected || watch.isTrack && watch.phase == Phase.paused) {
      _hide = Timer(const Duration(seconds: 2), _rest);
    } else {
      setState(() => _controls = false);
    }
  }

  bool get _onTop =>
      !mac && widget.over != null && !widget.full && AppWindow.mouseIn(Rect.fromLTWH(rtl ? 0 : widget.over!, 0, context.size!.width - widget.over!, WindowBar.height));

  void _exit() {
    if (widget.full) return;
    if (_onTop) return _show(); // Windows says so over its own button and edge
    setState(() => _controls = false);
  }

  /// A finger shows the controls, and puts them away.
  void _tap() {
    widget.onLists?.call();
    if (!touch || !_controls) return _show();
    _hide?.cancel();
    setState(() => _controls = false);
  }

  @override
  void didUpdateWidget(Stage old) {
    super.didUpdateWidget(old);
    // full screen: a new channel says its name for a moment
    if (widget.alone && _channel != watch.current?.ref) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _show(const Duration(seconds: 4));
      });
    }
    final starred = watch.isFavourite(watch.current);
    if (widget.alone && _channel == watch.current?.ref && starred != _starred) { // with the key: the star says so
      WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _show() : null);
    }
    _starred = starred;
    if (old.selected && !widget.selected && watch.phase != Phase.paused) {
      _hide?.cancel();
      _controls = false;
    }
    if (_touched != watch.touched) { // paused, or at another place: with the keys too
      _touched = watch.touched;
      WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _show() : null);
    }
    _channel = watch.current?.ref;
  }

  @override
  void dispose() {
    _hide?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => MouseRegion(
        cursor: widget.alone && !_controls ? SystemMouseCursors.none : MouseCursor.defer,
        onHover: (_) => _show(),
        onExit: (_) => _exit(),
        child: Stack(fit: StackFit.expand, children: [
          GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: _tap,
            onDoubleTap: widget.onFull,
            child: ColoredBox(
              color: Colors.black,
              child: Stack(fit: StackFit.expand, children: [
                watch.engine.view(),
                Padding(padding: EdgeInsetsDirectional.only(start: widget.over ?? 0), child: StageStatus(watch)),
                IgnorePointer(
                  ignoring: !_controls,
                  child: AnimatedOpacity(
                    opacity: _controls ? 1 : 0,
                    duration: const Duration(milliseconds: 180),
                    child: Align(alignment: Alignment.bottomCenter, child: _bar(context)),
                  ),
                ),
              ]),
            ),
          ),
          // not inside the picture's clicks: its buttons would wait for a second one
          if (widget.over != null && !widget.full && !mac) PositionedDirectional(top: 0, start: widget.over, end: 0, child: _top()),
          TypedNumber(watch),
        ]),
      );

  /// The window's buttons, which come and go with the controls.
  Widget _top() => IgnorePointer(
        ignoring: !_controls,
        child: AnimatedOpacity(
          opacity: _controls ? 1 : 0,
          duration: const Duration(milliseconds: 180),
          child: const DecoratedBox(
            decoration: BoxDecoration(gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, colors: [Color(0xB3000000), Color(0x00000000)])),
            child: Padding(padding: EdgeInsets.only(bottom: 24), child: WindowBar()),
          ),
        ),
      );

  Widget _bar(BuildContext context) => Container(
        // beside a phone's camera, not under it
        padding: EdgeInsetsDirectional.fromSTEB((widget.over ?? 0) + (widget.alone ? 36 : 16), 60, widget.alone ? 28 : 10, widget.alone ? 26 : 8)
            .add(widget.full ? MediaQuery.paddingOf(context).copyWith(top: 0) : EdgeInsets.zero),
        decoration: const BoxDecoration(
            gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, stops: [0, .5, 1], colors: [Color(0x00000000), Color(0xA6000000), Color(0xEB000000)])),
        child: LayoutBuilder(builder: (_, size) {
          final choice = widget.choice;
          final narrow = !widget.alone && size.maxWidth < 480; // a phone held upright: the bar has the whole width
          final buttons = Row(mainAxisSize: MainAxisSize.min, children: _buttons());
          Widget tracked(Widget row) => !watch.isTrack
              ? row
              : Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [TrackBar(watch, buttons: !narrow, selected: widget.selected, onUsed: _show), row]);
          if (widget.alone && !touch && size.maxWidth < 900) { // beside the lists there is less room
            return tracked(Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              NowPlaying(watch, big: true),
              const SizedBox(height: 8),
              Wrap(alignment: WrapAlignment.spaceBetween, crossAxisAlignment: WrapCrossAlignment.center, runSpacing: 6, children: [?choice, buttons]),
            ]));
          }
          return tracked(Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
            if (narrow && watch.isTrack) TrackButtons(watch, small: true),
            if (widget.alone) Expanded(child: NowPlaying(watch, big: true)) else const Spacer(),
            const SizedBox(width: 16),
            if (choice != null) Padding(padding: const EdgeInsetsDirectional.only(end: 12), child: choice),
            if (narrow && watch.isTrack)
              IconButtonTheme(data: const IconButtonThemeData(style: ButtonStyle(visualDensity: VisualDensity.compact)), child: buttons)
            else
              buttons,
          ]));
        }),
      );

  List<Widget> _buttons() => [
          if (widget.alone && watch.current != null) FavouriteButton(watch),
          if (widget.onLists != null)
            IconButton(onPressed: widget.onLists, tooltip: widget.over == 0 ? tr('Channels (←)') : tr('Hide the channels (Esc)'), icon: const Icon(Icons.menu_rounded)),
          IconButton(onPressed: () => watch.zap(-1), tooltip: tr('Previous channel (Page Up)'), icon: const Icon(Icons.keyboard_arrow_up_rounded)),
          IconButton(onPressed: () => watch.zap(1), tooltip: tr('Next channel (Page Down)'), icon: const Icon(Icons.keyboard_arrow_down_rounded)),
          IconButton(
              onPressed: watch.toggleMute,
              tooltip: watch.muted ? tr('Sound on (M)') : tr('Sound off (M)'),
              icon: Icon(watch.muted || watch.volume == 0
                  ? Icons.volume_off_rounded
                  : watch.volume < .5
                      ? Icons.volume_down_rounded
                      : Icons.volume_up_rounded)),
          if (!touch) SizedBox( // a phone has its own buttons for it
            width: 110,
            height: 40,
            child: SliderTheme(
              data: const SliderThemeData(
                trackHeight: 3,
                thumbShape: RoundSliderThumbShape(enabledThumbRadius: 6),
                overlayShape: RoundSliderOverlayShape(overlayRadius: 12),
                activeTrackColor: Colors.white,
                thumbColor: Colors.white,
                inactiveTrackColor: Color(0x4DFFFFFF),
              ),
              child: ExcludeFocus( // clicked, it would keep the arrows from the lists
                child: Slider(
                    value: watch.muted ? 0 : watch.volume,
                    onChanged: (v) {
                      _show();
                      watch.setVolume(v);
                    }),
              ),
            ),
          ),
          IconButton(
              onPressed: widget.onFull,
              tooltip: widget.full ? tr('Leave full screen (Esc)') : tr('Full screen (F)'),
              icon: Icon(widget.full ? Icons.fullscreen_exit_rounded : Icons.fullscreen_rounded)),
        ];
}

/// The star of the channel being watched.
class FavouriteButton extends StatelessWidget {
  const FavouriteButton(this.watch, {super.key});
  final WatchController watch;

  @override
  Widget build(BuildContext context) {
    final on = watch.isFavourite(watch.current);
    return IconButton(
        onPressed: watch.toggleFavourite,
        tooltip: on ? tr('Remove from My favourites (B)') : tr('Add to My favourites (B)'),
        color: on ? favouriteColor : null,
        icon: Icon(on ? Icons.star_rounded : Icons.star_border_rounded));
  }
}

/// Over the picture: tuning, reconnecting, or why it doesn't play.
class StageStatus extends StatelessWidget {
  const StageStatus(this.watch, {super.key, this.remote = false});
  final WatchController watch;

  /// On a television: no button to click, the remote's OK.
  final bool remote;

  @override
  Widget build(BuildContext context) {
    final channel = watch.current, reason = watch.reason;
    final Widget? body = switch (watch.phase) {
      Phase.idle => watch.trouble != null
          ? !watch.api.abilities.understood
              ? _box(const Icon(Icons.system_update_rounded, size: 40, color: Look.accent), watch.trouble!, null)
              : _box(const _Spinner(), watch.trouble!, tr('Trying again until it answers'))
          : _box(const Icon(Icons.live_tv_rounded, size: 40, color: Look.faint), tr('Choose a channel'), null),
      Phase.tuning => _box(const _Spinner(), channel?.title ?? '', reason == null ? tr('Tuning…') : '$reason\n${tr('Trying again…')}'),
      Phase.reconnecting => _box(const _Spinner(), tr('Reconnecting…'), reason),
      Phase.failed => _box(const Icon(Icons.signal_cellular_connected_no_internet_0_bar_rounded, size: 38, color: Look.bad), channel?.title ?? '', remote ? '$reason\n${tr('Press OK to try again')}' : reason,
          button: remote ? null : FilledButton.tonalIcon(onPressed: watch.tryAgain, icon: const Icon(Icons.refresh_rounded, size: 18), label: Text(tr('Try again')))),
      Phase.paused => _box(const Icon(Icons.pause_rounded, size: 40, color: Look.accent), channel?.title ?? '', null),
      Phase.ended => _box(const Icon(Icons.replay_rounded, size: 40, color: Look.accent), channel?.title ?? '', remote ? tr('Press OK to play again') : null,
          button: remote ? null : FilledButton.tonalIcon(onPressed: watch.tryAgain, icon: const Icon(Icons.replay_rounded, size: 18), label: Text(tr('Play again')))),
      Phase.playing => null,
    };
    if (body == null) {
      return ValueListenableBuilder(
        valueListenable: watch.engine.picture,
        builder: (_, size, _) => size != null || channel == null
            ? const SizedBox()
            : Center(child: _Appear(child: ChannelLogo(channel, watch.api.base, width: 190, height: 124))), // a radio
      );
    }
    return Padding(padding: const EdgeInsets.all(8), child: FittedBox(fit: BoxFit.scaleDown, child: body)); // a phone's picture is small
  }

  Widget _box(Widget top, String title, String? more, {Widget? button}) => Container(
        constraints: const BoxConstraints(maxWidth: 440),
        padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 22),
        decoration: BoxDecoration(color: const Color(0x99000000), borderRadius: BorderRadius.circular(14)),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          top,
          const SizedBox(height: 16),
          Text(title, textAlign: TextAlign.center, textDirection: directionOf(title), style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600)),
          if (more != null) ...[
            const SizedBox(height: 6),
            Text(more, textAlign: TextAlign.center, style: const TextStyle(fontSize: 13, color: Color(0xFFB4BCC9), height: 1.45)),
          ],
          if (button != null) ...[const SizedBox(height: 18), button],
        ]),
      );
}

/// Shown only after a moment: a television's picture comes just after its sound.
class _Appear extends StatefulWidget {
  const _Appear({required this.child});
  final Widget child;

  @override
  State<_Appear> createState() => _AppearState();
}

class _AppearState extends State<_Appear> {
  bool _on = false;
  late final Timer _timer = Timer(const Duration(seconds: 2), () => setState(() => _on = true));

  @override
  void initState() {
    super.initState();
    _timer;
  }

  @override
  void dispose() {
    _timer.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedOpacity(opacity: _on ? 1 : 0, duration: const Duration(milliseconds: 300), child: widget.child);
}

class _Spinner extends StatelessWidget {
  const _Spinner();
  @override
  Widget build(BuildContext context) =>
      const SizedBox.square(dimension: 30, child: CircularProgressIndicator(strokeWidth: 2.6, color: Look.accent));
}

/// The channel, its programme now and the next one.
class NowPlaying extends StatelessWidget {
  const NowPlaying(this.watch, {super.key, this.big = false, this.small = false});
  final WatchController watch;
  final bool big;

  /// On a phone: without the next programme.
  final bool small;

  @override
  Widget build(BuildContext context) {
    final c = watch.current, now = watch.now, next = watch.next, time = DateTime.now();
    if (c == null) return const SizedBox();
    // always as high as with a programme: the picture above must not move when one arrives
    return ConstrainedBox(constraints: BoxConstraints(minHeight: big ? 84 : small ? 66 : 76), child: Row(children: [
      ChannelLogo(c, watch.api.base, width: big ? 104 : small ? 66 : 88, height: big ? 68 : small ? 44 : 58),
      SizedBox(width: small ? 12 : 18),
      Expanded(
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            if (c.number != null)
              Padding(padding: const EdgeInsetsDirectional.only(end: 9), child: Text('${c.number}', style: TextStyle(fontSize: big ? 20 : 17, color: Look.muted))),
            Flexible(child: Line(c.title, style: TextStyle(fontSize: big ? 24 : small ? 16.5 : 19, fontWeight: FontWeight.w700, height: 1.25))),
            const SizedBox(width: 10),
            if (c.badge case final badge?) SourceBadge(badge, c.icon),
            // only over the picture, where it goes away again
            if (big)
              ValueListenableBuilder(
                valueListenable: watch.speed,
                builder: (_, speed, _) => speed == null
                    ? const SizedBox()
                    : Padding(
                        padding: const EdgeInsetsDirectional.only(start: 10),
                        child: Text('${speed.toStringAsFixed(1)} Mbit/s', textDirection: TextDirection.ltr, style: _small.copyWith(fontSize: 13.5))),
              ),
          ]),
          const SizedBox(height: 4),
          if (now == null && watch.isTrack)
            const SizedBox() // its bar says more
          else if (now == null)
            Text(tr('No programme information'), style: const TextStyle(fontSize: 13, color: Look.faint))
          else ...[
            Line(now.title, style: TextStyle(fontSize: big ? 16 : 14.5, color: const Color(0xFFD5DAE2))),
            const SizedBox(height: 7),
            Row(children: [
              Text(clock(now.begin), style: _small),
              const SizedBox(width: 10),
              Flexible(child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 360), child: ProgressLine(now.progress(time)))),
              const SizedBox(width: 10),
              Text(clock(now.end), style: _small),
              if (next != null && !small) ...[
                const SizedBox(width: 22),
                Text('${tr('Next {0}', [clock(next.begin)])}  ', style: _small),
                Flexible(child: Line(next.title, style: _small)),
              ],
            ]),
          ],
        ]),
      ),
    ]));
  }

  static const _small = TextStyle(fontSize: 12.5, color: Look.muted, fontFeatures: [FontFeature.tabularFigures()]);
}
