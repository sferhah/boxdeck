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

  @override
  BoxDeckApi api(Place place) => open ? _OpenApi(place.base) : _Api(place.base, user: place.user, token: saved, trusted: certificate(place.base));
  @override
  Future<void> save(Place place, String token) async => saved = token;
}

/// Whether the user and the password can be typed, and Connect pressed.
List<bool> usable(WidgetTester tester) => [
      for (final f in tester.widgetList<TextField>(find.byType(TextField)).skip(1)) f.enabled!,
      tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Connect')).enabled,
    ];

/// The address, and the moment after which it is asked.
Future<void> address(WidgetTester tester, String text) async {
  await tester.enterText(find.byType(TextField).first, text);
  await tester.pump(const Duration(milliseconds: 750));
  await tester.pump();
}

void main() {
  testWidgets('a user and a password only once a server answers at the address', (tester) async {
    SharedPreferences.setMockInitialValues({'certificate https://slow.example:8443': 'AA:BB', 'certificate https://tv.example:8443': 'AA:BB'});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    const no = [false, false, false], yes = [true, true, true];
    expect(usable(tester), no);
    await address(tester, 'not an address');
    expect(find.textContaining('Type an address'), findsOneWidget);
    expect(usable(tester), no);
    await address(tester, 'nobody.example');
    expect(find.text('Nobody there'), findsOneWidget);
    expect(usable(tester), no);
    await address(tester, 'slow.example');
    expect(find.text('Asking this address…'), findsOneWidget);
    expect(usable(tester), no);
    await address(tester, 'nobody.example');
    await tester.pump(const Duration(seconds: 4)); // the slow one's answer comes too late to count
    expect(usable(tester), no);
    await address(tester, 'tv.example');
    expect(find.text('The server answers'), findsOneWidget);
    expect(usable(tester), yes);
    await tester.enterText(find.byType(TextField).first, 'tv.exampl');
    await tester.pump();
    expect(usable(tester), no); // at once
  });

  testWidgets('nothing moves while an address is typed, whatever is said about it', (tester) async {
    SharedPreferences.setMockInitialValues({'certificate https://slow.example:8443': 'AA:BB', 'certificate https://tv.example:8443': 'AA:BB'});
    final logins = _Logins(await SharedPreferences.getInstance()), looked = Completer<void>();
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) => looked.future)));
    List<double> places() => [
          for (final f in find.byType(TextField).evaluate()) tester.getTopLeft(find.byWidget(f.widget)).dy,
          tester.getTopLeft(find.widgetWithText(FilledButton, 'Connect')).dy,
        ];
    expect(find.textContaining('Looking for'), findsOneWidget);
    final start = places();
    await tester.enterText(find.byType(TextField).first, 'nobody');
    await tester.pump();
    expect(places(), start); // nothing said
    for (final (text, said) in const [('?', 'Type an address'), ('nobody.example', 'Nobody there'), ('new.example', 'No known authority'), ('slow.example', 'Asking'), ('tv.example', 'The server answers')]) {
      await address(tester, text);
      expect(find.textContaining(said), findsOneWidget);
      expect(places(), start, reason: said);
      final trust = find.text('They are the same: trust it').hitTestable(), user = find.byType(TextField).at(1).hitTestable();
      expect((trust.evaluate().length, user.evaluate().length), text == 'new.example' ? (1, 0) : (0, 1), reason: said);
    }
    await tester.pump(const Duration(seconds: 4));
    await tester.enterText(find.byType(TextField).first, '');
    looked.complete();
    await tester.pump();
    expect(find.textContaining('No server found'), findsOneWidget);
    expect(places(), start);
  });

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

    await address(tester, 'tv.example');
    expect(find.text('AA:BB'), findsOneWidget);
    expect(usable(tester), [false, false, false]);

    await tester.ensureVisible(find.text('They are the same: trust it'));
    await press('They are the same: trust it');
    expect(usable(tester), [true, true, true]);
    await press('Connect');
    expect(find.text('Type the password of this server'), findsOneWidget);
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
      await address(tester, '192.168.1.20');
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
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    bool hidden() => tester.widget<TextField>(find.byType(TextField).last).obscureText;
    expect(tester.widget<IconButton>(find.widgetWithIcon(IconButton, Icons.visibility_rounded)).onPressed, null);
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

  testWidgets('the server is found: its address is filled in, unless one is typed', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    late void Function(Uri) found;
    final done = Completer<void>();
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (f, {required stop, known = const []}) {
      found = f;
      return done.future;
    })));
    String typed() => tester.widget<TextField>(find.byType(TextField).first).controller!.text;
    expect(find.textContaining('Looking for the server'), findsOneWidget);
    found(Uri.parse('http://192.168.1.20:8099/'));
    await tester.pump();
    expect(typed(), '192.168.1.20');
    expect(find.text('Found on this network'), findsOneWidget);

    // a second one doesn't replace it, but can be chosen; nothing moves, however many there are
    List<double> places() => [
          for (final f in find.byType(TextField).evaluate()) tester.getTopLeft(find.byWidget(f.widget)).dy,
          tester.getTopLeft(find.widgetWithText(FilledButton, 'Connect')).dy,
        ];
    final before = places();
    for (final last in [30, 31, 32, 33, 34]) {
      found(Uri.parse('http://192.168.1.$last:8099/'));
      await tester.pump();
      expect(places(), before);
    }
    expect(typed(), '192.168.1.20');
    await tester.tap(find.byTooltip('Found on this network'));
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.check_rounded), findsOneWidget);
    await tester.tap(find.text('192.168.1.30'));
    await tester.pumpAndSettle();
    expect(typed(), '192.168.1.30');
    expect(places(), before);

    await tester.enterText(find.byType(TextField).first, 'tv.example');
    found(Uri.parse('http://192.168.1.40:8099/'));
    done.complete();
    await tester.pump();
    expect(typed(), 'tv.example');
  });

  testWidgets('no server found: it says so; on a television, a found one leaves only OK to press', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pump();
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
      found(Uri.parse('http://192.168.1.30:8099/'));
    })));
    await tester.pump(const Duration(seconds: 2));
    await tester.pump();
    await tester.pump();
    expect(Focus.of(tester.element(find.text('Connect'))).hasFocus, true);
    expect(tester.getBottomLeft(find.widgetWithText(FilledButton, 'Connect')).dy, lessThanOrEqualTo(540)); // on the screen
  });

  testWidgets('the last one forgotten: the form comes, and the server is looked for', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099']});
    FlutterSecureStorage.setMockInitialValues({});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.20:8099/')))));
    expect(find.byType(TextField), findsNothing);
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();
    expect(logins.places, isNotEmpty); // asked first
    await tester.tap(find.text('Log out and forget'));
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(find.byType(TextField).first).controller!.text, '192.168.1.20');
  }, variant: const TargetPlatformVariant({TargetPlatform.android, TargetPlatform.windows}));

  testWidgets('on a computer another user has a screen of its own; its arrow and Esc return to those known', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099']});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(
        home: ConnectPage(logins, onConnected: (_) {}, find: (found, {required stop, known = const []}) async {
      found(Uri.parse('http://192.168.1.20:8099/'));
      found(Uri.parse('http://192.168.1.30:8099/'));
    })));
    final arrow = find.byIcon(Icons.arrow_back_rounded), known = find.text('box'), fields = find.byType(TextField);
    for (final back in ['arrow', 'Esc', 'arrow']) {
      expect((known.evaluate().length, fields.evaluate().length, arrow.evaluate().length), (1, 0, 0), reason: back);
      await tester.tap(find.text('Another user or server'));
      await tester.pumpAndSettle();
      expect((known.evaluate().length, fields.evaluate().length, arrow.evaluate().length), (0, 3, 1), reason: back);
      expect(tester.widget<TextField>(fields.first).controller!.text, '192.168.1.20');
      for (final (name, hint) in [('User', 'Empty: everything'), ('Password', 'If the server asks for one')]) { // seen to be empty
        expect(tester.getBottomLeft(find.text(name)).dy, lessThan(tester.getTopLeft(find.text(hint)).dy));
        expect(tester.widget<AnimatedOpacity>(find.ancestor(of: find.text(hint), matching: find.byType(AnimatedOpacity)).first).opacity, 1);
      }
      if (back == 'Esc') {
        await tester.tap(find.byTooltip('Found on this network'));
        await tester.pumpAndSettle();
        expect(find.text('192.168.1.30'), findsOneWidget);
        await tester.sendKeyEvent(LogicalKeyboardKey.escape); // the menu alone goes
        await tester.pumpAndSettle();
        expect((find.text('192.168.1.30').evaluate().length, fields.evaluate().length), (0, 3));
        await tester.sendKeyEvent(LogicalKeyboardKey.escape);
      } else {
        await tester.tap(arrow);
      }
      await tester.pumpAndSettle();
    }
    expect(known, findsOneWidget);

    SharedPreferences.setMockInitialValues({}); // nobody known: nowhere to return to
    await tester.pumpWidget(MaterialApp(home: ConnectPage(_Logins(await SharedPreferences.getInstance()), key: const Key('none'), onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect((fields.evaluate().length, arrow.evaluate().length), (3, 0));
  }, variant: TargetPlatformVariant.desktop());

  testWidgets('on a computer Tab goes from the address to the user, however soon', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://box:8099'], 'certificate https://slow.example:8443': 'AA:BB', 'certificate https://tv.example:8443': 'AA:BB'});
    final logins = _Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.tap(find.text('Another user or server'));
    await tester.pumpAndSettle();
    List<bool> on() => [for (final f in find.byType(EditableText).evaluate()) (f.widget as EditableText).focusNode.hasFocus];
    Future<void> tab([Duration wait = Duration.zero]) async {
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pump(wait);
      await tester.pump();
      await tester.pump();
    }

    Future<void> type(String text) async {
      await tester.tap(find.byType(TextField).first);
      await tester.pump();
      await tester.enterText(find.byType(TextField).first, text);
      await tester.pump();
    }

    const address = [true, false, false], user = [false, true, false];
    expect(on(), address);
    await tab(); // nothing typed: nowhere to go yet
    expect(on(), address);
    await type('nobody.example');
    await tab();
    expect(on(), address);
    expect(find.text('Nobody there'), findsOneWidget);
    await type('tv.example');
    await tab(); // before it is asked by itself
    expect(on(), user);
    await type('slow.example');
    await tab();
    expect(on(), address);
    expect(find.text('Asking this address…'), findsOneWidget);
    await tester.pump(const Duration(seconds: 4));
    await tester.pump();
    expect(on(), user);
    await tester.tap(find.byType(TextField).first);
    await tester.pump();
    await tab(); // it answered already
    expect(on(), user);
    await type('new.example');
    await tab();
    await tab(); // a certificate to accept or not
    expect(Focus.of(tester.element(find.text('They are the same: trust it'))).hasFocus, true);
  }, variant: TargetPlatformVariant.desktop());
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
