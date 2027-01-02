/// Cuts a live MPEG-TS stream into pieces with a list (HLS), on this device: Apple's own player takes a live channel in no other way.
library;

import 'dart:async';
import 'dart:typed_data';

class Piece {
  Piece(this.number, this.data, this.seconds, {required this.jump});
  final int number;
  final Uint8List data;
  final double seconds;

  /// Its time doesn't follow the one before's.
  final bool jump;
}

class Cutter {
  /// A piece ends at the first whole picture after [shortest] seconds, or anywhere after [longest]: the list promises that none is longer
  /// than [target], which is also how often the player asks for it again.
  static const shortest = 0.5, longest = 1.0, target = 1;

  /// What the list shows, and how many more can still be asked for.
  static const shown = 8, kept = 4;

  static const _size = 188, _sync = 0x47, _clock = 90000, _wrap = 1 << 33;

  final pieces = <Piece>[];
  bool _over = false;

  /// How many pieces there were, if they have pictures.
  int get withPictures => _kind == 0 ? 0 : _number;

  /// What Apple's player can't decode of this stream, once known; null: nothing.
  String? beyond;
  Completer<void> _more = Completer();

  /// Whether this may be the start of such a stream.
  static bool takes(List<int> data) => data.isNotEmpty && data[0] == _sync && (data.length <= _size || data[_size] == _sync);

  Uint8List _rest = Uint8List(0);
  BytesBuilder _piece = BytesBuilder(copy: false);
  int _pmt = -1, _main = -1, _kind = 0, _tables = 0, _number = 0;
  List<Uint8List> _pat = const [], _streams = const [];
  final _newStreams = <Uint8List>[];

  /// The channels the stream names, by where each is described. A satellite's stream names all those of its frequency, and has one of them:
  /// the one whose description comes.
  Map<int, int> _programmes = const {};

  /// The time of the piece's first picture and of the last one seen; -1: none yet.
  int _from = -1, _last = -1;
  bool _jump = false;

  /// The packets of the pictures are counted again: some are added.
  int _count = 0;

  /// The time of the last picture's first packet.
  int _stamp = -1;

  void add(List<int> data) {
    if (_over) return;
    final all = _rest.isEmpty ? (data is Uint8List ? data : Uint8List.fromList(data)) : (Uint8List(_rest.length + data.length)..setAll(0, _rest)..setAll(_rest.length, data));
    var at = 0;
    while (at + _size <= all.length) {
      if (all[at] != _sync) {
        at++; // something was lost: to the next packet
        continue;
      }
      _packet(Uint8List.sublistView(all, at, at + _size));
      at += _size;
    }
    _rest = Uint8List.fromList(Uint8List.sublistView(all, at));
  }

  /// Nothing more comes: what there is becomes the last piece, and the list says so.
  void end() {
    if (_over) return;
    if (_from >= 0 && _piece.isNotEmpty) _close(_last);
    _over = true;
    _tell();
  }

  void _packet(Uint8List p) {
    final pid = (p[1] & 0x1F) << 8 | p[2], starts = p[1] & 0x40 != 0;
    if (pid == 0) {
      if (starts) _readPat(p);
      return; // each piece has its own, so that they count on from one to the next
    }
    if (_programmes.containsKey(pid) && (_pmt < 0 || pid == _pmt)) return _readPmt(p, starts, pid);
    if (_main < 0) return;
    if (pid == _main && starts) {
      final time = _time(p);
      if (time >= 0 && time == _stamp && _kind != 0) {
        p = _joined(p);
      } else if (time >= 0) {
        _stamp = time;
        _mark(time, p);
        if (_kind == 0x1B) {
          p = _open(p);
          if (!_isMarked(p)) {
            if (_from >= 0) _add(_headed(p));
            p = _joined(p);
          }
        }
      }
    }
    if (_from >= 0) _add(p);
  }

  void _add(Uint8List p) => _piece.add(p[1] & 0x1F == _main >> 8 && p[2] == _main & 0xFF ? (Uint8List.fromList(p)..[3] = p[3] & 0xF0 | _count++ & 0x0F) : p);

  /// The same without its length: more may come than it says.
  static Uint8List _open(Uint8List p) => Uint8List.fromList(p)..fillRange(_content(p) + 4, _content(p) + 6, 0);

  static bool _isMarked(Uint8List p) {
    final at = _content(p), i = at + 9 + p[at + 8], zero = i + 4 < _size && p[i + 2] == 0 ? 1 : 0;
    return i + 4 + zero < _size && p[i] == 0 && p[i + 1] == 0 && p[i + 2 + zero] == 1 && p[i + 3 + zero] & 0x1F == 9;
  }

