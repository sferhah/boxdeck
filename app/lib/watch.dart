/// What is watched, and keeping it playing: no screens here.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'i18n.dart';
import 'models.dart';
import 'players/engine.dart';
import 'relay.dart';
import 'trace.dart';

/// [ended]: only what has an end.
enum Phase { idle, tuning, playing, reconnecting, failed, paused, ended }

class WatchController extends ChangeNotifier {
  WatchController(this.api, this.engine, this.settings, {this.place = '', this.retry = const Duration(seconds: 3), this.stuck = const Duration(seconds: 5), this.frozen = const Duration(seconds: 5), this.unanswered = const Duration(seconds: 5), this.kept = const Duration(seconds: 30), this.player = '', this.players = const {}, this.make = PlayerEngine.create})
      : relay = StreamRelay(api) {
    _listen();
    relay.onRefused = (play, status, said) {
      if (play != _play) return;
      if (status == 401) return _shutOut('it asks for the password');
      _refused = status;
      _said = said;
      _lost(_why()); // now: the player would ask again by itself first
    };
    relay.onBeyond = (play, what) => play == _play ? _beyond(what) : null;
  }

  void _listen() => engine
    ..onEnded = _ended
    ..hasEnd = (() => relay.hasEnd)
    ..volume = muted ? 0 : volume;

  final BoxDeckApi api;
  PlayerEngine engine;

  /// Which one [engine] is, of [players] (by what the settings call them, with their names); [make] makes another.
  String player;
  final Map<String, String> players;
  final PlayerEngine Function(String) make;

  bool get choosesPlayer => players.length > 1;

  /// Another player, from now on and for everybody on this device. What is on goes on with it: a recording from the same place.
  void setPlayer(String name) {
    if (name == player || !players.containsKey(name) || _closed) return;
    unawaited(settings.setString('player', name));
    _change(name);
  }

  /// The one with a decoder of its own on the processor, FFmpeg's: it takes over from another that has tried all it has.
  static const _lastResort = 'fvp';

  void _change(String name) {
    trace('the player: $name');
    final old = engine, c = current;
    _stopStream();
    player = name;
    engine = make(name);
    _listen();
    _failures = _drops = _stuck = 0;
    _changed(); // the old one's picture leaves the screen before it is closed
    Timer(const Duration(milliseconds: 500), () => unawaited(old.dispose()));
    if (c == null || phase == Phase.idle || phase == Phase.paused || phase == Phase.ended) return;
    isTrack ? unawaited(_open()) : play(c);
  }
  final SharedPreferences settings;

  /// Whose settings: each user has their own last list, channel and quality.
  final String place;
  String _own(String name) => place.isEmpty ? name : '$name $place';

  final StreamRelay relay;

  /// The server wants the password (the login ended), or its certificate changed: the first screen has to ask.
  void Function()? onShutOut;

  /// Between two tries of a channel that never played.
  final Duration retry;

  /// Between two tries of the lists, or of a list's channels, that didn't come.
  final Duration unanswered;

  /// How long a paused recording or song keeps its connection, to go on at once; some providers allow one only. Its place is kept after it.
  final Duration kept;
  final Stopwatch _sinceHeld = Stopwatch();

  /// The picture stopped for this long: the connection is made again.
  static const stalled = Duration(seconds: 6);

  /// A channel that shows nothing after this long won't.
  static const tooSlow = Duration(seconds: 25);
  static const tries = 3;

  /// With [enough] received and nothing moving for this long, it's the player that doesn't start: a new
  /// connection helps, waiting doesn't. Only for the first tries: the last one has all of [tooSlow], for a slow device.
  final Duration stuck;
  static const enough = 2000; // ms

  /// The sound goes on and no new picture came for this long: what makes the pictures is stuck (some devices' own chips, with some
  /// channels). The processor makes them from then on.
  final Duration frozen;
  int? _pictures;
  final Stopwatch _sincePicture = Stopwatch();

