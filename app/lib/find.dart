/// Finds the servers of the home network, so that nobody has to know their address.
library;

import 'dart:io';

import 'api.dart';
import 'models.dart' show Json;
import 'trace.dart';

/// [id]: the number the server gives, by which the same one is known at another address.
typedef Found = void Function(Uri base, [String? id]);
typedef Finder = Future<void> Function(Found found, {required bool Function() stop, Iterable<Uri> known});

/// Asks each address of the networks this device is in (and of those of the [known] servers, whose address may have
/// changed) whether BoxDeck is there; [found] is called for each one, at once. A few seconds in all.
/// It needs nothing from the server, so any version of BoxDeck is found, on its own port.
Future<void> findServers(Found found, {required bool Function() stop, Iterable<Uri> known = const [], int port = 8099}) async {
  final here = <String>[];
  try {
    for (final i in await NetworkInterface.list(type: InternetAddressType.IPv4)) {
      here.addAll([for (final a in i.addresses) a.address]);
    }
  } on Object catch (e) {
    trace('no list of networks: $e');
  }
  final all = addressesAround([...here, for (final k in known) k.host]), watch = Stopwatch()..start();
  var next = 0, count = 0;
  Future<void> work() async {
    while (next < all.length && !stop()) {
      final base = Uri(scheme: 'http', host: all[next++], port: port, path: '/');
      final session = await _sessionAt(base);
      if (session == null || stop()) continue;
      count++;
      found(base, BoxDeckApi.numberOf(session));
    }
  }

  await Future.wait([for (var i = 0; i < 100; i++) work()]);
  trace('looked for servers: $count found among ${all.length} addresses in ${watch.elapsedMilliseconds} ms');
}

/// Every address beside these ones: a home network has 254, and only those of a home network are asked.
List<String> addressesAround(Iterable<String> addresses) {
  final networks = <String>{};
  for (final a in addresses) {
    final address = InternetAddress.tryParse(a);
    if (address == null || address.type != InternetAddressType.IPv4 || address.isLoopback || address.isLinkLocal || !isAtHome(a)) continue;
    networks.add(a.substring(0, a.lastIndexOf('.')));
  }
  return [for (final n in networks) for (var i = 1; i < 255; i++) '$n.$i'];
}

Future<bool> isBoxDeck(Uri base) async => await _sessionAt(base) != null;

Future<Json?> _sessionAt(Uri base) async {
  try {
    // most addresses are nobody's: this is the quick way to know
    (await Socket.connect(base.host, base.port, timeout: const Duration(milliseconds: 1200))).destroy();
  } on Object {
    return null;
  }
  final api = BoxDeckApi(base);
  try {
    final session = await api.get('api/session', timeout: const Duration(seconds: 4));
    return session.containsKey('login_needed') ? session : null;
  } on ApiError {
    return null; // something else uses this port
  } finally {
    api.close();
  }
}
