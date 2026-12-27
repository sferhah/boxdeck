import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../updates.dart';
import 'theme.dart';
import 'window.dart';

/// Says that a newer version is published, over any screen, under the window's buttons. It never takes the keyboard.
class UpdateCard extends StatelessWidget {
  const UpdateCard(this.updates, {super.key, required this.child});
  final Updates updates;
  final Widget child;

  @override
  Widget build(BuildContext context) => Stack(fit: StackFit.expand, children: [
        child,
        PositionedDirectional(
          top: WindowBar.height + 8,
          end: 20,
          child: ValueListenableBuilder(
            valueListenable: updates,
            builder: (_, update, _) => update == null ? const SizedBox.shrink() : ExcludeFocus(child: _card(update)),
          ),
        ),
      ]);

  Widget _card(Update update) => Material(
        color: Look.raised,
        elevation: 6,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: Look.line)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 380),
          child: Padding(
            padding: const EdgeInsetsDirectional.fromSTEB(16, 12, 8, 6),
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(mainAxisSize: MainAxisSize.min, children: [
                const Icon(Icons.system_update_rounded, size: 20, color: Look.accent),
                const SizedBox(width: 10),
                Flexible(child: Text(tr('BoxDeck TV {0} is available', [update.version]), style: const TextStyle(color: Look.ink, fontSize: 14))),
                const SizedBox(width: 8),
              ]),
              const SizedBox(height: 4),
              Wrap(children: [
                TextButton(onPressed: () => unawaited(updates.get()), child: Text(tr('Get it'))),
                TextButton(onPressed: updates.later, child: Text(tr('Later'), style: const TextStyle(color: Look.muted))),
              ]),
            ]),
          ),
        ),
      );
}
