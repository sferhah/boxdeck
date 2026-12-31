import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../find.dart';
import '../i18n.dart';
import '../logins.dart';
import 'press_back_again.dart';
import 'theme.dart';
import 'window.dart';

/// Those known here, one click each. For another one: the server, then who watches.
enum _Step { known, server, user }

/// Who watches, and on which server.
class ConnectPage extends StatefulWidget {
  const ConnectPage(this.logins, {super.key, this.again, required this.onConnected, this.find = findServers});
  final Logins logins;

  /// Whom the server turned away (the login ended, its certificate changed): connects at once, to ask what is missing.
  final Place? again;
  final void Function(Place place) onConnected;
  final Finder find;

  @override
  State<ConnectPage> createState() => _ConnectPageState();
}

class _ConnectPageState extends State<ConnectPage> {
  final _address = TextEditingController(), _user = TextEditingController(), _password = TextEditingController();

  /// Where a remote starts, and where Enter goes. (autofocus does nothing while the screen before still has the focus.)
  /// One each: a line that takes over a focus it didn't see coming isn't highlighted.
  final _firstFocus = FocusNode(), _foundFocus = FocusNode(), _addressFocus = FocusNode();
  final _changeFocus = FocusNode(), _userFocus = FocusNode(), _passwordFocus = FocusNode(), _connectFocus = FocusNode();

  /// The button that shows the password. With a remote it is beside the field, on its side only: up and down go through the fields.
  final _eyeFocus = FocusNode(skipTraversal: tv);

  /// The buttons that forget, beside each of those known: on the right of their line only, so that nobody meets one on the way.
  final _forgetFocus = <Place, FocusNode>{};
  bool _shown = false;
  String? _error;
  bool _busy = false;

  /// On a television: the field being written, with the keyboard on the screen. The arrows only go through the others.
  TextEditingController? _writing;
  _Opening? _opening;
  late _Step _step = widget.logins.places.isEmpty ? _Step.server : _Step.known;

  /// Whether there is a page to go back to: with Back, else with its arrow or Esc.
  bool get _returns => _certificate != null || _step == _Step.user || _step == _Step.server && widget.logins.places.isNotEmpty;

  /// Back was pressed: once more leaves the app.
  bool _leaving = false;
  Timer? _stay;

  /// The servers of this network; [_looking]: there may be more, null before it was looked for.
  final _found = <Uri>[];
  bool? _looking;

  /// The server chosen: whoever is typed is one of its users.
  Uri? _server;

  /// Nobody chose yet: the only server there is needs no choice.
  bool _untouched = true;

  /// The fingerprint of a certificate to accept or not, in place of the address, and whose it is; [_resume]: then connects, as was asked.
  String? _certificate;
  Uri? _asked;
  Place? _resume;

  /// Whether the address typed is being asked, and why it won't do.
  bool _checking = false;
  String? _wrong;
  int _check = 0;

  @override
  void initState() {
    super.initState();
    HardwareKeyboard.instance.addHandler(_otherKey);
    final again = widget.again;
    if (tv) _then(_start);
    if (tv) _connectFocus.addListener(_offTheBorder);
    if (_step == _Step.server && again == null) unawaited(_look());
    if (again != null) WidgetsBinding.instance.addPostFrameCallback((_) => _connect(again));
  }

  @override
  void dispose() {
    _stay?.cancel();
    _opening?.cancel();
    HardwareKeyboard.instance.removeHandler(_otherKey);
    for (final c in [_address, _user, _password, _firstFocus, _foundFocus, _addressFocus, _changeFocus, _userFocus, _passwordFocus, _connectFocus, _eyeFocus, ..._forgetFocus.values]) {
      c.dispose();
    }
    super.dispose();
  }