  /// Stuck too, though pictures still come: fewer than this part of what the stream says it has, for [frozen], twice in a row. Not
  /// half of them: an interlaced channel may say 50 and give 25.
  static const tooFew = 1 / 4;
  int _counted = 0, _poor = 0;
  final Stopwatch _sinceCount = Stopwatch();

  /// The server's, after the person's own favourites once there are some.
  List<ChannelList> get lists => _lists;
  List<ChannelList> _lists = [], _servers = [];
  set lists(List<ChannelList> all) {
    _servers = all;
    _listAll();
  }

  void _listAll() => _lists = [if (_servers.isNotEmpty && _favourites.isNotEmpty) ChannelList.favourites(favourites, _favourites.length), ..._servers];

  List<Quality> qualities = [];
  List<Entry> entries = [];
  String list = '', query = '';

  /// The channels are on their way: from the start, before the lists themselves are known.
  bool loadingList = false;

  /// Why the lists can't be shown; null when all is well.
  String? trouble;

  Channel? current;
  Programme? now, next;
  Phase phase = Phase.idle;

  /// Why the channel doesn't play, while it doesn't.
  String? reason;

  late double volume = settings.getDouble('volume') ?? 1;
  late bool muted = settings.getBool('muted') ?? false;
  late bool showLog = settings.getBool('log') ?? false;
  late String quality = settings.getString(_own('quality')) ?? 'fhd';

  int _play = 0, _failures = 0, _drops = 0, _stuck = 0, _refused = -1;
  String? _said; // with the refusal
  bool _hasPlayed = false, _closed = false, _away = false, _wanted = false;
  int _lastPosition = 0;
  final Stopwatch _sinceMove = Stopwatch(), _sinceStart = Stopwatch(), _sinceState = Stopwatch()..start(), _sinceReady = Stopwatch();
  Timer? _tick, _again, _epg, _refresh, _zap, _pause, _listAgain;

  /// How long the whole of what plays is, in milliseconds; 0: a live channel, which has no end. A recording or a song keeps its
  /// place: when it is paused, when its connection is made again, in the background.
  int length = 0;
  bool get isTrack => length > 0;

  /// Its server lets the player go to another place in it.
  bool canSeek = false;

  /// Where it is, in milliseconds. Apart from the rest, which doesn't change four times a second.
  final ValueNotifier<int> at = ValueNotifier(0);

  /// What the channel takes of the network, in Mbit/s, measured on what came in the last seconds; null: not known yet, or not live, since
  /// a recording comes as fast as it can. Apart from the rest too: it changes each second.
  final ValueNotifier<double?> speed = ValueNotifier(null);
  final List<(int, int)> _came = []; // after how many ms, how many bytes

  /// Goes up each time the person pauses it, changes its place or asks what is on: the screen says so for a moment.
  int touched = 0;

  /// One press of an arrow; held down, it goes faster and faster.
  static const step = 10000;

  /// Longer than this, it is a live stream whose server makes up a length (some web radios).
  static const longest = 24 * 3600 * 1000;
  static const _nearEnd = 3000;
  Timer? _seek;
  int _seeks = 0, _held = 0;
  bool _seeking = false;

  /// The channel's number being typed, as on a television's remote; empty: none.
  String typed = '';
  int _typing = 0;

  /// After the last digit, for this long, another one may come.
  static const pause = Duration(milliseconds: 1500);

  Future<void> start() async {
    loadingList = true;
    await relay.start();
    _tick = Timer.periodic(const Duration(milliseconds: 250), (_) => _watch());
    _epg = Timer.periodic(const Duration(minutes: 1), (_) => unawaited(_loadEpg()));
    _refresh = Timer.periodic(const Duration(minutes: 2), (_) => unawaited(_reload()));
    await connect();
  }

