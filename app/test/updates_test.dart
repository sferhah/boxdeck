// A newer version: which one counts, and what is asked. (No testWidgets here: it would fake the network.)
import 'dart:convert';
import 'dart:io';

import 'package:boxdeck_app/updates.dart';
import 'package:flutter_test/flutter_test.dart';

/// GitHub, with these releases: the version, and its files (null: a tag without a release).
Future<(HttpServer, List<String>)> gitHub(Map<String, List<String>?> releases, {int status = 200}) async {
  final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
  final asked = <String>[];
  server.listen((r) async {
    asked.add(r.uri.path);
    final path = r.uri.path.replaceFirst('/repos/sferhah/boxdeck/', '');
    final files = releases[path.replaceFirst('releases/tags/apptv-v', '')];
    r.response.statusCode = status;
    if (path == 'git/matching-refs/tags/apptv-v') {
      r.response.write(jsonEncode([for (final v in releases.keys) {'ref': 'refs/tags/apptv-v$v'}]));
    } else if (files == null) {
      r.response.statusCode = 404;
    } else {
      r.response.write(jsonEncode({'assets': [for (final f in files) {'name': f}]}));
    }
    await r.response.close();
  });
  addTearDown(() => server.close(force: true));
  return (server, asked);
}

void main() {
  Future<Update?> ask(HttpServer server, [String current = '1.0.0']) =>
      GitHubReleases('.flatpak', api: Uri.parse('http://127.0.0.1:${server.port}/')).newerThan(versionOf(current)!);

  test('versions are compared as numbers, and only whole ones count', () {
    expect(compareVersions(versionOf('1.10.0')!, versionOf('1.9.9')!), greaterThan(0));
    expect(compareVersions(versionOf('1.0.0')!, versionOf('1.0.0')!), 0);
    expect([for (final t in ['1.0', '1.0.0-beta', 'v1.0.0', '1.0.0/../x', '']) versionOf(t)], everyElement(null));
  });

  test('the newest with a file for this system', () async {
    final (server, asked) = await gitHub({
      '1.0.0': ['BoxDeck-TV.flatpak'],
      '1.9.0': ['BoxDeck-TV.flatpak'],
      '1.10.0': ['BoxDeck-TV.flatpak'],
      '1.11.0': ['BoxDeck-TV.apk'],
      '1.12.0': null,
      '2.0.0-beta': ['BoxDeck-TV.flatpak'],
    });
    final found = await ask(server);
    expect((found?.version, found?.page), ('1.10.0', 'https://github.com/sferhah/boxdeck/releases/tag/apptv-v1.10.0'));
    expect(asked, hasLength(4));
  });

  test('nothing newer: one question only', () async {
    final (server, asked) = await gitHub({'1.0.0': ['BoxDeck-TV.flatpak']});
    expect(await ask(server), null);
    expect(await ask(server, '1.2.0'), null);
    expect(asked, hasLength(2));
  });

  test('a refusal or no network is no trouble', () async {
    final (server, _) = await gitHub({}, status: 403);
    final api = Uri.parse('http://127.0.0.1:${server.port}/');
    for (final close in [false, true]) {
      if (close) await server.close(force: true);
      final updates = Updates(GitHubReleases('.flatpak', api: api), current: '1.0.0');
      await updates.check();
      expect(updates.value, null);
    }
  });
}
