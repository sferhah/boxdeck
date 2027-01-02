import 'package:boxdeck_app/cutter.dart';
import 'package:flutter_test/flutter_test.dart';

import 'mpegts.dart';

Cutter cut(List<int> data, {int by = 1000}) {
  final c = Cutter();
  for (var i = 0; i < data.length; i += by) {
    c.add(data.sublist(i, i + by > data.length ? data.length : i + by));
  }
  return c;
}

void main() {
  test('a live channel, cut before its whole pictures, each piece with the tables', () async {
    for (final by in [100, 188, 1000, 99999]) { // however it comes
      final c = cut([...tables, ...channel(5, 8.05)], by: by);
      expect([for (final p in c.pieces) (p.number, p.seconds, p.jump, p.data.length)], [for (var i = 0; i < 3; i++) (i, 1.0, false, 12 * 188)]);
      for (final p in c.pieces) {
        expect([for (var i = 0; i < 3; i++) p.data[i * 188 + 2]], [0, 0, 1]);
        expect(p.data[3] & 15, p.number);
      }
      expect(await c.list(), '#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:1.000,\n0.ts\n#EXTINF:1.000,\n1.ts\n#EXTINF:1.000,\n2.ts\n');
    }
  });

  test('what comes before the first whole picture is left out', () {
    final c = cut([...tables, ...channel(5, 7.05, first: 5)]);
    expect([for (final p in c.pieces) p.seconds], [1.0]);
  });

  test('whole pictures far apart: cut all the same, never longer than the list promises', () {
    final c = cut([...tables, ...channel(0, 12, every: 50)]);
    expect(c.pieces, isNotEmpty);
    for (final p in c.pieces) {
      expect(p.seconds.round(), lessThanOrEqualTo(Cutter.target));
    }
  });

  test('a packet can say itself that its picture is whole', () {
    final c = cut([...tables, for (var i = 0; i < 25; i++) ...packet(0x101, stamped(i / 10, other), whole: i % 10 == 0)]);
    expect([for (final p in c.pieces) p.seconds], [1.0, 1.0]);
  });

  test('the clock starts again from 0', () {
    const wrap = (1 << 33) / 90000;
    final c = cut([...tables, ...channel(wrap - 1, wrap + 2.05)]);
    expect([for (final p in c.pieces) (p.seconds.toStringAsFixed(2), p.jump)], [for (var i = 0; i < 3; i++) ('1.00', false)]);
  });

  test('a time that jumps is said', () async {
    final c = cut([...tables, ...channel(5, 6.55), ...channel(500, 502.05)]);
    expect([for (final p in c.pieces) p.jump], [false, false, true, false]);
    expect(await c.list(), contains('1.ts\n#EXT-X-DISCONTINUITY\n'));
  });

  test('a stream that names several channels and has one', () {
    final all = packet(0, [0, 0, 0xB0, 21, 0, 1, 0xC1, 0, 0, 0, 7, 0xE2, 0, 0, 1, 0xE1, 0, 0, 9, 0xE3, 0, 0, 0, 0, 0]);
    final c = cut([...all, ...pmt([(0x1B, 0x101)]), ...channel(5, 7.05)]);
    expect(c.pieces, hasLength(2));
    // the table of the only one, with the sum that a player checks
    expect(c.pieces.first.data.sublist(4, 21), [0, 0, 0xB0, 13, 0, 1, 0xC1, 0, 0, 0, 1, 0xE1, 0, 0xE8, 0xF9, 0x5E, 0x7D]);
  });

  test('a picture sent in several parts of the same time is made one', () {
    final c = cut([
      ...tables,
      for (var s = 0; s < 3; s++) ...[
        ...packet(0x101, stamped(s.toDouble(), [0, 0, 1, 0x67, 1, 2])),
        ...packet(0x101, stamped(s.toDouble(), [0, 0, 1, 0x68, 3, 4])),
        ...packet(0x101, stamped(s.toDouble(), [0, 0, 1, 0x65, 5, 6])),
        ...packet(0x101, stamped(s + 0.5, other)),
      ],
    ]);
    expect([for (final p in c.pieces) p.seconds], [1.0, 1.0]);
    final d = c.pieces.first.data, packets = [for (var i = 2; i < 7; i++) d.sublist(i * 188, i * 188 + 188)];
    expect([for (final p in packets) p[1] & 0x40 != 0], [true, false, false, false, true]);
    expect(packets.first.sublist(182), [0, 0, 0, 1, 9, 0xF0]); // the mark before a picture
    expect([for (final p in packets.skip(1).take(3)) p.sublist(5 + p[4])], [[0, 0, 1, 0x67, 1, 2], [0, 0, 1, 0x68, 3, 4], [0, 0, 1, 0x65, 5, 6]]);
    expect([for (final p in packets) p[3] & 15], [0, 1, 2, 3, 4]);
  });

  test('what Apple TV has no decoder for is said', () {
    String? beyond(List<(int, int)> streams) => cut([...pat, ...pmt(streams)]).beyond;
    expect(beyond([(0x1B, 0x101), (0x04, 0x102)]), 'MP2 sound');
    expect(beyond([(0x1B, 0x101), (0x04, 0x102), (0x0F, 0x103)]), null);
    expect(beyond([(0x02, 0x101), (0x0F, 0x102)]), 'MPEG-2 pictures');
    expect(beyond([(0x1B, 0x101), (0x0F, 0x102)]), null);
    expect(beyond([(0x1B, 0x101)]), null);
    expect(beyond([(0x24, 0x101), (0x0F, 0x102)]), 'H.265 pictures in MPEG-TS');
  });

  test('bytes lost on the way: it finds the next packet', () {
    final data = [...tables, ...channel(5, 9.05)];
    expect(cut([...data.take(188 * 6), ...data.skip(188 * 6 + 50)]).pieces, hasLength(4));
  });

  test('a radio is cut by time', () {
    final c = cut([...pat, ...pmt([(0x03, 0x101)]), ...channel(0, 3.05, every: 1000)]);
    expect([for (final p in c.pieces) p.seconds], [0.5, 0.5, 0.5, 0.5, 0.5, 0.5]);
  });

  test('the list waits for the first piece, moves on, and says when it is over', () async {
    final c = Cutter(), first = c.list();
    c.add([...tables, ...channel(0, 1.05)]);
    expect(await first, contains('0.ts'));
    c.add(channel(1.1, 20.05, first: 1));
    expect(c.pieces, hasLength(Cutter.shown + Cutter.kept));
    expect(await c.list(), allOf(contains('#EXT-X-MEDIA-SEQUENCE:12\n'), isNot(contains('11.ts')), isNot(contains('ENDLIST'))));
    expect((c.piece(7), c.piece(8)?.number), (null, 8));
    c.end();
    expect(await c.list(), endsWith('#EXT-X-ENDLIST\n'));
  });

  test('a stream that ends with nothing in it has no list', () async {
    final c = Cutter(), list = c.list();
    c.end();
    expect(await list, isNull);
  });

  test('what it takes', () {
    expect((Cutter.takes(tables), Cutter.takes('ID3'.codeUnits), Cutter.takes(const [])), (true, false, false));
  });
}