  /// Reads the lists, again and again until the server answers; then the last channel plays.
  Future<void> connect() async {
    try {
      await api.session();
      trace('the server: ${api.abilities}');
      if (_closed) return;
      final (q, b) = await (api.qualities(), api.lists()).wait;
      if (_closed) return;
      qualities = q;
      lists = b;
      trouble = null;
      if (q.isNotEmpty && !q.any((x) => x.id == quality)) quality = _best(q);
      final saved = settings.getString(_own('list'));
      if (b.isNotEmpty) {
        await openList(lists.any((x) => x.id == saved) ? saved! : b.first.id);
      } else {
        loadingList = false;
        _changed();
      }
      _playLast();
    } on Object catch (e) {
      if (_closed) return;
      final error = e is ParallelWaitError<dynamic, (AsyncError?, AsyncError?)> ? (e.errors.$1 ?? e.errors.$2)!.error : e;
      trouble = '$error';
      loadingList = false;
      _changed();
      if (error is ApiError && error.needsPerson) return _shutOut(error.message);
      if (!api.abilities.understood) return; // only an update helps
      Timer(unanswered, () => _closed ? null : unawaited(connect()));
    }
  }

  void _playLast() {
    if (_closed || current != null) return;
    final last = settings.getString(_own('channel'));
    final channel = playable.where((c) => c.ref == last).firstOrNull;
    if (channel != null) play(channel);
  }

  /// What can be chosen for the channel being watched; before there is one, all that the server has.
  List<Quality> get choices {
    final own = current?.qualities;
    return own == null ? qualities : [for (final q in qualities) if (own.contains(q.id)) q];
  }

  bool get choosesQuality => choices.length > 1;

  /// Until somebody chooses: the best that the server converts to (they come best first), and the broadcast as it is only if there is nothing else.
  /// That one is far heavier, and not every device decodes it. Empty if there is none.
  static String _best(List<Quality> of) => (of.where((q) => q.id != Quality.original.id).firstOrNull ?? of.firstOrNull)?.id ?? '';

  /// The one it is watched in: the best of its own, if it hasn't the one that was chosen. Empty if it has none.
  String get usedQuality {
    final own = choices;
    return own.any((q) => q.id == quality) ? quality : _best(own);
  }

  Iterable<Channel> get playable => entries.whereType<Channel>().where((c) => c.available);

  /// The lines to show: what the search finds; a section's title only if a channel follows it.
  List<Entry> get shown {
    final q = query.trim().toLowerCase(), out = <Entry>[];
    Section? title;
    for (final e in entries) {
      switch (e) {
        case Section():
          title = q.isEmpty ? e : null;
        case Channel():
          if (!e.available || q.isNotEmpty && !e.matches(q)) continue;
          if (title != null) out.add(title);
          title = null;
          out.add(e);
      }
    }
    return out;
  }

  void search(String text) {
    query = text;
    _changed();
  }

  Future<void> openList(String file) async {
    forgetNumber();
    _listAgain?.cancel();
    list = file;
    entries = file == favourites ? _numberedFavourites() : [];
    query = '';
    loadingList = true;
    _changed();
    unawaited(settings.setString(_own('list'), file));
    try {
      final got = await _ask(file);
      if (file != list) return; // another list was chosen meanwhile
      entries = got;
      trouble = null;
    } on ApiError catch (e) {
      if (e.needsPerson) return _shutOut(e.message);
      if (file == list && !_closed) {
        trouble = e.message;
        _askListAgain();
      }
    }
    if (file == list) loadingList = false;
    _changed();
  }

  /// The channels didn't come: asked for again soon, until they do. In the background it waits: [comeBack] asks.
  void _askListAgain() {
    _listAgain?.cancel();
    _listAgain = Timer(unanswered, () => _away ? null : unawaited(_reload()));
  }

  Future<void> _reload() async {
    final file = list;
    if (file.isEmpty) return;
    try {
      final got = await _ask(file);
      if (file != list || _closed) return;
      final failed = trouble != null;
      entries = got;
      trouble = null;
      _changed();
      if (failed) _playLast(); // it couldn't at the start
    } on ApiError catch (e) {
      if (e.needsPerson && phase != Phase.playing) _shutOut(e.message);
      if (trouble != null && file == list && !_closed && !e.needsPerson) _askListAgain(); // else the list on screen is still good
    }
  }

