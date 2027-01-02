import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' show PlatformDispatcher;

import 'package:boxdeck_app/api.dart';
import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/players/engine.dart';
import 'package:boxdeck_app/relay.dart';
import 'package:boxdeck_app/watch.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'mpegts.dart' as ts;

const master = '''
#EXTM3U
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="fr",URI="sub.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="fr",URI="audio.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=8000000,RESOLUTION=1920x1080,AUDIO="a",SUBTITLES="s"
big.m3u8
#EXT-X-STREAM-INF:AVERAGE-BANDWIDTH=9,BANDWIDTH=3000000,RESOLUTION=1280x720,AUDIO="a",SUBTITLES="s"
mid.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=600000,RESOLUTION=640x360,AUDIO="a",SUBTITLES="s"
low.m3u8
''';

/// A server with two channels; [stream] says what /stream does.
class Server {
  late HttpServer server;
  late Future<void> Function(HttpRequest) stream;
  int streams = 0;

  /// What /api/session says.
  Map<String, Object?> session = {'logged_in': false, 'login_needed': false, 'api_version': 2, 'capabilities': ['epg', 'log', 'logos', 'transcoding']};
  List<Map<String, Object?>> qualities = [{'id': 'hd', 'label': 'HD 720p'}];
  final asked = <String>[];
  bool empty = false; // no list at all
  bool broken = false; // an error instead of the channels
  String two = 'Two'; // the second channel's name
  Uri get base => Uri.parse('http://127.0.0.1:${server.port}/');

  Future<void> start() async {
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((r) async {
      asked.add(r.uri.path);
      if (broken && r.uri.path == '/api/watch/channels') {
        r.response.statusCode = 500;
        await r.response.close();
        return;
      }
      final json = switch (r.uri.path) {
        '/api/session' => session,
        '/api/watch/qualities' => {'qualities': qualities, 'original': true},
        '/api/watch/lists' => {'lists': [if (!empty) {'id': 'a.tv', 'name': '★★|| News ||★★', 'channels': 2, 'icon': 'satellite'}]},
        '/api/watch/channels' => {
            'items': [
              {'type': 'section', 'name': '-- Empty --'},
              {'type': 'section', 'name': '-- All --'},
              {'type': 'channel', 'ref': '1:0:19:1:2:3:4:0:0:0:', 'name': 'One', 'available': true, 'number': 1, 'stream': 'stream?ref=one', 'kind': 'ts', 'qualities': ['raw', 'hd']},
              {'type': 'channel', 'ref': '1:0:1:2:2:3:4:0:0:0:', 'name': two, 'available': true, 'number': 2, 'stream': 'stream?ref=two', 'kind': 'ts', 'qualities': ['raw', 'hd']},
              {'type': 'channel', 'ref': '1:0:1:3:2:3:4:0:0:0:', 'name': 'Gone', 'available': false},
            ]
          },
        '/api/watch/epg' => {'now': null, 'next': null},
        _ => null,
      };
      if (json != null) {
        r.response.write(jsonEncode(json));
        await r.response.close();
        return;
      }
      streams++;
      await stream(r);
    });
  }
}

/// Reads the stream as a player would: it "plays" while bytes come, and asks once more when refused.
class FakeEngine extends PlayerEngine {
  int opened = 0;

  /// How many of the next openings receive everything and never start.
  int stuck = 0;
  bool _stuck = false;

  /// The sound goes on without the pictures, unless the processor makes them ([always]: even then).
  bool frozen = false, always = false, processor = false;

  /// It says that it can't show pictures here.
  @override
  bool blind = false;

  /// This many pictures a second come from the chip, of the [rate] the stream says; the processor makes 25.
  double? few;
  final _since = Stopwatch()..start();
  @override
  double rate = 0;
  HttpClient? _client;
  int _position = 0;

  /// Of what has an end; what it was asked: "from 0", "seek 5000", "held true".
  @override
  int length = 0;
  final did = <String>[];

  @override
  Future<void> seek(int ms) async {
    did.add('seek $ms');
    _position = ms;
  }

  @override
  set held(bool on) => did.add('held $on');

  @override
  Future<void> open(String url, {int from = 0}) async {
    opened++;
    did.add('from $from');
    _position = from;
    _stuck = stuck > 0;
    if (_stuck) stuck--;
    final client = _client = HttpClient();
    unawaited(() async {
      try {
        var r = await (await client.getUrl(Uri.parse(url))).close();
        if (r.statusCode >= 400) r = await (await client.getUrl(Uri.parse(url))).close();
        if (r.statusCode < 300) await r.forEach((b) => _position += b.length);
      } on Object {
        // cut
      }
      if (_client == client) onEnded?.call();
    }());
  }

  @override
  Future<void> stop() async {
    final c = _client;
    _client = null;
    _position = 0;
    c?.close(force: true);
  }

  @override
  int get position => _stuck ? (_position > 0 ? 27 : 0) : _position;
  @override
  int? get pictures {
    if (few case final few?) return (_since.elapsedMilliseconds * (processor ? 25 : few) / 1000).floor();
    return frozen && (always || !processor) ? 20 : _position;
  }

  @override
  bool leaveChip() => !processor && (processor = true);
  @override
  int get ahead => _stuck ? _position : 0;
  @override
  set volume(double value) {}
  @override
  Widget view() => const SizedBox(key: Key('picture'));
  @override
  Future<void> dispose() => stop();
}

/// A player that takes a live stream in pieces only, and shows [pictures] of it.
class PiecesEngine extends FakeEngine {
  PiecesEngine(this.pictures);
  @override
  final int pictures;
  @override
  bool get inPieces => true;

  @override
  Future<void> open(String url, {int from = 0}) async {
    opened++;
    final client = _client = HttpClient();
    final r = await (await client.getUrl(Uri.parse(url))).close();
    await r.drain<void>();
    _position = 1;
  }
}

