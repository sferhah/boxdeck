/// Where a recording or a song is, and the way to another place in it. It runs from left to right in every language, as players
/// do: left is always back.
library;

import 'dart:async';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../watch.dart';
import 'theme.dart';

/// 75 s: 1:15; an hour more: 1:01:15.
String lasting(int ms) {
  final s = ms ~/ 1000, rest = '${s % 60}'.padLeft(2, '0');
  return s < 3600 ? '${s ~/ 60}:$rest' : '${s ~/ 3600}:${'${s ~/ 60 % 60}'.padLeft(2, '0')}:$rest';
}

/// The keys of a recording or a song, on a computer and a television. A key's first press does the same whatever plays: the one that says
/// what is on also selects the bar. Only then, and for as long as one sees it selected, the arrows go back and forward and OK pauses.
mixin TrackKeys<T extends StatefulWidget> on State<T> {
  WatchController get watch;
  bool _selected = false;
  Timer? _unselect;

  bool get barSelected => _selected && watch.isTrack;

  void selectBar() {
    _unselect?.cancel();
    _unselect = Timer(const Duration(seconds: 5), () => watch.phase == Phase.paused ? selectBar() : leaveBar());
    if (!_selected) setState(() => _selected = true);
  }

  void leaveBar() {
    _unselect?.cancel();
    if (_selected && mounted) setState(() => _selected = false);
  }

  void skipOnBar(LogicalKeyboardKey arrow, {required bool again}) {
    selectBar();
    watch.skip(arrow == LogicalKeyboardKey.arrowLeft ? -1 : 1, again: again); // the same side in every language, as the bar
  }

  void pauseOrGoOn() => const [Phase.paused, Phase.ended, Phase.failed].contains(watch.phase) ? watch.tryAgain() : watch.hold();

  @override
  void dispose() {
    _unselect?.cancel();
    super.dispose();
  }
}

class TrackBar extends StatefulWidget {
  const TrackBar(this.watch, {super.key, this.buttons = true, this.remote = false, this.selected = false, this.onUsed});
  final WatchController watch;
  final bool buttons;

  /// On a television: only to look at, the arrows do the rest.
  final bool remote;

  /// The arrows are its own: it must be seen.
  final bool selected;

  /// The bar is being dragged: the controls must stay.
  final VoidCallback? onUsed;

  @override
  State<TrackBar> createState() => _TrackBarState();
}

class _TrackBarState extends State<TrackBar> {
  double? _dragged;

  WatchController get watch => widget.watch;

  @override
  Widget build(BuildContext context) => Directionality(
        textDirection: TextDirection.ltr,
        child: ValueListenableBuilder(
          valueListenable: watch.at,
          builder: (_, at, _) {
            final all = max(watch.length, at), shown = (_dragged ?? at.toDouble()).clamp(0.0, all.toDouble());
            return Container(
              padding: const EdgeInsets.symmetric(horizontal: 8),
              decoration: BoxDecoration(
                color: widget.selected ? const Color(0x335B9BFF) : Colors.transparent,
                border: Border.all(color: widget.selected ? Look.accent : Colors.transparent, width: 2),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Row(children: [
              if (widget.buttons) ...[TrackButtons(watch), const SizedBox(width: 8)],
              Text(lasting(shown.round()), style: _time),
              Expanded(child: widget.remote || !watch.canSeek ? _line(all == 0 ? 0 : shown / all) : _slider(shown, all.toDouble())),
              Text(lasting(all), style: _time),
            ]));
          },
        ),
      );

  Widget _line(double value) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14),
        child: SizedBox(
          height: 30,
          child: Stack(alignment: Alignment.center, children: [
            ProgressLine(value, height: widget.remote ? 5 : 3),
            if (widget.selected && watch.canSeek)
              Align(alignment: Alignment(value * 2 - 1, 0), child: const SizedBox.square(dimension: 18, child: DecoratedBox(decoration: BoxDecoration(color: Colors.white, shape: BoxShape.circle)))),
          ]),
        ),
      );

  Widget _slider(double at, double all) => SizedBox(
        height: 40,
        child: SliderTheme(
          data: SliderThemeData(
            trackHeight: 4,
            thumbShape: RoundSliderThumbShape(enabledThumbRadius: widget.selected ? 10 : 7),
            overlayShape: const RoundSliderOverlayShape(overlayRadius: 14),
            activeTrackColor: Look.accent,
            thumbColor: Colors.white,
            inactiveTrackColor: const Color(0x4DFFFFFF),
          ),
          child: ExcludeFocus( // the arrows are the page's
            child: Slider(
              value: at,
              max: all,
              semanticFormatterCallback: (v) => lasting(v.round()),
              onChanged: (v) {
                widget.onUsed?.call();
                setState(() => _dragged = v);
              },
              onChangeEnd: (v) {
                watch.seek(v.round());
                setState(() => _dragged = null);
              },
            ),
          ),
        ),
      );

  static const _time = TextStyle(fontSize: 13, color: Look.ink, fontFeatures: [FontFeature.tabularFigures()]);
}

/// 10 seconds back, pause, 10 seconds forward.
class TrackButtons extends StatelessWidget {
  const TrackButtons(this.watch, {super.key, this.small = false});
  final WatchController watch;
  final bool small;

  @override
  Widget build(BuildContext context) {
    final on = const {Phase.tuning, Phase.playing, Phase.reconnecting}.contains(watch.phase);
    final over = watch.phase == Phase.ended, density = small ? VisualDensity.compact : null;
    return Directionality(
      textDirection: TextDirection.ltr,
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        if (watch.canSeek)
          IconButton(onPressed: over ? null : () => watch.skip(-1), visualDensity: density, tooltip: tr('10 seconds back'), icon: const Icon(Icons.replay_10_rounded)),
        IconButton(
            onPressed: on ? watch.hold : watch.tryAgain,
            visualDensity: density,
            tooltip: on ? tr('Pause (Space)') : over ? tr('Play again') : tr('Play (Space)'),
            icon: Icon(on ? Icons.pause_rounded : over ? Icons.replay_rounded : Icons.play_arrow_rounded)),
        if (watch.canSeek)
          IconButton(onPressed: over ? null : () => watch.skip(1), visualDensity: density, tooltip: tr('10 seconds forward'), icon: const Icon(Icons.forward_10_rounded)),
      ]),
    );
  }
}
