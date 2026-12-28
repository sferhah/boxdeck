import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/lists.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/watch_page.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app_test.dart' show FakeEngine;

/// The screens on a small phone: a widget that doesn't fit fails the test by itself.
void main() {
  Future<WatchController> show(WidgetTester tester, Size size) async {
    SharedPreferences.setMockInitialValues({});
    tester.view
      ..physicalSize = size * 3
      ..devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    final watch = WatchController(BoxDeckApi(Uri.parse('http://192.168.1.20:8099/')), FakeEngine(), await SharedPreferences.getInstance());
    watch
      ..lists = [
        ChannelList({'id': 'a.tv', 'name': 'News', 'channels': 1}),
        ChannelList({'id': 'b.tv', 'name': 'Films', 'channels': 1}),
      ]
      ..list = 'a.tv'
      ..qualities = [for (final q in ['Original', 'HD 720p', 'SD 480p', 'Low 360p']) Quality({'id': q, 'label': q})]
      ..entries = [
        for (var i = 1; i < 40; i++)
          Channel({'type': 'channel', 'ref': '1:0:19:$i:2:3:4:0:0:0:', 'name': 'A channel with quite a long name $i', 'available': true, 'number': i, 'badge': '7.0°W', 'qualities': ['Original', 'HD 720p', 'SD 480p', 'Low 360p']})
      ];
    watch.current = watch.playable.first;
    watch.now = Programme({'title': 'A programme whose title is long too, so it is cut', 'begin': 1798182000, 'duration': 3600});
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: WatchPage(watch, Place(watch.api.base, ''), onSwitch: () {})));
    await tester.pump(const Duration(milliseconds: 300));
    return watch;
  }

  final android = TargetPlatformVariant.only(TargetPlatform.android);

  testWidgets('upright: the lists come from the side, and go once one is chosen', (tester) async {
    final watch = await show(tester, const Size(360, 640));
    expect(find.byType(ListsPanel), findsNothing);
    await tester.tap(find.text('News'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byType(ListsPanel), findsOneWidget);
    expect(tester.widget<PopScope<Object?>>(find.byWidgetPredicate((w) => w is PopScope)).canPop, false);
    await tester.binding.handlePopRoute(); // the back button puts them away
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byType(ListsPanel), findsNothing);
    await tester.tap(find.text('News'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    await tester.tap(find.text('Films'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(watch.list, 'b.tv');
    expect(find.byType(ListsPanel), findsNothing);
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('the search was used: the keyboard doesn\'t come back when the lists go', (tester) async {
    await show(tester, const Size(360, 780));
    final keyboard = tester.testTextInput;
    Future<void> tap(Finder what) async {
      await tester.tap(what);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
    }

    await tap(find.byType(TextField));
    expect(keyboard.isVisible, true);
    keyboard.hide(); // the phone's back button: the search keeps the focus
    await tap(find.text('News'));
    expect(find.byType(ListsPanel), findsOneWidget);
    expect(keyboard.isVisible, false);
    await tap(find.text('Films'));
    expect(find.byType(ListsPanel), findsNothing);
    expect(keyboard.isVisible, false);
    await tap(find.byType(TextField)); // still written in when asked
    expect(keyboard.isVisible, true);
    await tap(find.byIcon(Icons.menu_rounded)); // with the keyboard open, and no list chosen
    expect(keyboard.isVisible, false);
    await tester.binding.handlePopRoute();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byType(ListsPanel), findsNothing);
    expect(keyboard.isVisible, false);
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('a server too new for the app: nothing says that it tries again', (tester) async {
    final watch = await show(tester, const Size(360, 780));
    watch
      ..current = null
      ..phase = Phase.idle
      ..trouble = 'Why';
    Future<void> again() async {
      watch.search(' '); // draws it again
      await tester.pump();
    }

    await again();
    expect(find.textContaining('Trying again'), findsOneWidget);
    watch.api.abilities = Abilities({'api_version': 3});
    await again();
    expect(find.textContaining('Trying again'), findsNothing);
    expect(find.text('Why'), findsWidgets);
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('full screen on a phone: back leaves it', (tester) async {
    await show(tester, const Size(360, 780));
    await tester.tap(find.textContaining('long name 1').last);
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byType(ChannelsPanel), findsNothing);
    tester.view.physicalSize = const Size(780, 360) * 3;
    await tester.pump(const Duration(milliseconds: 300));
    await tester.binding.handlePopRoute();
    await tester.pump(const Duration(milliseconds: 300));
    tester.view.physicalSize = const Size(360, 780) * 3;
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byType(ChannelsPanel), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('the first screen fits', (tester) async {
    SharedPreferences.setMockInitialValues({});
    tester.view
      ..physicalSize = const Size(320, 568) * 3
      ..devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    final logins = Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {})));
    await tester.pump();
    expect(find.text('Connect'), findsOneWidget);
  }, variant: android);
}