  /// The beginning of a picture alone, with the mark that Apple's player wants before each: a satellite's stream has it, a
  /// receiver's converter leaves it out, and then no picture is found at all.
  static Uint8List _headed(Uint8List p) {
    final at = _content(p), end = (at + 9 + p[at + 8]).clamp(at, _size - 6);
    final head = Uint8List.fromList([...Uint8List.sublistView(p, at, end), 0, 0, 0, 1, 9, 0xF0]);
    return _filled(p[1], p[2], p[3] & 0x20 != 0 && p[4] > 0 ? Uint8List.sublistView(p, 5, 5 + p[4]) : Uint8List(1), head);
  }

  /// A packet without its own beginning: what follows [_headed]; and that converter sends what describes a picture, and the picture, as if they
  /// were several of the same time.
  static Uint8List _joined(Uint8List p) {
    final at = _content(p);
    return _filled(p[1] & ~0x40, p[2], Uint8List(1), Uint8List.sublistView(p, (at + 9 + p[at + 8]).clamp(at, _size)));
  }

  /// A packet of [content], filled up in front after [field].
  static Uint8List _filled(int b1, int b2, Uint8List field, Uint8List content) => Uint8List(_size)
    ..fillRange(0, _size, 0xFF)
    ..setAll(0, [_sync, b1, b2, 0x30, _size - 5 - content.length, ...field.take(_size - 5 - content.length)])
    ..setAll(_size - content.length, content);
  void _mark(int time, Uint8List p) {
    final whole = _isWhole(p);
    if (_from < 0) {
      if (whole) _begin(time);
      return;
    }
    final since = _between(_last, time);
    if (since < -_clock || since > 5 * _clock) {
      _close(_last);
      _jump = true;
      _from = -1;
      if (whole) _begin(time);
      return;
    }
    final seconds = _between(_from, time) / _clock;
    if (whole && seconds >= shortest || seconds >= longest) {
      _close(time);
      _begin(time);
    } else if (since > 0) {
      _last = time; // pictures come in another order than they are shown
    }
  }

  void _begin(int time) {
    _from = _last = time;
    for (final p in [..._pat, ..._streams]) {
      _piece.add(Uint8List.fromList(p)..[3] = p[3] & 0xF0 | _tables & 0x0F);
    }
    _tables++;
  }

  void _close(int time) {
    final seconds = _between(_from, time) / _clock;
    pieces.add(Piece(_number++, _piece.takeBytes(), seconds > 0 ? seconds : 0.04, jump: _jump));
    _piece = BytesBuilder(copy: false);
    _jump = false;
    if (pieces.length > shown + kept) pieces.removeAt(0);
    _tell();
  }

  void _tell() {
    _more.complete();
    _more = Completer();
  }

  /// The list, once there is a piece to name; null: the stream ended without one.
  Future<String?> list() async {
    while (pieces.isEmpty) {
      if (_over) return null;
      await _more.future;
    }
    final last = pieces.length > shown ? pieces.sublist(pieces.length - shown) : pieces;
    return [
      '#EXTM3U', '#EXT-X-VERSION:3', '#EXT-X-TARGETDURATION:$target', '#EXT-X-MEDIA-SEQUENCE:${last.first.number}',
      for (final p in last) ...[if (p.jump) '#EXT-X-DISCONTINUITY', '#EXTINF:${p.seconds.toStringAsFixed(3)},', '${p.number}.ts'],
      if (_over) '#EXT-X-ENDLIST',
      '',
    ].join('\n');
  }

  Piece? piece(int number) => pieces.where((p) => p.number == number).firstOrNull;

  /// From one time to another, in 90000ths of a second; the clock starts again from 0 every 26 hours.
  static int _between(int a, int b) {
    final d = (b - a) % _wrap;
    return d > _wrap ~/ 2 ? d - _wrap : d;
  }

  /// Where a packet's content starts.
  static int _content(Uint8List p) => p[3] & 0x10 == 0 ? _size : p[3] & 0x20 == 0 ? 4 : 5 + p[4];

  void _readPat(Uint8List p) {
    final at = _content(p);
    if (at >= _size) return;
    final s = at + 1 + p[at]; // the table
    if (s + 12 > _size || p[s] != 0) return;
    final end = s + 3 + ((p[s + 1] & 0x0F) << 8 | p[s + 2]) - 4;
    _programmes = {
      for (var i = s + 8; i + 4 <= end && i + 4 <= _size; i += 4)
        if (p[i] << 8 | p[i + 1] case final number when number != 0) (p[i + 2] & 0x1F) << 8 | p[i + 3]: number,
    };
    if (_programmes.containsKey(_pmt)) return;
    _pmt = -1;
    _newStreams.clear();
  }

