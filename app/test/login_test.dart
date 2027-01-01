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

/// A server that wants the password "right", root's or of the user "kids", as the plugin's `auth.py` and `viewers.py`.
class LockedServer {
  LockedServer(this.server) {
    server.listen(_answer);
  }

  static Future<LockedServer> plain() async => LockedServer(await HttpServer.bind(InternetAddress.loopbackIPv4, 0));

  static Future<LockedServer> secure(String certificate) async => LockedServer(await HttpServer.bindSecure(
      InternetAddress.loopbackIPv4,
      0,
      SecurityContext(withTrustedRoots: false)
        ..useCertificateChain('test/certificates/$certificate.crt')
        ..usePrivateKey('test/certificates/$certificate.key')));

  final HttpServer server;
  final asked = <String>[];
  String? login = 'secret-1', id;
  bool users = true, open = false;

  /// The cookies that came.
  final cookies = <String>{};

  Uri base(String scheme) => Uri.parse('$scheme://127.0.0.1:${server.port}/');

  Future<void> _answer(HttpRequest r) async {
    asked.add(r.uri.path);
    cookies.addAll([for (final c in r.cookies) '${c.name}=${c.value}']);
    bool has(String cookie) => login != null && r.cookies.any((c) => c.name == cookie && c.value == login);
    final kids = users && has('one'), known = kids || has('all');
    var (status, body) = (200, <String, Object?>{});
    switch (r.uri.path) {
      case '/api/session':
        body = {'logged_in': known, 'login_needed': !open, 'id': id, 'api_version': 2, 'capabilities': [if (users) 'users'], if (kids) 'user': 'kids'};
      case '/api/login':
        final sent = jsonDecode(await utf8.decodeStream(r)) as Json;
        if (r.headers.contentType?.mimeType != 'application/json' || sent['password'] != 'right') {
          (status, body) = (403, {'error': 'Wrong password'});
        } else {
          final one = users && sent['username'] == 'kids';
          if (one) body = {'user': 'kids'};
          r.response.headers.add('set-cookie', '${one ? 'one' : 'all'}=$login; Max-Age=2592000; Path=/; HttpOnly; SameSite=strict');
        }
      case '/api/logout' when known:
        login = null;
      case _ when !known && !open:
        (status, body) = (401, {'error': 'Log in first', 'login': true});
      case '/api/watch/qualities':
        body = {'qualities': [{'id': 'hd', 'label': 'HD'}], 'original': !kids};
      case '/api/watch/lists':
        body = {'lists': [{'id': 'a.tv', 'name': 'News'}]};
      case '/api/watch/channels':
        body = {'items': [{'type': 'channel', 'ref': '1:0:19:1:2:3:4:0:0:0:', 'name': 'One', 'available': true, 'stream': 'stream?ref=one', 'kind': 'ts'}]};
    }
    r.response.statusCode = status;
    r.response.write(jsonEncode(body));
    await r.response.close();
  }
}

/// Leads these names to servers of this computer.
class _Names extends HttpOverrides {
  _Names(this.names);
  final Map<String, LockedServer> names;
  @override
  HttpClient createHttpClient(SecurityContext? context) => super.createHttpClient(context)
    ..connectionFactory = (url, _, _) => Socket.startConnect(InternetAddress.loopbackIPv4, names[url.host]?.server.port ?? url.port);
}

/// Asks the relay once.
class _Engine extends PlayerEngine {
  @override
  int get position => 0;
  @override
  set volume(double value) {}
  @override
  Future<void> open(String url, {int from = 0}) async => (await (await HttpClient().getUrl(Uri.parse(url))).close()).drain<void>().ignore();
  @override
  Future<void> stop() async {}
  @override
  Widget view() => const SizedBox();
  @override
  Future<void> dispose() async {}
}

Matcher refused(Matcher Function(TypeMatcher<ApiError>) how) => throwsA(how(isA<ApiError>()));

