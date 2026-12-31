// On its own: testWidgets replaces the network of its whole file.
import 'dart:async';

import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart' show Json;
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:flutter/services.dart' show LogicalKeyboardKey;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A server outside, with its own certificate ("AA:BB") and the password "right".
class _Api extends BoxDeckApi {
  _Api(super.base, {super.user, super.token, super.trusted});

  @override
  Future<Json> session() async => switch (base.host) {
        'nobody.example' => throw const ApiError('Nobody there'),
        'new.example' => throw ApiError('No known authority', certificate: List.filled(32, 'AA').join(':')),
        'slow.example' => await Future.delayed(const Duration(seconds: 3), () => {'login_needed': true}),
        _ => trusted == 'AA:BB' ? {'login_needed': true} : throw const ApiError('Nobody vouches for it', certificate: 'AA:BB'),
      };

  @override
  Future<bool> loginNeeded() async => trusted == 'AA:BB' ? token == null : throw const ApiError('Nobody vouches for it', certificate: 'AA:BB');

  @override
  Future<void> login(String password) async => password == 'right' ? token = 'secret-1' : throw const ApiError('Wrong password', status: 403);
}

/// A server at home, which asks nobody for a password; it is "right".
class _OpenApi extends _Api {
  _OpenApi(super.base);
  @override
  Future<Json> session() async => {'login_needed': false};
  @override
  Future<bool> loginNeeded() async => false;
}

class _Logins extends Logins {
  _Logins(super.settings, {this.open = false});
  final bool open;
  String? saved;
  Place? savedAt;

  @override
  BoxDeckApi api(Place place) => open ? _OpenApi(place.base) : _Api(place.base, user: place.user, token: saved, trusted: certificate(place.base));
  @override
  Future<void> save(Place place, String token) async {
    saved = token;
    savedAt = place;
  }
}

/// The address, then Next.
Future<void> address(WidgetTester tester, String text) async {
  await tester.enterText(find.byType(TextField).first, text);
  await press(tester, 'Next');
}

