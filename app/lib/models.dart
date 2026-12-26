/// What BoxDeck's API answers, as the app uses it.
library;

typedef Json = Map<String, dynamic>;

/// What the receiver says it is and can do (docs/PROTOCOL.md).
class Abilities {
  /// Before it is known, and BoxDeck 1.3.2 and older, which don't say: everything is asked for.
  const Abilities.unknown() : version = 1, _can = null;
  Abilities(Json session)
      : version = session['api_version'] is int ? session['api_version'] as int : 1,
        _can = session['capabilities'] is List ? {...(session['capabilities'] as List).whereType<String>()} : null;

  /// The protocol this app speaks: a higher one is for a newer app.
  static const spoken = 1;
  final int version;
  final Set<String>? _can;
  bool get tooNew => version > spoken;

  bool can(String what) => _can?.contains(what) ?? true;

  @override
  String toString() => 'protocol $version, ${_can?.join(' ') ?? 'does not say what it can do'}';
}

class Bouquet {
  Bouquet(Json j)
      : file = j['file'] as String,
        name = j['name'] as String? ?? '',
        channels = j['channels'] as int? ?? 0,
        iptv = j['iptv'] as int? ?? 0;

  final String file, name;
  final int channels, iptv;

  bool get onlyIptv => channels > 0 && iptv == channels;
  String get title => tidy(name);
}

class Programme {
  Programme(Json j)
      : begin = DateTime.fromMillisecondsSinceEpoch(((j['begin'] as num) * 1000).round()),
        duration = Duration(seconds: (j['duration'] as num? ?? 0).round()),
        title = j['title'] as String? ?? '';

  static Programme? of(Object? j) => j is Json && j['begin'] is num ? Programme(j) : null;

  final DateTime begin;
  final Duration duration;
  final String title;

  DateTime get end => begin.add(duration);
  double progress(DateTime now) =>
      duration.inSeconds <= 0 ? 0 : (now.difference(begin).inSeconds / duration.inSeconds).clamp(0.0, 1.0);
}

/// A line of a favourites list: a channel, or the title of a section.
sealed class Entry {
  const Entry(this.name);
  final String name;
  String get title => tidy(name);

  static Entry of(Json j) => j['type'] == 'section' ? Section(j['name'] as String? ?? '') : Channel(j);
}

class Section extends Entry {
  const Section(super.name);
}

class Channel extends Entry {
  Channel(Json j)
      : ref = j['ref'] as String? ?? '',
        available = j['available'] == true,
        number = j['number'] as int?,
        sat = j['sat'] as int?,
        now = Programme.of(j['now']),
        _logo = j['logo'] as String?,
        _logoKnown = j.containsKey('logo'),
        super(j['name'] as String? ?? '');

  final String ref;
  final bool available;
  final int? number, sat;
  final Programme? now;
  final String? _logo; // its file in the receiver's folder
  final bool _logoKnown; // false: a BoxDeck that doesn't say

  bool get isIptv => ref.startsWith('iptv:');

  /// The satellite's position ("7.0°W"), or null.
  String? get position {
    final s = sat;
    if (s == null) return null;
    return '${((s <= 1800 ? s : 3600 - s) / 10).toStringAsFixed(1)}°${s <= 1800 ? 'E' : 'W'}';
  }

  /// Its logo's file in the receiver's folder, as the receiver says (none: it has no logo). BoxDeck 1.3.2 and older don't
  /// say: then the names it may have, the most precise first, as `_picon` in the plugin's `export.py` looks for them.
  late final List<String> logos = _logoKnown ? [?_logo] : _guesses();

  List<String> _guesses() {
    final names = <String>{};
    final f = ref.split(':').take(10).toList();
    if (!isIptv && f.length == 10) {
      names
        ..add(f.join('_').toUpperCase())
        ..add([...f.take(2), '1', ...f.skip(3)].join('_').toUpperCase());
    }
    final plain = _plain(name);
    names
      ..add(plain)
      ..add(plain.replaceFirst(RegExp(r'(fhd|uhd|hd|sd|4k)$'), ''));
    return [for (final n in names) if (n.isNotEmpty) '$n.png'];
  }

  bool matches(String query) =>
      '$number' == query || name.toLowerCase().contains(query) || (now?.title.toLowerCase().contains(query) ?? false);
}

class Quality {
  Quality(Json j) : this._(j['id'] as String, j['label'] as String? ?? '');
  const Quality._(this.id, this.label);
  static const original = Quality._('raw', 'Original');
  final String id, label;
}

const _accents = {
  'a': 'àáâãäåāăą', 'c': 'çćĉċč', 'd': 'ď', 'e': 'èéêëēĕėęě', 'g': 'ĝğġģ', 'h': 'ĥ', 'i': 'ìíîïĩīĭį', 'j': 'ĵ', 'k': 'ķ', //
  'l': 'ĺļľ', 'n': 'ñńņň', 'o': 'òóôõöōŏő', 'r': 'ŕŗř', 's': 'śŝşšș', 't': 'ţťț', 'u': 'ùúûüũūŭůűų', 'w': 'ŵ', 'y': 'ýÿŷ', 'z': 'źżž',
};
final _letters = {for (final MapEntry(:key, :value) in _accents.entries) for (final r in value.runes) r: key};

/// A channel's name as logo files write it: "Ciné+ Émotion HD" is "cineplusemotionhd".
String _plain(String name) => name
    .toLowerCase()
    .runes
    .map((r) => _letters[r] ?? String.fromCharCode(r))
    .join()
    .replaceAll('&', 'and')
    .replaceAll('+', 'plus')
    .replaceAll('*', 'star')
    .replaceAll(RegExp(r'[^a-z0-9]'), '');

final _decoration = RegExp(r'^[\s★☆|\-–—=*•_~#]+|[\s★☆|\-–—=*•_~#]+$');

/// A list's name without the stars and bars some lists are decorated with.
String tidy(String name) {
  final plain = name.replaceAll(_decoration, '').replaceAll(RegExp(r'\s+'), ' ');
  return plain.isEmpty ? name : plain;
}
