/// Between the player and the server, on this device only. The player's libraries say little when something fails, and
/// open every quality of an IPTV channel before they show one. So the app fetches the stream itself: it knows
/// why a channel fails, gives the player one quality, and ends a connection that went silent.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'api.dart';
import 'cutter.dart';
import 'trace.dart';

/// A master playlist with one quality left: the best up to 720 lines (or 4 Mbit/s where no size is given), without
/// subtitles, which a player may wait for. Any other playlist comes back as it is.
String oneQuality(String text) {
  final lines = const LineSplitter().convert(text);
  final variants = [for (var i = 0; i < lines.length; i++) if (lines[i].startsWith('#EXT-X-STREAM-INF')) i];
  if (variants.isEmpty) return text;
  int number(int i, String pattern) => int.parse(RegExp(pattern).firstMatch(lines[i])?.group(1) ?? '0');
  int height(int i) => number(i, r'RESOLUTION=\d+x(\d+)');
  int rate(int i) => number(i, r'[:,]BANDWIDTH=(\d+)');
  int bySize(int a, int b) => height(a) != height(b) ? height(a) - height(b) : rate(a) - rate(b);
  final sorted = [...variants]..sort(bySize);
  final fits = sorted.where((i) => height(i) > 0 ? height(i) <= 720 : rate(i) <= 4000000);
  final kept = fits.isEmpty ? sorted.first : fits.last;
  final out = <String>[];
  for (var i = 0; i < lines.length; i++) {
    if (lines[i].contains('TYPE=SUBTITLES')) continue;
    if (variants.contains(i) && i != kept) {
      while (i + 1 < lines.length && (lines[i + 1].isEmpty || lines[i + 1].startsWith('#') && !lines[i + 1].startsWith('#EXT'))) {
        i++;
      }
      i++; // the address that goes with it
      continue;
    }
    out.add(i == kept ? lines[i].replaceAll(RegExp(r',SUBTITLES="[^"]*"'), '') : lines[i]);
  }
  return '${out.join('\n')}\n';
}

class StreamRelay {
  StreamRelay(this.api, {this.silence = const Duration(seconds: 5)});

  final BoxDeckApi api;

  /// How long a connection that is being read may bring nothing before it is ended.
  final Duration silence;

  /// The channel's own address was refused: the HTTP code (0: not reached) and what the server said, for the play it belongs to.
  void Function(int play, int status, String? said)? onRefused;

  /// The stream, in pieces, has something that the player it is cut for can't decode: what.
  void Function(int play, String what)? onBeyond;

  HttpServer? _server;

  /// Done once the player can be answered.
  Future<void> ready = Future.value();
  final String _secret = base64Url.encode(List.generate(18, (_) => Random.secure().nextInt(256)));
  int _play = 0;
  String _main = '', _viewer = '';
  final Set<void Function()> _open = {};

  /// The server says that it has an end: a file's size, or a playlist that is whole. The player alone can't tell: it gives a live
  /// channel a length too, a few seconds, from what it has received.
  bool hasEnd = false;

  /// Of what has an end: whether its server lets the player go to another place in it.
  bool seekable = false;

  /// How many bytes this play has brought; [pieces]: a playlist's, which come a whole piece at a time.
  int received = 0;
  bool pieces = false;

  /// The last connection for the stream itself brought all it had announced: the player has the end of the file.
  bool get whole => _announced > 0 && _last?.bytes == _announced;
  _Watched? _last;
  int _announced = 0;

  /// Also after the background, in place of the one before: iPhones and Apple TV may close what a sleeping app listens on, without a word.
  Future<void> start() => ready = _listen();

