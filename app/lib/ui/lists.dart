import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../logins.dart';
import '../models.dart';
import '../watch.dart';
import 'logo.dart';
import 'privacy.dart';
import 'theme.dart';
import 'window.dart';

/// The favourites lists, on the left.
class ListsPanel extends StatefulWidget {
  const ListsPanel(this.watch, this.place, {super.key, required this.onSwitch, this.onChosen, this.over = false});

  /// Over the picture, which is seen a little through it.
  final bool over;
  final WatchController watch;
  final Place place;
  final VoidCallback onSwitch;

  /// A list was chosen: on a phone, the panel goes away.
  final VoidCallback? onChosen;

  @override
  State<ListsPanel> createState() => _ListsPanelState();
}

class _ListsPanelState extends State<ListsPanel> {
  final _height = touch ? 48.0 : 40.0;
  final _scroll = ScrollController();
  String _seen = '';

  WatchController get watch => widget.watch;

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  /// The chosen list is in view: at the start, it may be far down.
  void _follow() {
    if (_seen == watch.list) return;
    _seen = watch.list;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final at = watch.lists.indexWhere((b) => b.id == _seen);
      if (at < 0 || !_scroll.hasClients) return;
      final view = _scroll.position, top = at * _height;
      if (top >= view.pixels && top + _height <= view.pixels + view.viewportDimension) return;
      _scroll.jumpTo((top - (view.viewportDimension - _height) / 2).clamp(0.0, view.maxScrollExtent));
    });
  }

  @override
  Widget build(BuildContext context) {
    _follow();
    return ColoredBox(
        color: widget.over ? const Color(0xF50E1217) : Look.panel,
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Padding(
            padding: const EdgeInsetsDirectional.only(end: 12),
            child: Row(children: [
              const Expanded(
                child: MovesWindow(
                  child: Padding(
                    padding: EdgeInsetsDirectional.fromSTEB(20, 20, 0, 18),
                    child: SizedBox(
                      height: 40,
                      child: Row(children: [
                        Icon(Icons.live_tv_rounded, color: Look.accent, size: 22),
                        SizedBox(width: 10),
                        Expanded(
                          child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text('BoxDeck TV', maxLines: 1, style: TextStyle(fontSize: 17, height: 1.25, fontWeight: FontWeight.w700, letterSpacing: .2)),
                            VersionLine(),
                          ]),
                        ),
                      ]),
                    ),
                  ),
                ),
              ),
              IconButton(
                onPressed: watch.toggleLog,
                icon: const Icon(Icons.article_outlined, size: 18),
                color: watch.showLog ? Look.accent : Look.faint,
                tooltip: watch.showLog ? tr('Hide the log') : tr('Show the log'),
              ),
            ]),
          ),
          Expanded(
            child: ListView.builder(
              controller: _scroll,
              padding: const EdgeInsets.fromLTRB(10, 0, 10, 14),
              itemExtent: _height,
              itemCount: watch.lists.length,
              itemBuilder: (_, i) => _row(watch.lists[i]),
            ),
          ),
          _who(),
          const PrivacyLink(),
        ]),
      );
  }

  /// Who watches where; a click changes it.
  Widget _who() => Tooltip(
        message: tr('Another user or server'),
        child: InkWell(
          onTap: widget.onSwitch,
          child: Container(
            padding: const EdgeInsetsDirectional.fromSTEB(20, 11, 14, 12),
            decoration: const BoxDecoration(border: Border(top: BorderSide(color: Look.line))),
            child: Row(children: [
              Icon(widget.place.user.isEmpty ? Icons.tv_rounded : Icons.person_rounded, color: Look.accent, size: 20),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  if (widget.place.user.isNotEmpty) Line(widget.place.user, style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
                  Line(widget.place.host, style: const TextStyle(fontSize: 11.5, color: Look.faint)),
                ]),
              ),
              const Icon(Icons.swap_horiz_rounded, size: 18, color: Look.muted),
            ]),
          ),
        ),
      );

  Widget _row(ChannelList b) {
    final chosen = b.id == watch.list;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 1.5),
      child: Material(
        color: chosen ? Look.selected : Colors.transparent,
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          borderRadius: BorderRadius.circular(8),
          onTap: () {
            watch.openList(b.id);
            widget.onChosen?.call();
          },
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 11),
            child: Row(children: [
              Icon(drawn(b.icon).icon, size: 15, color: drawn(b.icon).color ?? (chosen ? Look.accent : Look.faint)),
              const SizedBox(width: 10),
              Expanded(
                child: Line(b.title,
                    style: TextStyle(fontSize: 13.5, fontWeight: chosen ? FontWeight.w600 : FontWeight.w400, color: chosen ? Look.ink : const Color(0xFFC6CCD6))),
              ),
              const SizedBox(width: 8),
              Text('${b.channels}', style: const TextStyle(fontSize: 11.5, color: Look.faint)),
            ]),
          ),
        ),
      ),
    );
  }
}