Future<void> press(WidgetTester tester, String button) async {
  await tester.ensureVisible(find.text(button));
  await tester.tap(find.text(button));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

/// Which page is shown.
String step(WidgetTester tester) {
  final button = [for (final b in ['Next', 'Connect', 'They are the same: trust it', 'Add a server', 'Add a user']) if (find.text(b).evaluate().length == 1) b];
  return switch ((find.byType(TextField).evaluate().length, button.join())) {
    (1, 'Next') => 'address',
    (2, 'Connect') => 'login',
    (0, 'They are the same: trust it') => 'certificate',
    (0, 'Add a server') => 'servers',
    (0, 'Add a user') => 'users',
    final other => '$other',
  };
}

String typed(WidgetTester tester, int i) => tester.widget<TextField>(find.byType(TextField).at(i)).controller!.text;

Future<void> nobody(void Function(Uri) found, {required bool Function() stop, Iterable<Uri> known = const []}) async {}

void main() {
  testWidgets('the address of a server; its user and their password once it answers', (tester) async {
    SharedPreferences.setMockInitialValues({'certificate https://slow.example:8443': 'AA:BB', 'certificate https://tv.example:8443': 'AA:BB'});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: nobody)));
    await tester.pumpAndSettle();
    expect(step(tester), 'address'); // nothing else to do
    for (final (text, said) in const [('', 'Type an address'), ('not an address', 'Type an address'), ('nobody.example', 'Nobody there'), ('slow.example', 'Asking this address…')]) {
      await address(tester, text);
      expect((step(tester), find.textContaining(said).evaluate().length), ('address', 1), reason: text);
    }
    await address(tester, 'nobody.example');
    await tester.pump(const Duration(seconds: 4)); // the slow one's answer comes too late to count
    expect((step(tester), logins.servers.length), ('address', 0));
    await address(tester, 'tv.example');
    expect((step(tester), find.text('tv.example').evaluate().length), ('login', 1));
    await tester.enterText(find.byType(TextField).last, 'right');
    await press(tester, 'Change');
    expect((step(tester), find.text('tv.example').evaluate().length), ('servers', 1)); // kept, though nobody logged in
    await press(tester, 'tv.example');
    expect((step(tester), typed(tester, 1)), ('login', '')); // a password is for one server only
  });

  testWidgets('nothing moves while an address is typed, whatever is said about it; nor the servers when another is found', (tester) async {
    SharedPreferences.setMockInitialValues({'certificate https://slow.example:8443': 'AA:BB'});
    final logins = _Logins(await SharedPreferences.getInstance()), looked = Completer<void>();
    tester.view.physicalSize = const Size(900, 900) * tester.view.devicePixelRatio; // all of the page: nothing scrolls
    addTearDown(tester.view.reset);
    late void Function(Uri) found;
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (f, {required stop, known = const []}) {
      found = f;
      return looked.future;
    })));
    expect(find.textContaining('Looking for'), findsOneWidget);
    final add = tester.getCenter(find.text('Add a server'));
    found(Uri.parse('http://192.168.1.20:8099/'));
    await tester.pump();
    final line = tester.getCenter(find.text('192.168.1.20'));
    found(Uri.parse('http://192.168.1.21:8099/'));
    await tester.pump();
    expect((tester.getCenter(find.text('192.168.1.20')), tester.getCenter(find.text('Add a server'))), (line, add));

    await press(tester, 'Add a server');
    List<double> places() => [tester.getTopLeft(find.byType(TextField)).dy, tester.getTopLeft(find.widgetWithText(FilledButton, 'Next')).dy];
    final start = places();
    for (final (text, said) in const [('?', 'Type an address'), ('nobody.example', 'Nobody there'), ('slow.example', 'Asking')]) {
      await address(tester, text);
      expect(find.textContaining(said), findsOneWidget);
      expect(places(), start, reason: said);
    }
    await tester.enterText(find.byType(TextField), 'tv');
    await tester.pump(const Duration(seconds: 4));
    expect(step(tester), 'address'); // it answers, but isn't what is typed any more
    looked.complete();
    await tester.pump();
    expect((step(tester), places().join(' ')), ('address', start.join(' ')));
  });

  testWidgets('the certificate, then the password, then in', (tester) async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    Place? connected;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (place) => connected = place, find: nobody)));
    await tester.pumpAndSettle();
    await address(tester, 'tv.example');
    expect((step(tester), find.text('AA:BB').evaluate().length, find.text('Nobody vouches for it').evaluate().length), ('certificate', 1, 1));
    await press(tester, 'Change'); // no
    expect((step(tester), typed(tester, 0)), ('address', 'tv.example'));
    await press(tester, 'Next');
    await press(tester, 'They are the same: trust it');
    expect(step(tester), 'login');
    await press(tester, 'Connect');
    expect(find.text('Type the password of this server'), findsOneWidget);
    expect(connected, null);

    await tester.enterText(find.byType(TextField).last, 'wrong');
    await press(tester, 'Connect');
    expect(find.text('Wrong password'), findsOneWidget);
    expect(connected, null);

    await tester.enterText(find.byType(TextField).last, 'right');
    await press(tester, 'Connect');
    expect('$connected', 'https://tv.example:8443');
    expect(logins.saved, 'secret-1');
  });

  testWidgets('someone known whose server has another certificate: once accepted, it goes on with them', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['https://tv.example:8443 kids'], 'certificate https://tv.example:8443': 'CC'});
    final logins = _Logins(await SharedPreferences.getInstance());
    Place? connected;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (place) => connected = place, find: nobody)));
    await press(tester, 'kids');
    expect(step(tester), 'certificate');
    await press(tester, 'Change'); // no
    expect(step(tester), 'users');
    await press(tester, 'kids');
    await press(tester, 'They are the same: trust it');
    expect((step(tester), find.text('Type the password of kids').evaluate().length, typed(tester, 0)), ('login', 1, 'kids'));
    await tester.enterText(find.byType(TextField).last, 'right');
    await press(tester, 'Connect');
    expect('$connected', 'https://tv.example:8443 kids');
  }, variant: const TargetPlatformVariant({TargetPlatform.android, TargetPlatform.windows}));

  testWidgets('a wrong password is refused even where none is asked; without one, in', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance(), open: true);
    var connected = 0;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) => connected++, find: nobody)));
    await tester.pumpAndSettle();
    await address(tester, '192.168.1.20');
    Future<void> connect(String password) async {
      await tester.enterText(find.byType(TextField).last, password);
      await tester.ensureVisible(find.text('Connect'));
      await tester.tap(find.text('Connect'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    await connect('fake');
    expect(find.text('Wrong password'), findsOneWidget);
    expect((connected, logins.saved), (0, null));
    await connect('');
    expect((connected, logins.saved), (1, null));
  });

  testWidgets('the password can be shown, once it can be typed', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance(), open: true);
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: nobody)));
    await tester.pumpAndSettle();
    bool hidden() => tester.widget<TextField>(find.byType(TextField).last).obscureText;
    await address(tester, '192.168.1.20');
    await tester.enterText(find.byType(TextField).last, 'right');
    expect(hidden(), true);
    await tester.tap(find.byTooltip('Show the password'));
    await tester.pump();
    expect((hidden(), tester.widget<TextField>(find.byType(TextField).last).controller!.text), (false, 'right'));
    await tester.tap(find.byTooltip('Hide the password'));
    await tester.pump();
    expect(hidden(), true);
  });

  testWidgets('another address of a known server is a line until somebody got in there, then part of the server', (tester) async {
    SharedPreferences.setMockInitialValues({
      'places': ['https://tv.example:8443 kids'],
      'id https://tv.example:8443': 'one',
      'certificate https://tv.example:8443': 'AA:BB',
      'certificate http://192.168.1.20:8099': 'AA:BB',
    });
    final logins = _Logins(await SharedPreferences.getInstance()), home = Uri.parse('http://192.168.1.20:8099/'), entered = <Place>[];
    Widget page() => MaterialApp(
        home: ConnectPage(logins, key: UniqueKey(), onConnected: entered.add, find: (found, {required stop, known = const []}) async {
      found(home, 'one');
      found(Uri.parse('http://192.168.1.21:8099/'), 'one'); // the same, by another cable
    }));
    await tester.pumpWidget(page());
    await tester.pumpAndSettle();
    await press(tester, 'Change');
    expect([for (final t in ['tv.example', 'kids', 'Found on this network · tv.example', '192.168.1.20', '192.168.1.21']) find.text(t).evaluate().length], [1, 1, 1, 1, 0]);
    await press(tester, '192.168.1.20');
    expect((step(tester), find.text('192.168.1.20').evaluate().length, find.text('kids').evaluate().length), ('users', 1, 1)); // the server's users
    await press(tester, 'kids');
    expect((step(tester), entered.length, logins.addressesOf(logins.servers.single).length), ('login', 0, 1)); // the password once, for this address
    await tester.enterText(find.byType(TextField).last, 'right');
    await press(tester, 'Connect');
    expect((entered.single, logins.savedAt), (Place(parseAddress('tv.example')!, 'kids'), Place(home, 'kids')));
    expect(logins.addressesOf(logins.servers.single), [parseAddress('tv.example'), home]);

    await tester.pumpWidget(page());
    await tester.pumpAndSettle();
    await press(tester, 'Change');
    expect([for (final t in ['tv.example', '192.168.1.20 · kids', '192.168.1.20']) find.text(t).evaluate().length], [1, 1, 0]);
  });

  testWidgets('the only server found is chosen by itself, unless an address is being typed', (tester) async {
    for (final types in [false, true]) {
      SharedPreferences.setMockInitialValues({});
      final logins = _Logins(await SharedPreferences.getInstance()), done = Completer<void>();
      late void Function(Uri) found;
      await tester.pumpWidget(MaterialApp(
          home: ConnectPage(logins, key: UniqueKey(), onConnected: (_) {}, find: (f, {required stop, known = const []}) {
        found = f;
        return done.future;
      })));
      expect(find.textContaining('Looking for the server'), findsOneWidget);
      found(Uri.parse('http://192.168.1.20:8099/'));
      await tester.pump();
      expect((step(tester), find.text('192.168.1.20').evaluate().length), ('servers', 1)); // there may be more
      if (types) await press(tester, 'Add a server');
      done.complete();
      await tester.pump();
      await tester.pump();
      expect(step(tester), types ? 'address' : 'login');
      if (types) continue;
      await press(tester, 'Change'); // and doesn't come back by itself
      await tester.pump(const Duration(seconds: 1));
      expect((step(tester), find.text('Found on this network').evaluate().length), ('servers', 1));
    }
  });

  testWidgets('several servers found: one is chosen', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (found, {required stop, known = const []}) async {
      found(Uri.parse('http://192.168.1.20:8099/'));
      found(Uri.parse('http://192.168.1.30:8099/'));
    })));
    await tester.pump();
    expect((step(tester), find.text('Found on this network').evaluate().length), ('servers', 2));
    await press(tester, '192.168.1.30');
    expect((step(tester), find.text('192.168.1.30').evaluate().length, find.text('192.168.1.20').evaluate().length), ('login', 1, 0));
  });

  testWidgets('no server found: it says so; on a television, a found one leaves only OK to press', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: nobody)));
    await tester.pumpAndSettle();
    expect(find.textContaining('No server found'), findsOneWidget);
    expect(find.textContaining('Requires a server'), findsOneWidget);

    tester.view
      ..physicalSize = const Size(1920, 1080)
      ..devicePixelRatio = 2;
    addTearDown(tester.view.reset);
    tv = true;
    addTearDown(() => tv = false);
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, key: const Key('tv'), onConnected: (_) {}, find: (found, {required stop, known = const []}) async {
      await Future<void>.delayed(const Duration(seconds: 1));
      found(Uri.parse('http://192.168.1.20:8099/'));
      await Future<void>.delayed(const Duration(seconds: 1));
    })));
    await tester.pump(const Duration(milliseconds: 1100));
    await tester.pump();
    expect(Focus.of(tester.element(find.text('192.168.1.20'))).hasFocus, true); // no need to wait for the end
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    await tester.pump();
    expect(Focus.of(tester.element(find.text('Connect'))).hasFocus, true);
    expect(tester.getBottomLeft(find.widgetWithText(FilledButton, 'Connect')).dy, lessThanOrEqualTo(540)); // on the screen
  });

  testWidgets('the last user forgotten: their server stays, until it is forgotten too', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099'], 'certificate http://box:8099': 'AA'});
    FlutterSecureStorage.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.20:8099/')))));
    expect((step(tester), find.text('Everything').evaluate().length), ('users', 1));
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();
    expect((logins.places.length, find.text('Log out and forget “Everything”?').evaluate().length), (1, 1)); // asked first
    await tester.tap(find.text('Log out and forget'));
    await tester.pumpAndSettle();
    expect((step(tester), logins.places.length, '${logins.servers}'), ('servers', 0, '[http://box:8099/]'));
    await tester.tap(find.byIcon(Icons.close_rounded)); // the one found has none
    await tester.pumpAndSettle();
    await tester.tap(find.text('Log out and forget'));
    await tester.pumpAndSettle();
    expect((logins.servers.length, logins.certificate(Uri.parse('http://box:8099/'))), (0, null));
    expect((step(tester), find.text('192.168.1.20').evaluate().length), ('login', 1)); // the only one now
  }, variant: const TargetPlatformVariant({TargetPlatform.android, TargetPlatform.windows}));

  testWidgets('a server forgotten: all its users are, and no other', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099 kids', 'http://other:8099', 'http://box:8099']});
    FlutterSecureStorage.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: nobody)));
    expect((step(tester), find.text('kids, Everything').evaluate().length, find.text('Everything').evaluate().length), ('servers', 1, 1));
    await tester.tap(find.byIcon(Icons.close_rounded).first);
    await tester.pumpAndSettle();
    expect(find.text('Forget box and log out its users?'), findsOneWidget);
    await tester.tap(find.text('Log out and forget'));
    await tester.pumpAndSettle();
    expect((step(tester), '${logins.places}', '${logins.servers}'), ('servers', '[http://other:8099]', '[http://other:8099/]'));
  });

  testWidgets('on a computer: the arrow and Esc return from the login to the users, then to the servers', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099', 'http://other:8099', 'http://box:8099 kids']});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, from: Uri.parse('http://box:8099/'), onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.20:8099/')))));
    final arrow = find.byIcon(Icons.arrow_back_rounded), fields = find.byType(TextField);
    Future<void> back(String how) async {
      how == 'Esc' ? await tester.sendKeyEvent(LogicalKeyboardKey.escape) : await tester.tap(arrow);
      await tester.pumpAndSettle();
    }

    for (final how in ['arrow', 'Esc']) {
      expect((step(tester), arrow.evaluate().length), ('users', 1), reason: how); // of the server that was watched
      expect((find.text('kids').evaluate().length, find.text('Everything').evaluate().length, find.text('box').evaluate().length), (1, 1, 1));
      await press(tester, 'Add a user');
      expect((step(tester), tester.widget<TextField>(fields.first).focusNode!.hasFocus), ('login', true));
      for (final (name, hint) in [('User', 'Empty: everything'), ('Password', 'If the server asks for one')]) { // seen to be empty
        expect(tester.getBottomLeft(find.text(name)).dy, lessThan(tester.getTopLeft(find.text(hint)).dy));
      }
      await tester.enterText(fields.first, 'someone');
      await back(how);
      expect(step(tester), 'users', reason: how);
      await press(tester, 'Add a user');
      expect(typed(tester, 0), '');
      await back(how);
      await back(how);
      expect((step(tester), arrow.evaluate().length), ('servers', 0), reason: how);
      expect((find.text('other').evaluate().length, find.text('192.168.1.20').evaluate().length), (1, 1));
      await press(tester, 'Add a server');
      await back(how);
      expect(step(tester), 'servers', reason: how);
      await press(tester, 'box');
    }

    SharedPreferences.setMockInitialValues({}); // nothing known or found: nowhere to return to
    await tester.pumpWidget(MaterialApp(home: ConnectPage(_Logins(await SharedPreferences.getInstance()), key: const Key('none'), onConnected: (_) {}, find: nobody)));
    await tester.pumpAndSettle();
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect((step(tester), arrow.evaluate().length), ('address', 0));
  }, variant: TargetPlatformVariant.desktop());

  testWidgets('on a computer, with the keyboard only', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    Place? connected;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (place) => connected = place, find: nobody)));
    await tester.pumpAndSettle();
    bool on(Finder what) => Focus.of(tester.element(what)).hasFocus;
    bool writes(int i) => tester.widget<TextField>(find.byType(TextField).at(i)).focusNode!.hasFocus;
    Future<void> key(LogicalKeyboardKey key) async {
      await tester.sendKeyEvent(key);
      await tester.pumpAndSettle();
    }

    expect(writes(0), true);
    await key(LogicalKeyboardKey.tab);
    expect(on(find.text('Next')), true);
    await tester.enterText(find.byType(TextField), 'tv.example');
    await tester.testTextInput.receiveAction(TextInputAction.next); // Enter
    await tester.pumpAndSettle();
    expect((step(tester), on(find.text('Change')), on(find.text('They are the same: trust it'))), ('certificate', true, false)); // not accepted by one Enter too many
    await key(LogicalKeyboardKey.tab);
    expect(on(find.text('They are the same: trust it')), true);
    await key(LogicalKeyboardKey.enter);
    expect((step(tester), writes(0)), ('login', true));
    await key(LogicalKeyboardKey.tab);
    expect(writes(1), true);
    await tester.enterText(find.byType(TextField).last, 'right');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump();
    await tester.pump();
    expect('$connected', 'https://tv.example:8443');
  }, variant: TargetPlatformVariant.desktop());

  testWidgets('one server known: it opens on its users, one click away; several: on the servers', (tester) async {
    for (final several in [false, true]) {
      SharedPreferences.setMockInitialValues({
        'certificate https://tv.example:8443': 'AA:BB',
        'places': ['https://tv.example:8443 kids', 'https://tv.example:8443', if (several) 'http://box:8099'],
      });
      final logins = _Logins(await SharedPreferences.getInstance())..saved = 'secret-1';
      Place? connected;
      await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, key: UniqueKey(), onConnected: (place) => connected = place, find: nobody)));
      await tester.pumpAndSettle();
      expect(step(tester), several ? 'servers' : 'users');
      if (several) await press(tester, 'tv.example');
      expect((step(tester), find.text('tv.example').evaluate().length, find.text('Everything').evaluate().length), ('users', 1, 1));
      await tester.tap(find.text('kids'));
      await tester.pump();
      expect('$connected', 'https://tv.example:8443 kids');
    }
  });

}
