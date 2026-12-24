import 'package:material_ui/material_ui.dart';

import '../api.dart';
import 'theme.dart';

/// The first screen: where the receiver is.
class ConnectPage extends StatefulWidget {
  const ConnectPage({super.key, required this.address, required this.onConnected});
  final String address;
  final void Function(Uri base) onConnected;

  @override
  State<ConnectPage> createState() => _ConnectPageState();
}

class _ConnectPageState extends State<ConnectPage> {
  late final _address = TextEditingController(text: widget.address);
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    _address.dispose();
    super.dispose();
  }

  Future<void> _connect() async {
    final base = parseAddress(_address.text);
    if (base == null) return setState(() => _error = 'Type an address such as 192.168.1.20');
    setState(() {
      _busy = true;
      _error = null;
    });
    final api = BoxDeckApi(base);
    String? error;
    try {
      final session = await api.get('api/session');
      if (session['login_needed'] == true && session['logged_in'] != true) {
        error = 'This receiver asks for a password. The app can\'t log in yet: that comes next.';
      }
    } on ApiError catch (e) {
      error = e.message;
    } finally {
      api.close();
    }
    if (!mounted) return;
    if (error == null) return widget.onConnected(base);
    setState(() {
      _busy = false;
      _error = error;
    });
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        body: DecoratedBox(
          decoration: const BoxDecoration(
              gradient: RadialGradient(center: Alignment(0, -.5), radius: 1.1, colors: [Color(0xFF17233A), Look.back])),
          child: Center(
            child: SizedBox(
              width: 380,
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                const Icon(Icons.live_tv_rounded, size: 54, color: Look.accent),
                const SizedBox(height: 20),
                const Text('BoxDeck', textAlign: TextAlign.center, style: TextStyle(fontSize: 28, fontWeight: FontWeight.w700)),
                const SizedBox(height: 8),
                const Text('Your receiver\'s address on the home network', textAlign: TextAlign.center, style: TextStyle(color: Look.muted)),
                const SizedBox(height: 28),
                TextField(
                  controller: _address,
                  autofocus: true,
                  enabled: !_busy,
                  onSubmitted: (_) => _connect(),
                  textAlign: TextAlign.center,
                  decoration: InputDecoration(
                    hintText: '192.168.1.20',
                    hintStyle: const TextStyle(color: Look.faint),
                    filled: true,
                    fillColor: Look.raised,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide.none),
                  ),
                ),
                const SizedBox(height: 12),
                FilledButton(
                  onPressed: _busy ? null : _connect,
                  style: FilledButton.styleFrom(
                      minimumSize: const Size.fromHeight(48), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10))),
                  child: _busy ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2)) : const Text('Connect'),
                ),
                SizedBox(
                  height: 64,
                  child: Center(child: Text(_error ?? '', textAlign: TextAlign.center, style: const TextStyle(color: Look.bad, fontSize: 13))),
                ),
              ]),
            ),
          ),
        ),
      );
}
