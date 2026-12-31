/// What BoxDeck's API answers, as the app uses it.
library;

import 'i18n.dart';

typedef Json = Map<String, dynamic>;

/// What the server says it is and can do (docs/PROTOCOL.md).
class Abilities {
  /// Before it is asked.
  const Abilities.unknown() : version = spoken, versionMin = spoken, _can = const {};
  Abilities(Json session)
      : version = session['api_version'] as int? ?? 0,
        versionMin = session['api_version_min'] as int? ?? session['api_version'] as int? ?? 0,
        _can = {...?(session['capabilities'] as List?)?.whereType<String>()};

  /// The protocol this app speaks, and the oldest it accepts from a server. 2: the addresses under api/watch/.
  static const spoken = 2, oldest = 2;

  /// The protocol the server speaks, and the oldest it accepts from an app.
  final int version, versionMin;
  final Set<String> _can;

  /// The newer of the two decides: it is the one that knows the other.
  bool get serverTooOld => version < oldest;
  bool get appTooOld => versionMin > spoken;
  bool get understood => !serverTooOld && !appTooOld;

  bool can(String what) => _can.contains(what);

  @override
  String toString() => 'protocol $version, ${_can.join(' ')}';
}

class ChannelList {
  ChannelList(Json j)
      : id = j['id'] as String,
        name = j['name'] as String? ?? '',
        channels = j['channels'] as int? ?? 0,
        _numbers = [...?(j['numbers'] as List?)?.whereType<int>()],
        icon = j['icon'] as String? ?? '';

  /// The person's own, kept on this device.
  ChannelList.favourites(this.id, this.channels)
      : name = tr('My favourites'),
        _numbers = const [],
        icon = star;

  /// The icon of that list: the app's own, no server names it.
  static const star = 'app:star';

  final String id, name;
  final int channels;

  /// The first and the last number of its channels.
  final List<int> _numbers;

  /// Whether the channel with this number can be in it.
  bool holds(int number) => _numbers.length == 2 && number >= _numbers.first && number <= _numbers.last;

  /// What to draw beside it, by name.
  final String icon;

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
        now = Programme.of(j['now']),
        icon = j['icon'] as String? ?? '',
        badge = j['badge'] as String?,
        qualities = {...?(j['qualities'] as List?)?.whereType<String>()},
        stream = j['stream'] as String? ?? '',
        kind = j['kind'] as String?,
        logo = j['logo'] as String?,
        super(j['name'] as String? ?? '');

  /// The same at another place of another list; a programme that is over isn't on any more.
  Channel.at(this.number, Channel c)
      : ref = c.ref,
        available = c.available,
        now = c.now?.end.isAfter(DateTime.now()) ?? false ? c.now : null,
        icon = c.icon,
        badge = c.badge,
        qualities = c.qualities,
        stream = c.stream,
        kind = c.kind,
        logo = c.logo,
        super(c.name);

  /// What a favourite is shown and opened with before the server is asked.
  Json get saved => {'ref': ref, 'name': name, 'available': true, 'icon': icon, 'badge': badge, 'qualities': [...qualities], 'stream': stream, 'kind': kind, 'logo': logo};

  final String ref;
  final bool available;
  final int? number;
  final Programme? now;

  /// What to draw for it, by name, and the word that says where it comes from.
  final String icon;
  final String? badge;

  /// What can be chosen for it, by name.
  final Set<String> qualities;

  /// Where to open it, on the server, and what comes from there ("ts", "hls"...); null: the server has to be asked.
  final String stream;
  final String? kind;

  /// Its logo's address, on the server or whole, if it has one.
  final String? logo;

  bool matches(String query) =>
      '$number' == query || name.toLowerCase().contains(query) || (now?.title.toLowerCase().contains(query) ?? false);
}

class Quality {
  Quality(Json j) : this._(j['id'] as String, j['label'] as String? ?? '');
  const Quality._(this.id, this.label);
  static Quality get original => Quality._('raw', tr('Original'));
  final String id, label;
}

final _decoration = RegExp(r'^[\s★☆|\-–—=*•_~#]+|[\s★☆|\-–—=*•_~#]+$');

/// A list's name without the stars and bars some lists are decorated with.
String tidy(String name) {
  final plain = name.replaceAll(_decoration, '').replaceAll(RegExp(r'\s+'), ' ');
  return plain.isEmpty ? name : plain;
}
