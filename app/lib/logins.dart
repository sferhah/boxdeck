/// Who watches on which receiver, with their logins, and the certificates the person accepted.
library;

import 'dart:io';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'trace.dart';

/// A receiver, and one of its users: an IPTV profile's name, or '' for everything (root's password, if one is asked).
class Place {
  const Place(this.base, [this.user = '']);

  final Uri base;
  final String user;

  static Place? read(String text) {
    final at = text.indexOf(' ');
    final base = parseAddress(at < 0 ? text : text.substring(0, at));
    return base == null ? null : Place(base, at < 0 ? '' : text.substring(at + 1));
  }

  String get title => user.isEmpty ? 'Everything' : user;

  /// "192.168.1.20", with its port if it isn't one of BoxDeck's.
  String get host => const [8099, 8443].contains(base.port) ? base.host : base.authority;

  @override
  String toString() => user.isEmpty ? base.origin : '${base.origin} $user';
  @override
  bool operator ==(Object other) => other is Place && '$other' == '$this';
  @override
  int get hashCode => '$this'.hashCode;
}

class Logins {
  Logins(this.settings, [this._store = const FlutterSecureStorage()]);

  final SharedPreferences settings;

  /// Encrypted by the system for this user: a login opens the receiver to whoever has it.
  final FlutterSecureStorage _store;
  final Map<String, String> _tokens = {};

  static String _login(Place place) => 'login $place';
  static String _certificate(Uri base) => 'certificate ${base.origin}';

  /// Reads them once, at the start.
  Future<void> load() async {
    try {
      _tokens.addAll(await _store.readAll());
    } on Object catch (e) {
      trace('the logins can\'t be read: ${e.runtimeType}'); // the app asks for the password again
    }
  }

  /// Where this app has been, the last one first.
  List<Place> get places => [for (final p in settings.getStringList('places') ?? const <String>[]) ?Place.read(p)];

  Future<void> _write(Iterable<Place> places) => settings.setStringList('places', [for (final p in places) '$p']);
  Future<void> opened(Place place) => _write([place, ...places.where((p) => p != place)]);

  BoxDeckApi api(Place place) => BoxDeckApi(place.base, user: place.user, token: _tokens[_login(place)], trusted: certificate(place.base));

  Future<void> save(Place place, String token) async {
    _tokens[_login(place)] = token;
    try {
      await _store.write(key: _login(place), value: token);
    } on Object catch (e) {
      trace('the login can\'t be kept: ${e.runtimeType}'); // good until the app is closed
    }
  }

  /// No more trace of it here; the receiver is told too, so its login ends.
  Future<void> forget(Place place) async {
    final known = api(place);
    _tokens.remove(_login(place));
    await _write(places.where((p) => p != place).toList());
    try {
      await _store.delete(key: _login(place));
    } on Object catch (e) {
      trace('the login can\'t be removed: ${e.runtimeType}');
    }
    if (known.token != null) await known.logout();
    known.close();
  }

  String? certificate(Uri base) => settings.getString(_certificate(base));
  Future<void> trust(Uri base, String fingerprint) => settings.setString(_certificate(base), fingerprint);
}

/// For the logos, which Flutter fetches with a connection of its own: the accepted certificates count there too.
class TrustedCertificates extends HttpOverrides {
  TrustedCertificates(this.logins);
  final Logins logins;

  @override
  HttpClient createHttpClient(SecurityContext? context) => super.createHttpClient(context)
    ..badCertificateCallback = (certificate, host, port) =>
        logins.certificate(Uri(scheme: 'https', host: host, port: port)) == fingerprint(certificate);
}