  // ---------------------------------------------------------------- the person's own favourites

  /// Their list, beside the server's: none of its lists should be called so.
  static const favourites = 'app:favourites';

  /// Kept on this device, for this user of this server, in the order they were added; each with the list it was found in.
  late final List<({Channel channel, String from})> _favourites = _savedFavourites();

  /// The list the channel being watched was chosen in.
  String _from = '';

  List<({Channel channel, String from})> _savedFavourites() {
    final all = <({Channel channel, String from})>[];
    for (final line in settings.getStringList(_own('favourites')) ?? const <String>[]) {
      try {
        final j = jsonDecode(line) as Json;
        all.add((channel: Channel(j), from: j['list'] as String));
      } on Object catch (e) {
        trace('a favourite can\'t be read: $e');
      }
    }
    return all;
  }

  List<String> _written() => [for (final f in _favourites) jsonEncode({...f.channel.saved, 'list': f.from})];

  List<Entry> _numberedFavourites() => [for (final (i, f) in _favourites.indexed) Channel.at(i + 1, f.channel)];

  bool isFavourite(Channel? channel) => channel != null && _favourites.any((f) => f.channel.ref == channel.ref);

  /// Adds the channel to the favourites, at the end, or takes it out; [channel]: of the list shown, else the one being watched.
  void toggleFavourite([Channel? channel]) {
    final c = channel ?? current;
    if (c == null) return;
    if (isFavourite(c)) {
      _favourites.removeWhere((f) => f.channel.ref == c.ref);
    } else {
      _favourites.add((channel: c, from: channel == null || list == favourites ? _from : list));
    }
    unawaited(settings.setStringList(_own('favourites'), _written()));
    _listAll();
    if (list == favourites) {
      entries = _numberedFavourites();
      if (entries.isEmpty && _servers.isNotEmpty) unawaited(openList(_servers.first.id)); // it is no longer among the lists
    }
    _changed();
  }

  /// The channels of a list. The favourites': what the lists they come from say of them today, since names and addresses change.
  Future<List<Entry>> _ask(String file) async {
    if (file != favourites) {
      final got = await api.channels(file);
      _learn(file, got);
      return got;
    }
    ApiError? failed;
    var answered = false;
    await Future.wait([
      for (final from in {for (final f in _favourites) if (_servers.any((l) => l.id == f.from)) f.from})
        () async {
          try {
            _learn(from, await api.channels(from));
            answered = true;
          } on ApiError catch (e) {
            if (failed == null || e.needsPerson) failed = e;
          }
        }(),
    ]);
    if (failed case final e? when e.needsPerson || !answered) throw e;
    return _numberedFavourites();
  }

  void _learn(String from, List<Entry> got) {
    if (_favourites.isEmpty || _closed) return;
    final before = _written(), found = {for (final c in got.whereType<Channel>()) c.ref: c};
    for (final (i, f) in _favourites.indexed) {
      final c = found[f.channel.ref];
      // another list takes over from one that is gone
      if (c != null && (f.from == from || !_servers.any((l) => l.id == f.from))) _favourites[i] = (channel: c, from: from);
    }
    final after = _written();
    if (!listEquals(before, after)) unawaited(settings.setStringList(_own('favourites'), after));
  }

  void _noTrack() {
    length = 0;
    canSeek = false;
    at.value = 0;
    _notSeeking();
  }

  void play(Channel channel) {
    forgetNumber();
    if (isTrack && phase == Phase.paused && channel.ref == current?.ref) return tryAgain();
    _tune(channel);
  }

