import 'package:material_ui/material_ui.dart';

import '../i18n.dart';

/// Back was pressed where it leaves the app, which takes once more.
class PressBackAgain extends StatelessWidget {
  const PressBackAgain({super.key});

  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.bottomCenter,
        child: Container(
          margin: const EdgeInsets.fromLTRB(20, 0, 20, 36),
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 13),
          decoration: BoxDecoration(color: const Color(0xFFEDF0F4), borderRadius: BorderRadius.circular(30)),
          child: Material(
            type: MaterialType.transparency,
            child: Text(tr('Press Back again to leave'), textAlign: TextAlign.center, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: Color(0xFF10151C))),
          ),
        ),
      );
}
