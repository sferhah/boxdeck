/// The server's API (docs/PROTOCOL.md): BoxDeck on a receiver, or any other that answers the same.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:ui' show PlatformDispatcher;

import 'package:crypto/crypto.dart';

import 'i18n.dart';
import 'models.dart';
import 'trace.dart';

/// What went wrong, in words for the person watching. status: the HTTP code, 0 if the server didn't answer.
class ApiError implements Exception {
  const ApiError(this.message, {this.status = 0, this.login = false, this.certificate, this.at});
  final String message;
  final int status;

  /// The server wants a password.
  final bool login;

  /// The fingerprint of the server's certificate, when that is what stopped the connection: nobody known vouches for it.
  final String? certificate;

  /// The address that was asked: a server can have several.
  final Uri? at;

  /// Trying again won't help: the first screen has to ask.
  bool get needsPerson => login || certificate != null;

  @override
  String toString() => message;
}

/// The server's address as people type it: "192.168.1.20", "box.local:8099", "https://name.example:8443/watch".
/// Without a port: the protocol's, or the web's own (443, 80) for a server in a folder of a site, "https://name.example/tv".
/// Without http or https: http at home, https for a name or address of the internet. It ends with a slash.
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
  if (u.host.contains('%') && !u.host.contains(':')) return null; // an accent, as in a name typed here by mistake: nobody can ask such an address
  final given = RegExp(r'^https?://(\[[^\]]*\]|[^/:]*):\d+').hasMatch(text.toLowerCase());
  final folder = u.path.replaceFirst(RegExp(r'(/watch)?/*$'), ''); // the page's address, as copied from a browser, is the server's
  final usual = folder.isNotEmpty ? u.port : u.isScheme('https') ? 8443 : 8099;
  return Uri(scheme: u.scheme, host: u.host, port: given ? u.port : usual, path: '$folder/');
}

/// Where the same server may be too: on the internet, its router may forward the web's own port (443) and not the usual one.
/// Null for any other address: a port that was typed is the only one.
Uri? otherAddress(Uri base) =>
    base.isScheme('https') && base.port == 8443 && base.path == '/' && !isAtHome(base.host) ? base.replace(port: 443) : null;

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

/// A certificate's SHA-256, as people compare it (AB:CD:...).
String fingerprint(X509Certificate c) =>
    [for (final b in sha256.convert(c.der).bytes) b.toRadixString(16).padLeft(2, '0').toUpperCase()].join(':');

/// Said with each stream asked for, so the server can end the one before even if it didn't see this app leave it: a number made at each
/// start of the app, which says nothing of the person or the device, and a count. Taken when a channel is opened, not when its request
/// leaves: the request for a channel already left can come last, and must not count as the newer one.
abstract final class Viewer {
  static const header = 'X-Viewer';
  static final String _number = [for (var i = 0; i < 16; i++) Random.secure().nextInt(256).toRadixString(16).padLeft(2, '0')].join();
  static int _asked = 0;
  static String next() => '$_number-${++_asked}';
}

/// One address of a server, with what is kept for it alone: a login never goes to another one.
class Address {
  Address(this.base, {this.token, this.trusted, this.id});
  final Uri base;

  /// The login, and the fingerprint of a certificate the person accepted.
  String? token;
  final String? trusted;

  /// The number the server gave there before; another one now: it is another server, or was installed again.
  final String? id;
}

class BoxDeckApi {
  /// [user]: who only watches, '' for everything. [token]: their login, the cookies the server gave. [trusted]: the fingerprint of a certificate the person accepted.
  /// [other]: where the server may be too, [otherAddress] if it isn't given. [more]: its other addresses; the home network's is used when it answers.
  /// [onId]: told the server's number, and at which address.
  BoxDeckApi(Uri base, {this.user = '', String? token, String? trusted, String? id, this._other, List<Address> more = const [], this.onId})
      : _base = base,
        _own = [Address(base, token: token, trusted: trusted, id: id), ...more] {
    _checkCertificates();
  }

  /// To see who answers at this very address, without a login.
  BoxDeckApi._at(Uri base, String? trusted, {bool soon = false})
      : _base = base,
        _own = [Address(base, trusted: trusted)],
        _other = null,
        _alone = true,
        user = '',
        onId = null {
    if (soon) client.connectionTimeout = const Duration(seconds: 3);
    _checkCertificates();
  }