  Future<void> _listen() async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final old = _server;
    _server = server;
    server.listen((r) => unawaited(_serve(r)), onError: (Object e) => trace('relay: $e'));
    unawaited(old?.close(force: true).catchError((Object e) => trace('relay: $e')));
  }

  /// A new play of [path] (on the server): what the one before still had open is closed. The player's address for it.
  /// [inPieces]: a live stream is cut into pieces, for a player that takes it in no other way.
  String play(int play, String path, {bool inPieces = false}) {
    stop();
    seekable = hasEnd = pieces = false;
    received = 0;
    _last = null;
    _play = play;
    _viewer = Viewer.next();
    final address = Uri.parse('http://127.0.0.1:${_server!.port}/$_secret/$play/$path');
    _main = _asked(address); // as the player will ask for it, however the server wrote it
    _cutter = _cutting = null;
    return inPieces ? 'http://127.0.0.1:${_server!.port}/$_secret/$play/$_pieces/list' : '$address';
  }

  /// Closes every connection, so the server frees its tuner at once.
  void stop() {
    _play = 0;
    for (final close in _open.toList()) {
      close();
    }
    _open.clear();
  }

  Future<void> dispose() async {
    stop();
    await ready;
    await _server?.close(force: true);
  }

  /// What is asked of the server by an address of this relay.
  static String _asked(Uri address) => address.path.split('/').skip(3).join('/') + (address.hasQuery ? '?${address.query}' : '');

  Future<void> _serve(HttpRequest request) async {
    final answer = request.response;
    final parts = request.uri.path.split('/');
    final play = parts.length > 3 && parts[1] == _secret ? int.tryParse(parts[2]) : null;
    if (request.method != 'GET' || play == null || play != _play) return _end(answer, HttpStatus.notFound);
    final path = _asked(request.uri);
    if (parts[3] == _pieces && parts.length == 5) return _servePieces(answer, play, parts[4]);
    final isMain = path == _main;
    if (isMain) _last = null;
    HttpClientRequest? upstream;
    trace('relay $play: asked $path');
    void abort() => upstream?.abort();
    _open.add(abort);
    try {
      upstream = await api.open(path);
      if (play != _play) {
        upstream.abort();
        return;
      }
      final range = request.headers.value(HttpHeaders.rangeHeader);
      if (range != null) upstream.headers.set(HttpHeaders.rangeHeader, range);
      // not with another place of a file: the player may go back to the connection it has, when there is nothing there
      if (isMain && (range == null || range.startsWith('bytes=0-'))) upstream.headers.set(Viewer.header, _viewer);
      final got = await upstream.close();
      trace('relay $play: ${got.statusCode} ${got.headers.value(HttpHeaders.contentTypeHeader)}');
      if (got.statusCode >= 400) {
        final said = await _said(got);
        // a place after the end of a file is no reason to stop: the player asks there to learn its size
        if (isMain && play == _play && got.statusCode != HttpStatus.requestedRangeNotSatisfiable) onRefused?.call(play, got.statusCode, said);
        return await _end(answer, got.statusCode);
      }
      final type = got.headers.value(HttpHeaders.contentTypeHeader) ?? 'application/octet-stream';
      answer.statusCode = got.statusCode;
      answer.headers.set(HttpHeaders.contentTypeHeader, type);
      if (type.toLowerCase().contains('mpegurl')) {
        if (play == _play) pieces = true;
        if (isMain && play == _play) seekable = true; // one piece or another: never a place inside one
        final text = await got.transform(const Utf8Decoder(allowMalformed: true)).join();
        if (play == _play && text.contains('#EXT-X-ENDLIST')) hasEnd = true; // the list of pieces, often behind a list of qualities
        answer.write(oneQuality(text));
        await answer.close();
        return;
      }
      for (final h in [HttpHeaders.contentRangeHeader, HttpHeaders.acceptRangesHeader]) {
        final v = got.headers.value(h);
        if (v != null) answer.headers.set(h, v);
      }
      if (isMain && play == _play) {
        hasEnd = got.contentLength > 0;
        seekable = got.statusCode == HttpStatus.partialContent || (got.headers.value(HttpHeaders.acceptRangesHeader) ?? '').toLowerCase().contains('bytes');
      }
      answer.contentLength = got.contentLength;
      answer.bufferOutput = false;
      final live = _Watched(got, silence, (bytes) => play == _play ? received += bytes : null);
      _open.add(live.end);
      if (isMain && play == _play) {
        _last = live;
        _announced = got.contentLength;
      }
      try {
        await answer.addStream(live.stream);
      } finally {
        trace('relay $play: ended after ${live.bytes} bytes');
        _open.remove(live.end);
        live.end();
      }
      await answer.close();
    } on Object catch (e) {
      trace('relay $play: $e');
      // the server went away, or the player did
      if (upstream == null && isMain && play == _play) onRefused?.call(play, 0, null);
      try {
        (await answer.detachSocket(writeHeaders: false)).destroy();
      } on Object {
        await answer.close().catchError((Object _) {});
      }
    } finally {
      _open.remove(abort);
    }
  }

  /// The list is at "list", not "list.m3u8": Apple's player believes such a name more than what it is sent to, a song say.
  static const _pieces = 'boxdeck-pieces';

  /// The stream cut into pieces; null, once known: the player can take it as it is.
  Future<Cutter?>? _cutter;
  Cutter? _cutting;

  /// How many pieces with pictures this play has given.
  int get withPictures => _cutting?.withPictures ?? 0;

  Future<void> _servePieces(HttpResponse answer, int play, String name) async {
    try {
      final cutter = await (_cutter ??= _cut(play));
      if (play != _play) return await _end(answer, HttpStatus.notFound);
      if (cutter == null) {
        if (_refusedCut == play) return await _end(answer, HttpStatus.badGateway);
        return await answer.redirect(Uri.parse('/$_secret/$play/$_main'));
      }
      if (name == 'list') {
        final list = await cutter.list();
        if (list == null) return await _end(answer, HttpStatus.notFound);
        answer.headers
          ..set(HttpHeaders.contentTypeHeader, 'application/vnd.apple.mpegurl')
          ..set(HttpHeaders.cacheControlHeader, 'no-store');
        answer.write(list);
      } else {
        final piece = cutter.piece(int.tryParse(name.split('.').first) ?? -1);
        if (piece == null) return await _end(answer, HttpStatus.notFound);
        answer.headers.set(HttpHeaders.contentTypeHeader, 'video/mp2t');
        answer.contentLength = piece.data.length;
        answer.add(piece.data);
      }
      await answer.close();
    } on Object catch (e) {
      trace('relay $play: $e'); // the player went away
      await answer.close().catchError((Object _) {});
    }
  }

  int _refusedCut = 0;

  /// Opens the stream, and cuts it as it comes if it is a live one.
  Future<Cutter?> _cut(int play) async {
    HttpClientRequest? upstream;
    void abort() => upstream?.abort();
    _open.add(abort);
    trace('relay $play: asked $_main, in pieces');
    try {
      upstream = await api.open(_main);
      if (play != _play) {
        upstream.abort();
        return null;
      }
      upstream.headers.set(Viewer.header, _viewer);
      final got = await upstream.close();
      final type = got.headers.value(HttpHeaders.contentTypeHeader) ?? '';
      trace('relay $play: ${got.statusCode} $type');
      if (got.statusCode >= 400) {
        _refusedCut = play;
        final said = await _said(got);
        if (play == _play) onRefused?.call(play, got.statusCode, said);
        return null;
      }
      if (type.toLowerCase().contains('mpegurl') || got.contentLength > 0) {
        upstream.abort();
        return null;
      }
      final cutter = Cutter(), first = Completer<bool>();
      var told = false;
      final live = _Watched(got, silence, (bytes) => play == _play ? received += bytes : null);
      _open.add(live.end);
      live.stream.listen((data) {
        if (!first.isCompleted) first.complete(Cutter.takes(data));
        cutter.add(data);
        if (cutter.beyond case final what? when !told && play == _play) {
          told = true;
          onBeyond?.call(play, what);
        }
      }, onDone: () {
        trace('relay $play: ended after ${live.bytes} bytes');
        _open.remove(live.end);
        cutter.end();
        if (!first.isCompleted) first.complete(true);
      });
      if (await first.future) return play == _play ? _cutting = cutter : cutter;
      live.end(); // a radio, as it is: Apple's player asks for parts of whatever it isn't given in pieces
      if (play == _play) onBeyond?.call(play, 'a radio without an end');
      return null;
    } on Object catch (e) {
      trace('relay $play: $e');
      _refusedCut = play;
      if (play == _play) onRefused?.call(play, 0, null);
      return null;
    } finally {
      _open.remove(abort);
    }
  }

  /// The sentence that comes with an error, if it is one for people: a page of some proxy isn't.
  static Future<String?> _said(HttpClientResponse got) async {
    final text = StringBuffer();
    try {
      if (got.headers.contentType?.mimeType != 'text/plain') {
        await got.drain<void>().timeout(const Duration(seconds: 3));
        return null;
      }
      await for (final part in got.transform(const Utf8Decoder(allowMalformed: true)).timeout(const Duration(seconds: 3))) {
        text.write(part);
        if (text.length > 400) break;
      }
    } on Object {
      // what came of it will do
    }
    final said = '$text'.trim();
    return said.isEmpty || said.length > 400 ? null : said;
  }

  Future<void> _end(HttpResponse answer, int status) async {
    answer.statusCode = status;
    await answer.close().catchError((Object _) {});
  }
}

/// A connection's bytes, ended when it brings nothing for [silence] while the player waits for them.
class _Watched {
  _Watched(Stream<List<int>> source, this.silence, void Function(int) came) {
    _out = StreamController<List<int>>(
      onListen: () {
        _in = source.listen((data) {
          _wait();
          if (bytes == 0) trace('relay: first bytes');
          bytes += data.length;
          came(data.length);
          _out.add(data);
        }, onError: (Object _) => end(), onDone: end);
        _wait();
      },
      onPause: () {
        _timer?.cancel();
        _in?.pause();
      },
      onResume: () {
        _in?.resume();
        _wait();
      },
      onCancel: end,
    );
  }

  final Duration silence;
  int bytes = 0;
  late final StreamController<List<int>> _out;
  StreamSubscription<List<int>>? _in;
  Timer? _timer;

  Stream<List<int>> get stream => _out.stream;

  void _wait() {
    _timer?.cancel();
    if (!_out.isClosed) _timer = Timer(silence, end);
  }

  void end() {
    _timer?.cancel();
    unawaited(_in?.cancel());
    if (!_out.isClosed) unawaited(_out.close());
  }
}
