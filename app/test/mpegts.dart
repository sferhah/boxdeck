/// A made-up MPEG-TS stream, for the tests.
library;

import 'dart:typed_data';

/// One packet; what is missing is filled up in front, as a real one is.
Uint8List packet(int pid, List<int> content, {bool starts = true, bool whole = false}) {
  final fill = 184 - content.length;
  return Uint8List.fromList([
    0x47, (starts ? 0x40 : 0) | pid >> 8, pid & 0xFF, fill > 0 ? 0x30 : 0x10,
    if (fill > 0) fill - 1,
    if (fill > 1) whole ? 0x40 : 0,
    for (var i = 2; i < fill; i++) 0xFF,
    ...content,
  ]);
}

final pat = packet(0, [0, 0, 0xB0, 13, 0, 1, 0xC1, 0, 0, 0, 1, 0xE1, 0, 0, 0, 0, 0]);
Uint8List pmt(List<(int, int)> streams) => packet(0x100, [
      0, 2, 0xB0, 13 + 5 * streams.length, 0, 1, 0xC1, 0, 0, 0xE1, 1, 0xF0, 0,
      for (final (kind, pid) in streams) ...[kind, 0xE0 | pid >> 8, pid & 0xFF, 0xF0, 0],
      0, 0, 0, 0,
    ]);

List<int> stamped(double seconds, List<int> body) {
  final t = (seconds * 90000).round() % (1 << 33);
  return [0, 0, 1, 0xE0, 0, 0, 0x80, 0x80, 5, 0x21 | t >> 29 & 0x0E, t >> 22 & 0xFF, t >> 14 & 0xFE | 1, t >> 7 & 0xFF, t << 1 & 0xFE | 1, ...body];
}

const sps = [0, 0, 1, 9, 0xF0, 0, 0, 1, 0x67, 1], other = [0, 0, 1, 9, 0xF0, 0, 0, 1, 0x41, 1];

/// Pictures, 10 a second, a whole one every [every].
List<int> channel(double from, double to, {int every = 10, int first = 0}) => [
      for (var i = 0; from + i / 10 < to; i++) ...packet(0x101, stamped(from + i / 10, (i + first) % every == 0 ? sps : other)),
    ];

/// Its tables, for a picture in H.264 and a sound.
final tables = [...pat, ...pmt([(0x1B, 0x101), (0x0F, 0x102)])];