  void _checkCertificates() {
    client.badCertificateCallback = (certificate, _, _) {
      final print = fingerprint(certificate);
      if (print == trusted) return true;
      _refused = print;
      return false;
    };
  }

  /// This device's languages, for the server's sentences: "fr-FR, ar;q=0.9".
  static String get languages => [
        for (final (i, l) in PlatformDispatcher.instance.locales.take(9).indexed) i == 0 ? l.toLanguageTag() : '${l.toLanguageTag()};q=0.${10 - i}',
      ].join(', ');

  /// Where the server is: the one of its [_ways] that answered last.
  Uri get base => _base;
  Uri _base;
  final List<Address> _own;
  final Uri? _other;
  bool _alone = false;

  /// Each address, and where the same one may be too.
  late final List<(Uri, Address)> _ways = [
    for (final (i, a) in _own.indexed) ...[
      (a.base, a),
      if (_alone ? null : (i == 0 ? _other : null) ?? otherAddress(a.base) case final o?) (o, a),
    ],
  ];

  /// The address in use, as it is kept, and the login that is its own.
  late Address _now = _own.first;
  Uri get address => _now.base;
  String? get token => _now.token;
  set token(String? login) => _now.token = login;
  String? get trusted => _now.trusted;

  final void Function(Uri address, String id)? onId;

  /// The server's number, as [session] last heard.
  String? id;

  /// A password was typed: it can go to any address of the server, and the home network's comes first.
  bool _typed = false;

  /// Times that only an address without a login answered.
  int _strangers = 0;
  bool _been = false;
  Future<void>? _finding;
  List<BoxDeckApi> _asking = const [];
  final String user;
  String? _refused;

  /// What the server can do, as [session] last heard.
  Abilities abilities = const Abilities.unknown();
  final HttpClient client = HttpClient()
    ..connectionTimeout = const Duration(seconds: 6)
    ..idleTimeout = const Duration(seconds: 20)
    ..userAgent = 'BoxDeck TV';

  /// A request to the server, with the login. Only to the server: a playlist's address could lead elsewhere, or to
  /// something else of the same site.
  Future<HttpClientRequest> open(String path, {String method = 'GET'}) async {
    if (_ways.length > 1) await (_finding ??= _find());
    final url = base.resolve(path);
    if (url.origin != base.origin || !url.path.startsWith(base.path)) throw ApiError('Not an address of the server: ${url.host}');
    final HttpClientRequest request;
    try {
      request = await client.openUrl(method, url);
    } on IOException {
      _finding = null; // it may answer at its other address now
      rethrow;
    }
    final login = token, spoken = languages;
    if (spoken.isNotEmpty) request.headers.set(HttpHeaders.acceptLanguageHeader, spoken);
    if (login != null) request.headers.set(HttpHeaders.cookieHeader, login);
    return request;
  }

  /// Asks all its addresses at once, and keeps the best where the server answers ([_choose]). Nothing of the login is sent
  /// before that: something else may be at one of them.
  Future<void> _find() async {
    final asking = _asking = [for (final (at, own) in _ways) BoxDeckApi._at(at, own.trusted, soon: _own.length > 1 && isAtHome(at.host))];
    final errors = List<Object?>.filled(asking.length, null), answers = List<Json?>.filled(asking.length, null), found = Completer<int?>();
    Timer? patience;
    var waited = false;
    void look() {
      if (found.isCompleted) return;
      final (best, sure) = _choose(answers, errors, waited: waited);
      if (sure) return found.complete(best);
      if (best != null) {
        patience ??= Timer(const Duration(seconds: 1), () {
          waited = true;
          look();
        });
      }
    }

    for (final (i, api) in asking.indexed) {
      unawaited(api._recognise().then((session) {
        answers[i] = session;
        look();
      }, onError: (Object e) {
        errors[i] = e;
        look();
      }));
    }
    try {
      final best = await found.future;
      if (best != null) {
        final (at, own) = _ways[best];
        if (_own.length > 1 && !_same(own, answers[best]!)) own.token = null; // the login was for another server
        _base = at;
        _now = own;
        _been = true;
        id = numberOf(answers[best]!);
        trace(_own.length > 1 ? 'the server answers at ${isAtHome(at.host) ? 'home' : 'its address outside'}, port ${at.port}' : 'the server answers on port ${at.port}');
        return;
      }
    } finally {
      patience?.cancel();
      for (final api in asking) {
        api.close();
      }
    }
    _finding = null;
    // The usual address says why. The other one may only ask about its certificate, and only the first time: once the
    // server is known, that is something else than the server, which is just away.
    for (final (i, (at, own)) in _ways.indexed) {
      if (errors[i] case ApiError(:final message, :final certificate?) when own.token == null && own.trusted == null || _own.length > 1 && at == own.base) {
        throw ApiError(message, certificate: certificate, at: own.base);
      }
    }
    throw errors.nonNulls.firstOrNull ?? ApiError(tr('The server can\'t be reached'));
  }

