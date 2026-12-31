/// Who watches on which server, with their logins, and the certificates the person accepted.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'trace.dart';

/// A server (the first of its addresses), and one of its users: a name the server knows, or '' for everything.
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
    group();
    try {
      if (defaultTargetPlatform != TargetPlatform.macOS) return _tokens.addAll(await _store.readAll());
      for (final p in places) { // that keychain gives one at a time only
        for (final at in addressesOf(p.base).map((a) => Place(a, p.user))) {
          if (await _store.read(key: _login(at)) case final token?) _tokens[_login(at)] = token;
        }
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

  // ---------------------------------------------------------------- a server's addresses

  static String _more(Uri server) => 'addresses ${Place(server)}';
  static String _id(Uri address) => 'id ${Place(address)}';

  /// Where this server is: at home, on the internet. The first one names it; each has logins of its own.
  List<Uri> addressesOf(Uri server) => [server, for (final a in settings.getStringList(_more(server)) ?? const <String>[]) ?Place.read(a)?.base];

  /// The server known here that has this address; without one, the address is the server.
  Uri serverOf(Uri address) => servers.where((s) => addressesOf(s).any((a) => Place(a) == Place(address))).firstOrNull ?? address;

  /// The server known here that gives this number.
  Uri? serverGiving(String? id) => id == null ? null : servers.where((s) => addressesOf(s).any((a) => settings.getString(_id(a)) == id)).firstOrNull;

  /// The number the server gave at this address. Another one than before only counts once somebody got in there ([sure]): it is another
  /// server, or was installed again, and the logins given there before are not for it.
  void learn(Uri address, String? id, {bool sure = false}) {
    final before = settings.getString(_id(address));
    if (id == null || id == before || before != null && !sure) return;
    unawaited(settings.setString(_id(address), id));
    if (before == null) return;
    final old = [for (final key in _tokens.keys) if (key == _login(Place(address)) || key.startsWith('${_login(Place(address))} ')) key];
    for (final key in old) {
      _tokens.remove(key);
      unawaited(_store.delete(key: key).catchError((Object e) => trace('the login can\'t be removed: ${e.runtimeType}')));
    }
  }

  /// Another address of this server, where somebody got in.
  void join(Uri server, Uri address) {
    final all = {for (final a in [...addressesOf(server), address]) Place(a)}.skip(1);
    unawaited(settings.setStringList(_more(server), [for (final a in all) '$a']));
  }

  /// The servers that give the same number are one: the first one keeps its name, and gets the others' addresses and users. The logins
  /// stay each address's own.
  void group() {
    final first = <String, Uri>{};
    for (final s in servers) {
      final ids = {for (final a in addressesOf(s)) ?settings.getString(_id(a))};
      final same = ids.map((id) => first[id]).nonNulls.firstOrNull;
      for (final id in ids) {
        first.putIfAbsent(id, () => same ?? s);
      }
      if (same != null) _merge(s, into: same);
    }
  }

  void _merge(Uri server, {required Uri into}) {
    for (final a in addressesOf(server)) {
      join(into, a);
    }
    for (final p in usersOf(server)) {
      _mergeSettings(p, Place(into, p.user));
    }
    final others = [for (final s in servers) if (Place(s) != Place(server)) '${Place(s)}'];
    unawaited(_write({for (final p in places) Place(p.base) == Place(server) ? Place(into, p.user) : p}));
    unawaited(settings.setStringList('servers', others));
    unawaited(settings.remove(_more(server)));
    trace('two addresses are the same server');
  }

  /// What a user left there: their last list, channel and quality if there are none yet, and all their favourites (`watch.dart`).
  void _mergeSettings(Place from, Place to) {
    for (final name in const ['list', 'channel', 'quality']) {
      final value = settings.getString('$name $from');
      if (value != null && settings.getString('$name $to') == null) unawaited(settings.setString('$name $to', value));
      unawaited(settings.remove('$name $from'));
    }
    final theirs = settings.getStringList('favourites $from');
    if (theirs == null) return;
    String? ref(String line) {
      try {
        return (jsonDecode(line) as Map)['ref'] as String?;
      } on Object {
        return null;
      }
    }

    final all = [...?settings.getStringList('favourites $to')], known = all.map(ref).toSet();
    unawaited(settings.setStringList('favourites $to', [...all, for (final f in theirs) if (known.add(ref(f))) f]));
    unawaited(settings.remove('favourites $from'));
  }

  /// Its users, its addresses and their certificates too.
  Future<void> forgetServer(Uri server) async {
    final left = [for (final s in servers) if (Place(s) != Place(server)) '${Place(s)}'];
    await Future.wait([for (final p in usersOf(server)) forget(p)]);
    await _write(places.where((p) => Place(p.base) != Place(server)).toList()); // forgotten together, they may have written each other back
    await settings.setStringList('servers', left);
    for (final a in addressesOf(server)) {
      await settings.remove(_certificate(a));
      await settings.remove(_id(a));
    }
    await settings.remove(_more(server));
  }

  Address _address(Uri at, String user) => Address(at, token: _tokens[_login(Place(at, user))], trusted: certificate(at), id: settings.getString(_id(at)));

  BoxDeckApi api(Place place) {
    final [first, ...more] = [for (final a in addressesOf(place.base)) _address(a, place.user)];
    return BoxDeckApi(first.base, user: place.user, token: first.token, trusted: first.trusted, id: first.id, more: more, onId: learn);
  }

  /// [place]: with the address the login was given at.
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
    final addresses = addressesOf(place.base);
    final known = addresses.length == 1
        ? [api(place)]
        : [for (final a in addresses.map((a) => _address(a, place.user))) BoxDeckApi(a.base, user: place.user, token: a.token, trusted: a.trusted)];
    final keys = [for (final a in addresses) _login(Place(a, place.user))];
    keys.forEach(_tokens.remove);
    await _write(places.where((p) => p != place).toList());
    for (final key in keys) {
      try {
        await _store.delete(key: key);
      } on Object catch (e) {
        trace('the login can\'t be removed: ${e.runtimeType}');
      }
    }
    await Future.wait([for (final k in known) if (k.token != null) k.logout()]); // each login at its own address
    for (final k in known) {
      k.close();
    }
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
