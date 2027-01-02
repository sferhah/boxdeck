import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/logins.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/connect_page.dart';
import 'package:boxdeck_app/ui/lists.dart';
import 'package:boxdeck_app/ui/theme.dart';
import 'package:boxdeck_app/ui/watch_page.dart';
import 'package:boxdeck_app/ui/window.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app_test.dart' show FakeEngine;
import 'tv_test.dart' show Asked;

/// The screens on a small phone: a widget that doesn't fit fails the test by itself.
void main() {
  Future<WatchController> show(WidgetTester tester, Size size, {Map<String, String> players = const {}}) async {
    SharedPreferences.setMockInitialValues({});
    tester.view
      ..physicalSize = size * 3
      ..devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    final watch = WatchController(BoxDeckApi(Uri.parse('http://192.168.1.20:8099/')), FakeEngine(), await SharedPreferences.getInstance(), player: 'fvp', players: players, make: (_) => FakeEngine());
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
    watch.leave(); // it would ask for the list again, and again
    await tester.pump(watch.unanswered);
  }, variant: android);

  testWidgets('the star beside the channel: a favourite, marked in the list', (tester) async {
    final watch = await show(tester, const Size(360, 640));
    await tester.tap(find.byIcon(Icons.star_border_rounded));
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: WatchPage(watch, Place(watch.api.base, ''), onSwitch: () {})));
    await tester.pump();
    expect((watch.isFavourite(watch.current), watch.lists.first.title), (true, 'My favourites'));
    expect(find.byType(FavouriteMark), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    watch.leave();
    await tester.pump(watch.unanswered);
  }, variant: android);

  testWidgets('the players, under the qualities: a tap changes it', (tester) async {
    final watch = await show(tester, const Size(320, 568), players: const {'fvp': 'fvp', 'media_kit': 'media_kit', 'vlc': 'VLC', 'exoplayer': 'ExoPlayer'});
    final quality = tester.getTopLeft(find.text('Original')), player = tester.getTopLeft(find.text('fvp'));
    expect(player.dx, closeTo(quality.dx, 5)); // each is made as small as it needs to be
    expect(player.dy, greaterThan(quality.dy));
    await tester.tap(find.text('ExoPlayer'));
    await tester.pump(const Duration(seconds: 1));
    expect(watch.player, 'exoplayer');
    await tester.pumpWidget(const SizedBox());
    watch.leave();
    await tester.pump(watch.unanswered);
  }, variant: android);

  testWidgets('a recording or a song: its bar and buttons fit, upright and in full screen', (tester) async {
    for (final size in const [Size(360, 640), Size(640, 360)]) {
      final watch = await show(tester, size);
      watch
        ..phase = Phase.playing
        ..length = 3725000
        ..canSeek = true
        ..seek(3600000);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      await tester.tap(find.byIcon(Icons.forward_10_rounded));
      await tester.pump(const Duration(milliseconds: 300));
      expect((watch.at.value, find.text('1:00:10').evaluate().length), (3610000, 1));
      await tester.tap(find.byIcon(Icons.pause_rounded));
      await tester.pump(const Duration(milliseconds: 300));
      expect(watch.phase, Phase.paused);
      await tester.pumpWidget(const SizedBox());
      watch.leave();
      await tester.pump(const Duration(seconds: 6));
    }
  }, variant: android);

  testWidgets('Privacy, under the lists: the browser, or the address where there is none', (tester) async {
    final watch = await show(tester, const Size(360, 640)), before = AppWindow.browse, asked = <String>[];
    addTearDown(() => AppWindow.browse = before);
    var browser = true;
    AppWindow.browse = (page) async {
      asked.add(page);
      return browser;
    };
    await tester.tap(find.text('News'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    final address = find.text('github.com/sferhah/boxdeck/blob/main/PRIVACY.md');
    await tester.tap(find.text('Privacy'));
    await tester.pump();
    expect((asked.join(), address.evaluate().length), ('https://github.com/sferhah/boxdeck/blob/main/PRIVACY.md', 0));
    browser = false;
    await tester.tap(find.text('Privacy'));
    await tester.pump();
    expect((asked.length, address.evaluate().length), (2, 1));
    await tester.pumpWidget(const SizedBox());
    watch.leave();
    await tester.pump(watch.unanswered);
  }, variant: android);

  testWidgets('the search was used: the keyboard doesn\'t come back when the lists go', (tester) async {
    final watch = await show(tester, const Size(360, 780));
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
    watch.leave(); // it would ask for the list again, and again
    await tester.pump(watch.unanswered);
  }, variant: android);

  testWidgets('no channel yet: a spinner while they load, the sentence only after', (tester) async {
    final watch = await show(tester, const Size(360, 780)), none = find.text('No channel of this list can be received');
    final spinner = find.descendant(of: find.byType(ChannelsPanel), matching: find.byType(CircularProgressIndicator));
    watch
      ..lists = []
      ..entries = []
      ..loadingList = true
      ..search('');
    await tester.pump();
    expect((spinner.evaluate().length, none.evaluate().length), (1, 0));
    watch
      ..loadingList = false
      ..search('');
    await tester.pump();
    expect((spinner.evaluate().length, none.evaluate().length), (0, 1));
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
    await tester.pumpWidget(MaterialApp(theme: Look.theme(), home: ConnectPage(logins, onConnected: (_) {}, find: (_, {required stop, known = const []}) async {})));
    await tester.pumpAndSettle();
    expect(find.text('Next'), findsOneWidget);
  }, variant: android);

  Future<void> first(WidgetTester tester, Logins logins, {bool found = false}) async {
    tester.view
      ..physicalSize = const Size(360, 780) * 3
      ..devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(MaterialApp(
        theme: Look.theme(),
        home: ConnectPage(logins, onConnected: (_) {}, find: (take, {required stop, known = const []}) async => found ? take(Uri.parse('http://192.168.1.30:8099/')) : null)));
    await tester.pump();
  }

  Future<void> settle(WidgetTester tester) async {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
  }

  const everywhere = TargetPlatformVariant({TargetPlatform.android, TargetPlatform.windows});
  final leave = find.text('Press Back again to leave');

  testWidgets('the first screen: Back asks before it leaves', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await first(tester, Logins(await SharedPreferences.getInstance()));
    bool mayLeave() => tester.widget<PopScope<Object?>>(find.byWidgetPredicate((w) => w is PopScope)).canPop;
    expect((mayLeave(), leave.evaluate().length), (false, 0));
    await tester.binding.handlePopRoute();
    await tester.pump();
    expect((mayLeave(), leave.evaluate().length), (true, 1));
    await tester.pump(const Duration(seconds: 5)); // too late: asked again
    expect((mayLeave(), leave.evaluate().length), (false, 0));
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('watching: Back asks before it leaves, once nothing is left to close', (tester) async {
    await show(tester, const Size(360, 780));
    bool mayLeave() => tester.widget<PopScope<Object?>>(find.byWidgetPredicate((w) => w is PopScope)).canPop;
    Future<void> back() async {
      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
    }

    await tester.tap(find.text('News'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    await back(); // the lists go
    expect((find.byType(ListsPanel).evaluate().length, mayLeave(), leave.evaluate().length), (0, false, 0));
    await back();
    expect((mayLeave(), leave.evaluate().length), (true, 1));
    await tester.tap(find.text('News')); // staying: the lists again
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect((mayLeave(), leave.evaluate().length), (false, 0));
    await back();
    await tester.pump(const Duration(seconds: 5));
    expect((find.byType(ListsPanel).evaluate().length, mayLeave(), leave.evaluate().length), (0, false, 0));
    await back();
    await tester.pump(const Duration(seconds: 5)); // too late: asked again
    expect((mayLeave(), leave.evaluate().length), (false, 0));
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('another user: without the keyboard; Back returns to the users, then to the servers', (tester) async {
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/']});
    await first(tester, Logins(await SharedPreferences.getInstance()), found: true);
    final fields = find.byType(EditableText);
    for (var again = 0; again < 2; again++) {
      expect((find.text('Everything').evaluate().length, fields.evaluate().length), (1, 0));
      await tester.tap(find.text('Add a user'));
      await settle(tester);
      expect((find.text('192.168.1.20').evaluate().length, fields.evaluate().length, tester.testTextInput.isVisible), (1, 2, false));
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect(find.text('Add a user'), findsOneWidget);
      await tester.binding.handlePopRoute();
      await settle(tester);
      expect((find.text('192.168.1.30').evaluate().length, find.text('Add a server').evaluate().length, leave.evaluate().length), (1, 1, 0));
      await tester.tap(find.text('192.168.1.20'));
      await settle(tester);
    }
    await tester.pumpWidget(const SizedBox());
  }, variant: android);

  testWidgets('forgetting someone asks first', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    SharedPreferences.setMockInitialValues({'places': ['http://192.168.1.20:8099/', 'http://192.168.1.20:8099/ kids']});
    final logins = Logins(await SharedPreferences.getInstance()), question = find.text('Log out and forget kids?');
    await first(tester, logins);
    Future<void> tap(Finder what) async {
      await tester.tap(what);
      await settle(tester);
    }

    await tap(find.byIcon(Icons.close_rounded).last);
    expect((question.evaluate().length, Focus.of(tester.element(find.text('Cancel'))).hasFocus), (1, true));
    await tap(find.text('Cancel'));
    expect((question.evaluate().length, logins.places.length), (0, 2));
    await tap(find.byIcon(Icons.close_rounded).last);
    await tap(find.text('Log out and forget'));
    expect(logins.places.single.host, '192.168.1.20');
    await tester.pumpWidget(const SizedBox());
  }, variant: everywhere);

  testWidgets('the keyboard\'s OK goes to the next field, the password\'s connects; an empty field looks empty', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final logins = Asked(await SharedPreferences.getInstance());
    await first(tester, logins);
    await settle(tester);
    bool on(int i) => tester.widget<EditableText>(find.byType(EditableText).at(i)).focusNode.hasFocus;
    Future<void> write(int i, String text, TextInputAction ok) async {
      await tester.enterText(find.byType(EditableText).at(i), text);
      expect(tester.widget<EditableText>(find.byType(EditableText).at(i)).textInputAction ?? TextInputAction.done, ok);
      await tester.testTextInput.receiveAction(ok);
      await settle(tester);
    }

    await write(0, 'a b', TextInputAction.next);
    expect((on(0), tester.testTextInput.isVisible, logins.did), (true, true, '')); // to correct it
    await write(0, '192.168.1.20', TextInputAction.next);
    for (final (name, hint) in [('User', 'Empty: everything'), ('Password', 'If the server asks for one')]) {
      expect(tester.getBottomLeft(find.text(name)).dy, lessThan(tester.getTopLeft(find.text(hint)).dy));
    }
    expect((on(0), tester.testTextInput.isVisible, logins.did), (true, true, 'session '));
    await write(0, 'kids', TextInputAction.next);
    expect((on(1), tester.testTextInput.isVisible, logins.did), (true, true, 'session '));
    await write(1, 'right', TextInputAction.done);
    expect(logins.did, 'session login kids ');
    await tester.pumpWidget(const SizedBox());
  }, variant: everywhere);
}