  static bool _same(Address own, Json session) => own.id == null || numberOf(session) == null || own.id == numberOf(session);

  /// The server's number in an `api/session` answer, if it gives one.
  static String? numberOf(Json session) => switch (session['id']) { final String id when id.isNotEmpty && id.length <= 100 => id, _ => null };

  /// Which of the [_ways] to use, and whether that is sure: while it isn't, a better one may answer.
  /// The first one that answers, for a server with one address. With several: one that gives the number it gave before; where there is a
  /// login, or nobody is asked for one, then at home. Without any login, only once the others gave up: the password has to be typed there.
  (int?, bool) _choose(List<Json?> answers, List<Object?> errors, {required bool waited}) {
    final answered = [for (var i = 0; i < _ways.length; i++) if (answers[i] != null) i];
    final left = [for (var i = 0; i < _ways.length; i++) if (answers[i] == null && errors[i] == null) i];
    if (_own.length == 1) return (answered.firstOrNull, answered.isNotEmpty || left.isEmpty);
    bool home(int i) => isAtHome(_ways[i].$1.host);
    int? best(Iterable<int> of) => of.where(home).firstOrNull ?? of.firstOrNull;
    bool others(int than) => left.any((i) => _ways[i].$2 != _ways[than].$2);
    final right = answered.where((i) => _same(_ways[i].$2, answers[i]!));
    final open = best(right.where((i) => _typed || _ways[i].$2.token != null || user.isEmpty && answers[i]!['login_needed'] == false));
    if (open != null) {
      if (!home(open) && !waited && left.any((i) => home(i) && _ways[i].$2 != _ways[open].$2)) return (open, false);
      _strangers = 0;
      return (open, true);
    }
    final stranger = best(right) ?? (left.isEmpty ? answered.firstOrNull : null);
    if (stranger == null) return (null, left.isEmpty);
    if (others(stranger)) return (null, false);
    // while watching, the usual address may just be slow to come back: nobody is asked for a password at once
    if (_been && _now != _ways[stranger].$2 && ++_strangers < 3) return (null, true);
    _strangers = 0;
    return (stranger, true);
  }

  Future<Json> _recognise() async {
    final session = await get('api/session', timeout: const Duration(seconds: 8));
    if (!session.containsKey('login_needed')) throw ApiError(tr('This address answers, but it is no server for BoxDeck TV'));
    return session;
  }

  Future<Json> get(String path, {Duration timeout = const Duration(seconds: 15), String? viewer}) async =>
      (await _ask(path, timeout: timeout, viewer: viewer)).$1;

  /// Who is logged in, and what the server can do. Asked before anything else: nothing else is understood for sure if it speaks another protocol.
  Future<Json> session() async {
    final session = await get('api/session');
    if (!session.containsKey('login_needed')) throw ApiError(tr('This address answers, but it is no server for BoxDeck TV'));
    abilities = Abilities(session);
    if (id = numberOf(session) case final number?) onId?.call(address, number);
    if (!abilities.understood) {
      throw ApiError(abilities.appTooOld ? tr('This server needs a newer BoxDeck TV: update the app') : tr('This server is too old for this app: update it'));
    }
    return session;
  }

  /// Whether the server wants the password before anything else. A user's, always: at home, the server may ask nobody.
  Future<bool> loginNeeded() async {
    final session = await this.session();
    if (user.isNotEmpty) {
      if (!abilities.can('users')) throw ApiError(tr('This server has no users: leave “User” empty'));
      return session['user'] != user;
    }
    return session['login_needed'] == true && session['logged_in'] != true;
  }