void main() {
  late LockedServer box;
  tearDown(() => box.server.close(force: true));

  test('the password once, then the login goes with each request, until the logout', () async {
    box = await LockedServer.plain();
    final api = BoxDeckApi(box.base('http'));
    addTearDown(api.close);
    expect(await api.loginNeeded(), true);
    await expectLater(api.lists(), refused((e) => e.having((e) => e.login, 'login', true)));
    await expectLater(api.login('wrong'), refused((e) => e.having((e) => e.message, 'message', 'Wrong password').having((e) => e.login, 'login', false)));
    await api.login('right');
    expect(await api.loginNeeded(), false);
    expect((await api.lists()).single.name, 'News');
    await api.logout();
    expect(api.token, null);
    expect(box.login, null);
  });

  test('a user has a login of their own', () async {
    box = await LockedServer.plain();
    final api = BoxDeckApi(box.base('http'), user: 'kids');
    addTearDown(api.close);
    expect(await api.loginNeeded(), true);
    await api.login('right');
    expect(await api.loginNeeded(), false);
    expect((await api.qualities()).map((q) => q.id), ['hd']);
    final root = BoxDeckApi(box.base('http'));
    addTearDown(root.close);
    await root.login('right');
    expect((await root.qualities()).map((q) => q.id), ['raw', 'hd']);
  });

  test('a server that knows no users gives nobody more than they asked', () async {
    box = await LockedServer.plain();
    box.users = false;
    final api = BoxDeckApi(box.base('http'), user: 'kids');
    addTearDown(api.close);
    await expectLater(api.login('right'), refused((e) => e.having((e) => e.message, 'message', contains('no user “kids”'))));
    expect((api.token, box.login), (null, null)); // nothing of it is left
    await expectLater(api.loginNeeded(), refused((e) => e.having((e) => e.message, 'message', contains('no users'))));
  });

  test('several users and servers are remembered, the last one first', () async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    box = await LockedServer.plain();
    final logins = Logins(await SharedPreferences.getInstance());
    final here = box.base('http'), kids = Place(here, 'kids'), all = Place(here), other = Place(parseAddress('tv.example')!, 'kids');
    for (final p in [kids, all, other, all]) {
      await logins.opened(p);
    }
    expect(logins.places, [all, other, kids]);
    expect([for (final p in logins.places) p.host], ['127.0.0.1:${box.server.port}', 'tv.example', '127.0.0.1:${box.server.port}']);
    await logins.save(kids, 'one=secret-1');
    expect([logins.api(all).token, logins.api(other).token, logins.api(kids).token], [null, null, 'one=secret-1']);
    await logins.forget(kids);
    expect(logins.places, [all, other]);
    expect(box.login, null); // ended there too
  });

  test('an address is kept whole: its port, its folder', () {
    for (final (typed, shown) in [
      ('https://tv.example', 'tv.example'),
      ('https://tv.example:443', 'tv.example:443'),
      ('https://tv.example/a', 'tv.example/a'),
      ('https://tv.example:8443/a', 'tv.example:8443/a'),
      ('http://box:80', 'box:80'),
      ('http://box:8099/a', 'box:8099/a'),
    ]) {
      final place = Place(parseAddress(typed)!, 'kids');
      expect(place.host, shown);
      expect(Place.read('$place')!.base, place.base, reason: '$place');
      expect(parseAddress('${place.base.scheme}://${place.host}'), place.base, reason: 'as the first screen writes it again');
    }
  });

  test('a server in a folder of a site: everything is asked there, and the login goes nowhere else', () async {
    box = await LockedServer.plain();
    final api = BoxDeckApi(parseAddress('127.0.0.1:${box.server.port}/tv')!, token: 'all=secret-1');
    addTearDown(api.close);
    await api.get('api/session').then((_) {}, onError: (Object _) {});
    expect(box.asked, ['/tv/api/session']);
    for (final elsewhere in ['/api/session', '../App', 'iptv/../../App', '%2e%2e/App', '/tvs/x']) {
      await expectLater(api.open(elsewhere), refused((e) => e), reason: elsewhere);
    }
    expect(box.asked, hasLength(1));
  });

  test('the login goes to the server only', () async {
    box = await LockedServer.plain();
    final api = BoxDeckApi(box.base('http'), token: 'all=secret-1');
    addTearDown(api.close);
    for (final elsewhere in ['http://localhost:${box.server.port}/x', '//elsewhere.example/x', 'https://127.0.0.1:${box.server.port}/x']) {
      await expectLater(api.open(elsewhere), refused((e) => e), reason: elsewhere);
    }
  });

  test('the password never crosses the internet in clear', () async {
    box = await LockedServer.plain();
    final api = BoxDeckApi(Uri.parse('http://tv.example:8099/'));
    addTearDown(api.close);
    await expectLater(api.login('right'), refused((e) => e.having((e) => e.message, 'message', contains('https://'))));
  });

  test('a certificate nobody vouches for: only the one accepted', () async {
    box = await LockedServer.secure('box');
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
    expect(trusting.token, 'all=secret-1');

    final impostor = await LockedServer.secure('impostor');
    addTearDown(() => impostor.server.close(force: true));
    final fooled = BoxDeckApi(impostor.base('https'), trusted: print);
    addTearDown(fooled.close);
    await expectLater(fooled.login('right'), refused((e) => e.having((e) => e.certificate, 'certificate', isNotNull)));
    expect(impostor.asked, isEmpty);
  });

  group('a server with two addresses', () {
    late Uri closed;
    setUp(() async {
      final gone = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      closed = Uri.parse('http://127.0.0.1:${gone.port}/');
      await gone.close(force: true);
    });

    test('is found at the one that answers, whichever it is', () async {
      box = await LockedServer.plain();
      for (final (usual, other) in [(closed, box.base('http')), (box.base('http'), closed)]) {
        final api = BoxDeckApi(usual, other: other);
        addTearDown(api.close);
        expect(await api.loginNeeded(), true);
        await api.login('right');
        expect((await api.lists()).single.name, 'News');
        expect(api.base, box.base('http'));
      }
    });

    test('is found again when the one in use closes', () async {
      box = await LockedServer.plain();
      final first = box.base('http');
      final api = BoxDeckApi(first, other: closed, token: 'all=secret-1');
      addTearDown(api.close);
      expect((await api.lists()).single.name, 'News');
      expect(api.base, first);
      await box.server.close(force: true);
      box = LockedServer(await HttpServer.bind(InternetAddress.loopbackIPv4, closed.port));
      await expectLater(api.lists(), refused((e) => e)); // it looks again at the next request
      expect((await api.lists()).single.name, 'News');
      expect(api.base, closed);
    });

    test('something else at one of them gets no login, and is not taken for the server', () async {
      box = await LockedServer.plain();
      final site = await HttpServer.bind(InternetAddress.loopbackIPv4, 0), cookies = <String?>[];
      addTearDown(() => site.close(force: true));
      site.listen((r) {
        cookies.add(r.headers.value('cookie'));
        r.response
          ..write('{}')
          ..close();
      });
      final there = Uri.parse('http://127.0.0.1:${site.port}/');
      final api = BoxDeckApi(box.base('http'), other: there, token: 'all=secret-1');
      addTearDown(api.close);
      expect((await api.lists()).single.name, 'News');
      expect(api.base, box.base('http'));

      final away = BoxDeckApi(closed, other: there, token: 'all=secret-1');
      addTearDown(away.close);
      await expectLater(away.lists(), refused((e) => e.having((e) => e.message, 'message', contains('can\'t be reached'))));
      expect(cookies, isNotEmpty);
      expect(cookies.toSet(), {null});
    });

    test('a certificate of the other one is asked about only while the server is new', () async {
      box = await LockedServer.secure('box');
      String? print;
      for (final token in [null, 'all=secret-1']) {
        final api = BoxDeckApi(closed, other: box.base('https'), token: token);
        addTearDown(api.close);
        try {
          await api.session();
          fail('refused');
        } on ApiError catch (e) {
          expect(e.certificate, token == null ? isNotNull : isNull);
          print ??= e.certificate;
        }
      }
      final api = BoxDeckApi(closed, other: box.base('https'), trusted: print);
      addTearDown(api.close);
      expect(await api.loginNeeded(), true);
    });
  });

  group('a server at home and on the internet', () {
    late LockedServer away;
    late Logins logins;
    final outside = Uri.parse('http://tv.example:8099/');
    late Uri home;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      box = (await LockedServer.plain())..id = 'one';
      away = (await LockedServer.plain())
        ..id = 'one'
        ..login = 'secret-2';
      home = box.base('http');
      HttpOverrides.global = _Names({'tv.example': away});
      logins = Logins(await SharedPreferences.getInstance());
      await logins.opened(Place(home, 'kids'));
      logins.join(home, outside);
      for (final a in [home, outside]) {
        logins.learn(a, 'one');
      }
    });
    tearDown(() async {
      HttpOverrides.global = null;
      await away.server.close(force: true);
    });

    BoxDeckApi api([String user = 'kids']) {
      final api = logins.api(Place(home, user));
      addTearDown(api.close);
      return api;
    }

    test('is used at home when it answers there, each address with its own login', () async {
      await logins.save(Place(home, 'kids'), 'one=secret-1');
      await logins.save(Place(outside, 'kids'), 'one=secret-2');
      final at = api();
      expect(await at.loginNeeded(), false);
      expect(at.address, home);
      await box.server.close(force: true);
      await expectLater(at.lists(), refused((e) => e));
      expect((await at.lists()).single.name, 'News');
      expect(at.address, outside);
      expect([box.cookies, away.cookies], [{'one=secret-1'}, {'one=secret-2'}]);
    });

    test('its login never goes to its other address: the password is asked for once there', () async {
      await logins.save(Place(home, 'kids'), 'one=secret-1');
      await box.server.close(force: true);
      final at = api();
      expect(await at.loginNeeded(), true);
      expect([at.address, away.cookies], [outside, isEmpty]);
    });

    test('the address with a login is used first, and a typed password goes home', () async {
      await logins.save(Place(outside, 'kids'), 'one=secret-2');
      final at = api();
      expect(await at.loginNeeded(), false);
      expect(at.address, outside);
      await at.login('right');
      expect((at.address, at.token, away.asked.contains('/api/login')), (home, 'one=secret-1', false));
    });

    test('where nobody is asked for a password, it is used at home', () async {
      box.open = true;
      await logins.save(Place(outside), 'all=secret-2');
      final at = api('');
      expect(await at.loginNeeded(), false);
      expect([at.address, away.cookies], [home, isEmpty]);
    });

    test('another server at the home address is not taken for it, and gets no login', () async {
      await logins.save(Place(home, 'kids'), 'one=secret-1');
      await logins.save(Place(outside, 'kids'), 'one=secret-2');
      box.id = 'another';
      final at = api();
      expect(await at.loginNeeded(), false);
      expect(at.address, outside);
      await away.server.close(force: true); // even alone there: it has to be asked for
      final alone = api();
      expect(await alone.loginNeeded(), true);
      expect([alone.address, box.cookies], [home, isEmpty]);
      logins.learn(home, alone.id);
      expect(logins.api(Place(home, 'kids')).token, 'one=secret-1'); // nobody got in: nothing changes
      logins.learn(home, alone.id, sure: true);
      expect(logins.api(Place(home, 'kids')).token, null);
    });

    test('while watching, nobody is asked for a password because the home address is away for a moment', () async {
      await logins.save(Place(home, 'kids'), 'one=secret-1');
      final at = api();
      expect((await at.lists()).single.name, 'News');
      await box.server.close(force: true);
      for (var i = 0; i < 3; i++) {
        await expectLater(at.lists(), refused((e) => e.having((e) => e.login, 'login', false)));
      }
      await expectLater(at.lists(), refused((e) => e.having((e) => e.login, 'login', true))); // away for good
      expect(away.cookies, isEmpty);
    });

    test('forgetting a user ends each login at its own address', () async {
      await logins.save(Place(home, 'kids'), 'one=secret-1');
      await logins.save(Place(outside, 'kids'), 'one=secret-2');
      await logins.forget(Place(home, 'kids'));
      expect((box.login, away.login), (null, null));
      expect([box.cookies, away.cookies], [{'one=secret-1'}, {'one=secret-2'}]);
      expect(await const FlutterSecureStorage().readAll(), isEmpty);
    });
  });

  test('two servers that give the same number become one, with all their users and favourites', () async {
    String favourite(String ref) => jsonEncode({'ref': ref, 'name': ref, 'list': 'a'});
    SharedPreferences.setMockInitialValues({
      'places': ['http://192.168.1.20:8099 kids', 'https://tv.example:8443 kids', 'https://tv.example:8443', 'http://192.168.1.30:8099 kids'],
      'servers': ['https://tv.example:8443'],
      'favourites http://192.168.1.20:8099 kids': [favourite('a'), favourite('b')],
      'favourites https://tv.example:8443 kids': [favourite('b'), favourite('c')],
      'channel https://tv.example:8443': 'a',
    });
    FlutterSecureStorage.setMockInitialValues({'login https://tv.example:8443 kids': 'x=1'});
    box = await LockedServer.plain(); // for tearDown
    final settings = await SharedPreferences.getInstance(), logins = Logins(settings);
    final home = parseAddress('192.168.1.20')!, outside = parseAddress('tv.example')!, other = parseAddress('192.168.1.30')!;
    logins
      ..learn(home, 'one')
      ..learn(other, 'two')
      ..learn(outside, 'one');
    await logins.load();
    expect(logins.servers, [home, other]);
    expect(logins.addressesOf(home), [home, outside]);
    expect(logins.usersOf(home), [Place(home, 'kids'), Place(home)]);
    expect((logins.serverOf(outside), logins.serverGiving('one'), logins.serverGiving('three'), logins.serverGiving(null)), (home, home, null, null));
    expect(settings.getStringList('favourites http://192.168.1.20:8099 kids'), [for (final r in ['a', 'b', 'c']) favourite(r)]);
    expect(settings.getString('channel http://192.168.1.20:8099'), 'a');
    final api = logins.api(Place(home, 'kids'));
    expect(api.token, null); // the other address's
    api.close();
    logins.group();
    expect(logins.servers, [home, other]); // once is enough
    await logins.forgetServer(home);
    expect([logins.servers, settings.getKeys().where((k) => k.startsWith('id ') || k.startsWith('addresses '))], [[other], ['id http://192.168.1.30:8099']]);
  });

  test('the login is kept, not the password; a login that ended asks at once', () async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    box = await LockedServer.plain();
    final settings = await SharedPreferences.getInstance(), base = box.base('http');
    final place = Place(base), before = Logins(settings), api = before.api(place);
    await api.login('right');
    await before.save(place, api.token!);
    api.close();
    expect(await const FlutterSecureStorage().readAll(), {'login http://127.0.0.1:${box.server.port}': 'all=secret-1'});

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