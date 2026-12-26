import 'package:material_ui/material_ui.dart';

import '../models.dart';
import 'theme.dart';

/// The channel's logo from the server, or its initials on a colour of its own.
class ChannelLogo extends StatefulWidget {
  const ChannelLogo(this.channel, this.base, {super.key, this.width = 58, this.height = 38});
  final Channel channel;
  final Uri base;
  final double width, height;

  @override
  State<ChannelLogo> createState() => _ChannelLogoState();
}

class _ChannelLogoState extends State<ChannelLogo> {
  static final Set<String> _missing = {}; // logos the server doesn't have: not asked for again

  @override
  Widget build(BuildContext context) {
    final logo = Uri.tryParse(widget.channel.logo ?? ''), url = '${widget.base.resolveUri(logo ?? Uri())}';
    return Container(
      width: widget.width,
      height: widget.height,
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(color: Look.raised, borderRadius: BorderRadius.circular(8)),
      child: logo == null || '$logo'.isEmpty || _missing.contains(url)
          ? _initials()
          : Padding(
              padding: const EdgeInsets.all(4),
              // the key: without it, the next channel is given the error of the one before
              child: Image.network(url, key: ValueKey(url), fit: BoxFit.contain, cacheWidth: 200, errorBuilder: (_, error, _) {
                if (error is! NetworkImageLoadException || error.statusCode != 404) return _initials(); // not reached: may exist
                if (_missing.add(url)) {
                  WidgetsBinding.instance.addPostFrameCallback((_) {
                    if (mounted) setState(() {});
                  });
                }
                return const SizedBox();
              }),
            ),
    );
  }

  Widget _initials() {
    final words = tidy(widget.channel.name).split(RegExp(r'[^\p{L}\p{N}]+', unicode: true)).where((w) => w.isNotEmpty).toList();
    final text = words.isEmpty
        ? '·'
        : words.length == 1 || RegExp(r'^\d').hasMatch(words.first)
            ? String.fromCharCodes(words.first.runes.take(3))
            : words.take(2).map((w) => String.fromCharCode(w.runes.first)).join();
    final hue = widget.channel.name.runes.fold(7, (h, c) => (h * 31 + c) % 360).toDouble();
    return DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [HSLColor.fromAHSL(1, hue, .34, .30).toColor(), HSLColor.fromAHSL(1, (hue + 25) % 360, .38, .19).toColor()],
        ),
      ),
      child: Center(
        child: Text(text.toUpperCase(),
            style: TextStyle(fontSize: widget.height * .36, fontWeight: FontWeight.w700, color: const Color(0xE6FFFFFF), letterSpacing: .3)),
      ),
    );
  }
}