  /// Logs in with the user's password, or the one for everything, which is not kept: [token] is, for as long as the server takes it.
  Future<void> login(String password) async {
    if (_own.length > 1) {
      _typed = true;
      try {
        await (_finding = _find());
      } finally {
        _typed = false;
      }
    }
    if (!base.isScheme('https') && !isAtHome(base.host)) {
      throw ApiError(tr('Outside the home network, the address must start with https://'));
    }
    final (answer, cookies) = await _ask('api/login', send: {if (user.isNotEmpty) 'username': user, 'password': password});
    final given = [for (final c in cookies) if (c.value.isNotEmpty) '${c.name}=${c.value}'];
    if (given.isEmpty) throw ApiError(tr('The server gave no login'));
    token = given.join('; ');
    if (user.isEmpty || answer['user'] == user) return;
    await logout(); // it took the password for everything: more than was asked for
    throw ApiError(tr('This server has no user “{0}”: leave “User” empty', [user]));
  }

  /// Ends the login on the server too, if it can be reached.
  Future<void> logout() async {
    try {
      await _ask('api/logout', send: {}, timeout: const Duration(seconds: 6));
    } on ApiError {
      // it ends by itself one day
    }
    token = null;
  }

  Future<(Json, List<Cookie>)> _ask(String path, {Json? send, Duration timeout = const Duration(seconds: 15), String? viewer}) async {
    _refused = null;
    try {
      return await _answer(path, send, viewer).timeout(timeout);
    } on TimeoutException {
      _finding = null;
      throw ApiError(tr('The server does not answer'));
    } on IOException {
      _finding = null; // a connection kept from before may be the one that is lost
      final print = _refused;
      if (print != null) {
        throw ApiError(
            trusted == null
                ? tr('No known authority vouches for this server\'s certificate')
                : tr('The server\'s certificate is not the one you trusted before'),
            certificate: print,
            at: address);
      }
      throw ApiError(tr('The server can\'t be reached at {0}', [base.host]));
    }
  }

  Future<(Json, List<Cookie>)> _answer(String path, Json? send, String? viewer) async {
    final request = await open(path, method: send == null ? 'GET' : 'POST');
    if (viewer != null) request.headers.set(Viewer.header, viewer);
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
      throw ApiError(said is String ? said : tr('The server answered with an error ({0})', [answer.statusCode]),
          status: answer.statusCode, login: answer.statusCode == 401);
    }
    if (body is! Json) throw ApiError(tr('This address answers, but it is no server for BoxDeck TV'));
    return (body, answer.cookies);
  }

  Future<List<ChannelList>> lists() async =>
      [for (final b in (await get('api/watch/lists'))['lists'] as List? ?? const []) ChannelList(b as Json)];

  Future<List<Entry>> channels(String list) async => [
        for (final i in (await get('api/watch/channels?list=${Uri.encodeQueryComponent(list)}'))['items'] as List? ?? const [])
          Entry.of(i as Json)
      ];

  /// The broadcast as it is first: the server's list has only what it transcodes, for browsers.
  Future<List<Quality>> qualities() async {
    final d = await get('api/watch/qualities');
    return [if (d['original'] == true) Quality.original, for (final q in d['qualities'] as List? ?? const []) Quality(q as Json)];
  }

  Future<(Programme?, Programme?)> epg(String ref) async {
    final d = await get('api/watch/epg?ref=${Uri.encodeQueryComponent(ref)}');
    return (Programme.of(d['now']), Programme.of(d['next']));
  }

  /// Where the channel's stream is, under [base]. [quality]: empty where there is nothing to choose. If the server didn't
  /// say what kind it is, it is asked: a player looks at how an address ends.
  Future<String> streamPath(Channel c, String quality) async {
    String add(String what) => '${c.stream}${c.stream.contains('?') ? '&' : '?'}$what';
    if (c.kind != null) return quality.isEmpty ? c.stream : add('q=$quality');
    final kind = (await get(add('kind=1'), timeout: const Duration(seconds: 25), viewer: Viewer.next()))['kind'];
    return '${c.stream}${const {'hls': '.m3u8', 'ts': '.ts'}[kind] ?? ''}';
  }

  /// The server's half of the log. Never fails.
  Future<List<String>> watchLog() async {
    if (!abilities.can('log')) return ['none: this server gives none'];
    try {
      final d = await get('api/watch/log', timeout: const Duration(seconds: 6));
      return [for (final part in ['box', 'steps']) ...(d[part] as List? ?? const []).map((l) => '$l')];
    } on ApiError catch (e) {
      return ['none: $e'];
    }
  }

  void close() {
    client.close(force: true);
    for (final api in _asking) {
      api.client.close(force: true);
    }
  }
}
