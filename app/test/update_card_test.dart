// The card that says there is a newer version, and where each system asks.
import 'dart:io';

import 'package:boxdeck_app/i18n.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/update_card.dart';
import 'package:boxdeck_app/updates.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

class _Source extends UpdateSource {
  _Source(this.found);
  final Update? found;
  final shown = <String>[];
  @override
  Future<Update?> newerThan(Version current) async => found;
  @override
  Future<void> show(Update update) async => shown.add(update.page);
}

void main() {
  testWidgets('each system asks its own place', (tester) async {
    expect(UpdateSource.here(), switch (defaultTargetPlatform) {
      TargetPlatform.linux => isA<GitHubReleases>(),
      TargetPlatform.windows => isA<MicrosoftStore>(),
      _ => null,
    });
  }, variant: TargetPlatformVariant.all());

  testWidgets('the Store\'s answer', (tester) async {
    String? answer;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('boxdeck/store'), (_) async => answer);
    final found = <String?>[];
    for (answer in [null, '1.0.0', '1.0.1']) {
      found.add((await MicrosoftStore().newerThan((1, 0, 0)))?.version);
    }
    expect(found, [null, null, '1.0.1']);
  });

  testWidgets('the card says it in every language, opens the page, or waits for the next start', (tester) async {
    addTearDown(() => loadTexts(['en']));
    tester.view
      ..physicalSize = const Size(360, 580)
      ..devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final languages = [for (final f in Directory('lang').listSync()) f.uri.pathSegments.last.split('.').first];
    for (final code in ['en', ...languages]) {
      await loadTexts([code]);
      final source = _Source(const Update('1.0.1', 'the page')), updates = Updates(source, current: '1.0.0');
      await tester.pumpWidget(MaterialApp(
          key: UniqueKey(),
          locale: locale,
          supportedLocales: [locale],
          localizationsDelegates: GlobalMaterialLocalizations.delegates,
          theme: Look.theme(),
          builder: (_, page) => UpdateCard(updates, child: page!),
          home: const Scaffold()));
      expect(find.byType(TextButton), findsNothing);
      await updates.check();
      await tester.pump();
      expect(tester.takeException(), null, reason: code);
      expect(find.text(tr('BoxDeck TV {0} is available', ['1.0.1'])), findsOneWidget);
      await tester.tap(find.text(tr('Later')));
      await tester.pump();
      expect((find.byType(TextButton).evaluate().length, source.shown.length), (0, 0));
      await updates.check();
      await tester.pump();
      await tester.tap(find.text(tr('Get it')));
      await tester.pump();
      expect((find.byType(TextButton).evaluate().length, source.shown.length), (0, 1));
    }
  });
}
