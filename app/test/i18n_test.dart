// The app in other languages: which one it takes, that everything has its room, and that Arabic is mirrored.
import 'dart:io';

import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/i18n.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/trace.dart' show appVersion;
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/lists.dart';
import 'package:boxdeck_app/ui/privacy.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/tv_page.dart';
import 'package:boxdeck_app/ui/watch_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app_test.dart' show FakeEngine;

void main() {
  final all = [for (final f in Directory('lang').listSync()) f.uri.pathSegments.last.split('.').first]..sort();
  final windows = TargetPlatformVariant.only(TargetPlatform.windows), android = TargetPlatformVariant.only(TargetPlatform.android);
  tearDown(() => loadTexts(['en']));

  Future<WatchController> controller() async {
    SharedPreferences.setMockInitialValues({'log': true});
    final watch = WatchController(BoxDeckApi(Uri.parse('http://192.168.1.20:8099/')), FakeEngine(), await SharedPreferences.getInstance())
      ..lists = [ChannelList({'id': 'a', 'name': 'News', 'channels': 9})]
      ..list = 'a'
      ..qualities = [Quality.original, Quality({'id': 'hd', 'label': 'HD 720p'})]
      ..entries = [for (var i = 1; i <= 9; i++) Channel({'ref': 'r$i', 'name': 'Channel $i', 'available': true, 'number': i, 'qualities': ['raw', 'hd']})];
    return watch..current = watch.playable.first;
  }

  Future<void> show(WidgetTester tester, Widget page, Size size, [double ratio = 1]) async {
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('window_manager'), (_) async => null);
    tester.view
      ..physicalSize = size
      ..devicePixelRatio = ratio;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(MaterialApp(
        key: UniqueKey(), locale: locale, supportedLocales: [locale], localizationsDelegates: GlobalMaterialLocalizations.delegates, theme: Look.theme(), home: page));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
  }

  testWidgets('the first of the device\'s languages that there is', (tester) async {
    expect((await loadTexts(['xx', 'fr', 'de']), language, tr('Password')), (true, 'fr', 'Mot de passe'));
    expect((await loadTexts(['fr']), tr('Not translated {0}', [1])), (false, 'Not translated 1'));
    expect((await loadTexts(['en', 'fr']), language, tr('Password')), (true, 'en', 'Password'));
    for (final code in ['ar', 'fa']) {
      await loadTexts([code]);
      expect((language, rtl), (code, true));
      expect(tr('Type the password of {0}', ['kids']), contains('\u2068kids\u2069'));
    }
  });

  testWidgets('every language has its room on a phone\'s first screen, a small window and a television', (tester) async {
    for (final code in all) {
      await loadTexts([code]);
      SharedPreferences.setMockInitialValues({});
      final logins = Logins(await SharedPreferences.getInstance());
      await show(tester, ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {}), const Size(360, 740));
      expect(tester.takeException(), null, reason: '$code, first screen');
      expect(find.text(appVersion), findsOneWidget);
      SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/', 'http://192.168.1.20:8099/ kids']});
      final known = Logins(await SharedPreferences.getInstance());
      for (final large in [false, true]) { // a phone, a television: the users, the login, the servers, the address
        tv = large;
        await show(tester, ConnectPage(known, onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.30:8099/'))),
            large ? const Size(1920, 1080) : const Size(360, 740), large ? 2 : 1);
        for (final (here, next) in [('Add a user', 'Add a user'), ('Connect', 'Change'), ('Add a server', 'Add a server'), ('Next', '')]) {
          await tester.pump();
          expect(find.text(tr(here)), findsOneWidget, reason: '$code, $here, television: $large');
          if (large) expect(tester.getRect(find.text(tr(here))).bottom, lessThanOrEqualTo(540 * .95), reason: '$code, $here');
          expect(tester.takeException(), null, reason: '$code, $here, television: $large');
          if (next.isNotEmpty) await tester.tap(find.text(tr(next)));
          await tester.pump(const Duration(milliseconds: 300));
        }
      }
      tv = false;
      for (final phase in [Phase.playing, Phase.tuning, Phase.failed]) {
        final watch = await controller()
          ..phase = phase
          ..reason = tr('The channel arrives, but the player does not start');
        await show(tester, WatchPage(watch, Place(watch.api.base), onSwitch: () {}), const Size(960, 580));
        expect(tester.takeException(), null, reason: '$code, window, $phase');
        expect(find.text(appVersion), findsOneWidget);
        tv = true;
        await show(tester, TvPage(watch, Place(watch.api.base), onSwitch: () {}), const Size(1920, 1080), 2);
        expect(tester.takeException(), null, reason: '$code, television, $phase');
        expect(find.text(appVersion), findsOneWidget);
        final toLists = rtl ? LogicalKeyboardKey.arrowRight : LogicalKeyboardKey.arrowLeft;
        for (final key in [toLists, toLists, LogicalKeyboardKey.enter]) {
          await tester.sendKeyEvent(key);
          await tester.pump();
        }
        expect(find.text(tr('Another user or server')), findsOneWidget, reason: code);
        expect(tester.takeException(), null, reason: '$code, television, settings');
        for (final key in [LogicalKeyboardKey.arrowUp, LogicalKeyboardKey.enter]) { // the last line: Privacy
          await tester.sendKeyEvent(key);
          await tester.pump();
        }
        tv = false;
        expect(find.byType(PrivacyPanel), findsOneWidget, reason: code);
        expect(tester.takeException(), null, reason: '$code, television, privacy');
      }
    }
    await tester.pumpWidget(const SizedBox());
  }, variant: windows);

  testWidgets('in Arabic a computer\'s lists are on the right, and the right arrow brings them', (tester) async {
    await loadTexts(['ar']);
    final watch = await controller()
      ..phase = Phase.playing;
    await show(tester, WatchPage(watch, Place(watch.api.base), onSwitch: () {}), const Size(1440, 860));
    double lists() => tester.getTopRight(find.byType(ListsPanel)).dx;
    Future<void> press(LogicalKeyboardKey key) async {
      await tester.sendKeyEvent(key);
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump(const Duration(milliseconds: 300));
    }

    expect(lists(), 1440);
    expect(tester.getTopRight(find.byType(ChannelsPanel)).dx, 1440 - 244);
    await press(LogicalKeyboardKey.escape);
    expect(lists(), greaterThan(1440));
    await press(LogicalKeyboardKey.arrowLeft);
    expect(lists(), greaterThan(1440));
    await press(LogicalKeyboardKey.arrowRight);
    expect(lists(), 1440);
    await tester.pumpWidget(const SizedBox());
  }, variant: windows);

  testWidgets('in Arabic a television\'s arrows are mirrored with its screen', (tester) async {
    await loadTexts(['ar']);
    tv = true;
    addTearDown(() => tv = false);
    final watch = await controller()
      ..phase = Phase.playing;
    await show(tester, TvPage(watch, Place(watch.api.base), onSwitch: () {}), const Size(1920, 1080), 2);
    double option() => tester.getTopRight(find.byIcon(Icons.live_tv_rounded)).dx;
    Future<void> press(LogicalKeyboardKey key) async {
      await tester.sendKeyEvent(key);
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump(const Duration(milliseconds: 300));
    }

    expect(option(), inInclusiveRange(800, 960));
    await press(LogicalKeyboardKey.arrowLeft); // the channel in full screen
    expect(option(), greaterThan(960));
    await press(LogicalKeyboardKey.arrowRight); // the channels again
    expect(option(), inInclusiveRange(800, 960));
    await tester.pumpWidget(const SizedBox());
  }, variant: android);
}