/// The channels of the list, with the search.
class ChannelsPanel extends StatefulWidget {
  const ChannelsPanel(this.watch, this.searchFocus, {super.key, required this.onFull, this.onLists, this.over = false});

  /// Over the picture, which is seen a little through it.
  final bool over;
  final WatchController watch;
  final VoidCallback onFull;
  final FocusNode searchFocus;

  /// Shows the lists, where they aren't beside the channels.
  final VoidCallback? onLists;

  @override
  State<ChannelsPanel> createState() => ChannelsPanelState();
}

class ChannelsPanelState extends State<ChannelsPanel> {
  static const _channel = 66.0, _section = 38.0;
  final _scroll = ScrollController();
  late final _search = TextEditingController(text: widget.watch.query); // back from full screen, the search is still on
  String _seen = '';
  String? _seenChannel;
  final _lines = <int, FocusNode>{}; // of those built, by their place in the list

  WatchController get watch => widget.watch;

  @override
  void dispose() {
    _scroll.dispose();
    _search.dispose();
    for (final n in _lines.values) {
      n.dispose();
    }
    super.dispose();
  }

  /// The arrows start from the channel being watched, wherever the list was left.
  void focusPlaying() {
    final shown = watch.shown, at = shown.indexWhere((e) => e is Channel && e.ref == watch.current?.ref);
    if (at < 0 || !_scroll.hasClients) return;
    final top = _top(shown, at), view = _scroll.position;
    if (top < view.pixels || top + _channel > view.pixels + view.viewportDimension) {
      _scroll.jumpTo((top - (view.viewportDimension - _channel) / 2).clamp(0.0, view.maxScrollExtent));
    }
    WidgetsBinding.instance
      ..addPostFrameCallback((_) => mounted ? _lines[at]?.requestFocus() : null)
      ..scheduleFrame();
  }

  static double _top(List<Entry> shown, int at) => shown.take(at).fold(0.0, (y, e) => y + (e is Section ? _section : _channel));

  /// Brings the channel being watched into view when the list or the channel changes, not at each refresh.
  void _follow(List<Entry> shown) {
    if (watch.loadingList || _seen == watch.list && _seenChannel == watch.current?.ref) return;
    final newList = _seen != watch.list;
    _seen = watch.list;
    _seenChannel = watch.current?.ref;
    if (newList && _search.text != watch.query) _search.text = watch.query;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_scroll.hasClients) return;
      final at = shown.indexWhere((e) => e is Channel && e.ref == _seenChannel);
      if (at < 0) return newList ? _scroll.jumpTo(0) : null;
      final top = _top(shown, at);
      final view = _scroll.position;
      if (!newList && top >= view.pixels && top + _channel <= view.pixels + view.viewportDimension) return;
      final to = (top - (view.viewportDimension - _channel) / 2).clamp(0.0, view.maxScrollExtent);
      newList ? _scroll.jumpTo(to) : _scroll.animateTo(to, duration: const Duration(milliseconds: 220), curve: Curves.easeOut);
    });
  }

  @override
  Widget build(BuildContext context) {
    final shown = watch.shown;
    _follow(shown);
    final list = watch.lists.where((b) => b.id == watch.list).firstOrNull;
    return ColoredBox(
      color: widget.over ? const Color(0xEB12161C) : const Color(0xFF0F1318),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (widget.onLists == null)
          MovesWindow(child: Padding(padding: const EdgeInsets.fromLTRB(18, 20, 18, 12), child: _title(list)))
        else
          InkWell(
            onTap: widget.onLists,
            child: Padding(
              padding: const EdgeInsetsDirectional.fromSTEB(18, 13, 14, 13),
              child: Row(children: [
                const Icon(Icons.menu_rounded, size: 22, color: Look.accent),
                const SizedBox(width: 14),
                Expanded(child: _title(list)),
                const Icon(Icons.expand_more_rounded, color: Look.muted),
              ]),
            ),
          ),
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 0, 14, 10),
          child: TextField(
            controller: _search,
            focusNode: widget.searchFocus,
            onChanged: watch.search,
            style: const TextStyle(fontSize: 13.5),
            decoration: InputDecoration(
              isDense: true,
              hintText: tr('Search channels'),
              hintStyle: const TextStyle(color: Look.faint),
              prefixIcon: const Icon(Icons.search_rounded, size: 18, color: Look.faint),
              suffixIcon: watch.query.isEmpty
                  ? null
                  : IconButton(
                      icon: const Icon(Icons.close_rounded, size: 16),
                      onPressed: () {
                        _search.clear();
                        watch.search('');
                      }),
              filled: true,
              fillColor: Look.raised,
              contentPadding: const EdgeInsets.symmetric(vertical: 11),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(9), borderSide: BorderSide.none),
              focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(9), borderSide: const BorderSide(color: Look.accent)),
            ),
          ),
        ),
        Expanded(child: _body(shown)),
      ]),
    );
  }

  Widget _title(ChannelList? list) => Line(list?.title ?? tr('Lists'), style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600));

  Widget _body(List<Entry> shown) {
    if (watch.loadingList && shown.isEmpty) return const Center(child: SizedBox.square(dimension: 22, child: CircularProgressIndicator(strokeWidth: 2)));
    if (shown.isEmpty) {
      return Center(
          child: Padding(
              padding: const EdgeInsets.all(24),
              child: Text(watch.trouble ?? (watch.query.isEmpty ? tr('No channel of this list can be received') : tr('No channel found')),
                  textAlign: TextAlign.center, style: const TextStyle(color: Look.muted))));
    }
    final now = DateTime.now();
    final icon = watch.lists.where((b) => b.id == watch.list).firstOrNull?.icon ?? '';
    return Scrollbar(
      controller: _scroll,
      child: ListView.builder(
        controller: _scroll,
        padding: EdgeInsets.only(bottom: 14 + MediaQuery.paddingOf(context).bottom), // above a phone's gesture bar
        itemCount: shown.length,
        itemExtentBuilder: (i, _) => i >= shown.length ? null : shown[i] is Section ? _section : _channel,
        itemBuilder: (_, i) => switch (shown[i]) {
          final Section s => Padding(
              padding: const EdgeInsets.fromLTRB(18, 16, 18, 0),
              child: Line(s.title.toUpperCase(),
                  style: const TextStyle(fontSize: 11, color: Look.faint, fontWeight: FontWeight.w600, letterSpacing: .8)),
            ),
          final Channel c => _ChannelRow(watch, c, now, listIcon: icon, onFull: widget.onFull, focus: _lines.putIfAbsent(i, FocusNode.new)),
        },
      ),
    );
  }
}

