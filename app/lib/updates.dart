/// Whether a newer version of the app is published, asked once at each start, to the place where this system's version comes from:
/// GitHub's releases on Linux, the Microsoft Store on Windows (Windows itself asks it). Nothing is downloaded or installed here.
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'trace.dart';

typedef Version = (int, int, int);

/// "1.2.3", and nothing else.
Version? versionOf(String text) {
  final m = RegExp(r'^(\d{1,5})\.(\d{1,5})\.(\d{1,5})$').firstMatch(text);
  return m == null ? null : (int.parse(m[1]!), int.parse(m[2]!), int.parse(m[3]!));
}

int compareVersions(Version a, Version b) => a.$1 != b.$1 ? a.$1 - b.$1 : a.$2 != b.$2 ? a.$2 - b.$2 : a.$3 - b.$3;

/// A newer version, and the page where the person gets it.
class Update {
  const Update(this.version, this.page);
  final String version, page;
}

abstract class UpdateSource {
  /// The newest version if it is newer than [current], or null.
  Future<Update?> newerThan(Version current);

  /// Shows its page, outside the app.
  Future<void> show(Update update);

  /// This system's, or null where the app isn't published yet.
  static UpdateSource? here() => switch (defaultTargetPlatform) {
        TargetPlatform.linux => GitHubReleases('.flatpak'),
        TargetPlatform.windows => MicrosoftStore(),
        _ => null,
      };
}

/// The releases named apptv-vX.Y.Z. One counts only if it has a file for this system: another system's may be alone in it.
class GitHubReleases extends UpdateSource {
  GitHubReleases(this.ending, {Uri? api}) : api = api ?? Uri.parse('https://api.github.com/');
  static const repository = 'sferhah/boxdeck', prefix = 'apptv-v';
  final String ending;
  final Uri api;

  @override
  Future<Update?> newerThan(Version current) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
    try {
      final tags = await _ask(client, 'git/matching-refs/tags/$prefix') as List;
      final newer = [
        for (final t in tags)
          if (versionOf('${(t as Map)['ref']}'.replaceFirst('refs/tags/$prefix', '')) case final v? when compareVersions(v, current) > 0) v
      ]..sort((a, b) => compareVersions(b, a));
      for (final (a, b, c) in newer.take(3)) {
        final version = '$a.$b.$c';
        final release = await _ask(client, 'releases/tags/$prefix$version') as Map?;
        if (release == null) continue; // a tag alone
        final files = release['assets'] as List? ?? const [];
        if (files.any((f) => '${(f as Map)['name']}'.endsWith(ending))) {
          return Update(version, 'https://github.com/$repository/releases/tag/$prefix$version');
        }
      }
      return null;
    } finally {
      client.close(force: true);
    }
  }

  /// Null if there is no such thing.
  Future<Object?> _ask(HttpClient client, String what) => () async {
        final request = await client.getUrl(api.resolve('repos/$repository/$what'));
        final answer = await request.close();
        final body = await utf8.decodeStream(answer);
        if (answer.statusCode == 404) return null;
        if (answer.statusCode != 200) throw HttpException('error ${answer.statusCode}');
        return jsonDecode(body) as Object?;
      }()
          .timeout(const Duration(seconds: 15));

  @override
  Future<void> show(Update update) => Process.start('xdg-open', [update.page], mode: ProcessStartMode.detached);
}

/// Windows says which version the Store has for this computer (windows/runner/store_update.cpp); nothing if the app isn't from there.
class MicrosoftStore extends UpdateSource {
  static const _channel = MethodChannel('boxdeck/store');

  @override
  Future<Update?> newerThan(Version current) async {
    final found = await _channel.invokeMethod<String>('update');
    final version = found == null ? null : versionOf(found);
    if (version == null || compareVersions(version, current) <= 0) return null;
    return Update(found!, 'ms-windows-store://pdp/?ProductId=9MTW3HD3DX8W');
  }

  @override
  Future<void> show(Update update) => Process.start('explorer.exe', [update.page], mode: ProcessStartMode.detached);
}

/// What the app shows of it: null until a newer version is found, and again once the person has answered.
class Updates extends ValueNotifier<Update?> {
  Updates(this.source, {String current = appVersion}) : current = versionOf(current)!, super(null);
  final UpdateSource? source;
  final Version current;

  /// Never in the way: without an answer, the log has the reason and the app goes on.
  Future<void> check() async {
    final source = this.source;
    if (source == null) return;
    try {
      final found = await source.newerThan(current);
      trace(found == null ? 'updates: none' : 'updates: ${found.version} is published');
      value = found;
    } on Object catch (e) {
      trace('updates: can\'t be checked: $e');
    }
  }

  Future<void> get() async {
    final update = value;
    if (update == null) return;
    later();
    try {
      await source!.show(update);
    } on Object catch (e) {
      trace('updates: its page can\'t be opened: $e');
    }
  }

  /// Until the next start.
  void later() => value = null;
}