Future<void> until(bool Function() ok, {int seconds = 10}) async {
  final t = Stopwatch()..start();
  while (!ok()) {
    if (t.elapsed.inSeconds >= seconds) fail('it did not happen in $seconds s');
    await Future<void>.delayed(const Duration(milliseconds: 20));
  }
}

void main() {
  group('addresses', () {
    test('as people type them', () {
      expect('${parseAddress(' 192.168.1.20 ')}', 'http://192.168.1.20:8099/');
      expect('${parseAddress('box.local:80')}', 'http://box.local/');
      expect('${parseAddress('https://tv.example/watch#x')}', 'https://tv.example:8443/');
      expect('${parseAddress('https://tv.example:443')}', 'https://tv.example/');
      expect('${parseAddress('tv.example')}', 'https://tv.example:8443/');
      expect('${parseAddress('8.8.8.8:443')}', 'https://8.8.8.8/');
      expect('${parseAddress('box')} ${parseAddress('172.20.0.2')} ${parseAddress('172.32.0.2')}', 'http://box:8099/ http://172.20.0.2:8099/ https://172.32.0.2:8443/');
      expect('${parseAddress('[fd00::1]')}', 'http://[fd00::1]:8099/');
      expect('${otherAddress(parseAddress('tv.example')!)}', 'https://tv.example/');
      for (final only in ['tv.example:443', 'tv.example:9000', 'tv.example:8443/a', 'http://tv.example', '192.168.1.20', 'https://192.168.1.20']) {
        expect(otherAddress(parseAddress(only)!), null, reason: only);
      }
      for (final typed in ['tv.example/a/b', 'https://tv.example/a/b/', 'https://tv.example:443/a/b/watch?x=1#y']) {
        expect('${parseAddress(typed)}', 'https://tv.example/a/b/', reason: typed);
      }
      expect('${parseAddress('box/a')} ${parseAddress('box:8099/a')} ${parseAddress('box/watch/')}', 'http://box/a/ http://box:8099/a/ http://box:8099/');
      for (final bad in ['', 'a b', 'ftp://x', 'http://', 'http://me:pw@x', 'zoé', 'https://zoé.example']) {
        expect(parseAddress(bad), null, reason: bad);
      }
    });
  });

  group('names', () {
    test('without their decoration', () {
      expect(tidy('★★★★★★★|| Quran  Abdul Basit ||★★★★★★★'), 'Quran Abdul Basit');
      expect(tidy('7,0W - Fav Nilesat Mix'), '7,0W - Fav Nilesat Mix');
      expect(tidy('★★'), '★★');
    });
  });

  group('where a channel comes from', () {
    test('is what the server says, whatever its reference looks like', () {
      final c = Channel({'ref': 'iptv:a', 'name': 'x', 'sat': 192, 'icon': 'cable', 'badge': 'Cable', 'qualities': ['raw'], 'stream': 'live/7', 'kind': 'ts'});
      expect((c.icon, c.badge, c.stream, c.kind), ('cable', 'Cable', 'live/7', 'ts'));
      expect(c.qualities, {'raw'});
      final less = Channel({'ref': 'iptv:a', 'name': 'x', 'sat': 192});
      expect((less.icon, less.badge, less.logo, less.kind, less.qualities.length), ('', null, null, null, 0));
      expect(ChannelList({'id': 'a', 'channels': 2, 'iptv': 2}).icon, '');
    });
  });

  group('playlists', () {
    test('one quality, its sound, no subtitles', () {
      final out = oneQuality(master);
      expect(out, contains('mid.m3u8'));
      expect(out, contains('audio.m3u8'));
      for (final no in ['big.m3u8', 'low.m3u8', 'SUBTITLES', 'sub.m3u8']) {
        expect(out, isNot(contains(no)));
      }
    });
    test('without sizes, by the bit rate; all too big, the smallest', () {
      String list(List<int> rates) => '#EXTM3U\n${[for (final r in rates) '#EXT-X-STREAM-INF:BANDWIDTH=$r\n$r.m3u8'].join('\n')}\n';
      expect(oneQuality(list([600000, 3300000, 9000000])), contains('3300000.m3u8'));
      expect(oneQuality(list([9000000, 6000000])), contains('6000000.m3u8'));
    });
    test('a list of pieces is left alone', () {
      const pieces = '#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\na.ts\n';
      expect(oneQuality(pieces), pieces);
    });
  });

  group('watching', () {
    late Server box;
    late FakeEngine engine;
    late WatchController watch;

    Future<void> send(HttpRequest r, {int? packets}) async {
      r.response.bufferOutput = false;
      for (var i = 0; packets == null || i < packets; i++) {
        r.response.add(List.filled(188, 0x47));
        await r.response.flush();
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
    }

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      box = Server();
      await box.start();
      engine = FakeEngine();
      watch = WatchController(BoxDeckApi(box.base), engine, await SharedPreferences.getInstance(), retry: const Duration(milliseconds: 100), stuck: const Duration(milliseconds: 500), frozen: const Duration(seconds: 1), unanswered: const Duration(milliseconds: 200));
    });
    tearDown(() async {
      watch.dispose();
      await box.server.close(force: true);
    });

    Channel channel(String name) => watch.playable.firstWhere((c) => c.name == name);

    test('the lists: no empty section, nothing that is not broadcast, and the search', () async {
      await watch.start();
      expect(watch.lists.single.title, 'News');
      expect(watch.shown.map((e) => e.name), ['-- All --', 'One', 'Two']);
      watch.search('tw');
      expect(watch.shown.map((e) => e.name), ['Two']);
      watch.search('1');
      expect(watch.shown.map((e) => e.name), ['One']);
    });

    test('until the channels are there they are loading, from the start; not once it failed, or there is no list', () async {
      final seen = <(bool, bool)>[];
      void look() => seen.add((watch.loadingList, watch.entries.isNotEmpty));
      watch.addListener(look);
      final started = watch.start();
      look(); // the first picture of the page
      await started;
      expect(seen.first, (true, false));
      expect(seen.last, (false, true));
      expect(seen, isNot(contains((false, false))));

      box.empty = true;
      watch.loadingList = true;
      await watch.connect();
      expect((watch.loadingList, watch.trouble), (false, null));

      await box.server.close(force: true);
      watch.loadingList = true;
      await watch.connect();
      expect((watch.loadingList, watch.trouble != null), (false, true));
    });

    test('channels that did not come are asked for again until they do, then the last one plays', () async {
      box
        ..stream = send
        ..broken = true;
      await watch.settings.setString('channel', '1:0:1:2:2:3:4:0:0:0:');
      int asked() => box.asked.where((p) => p == '/api/watch/channels').length;
      await watch.start();
      expect((watch.loadingList, watch.trouble != null, watch.current), (false, true, null));
      await until(() => asked() >= 3);
      expect(watch.trouble, isNotNull);
      watch.leave(); // in the background it waits
      await Future<void>.delayed(const Duration(milliseconds: 300));
      final before = asked();
      await Future<void>.delayed(const Duration(milliseconds: 500));
      expect(asked(), before);
      watch.comeBack();
      await until(() => asked() >= before + 2);
      box.broken = false;
      await until(() => watch.current?.name == 'Two' && watch.phase == Phase.playing);
      expect((watch.trouble, watch.playable.length), (null, 2));
      final after = asked();
      await Future<void>.delayed(const Duration(milliseconds: 500));
      expect(asked(), after); // no longer
    });

    test('a number: of this list, else of the list that has it', () async {
      box.stream = send;
      await watch.start();
      void type(String number) => number.split('').forEach(watch.type);
      type('02');
      expect((watch.typed, watch.named?.name), ('2', 'Two'));
      await watch.goToNumber();
      expect((watch.typed, watch.current?.name), ('', 'Two'));
      await until(() => watch.phase == Phase.playing);
      final streams = box.streams;
      type('2'); // being watched: not started again
      await watch.goToNumber();
      expect(box.streams, streams);

      ChannelList list(String id, List<int>? numbers) => ChannelList({'id': id, 'numbers': numbers});
      watch
        ..lists = [list('b.tv', [3, 9]), list('c.tv', null), list('a.tv', [1, 2])]
        ..list = 'b.tv'
        ..entries = [Channel({'ref': 'x', 'name': 'Three', 'available': true, 'number': 3}), Channel({'ref': 'y', 'name': 'Four', 'available': false, 'number': 4})];
      box.asked.clear();
      for (final none in ['4', '10', '99999']) {
        type(none);
        await watch.goToNumber();
      }
      expect((watch.list, watch.current?.name, box.asked.contains('/api/watch/channels')), ('b.tv', 'Two', false));
      type('1');
      final going = watch.goToNumber();
      watch.play(watch.playable.first); // chosen meanwhile: it stays
      await going;
      expect((watch.list, watch.current?.name), ('b.tv', 'Three'));
      type('1');
      await watch.goToNumber();
      expect((watch.list, watch.current?.name, watch.settings.getString('list')), ('a.tv', 'One', 'a.tv'));
    });

    test('a number alone plays after a pause; another action forgets it', () async {
      box.stream = send;
      await watch.start();
      watch
        ..type('2')
        ..zap(1);
      expect((watch.typed, watch.current?.name), ('', 'One'));
      watch.type('2'); // the channel before starts meanwhile
      await until(() => watch.current?.name == 'Two');
      expect(watch.typed, '');
    });

    test('what a server can do is asked for', () async {
      box.stream = send;
      await watch.start();
      watch.play(channel('One'));
      await until(() => box.asked.contains('/api/watch/epg'));
      expect(watch.choosesQuality, true);
      await watch.api.watchLog();
      expect(box.asked, contains('/api/watch/log'));
    });

    test('what a server can not do is not asked for', () async {
      box
        ..stream = send
        ..session = {'logged_in': false, 'login_needed': false, 'api_version': 2, 'capabilities': <String>['new']};
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      expect(await watch.api.watchLog(), [contains('none')]);
      expect(box.asked, isNot(anyOf(contains('/api/watch/epg'), contains('/api/watch/log'))));
      final kids = BoxDeckApi(box.base, user: 'kids');
      addTearDown(kids.close);
      await expectLater(kids.loginNeeded(), throwsA(isA<ApiError>().having((e) => e.message, 'message', contains('no users'))));
    });

    test('a newer server that still accepts this app is watched', () async {
      box
        ..stream = send
        ..session = {'logged_in': false, 'login_needed': false, 'api_version': 4, 'api_version_min': 1, 'capabilities': <String>[]};
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
    });

    test('a newer server that wants a newer app: it says so, and asks nothing more', () async {
      box.session = {'logged_in': false, 'login_needed': false, 'api_version': 4, 'api_version_min': 3};
      await watch.start();
      expect(watch.trouble, contains('update the app'));
      expect(box.asked, ['/api/session']);
    });

    for (final (name, version, says) in const [('new', 3, 'update the app'), ('old', 1, 'too old for this app'), ('old to say its version', null, 'too old for this app')]) {
      test('a server too $name for the app: it says so, and asks nothing more', () async {
        box.session = {'logged_in': false, 'login_needed': false, 'api_version': ?version};
        await watch.start();
        expect(watch.trouble, contains(says));
        expect(box.asked, ['/api/session']);
        await expectLater(watch.api.loginNeeded(), throwsA(isA<ApiError>()));
      });
    }

    test('the broadcast as it is can be chosen, and is remembered', () async {
      final asked = <String?>[];
      box.stream = (r) {
        asked.add(r.uri.queryParameters['q']);
        return send(r);
      };
      await watch.start();
      expect(watch.qualities.map((q) => q.id), ['raw', 'hd']);
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      watch.setQuality('raw');
      await until(() => asked.length == 2 && watch.phase == Phase.playing);
      expect(asked, ['hd', 'raw']);
      expect(watch.settings.getString('quality'), 'raw');
    });

    for (final (ids, starts) in const [(['fhd', 'hd', 'low'], 'fhd'), (['hd', 'low'], 'hd'), (<String>[], 'raw')]) {
      test('until somebody chooses, a server with $ids is watched in $starts', () async {
        box.qualities = [for (final id in ids) {'id': id, 'label': id}];
        await watch.start();
        expect((watch.quality, watch.usedQuality), (starts, starts));
        expect(watch.settings.getString('quality'), null);
      });
    }

    test('another player: the channel goes on with it, and it is remembered for everybody', () async {
      box.stream = send;
      final others = <FakeEngine>[];
      final two = WatchController(watch.api, engine, watch.settings, player: 'a', players: const {'a': 'A', 'b': 'B'}, make: (_) => (others..add(FakeEngine())).last);
      addTearDown(two.dispose);
      await two.start();
      two.play(two.playable.first);
      await until(() => two.phase == Phase.playing);
      two.setPlayer('a'); // it is the one
      two.setPlayer('c'); // there is none
      expect((others.length, two.choosesPlayer, watch.choosesPlayer), (0, true, false));
      two.setPlayer('b');
      expect((two.engine, two.player, two.settings.getString('player')), (others.single, 'b', 'b'));
      await until(() => two.phase == Phase.playing);
      expect((others.single.opened, two.current!.name), (1, 'One'));
    });

    test('a channel is opened where the server says, with the qualities it has', () async {
      final asked = <String>[];
      box.stream = (r) async {
        asked.add('${r.uri}');
        if (!r.uri.queryParameters.containsKey('kind')) return send(r);
        r.response.write('{"kind": "hls"}');
        await r.response.close();
      };
      await watch.start();
      Channel at(String stream, String? kind, List<String> qualities) =>
          Channel({'ref': stream, 'name': 'x', 'available': true, 'stream': stream, 'kind': kind, 'qualities': qualities});
      Future<void> play(Channel c) async {
        asked.clear();
        watch.play(c);
        await until(() => watch.phase == Phase.playing);
      }

      await play(at('live/a%2fb%3a', 'ts', []));
      expect(asked, ['/live/a%2Fb%3A']);
      expect(watch.choosesQuality, false);
      await play(at('live?id=1', 'ts', ['raw', 'hd', 'unknown']));
      expect(asked, ['/live?id=1&q=hd']);
      expect(watch.choosesQuality, true);
      await play(at('live?id=2', 'ts', ['raw'])); // not the one chosen for the others
      expect(asked, ['/live?id=2&q=raw']);
      expect((watch.choosesQuality, watch.quality), (false, 'hd'));
      await play(at('web/3', null, []));
      expect(asked, ['/web/3?kind=1', '/web/3.m3u8']);
      await play(channel('One'));
      expect(asked.single, endsWith('&q=hd'));
    });

    test('a refused channel is known for it however its address is written', () async {
      box.stream = (r) async {
        r.response.statusCode = 504;
        r.response.headers.contentType = ContentType('text', 'plain', charset: 'utf-8');
        r.response.write('Pas d’image : chaîne cryptée');
        await r.response.close();
      };
      await watch.start();
      watch.play(Channel({'ref': 'x', 'name': 'x', 'available': true, 'stream': 'stream?ref=%c3%a9%7e', 'kind': 'ts'}));
      await until(() => watch.reason != null);
      expect(watch.reason, 'Pas d’image : chaîne cryptée');
    });

    test('a cut connection comes back by itself', () async {
      box.stream = (r) async {
        await send(r, packets: box.streams == 1 ? 20 : null);
        await r.response.close();
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      await until(() => watch.phase == Phase.reconnecting);
      await until(() => watch.phase == Phase.playing);
      expect(box.streams, 2);
    });

    test('a connection that goes silent is ended, and made again', () async {
      box.stream = (r) async {
        await send(r, packets: box.streams == 1 ? 20 : null);
        await Completer<void>().future; // open, and nothing more
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      await until(() => box.streams == 2 && watch.phase == Phase.playing, seconds: 12);
    }, timeout: const Timeout(Duration(seconds: 25)));

    test('a player that does not start with enough received gets a new connection', () async {
      box.stream = send;
      engine.stuck = 1;
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.reason != null);
      expect(watch.reason, 'The channel arrives, but the player does not start');
      expect(watch.phase, Phase.tuning);
      await until(() => watch.phase == Phase.playing);
      expect((box.streams, watch.reason), (2, null));
    });

    test('its last try is not cut short: a slow device may need the time', () async {
      box.stream = send;
      engine.stuck = 3;
      await watch.start();
      watch.play(channel('One'));
      await until(() => box.streams == 3);
      await Future<void>.delayed(const Duration(seconds: 3));
      expect((box.streams, watch.phase), (3, Phase.tuning));
    });

    test('the picture stops and the sound goes on: started again, and the processor makes the pictures', () async {
      box.stream = send;
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      await Future<void>.delayed(const Duration(milliseconds: 1600)); // all is well: left alone
      expect((engine.opened, engine.processor), (1, false));
      engine.frozen = true;
      await until(() => watch.phase == Phase.reconnecting);
      await until(() => watch.phase == Phase.playing);
      await Future<void>.delayed(const Duration(milliseconds: 1600));
      expect((engine.opened, engine.processor, watch.phase), (2, true, Phase.playing));
    });
    test('a few pictures still come while the sound goes on: stuck all the same', () async {
      box.stream = send;
      engine
        ..rate = 25
        ..few = 4;
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.reconnecting);
      await until(() => watch.phase == Phase.playing);
      await Future<void>.delayed(const Duration(seconds: 3));
      expect((engine.opened, engine.processor, watch.phase), (2, true, Phase.playing));
    });
    for (final (what, rate, few) in [('half the pictures of an interlaced channel', 50.0, 25.0), ('a slow channel', 5.0, 4.0), ('few pictures, of a rate not known', 0.0, 4.0), ('a rate that is none', 90000.0, 26.0)]) {
      test('$what: left alone', () async {
        box.stream = send;
        engine
          ..rate = rate
          ..few = few;
        await watch.start();
        watch.play(channel('One'));
        await until(() => watch.phase == Phase.playing);
        await Future<void>.delayed(const Duration(milliseconds: 3500));
        expect((engine.opened, engine.processor, watch.phase), (1, false, Phase.playing));
      });
    }
    test('a picture that stays stuck even then is left as it is: the sound is worth keeping', () async {
      box.stream = send;
      engine.frozen = engine.always = true;
      await watch.start();
      watch.play(channel('One'));
      await until(() => engine.opened == 2 && watch.phase == Phase.playing);
      await Future<void>.delayed(const Duration(seconds: 2));
      expect((engine.opened, watch.phase), (2, Phase.playing));
    });

    for (final (from, others) in [('a', ['fvp']), ('fvp', <String>[])]) {
      test('the picture is stuck on the processor too, with the player "$from": ${others.isEmpty ? 'left as it is' : 'the last resort takes over, and is not remembered'}', () async {
        box.stream = send;
        final made = <String>[];
        final two = WatchController(watch.api, engine, watch.settings, player: from, players: const {'a': 'A', 'fvp': 'F'}, make: (name) {
          made.add(name);
          return FakeEngine()..frozen = true..always = true;
        });
        addTearDown(two.dispose);
        engine.frozen = engine.always = true;
        await two.start();
        two.play(two.playable.first);
        await until(() => engine.opened == 2 && two.phase == Phase.playing);
        if (others.isNotEmpty) await until(() => two.player == 'fvp' && two.phase == Phase.playing);
        await Future<void>.delayed(const Duration(seconds: 4)); // stuck there as well: no going round in circles
        expect((made.join(), two.player, two.settings.getString('player'), two.phase), (others.join(), 'fvp', null, Phase.playing));
      });
    }
    test('a player that says it has no picture here: the last resort takes over at once, and is not remembered', () async {
      box.stream = send;
      final others = <FakeEngine>[];
      final two = WatchController(watch.api, engine, watch.settings, player: 'a', players: const {'a': 'A', 'fvp': 'F'}, make: (_) => (others..add(FakeEngine())).last);
      addTearDown(two.dispose);
      engine.blind = true;
      await two.start();
      two.play(two.playable.first);
      await until(() => two.player == 'fvp' && two.phase == Phase.playing);
      expect((engine.opened, engine.processor, others.single.opened, two.settings.getString('player')), (1, false, 1, null));
    });

    test('in the background nothing is asked for; it comes back with the same channel', () async {
      box.stream = send;
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      watch.leave();
      watch.zap(1); // from a headset, say
      await Future<void>.delayed(const Duration(milliseconds: 900));
      expect((box.streams, engine.opened), (1, 1));
      watch.comeBack();
      await until(() => watch.phase == Phase.playing && box.streams == 2);
      expect(watch.current!.name, 'Two');
    });

    test('it plays again though the system closed the relay in the background, as iPhones and Apple TV do', () async {
      box.stream = send;
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      watch.leave();
      await watch.relay.dispose();
      watch.comeBack();
      await until(() => watch.phase == Phase.playing && box.streams == 2);
      watch.leave(); // twice in a row, and a channel chosen at once
      watch.comeBack();
      watch.leave();
      watch.comeBack();
      watch.play(channel('Two'));
      await until(() => watch.phase == Phase.playing && watch.current?.name == 'Two');
    });

    test('paused: the stream is closed, and stays so after the background; then it plays again', () async {
      box.stream = send;
      await watch.start();
      watch.hold(); // nothing plays
      expect(watch.phase, Phase.idle);
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      watch.hold();
      watch.leave();
      watch.comeBack();
      await Future<void>.delayed(const Duration(milliseconds: 900));
      expect((watch.phase, box.streams, engine.opened), (Phase.paused, 1, 1));
      watch.tryAgain();
      await until(() => watch.phase == Phase.playing && box.streams == 2);
      expect(watch.current!.name, 'One');
    });

    group('a recording or a song', () {
      /// Sends [packets] of the [all] that were announced, then closes.
      Future<void> Function(HttpRequest) file({int all = 1000, int? packets, bool ranges = true}) => (r) async {
            if (ranges) r.response.headers.set('Accept-Ranges', 'bytes');
            r.response.contentLength = all * 188;
            try {
              await send(r, packets: packets ?? all);
              packets == null ? await r.response.close() : (await r.response.detachSocket(writeHeaders: false)).destroy();
            } on Object {
              // the app left
            }
          };
      Future<void> play() async {
        await watch.start();
        watch.play(channel('One'));
        await until(() => watch.phase == Phase.playing);
      }

      test('keeps its place when it is paused, and in the background', () async {
        engine.length = 600000;
        box.stream = file();
        await play();
        expect((watch.isTrack, watch.canSeek, watch.length), (true, true, 600000));
        watch.hold();
        final at = watch.at.value;
        await Future<void>.delayed(const Duration(milliseconds: 600));
        expect((watch.phase, watch.at.value, engine.opened, engine.did.join(', ')), (Phase.paused, at, 1, 'from 0, held true'));
        watch.play(channel('One')); // chosen once more in the list: it goes on
        expect((watch.phase, engine.opened, engine.did.last), (Phase.playing, 1, 'held false'));
        watch.hold();
        watch.leave();
        watch.comeBack();
        await Future<void>.delayed(const Duration(milliseconds: 300));
        final there = watch.at.value;
        expect((watch.phase, engine.opened), (Phase.paused, 1));
        watch.tryAgain();
        await until(() => watch.phase == Phase.playing);
        expect((engine.opened, engine.did.last), (2, 'from $there'));
        expect(there, greaterThan(0));
      });

      test('paused for long, its connection is closed; then it goes on from there', () async {
        final short = WatchController(BoxDeckApi(box.base), engine, watch.settings, kept: const Duration(milliseconds: 700));
        addTearDown(short.dispose);
        engine.length = 600000;
        var closed = 0;
        box.stream = (r) async {
          if (box.streams > 1) return file()(r);
          // the bare connection: Dart's server doesn't tell when the other side leaves
          r.response.headers.set('Accept-Ranges', 'bytes');
          r.response.contentLength = 188000;
          r.response.persistentConnection = false;
          final socket = await r.response.detachSocket();
          final timer = Timer.periodic(const Duration(milliseconds: 50), (_) => socket.add(List.filled(188, 0x47)));
          socket.done.ignore();
          socket.listen((_) {}, onError: (Object _) {}, onDone: () {
            timer.cancel();
            socket.destroy();
            closed++;
          });
        };
        await short.start();
        short.play(short.playable.first);
        await until(() => short.phase == Phase.playing);
        short.hold();
        await Future<void>.delayed(const Duration(milliseconds: 300));
        expect(closed, 0);
        await until(() => closed == 1);
        short.seek(200000); // the place can still be changed
        await Future<void>.delayed(const Duration(milliseconds: 600));
        expect((short.phase, short.at.value, box.streams), (Phase.paused, 200000, 1));
        short.tryAgain();
        await until(() => short.phase == Phase.playing);
        expect((box.streams, engine.did.last), (2, 'from 200000'));
      });

      test('the arrows: only the last place is asked of the player, and never outside', () async {
        engine.length = 600000;
        box.stream = file();
        await play();
        watch.seek(100000);
        watch.skip(1);
        watch.skip(1);
        watch.skip(-1);
        expect(watch.at.value, 110000);
        await until(() => engine.did.length == 2);
        expect(engine.did.last, 'seek 110000');
        watch.seek(-5);
        expect(watch.at.value, 0);
        for (var i = 0; i < 40; i++) {
          watch.skip(1, again: i > 0);
        }
        expect(watch.at.value, 599000); // held down it goes faster, and stops before the end
        await until(() => engine.did.length == 3);
        expect((engine.did.last, watch.phase), ('seek 599000', Phase.playing));
      });

      test('a cut connection goes on from there; its end is the end, and it can be played again', () async {
        engine.length = 600000;
        box.stream = (r) => file(all: 20, packets: box.streams == 1 ? 10 : null)(r);
        await play();
        await until(() => watch.phase == Phase.reconnecting);
        final there = watch.at.value;
        await until(() => watch.phase == Phase.ended); // all that was announced has come
        expect((engine.did.join(', '), watch.at.value), ('from 0, from $there', 600000));
        expect(there, greaterThan(0));
        await Future<void>.delayed(const Duration(milliseconds: 500));
        expect(box.streams, 2);
        watch.tryAgain();
        await until(() => watch.phase == Phase.playing);
        expect(engine.did.last, 'from 0');
      });

      test('a server that gives no other place: the length only', () async {
        engine.length = 600000;
        box.stream = file(ranges: false);
        await play();
        watch.skip(1);
        expect((watch.isTrack, watch.canSeek, watch.at.value < 10000), (true, false, true));
      });

      test('a radio whose server makes up a length is live; so is the channel after a song', () async {
        engine.length = WatchController.longest;
        box.stream = file();
        await play();
        expect(watch.isTrack, false);
        engine.length = 600000;
        watch.play(channel('Two'));
        await until(() => watch.isTrack);
        watch.play(channel('One'));
        expect((watch.isTrack, watch.at.value), (false, 0));
      });
    });

    test('a live channel has no end, though the player gives it a length', () async {
      engine.length = 5880;
      box.stream = (r) => send(r, packets: box.streams == 1 ? 20 : null).then((_) => r.response.close());
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      watch.skip(1);
      expect((watch.isTrack, watch.canSeek, watch.at.value), (false, false, 0));
      await until(() => watch.phase == Phase.reconnecting);
      await until(() => watch.phase == Phase.playing);
      expect((box.streams, engine.did.last), (2, 'from 0'));
    });

    group('playlists say whether they have an end', () {
      for (final (name, last, want) in [('whole', '#EXT-X-ENDLIST\n', true), ('live', '', false)]) {
        test(name, () async {
          box.stream = (r) async {
            r.response.headers.set('Content-Type', 'application/vnd.apple.mpegurl');
            r.response.write('#EXTM3U\n#EXTINF:2,\na.ts\n$last');
            await r.response.close();
          };
          await watch.relay.start();
          final client = HttpClient(), address = watch.relay.play(1, 'a.m3u8');
          await (await (await client.getUrl(Uri.parse(address))).close()).drain<void>();
          client.close();
          expect((watch.relay.hasEnd, watch.relay.seekable), (want, true));
        });
      }
    });

    group('the favourites', () {
      const mine = WatchController.favourites;
      List<String> ids() => [for (final l in watch.lists) l.id];
      Future<WatchController> again() async { // the app is opened again
        final other = WatchController(BoxDeckApi(box.base), FakeEngine(), watch.settings, unanswered: const Duration(milliseconds: 200));
        addTearDown(other.dispose);
        await other.start();
        return other;
      }

      test('their list comes first with the first one, in the order they were added, and goes with the last', () async {
        box.stream = send;
        await watch.start();
        expect(ids(), ['a.tv']);
        watch.toggleFavourite(channel('Two'));
        watch.play(channel('One'));
        watch.toggleFavourite(); // the one being watched
        expect((ids().join(' '), watch.lists.first.channels, watch.isFavourite(channel('One'))), ('$mine a.tv', 2, true));
        await watch.openList(mine);
        expect(watch.shown.map((e) => '${(e as Channel).number} ${e.name}'), ['1 Two', '2 One']);
        watch.type('1');
        await watch.goToNumber();
        expect(watch.current?.name, 'Two');
        await until(() => watch.phase == Phase.playing);
        watch.toggleFavourite(channel('Two'));
        expect(watch.shown.map((e) => '${(e as Channel).number} ${e.name}'), ['1 One']);
        expect(watch.phase, Phase.playing); // still watched
        watch.toggleFavourite(channel('One'));
        await until(() => !watch.loadingList);
        expect((ids().join(' '), watch.list, watch.playable.length), ('a.tv', 'a.tv', 2));
      });

      test('kept on the device: there again, with what the server says of them by then', () async {
        await watch.start();
        watch.toggleFavourite(channel('Two'));
        await watch.openList(mine);
        box.two = 'Two HD';
        final other = await again();
        expect((other.list, other.playable.single.name, other.playable.single.stream), (mine, 'Two HD', 'stream?ref=two'));
        expect(watch.settings.getStringList('favourites')!.single, contains('Two HD'));
      });

      test('the server does not give its channels: they are there all the same, and asked for again', () async {
        await watch.start();
        watch.toggleFavourite(channel('Two'));
        await watch.openList(mine);
        box
          ..broken = true
          ..two = 'New';
        final other = await again();
        expect((other.playable.single.name, other.trouble != null), ('Two', true));
        box.broken = false;
        await until(() => other.playable.single.name == 'New' && other.trouble == null);
      });

      test('the list one came from is gone: it stays, and the list that has it now takes over', () async {
        await watch.settings.setStringList('favourites', ['not one', '{"ref": "1:0:1:2:2:3:4:0:0:0:", "name": "Old", "stream": "x", "list": "gone.tv"}']);
        await watch.start();
        expect(watch.settings.getStringList('favourites')!.single, allOf(contains('"Two"'), contains('a.tv')));
        await watch.openList(mine);
        expect(watch.playable.single.stream, 'stream?ref=two');
      });

      test('each user has their own', () async {
        final kids = WatchController(BoxDeckApi(box.base), FakeEngine(), watch.settings, place: 'kids');
        addTearDown(kids.dispose);
        await kids.start();
        kids.toggleFavourite(kids.playable.first);
        await watch.start();
        expect((ids().join(), kids.lists.length), ('a.tv', 2));
      });
    });

    test('a refused channel says why, and is not tried for ever', () async {
      box.stream = (r) async {
        r.response.statusCode = 504;
        r.response.headers.contentType = ContentType('text', 'plain', charset: 'utf-8');
        r.response.write('Pas d’image : chaîne cryptée');
        await r.response.close();
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.failed);
      expect(watch.reason, 'Pas d’image : chaîne cryptée');
      expect(box.streams, WatchController.tries);
      await Future<void>.delayed(const Duration(milliseconds: 400));
      expect(box.streams, WatchController.tries);
    });

    test('a refusal without a sentence for people: the number', () async {
      box.stream = (r) async {
        r.response.statusCode = 503;
        r.response.headers.contentType = ContentType.html;
        r.response.write('<h1>Bad gateway</h1>');
        await r.response.close();
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.reason != null);
      expect(watch.reason, 'The server refused this channel (error 503)');
    });

    test('each request says which languages this device speaks', () async {
      final asked = <String?>[];
      box.stream = (r) {
        asked.add(r.headers.value('accept-language'));
        return send(r);
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      expect(asked.single, startsWith(PlatformDispatcher.instance.locale.toLanguageTag()));
    });

    test('each play says which app asks, and counts up; a jump in a file and a piece say nothing', () async {
      final said = <String?>[];
      box.stream = (r) {
        said.add(r.headers.value('x-viewer'));
        return r.uri.queryParameters.containsKey('kind') ? (r.response..write('{"kind": "ts"}')).close() : r.response.close();
      };
      await watch.relay.start();
      final client = HttpClient();
      Future<void> ask(String address, [String? range]) async {
        final r = await client.getUrl(Uri.parse(address));
        if (range != null) r.headers.set('Range', range);
        await (await r.close()).drain<void>();
      }

      final first = watch.relay.play(1, 'a.mp4');
      for (final range in [null, 'bytes=0-', 'bytes=500-']) {
        await ask(first, range);
      }
      await ask(first.replaceFirst('a.mp4', 'piece.ts'));
      await BoxDeckApi(box.base).streamPath(Channel({'ref': 'x', 'name': 'x', 'stream': 'x'}), '');
      await ask(watch.relay.play(2, 'b.ts'));
      client.close();
      final form = RegExp(r'^([0-9a-f]{32})-([0-9]{1,9})$');
      final heard = [for (final s in said) s == null ? null : form.firstMatch(s)!];
      expect([for (final m in heard) m == null], [false, false, true, true, false, false]);
      expect({for (final m in heard.nonNulls) m[1]}.length, 1);
      final counts = [for (final m in heard.nonNulls) int.parse(m[2]!)];
      expect([for (final c in counts) c - counts.first], [0, 0, 1, 2]);
    });

    test('another channel closes the one before', () async {
      final ended = Completer<void>();
      box.stream = (r) async {
        if (box.streams > 1) return send(r);
        // the bare connection: Dart's server doesn't tell when the other side leaves
        r.response.headers.chunkedTransferEncoding = false;
        r.response.persistentConnection = false;
        final socket = await r.response.detachSocket();
        final timer = Timer.periodic(const Duration(milliseconds: 50), (_) => socket.add(List.filled(188, 0x47)));
        socket.done.ignore();
        socket.listen((_) {}, onError: (Object _) {}, onDone: () {
          timer.cancel();
          socket.destroy();
          ended.complete();
        });
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      watch.zap(1);
      watch.zap(1);
      watch.zap(1); // pressed quickly: one, two, one, two
      await until(() => watch.phase == Phase.playing);
      expect(watch.current!.name, 'Two');
      expect(box.streams, 2);
      await ended.future.timeout(const Duration(seconds: 5));
    });

    test('how fast the channel comes is measured, and forgotten with it', () async {
      box.stream = (r) async {
        r.response
          ..headers.set('Content-Type', 'video/mp2t')
          ..bufferOutput = false;
        final out = Stopwatch()..start();
        for (var sent = 0; out.elapsed < const Duration(seconds: 20); sent += 25000) { // 2 Mbit/s
          r.response.add(List.filled(25000, 1));
          await r.response.flush();
          await Future<void>.delayed(Duration(milliseconds: (sent + 25000) ~/ 250 - out.elapsedMilliseconds));
        }
      };
      await watch.start();
      watch.play(channel('One'));
      await until(() => watch.phase == Phase.playing);
      expect(watch.speed.value, null);
      await until(() => watch.speed.value != null);
      expect(watch.speed.value, closeTo(2, .4));
      watch.hold();
      expect(watch.speed.value, null);
    });

    group('in pieces, for a player that wants HLS:', () {
      late HttpClient client;
      setUp(() {
        client = HttpClient();
        return watch.relay.start();
      });
      tearDown(() => client.close(force: true));
      Future<(int, String?, List<int>)> ask(String address) async {
        final r = await (await client.getUrl(Uri.parse(address))).close();
        return (r.statusCode, r.headers.contentType?.mimeType, [for (final part in await r.toList()) ...part]);
      }

      test('a live channel is asked for once, and cut', () async {
        box.stream = (r) async {
          r.response.headers.contentType = ContentType('video', 'mp2t');
          r.response.add([...ts.tables, ...ts.channel(0, 3.05)]);
          await r.response.close();
        };
        final list = watch.relay.play(1, 'stream?ref=one', inPieces: true);
        expect(list, endsWith('/list'));
        final (code, kind, said) = await ask(list);
        expect((code, kind), (200, 'application/vnd.apple.mpegurl'));
        expect(utf8.decode(said), contains('0.ts'));
        final (_, type, piece) = await ask(list.replaceFirst(RegExp(r'list$'), '1.ts'));
        expect((type, piece.length, piece.first), ('video/mp2t', 12 * 188, 0x47));
        expect((await ask(list.replaceFirst(RegExp(r'list$'), '99.ts'))).$1, 404);
        expect((box.streams, watch.relay.hasEnd, watch.relay.received), (1, false, 33 * 188));
        watch.relay.stop();
        expect((await ask(list)).$1, 404);
      });

      test('what the player can take is given as it is', () async {
        box.stream = (r) async {
          final path = r.uri.path;
          r.response.headers.contentType = ContentType.parse(path.endsWith('.m3u8') ? 'application/vnd.apple.mpegurl' : path == '/radio' ? 'audio/mpeg' : 'video/mp4');
          final body = utf8.encode(path.endsWith('.m3u8') ? '#EXTM3U\n#EXTINF:2,\nreal.ts\n' : 'ID3 a sound');
          if (path == '/film.mp4') r.response.contentLength = body.length;
          r.response.add(body);
          await r.response.close();
        };
        final beyond = <(int, String)>[];
        watch.relay.onBeyond = (play, what) => beyond.add((play, what));
        for (final (i, (path, kind)) in [('iptv/a.m3u8', 'application/vnd.apple.mpegurl'), ('film.mp4', 'video/mp4'), ('radio', 'audio/mpeg')].indexed) {
          final (code, type, _) = await ask(watch.relay.play(i + 1, path, inPieces: true));
          expect((code, type), (200, kind), reason: path);
          expect(watch.relay.hasEnd, path == 'film.mp4');
        }
        expect(beyond, [(3, 'a radio without an end')]);
      });

      test('a refused channel says why', () async {
        box.stream = (r) async {
          r.response.statusCode = 409;
          r.response.headers.contentType = ContentType.text;
          r.response.write('Busy');
          await r.response.close();
        };
        final heard = <(int, int, String?)>[];
        watch.relay.onRefused = (play, status, said) => heard.add((play, status, said));
        expect((await ask(watch.relay.play(3, 'stream?ref=one', inPieces: true))).$1, 502);
        expect(heard, [(3, 409, 'Busy')]);
      });
    });

    for (final (what, sound, pictures, last) in [('sound it has no decoder for', 0x04, 5, 'fvp'), ('ten pieces and no picture', 0x0F, 0, 'fvp'), ('pictures', 0x0F, 5, 'a')]) {
      test('a player that takes pieces, given $what: ${last == 'a' ? 'it goes on' : 'the last resort takes over, and is not remembered'}', () async {
        box.stream = (r) async {
          r.response.headers.contentType = ContentType('video', 'mp2t');
          r.response.add([...ts.pat, ...ts.pmt([(0x1B, 0x101), (sound, 0x102)]), ...ts.channel(0, 12.05)]);
          await r.response.flush();
          await Future<void>.delayed(const Duration(seconds: 4));
          await r.response.close();
        };
        final others = <FakeEngine>[], first = PiecesEngine(pictures);
        final two = WatchController(watch.api, first, watch.settings, player: 'a', players: const {'a': 'A', 'fvp': 'F'}, make: (_) => (others..add(FakeEngine())).last);
        addTearDown(two.dispose);
        await two.start();
        two.play(two.playable.first);
        if (last == 'fvp') {
          await until(() => two.player == 'fvp' && others.single.opened == 1);
        } else {
          await until(() => two.relay.withPictures >= 10);
          await Future<void>.delayed(const Duration(seconds: 2));
        }
        expect((two.player, first.opened, others.length, two.settings.getString('player')), (last, 1, last == 'fvp' ? 1 : 0, null));
      });
    }

    test('only this app may read the relay', () async {
      box.stream = send;
      await watch.start();
      final address = Uri.parse(watch.relay.play(7, 'stream?ref=x'));
      final r = await (await HttpClient().getUrl(address.replace(path: '/guess/7/stream'))).close();
      expect(r.statusCode, 404);
      expect(box.streams, 0);
    });
  });
}
