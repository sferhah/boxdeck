import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import 'theme.dart';
import 'window.dart';

/// What the app keeps and sends. The stores want it to be found in the app too.
const privacyPage = 'https://github.com/sferhah/boxdeck/blob/main/PRIVACY.md';

/// As a person types it, where it can't be opened.
final privacyAddress = privacyPage.replaceFirst('https://', '');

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
