import 'dart:convert';
import 'dart:io';

import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/players/engine.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A receiver that wants the password "right", root's or of the user "kids", as the plugin's `auth.py` and `viewers.py`.
class LockedReceiver {
  LockedReceiver(this.server) {
    server.listen(_answer);
  }

  static Future<LockedReceiver> plain() async => LockedReceiver(await HttpServer.bind(InternetAddress.loopbackIPv4, 0));

  static Future<LockedReceiver> secure(String certificate) async => LockedReceiver(await HttpServer.bindSecure(
      InternetAddress.loopbackIPv4,
      0,
      SecurityContext(withTrustedRoots: false)
        ..useCertificateChain('test/certificates/$certificate.crt')
        ..usePrivateKey('test/certificates/$certificate.key')));

  final HttpServer server;
  final asked = <String>[];
  String? login = 'secret-1';
  bool users = true;

  Uri base(String scheme) => Uri.parse('$scheme://127.0.0.1:${server.port}/');

  Future<void> _answer(HttpRequest r) async {
    asked.add(r.uri.path);
    bool has(String cookie) => login != null && r.cookies.any((c) => c.name == cookie && c.value == login);
    final kids = users && has('boxdeck_viewer'), known = kids || has('boxdeck_session');
    var (status, body) = (200, <String, Object?>{});
    switch (r.uri.path) {
      case '/api/session':
        body = {'logged_in': known, 'login_needed': true, 'api_version': 1, 'capabilities': [if (users) 'users'], if (kids) 'user': 'kids'};
      case '/api/login':
        final sent = jsonDecode(await utf8.decodeStream(r)) as Json;
        if (r.headers.contentType?.mimeType != 'application/json' || sent['password'] != 'right') {
          (status, body) = (403, {'error': 'Wrong password'});
        } else {
          r.response.headers.add('set-cookie', '${users && sent['username'] == 'kids' ? 'boxdeck_viewer' : 'boxdeck_session'}=$login; Max-Age=2592000; Path=/; HttpOnly; SameSite=strict');
        }
      case '/api/logout' when known:
        login = null;
      case _ when !known:
        (status, body) = (401, {'error': 'Log in first', 'login': true});
      case '/api/qualities':
        body = {'qualities': [{'id': 'hd', 'label': 'HD'}], 'original': !kids};
      case '/api/bouquets':
        body = {'bouquets': [{'file': 'a.tv', 'name': 'News'}]};
      case '/api/channels':
        body = {'items': [{'type': 'channel', 'ref': '1:0:19:1:2:3:4:0:0:0:', 'name': 'One', 'available': true, 'stream': 'stream?ref=one', 'kind': 'ts'}]};
    }
    r.response.statusCode = status;
    r.response.write(jsonEncode(body));
    await r.response.close();
  }
}

/// Asks the relay once.
class _Engine extends PlayerEngine {
  @override
  int get position => 0;
  @override
  set volume(double value) {}
  @override
  Future<void> open(String url) async => (await (await HttpClient().getUrl(Uri.parse(url))).close()).drain<void>().ignore();
  @override
  Future<void> stop() async {}
  @override
  Widget view() => const SizedBox();
  @override
  Future<void> dispose() async {}
}

Matcher refused(Matcher Function(TypeMatcher<ApiError>) how) => throwsA(how(isA<ApiError>()));