  void _tune(Channel channel) {
    current = channel;
    _noTrack();
    _from = list != favourites ? list : _favourites.where((f) => f.channel.ref == channel.ref).firstOrNull?.from ?? _from;
    trace('play ${channel.name}, ${usedQuality.isEmpty ? 'as it is' : usedQuality}');
    now = channel.now;
    next = null;
    _hasPlayed = false;
    _failures = _drops = _stuck = 0;
    reason = null;
    unawaited(settings.setString(_own('channel'), channel.ref));
    unawaited(_loadEpg());
    unawaited(_open());
  }

  /// The next channel of the list, or the one before. Pressed several times quickly, only the last one is tuned.
  void zap(int step) {
    final all = playable.toList();
    if (all.isEmpty) return;
    forgetNumber();
    final at = all.indexWhere((c) => c.ref == current?.ref);
    final to = all[at < 0 ? 0 : (at + step) % all.length];
    current = to;
    _noTrack();
    now = to.now;
    next = null;
    reason = null;
    phase = Phase.tuning;
    _stopStream();
    _changed();
    _zap = Timer(const Duration(milliseconds: 350), () => _tune(to)); // a number may be being typed already
  }

  Channel? _numbered(int? number, Iterable<Entry> all) => all.whereType<Channel>().where((c) => c.available && c.number == number).firstOrNull;

  /// The channel of the list that has the number typed so far.
  Channel? get named => typed.isEmpty ? null : _numbered(int.parse(typed), entries);

  void type(String digit) {
    if (typed.isEmpty ? digit == '0' : typed.length > 4) return; // no channel has such a number
    typed += digit;
    _typing++;
    _pause?.cancel();
    _pause = Timer(pause, () => unawaited(goToNumber()));
    _changed();
  }

  void forgetNumber() {
    _typing++;
    _pause?.cancel();
    if (typed.isEmpty) return;
    typed = '';
    _changed();
  }

  /// Plays the channel whose number was typed: of this list, else of the one that has it. No such channel: nothing happens.
  Future<void> goToNumber() async {
    final number = int.tryParse(typed);
    if (number == null) return;
    forgetNumber();
    final asked = _typing, here = _numbered(number, entries);
    if (here != null) return _go(here);
    for (final l in lists) {
      if (!l.holds(number) || l.id == list && entries.isNotEmpty) continue;
      final List<Entry> got;
      try {
        got = await api.channels(l.id);
      } on ApiError catch (e) {
        if (e.needsPerson) _shutOut(e.message);
        return;
      }
      if (asked != _typing || _closed) return; // something else was chosen meanwhile
      final channel = _numbered(number, got);
      if (channel == null) continue;
      list = l.id;
      entries = got;
      query = '';
      trouble = null;
      loadingList = false;
      unawaited(settings.setString(_own('list'), list));
      _changed();
      return _go(channel);
    }
  }

  /// The channel being watched isn't started again, unless it failed or is paused.
  void _go(Channel channel) {
    if (channel.ref != current?.ref || const [Phase.failed, Phase.idle, Phase.paused, Phase.ended].contains(phase)) play(channel);
  }

  void setQuality(String id) {
    if (id == quality) return;
    quality = id;
    unawaited(settings.setString(_own('quality'), id));
    final c = current;
    if (c != null && choices.isNotEmpty) {
      if (!isTrack || phase == Phase.ended) return play(c);
      phase == Phase.paused ? _stopStream() : unawaited(_open()); // it goes on in the other quality
    }
    _changed();
  }

  void setVolume(double value) {
    volume = value.clamp(0.0, 1.0);
    muted = false;
    _applyVolume();
  }

  void toggleMute() {
    muted = !muted;
    _applyVolume();
  }

  void _applyVolume() {
    engine.volume = muted ? 0 : volume;
    unawaited(settings.setDouble('volume', volume));
    unawaited(settings.setBool('muted', muted));
    _changed();
  }

  void toggleLog() {
    showLog = !showLog;
    unawaited(settings.setBool('log', showLog));
    _changed();
  }

