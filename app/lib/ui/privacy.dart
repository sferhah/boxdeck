import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import 'privacy_code.dart';
import 'theme.dart';
import 'window.dart';

/// What the app keeps and sends. The stores want it to be found in the app too.
const privacyPage = 'https://github.com/sferhah/boxdeck/blob/main/PRIVACY.md';

/// As a person types it, where it can't be opened.
final privacyAddress = privacyPage.replaceFirst('https://', '');

/// On a television, which mostly has no browser: the page's address for a phone, as a QR code and in letters.
class PrivacyPanel extends StatelessWidget {
  const PrivacyPanel({super.key});

  @override
  Widget build(BuildContext context) => Row(children: [
        Container(
          color: Colors.white,
          padding: const EdgeInsets.all(16), // a code needs 4 of its squares of white around it
          child: CustomPaint(size: Size.square(privacyCode.length * 4), painter: const _Code()),
        ),
        const SizedBox(width: 20),
        Expanded(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Text(tr('Scan this code with your phone, or type this address in a browser:'), style: const TextStyle(fontSize: 15, height: 1.35)),
            const SizedBox(height: 10),
            Text(privacyAddress,
                textDirection: TextDirection.ltr,
                textAlign: rtl ? TextAlign.right : TextAlign.left,
                style: const TextStyle(fontSize: 14, color: Look.accent, fontWeight: FontWeight.w600)),
          ]),
        ),
      ]);
}

class _Code extends CustomPainter {
  const _Code();

  @override
  void paint(Canvas canvas, Size size) {
    final side = size.width / privacyCode.length, dark = Path();
    for (final (y, row) in privacyCode.indexed) {
      for (var x = 0; x < row.length; x++) {
        if (row[x] == '#') dark.addRect(Rect.fromLTWH(x * side, y * side, side, side));
      }
    }
    canvas.drawPath(dark, Paint()..isAntiAlias = false); // no pale lines between the squares
  }

  @override
  bool shouldRepaint(_Code old) => false;
}

/// Under the lists: opens the page in the browser, or says its address where there is none.
class PrivacyLink extends StatefulWidget {
  const PrivacyLink({super.key});

  @override
  State<PrivacyLink> createState() => _PrivacyLinkState();
}

class _PrivacyLinkState extends State<PrivacyLink> {
  bool _address = false;

  Future<void> _open() async {
    final opened = await AppWindow.browse(privacyPage);
    if (mounted) setState(() => _address = !opened);
  }

  @override
  Widget build(BuildContext context) => InkWell(
        onTap: _open,
        child: Container(
          constraints: BoxConstraints(minHeight: touch ? 48 : 34),
          padding: const EdgeInsetsDirectional.fromSTEB(20, 4, 14, 8),
          child: Row(children: [
            const SizedBox(width: 20, child: Icon(Icons.privacy_tip_outlined, color: Look.faint, size: 16)),
            const SizedBox(width: 12),
            Expanded(child: Text(_address ? privacyAddress : tr('Privacy'), style: const TextStyle(fontSize: 12, color: Look.muted))),
          ]),
        ),
      );
}
