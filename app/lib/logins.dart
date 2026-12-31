/// Who watches on which server, with their logins, and the certificates the person accepted.
library;

import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'trace.dart';

/// A server, and one of its users: a name the server knows, or '' for everything.
class Place {
  const Place(this.base, [this.user = '']);

  final Uri base;
  final String user;

  static Place? read(String text) {
    final at = text.indexOf(' ');
    final base = parseAddress(at < 0 ? text : text.substring(0, at));
    return base == null ? null : Place(base, at < 0 ? '' : text.substring(at + 1));
  }

  /// "192.168.1.20", with its port if it isn't the one [parseAddress] would take: "tv.example:443", "tv.example/folder".
  String get host => _folder.isNotEmpty ? '${base.authority}$_folder' : const [8099, 8443].contains(base.port) ? base.host : _withPort;

  String get _folder => base.path.endsWith('/') ? base.path.substring(0, base.path.length - 1) : base.path;
  String get _withPort => base.hasPort ? base.authority : '${base.authority}:${base.port}';

  @override
  String toString() => '${base.scheme}://$_withPort$_folder${user.isEmpty ? '' : ' $user'}';
  @override
  bool operator ==(Object other) => other is Place && '$other' == '$this';
  @override
  int get hashCode => '$this'.hashCode;
}

class Logins {
  Logins(this.settings, [this._store = const FlutterSecureStorage(mOptions: _mac)]);

  /// A Mac's other keychain only opens to apps with a profile from Apple: not to one built at home.
  static const _mac = MacOsOptions(usesDataProtectionKeychain: false);

  final SharedPreferences settings;

  /// Encrypted by the system for this user: a login opens the server to whoever has it.
  final FlutterSecureStorage _store;
  final Map<String, String> _tokens = {};

  static String _login(Place place) => 'login $place';
  static String _certificate(Uri base) => 'certificate ${base.origin}';

  /// Reads them once, at the start.
  Future<void> load() async {
    try {
      if (defaultTargetPlatform != TargetPlatform.macOS) return _tokens.addAll(await _store.readAll());
      for (final p in places) { // that keychain gives one at a time only
        if (await _store.read(key: _login(p)) case final token?) _tokens[_login(p)] = token;
      }
    } on Object catch (e) {
      trace('the logins can\'t be read: ${e.runtimeType}'); // the app asks for the password again
    }
  }

  /// Where this app has been, the last one first.
  List<Place> get places => [for (final p in settings.getStringList('places') ?? const <String>[]) ?Place.read(p)];

  Future<void> _write(Iterable<Place> places) => settings.setStringList('places', [for (final p in places) '$p']);
  Future<void> opened(Place place) => _write([place, ...places.where((p) => p != place)]);

  /// The servers used here, the last one first, also those nobody is logged in to any more.
  List<Uri> get servers => {for (final p in places) Place(p.base), for (final s in settings.getStringList('servers') ?? const <String>[]) ?Place.read(s)}.map((s) => s.base).toList();

  /// Who was logged in to this one here, the last one first.
  List<Place> usersOf(Uri server) => [for (final p in places) if (Place(p.base) == Place(server)) p];

  /// Keeps it among the [servers], with or without users.
  Future<void> addServer(Uri server) => settings.setStringList('servers', [for (final s in {Place(server), ...servers.map(Place.new)}) '$s']);

  /// Its users and its certificate too.
  Future<void> forgetServer(Uri server) async {
    final left = [for (final s in servers) if (Place(s) != Place(server)) '${Place(s)}'];
    await Future.wait([for (final p in usersOf(server)) forget(p)]);
    await _write(places.where((p) => Place(p.base) != Place(server)).toList()); // forgotten together, they may have written each other back
    await settings.setStringList('servers', left);
    await settings.remove(_certificate(server));
  }

  BoxDeckApi api(Place place) => BoxDeckApi(place.base, user: place.user, token: _tokens[_login(place)], trusted: certificate(place.base));

  Future<void> save(Place place, String token) async {
    _tokens[_login(place)] = token;
    try {
      await _store.write(key: _login(place), value: token);
    } on Object catch (e) {
      trace('the login can\'t be kept: ${e.runtimeType}'); // good until the app is closed
    }
  }

  /// No more trace of it here; the server is told too, so its login ends.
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
        [port, if (port == 443) 8443] // accepted for the usual address, reached at the other (otherAddress)
            .any((p) => logins.certificate(Uri(scheme: 'https', host: host, port: p)) == fingerprint(certificate));
}
