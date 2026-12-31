import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../models.dart';
import '../trace.dart' show appVersion;

/// The page's colours (web/watch.html), a little deeper so the picture stands out.
abstract final class Look {
  static const back = Color(0xFF0B0E12), panel = Color(0xFF12161C), raised = Color(0xFF1A1F27), hover = Color(0xFF20262F);
  static const line = Color(0xFF222932), ink = Color(0xFFEDF0F4), muted = Color(0xFF8E97A6), faint = Color(0xFF5E6775);
  static const accent = Color(0xFF5B9BFF), selected = Color(0xFF1C2B44), web = Color(0xFF4FD1B5), bad = Color(0xFFFF7B72);

  /// The line a television's remote is on.
  static const chosen = Color(0xFF2B5BB0);

  /// [tv]: what the remote is on must be seen from the sofa.
  static ThemeData theme({bool tv = false}) {
    final button = tv
        ? ButtonStyle(overlayColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const Color(0x803B7BE8) : null))
        : null;
    final scheme = ColorScheme.fromSeed(seedColor: accent, brightness: Brightness.dark)
        .copyWith(primary: accent, surface: panel, onSurface: ink, error: bad);
    return ThemeData(
      colorScheme: scheme,
      scaffoldBackgroundColor: back,
      fontFamily: 'Segoe UI Variable Text',
      fontFamilyFallback: const ['Segoe UI', 'Roboto', 'Segoe UI Historic', 'Ebrima', 'Segoe UI Symbol'],
      splashFactory: NoSplash.splashFactory,
      hoverColor: hover,
      focusColor: tv ? chosen : const Color(0xFF2A3A57),
      textButtonTheme: TextButtonThemeData(style: button),
      iconButtonTheme: IconButtonThemeData(style: button),
      outlinedButtonTheme: OutlinedButtonThemeData(style: button),
      scrollbarTheme: ScrollbarThemeData(
        thickness: const WidgetStatePropertyAll(6),
        radius: const Radius.circular(3),
        thumbColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.hovered) ? faint : const Color(0xFF323A46)),
      ),
      tooltipTheme: TooltipThemeData(
        waitDuration: const Duration(milliseconds: 500),
        decoration: BoxDecoration(color: const Color(0xFF2A313C), borderRadius: BorderRadius.circular(6)),
        textStyle: const TextStyle(color: ink, fontSize: 12.5),
      ),
    );
  }
}

/// The direction of a name, by its first letter: Arabic names start at the right.
TextDirection directionOf(String text) {
  for (final c in text.runes) {
    if (c >= 0x590 && c <= 0x8FF || c >= 0xFB1D && c <= 0xFEFC) return TextDirection.rtl;
    if (c >= 0x41 && c <= 0x5A || c >= 0x61 && c <= 0x7A || c >= 0xC0 && c < 0x590 || c >= 0x2D30 && c <= 0x2D7F) return TextDirection.ltr;
  }
  return TextDirection.ltr;
}

/// One line of text in its own direction, always on the side where the screen's lines start.
class Line extends StatelessWidget {
  const Line(this.text, {super.key, this.style});
  final String text;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) => Text(text,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      textDirection: directionOf(text),
      textAlign: rtl ? TextAlign.right : TextAlign.left,
      style: style);
}

/// Which version this is, small, under the app's name.
class VersionLine extends StatelessWidget {
  const VersionLine({super.key, this.align});
  final TextAlign? align;

  @override
  Widget build(BuildContext context) =>
      Text(appVersion, textAlign: align, style: const TextStyle(color: Look.faint, fontSize: 10, height: 1.2, fontWeight: FontWeight.w400));
}

/// How this app draws what the server names, for a list or a channel. [color]: its own, if it has one.
({IconData icon, Color? color}) drawn(String name) => switch (name) {
      'satellite' => (icon: Icons.satellite_alt_rounded, color: null),
      'cable' => (icon: Icons.cable_rounded, color: null),
      'antenna' => (icon: Icons.settings_input_antenna_rounded, color: null),
      'radio' => (icon: Icons.radio_rounded, color: null),
      'web' => (icon: Icons.public_rounded, color: Look.web),
      ChannelList.star => (icon: Icons.star_rounded, color: favouriteColor),
      _ => (icon: Icons.tv_rounded, color: null), // not said, or newer than this app
    };

const favouriteColor = Color(0xFFF2C14E);

/// On a channel that is among the favourites.
class FavouriteMark extends StatelessWidget {
  const FavouriteMark({super.key, this.size = 16});
  final double size;

  @override
  Widget build(BuildContext context) => Padding(padding: const EdgeInsetsDirectional.only(start: 8), child: Icon(Icons.star_rounded, size: size, color: favouriteColor));
}

/// Where a channel comes from, in the server's words: "IPTV", a satellite's position.
class SourceBadge extends StatelessWidget {
  SourceBadge(this.text, String icon, {super.key}) : color = drawn(icon).color ?? Look.muted;
  final String text;
  final Color color;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
        decoration: BoxDecoration(color: color.withValues(alpha: .13), borderRadius: BorderRadius.circular(5)),
        child: Text(text, style: TextStyle(color: color, fontSize: 10.5, fontWeight: FontWeight.w600, height: 1.3)),
      );
}

/// For logs and fingerprints.
const mono = TextStyle(fontFamily: 'Consolas', fontFamilyFallback: ['monospace']);

/// How far a programme is.
class ProgressLine extends StatelessWidget {
  const ProgressLine(this.value, {super.key, this.height = 3});
  final double value, height;

  @override
  Widget build(BuildContext context) => ClipRRect(
        borderRadius: BorderRadius.circular(height),
        child: LinearProgressIndicator(value: value, minHeight: height, backgroundColor: const Color(0x26FFFFFF), color: Look.accent),
      );
}

String clock(DateTime t) => '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';