  /// The table that names one channel, [number], described at [pid].
  static Uint8List _patOf(int number, int pid) {
    final table = [0, 0xB0, 13, 0, 1, 0xC1, 0, 0, number >> 8, number & 0xFF, 0xE0 | pid >> 8, pid & 0xFF];
    var crc = 0xFFFFFFFF;
    for (final b in table) {
      crc ^= b << 24;
      for (var i = 0; i < 8; i++) {
        crc = (crc << 1 ^ (crc & 0x80000000 != 0 ? 0x04C11DB7 : 0)) & 0xFFFFFFFF;
      }
    }
    return Uint8List(_size)
      ..fillRange(0, _size, 0xFF)
      ..setAll(0, [_sync, 0x40, 0, 0x10, 0, ...table, crc >> 24, crc >> 16 & 0xFF, crc >> 8 & 0xFF, crc & 0xFF]);
  }
  void _readPmt(Uint8List p, bool starts, int pid) {
    if (starts) _newStreams.clear();
    if (!starts && _newStreams.isEmpty) return;
    _newStreams.add(Uint8List.fromList(p));
    final table = BytesBuilder();
    for (final (i, q) in _newStreams.indexed) {
      final at = _content(q);
      if (at >= _size) continue;
      table.add(Uint8List.sublistView(q, i == 0 ? (at + 1 + q[at]).clamp(0, _size) : at));
    }
    final t = table.takeBytes();
    if (t.length < 12 || t[0] != 2) return;
    final end = 3 + ((t[1] & 0x0F) << 8 | t[2]) - 4;
    if (end + 4 > t.length) return; // the rest comes in the next packet
    var picture = -1, sound = -1, kind = 0, heard = false, mpeg = false;
    for (var i = 12 + ((t[10] & 0x0F) << 8 | t[11]); i + 5 <= end; i += 5 + ((t[i + 3] & 0x0F) << 8 | t[i + 4])) {
      final pid = (t[i + 1] & 0x1F) << 8 | t[i + 2];
      if (const [0x01, 0x02, 0x1B, 0x24].contains(t[i])) {
        if (picture < 0) (picture, kind) = (pid, t[i]);
      } else if (const [0x03, 0x04, 0x0F, 0x11, 0x81, 0x06].contains(t[i])) {
        if (sound < 0) sound = pid;
        heard |= const [0x0F, 0x81].contains(t[i]);
        mpeg |= const [0x03, 0x04].contains(t[i]);
      }
    }
    _pmt = pid;
    _pat = [_patOf(_programmes[pid]!, pid)];
    _streams = List.of(_newStreams);
    _newStreams.clear();
    _main = picture >= 0 ? picture : sound;
    beyond = const [0x01, 0x02].contains(kind) ? 'MPEG-2 pictures' : kind == 0x24 ? 'H.265 pictures in MPEG-TS' : mpeg && !heard ? 'MP2 sound' : null;
    _kind = picture >= 0 ? kind : 0;
  }

  /// When what starts in this packet is shown; -1: it doesn't say.
  static int _time(Uint8List p) {
    final i = _content(p);
    if (i + 14 > _size || p[i] != 0 || p[i + 1] != 0 || p[i + 2] != 1 || p[i + 7] & 0x80 == 0) return -1;
    return (p[i + 9] >> 1 & 7) << 30 | p[i + 10] << 22 | p[i + 11] >> 1 << 15 | p[i + 12] << 7 | p[i + 13] >> 1;
  }

  /// A picture that needs none before it starts here; with sound alone, every place will do.
  bool _isWhole(Uint8List p) {
    if (_kind == 0 || p[3] & 0x20 != 0 && p[4] > 0 && p[5] & 0x40 != 0) return true;
    final at = _content(p);
    for (var i = at + 9 + p[at + 8]; i + 3 < _size; i++) {
      if (p[i] != 0 || p[i + 1] != 0 || p[i + 2] != 1) continue;
      final b = p[i + 3];
      // what describes the pictures to come, sent before each whole one
      if (switch (_kind) { 0x1B => b & 0x1F == 7, 0x24 => const [32, 33].contains(b >> 1 & 0x3F), _ => b == 0xB3 }) return true;
    }
    return false;
  }
}