  /// Another app is in front, or the screen is off: the server's tuner is free meanwhile.
  void leave() {
    if (_away || _closed) return;
    trace('in the background');
    _away = true;
    _wanted = current != null && !const [Phase.failed, Phase.paused, Phase.ended].contains(phase);
    _stopStream();
  }

  void comeBack() {
    if (!_away || _closed) return;
    trace('in front again');
    _away = false;
    _drops = 0;
    unawaited(relay.start());
    if (_wanted) unawaited(_open());
    unawaited(_reload());
    unawaited(_loadEpg());
  }

  /// Live: nothing is kept meanwhile, so the server's tuner is free, and [tryAgain] plays what is on by then. What has an end
  /// goes on from there.
  void hold() {
    if (current == null || !const [Phase.tuning, Phase.playing, Phase.reconnecting].contains(phase)) return;
    trace(isTrack ? 'paused at ${at.value} ms' : 'paused');
    isTrack && phase == Phase.playing ? engine.held = true : _stopStream();
    _sinceHeld
      ..reset()
      ..start();
    touched++;
    phase = Phase.paused;
    reason = null;
    _changed();
  }

  void tryAgain() {
    final c = current;
    if (c == null) return;
    if (!isTrack || phase == Phase.ended) return play(c);
    touched++;
    if (phase != Phase.paused || !_sinceStart.isRunning) {
      _failures = _drops = _stuck = 0;
      return unawaited(_open());
    }
    engine.held = false;
    phase = Phase.playing;
    _sinceMove
      ..reset()
      ..start();
    for (final t in [_sincePicture, _sinceCount]) {
      t.reset();
    }
    _changed();
  }

  /// The person asks what is on.
  void showInfo() {
    touched++;
    _changed();
  }

  /// A few seconds back (-1) or forward (1); [again]: the key is held down.
  void skip(int way, {bool again = false}) {
    _held = again ? _held + 1 : 0;
    seek(at.value + way * step * (_held < 8 ? 1 : _held < 20 ? 3 : 6));
  }

  /// To another place. Asked several times quickly, the player only goes to the last one.
  void seek(int ms) {
    if (!isTrack || !canSeek || phase == Phase.ended) return;
    at.value = ms.clamp(0, max(0, length - 1000));
    touched++;
    _changed();
    if (!_sinceStart.isRunning) return; // it starts there
    _seeking = true;
    final seek = ++_seeks;
    _seek?.cancel();
    _seek = Timer(const Duration(milliseconds: 250), () async {
      try {
        await engine.seek(at.value).timeout(stalled);
      } on Object catch (e) {
        trace('no answer to a change of place: $e');
      }
      if (seek != _seeks || _closed) return;
      _seeking = false;
      _lastPosition = engine.position;
      for (final t in [_sinceMove, _sincePicture, _sinceCount]) {
        t.reset();
      }
    });
  }

  void _notSeeking() {
    _seeks++;
    _seek?.cancel();
    _seeking = false;
  }

  Future<void> _loadEpg() async {
    final c = current;
    if (c == null || !api.abilities.can('epg')) return;
    try {
      final (a, b) = await api.epg(c.ref);
      if (c.ref != current?.ref || _closed) return;
      now = a;
      next = b;
      _changed();
    } on ApiError {
      // no programme information is no reason to disturb
    }
  }

  // ---------------------------------------------------------------- keeping it playing

  void _stopStream() {
    _play++;
    _again?.cancel();
    _zap?.cancel();
    _sinceStart.stop();
    _came.clear();
    speed.value = null;
    _notSeeking();
    relay.stop();
    unawaited(engine.stop());
  }

