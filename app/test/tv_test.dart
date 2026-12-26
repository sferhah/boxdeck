// The television's screens, with a remote's keys only.
import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/number.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/tv_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app_test.dart' show FakeEngine;

/// Only notes what is asked for.
class _Watch extends WatchController {
  _Watch(super.api, super.engine, super.settings);
  final did = <String>[];

  @override
  void play(Channel channel) {
    did.add('play ${channel.name}');
    current = channel;
    phase = Phase.playing;
    notifyListeners();
  }

  @override
  void zap(int step) => did.add('zap $step');

  @override
  void tryAgain() => did.add('again');

  @override
  Future<void> openList(String file) async {
    did.add('open $file');
    list = file;
    entries = _channels(file == 'a.tv' ? 40 : 3);
    notifyListeners();
  }
}

List<Entry> _channels(int count) => [
      const Section('News'),
      for (var i = 1; i <= count; i++) Channel({'ref': '1:0:1:$i:2:3:4:0:0:0:', 'name': 'Channel $i', 'available': true, 'number': i, 'qualities': ['hd', 'sd']}),
    ];

void main() {
  late _Watch watch;
  var left = 0;

  Future<void> press(WidgetTester tester, LogicalKeyboardKey key, [int times = 1]) async {
    for (var i = 0; i < times; i++) {
      await tester.sendKeyEvent(key);
      await tester.pump();
    }
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
  }

  void screen(WidgetTester tester) {
    tester.view
      ..physicalSize = const Size(1920, 1080)
      ..devicePixelRatio = 2;
    addTearDown(tester.view.reset);
    tv = true;
    addTearDown(() => tv = false);
  }

  Future<void> show(WidgetTester tester, {bool playing = true, bool full = true}) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    left = 0;
    watch = _Watch(BoxDeckApi(Uri.parse('http://192.168.1.20:8099/')), FakeEngine(), await SharedPreferences.getInstance())
      ..lists = [
        for (final f in ['a', 'b']) ChannelList({'id': '$f.tv', 'name': 'List $f', 'channels': 3}),
      ]
      ..qualities = [for (final q in ['hd', 'sd']) Quality({'id': q, 'label': q.toUpperCase()})]
      ..list = 'a.tv'
      ..entries = _channels(40);
    if (playing) {
      watch
        ..current = watch.playable.first
        ..phase = Phase.playing;
    }
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: TvPage(watch, Place(watch.api.base, ''), onSwitch: () => left++)));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    if (playing && full) await press(tester, LogicalKeyboardKey.arrowRight);
  }

  bool open(WidgetTester tester) => tester.getTopLeft(find.text('Another user or server')).dx >= 0;

  Future<void> end(WidgetTester tester) => tester.pumpWidget(const SizedBox());

  testWidgets('it starts in the lists, on the channel that plays', (tester) async {
    await show(tester, full: false);
    expect(open(tester), true);
    expect(tester.getSize(find.byKey(const Key('picture'))), const Size(960, 540)); // the lists are over it
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did, ['play Channel 2']);
    expect(open(tester), true); // under the lists
    await press(tester, LogicalKeyboardKey.select);
    expect(open(tester), false); // once more: full screen
    expect(watch.did, ['play Channel 2']);
    await end(tester);
  });

  testWidgets('watching: up and down change the channel', (tester) async {
    await show(tester);
    expect(open(tester), false);
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.arrowUp);
    await press(tester, LogicalKeyboardKey.channelUp);
    expect(watch.did, ['zap 1', 'zap -1', 'zap 1']);
    await end(tester);
  });

  testWidgets('the number keys: after a pause or with OK; Back forgets them; the lists follow', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.digit2);
    await press(tester, LogicalKeyboardKey.digit5);
    expect(find.descendant(of: find.byType(TypedNumber), matching: find.text('25')), findsOneWidget);
    await press(tester, LogicalKeyboardKey.select);
    expect((watch.did.join(', '), open(tester)), ('play Channel 25', false));
    await press(tester, LogicalKeyboardKey.digit3);
    await tester.binding.handlePopRoute();
    await tester.pump(WatchController.pause);
    expect((watch.typed, watch.did.length, open(tester)), ('', 1, false));

    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.digit4);
    await tester.pump(WatchController.pause);
    await tester.pump(const Duration(milliseconds: 300));
    expect((watch.did.last, open(tester)), ('play Channel 4', true));
    await press(tester, LogicalKeyboardKey.arrowDown); // from there
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did.last, 'play Channel 5');
    await end(tester);
  });

  testWidgets('OK opens the channels, and plays the one chosen', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.select);
    expect(open(tester), true);
    await press(tester, LogicalKeyboardKey.select); // the one being watched: not started again
    expect(open(tester), false);
    expect(watch.did, isEmpty);
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowDown, 20);
    expect(tester.getCenter(find.text('Channel 21')).dy, inInclusiveRange(100, 440)); // in view
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did, ['play Channel 21']);
    await end(tester);
  });

  testWidgets('up from the first channel is the last one', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowUp);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did, ['play Channel 40']);
    await end(tester);
  });

  testWidgets('another list, then one of its channels', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.arrowLeft); // the channels, as with Back
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did, ['play Channel 2']);
    await press(tester, LogicalKeyboardKey.arrowLeft); // then the lists
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did.last, 'open b.tv');
    await press(tester, LogicalKeyboardKey.arrowDown); // from channel 2, which plays
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did.last, 'play Channel 3');
    await end(tester);
  });

  testWidgets('the options under the lists', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.arrowLeft, 2);
    await press(tester, LogicalKeyboardKey.arrowDown, 2);
    expect(find.text('Quality: HD'), findsOneWidget);
    await press(tester, LogicalKeyboardKey.select);
    expect(find.text('Quality: SD'), findsOneWidget);
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    expect(left, 1);
    await end(tester);
  });

  testWidgets('one quality only: nothing to choose', (tester) async {
    await show(tester);
    watch.qualities = [Quality.original];
    await press(tester, LogicalKeyboardKey.arrowLeft, 2);
    expect(find.textContaining('Quality:'), findsNothing);
    await press(tester, LogicalKeyboardKey.arrowDown, 2); // the second list, then the first option
    await press(tester, LogicalKeyboardKey.select);
    expect(left, 1);
    await end(tester);
  });

  testWidgets('Back opens the lists, and twice there leaves', (tester) async {
    await show(tester);
    bool mayLeave() => tester.widget<PopScope<Object?>>(find.byWidgetPredicate((w) => w is PopScope)).canPop;
    Future<void> back() async {
      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    final question = find.text('Press Back again to leave');
    await back();
    expect(open(tester), true);
    expect((mayLeave(), question.evaluate().length), (false, 0));
    await back();
    expect((mayLeave(), question.evaluate().length), (true, 1));
    await press(tester, LogicalKeyboardKey.arrowDown); // staying after all
    expect((mayLeave(), question.evaluate().length), (false, 0));
    await back();
    await tester.pump(const Duration(seconds: 5)); // too late: asked again
    expect((mayLeave(), question.evaluate().length), (false, 0));
    await end(tester);
  });

  testWidgets('right of the channels is the picture, of the highlighted channel', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowRight);
    expect(open(tester), false);
    expect(watch.did, isEmpty); // the one being watched: not started again
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowDown, 2);
    await press(tester, LogicalKeyboardKey.arrowRight);
    expect(open(tester), false);
    expect(watch.did, ['play Channel 3']);
    await end(tester);
  });

  testWidgets('the first time, the lists are offered', (tester) async {
    await show(tester, playing: false);
    expect(open(tester), true);
    await end(tester);
  });

  testWidgets('a channel that failed: OK tries again', (tester) async {
    await show(tester);
    watch
      ..reason = 'No signal'
      ..phase = Phase.failed
      ..search(''); // tells the screen
    await tester.pump();
    expect(find.textContaining('Press OK to try again'), findsOneWidget);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did, ['again']);
    await end(tester);
  });

  testWidgets('back on the first screen, the remote starts on the known user', (tester) async {
    await show(tester);
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/']});
    final logins = Logins(await SharedPreferences.getInstance());
    expect(logins.places, isNotEmpty);
    // in the same place as the page before, as in the app
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {})));
    await tester.pump();
    expect(Focus.of(tester.element(find.text('192.168.1.20'))).hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowRight); // the button that forgets them
    expect(Focus.of(tester.element(find.byIcon(Icons.close_rounded))).hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect(Focus.of(tester.element(find.text('192.168.1.20'))).hasFocus, true);
  });

  testWidgets('the first screen: the arrows go through the fields, OK writes', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(Logins(await SharedPreferences.getInstance()), onConnected: (_) {})));
    await tester.pump();
    bool writing() => tester.testTextInput.hasAnyClients && tester.testTextInput.isVisible;
    EditableText field(int i) => tester.widgetList<EditableText>(find.byType(EditableText)).elementAt(i);
    expect(field(0).focusNode.hasFocus, true);
    expect(writing(), false);
    await press(tester, LogicalKeyboardKey.arrowDown); // no server yet: the rest can't be used
    expect(field(0).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.select);
    expect(writing(), true);
    await tester.enterText(find.byType(EditableText).first, 'a b');
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect(writing(), false);
    expect(field(0).focusNode.hasFocus, true);
    expect(find.textContaining('Type an address'), findsOneWidget);

    await tester.pumpWidget(MaterialApp(
        theme: Look.theme(),
        home: ConnectPage(Logins(await SharedPreferences.getInstance()),
            key: const Key('found'), onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.20:8099/')))));
    await tester.pump();
    await press(tester, LogicalKeyboardKey.arrowUp, 2); // from "Connect"
    expect(field(1).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowUp);
    expect(field(0).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect(field(1).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.select);
    expect(writing(), true);
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect(writing(), false);
    expect(field(2).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowRight); // the button beside it shows the password
    await press(tester, LogicalKeyboardKey.select);
    expect(field(2).obscureText, false);
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect(field(2).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowDown); // not through the button
    expect(Focus.of(tester.element(find.text('Connect'))).hasFocus, true);

    await tester.pumpWidget(MaterialApp(
        theme: Look.theme(),
        home: ConnectPage(Logins(await SharedPreferences.getInstance()), key: const Key('several'), onConnected: (_) {}, find: (found, {required stop, known = const []}) async {
          found(Uri.parse('http://192.168.1.20:8099/'));
          found(Uri.parse('http://192.168.1.30:8099/'));
        })));
    await tester.pump();
    await press(tester, LogicalKeyboardKey.arrowUp, 3); // from "Connect"
    expect(field(0).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowRight); // the button beside it: the servers found
    await press(tester, LogicalKeyboardKey.select);
    await tester.pump(const Duration(milliseconds: 400));
    await press(tester, LogicalKeyboardKey.arrowDown, 2);
    await press(tester, LogicalKeyboardKey.select);
    await tester.pump(const Duration(milliseconds: 400));
    expect(field(0).controller.text, '192.168.1.30');
    expect(Focus.of(tester.element(find.text('Connect'))).hasFocus, true);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));
}
