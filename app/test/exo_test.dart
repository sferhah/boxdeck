import 'package:boxdeck_app/players/engine.dart';
import 'package:boxdeck_app/players/exo_engine.dart';
import 'package:boxdeck_app/players/vlc_engine.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

/// ExoPlayer's half in Dart, with an Android that only notes what it is asked.
void main() {
  final messenger = TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  const channel = MethodChannel('boxdeck/exo');
  late List<MethodCall> asked;
  late ExoEngine engine;
  late int ends;

  setUp(() {
    asked = [];
    ends = 0;
    messenger.setMockMethodCallHandler(channel, (call) async {
      asked.add(call);
      return call.method == 'open' ? 7 : null;
    });
    engine = ExoEngine()..onEnded = () => ends++;
  });

  Map<Object?, Object?> opened() => asked.lastWhere((c) => c.method == 'open').arguments as Map;

  /// Android says something of the stream opened last, or of that [turn].
  Future<void> told(String what, Object? value, {int? turn}) => messenger.handlePlatformMessage(
      'boxdeck/exo', const StandardMethodCodec().encodeMethodCall(MethodCall(what, [opened()['id'], turn ?? opened()['turn'], value])), (_) {});

  test('where it is, its picture and its speed are what Android says', () async {
    await engine.open('http://127.0.0.1/a', from: 2000);
    expect((opened()['url'], opened()['from'], opened()['fresh']), ('http://127.0.0.1/a', 2000, false));
    await told('at', [2500, 3000, 60000, 12, 25.0]);
    await told('size', [1024.0, 576.0]);
    expect((engine.position, engine.ahead, engine.length, engine.pictures, engine.rate), (2500, 3000, 60000, 12, 25.0));
    expect(engine.picture.value, const Size(1024, 576));
    await engine.stop();
    expect((engine.position, engine.pictures, engine.picture.value), (0, null, null));
  });

  test('what is told of the stream before is late, and ignored', () async {
    await engine.open('http://127.0.0.1/a');
    final before = opened()['turn']! as int;
    await engine.open('http://127.0.0.1/b');
    await told('at', [9000, 0, 0, null, 0.0], turn: before);
    await told('end', null, turn: before);
    expect((engine.position, ends), (0, 0));
    await told('end', null);
    await told('end', null);
    expect(ends, 1);
  });

  test('all read: the end of a live channel, and not of a recording', () async {
    engine.hasEnd = () => true;
    await engine.open('http://127.0.0.1/a');
    await told('read', null);
    expect(ends, 0);
    engine.hasEnd = () => false;
    await told('read', null);
    expect(ends, 1);
  });

  test('a stuck chip: a new player, and the processor for that kind of picture from then on', () async {
    await engine.open('http://127.0.0.1/a');
    expect(engine.leaveChip(), false); // no picture yet
    await told('kind', 'video/avc');
    expect(engine.leaveChip(), true);
    await engine.open('http://127.0.0.1/a');
    expect(opened()['processor'], ['video/avc']);
    expect(opened()['fresh'], true);
    await told('kind', 'video/avc');
    expect(engine.leaveChip(), false);
    await engine.open('http://127.0.0.1/b');
    expect(opened()['processor'], ['video/avc']);
    expect(opened()['fresh'], false);
  });

  testWidgets('a decoder on the processor: its pictures come by another texture, and the next stream keeps it', (tester) async {
    int shown() => tester.widget<Texture>(find.byType(Texture)).textureId;
    await engine.open('http://127.0.0.1/a');
    await told('size', [720.0, 576.0]);
    await tester.pumpWidget(Directionality(textDirection: TextDirection.ltr, child: engine.view()));
    expect(shown(), 7);
    await told('texture', 8);
    await tester.pump();
    expect(shown(), 8);
  });

  test('VLC has a channel of its own, and is on Android and Apple TV only', () async {
    final vlc = VlcEngine();
    final said = <String>[];
    messenger.setMockMethodCallHandler(const MethodChannel('boxdeck/vlc'), (call) async {
      said.add(call.method);
      return null;
    });
    await vlc.open('http://127.0.0.1/a');
    expect(said, ['stop', 'open']);
    expect(asked, isEmpty);
    for (final system in TargetPlatform.values) {
      debugDefaultTargetPlatformOverride = system;
      expect(PlayerEngine.names.containsKey('vlc'), system == TargetPlatform.android);
    }
    debugDefaultTargetPlatformOverride = null;
  });

  test('the players of Apple TV, which Flutter takes for an iPhone', () {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    PlayerEngine.appleTv = true;
    final there = [...PlayerEngine.names.keys];
    PlayerEngine.appleTv = false;
    final phone = [...PlayerEngine.names.keys];
    debugDefaultTargetPlatformOverride = null;
    expect((there, phone).toString(), '([fvp, media_kit, avplayer, vlc], [fvp, media_kit])');
    expect((PlayerEngine.create('avplayer').inPieces, PlayerEngine.create('vlc').inPieces), (true, false));
  });

  testWidgets('a picture with rubbish at its sides: only the picture is shown', (tester) async {
    await engine.open('http://127.0.0.1/a');
    await told('part', [0.5, 0.75]);
    await told('size', [1920.0, 1080.0]);
    await tester.pumpWidget(Directionality(textDirection: TextDirection.ltr, child: Center(child: SizedBox(width: 320, height: 180, child: engine.view()))));
    expect(tester.getSize(find.byType(ClipRect)), const Size(320, 180));
    expect(tester.getRect(find.byType(Texture)).size, const Size(640, 240));
    expect(tester.getTopLeft(find.byType(Texture)), tester.getTopLeft(find.byType(ClipRect)));
    await told('part', null);
    await tester.pump();
    expect(find.byType(ClipRect), findsNothing);
  });

  test('it is the one Android starts with, and no other system has it', () {
    for (final system in TargetPlatform.values) {
      debugDefaultTargetPlatformOverride = system;
      final android = system == TargetPlatform.android;
      expect((PlayerEngine.names.keys.first, PlayerEngine.names.containsKey('exoplayer')), (android ? 'exoplayer' : 'fvp', android));
    }
    debugDefaultTargetPlatformOverride = null;
  });

  test('closed, it hears nothing more', () async {
    await engine.open('http://127.0.0.1/a');
    await engine.dispose();
    await told('end', null);
    expect((asked.last.method, ends), ('close', 0));
  });
}