  Future<void> _open() async {
    final channel = current;
    if (channel == null || _closed) return;
    if (_away) {
      _wanted = true;
      return;
    }
    _stopStream();
    final play = _play;
    phase = _hasPlayed ? Phase.reconnecting : Phase.tuning;
    _refused = -1;
    _said = null;
    _lastPosition = 0;
    _sinceReady
      ..stop()
      ..reset();
    _sinceStart
      ..reset()
      ..start();
    _changed();
    try {
      final path = await api.streamPath(channel, usedQuality);
      await relay.ready;
      if (play != _play) return;
      if (!canSeek) at.value = 0;
      await engine.open(relay.play(play, path, inPieces: engine.inPieces), from: at.value);
    } on ApiError catch (e) {
      if (play != _play) return;
      if (e.needsPerson) return _shutOut(e.message);
      _lost(e.message);
    } on Object catch (e) {
      if (play == _play) _lost(tr('Playback error: {0}', [e]));
    }
  }

  void _shutOut(String why) {
    if (_closed) return;
    trace('shut out: $why');
    _stopStream();
    phase = Phase.idle;
    trouble = tr('The server asks for a password');
    _changed();
    onShutOut?.call();
  }

  /// What has an end and reached it is over; anything else broke off.
  void _ended() {
    final over = isTrack && phase != Phase.paused && (at.value >= length - _nearEnd || phase == Phase.playing && relay.whole);
    if (!over) return _lost(_why());
    trace('ended at ${at.value} ms of $length');
    _stopStream();
    at.value = length;
    phase = Phase.ended;
    _changed();
  }

  void _measure() {
    final ms = _sinceStart.elapsedMilliseconds, bytes = relay.received;
    if (bytes == 0 || _came.isNotEmpty && ms - _came.last.$1 < 1000) return;
    _came.add((ms, bytes));
    while (_came.length > 2 && ms - _came[1].$1 >= (relay.pieces ? 30000 : 5000)) {
      _came.removeAt(0);
    }
    final (from, before) = _came.first;
    speed.value = isTrack || relay.hasEnd || ms - from < (relay.pieces ? 15000 : 2000) ? null : (bytes - before) * 8 / (ms - from) / 1000;
  }

  void _watch() {
    if (!_sinceStart.isRunning) return;
    _measure();
    if (_sinceState.elapsed > Duration(seconds: phase == Phase.playing ? 60 : 3)) {
      _sinceState.reset();
      trace('${phase.name}: ${engine.state}');
    }
    if (phase == Phase.paused) {
      if (_sinceHeld.elapsed < kept) return;
      trace('paused for ${kept.inSeconds} s: its connection is closed');
      return _stopStream();
    }
    if (_seeking) return;
    final at = engine.position, ready = engine.ahead >= enough;
    if (!ready || at != _lastPosition) _sinceReady.reset();
    ready ? _sinceReady.start() : _sinceReady.stop();
    if (at != _lastPosition) {
      final moved = at > _lastPosition && _lastPosition > 0;
      _lastPosition = at;
      _sinceMove
        ..reset()
        ..start();
      if (isTrack && moved) this.at.value = at;
      if (moved && phase != Phase.playing) {
        if (engine.length case final all when relay.hasEnd && all > 0 && all < longest) {
          length = all;
          canSeek = relay.seekable;
          this.at.value = at;
          trace('it has an end: $all ms, ${canSeek ? 'any place' : 'no other place'} can be asked for');
        }
        phase = Phase.playing;
        trace('playing after ${_sinceStart.elapsedMilliseconds} ms');
        _hasPlayed = true;
        _failures = _stuck = 0;
        reason = null;
        _changed();
      }
    } else if (phase == Phase.playing ? _sinceMove.elapsed > stalled : _sinceStart.elapsed > tooSlow) {
      phase == Phase.playing ? _ended() : _lost(ready ? _notStarting : _why());
    } else if (phase != Phase.playing && _stuck < tries - 1 && _sinceReady.elapsed > stuck) {
      _stuck++;
      _lost(_notStarting, soon: true);
    }
    if (phase == Phase.playing && _sinceStart.elapsed > const Duration(seconds: 20)) _drops = 0;
    if (relay.withPictures >= _enoughPieces && (engine.pictures ?? 0) == 0) return _beyond('no picture');
    final blind = engine.blind;
    if (!_pictureStuck() && !blind) return;
    if (!blind && engine.leaveChip()) {
      _lost(null);
    } else if (player != _lastResort && players.containsKey(_lastResort)) {
      // Android's own decoder on the processor gives one picture of some 1080i channels. Not saved: at the next start it is the chosen one again
      trace('${blind ? 'no picture with this player' : 'the picture is stuck on the processor too'}; ${engine.state}');
      _change(_lastResort);
    }
  }

