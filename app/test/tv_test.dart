// The television's screens, with a remote's keys only.
import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/number.dart';
import 'package:boxdeck_app/ui/privacy.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/track.dart';
import 'package:boxdeck_app/ui/tv_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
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
  void hold() {
    did.add('hold');
    super.hold();
  }

  @override
  Future<void> openList(String file) async {
    did.add('open $file');
    list = file;
    entries = _channels(file == 'a.tv' ? 40 : 3);
    notifyListeners();
  }
}

/// Notes what the server is asked.
class Asked extends Logins {
  Asked(super.settings);
  String did = '';
  @override
  BoxDeckApi api(Place place) => _AskedApi(this, place);
  @override
  Future<void> save(Place place, String token) async {}
}

class _AskedApi extends BoxDeckApi {
  _AskedApi(this.log, Place place) : super(place.base, user: place.user);
  final Asked log;
  @override
  Future<Map<String, dynamic>> session() async {
    log.did += 'session ';
    return {};
  }

  @override
  Future<bool> loginNeeded() async => true;
  @override
  Future<void> login(String password) async {
    log.did += 'login $user ';
    token = 'x';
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

  bool open(WidgetTester tester) => tester.getTopLeft(find.byIcon(Icons.settings_rounded)).dx >= 0;

  Future<void> end(WidgetTester tester) => tester.pumpWidget(const SizedBox());

  testWidgets('it starts in the lists, on the channel that plays', (tester) async {
    await show(tester, full: false);
    expect(open(tester), true);
    expect(tester.getSize(find.byKey(const Key('picture'))), const Size(960, 540)); // the lists are over it
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did, ['play Channel 2']);
    expect(open(tester), true); // the lists stay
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

  testWidgets('the channel\'s speed is beside its name, once it is known', (tester) async {
    await show(tester);
    expect(find.textContaining('Mbit/s'), findsNothing);
    watch.speed.value = 5.84;
    await tester.pump();
    expect(find.text('5.8 Mbit/s'), findsOneWidget);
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

  testWidgets('OK held down: a favourite, or no longer; let go before, it is OK alone', (tester) async {
    Future<void> hold(int ms) async {
      await tester.sendKeyDownEvent(LogicalKeyboardKey.select);
      await tester.pump(Duration(milliseconds: ms ~/ 2));
      await tester.sendKeyRepeatEvent(LogicalKeyboardKey.select);
      await tester.pump(Duration(milliseconds: ms ~/ 2));
      await tester.sendKeyUpEvent(LogicalKeyboardKey.select);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    await show(tester);
    await hold(800); // full screen: the one being watched
    expect((watch.isFavourite(watch.current), open(tester)), (true, false));
    expect(find.text('Added to My favourites'), findsWidgets);
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
    expect(find.text('Added to My favourites'), findsNothing);
    await hold(300);
    expect((open(tester), watch.isFavourite(watch.current)), (true, true));
    expect(find.text('Hold OK: remove from favourites'), findsWidgets);
    await press(tester, LogicalKeyboardKey.arrowDown); // in the lists: the highlighted one
    await hold(800);
    expect((watch.isFavourite(watch.playable.elementAt(1)), watch.did.join(), find.text('My favourites').evaluate().length), (true, '', 1));
    await press(tester, LogicalKeyboardKey.arrowLeft); // still on the list that is shown
    expect(tester.widget<Visibility>(find.ancestor(of: find.text('Added to My favourites').last, matching: find.byType(Visibility)).first).visible, false);
    await press(tester, LogicalKeyboardKey.arrowDown);
    await hold(800); // on a list, there is nothing to hold it for
    expect(watch.did, ['open b.tv']);
    await end(tester);
  });

  testWidgets('OK was already down on the screen before: nothing happens when it is let go', (tester) async {
    await show(tester);
    await tester.pumpWidget(const SizedBox());
    await tester.sendKeyDownEvent(LogicalKeyboardKey.select);
    await show(tester, full: false);
    await tester.sendKeyRepeatEvent(LogicalKeyboardKey.select);
    await tester.pump(const Duration(seconds: 1));
    await tester.sendKeyUpEvent(LogicalKeyboardKey.select);
    await tester.pump();
    expect((watch.did.length, open(tester), watch.isFavourite(watch.current)), (0, true, false));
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

  bool lit(WidgetTester tester) => tester.widget<Icon>(find.byIcon(Icons.settings_rounded)).color == Colors.white;
  final option = find.text('Another user or server');

  testWidgets('scrolling the lists never leads to the settings', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.arrowLeft, 2);
    for (final (key, times) in [(LogicalKeyboardKey.arrowUp, 5), (LogicalKeyboardKey.arrowDown, 8), (LogicalKeyboardKey.channelDown, 3), (LogicalKeyboardKey.channelUp, 3)]) {
      await press(tester, key, times);
      expect((lit(tester), option.evaluate().length), (false, 0), reason: '$key');
    }
    await press(tester, LogicalKeyboardKey.arrowUp); // from the first list: the last one
    await press(tester, LogicalKeyboardKey.select);
    expect((watch.did.join(), left), ('open b.tv', 0));
    await end(tester);
  });

  testWidgets('the settings: left of the lists, then OK', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.arrowLeft, 1);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.arrowLeft); // to the lists; held down: not further
    await tester.sendKeyRepeatEvent(LogicalKeyboardKey.arrowLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.arrowLeft);
    await tester.pump();
    expect(lit(tester), false);
    for (final back in [LogicalKeyboardKey.arrowDown, LogicalKeyboardKey.arrowRight, LogicalKeyboardKey.escape]) {
      await press(tester, LogicalKeyboardKey.arrowLeft);
      expect((lit(tester), option.evaluate().length), (true, 0));
      await press(tester, back);
      expect((lit(tester), open(tester)), (false, true), reason: '$back');
    }
    await press(tester, LogicalKeyboardKey.arrowLeft);
    await press(tester, LogicalKeyboardKey.select);
    expect(find.text('Quality: HD'), findsOneWidget);
    expect(find.text('List a'), findsNothing);
    await press(tester, LogicalKeyboardKey.select);
    expect(find.text('Quality: SD'), findsOneWidget);
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    expect(left, 1);
    await press(tester, LogicalKeyboardKey.escape);
    expect((option.evaluate().length, find.text('Press Back again to leave').evaluate().length), (0, 0));
    await press(tester, LogicalKeyboardKey.arrowDown); // in the lists again
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did.last, 'open b.tv');
    await end(tester);
  });

  testWidgets('the settings: Privacy shows a QR code and the address, for a phone', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.arrowLeft, 3);
    await press(tester, LogicalKeyboardKey.select);
    final address = find.text('github.com/sferhah/boxdeck/blob/main/PRIVACY.md');
    await press(tester, LogicalKeyboardKey.arrowDown, 3);
    expect((find.text('Privacy').evaluate().length, address.evaluate().length), (1, 0));
    await press(tester, LogicalKeyboardKey.select);
    expect((find.text('Privacy').evaluate().length, address.evaluate().length), (1, 1));
    expect(tester.getRect(find.byType(PrivacyPanel)).bottom, lessThan(540 - 20)); // all of it on the screen
    await press(tester, LogicalKeyboardKey.select);
    expect((find.text('Privacy').evaluate().length, address.evaluate().length), (1, 0));
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowUp); // another line: put away
    expect(address, findsNothing);
    await end(tester);
  });

  testWidgets('back from the settings, the list one was on is still in view', (tester) async {
    await show(tester);
    watch.lists = [for (var i = 1; i <= 30; i++) ChannelList({'id': '$i.tv', 'name': 'List $i', 'channels': 3})];
    for (final back in [LogicalKeyboardKey.escape, LogicalKeyboardKey.backspace, LogicalKeyboardKey.arrowRight, LogicalKeyboardKey.arrowLeft, null]) {
      await press(tester, LogicalKeyboardKey.select);
      await press(tester, LogicalKeyboardKey.arrowLeft);
      await press(tester, LogicalKeyboardKey.arrowDown, 20);
      await press(tester, LogicalKeyboardKey.arrowLeft);
      await press(tester, LogicalKeyboardKey.select);
      expect(find.text('List 21'), findsNothing);
      if (back == null) { // the remote's own
        await tester.binding.handlePopRoute();
        await tester.pump();
        await tester.pump();
      } else {
        await press(tester, back);
      }
      expect((lit(tester), find.text('Press Back again to leave').evaluate().length), (false, 0), reason: '$back');
      expect(tester.getCenter(find.text('List 21')).dy, inInclusiveRange(100, 440), reason: '$back');
      await press(tester, LogicalKeyboardKey.contextMenu); // full screen
    }
    await end(tester);
  });

  testWidgets('one quality only: nothing to choose', (tester) async {
    await show(tester);
    watch.qualities = [Quality.original];
    await press(tester, LogicalKeyboardKey.arrowLeft, 3);
    await press(tester, LogicalKeyboardKey.select);
    expect(find.textContaining('Quality:'), findsNothing);
    await press(tester, LogicalKeyboardKey.select);
    expect(left, 1);
    await end(tester);
  });

  testWidgets('the server can\'t be reached: another one can be chosen, or the app left', (tester) async {
    await show(tester, playing: false);
    watch
      ..lists = []
      ..entries = []
      ..trouble = 'Not reached'
      ..search(''); // tells the screen
    await tester.pump();
    expect(lit(tester), true);
    for (final key in [LogicalKeyboardKey.arrowDown, LogicalKeyboardKey.arrowUp, LogicalKeyboardKey.arrowRight, LogicalKeyboardKey.arrowLeft]) {
      await press(tester, key);
      expect(lit(tester), true, reason: '$key');
    }
    await press(tester, LogicalKeyboardKey.select);
    expect(option, findsOneWidget);
    await press(tester, LogicalKeyboardKey.escape);
    expect((lit(tester), option.evaluate().length), (true, 0));
    await press(tester, LogicalKeyboardKey.escape);
    expect(find.text('Press Back again to leave'), findsOneWidget);
    await tester.pump(const Duration(seconds: 5));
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

  testWidgets('play/pause: stops the channel, and starts it again; OK too', (tester) async {
    await show(tester);
    await press(tester, LogicalKeyboardKey.mediaPlay); // it plays already
    expect(watch.did, isEmpty);
    await press(tester, LogicalKeyboardKey.mediaPlayPause);
    expect((watch.did.join(' '), watch.phase, find.byIcon(Icons.pause_rounded).evaluate().length), ('hold', Phase.paused, 1));
    await press(tester, LogicalKeyboardKey.mediaPause);
    expect(watch.did, ['hold']);
    await press(tester, LogicalKeyboardKey.mediaPlayPause);
    await press(tester, LogicalKeyboardKey.select);
    expect((watch.did.join(' '), open(tester)), ('hold again again', false));
    await press(tester, LogicalKeyboardKey.arrowLeft); // in the lists, the channel that is paused
    await press(tester, LogicalKeyboardKey.select);
    expect((watch.did.last, open(tester)), ('play Channel 1', true));
    await end(tester);
  });

  testWidgets('a recording or a song: the first press does as ever; right selects the bar, and the keys are its own until it goes', (tester) async {
    await show(tester);
    watch
      ..length = 125000
      ..canSeek = true
      ..showInfo();
    await tester.pump();
    bool selected() => tester.widget<TrackBar>(find.byType(TrackBar)).selected;
    for (final key in [LogicalKeyboardKey.arrowLeft, LogicalKeyboardKey.select]) { // the bar is there, but not selected
      await press(tester, key);
      expect((open(tester), watch.at.value, watch.phase), (true, 0, Phase.playing));
      await press(tester, LogicalKeyboardKey.select); // the one being watched: full screen
      expect(open(tester), false);
    }
    await press(tester, LogicalKeyboardKey.arrowRight);
    expect((selected(), watch.at.value), (true, 0));
    await press(tester, LogicalKeyboardKey.arrowRight, 2);
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect((watch.at.value, open(tester), find.text('0:10').evaluate().length, find.text('2:05').evaluate().length), (10000, false, 1, 1));
    await press(tester, LogicalKeyboardKey.select);
    expect((watch.did.last, watch.phase, open(tester)), ('hold', Phase.paused, false));
    await tester.pump(const Duration(seconds: 12));
    expect(selected(), true); // it stays while paused
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did.last, 'again');

    watch.phase = Phase.playing;
    await tester.binding.handlePopRoute(); // Back puts it away, and no more
    await tester.pump();
    expect((selected(), open(tester)), (false, false));
    await press(tester, LogicalKeyboardKey.arrowRight);
    await tester.pump(const Duration(seconds: 6));
    expect(selected(), false); // by itself too
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect((open(tester), watch.at.value), (true, 10000));
    await press(tester, LogicalKeyboardKey.mediaFastForward); // has one meaning only
    expect(watch.at.value, 20000);
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowRight);
    watch // another channel, then a track again: nothing is selected
      ..length = 0
      ..showInfo()
      ..length = 125000
      ..showInfo();
    await tester.pump();
    expect(selected(), false);
    watch.phase = Phase.ended;
    watch.showInfo();
    await tester.pump();
    expect(find.textContaining('Press OK to play again'), findsOneWidget);
    await press(tester, LogicalKeyboardKey.select);
    expect(watch.did.last, 'again');
    await end(tester);
  });

  testWidgets('back on the first screen, the remote starts on the known user', (tester) async {
    await show(tester);
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/']});
    final logins = Logins(await SharedPreferences.getInstance());
    expect(logins.places, isNotEmpty);
    // in the same place as the page before, as in the app
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, from: logins.servers.single, onConnected: (_) {})));
    await tester.pump();
    expect(Focus.of(tester.element(find.text('Everything'))).hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowRight); // the button that forgets them
    expect(Focus.of(tester.element(find.byIcon(Icons.close_rounded))).hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect(Focus.of(tester.element(find.text('Everything'))).hasFocus, true);
  });

  testWidgets('the field being written is above the keyboard, which doesn\'t say its height', (tester) async {
    screen(tester);
    final fields = find.byType(EditableText);
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/', 'http://192.168.1.20:8099/ kids', 'http://192.168.1.20:8099/ salon']});
    final logins = Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pump();
    for (final (button, count) in [('Add a user', 2), ('Add a server', 1)]) {
      Focus.of(tester.element(find.text(button))).requestFocus();
      await tester.pump();
      await press(tester, LogicalKeyboardKey.select);
      expect(fields.evaluate().length, count);
      for (var i = 0; i < count; i++) {
        tester.widget<EditableText>(fields.at(i)).focusNode.requestFocus();
        await tester.pump();
        await press(tester, LogicalKeyboardKey.select);
        await tester.pump(const Duration(milliseconds: 300));
        final at = tester.getRect(fields.at(i));
        expect((tester.testTextInput.isVisible, at.top > 20, at.bottom < 200), (true, true, true), reason: '$button, $i: $at');
        tester.testTextInput.hide(); // Back
        expect(tester.testTextInput.isVisible, false);
        await press(tester, LogicalKeyboardKey.select);
        expect(tester.testTextInput.isVisible, true);
        await press(tester, LogicalKeyboardKey.arrowUp); // the page is as before
        await tester.pump(const Duration(milliseconds: 300));
      }
      for (var i = 0; i < 2 && count == 2; i++) { // the users, the servers
        await tester.binding.handlePopRoute();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
      }
    }
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('the cursor stays where it was put when the keyboard opens again and moves it to the end', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    final logins = Asked(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pumpAndSettle();
    final text = tester.widget<EditableText>(find.byType(EditableText).first).controller;
    Future<void> toTheEnd() async { // what Google TV's keyboard does
      tester.testTextInput.updateEditingValue(TextEditingValue(text: text.text, selection: TextSelection.collapsed(offset: text.text.length)));
      await tester.pump();
    }

    await press(tester, LogicalKeyboardKey.select);
    await tester.enterText(find.byType(EditableText).first, 'a bcd');
    tester.testTextInput.hide(); // Back
    await press(tester, LogicalKeyboardKey.arrowLeft, 3);
    expect(text.selection.end, 2);
    await press(tester, LogicalKeyboardKey.select);
    await toTheEnd();
    expect(text.selection.end, 2);
    await toTheEnd(); // the user, this time
    expect(text.selection.end, 5);

    tester.testTextInput.hide();
    await press(tester, LogicalKeyboardKey.arrowLeft, 3);
    await tester.testTextInput.receiveAction(TextInputAction.done); // it isn't an address: still there, not being written
    await tester.pump(const Duration(milliseconds: 300));
    await press(tester, LogicalKeyboardKey.arrowLeft); // the cursor isn't shown: it doesn't move
    await press(tester, LogicalKeyboardKey.select);
    await tester.pump(const Duration(milliseconds: 300));
    await toTheEnd();
    expect(text.selection.end, 2);
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  testWidgets('the first screen: the keyboard\'s OK goes to the next field, the password\'s connects', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    final logins = Asked(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pumpAndSettle();
    bool on(int i) => tester.widgetList<EditableText>(find.byType(EditableText)).elementAt(i).focusNode.hasFocus;
    Future<void> write(int i, String text) async {
      await press(tester, LogicalKeyboardKey.select);
      expect(tester.testTextInput.isVisible, true);
      await tester.enterText(find.byType(EditableText).at(i), text);
      await tester.testTextInput.receiveAction(TextInputAction.done);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    await write(0, 'a b');
    expect((on(0), tester.testTextInput.isVisible), (true, false)); // to correct it
    await write(0, '192.168.1.20');
    for (final (name, hint) in [('User', 'Empty: everything'), ('Password', 'If the server asks for one')]) { // seen to be empty
      expect(tester.getBottomLeft(find.text(name)).dy, lessThan(tester.getTopLeft(find.text(hint)).dy));
      expect(tester.widget<AnimatedOpacity>(find.ancestor(of: find.text(hint), matching: find.byType(AnimatedOpacity)).first).opacity, 1);
    }
    expect((on(0), tester.testTextInput.isVisible, logins.did), (true, true, 'session '));
    await write(0, 'kids');
    expect((on(1), tester.testTextInput.isVisible, logins.did), (true, true, 'session '));
    await tester.pumpAndSettle();
    expect(tester.getRect(find.byType(EditableText).at(1)).bottom, lessThan(200)); // above the keyboard
    await write(1, 'right');
    expect(logins.did, 'session login kids ');
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Apple TV: the screens are as large as on the other televisions', (tester) async {
    tester.view
      ..physicalSize = const Size(1920, 1080)
      ..devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    appleTv = true;
    addTearDown(() => appleTv = false);
    expect(await AppWindow.isTv(), true);
    late Size size;
    final page = Builder(builder: (context) {
      size = MediaQuery.sizeOf(context);
      return const Align(alignment: Alignment.topLeft, child: SizedBox(key: Key('box'), width: 100, height: 50));
    });
    await tester.pumpWidget(MaterialApp(builder: (_, child) => TvSized(child: child!), home: page));
    expect(size, const Size(960, 540));
    expect(tester.getRect(find.byKey(const Key('box'))), const Rect.fromLTWH(0, 0, 200, 100));
  });

  testWidgets('Apple TV: the fields can be written at once; a real keyboard writes in them, unless the one on the screen does', (tester) async {
    screen(tester);
    appleTv = true;
    addTearDown(() => appleTv = AppWindow.keyboardOpen = false);
    SharedPreferences.setMockInitialValues({});
    final logins = Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pumpAndSettle();
    final field = tester.widget<EditableText>(find.byType(EditableText).first);
    expect(field.readOnly, false);
    expect(field.focusNode.hasPrimaryFocus, true);
    String text() => field.controller.text;
    await tester.sendKeyEvent(LogicalKeyboardKey.keyT);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyV);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyX);
    await tester.sendKeyEvent(LogicalKeyboardKey.backspace);
    expect(text(), 'tv');
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    expect(text(), 'tv');
    AppWindow.keyboardOpen = true;
    await tester.sendKeyEvent(LogicalKeyboardKey.keyT);
    expect(text(), 'tv');
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('the button that forgets someone is not on the way, and asks', (tester) async {
    screen(tester);
    FlutterSecureStorage.setMockInitialValues({});
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/', 'http://192.168.1.20:8099/ kids']});
    final logins = Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pump();
    bool on(Finder what) => Focus.of(tester.element(what)).hasFocus;
    final forget = find.byIcon(Icons.close_rounded), question = find.text('Log out and forget kids?');
    await press(tester, LogicalKeyboardKey.arrowDown, 2);
    expect(on(find.text('Add a user')), true);
    await press(tester, LogicalKeyboardKey.arrowUp);
    expect((on(find.text('kids')), on(forget.last)), (true, false));
    await press(tester, LogicalKeyboardKey.arrowRight);
    expect(on(forget.last), true);
    await press(tester, LogicalKeyboardKey.select);
    expect((question.evaluate().length, on(find.text('Cancel'))), (1, true));
    await press(tester, LogicalKeyboardKey.select);
    expect((question.evaluate().length, logins.places.length, on(forget.last)), (0, 2, true));
    await press(tester, LogicalKeyboardKey.select);
    await tester.binding.handlePopRoute(); // Back is no
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect((question.evaluate().length, logins.places.length, find.text('Press Back again to leave').evaluate().length), (0, 2, 0));
    await press(tester, LogicalKeyboardKey.select);
    await press(tester, LogicalKeyboardKey.arrowDown);
    await press(tester, LogicalKeyboardKey.select);
    await tester.pump(const Duration(milliseconds: 300));
    expect(logins.places.single.host, '192.168.1.20');
    expect(on(find.text('Everything')), true);
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('another user: Back returns to the users, then to the servers, then leaves', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/']});
    final logins = Logins(await SharedPreferences.getInstance()), known = find.text('Everything'), fields = find.byType(EditableText);
    bool on(Finder what) => Focus.of(tester.element(what)).hasFocus;
    Future<void> back() async {
      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    await tester.pumpWidget(MaterialApp(
        theme: Look.theme(),
        home: ConnectPage(logins, onConnected: (_) {}, find: (take, {required stop, known = const []}) async => take(Uri.parse('http://192.168.1.30:8099/')))));
    await tester.pump();
    for (var again = 0; again < 2; again++) {
      await tester.pump(const Duration(milliseconds: 300));
      expect((on(known), fields.evaluate().length), (true, 0));
      // and it shows (once a key was pressed: before, there may be no remote)
      final ink = tester.allRenderObjects.where((o) => '${o.runtimeType}' == '_RenderInkFeatures');
      final color = Theme.of(tester.element(known)).focusColor;
      final drawn = (paints..something((call, what) => call == #drawRect && (what[1] as Paint).color.toARGB32() == color.toARGB32())) as Matcher;
      if (again > 0) expect(ink.any((o) => drawn.matches(o, {})), true, reason: 'highlight, $again');
      await press(tester, LogicalKeyboardKey.arrowUp);
      expect(on(find.text('Change')), true);
      await press(tester, LogicalKeyboardKey.arrowDown, 2);
      await press(tester, LogicalKeyboardKey.select);
      expect((fields.evaluate().length, on(fields.first)), (2, true));
      await press(tester, LogicalKeyboardKey.arrowUp);
      expect(on(find.text('Change')), true);
      await back();
      expect(on(known), true);
      await back();
      expect((on(find.text('192.168.1.20')), find.text('192.168.1.30').evaluate().length), (true, 1));
      await press(tester, LogicalKeyboardKey.arrowDown, 2);
      expect(on(find.text('Add a server')), true);
      await press(tester, LogicalKeyboardKey.arrowUp, 2);
      expect(find.text('Press Back again to leave'), findsNothing);
      if (again == 0) await press(tester, LogicalKeyboardKey.select);
    }
    await tester.binding.handlePopRoute(); // there, it leaves
    await tester.pump();
    expect(find.text('Press Back again to leave'), findsOneWidget);
    await tester.pump(const Duration(seconds: 5));
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('the first screen: nothing to press is at the border, which some televisions cut', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(Logins(await SharedPreferences.getInstance()), onConnected: (_) {}, find: (found, {required stop, known = const []}) async => found(Uri.parse('http://192.168.1.20:8099/')))));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final connect = tester.getRect(find.byType(FilledButton));
    expect(Focus.of(tester.element(find.text('Connect'))).hasFocus, true);
    expect(connect.bottom, lessThanOrEqualTo(540 * .95));
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('the first screen: Back asks before it leaves', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(Logins(await SharedPreferences.getInstance()), onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pumpAndSettle();
    bool mayLeave() => tester.widget<PopScope<Object?>>(find.byWidgetPredicate((w) => w is PopScope)).canPop;
    final question = find.text('Press Back again to leave');
    expect((mayLeave(), question.evaluate().length), (false, 0));
    await tester.binding.handlePopRoute();
    await tester.pump();
    expect((mayLeave(), question.evaluate().length), (true, 1));
    await press(tester, LogicalKeyboardKey.arrowDown); // staying after all
    expect((mayLeave(), question.evaluate().length), (false, 0));
    await tester.binding.handlePopRoute();
    await tester.pump();
    expect((mayLeave(), question.evaluate().length), (true, 1));
    await tester.pump(const Duration(seconds: 5)); // too late: asked again
    expect((mayLeave(), question.evaluate().length), (false, 0));
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('the first screen: the arrows go through the pages, OK writes', (tester) async {
    screen(tester);
    SharedPreferences.setMockInitialValues({});
    final logins = Logins(await SharedPreferences.getInstance());
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pumpAndSettle();
    bool writing() => tester.testTextInput.hasAnyClients && tester.testTextInput.isVisible;
    bool on(String text) => Focus.of(tester.element(find.text(text))).hasFocus;
    EditableText field(int i) => tester.widgetList<EditableText>(find.byType(EditableText)).elementAt(i);
    expect((field(0).focusNode.hasFocus, writing()), (true, false));
    await press(tester, LogicalKeyboardKey.select);
    expect(writing(), true);
    await tester.enterText(find.byType(EditableText), 'a b');
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect((writing(), on('Next')), (false, true));
    await press(tester, LogicalKeyboardKey.select);
    expect((find.textContaining('Type an address').evaluate().length, on('Next')), (1, true)); // the remote is still somewhere
    await press(tester, LogicalKeyboardKey.arrowUp);
    expect(field(0).focusNode.hasFocus, true);

    await tester.pumpWidget(MaterialApp(
        theme: Look.theme(),
        home: ConnectPage(logins, key: const Key('several'), onConnected: (_) {}, find: (found, {required stop, known = const []}) async {
          for (var i = 2; i < 6; i++) {
            found(Uri.parse('http://192.168.1.${i}0:8099/'));
          }
        })));
    await tester.pump();
    await tester.pump();
    expect(on('192.168.1.20'), true);
    await press(tester, LogicalKeyboardKey.arrowDown, 3);
    expect(on('192.168.1.50'), true); // out of sight before
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect(on('Add a server'), true);
    await press(tester, LogicalKeyboardKey.arrowUp);
    expect(on('192.168.1.50'), true);
    await press(tester, LogicalKeyboardKey.select);
    expect((find.text('192.168.1.50').evaluate().length, on('Connect')), (1, true));

    await press(tester, LogicalKeyboardKey.arrowUp, 2); // from "Connect"
    expect(field(0).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.select);
    expect(writing(), true);
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect((writing(), field(1).focusNode.hasFocus), (false, true));
    await press(tester, LogicalKeyboardKey.arrowRight); // the button beside it shows the password
    await press(tester, LogicalKeyboardKey.select);
    expect(field(1).obscureText, false);
    await press(tester, LogicalKeyboardKey.arrowLeft);
    expect(field(1).focusNode.hasFocus, true);
    await press(tester, LogicalKeyboardKey.arrowDown); // not through the button
    expect(on('Connect'), true);
    await press(tester, LogicalKeyboardKey.arrowUp, 3);
    expect(on('Change'), true);
    await press(tester, LogicalKeyboardKey.arrowDown);
    expect(field(0).focusNode.hasFocus, true);
    await end(tester);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

}
