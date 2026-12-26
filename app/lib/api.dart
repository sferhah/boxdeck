/// BoxDeck's API on the receiver.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

import 'models.dart';

/// What went wrong, in words for the person watching. status: the HTTP code, 0 if the receiver didn't answer.
class ApiError implements Exception {
  const ApiError(this.message, {this.status = 0, this.login = false, this.certificate});
  final String message;
  final int status;

  /// The receiver wants root's password.
  final bool login;

  /// The fingerprint of the receiver's certificate, when that is what stopped the connection: nobody known vouches for it.
  final String? certificate;

  /// Trying again won't help: the first screen has to ask.
  bool get needsPerson => login || certificate != null;

  @override
  String toString() => message;
}

/// The receiver's address as people type it: "192.168.1.20", "box.local:8099", "https://name.example:8443/watch".
/// Without a port: BoxDeck's own. Without http or https: http at home, https for a name or address of the internet.
/// Null if it can't be one.
Uri? parseAddress(String typed) {
  var text = typed.trim();
  if (text.isEmpty || text.contains(RegExp(r'\s'))) return null;
  if (!text.contains('://')) {
    final host = Uri.tryParse('http://$text')?.host ?? '';
    text = '${isAtHome(host) ? 'http' : 'https'}://$text';
  }
  final u = Uri.tryParse(text);
  if (u == null || !(u.isScheme('http') || u.isScheme('https')) || u.host.isEmpty || u.userInfo.isNotEmpty) return null;
  final given = RegExp(r'^https?://(\[[^\]]*\]|[^/:]*):\d+').hasMatch(text.toLowerCase());
  return Uri(scheme: u.scheme, host: u.host, port: given ? u.port : (u.isScheme('https') ? 8443 : 8099), path: '/');
}

/// An address only a home network (or a VPN into it) has: a private one, or a local name. As the plugin's `auth.py`.
bool isAtHome(String host) {
  final address = InternetAddress.tryParse(host);
  if (address == null) {
    final name = host.toLowerCase();
    return !name.contains('.') || const ['.local', '.lan', '.home', '.home.arpa', '.internal', '.localdomain'].any(name.endsWith);
  }
  final b = address.rawAddress;
  if (address.type == InternetAddressType.IPv4) {
    return b[0] == 10 || b[0] == 127 || b[0] == 172 && b[1] >> 4 == 1 || b[0] == 192 && b[1] == 168 || b[0] == 169 && b[1] == 254;
  }
  return address.isLoopback || address.isLinkLocal || b[0] & 0xFE == 0xFC;
}

/// A certificate's SHA-256, written as on BoxDeck's Security screen (AB:CD:...).
String fingerprint(X509Certificate c) =>
    [for (final b in sha256.convert(c.der).bytes) b.toRadixString(16).padLeft(2, '0').toUpperCase()].join(':');

class BoxDeckApi {
  /// [user]: who only watches, '' for everything. [token]: their login. [trusted]: the fingerprint of a certificate the person accepted.
  BoxDeckApi(this.base, {this.user = '', this.token, this.trusted}) {
    client.badCertificateCallback = (certificate, _, _) {
      final print = fingerprint(certificate);
      if (print == trusted) return true;
      _refused = print;
      return false;
    };
  }

  String get _cookie => user.isEmpty ? 'boxdeck_session' : 'boxdeck_viewer';

  final Uri base;
  final String user;
  String? token;
  final String? trusted;
  String? _refused;

  /// What the receiver can do, as [session] last heard.
  Abilities abilities = const Abilities.unknown();
  final HttpClient client = HttpClient()
    ..connectionTimeout = const Duration(seconds: 6)
    ..idleTimeout = const Duration(seconds: 20)
    ..userAgent = 'BoxDeck TV';

  /// A request to the receiver, with the login. Only to the receiver: a playlist's address could lead elsewhere.
  Future<HttpClientRequest> open(String path, {String method = 'GET'}) async {
    final url = base.resolve(path);
    if (url.origin != base.origin) throw ApiError('Not an address of the receiver: ${url.host}');
    final request = await client.openUrl(method, url);
    final login = token;
    if (login != null) request.headers.set(HttpHeaders.cookieHeader, '$_cookie=$login');
    return request;
  }

  Future<Json> get(String path, {Duration timeout = const Duration(seconds: 15)}) async => (await _ask(path, timeout: timeout)).$1;

  /// Who is logged in, and what the receiver can do. Asked before anything else: nothing else is understood for sure if it is too new.
  Future<Json> session() async {
    final session = await get('api/session');
    if (!session.containsKey('login_needed')) throw const ApiError('This address answers, but it is not BoxDeck');
    abilities = Abilities(session);
    if (abilities.tooNew) throw const ApiError('This receiver needs a newer BoxDeck TV: update the app');
    return session;
  }

