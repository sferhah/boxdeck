// On its own: testWidgets replaces the network of its whole file.
import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/players/engine.dart';
import 'package:boxdeck_app/ui/lists.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _NoEngine extends PlayerEngine {
  @override
  int get position => 0;
  @override
  set volume(double value) {}
  @override
  Future<void> open(String url, {int from = 0}) async {}
  @override
  Future<void> stop() async {}
  @override
  Widget view() => const SizedBox();
  @override
  Future<void> dispose() async {}
}

/// Only notes what is asked to play.
class _Watch extends WatchController {
  _Watch(super.api, super.engine, super.settings);
  final played = <String>[];

  @override
  void play(Channel channel) {
    played.add(channel.name);
    current = channel;
    phase = Phase.tuning;
    notifyListeners();
  }
}

void main() {
  late _Watch watch;
  var full = 0;

  Future<void> show(WidgetTester tester) => tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: ListenableBuilder(listenable: watch, builder: (_, _) => ChannelsPanel(watch, FocusNode(), onFull: () => full++)),
        ),
      ));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    full = 0;
    watch = _Watch(BoxDeckApi(Uri.parse('http://127.0.0.1:1/')), _NoEngine(), await SharedPreferences.getInstance())
      ..list = 'a.tv'
      ..entries = [
        for (final (i, name) in ['One', 'Two'].indexed) Channel({'ref': '1:0:1:$i:2:3:4:0:0:0:', 'name': name, 'available': true}),
      ];
  });

  testWidgets('a second click on a channel is full screen, without starting it again', (tester) async {
    await show(tester);
    await tester.tap(find.text('One'));
    await tester.pump();
    expect(watch.played, ['One']);
    expect(full, 0);
    await tester.tap(find.text('One'));
    await tester.pump();
    expect(full, 1);
    await tester.tap(find.text('Two'));
    await tester.pump();
    expect(full, 1);
    expect(watch.played, ['One', 'Two']);
    watch.phase = Phase.failed;
    await tester.tap(find.text('Two')); // it failed: tried again
    await tester.pump();
    expect(full, 1);
    expect(watch.played, ['One', 'Two', 'Two']);
  });

  testWidgets('the search is still written after full screen', (tester) async {
    await show(tester);
    await tester.enterText(find.byType(TextField), 'tw');
    await tester.pump();
    await tester.pumpWidget(const SizedBox()); // full screen: no lists
    await show(tester);
    await tester.pump();
    expect(find.text('tw'), findsOneWidget);
    expect(find.text('One'), findsNothing);
  });
}