  /// This player can't show what comes: fvp takes over, until the app is closed.
  void _beyond(String what) {
    if (player == _lastResort || !players.containsKey(_lastResort)) return;
    trace('$what: not for this player');
    _change(_lastResort);
  }

  /// So many pieces and not one picture: there will be none (Apple's player says nothing of pictures that it can't decode).
  static const _enoughPieces = 10;

  /// The sound goes on, and the pictures don't, or hardly.
  bool _pictureStuck() {
    final pictures = engine.pictures;
    final plays = phase == Phase.playing && pictures != null && _sinceMove.elapsed <= const Duration(seconds: 1);
    if (!plays || pictures != _pictures) {
      _pictures = pictures;
      _sincePicture
        ..reset()
        ..start();
    }
    if (!plays || pictures < _counted) {
      _poor = 0;
      _countFrom(pictures ?? 0);
    } else if (_sinceCount.elapsed > frozen) {
      final made = (pictures - _counted) * 1000 / _sinceCount.elapsedMilliseconds;
      // a stream that doesn't say gives the clock of its time stamps instead, 90000: not a rate
      final rate = engine.rate > 240 ? 0 : engine.rate;
      _poor = made < rate * tooFew ? _poor + 1 : 0;
      if (_poor > 0) trace('only ${made.toStringAsFixed(1)} pictures a second of $rate');
      _countFrom(pictures);
    }
    return plays && (_sincePicture.elapsed > frozen || _poor >= 2);
  }

  void _countFrom(int pictures) {
    _counted = pictures;
    _sinceCount
      ..reset()
      ..start();
  }

  /// The stream is gone. A channel that has played comes back by itself, however long it takes; one that never
  /// did is tried [tries] times, so it doesn't hold the tuner for nothing. [soon]: nothing to wait for before the next try.
  void _lost(String? why, {bool soon = false}) {
    if (!_sinceStart.isRunning) return;
    trace('lost: ${why ?? 'the picture'}; ${engine.state}');
    _stopStream();
    if (phase == Phase.paused) return; // its server didn't wait: it goes on from there all the same
    final play = _play;
    reason = why;
    Duration wait;
    if (_hasPlayed) {
      phase = Phase.reconnecting;
      wait = Duration(milliseconds: const [300, 1000, 2000, 4000, 8000][_drops.clamp(0, 4)]);
      _drops++;
    } else if (++_failures >= tries) {
      phase = Phase.failed;
      return _changed();
    } else {
      phase = Phase.tuning;
      wait = soon ? const Duration(milliseconds: 300) : retry;
    }
    _changed();
    _again = Timer(wait, () {
      if (play == _play) unawaited(_open());
    });
  }

  static String get _notStarting => tr('The channel arrives, but the player does not start');

  /// In the server's words, if it gave any: only it knows.
  String _why() => switch (_refused) {
        -1 => tr('The stream stopped'),
        0 => tr('The server can\'t be reached'),
        _ => _said ?? tr('The server refused this channel (error {0})', [_refused]),
      };

  void _changed() {
    if (!_closed) notifyListeners();
  }

  @override
  void dispose() {
    _closed = true;
    for (final t in [_tick, _again, _epg, _refresh, _zap, _pause, _listAgain, _seek]) {
      t?.cancel();
    }
    relay.stop();
    unawaited(relay.dispose());
    unawaited(engine.dispose());
    api.close();
    super.dispose();
  }
}