  /// Once what was just asked for is on the screen.
  void _then(VoidCallback act) => WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? act() : null);

  /// Where a remote starts.
  void _start() => (_step == _Step.known ? _firstFocus : _found.isEmpty ? _addressFocus : _foundFocus).requestFocus();

  // ---------------------------------------------------------------- the server

  Future<void> _look() async {
    if (_looking != null) return;
    _looking = true;
    await widget.find((base) {
      if (!mounted) return;
      setState(() => _found.add(base));
      final waiting = tv && _step == _Step.server && _certificate == null && _found.length == 1 && _address.text.isEmpty && _writing == null;
      if (waiting) _then(_foundFocus.requestFocus);
    }, stop: () => !mounted, known: [for (final p in widget.logins.places) p.base]);
    if (!mounted) return;
    setState(() => _looking = false);
    _onlyOne();
  }

  /// The search is over: with one server only there is nothing to choose.
  void _onlyOne() {
    final waiting = _untouched && _looking == false && _step == _Step.server && !_checking && _certificate == null && _address.text.isEmpty && _writing == null;
    if (waiting && _found.length == 1) _toUser(_found.single);
  }

  /// To the page of the server, from the one of its user.
  void _toServer() {
    final server = _server;
    setState(() {
      _step = _Step.server;
      _shown = false;
      _error = _wrong = _certificate = null;
      _resume = null;
      _writing = null;
      _password.clear(); // it is for the server that was chosen
      if (server != null && !_found.contains(server) && _address.text.isEmpty) _address.text = _written(server);
    });
    unawaited(_look());
    if (tv) return _then(_start);
    if (touch) return; // the keyboard would hide the rest
    _then(() {
      _addressFocus.requestFocus();
      _address.selection = TextSelection(baseOffset: 0, extentOffset: _address.text.length);
    });
  }

  static String _written(Uri base) => base.isScheme('https') ? 'https://${Place(base).host}' : Place(base).host;

  /// To the page of the user; [typed]: with the keyboard, which stays.
  void _toUser(Uri base, {bool typed = false}) {
    setState(() {
      if (base != _server) _password.clear();
      _server = base;
      _step = _Step.user;
      _untouched = _checking = false;
      _error = _wrong = _certificate = null;
      _writing = null;
      _check++;
    });
    _then(() {
      if (tv && !typed && widget.logins.places.isEmpty) { // often there is nothing else to say
        _connectFocus.requestFocus();
        final button = _connectFocus.context;
        if (button != null) unawaited(Scrollable.ensureVisible(button, alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtEnd));
        return;
      }
      if (touch && !tv && !typed) return;
      _userFocus.requestFocus();
      if (tv && typed) _write(_user, _userFocus.context!);
    });
  }

  /// Asks the address typed whether a server is there: then it is chosen.
  Future<void> _ask({bool typed = false}) async {
    final base = parseAddress(_address.text), check = ++_check;
    if (base == null) {
      return setState(() {
        _checking = false;
        _wrong = tr('Type an address such as 192.168.1.20');
      });
    }
    setState(() {
      _checking = true;
      _wrong = null;
    });
    final api = widget.logins.api(Place(base));
    String? wrong, certificate;
    try {
      await api.session();
    } on ApiError catch (e) {
      wrong = e.message;
      certificate = e.certificate;
    } finally {
      api.close();
    }
    if (!mounted || check != _check) return; // another address was typed meanwhile, or another page opened
    if (wrong == null) return _toUser(base, typed: typed);
    setState(() {
      _checking = false;
      _wrong = wrong;
      _certificate = certificate;
      _asked = base;
      _resume = null;
    });
    if (certificate != null) _question();
  }

  /// A certificate is asked about. On a computer Enter would accept it unread: Tab goes to that button.
  void _question() => touch || tv ? null : _then(_changeFocus.requestFocus);

  void _edited(TextEditingController text) {
    if (text != _address) {
      if (_error != null) setState(() => _error = null);
      return;
    }
    _check++;
    setState(() {
      _wrong = null;
      _checking = false;
    });
  }

  // ---------------------------------------------------------------- who

  Future<void> _submit() async => _busy ? null : await _connect(Place(_server!, _user.text.trim()), _password.text);

  /// OK or Enter, a field was written: the next one is, and only the password connects. The address first has to answer.
  Future<void> _next(TextEditingController text) async {
    setState(() => _writing = null);
    if (text == _password) return _submit();
    if (text == _address) return _ask(typed: true);
    _then(() {
      _passwordFocus.requestFocus();
      if (tv) _write(_password, _passwordFocus.context!); // a phone's keyboard is open already
    });
  }

  /// Opens the keyboard. A television's covers the lower half and doesn't say so (Google TV's gives no height): the field goes to the top.
  void _write(TextEditingController text, BuildContext field) {
    if (appleTv) return; // OK opens its keyboard, over the whole screen
    _keepCursor(text);
    setState(() => _writing = text);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (field.mounted) Scrollable.ensureVisible(field, alignment: .1, duration: const Duration(milliseconds: 160));
    });
  }

  /// "Connect" is the last thing of a page that is just too high in some languages: not on the lower border, which some televisions cut.
  void _offTheBorder() => WidgetsBinding.instance.addPostFrameCallback((_) {
        final button = _connectFocus.context;
        if (!mounted || button == null || !button.mounted || !_connectFocus.hasFocus) return;
        final box = button.findRenderObject()! as RenderBox, scroll = Scrollable.of(button).position;
        final over = box.localToGlobal(Offset(0, box.size.height)).dy - MediaQuery.sizeOf(context).height * .94;
        if (over > 0) scroll.jumpTo((scroll.pixels + over).clamp(0, scroll.maxScrollExtent));
      });

  Future<void> _trust(String fingerprint) async {
    final resume = _resume;
    await widget.logins.trust(_asked!, fingerprint);
    if (!mounted) return;
    setState(() {
      _certificate = _wrong = _resume = null;
      if (resume != null) _step = _Step.user;
    });
    if (resume != null) return _connect(resume, _password.text);
    await _ask();
    if (mounted && tv && _step == _Step.server && _certificate == null) _then(_addressFocus.requestFocus); // the button is gone
  }

  Future<void> _connect(Place place, [String password = '']) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final api = widget.logins.api(place);
    String? error, certificate;
    var ask = false;
    try {
      ask = await api.loginNeeded();
      if (password.isNotEmpty) { // checked even where none is asked: a wrong one must not seem right
        await api.login(password);
        await widget.logins.save(place, api.token!);
        ask = false;
      } else if (ask) {
        error = place.user.isEmpty ? tr('Type the password of this server') : tr('Type the password of {0}', [place.user]);
      }
    } on ApiError catch (e) {
      error = e.message;
      certificate = e.certificate;
      ask = e.status == 403;
    } finally {
      api.close();
    }
    if (!mounted) return;
    if (error == null) return widget.onConnected(place);
    setState(() {
      _busy = false;
      _error = certificate == null ? error : null;
      if (ask || certificate != null) {
        _step = certificate == null ? _Step.user : _Step.server;
        _untouched = false;
        _server = place.base;
        _user.text = place.user;
      }
      if (certificate != null) {
        _certificate = certificate;
        _wrong = error;
        _asked = place.base;
        _resume = place;
      }
    });
    if (certificate != null) _question();
    if (ask) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        _passwordFocus.requestFocus();
        _password.selection = TextSelection(baseOffset: 0, extentOffset: _password.text.length);
      });
    }
  }

  /// One press too many is soon made.
  Future<bool> _sure(Place p) async {
    Widget button(String text, bool answer, {bool first = false}) => Builder(
        builder: (context) => FilledButton(
              autofocus: first,
              onPressed: () => Navigator.pop(context, answer),
              style: ButtonStyle(
                backgroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? Look.chosen : Look.raised),
                foregroundColor: const WidgetStatePropertyAll(Colors.white),
                side: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Colors.white, width: 2.5) : null),
                shape: WidgetStatePropertyAll(RoundedRectangleBorder(borderRadius: BorderRadius.circular(10))),
                minimumSize: const WidgetStatePropertyAll(Size.fromHeight(46)),
              ),
              child: Text(text, textAlign: TextAlign.center),
            ));
    return await showDialog<bool>(
          context: context,
          builder: (_) => Dialog(
            backgroundColor: Look.back,
            child: SizedBox(
              width: 400,
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  Text(tr('Log out and forget {0}?', [p.user.isEmpty ? p.host : p.user]), textAlign: TextAlign.center, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
                  const SizedBox(height: 22),
                  button(tr('Cancel'), false, first: true),
                  const SizedBox(height: 8),
                  button(tr('Log out and forget'), true),
                ]),
              ),
            ),
          ),
        ) ??
        false;
  }

  Future<void> _forget(Place place) async {
    if (!await _sure(place) || !mounted) return;
    setState(() => _busy = true);
    await widget.logins.forget(place);
    if (!mounted) return;
    setState(() {
      _busy = false;
      if (widget.logins.places.isEmpty) _step = _Step.server;
      _untouched = true;
    });
    if (_step == _Step.server) {
      unawaited(_look());
      _onlyOne(); // looked for before
    }
    if (tv && _step != _Step.user) _then(_start); // the button is gone
  }

  Widget _field(TextEditingController text, String label, String hint, {bool secret = false, required FocusNode focus, Widget? button}) {
    final field = _box(text, label, hint, secret, focus, tv ? null : button);
    if (!tv || button == null) return field;
    return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Expanded(child: field),
      Padding(padding: const EdgeInsetsDirectional.only(start: 6, top: 4), child: button),
    ]);
  }

  Widget _box(TextEditingController text, String label, String hint, bool secret, FocusNode focus, Widget? button) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: _remote(text, TextField(
          controller: text,
          textDirection: text == _user ? null : TextDirection.ltr, // an address in an Arabic screen too
          focusNode: focus,
          readOnly: tv && !appleTv && _writing != text,
          autofocus: text == _address && !touch && !tv, // a phone's keyboard would hide the rest
          enabled: !_busy,
          obscureText: secret && !_shown,
          enableSuggestions: false,
          autocorrect: false,
          onChanged: (_) => _edited(text),
          textInputAction: !tv && text != _password ? TextInputAction.next : null,
          onEditingComplete: tv || text != _password ? text.clearComposing : null, // the remote, or the keyboard, stays on the field
          onSubmitted: (_) => _next(text),
          decoration: InputDecoration(
            labelText: label,
            floatingLabelBehavior: FloatingLabelBehavior.always, // inside an empty field it looks typed
            hintText: hint,
            hintTextDirection: rtl ? TextDirection.rtl : null,
            hintStyle: const TextStyle(color: Look.faint),
            suffixIcon: button,
            filled: true,
            fillColor: Look.raised,
            border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide.none),
            focusedBorder: tv ? OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: const BorderSide(color: Look.accent, width: 2.5)) : null,
          ),
        )),
      );

  Widget _eye() => IconButton(
      focusNode: _eyeFocus,
      onPressed: _busy ? null : () => setState(() => _shown = !_shown),
      tooltip: _shown ? tr('Hide the password') : tr('Show the password'),
      icon: Icon(_shown ? Icons.visibility_off_rounded : Icons.visibility_rounded, size: 20),
      color: Look.muted);

  /// A field takes the arrows for itself: with a remote one would never leave it.
  Widget _remote(TextEditingController text, Widget field) {
    if (!tv) return field;
    return Builder(builder: (context) => _withArrows(context, text, field));
  }

  Widget _withArrows(BuildContext context, TextEditingController text, Widget field) {
    void write() => _write(text, context);
    return Focus(
      canRequestFocus: false,
      skipTraversal: true,
      onKeyEvent: (_, e) => _letter(text, e),
      onFocusChange: (on) => !on && _writing == text ? setState(() => _writing = null) : null,
      child: CallbackShortcuts(bindings: {
        const SingleActivator(LogicalKeyboardKey.arrowDown): () => FocusScope.of(context).nextFocus(),
        const SingleActivator(LogicalKeyboardKey.arrowUp): () => FocusScope.of(context).previousFocus(),
        if (text == _password) SingleActivator(rtl ? LogicalKeyboardKey.arrowLeft : LogicalKeyboardKey.arrowRight): _eyeFocus.requestFocus,
        if (appleTv) ...{} else if (_writing != text) ...{
          const SingleActivator(LogicalKeyboardKey.select): write,
          const SingleActivator(LogicalKeyboardKey.enter): write,
          const SingleActivator(LogicalKeyboardKey.gameButtonA): write,
          for (final side in [LogicalKeyboardKey.arrowLeft, LogicalKeyboardKey.arrowRight]) SingleActivator(side): () {}, // its cursor isn't shown
        } else ...{ // the keyboard takes OK for itself: it was put away with Back
          const SingleActivator(LogicalKeyboardKey.select): () => _keyboardAgain(text),
          const SingleActivator(LogicalKeyboardKey.gameButtonA): () => _keyboardAgain(text),
        },
      }, child: field),
    );
  }

  /// Apple TV gives a real keyboard's letters to a field only while its own keyboard is on the screen: until then they are put in here.
  KeyEventResult _letter(TextEditingController text, KeyEvent e) {
    final keys = HardwareKeyboard.instance;
    if (!appleTv || AppWindow.keyboardOpen || e is KeyUpEvent || keys.isMetaPressed || keys.isControlPressed) return KeyEventResult.ignored;
    final at = text.selection.isValid ? text.selection : TextSelection.collapsed(offset: text.text.length);
    var from = at.start, put = '';
    if (e.logicalKey == LogicalKeyboardKey.backspace) {
      if (at.isCollapsed && from > 0) from--;
    } else {
      put = e.character ?? '';
      // Enter, Esc, and the arrows, which Apple numbers from F700
      if (put.isEmpty || put.codeUnits.any((c) => c < 32 || c == 127 || c >= 0xF700 && c <= 0xF8FF)) return KeyEventResult.ignored;
    }
    text.value = TextEditingValue(text: text.text.replaceRange(from, at.end, put), selection: TextSelection.collapsed(offset: from + put.length));
    _edited(text);
    return KeyEventResult.handled;
  }

  void _keyboardAgain(TextEditingController text) {
    _keepCursor(text);
    unawaited(SystemChannels.textInput.invokeMethod<void>('TextInput.show'));
  }

  /// Google TV's keyboard moves the cursor to the end each time it opens: back to where it was, to correct a letter.
  void _keepCursor(TextEditingController text) {
    _opening?.cancel();
    final all = text.text, at = text.selection;
    if (!at.isValid || !at.isCollapsed || at.end == all.length) return;
    void moved() {
      if (text.text == all && text.selection.isCollapsed && text.selection.end == at.end) return;
      _opening?.cancel();
      if (text.text != all || !text.selection.isCollapsed || text.selection.end != all.length) return; // by the user
      scheduleMicrotask(() => mounted && text.text == all ? text.selection = at : null);
    }

    text.addListener(moved);
    _opening = _Opening(text, moved);
  }

  Widget _known(Place p) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        // a remote's arrows don't find a button inside a line: beside it
        child: tv
            ? Row(children: [
                Expanded(
                  child: CallbackShortcuts(
                    bindings: {SingleActivator(rtl ? LogicalKeyboardKey.arrowLeft : LogicalKeyboardKey.arrowRight): () => _forgetFocus[p]?.requestFocus()},
                    child: _line(p),
                  ),
                ),
                const SizedBox(width: 6),
                _forgetButton(p),
              ])
            : _line(p),
      );

  Widget _forgetButton(Place p) => IconButton(
      focusNode: tv ? _forgetFocus.putIfAbsent(p, () => FocusNode(skipTraversal: true)) : null,
      onPressed: _busy ? null : () => _forget(p), tooltip: tr('Log out and forget'), icon: const Icon(Icons.close_rounded, size: 18), color: tv ? Look.muted : Look.faint);

  Widget _line(Place p) => Material(
          color: Look.raised,
          borderRadius: BorderRadius.circular(10),
          clipBehavior: Clip.antiAlias,
          child: ListTile(
            enabled: !_busy,
            focusNode: tv && p == widget.logins.places.first ? _firstFocus : null,
            onTap: () => _connect(p),
            leading: Icon(p.user.isEmpty ? Icons.tv_rounded : Icons.person_rounded, color: Look.accent),
            title: Text(p.user.isEmpty ? p.host : p.user, style: const TextStyle(fontWeight: FontWeight.w600)),
            subtitle: p.user.isEmpty ? null : Text(p.host, style: const TextStyle(color: Look.muted, fontSize: 12.5)),
            trailing: tv ? null : _forgetButton(p),
          ),
        );

  static ButtonStyle get _main => FilledButton.styleFrom(minimumSize: const Size.fromHeight(48), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)))
      .copyWith(side: tv ? WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Colors.white, width: 2.5) : null) : null);

  /// The servers of this network, or how the search goes. Always as high, however many there are: what is under it must
  /// not move while one types.
  Widget _servers() => SizedBox(
        height: 150,
        child: _found.isEmpty
            ? Center(
                child: Text(_looking == false ? tr('No server found on this network: type its address') : tr('Looking for the server on this network…'),
                    textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 13.5, height: 1.4)))
            : Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Padding(
                    padding: const EdgeInsetsDirectional.only(start: 4, bottom: 6), child: Text(tr('Found on this network'), style: const TextStyle(color: Look.muted, fontSize: 12.5))),
                Expanded(
                  child: SingleChildScrollView(child: Column(children: [for (final base in _found) _foundLine(base)])),
                ),
              ]),
      );

  Widget _foundLine(Uri base) => Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Material(
          color: Look.raised,
          borderRadius: BorderRadius.circular(10),
          clipBehavior: Clip.antiAlias,
          child: ListTile(
            dense: true,
            focusNode: base == _found.first ? _foundFocus : null,
            onTap: () => _toUser(base),
            leading: const Icon(Icons.tv_rounded, color: Look.accent, size: 22),
            title: Line(Place(base).host, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
            trailing: base == _server ? const Icon(Icons.check_rounded, size: 18, color: Look.accent) : null,
          ),
        ),
      );

  /// Under the address: whether it is being asked, or why it won't do. It keeps its room, two lines, when there is nothing to say.
  Widget _state() => Container(
        constraints: const BoxConstraints(minHeight: 38),
        margin: const EdgeInsets.only(bottom: 10),
        alignment: Alignment.center,
        child: Text(_checking ? tr('Asking this address…') : _wrong ?? '',
            textAlign: TextAlign.center, style: TextStyle(color: _checking ? Look.muted : Look.bad, fontSize: 12.5)),
      );

  List<Widget> _serverPage() => [
        _servers(),
        const SizedBox(height: 14),
        _field(_address, tr('Server'), tr('192.168.1.20, or https://… from outside'), focus: _addressFocus),
        _state(),
        FilledButton(onPressed: () => _checking ? null : _ask(), style: _main, child: Text(tr('Next'))), // never disabled: a remote would be nowhere
      ];

  /// The server chosen, and the way to another one.
  Widget _chosen(Uri base) => Container(
        margin: const EdgeInsets.only(bottom: 18),
        padding: const EdgeInsetsDirectional.fromSTEB(14, 5, 6, 5),
        decoration: BoxDecoration(border: Border.all(color: Look.line), borderRadius: BorderRadius.circular(10)),
        child: Row(children: [
          const Icon(Icons.tv_rounded, color: Look.accent, size: 22),
          const SizedBox(width: 12),
          Expanded(child: Line(Place(base).host, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600))),
          TextButton(focusNode: _changeFocus, onPressed: _busy ? null : _toServer, child: Text(tr('Change'))),
        ]),
      );

  List<Widget> _trustPage(String fingerprint) => [
        _chosen(_asked!),
        Text(_wrong ?? '', textAlign: TextAlign.center, style: const TextStyle(color: Look.bad, fontSize: 13.5, height: 1.4)),
        const SizedBox(height: 14),
        Text(tr('Compare it with the fingerprint the server shows in its own settings, from the home network. Trust it only if they are the same:'),
            textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 13, height: 1.45)),
        const SizedBox(height: 10),
        if (tv) // nothing to select with
          Text(fingerprint, textDirection: TextDirection.ltr, textAlign: TextAlign.center, style: mono.copyWith(fontSize: 12.5, height: 1.5))
        else
          SelectableText(fingerprint, textDirection: TextDirection.ltr, textAlign: TextAlign.center, style: mono.copyWith(fontSize: 12.5, height: 1.5)),
        const SizedBox(height: 14),
        OutlinedButton(autofocus: tv, onPressed: () => _trust(fingerprint), child: Text(tr('They are the same: trust it'))),
      ];

  List<Widget> _userPage() => [
        _chosen(_server!),
        _field(_user, tr('User'), tr('Empty: everything'), focus: _userFocus),
        _field(_password, tr('Password'), tr('If the server asks for one'), secret: true, focus: _passwordFocus, button: _eye()),
        Text(tr('A user can only watch, and sees what was chosen for them. Without a user, everything is shown.'),
            textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 12.5, height: 1.4)),
        const SizedBox(height: 14),
        FilledButton(focusNode: _connectFocus, onPressed: _submit, style: _main, child: Text(tr('Connect'))),
      ];

  List<Widget> _knownPage() => [
        for (final p in widget.logins.places) _known(p),
        TextButton.icon(onPressed: _busy ? null : _another, icon: const Icon(Icons.add_rounded, size: 18), label: Text(tr('Another user or server'))),
      ];

  /// "Another user or server": mostly another user of the same one.
  void _another() {
    unawaited(_look()); // ready when the server is to be changed
    _toUser(_server ?? widget.logins.places.first.base);
  }

  void _toKnown() {
    for (final c in [_address, _user, _password]) {
      c.clear();
    }
    setState(() {
      _check++;
      _step = _Step.known;
      _checking = _shown = false;
      _error = _wrong = null;
      _server = null;
      _writing = null;
    });
    if (tv) _then(_start);
  }

  /// From the user to the server, and from there to those known.
  void _return() => _certificate != null || _step == _Step.user ? _toServer() : _toKnown();

  void _back() {
    if (_busy && _step != _Step.known) return;
    if (_returns) return _return();
    _stay?.cancel();
    _stay = Timer(const Duration(seconds: 4), () => setState(() => _leaving = false));
    setState(() => _leaving = true);
  }

  /// Any other key: staying. On a computer, Esc is Back, unless something open over the page takes it.
  bool _otherKey(KeyEvent e) {
    if (!hasBack && _returns && !_busy && e is KeyDownEvent && e.logicalKey == LogicalKeyboardKey.escape && (ModalRoute.of(context)?.isCurrent ?? true)) {
      _return();
      return true;
    }
    if (_leaving && e is KeyDownEvent && e.logicalKey != LogicalKeyboardKey.goBack) {
      _stay?.cancel();
      setState(() => _leaving = false);
    }
    return false;
  }

  @override
  Widget build(BuildContext context) => !hasBack
      ? _page()
      : PopScope(
          canPop: _leaving,
          onPopInvokedWithResult: (left, _) => left ? null : _back(),
          child: Stack(fit: StackFit.expand, children: [_page(), if (_leaving) const PressBackAgain()]),
        );

  static const _title = Text('BoxDeck TV', textAlign: TextAlign.center, style: TextStyle(fontSize: 28, fontWeight: FontWeight.w700));

  Widget _page() => Scaffold(
        body: DecoratedBox(
          decoration: const BoxDecoration(
              gradient: RadialGradient(center: Alignment(0, -.5), radius: 1.1, colors: [Color(0xFF17233A), Look.back])),
          child: SafeArea(child: Center(
            child: SingleChildScrollView(
              // room under the last field too, to bring it to the top
              padding: EdgeInsets.fromLTRB(20, 30, 20, tv && _writing != null ? MediaQuery.sizeOf(context).height : 30),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 380),
                child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  if (tv && _step != _Step.known) // beside the name: some televisions cut the borders, and "Connect" would be on the lower one
                    const Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                      Icon(Icons.live_tv_rounded, size: 32, color: Look.accent),
                      SizedBox(width: 12),
                      _title,
                    ])
                  else ...[
                    Stack(alignment: Alignment.center, children: [
                      const Icon(Icons.live_tv_rounded, size: 54, color: Look.accent),
                      if (!hasBack && _returns)
                        Align(
                          alignment: AlignmentDirectional.centerStart,
                          child: IconButton(
                              onPressed: _busy ? null : _return, tooltip: MaterialLocalizations.of(context).backButtonTooltip, icon: const Icon(Icons.arrow_back_rounded), color: Look.muted),
                        ),
                    ]),
                    const SizedBox(height: 16),
                    _title,
                  ],
                  const VersionLine(align: TextAlign.center),
                  if (_step == _Step.server && _certificate == null) ...[
                    const SizedBox(height: 8),
                    Text(tr('Requires a server for BoxDeck TV, such as the BoxDeck plugin'),
                        textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 13.5, height: 1.4)),
                  ],
                  SizedBox(height: _step == _Step.server ? 16 : 26),
                  ...switch (_step) {
                    _Step.known => _knownPage(),
                    _Step.server => _certificate == null ? _serverPage() : _trustPage(_certificate!),
                    _Step.user => _userPage(),
                  },
                  ConstrainedBox(
                    constraints: const BoxConstraints(minHeight: 64),
                    child: Center(
                        child: _busy
                            ? const SizedBox.square(dimension: 20, child: CircularProgressIndicator(strokeWidth: 2))
                            : Text(_error ?? '', textAlign: TextAlign.center, style: const TextStyle(color: Look.bad, fontSize: 13))),
                  ),
                ]),
              ),
            ),
          )),
        ),
      );
}

/// The keyboard is opening over a field: what moves its cursor then is the keyboard, not the user.
class _Opening {
  _Opening(this.text, this.moved) {
    _end = Timer(const Duration(seconds: 2), cancel);
  }
  final TextEditingController text;
  final VoidCallback moved;
  late final Timer _end;

  void cancel() {
    _end.cancel();
    text.removeListener(moved);
  }
}