  /// Whether the receiver wants the password before anything else. A user's, always: at home, the receiver may ask nobody.
  Future<bool> loginNeeded() async {
    final session = await this.session();
    if (user.isNotEmpty) {
      if (!abilities.can('users')) throw const ApiError('This receiver has no users: leave “User” empty');
      return session['user'] != user;
    }
    return session['login_needed'] == true && session['logged_in'] != true;
  }

  /// Logs in with the user's password, or root's, which is not kept: [token] is, for as long as the receiver takes it.
  Future<void> login(String password) async {
    if (!base.isScheme('https') && !isAtHome(base.host)) {
      throw const ApiError('Outside the home network, the address must start with https://');
    }
    final (_, cookies) = await _ask('api/login', send: {if (user.isNotEmpty) 'username': user, 'password': password});
    token = cookies.where((c) => c.name == _cookie && c.value.isNotEmpty).firstOrNull?.value;
    if (token == null) {
      throw ApiError(user.isEmpty ? 'The receiver gave no login' : 'The BoxDeck of this receiver is too old for users: update it');
    }
  }

  /// Ends the login on the receiver too, if it can be reached.
  Future<void> logout() async {
    try {
      await _ask('api/logout', send: {}, timeout: const Duration(seconds: 6));
    } on ApiError {
      // it ends by itself one day
    }
    token = null;
  }

  Future<(Json, List<Cookie>)> _ask(String path, {Json? send, Duration timeout = const Duration(seconds: 15)}) async {
    _refused = null;
    try {
      return await _answer(path, send).timeout(timeout);
    } on TimeoutException {
      throw const ApiError('The receiver does not answer');
    } on IOException {
      final print = _refused;
      if (print != null) {
        throw ApiError(
            trusted == null
                ? 'No known authority vouches for this receiver\'s certificate'
                : 'The receiver\'s certificate is not the one you trusted before',
            certificate: print);
      }
      throw ApiError('The receiver can\'t be reached at ${base.host}');
    }
  }

  Future<(Json, List<Cookie>)> _answer(String path, Json? send) async {
    final request = await open(path, method: send == null ? 'GET' : 'POST');
    if (send != null) {
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode(send));
    }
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
    return (body, answer.cookies);
  }

  Future<List<Bouquet>> bouquets() async =>
      [for (final b in (await get('api/bouquets'))['bouquets'] as List? ?? const []) Bouquet(b as Json)];

  Future<List<Entry>> channels(String file) async => [
        for (final i in (await get('api/channels?bouquet=${Uri.encodeQueryComponent(file)}'))['items'] as List? ?? const [])
          Entry.of(abilities.can('logos') ? i as Json : {...i as Json, 'logo': null})
      ];

  /// The broadcast as it is first: the receiver's list has only what it transcodes, for browsers.
  Future<List<Quality>> qualities() async {
    final d = await get('api/qualities');
    return [if (d['original'] != false) Quality.original, for (final q in d['qualities'] as List? ?? const []) Quality(q as Json)];
  }

  Future<(Programme?, Programme?)> epg(String ref) async {
    final d = await get('api/epg?ref=${Uri.encodeQueryComponent(ref)}');
    return (Programme.of(d['now']), Programme.of(d['next']));
  }

  /// Where the channel's stream is, under [base]. [quality]: empty where there is nothing to choose. If the receiver didn't
  /// say what kind it is, it is asked: a player looks at how an address ends.
  Future<String> streamPath(Channel c, String quality) async {
    String add(String what) => '${c.stream}${c.stream.contains('?') ? '&' : '?'}$what';
    if (c.kind != null) return quality.isEmpty ? c.stream : add('q=$quality');
    final kind = (await get(add('kind=1'), timeout: const Duration(seconds: 25)))['kind'];
    return '${c.stream}${const {'hls': '.m3u8', 'ts': '.ts'}[kind] ?? ''}';
  }

  /// The receiver's half of the log (BoxDeck 1.3.1 and later). Never fails.
  Future<List<String>> watchLog() async {
    if (!abilities.can('log')) return ['none: this receiver gives none'];
    try {
      final d = await get('api/watch/log', timeout: const Duration(seconds: 6));
      return [for (final part in ['box', 'steps']) ...(d[part] as List? ?? const []).map((l) => '$l')];
    } on ApiError catch (e) {
      return ['none: $e'];
    }
  }

  void close() => client.close(force: true);
}
