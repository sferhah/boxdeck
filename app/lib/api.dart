/// BoxDeck's API on the receiver.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'models.dart';

/// What went wrong, in words for the person watching. status: the HTTP code, 0 if the receiver didn't answer.
class ApiError implements Exception {
  const ApiError(this.message, {this.status = 0, this.login = false});
  final String message;
  final int status;
  final bool login;

  @override
  String toString() => message;
}

/// The receiver's address as people type it: "192.168.1.20", "box.local:8099", "https://name.example:8443/watch".
/// Without a port: BoxDeck's own. Null if it can't be one.
Uri? parseAddress(String typed) {
  var text = typed.trim();
  if (text.isEmpty || text.contains(RegExp(r'\s'))) return null;
  if (!text.contains('://')) text = 'http://$text';
  final u = Uri.tryParse(text);
  if (u == null || !(u.isScheme('http') || u.isScheme('https')) || u.host.isEmpty || u.userInfo.isNotEmpty) return null;
  final given = RegExp(r'^https?://(\[[^\]]*\]|[^/:]*):\d+').hasMatch(text.toLowerCase());
  return Uri(scheme: u.scheme, host: u.host, port: given ? u.port : (u.isScheme('https') ? 8443 : 8099), path: '/');
}

class BoxDeckApi {
  BoxDeckApi(this.base);

  final Uri base;
  final HttpClient client = HttpClient()
    ..connectionTimeout = const Duration(seconds: 6)
    ..idleTimeout = const Duration(seconds: 20)
    ..userAgent = 'BoxDeck app';

  Uri address(String path) => base.resolve(path);

  Future<Json> get(String path, {Duration timeout = const Duration(seconds: 15)}) async {
    try {
      return await _get(path).timeout(timeout);
    } on TimeoutException {
      throw const ApiError('The receiver does not answer');
    } on IOException {
      throw ApiError('The receiver can\'t be reached at ${base.host}');
    }
  }

  Future<Json> _get(String path) async {
    final request = await client.getUrl(address(path));
    final answer = await request.close();
    final text = await answer.transform(const Utf8Decoder(allowMalformed: true)).join();
    Object? body;
    try {
      body = jsonDecode(text);
    } on FormatException {
      body = null;
    }
    if (answer.statusCode != 200) {
      final said = body is Json ? body['error'] : null;
      throw ApiError(said is String ? said : 'The receiver answered with an error (${answer.statusCode})',
          status: answer.statusCode, login: answer.statusCode == 401);
    }
    if (body is! Json) throw const ApiError('This address answers, but it is not BoxDeck');
    return body;
  }

  Future<List<Bouquet>> bouquets() async =>
      [for (final b in (await get('api/bouquets'))['bouquets'] as List? ?? const []) Bouquet(b as Json)];

  Future<List<Entry>> channels(String file) async => [
        for (final i in (await get('api/channels?bouquet=${Uri.encodeQueryComponent(file)}'))['items'] as List? ?? const [])
          Entry.of(i as Json)
      ];

  /// The broadcast as it is first: the receiver's list has only what it transcodes, for browsers.
  Future<List<Quality>> qualities() async =>
      [Quality.original, for (final q in (await get('api/qualities'))['qualities'] as List? ?? const []) Quality(q as Json)];

  Future<(Programme?, Programme?)> epg(String ref) async {
    final d = await get('api/epg?ref=${Uri.encodeQueryComponent(ref)}');
    return (Programme.of(d['now']), Programme.of(d['next']));
  }

  /// Where the channel's stream is, under [base]. For an IPTV entry the receiver says what kind it is.
  Future<String> streamPath(Channel c, String quality) async {
    if (!c.isIptv) return 'stream?ref=${Uri.encodeQueryComponent(c.ref)}&q=$quality';
    final path = 'iptv/${c.ref.substring(5)}';
    final kind = (await get('$path?kind=1', timeout: const Duration(seconds: 25)))['kind'];
    return kind == 'hls' ? '$path.m3u8' : kind == 'ts' ? '$path.ts' : path;
  }

  /// The receiver's half of the log (BoxDeck 1.3.1 and later). Never fails.
  Future<List<String>> watchLog() async {
    try {
      final d = await get('api/watch/log', timeout: const Duration(seconds: 6));
      return [for (final part in ['box', 'steps']) ...(d[part] as List? ?? const []).map((l) => '$l')];
    } on ApiError catch (e) {
      return ['none: $e'];
    }
  }

  void close() => client.close(force: true);
}
