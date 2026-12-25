// On its own: testWidgets replaces the network of its whole file.
import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/ui/connect_page.dart';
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

class _Logins extends Logins {
  _Logins(super.settings);
  String? saved;

  @override
  BoxDeckApi api(Place place) => _Api(place.base, user: place.user, token: saved, trusted: certificate(place.base));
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

  testWidgets('those known are one click away', (tester) async {
    SharedPreferences.setMockInitialValues({'certificate https://tv.example:8443': 'AA:BB', 'places': ['https://tv.example:8443 kids', 'http://box:8099']});
    final logins = _Logins(await SharedPreferences.getInstance())..saved = 'secret-1';
    Place? connected;
    await tester.pumpWidget(MaterialApp(home: ConnectPage(logins, onConnected: (place) => connected = place)));
    expect(find.byType(TextField), findsNothing);
    expect(find.text('Everything'), findsOneWidget);
    await tester.tap(find.text('kids'));
    await tester.pump();
    expect('$connected', 'https://tv.example:8443 kids');
  });
}
