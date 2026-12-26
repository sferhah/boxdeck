import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../i18n.dart';
import '../trace.dart';
import '../watch.dart';
import 'theme.dart';

/// The log under the picture: the app's half on screen, both halves with "Copy log".
class LogPanel extends StatefulWidget {
  const LogPanel(this.watch, {super.key, this.copy = true});
  final WatchController watch;

  /// A television has nowhere to paste it.
  final bool copy;

  @override
  State<LogPanel> createState() => _LogPanelState();
}

class _LogPanelState extends State<LogPanel> {
  late final Timer _timer = Timer.periodic(const Duration(seconds: 1), (_) => setState(() {}));
  String _said = '';

  @override
  void initState() {
    super.initState();
    _timer;
  }

  @override
  void dispose() {
    _timer.cancel();
    super.dispose();
  }

  Future<void> _copy() async {
    final server = await widget.watch.api.watchLog();
    await Clipboard.setData(ClipboardData(text: appLog.report(widget.watch.api.base.host, server)));
    if (!mounted) return;
    setState(() => _said = tr('Copied'));
    Timer(const Duration(seconds: 4), () => mounted ? setState(() => _said = '') : null);
  }

  @override
  Widget build(BuildContext context) {
    final lines = appLog.lines.toList().reversed.toList();
    return Container(
      height: 170,
      margin: const EdgeInsets.only(top: 14),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(color: Look.panel, borderRadius: BorderRadius.circular(10)),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (widget.copy) SizedBox(
          width: 118,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            FilledButton.tonal(onPressed: _copy, child: Text(tr('Copy log'))),
            const SizedBox(height: 8),
            Text(_said.isNotEmpty ? _said : appLog.crashed.isEmpty ? '' : tr('Includes the last run, which stopped by itself'),
                style: const TextStyle(fontSize: 11.5, color: Look.muted)),
          ]),
        ),
        if (widget.copy) const SizedBox(width: 12),
        Expanded(
          child: ListView.builder(
            itemCount: lines.length,
            itemBuilder: (_, i) => Text(lines[i], textDirection: TextDirection.ltr, style: mono.copyWith(fontSize: 11, height: 1.45, color: const Color(0xFFB4BCC9))),
          ),
        ),
      ]),
    );
  }
}
