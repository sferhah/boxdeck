/// The app's texts in this device's language: the first of its languages that `lang/` has. The English text is the key, and
/// what shows where there is no translation. `python tools/i18n.py --app` says what is missing.
library;

import 'dart:convert';
import 'dart:ui' show Locale, PlatformDispatcher;

import 'package:flutter/services.dart';

import 'models.dart' show Json;

String language = 'en';
Map<String, Object?> _texts = const {};

/// Whether the screens go from right to left.
bool get rtl => language == 'ar' || language == 'fa';

/// For Flutter's own words (Copy, Paste) and the direction: it has no Kabyle.
Locale get locale => Locale(language == 'kab' ? 'fr' : language);

/// Reads the texts, before the first screen. A file without its name isn't finished: left out. Whether the language changed.
Future<bool> loadTexts([List<String>? wanted]) async {
  var found = 'en';
  Map<String, Object?> texts = const {};
  for (final code in wanted ?? [for (final l in PlatformDispatcher.instance.locales) l.languageCode]) {
    if (code == 'en') break;
    try {
      final file = jsonDecode(await rootBundle.loadString('lang/$code.json', cache: false)) as Json;
      if (file['name'] == '') continue;
      texts = file['texts'] as Json;
      found = code;
      break;
    } on Object {
      continue; // no such language
    }
  }
  final changed = found != language;
  language = found;
  _texts = texts;
  return changed;
}

/// A text of the app, whole: "The server can't be reached at {0}", with its values. Always a plain string between quotes: the
/// tool finds them that way.
String tr(String text, [List<Object?> values = const []]) {
  final found = _texts[text];
  return (found is String && found.isNotEmpty ? found : text).replaceAllMapped(RegExp(r'\{(\d+)\}'), (m) {
    final value = '${values[int.parse(m[1]!)]}';
    // an address or a name in Latin letters keeps its own order inside an Arabic sentence
    return rtl ? '\u2068$value\u2069' : value;
  });
}
