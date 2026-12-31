// On a computer: the lists over the picture, as on a television, with a mouse and a keyboard.
import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/lists.dart';
import 'package:boxdeck_app/ui/number.dart';
import 'package:boxdeck_app/ui/stage.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/watch_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app_test.dart' show FakeEngine;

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
}

void main() {
  late _Watch watch;
  final windows = TargetPlatformVariant.only(TargetPlatform.windows);

  Future<void> show(WidgetTester tester, [Size size = const Size(1440, 860)]) async {
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('window_manager'), (_) async => null);
    SharedPreferences.setMockInitialValues({});
    tester.view
      ..physicalSize = size
      ..devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    watch = _Watch(BoxDeckApi(Uri.parse('http://192.168.1.20:8099/')), FakeEngine(), await SharedPreferences.getInstance())
      ..lists = [ChannelList({'id': 'a.tv', 'name': 'News', 'channels': 40})]
      ..list = 'a.tv'
      ..qualities = [for (final q in ['Original', 'HD 720p', 'SD 480p', 'Low 360p']) Quality({'id': q, 'label': q})]
      ..entries = [for (var i = 1; i <= 40; i++) Channel({'ref': 'r$i', 'name': 'Channel $i', 'available': true, 'number': i, 'qualities': ['Original', 'HD 720p', 'SD 480p', 'Low 360p']})];
    watch
      ..current = watch.playable.first
      ..phase = Phase.playing;
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: WatchPage(watch, Place(watch.api.base), onSwitch: () {})));
    await tester.pump(const Duration(milliseconds: 300));
  }

  bool lists(WidgetTester tester) => tester.getTopLeft(find.byType(ListsPanel)).dx >= 0;
  Future<void> settle(WidgetTester tester) async {
    await tester.pump(const Duration(milliseconds: 350)); // no second click comes
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump();
  }

  Future<void> press(WidgetTester tester, LogicalKeyboardKey key) async {
    await tester.sendKeyEvent(key);
    await settle(tester);
  }

  Future<void> end(WidgetTester tester) => tester.pumpWidget(const SizedBox());

  testWidgets('the picture fills the window, under the lists; clicks put them away and back', (tester) async {
    await show(tester);
    expect(tester.getSize(find.byType(Stage)), const Size(1440, 860));
    expect(lists(tester), true);
    await tester.tap(find.descendant(of: find.byType(ChannelsPanel), matching: find.text('Channel 2')));
    await settle(tester);
    expect((watch.did.join(', '), lists(tester)), ('play Channel 2', true));
    await tester.tap(find.descendant(of: find.byType(ChannelsPanel), matching: find.text('Channel 2')));
    await settle(tester);
    expect(lists(tester), false);
    expect(watch.did.length, 1);
    await tester.tapAt(const Offset(1000, 300));
    await settle(tester);
    expect(lists(tester), true);
    await tester.tapAt(const Offset(1000, 300));
    await settle(tester);
    expect(lists(tester), false);
    await end(tester);
  }, variant: windows);

  testWidgets('the favourites: B, the star of the controls, and the one of a line under the mouse', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.escape);
    await tester.pump(const Duration(seconds: 5));
    await press(tester, LogicalKeyboardKey.keyB);
    expect(watch.isFavourite(watch.current), true);
    final star = find.descendant(of: find.byType(Stage), matching: find.byType(FavouriteButton));
    expect(tester.widget<AnimatedOpacity>(find.ancestor(of: star, matching: find.byType(AnimatedOpacity)).first).opacity, 1); // it says so
    await tester.tap(star);
    await settle(tester);
    expect((watch.isFavourite(watch.current), lists(tester)), (false, false));
    await press(tester, LogicalKeyboardKey.enter);

    final line = find.descendant(of: find.byType(ChannelsPanel), matching: find.text('Channel 3')), mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    final its = find.descendant(of: find.byType(ChannelsPanel), matching: find.byIcon(Icons.star_border_rounded));
    expect(its, findsNothing);
    await mouse.addPointer(location: tester.getCenter(line));
    addTearDown(mouse.removePointer);
    await mouse.moveTo(tester.getCenter(line) + const Offset(1, 1));
    await settle(tester);
    await tester.tap(its);
    await settle(tester);
    expect((watch.isFavourite(watch.playable.elementAt(2)), watch.did.length, find.text('My favourites').evaluate().length), (true, 0, 1));
    await end(tester);
  }, variant: windows);

  testWidgets('the keys: the arrows change the channel without the lists, and move in them', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.escape);
    expect(lists(tester), false);
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect(watch.did, ['zap 1']);
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect(lists(tester), true);
    await press(tester, LogicalKeyboardKey.arrowDown); // from the channel being watched
    await press(tester, LogicalKeyboardKey.enter);
    expect((watch.did.join(', '), lists(tester)), ('zap 1, play Channel 2', true));
    await press(tester, LogicalKeyboardKey.enter);
    expect(lists(tester), false);
    await press(tester, LogicalKeyboardKey.enter);
    expect((watch.did.length, lists(tester)), (2, true));
    await end(tester);
  }, variant: windows);

  testWidgets('a number changes the channel: typed over the picture, played after a pause or with Enter', (tester) async {
    await show(tester);
    Future<void> type(List<LogicalKeyboardKey> keys) async {
      for (final k in keys) {
        await tester.sendKeyEvent(k);
      }
      await tester.pump();
    }

    await type([LogicalKeyboardKey.digit1, LogicalKeyboardKey.numpad2]);
    expect(find.descendant(of: find.byType(TypedNumber), matching: find.text('12')), findsOneWidget);
    expect(find.descendant(of: find.byType(TypedNumber), matching: find.text('Channel 12')), findsOneWidget);
    expect(watch.did, isEmpty);
    await tester.pump(WatchController.pause);
    expect((watch.did.join(', '), watch.typed), ('play Channel 12', ''));

    // the lists have the keyboard: Enter is the number's, not theirs
    await press(tester, LogicalKeyboardKey.escape);
    await press(tester, LogicalKeyboardKey.enter);
    expect(lists(tester), true);
    await type([LogicalKeyboardKey.digit7, LogicalKeyboardKey.enter]);
    expect((watch.did.last, watch.did.length, lists(tester)), ('play Channel 7', 2, true));
    await type([LogicalKeyboardKey.digit9, LogicalKeyboardKey.escape]);
    await settle(tester);
    expect((watch.typed, lists(tester)), ('', true));

    // a French keyboard
    expect(digitOf(const KeyDownEvent(physicalKey: PhysicalKeyboardKey.digit1, logicalKey: LogicalKeyboardKey.ampersand, timeStamp: Duration.zero)), '1');
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.digit1);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.tap(find.byType(TextField));
    await type([LogicalKeyboardKey.digit1]); // the search's
    expect((watch.typed, watch.did.length), ('', 2));
    await end(tester);
  }, variant: windows);

  testWidgets('the search brings the lists; its letters are no shortcuts', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.escape);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyF);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await settle(tester);
    expect(lists(tester), true);
    expect(tester.widget<TextField>(find.byType(TextField)).focusNode!.hasFocus, true);
    await press(tester, LogicalKeyboardKey.keyM);
    expect(watch.muted, false);
    await press(tester, LogicalKeyboardKey.escape); // leaves the search first
    expect(lists(tester), true);
    await press(tester, LogicalKeyboardKey.escape);
    expect(lists(tester), false);
    await end(tester);
  }, variant: windows);

  testWidgets("the window's buttons come with the mouse, beside the lists, and not in full screen", (tester) async {
    await show(tester);
    double seen() => tester.widget<AnimatedOpacity>(find.ancestor(of: find.byType(WindowBar), matching: find.byType(AnimatedOpacity))).opacity;
    expect(seen(), 0);
    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: const Offset(1300, 300));
    await mouse.moveTo(const Offset(1300, 10)); // over the bar itself
    await settle(tester);
    expect(seen(), 1);
    expect(tester.getTopLeft(find.byType(WindowBar)).dx, tester.getTopRight(find.byType(ChannelsPanel)).dx);
    await tester.pump(const Duration(seconds: 4));
    expect(seen(), 0);

    // resting on them, they stay, even when Windows says that the mouse has left (over the maximise button)
    AppWindow.mouse = () => const Offset(1360, 10);
    addTearDown(() => AppWindow.mouse = () => null);
    await mouse.moveTo(const Offset(1360, 10));
    await tester.pump();
    await mouse.moveTo(const Offset(-10, -10));
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(seconds: 2));
      expect(seen(), 1);
    }
    AppWindow.mouse = () => const Offset(1360, 300);
    await tester.pump(const Duration(seconds: 2));
    expect(seen(), 0);
    await press(tester, LogicalKeyboardKey.escape);
    expect(tester.getTopLeft(find.byType(WindowBar)), Offset.zero);
    await press(tester, LogicalKeyboardKey.keyF);
    expect(find.byType(WindowBar), findsNothing);
    await press(tester, LogicalKeyboardKey.keyF);
    expect(find.byType(WindowBar), findsOneWidget);
    await mouse.removePointer();
    await end(tester);
  }, variant: windows);

  testWidgets("a Mac's window keeps its own buttons, says when it is in full screen, and Command replaces Control", (tester) async {
    await show(tester);
    expect(find.byType(WindowBar), findsNothing);
    bool full() => tester.widget<Stage>(find.byType(Stage)).full;
    AppWindow.onFull!(true); // the green button
    await settle(tester);
    expect(full(), true);
    AppWindow.onFull!(false);
    await settle(tester);
    expect(full(), false);

    await press(tester, LogicalKeyboardKey.escape);
    expect(lists(tester), false);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.metaLeft);
    await press(tester, LogicalKeyboardKey.keyM); // Minimize
    expect(watch.muted, false);
    await press(tester, LogicalKeyboardKey.keyF);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.metaLeft);
    expect((lists(tester), full()), (true, false));
    await end(tester);
    expect(AppWindow.onFull, null);
  }, variant: TargetPlatformVariant.only(TargetPlatform.macOS));

  testWidgets('the screen is kept on while a channel plays, and no longer', (tester) async {
    final asked = <Object?>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('boxdeck/screen'), (call) async {
      asked.add((call.method, call.arguments));
      return null;
    });
    await show(tester);
    watch.play(watch.playable.first);
    expect(asked, [('awake', true)]);
    watch
      ..phase = Phase.failed
      ..search('');
    expect(asked.last, ('awake', false));
    watch.play(watch.playable.first);
    expect(asked.last, ('awake', true));
    await end(tester);
    expect((asked.last, asked.length), (('awake', false), 4));
  }, variant: TargetPlatformVariant({TargetPlatform.windows, TargetPlatform.linux, TargetPlatform.macOS}));

  for (final size in const [Size(940, 540), Size(1440, 860)]) {
    testWidgets('the controls and the log fit in ${size.width.round()}, beside the lists too', (tester) async {
      await show(tester, size);
      watch.toggleLog();
      final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await mouse.addPointer(location: Offset(size.width - 60, 300));
      await mouse.moveTo(Offset(size.width - 50, 310));
      await settle(tester);
      expect(find.text('Original'), findsOneWidget);
      expect(tester.getTopLeft(find.text('Original')).dx, greaterThan(tester.getTopRight(find.byType(ChannelsPanel)).dx));
      await press(tester, LogicalKeyboardKey.escape);
      expect(lists(tester), false);
      await mouse.removePointer();
      await end(tester);
    }, variant: windows);
  }
}
