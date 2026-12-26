// On its own: testWidgets replaces the network of its whole file.
import 'dart:async';

import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A receiver outside, with its own certificate ("AA:BB") and the password "right".
class _Api extends BoxDeckApi {
  _Api(super.base, {super.user, super.token, super.trusted});

  @override
  Future<bool> loginNeeded() async => trusted == 'AA:BB' ? token == null : throw const ApiError('Nobody vouches for it', certificate: 'AA:BB');

  @override
  Future<void> login(String password) async => password == 'right' ? token = 'secret-1' : throw const ApiError('Wrong password', status: 403);
}

/// A receiver at home, which asks nobody for a password; root's is "right".
class _OpenApi extends _Api {
  _OpenApi(super.base);
  @override
  Future<bool> loginNeeded() async => false;
}

class _Logins extends Logins {
  _Logins(super.settings, {this.open = false});
  final bool open;
  String? saved;

  @override
  BoxDeckApi api(Place place) => open ? _OpenApi(place.base) : _Api(place.base, user: place.user, token: saved, trusted: certificate(place.base));
  @override
  Future<void> save(Place place, String token) async => saved = token;
}

void main() {
  testWidgets('the certificate, then the password, then in', (tester) async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    Place? connected;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (place) => connected = place)));

    Future<void> press(String button) async {
      if (button == 'Connect') await tester.ensureVisible(find.text(button));
      await tester.tap(find.text(button));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    await tester.enterText(find.byType(TextField).first, 'tv.example');
    await press('Connect');
    expect(find.text('AA:BB'), findsOneWidget);

    await press('They are the same: trust it');
    expect(find.textContaining('root\'s password'), findsOneWidget);
    expect(connected, null);

    await tester.enterText(find.byType(TextField).last, 'wrong');
    await press('Connect');
    expect(find.text('Wrong password'), findsOneWidget);
    expect(connected, null);

    await tester.enterText(find.byType(TextField).last, 'right');
    await press('Connect');
    expect('$connected', 'https://tv.example:8443');
    expect(logins.saved, 'secret-1');
  });

  testWidgets('a wrong password is refused even where none is asked; without one, in', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance(), open: true);
    var connected = 0;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) => connected++, find: (_, {required stop, known = const []}) async {})));
    Future<void> connect(String password) async {
      await tester.enterText(find.byType(TextField).first, '192.168.1.20');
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

  testWidgets('the receiver is found: its address is filled in, unless one is typed', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    late void Function(Uri) found;
    final done = Completer<void>();
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (f, {required stop, known = const []}) {
      found = f;
      return done.future;
    })));
    String address() => tester.widget<TextField>(find.byType(TextField).first).controller!.text;
    expect(find.textContaining('Looking for the receiver'), findsOneWidget);
    found(Uri.parse('http://192.168.1.20:8099/'));
    await tester.pump();
    expect(address(), '192.168.1.20');
    expect(find.text('Found on this network'), findsOneWidget);

    // a second one doesn't replace it, but can be chosen
    found(Uri.parse('http://192.168.1.30:8099/'));
    await tester.pump();
    expect(address(), '192.168.1.20');
    await tester.tap(find.widgetWithText(OutlinedButton, '192.168.1.30'));
    await tester.pump();
    expect(address(), '192.168.1.30');

    await tester.enterText(find.byType(TextField).first, 'tv.example');
    found(Uri.parse('http://192.168.1.40:8099/'));
    done.complete();
    await tester.pump();
    expect(address(), 'tv.example');
  });

  testWidgets('no receiver found: it says so; on a television, a found one leaves only OK to press', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pump();
    expect(find.textContaining('No receiver found'), findsOneWidget);
    expect(find.textContaining('BoxDeck plugin for Enigma2'), findsOneWidget);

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
      found(Uri.parse('http://192.168.1.30:8099/'));
    })));
    await tester.pump(const Duration(seconds: 2));
    await tester.pump();
    await tester.pump();
    expect(Focus.of(tester.element(find.text('Connect'))).hasFocus, true);
    expect(tester.getBottomLeft(find.widgetWithText(FilledButton, 'Connect')).dy, lessThanOrEqualTo(540)); // on the screen
  });

  testWidgets('the last one forgotten: the form comes, and the receiver is looked for', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099']});
    FlutterSecureStorage.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.20:8099/')))));
    expect(find.byType(TextField), findsNothing);
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(find.byType(TextField).first).controller!.text, '192.168.1.20');
  });

  testWidgets('those known are one click away', (tester) async {
    SharedPreferences.setMockInitialValues({'certificate https://tv.example:8443': 'AA:BB', 'places': ['https://tv.example:8443 kids', 'http://box:8099']});
    final logins = _Logins(await SharedPreferences.getInstance())..saved = 'secret-1';
    Place? connected;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (place) => connected = place)));
    expect(find.byType(TextField), findsNothing);
    expect(find.text('box'), findsOneWidget); // no user: its address alone
    expect(find.text('tv.example'), findsOneWidget);
    await tester.tap(find.text('kids'));
    await tester.pump();
    expect('$connected', 'https://tv.example:8443 kids');
  });
}
