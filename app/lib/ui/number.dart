import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../watch.dart';
import 'theme.dart';

const _keys = [
  (LogicalKeyboardKey.digit0, LogicalKeyboardKey.numpad0, PhysicalKeyboardKey.digit0),
  (LogicalKeyboardKey.digit1, LogicalKeyboardKey.numpad1, PhysicalKeyboardKey.digit1),
  (LogicalKeyboardKey.digit2, LogicalKeyboardKey.numpad2, PhysicalKeyboardKey.digit2),
  (LogicalKeyboardKey.digit3, LogicalKeyboardKey.numpad3, PhysicalKeyboardKey.digit3),
  (LogicalKeyboardKey.digit4, LogicalKeyboardKey.numpad4, PhysicalKeyboardKey.digit4),
  (LogicalKeyboardKey.digit5, LogicalKeyboardKey.numpad5, PhysicalKeyboardKey.digit5),
  (LogicalKeyboardKey.digit6, LogicalKeyboardKey.numpad6, PhysicalKeyboardKey.digit6),
  (LogicalKeyboardKey.digit7, LogicalKeyboardKey.numpad7, PhysicalKeyboardKey.digit7),
  (LogicalKeyboardKey.digit8, LogicalKeyboardKey.numpad8, PhysicalKeyboardKey.digit8),
  (LogicalKeyboardKey.digit9, LogicalKeyboardKey.numpad9, PhysicalKeyboardKey.digit9),
];

/// The digit of a key, of a keyboard or a remote; null for the other keys. On a French keyboard the row of digits
/// gives other signs without Shift: there it's the key's place that counts.
String? digitOf(KeyEvent e) {
  final keys = HardwareKeyboard.instance;
  if (keys.isControlPressed || keys.isAltPressed || keys.isMetaPressed) return null;
  var at = _keys.indexWhere((k) => e.logicalKey == k.$1 || e.logicalKey == k.$2);
  if (at < 0) at = _keys.indexWhere((k) => e.physicalKey == k.$3);
  return at < 0 ? null : '$at';
}

/// The number being typed, and the channel of the list it names so far: large, to be read from the sofa.
class TypedNumber extends StatelessWidget {
  const TypedNumber(this.watch, {super.key});
  final WatchController watch;

  @override
  Widget build(BuildContext context) {
    if (watch.typed.isEmpty) return const SizedBox();
    final channel = watch.named;
    return IgnorePointer(
      child: Align(
        alignment: AlignmentDirectional.topEnd,
        child: Container(
          margin: const EdgeInsets.fromLTRB(40, 56, 40, 0), // under the window's buttons
          padding: const EdgeInsets.fromLTRB(24, 12, 24, 14),
          constraints: const BoxConstraints(maxWidth: 340, minWidth: 96),
          decoration: BoxDecoration(color: const Color(0xD912161C), borderRadius: BorderRadius.circular(14)),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.end, children: [
            Text(watch.typed, style: const TextStyle(fontSize: 48, height: 1.15, fontWeight: FontWeight.w700, fontFeatures: [FontFeature.tabularFigures()])),
            if (channel != null) Line(channel.title, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600, color: Look.muted)),
          ]),
        ),
      ),
    );
  }
}