class _ChannelRow extends StatefulWidget {
  const _ChannelRow(this.watch, this.channel, this.time, {required this.listIcon, required this.onFull, required this.focus});
  final FocusNode focus;

  /// A channel says where it comes from only where it isn't as the others.
  final String listIcon;
  final VoidCallback onFull;
  final WatchController watch;
  final Channel channel;
  final DateTime time;

  @override
  State<_ChannelRow> createState() => _ChannelRowState();
}

class _ChannelRowState extends State<_ChannelRow> {
  bool _mouse = false;

  /// With a mouse, a button: on each line it is over, and on the favourites. A finger would press it while scrolling.
  Widget? _star() {
    final on = widget.watch.isFavourite(widget.channel);
    if (touch) return on ? const FavouriteMark() : null;
    if (!on && !_mouse) return null;
    return ExcludeFocus( // the arrows go from channel to channel
      child: SizedBox.square(
        dimension: 32,
        child: IconButton(
          padding: EdgeInsets.zero,
          onPressed: () => widget.watch.toggleFavourite(widget.channel),
          tooltip: on ? tr('Remove from My favourites') : tr('Add to My favourites'),
          color: on ? favouriteColor : Look.muted,
          icon: Icon(on ? Icons.star_rounded : Icons.star_border_rounded, size: 18),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final _ChannelRow(:watch, :channel, :time, :listIcon, :onFull, :focus) = widget;
    final chosen = channel.ref == watch.current?.ref, now = channel.now;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 1.5),
      child: Material(
        color: chosen ? Look.selected : Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          focusNode: focus,
          onHover: (on) => setState(() => _mouse = on),
          borderRadius: BorderRadius.circular(10),
          focusColor: chosen ? const Color(0x1AFFFFFF) : null, // still blue
          // the channel being watched: full screen; one that failed is tried again
          onTap: () => chosen && watch.phase != Phase.failed ? onFull() : watch.play(channel),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8),
            child: Row(children: [
              SizedBox(
                width: 30,
                child: Text('${channel.number ?? ''}',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 12, color: chosen ? Look.accent : Look.faint, fontFeatures: const [FontFeature.tabularFigures()])),
              ),
              const SizedBox(width: 6),
              ChannelLogo(channel, watch.api.base),
              const SizedBox(width: 12),
              Expanded(
                child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  Row(children: [
                    Expanded(child: Line(channel.title, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600))),
                    if (channel.badge case final badge? when channel.icon != listIcon) Padding(padding: const EdgeInsetsDirectional.only(start: 8), child: SourceBadge(badge, channel.icon)),
                  ]),
                  if (now != null) ...[
                    const SizedBox(height: 1),
                    Line(now.title, style: const TextStyle(fontSize: 12, color: Look.muted)),
                    const SizedBox(height: 4),
                    ProgressLine(now.progress(time), height: 2),
                  ],
                ]),
              ),
              ?_star(),
            ]),
          ),
        ),
      ),
    );
  }
}