void main() {
  late LockedReceiver box;
  tearDown(() => box.server.close(force: true));

  test('the password once, then the login goes with each request, until the logout', () async {
    box = await LockedReceiver.plain();
    final api = BoxDeckApi(box.base('http'));
    addTearDown(api.close);
    expect(await api.loginNeeded(), true);
    await expectLater(api.bouquets(), refused((e) => e.having((e) => e.login, 'login', true)));
    await expectLater(api.login('wrong'), refused((e) => e.having((e) => e.message, 'message', 'Wrong password').having((e) => e.login, 'login', false)));
    await api.login('right');
    expect(await api.loginNeeded(), false);
    expect((await api.bouquets()).single.name, 'News');
    await api.logout();
    expect(api.token, null);
    expect(box.login, null);
  });

  test('a user has a login of their own', () async {
    box = await LockedReceiver.plain();
    final api = BoxDeckApi(box.base('http'), user: 'kids');
    addTearDown(api.close);
    expect(await api.loginNeeded(), true);
    await api.login('right');
    expect(await api.loginNeeded(), false);
    expect((await api.qualities()).map((q) => q.id), ['hd']);
    final root = BoxDeckApi(box.base('http'), token: api.token);
    addTearDown(root.close);
    expect((await root.qualities()).map((q) => q.id), ['raw', 'hd']);
  });

  test('a receiver that knows no users gives nobody more than they asked', () async {
    box = await LockedReceiver.plain();
    box.users = false;
    final api = BoxDeckApi(box.base('http'), user: 'kids');
    addTearDown(api.close);
    await expectLater(api.login('right'), refused((e) => e.having((e) => e.message, 'message', contains('no login'))));
    await expectLater(api.loginNeeded(), refused((e) => e.having((e) => e.message, 'message', contains('no users'))));
  });

  test('several users and receivers are remembered, the last one first', () async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    box = await LockedReceiver.plain();
    final logins = Logins(await SharedPreferences.getInstance());
    final here = box.base('http'), kids = Place(here, 'kids'), all = Place(here), other = Place(parseAddress('tv.example')!, 'kids');
    for (final p in [kids, all, other, all]) {
      await logins.opened(p);
    }
    expect(logins.places, [all, other, kids]);
    expect([for (final p in logins.places) p.host], ['127.0.0.1:${box.server.port}', 'tv.example', '127.0.0.1:${box.server.port}']);
    await logins.save(kids, 'secret-1');
    expect([logins.api(all).token, logins.api(other).token, logins.api(kids).token], [null, null, 'secret-1']);
    await logins.forget(kids);
    expect(logins.places, [all, other]);
    expect(box.login, null); // ended there too
  });

  test('the login goes to the receiver only', () async {
    box = await LockedReceiver.plain();
    final api = BoxDeckApi(box.base('http'), token: 'secret-1');
    addTearDown(api.close);
    for (final elsewhere in ['http://localhost:${box.server.port}/x', '//elsewhere.example/x', 'https://127.0.0.1:${box.server.port}/x']) {
      await expectLater(api.open(elsewhere), refused((e) => e), reason: elsewhere);
    }
  });

  test('the password never crosses the internet in clear', () async {
    box = await LockedReceiver.plain();
    final api = BoxDeckApi(Uri.parse('http://tv.example:8099/'));
    addTearDown(api.close);
    await expectLater(api.login('right'), refused((e) => e.having((e) => e.message, 'message', contains('https://'))));
  });

  test('a certificate nobody vouches for: only the one accepted', () async {
    box = await LockedReceiver.secure('box');
    final first = BoxDeckApi(box.base('https'));
    addTearDown(first.close);
    String? print;
    try {
      await first.loginNeeded();
    } on ApiError catch (e) {
      print = e.certificate;
    }
    expect(print, matches(RegExp(r'^([0-9A-F]{2}:){31}[0-9A-F]{2}$')));
    expect(box.asked, isEmpty);

    final trusting = BoxDeckApi(box.base('https'), trusted: print);
    addTearDown(trusting.close);
    await trusting.login('right');
    expect(trusting.token, 'secret-1');

    final impostor = await LockedReceiver.secure('impostor');
    addTearDown(() => impostor.server.close(force: true));
    final fooled = BoxDeckApi(impostor.base('https'), trusted: print);
    addTearDown(fooled.close);
    await expectLater(fooled.login('right'), refused((e) => e.having((e) => e.certificate, 'certificate', isNotNull)));
    expect(impostor.asked, isEmpty);
  });

  test('the login is kept, not the password; a login that ended asks at once', () async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    box = await LockedReceiver.plain();
    final settings = await SharedPreferences.getInstance(), base = box.base('http');
    final place = Place(base), before = Logins(settings), api = before.api(place);
    await api.login('right');
    await before.save(place, api.token!);
    api.close();
    expect(await const FlutterSecureStorage().readAll(), {'login http://127.0.0.1:${box.server.port}': 'secret-1'});

    final logins = Logins(settings);
    await logins.load();
    final watch = WatchController(logins.api(place), _Engine(), settings);
    addTearDown(watch.dispose);
    var shutOut = 0;
    watch.onShutOut = () => shutOut++;
    await watch.start();
    expect((watch.playable.single.name, shutOut), ('One', 0));

    box.login = null; // root's password was changed
    watch.play(watch.playable.single);
    for (var i = 0; i < 100 && shutOut == 0; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect(shutOut, 1);
    expect(box.asked.where((p) => p == '/stream').length, 1);
    await logins.forget(place);
    expect(await const FlutterSecureStorage().readAll(), isEmpty);
  });
}