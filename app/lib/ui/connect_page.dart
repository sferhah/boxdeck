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

/// Who watches, and on which server: those known here, one click each, and a form for another one.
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
  final _userFocus = FocusNode(), _passwordFocus = FocusNode(), _question = GlobalKey();

  /// The first user, or the address: where a remote starts. (autofocus does nothing while the screen before still has the focus.)
  /// One each: a line that takes over a focus it didn't see coming isn't highlighted.
  final _firstFocus = FocusNode(), _addressFocus = FocusNode(), _connectFocus = FocusNode();

  /// The buttons of the fields: to show the password, to choose among the servers found. With a remote they are beside the
  /// field, on its side only: up and down go through the fields.
  final _eyeFocus = FocusNode(skipTraversal: tv), _moreFocus = FocusNode(skipTraversal: tv);
  final _addressPlace = GlobalKey();

  /// The buttons that forget, beside each of those known: on the right of their line only, so that nobody meets one on the way.
  final _forgetFocus = <Place, FocusNode>{};
  bool _shown = false;
  String? _error;
  bool _busy = false;

  /// On a television: the field being written, with the keyboard on the screen. The arrows only go through the others.
  TextEditingController? _writing;
  _Opening? _opening;
  late bool _form = widget.logins.places.isEmpty;

  /// The form is a screen of its own. Whether there are some known to go back to: with Back, else with its arrow or Esc.
  bool get _returns => _form && widget.logins.places.isNotEmpty;
  FocusNode get _start => _form ? _addressFocus : _firstFocus;

  /// Back was pressed: once more leaves the app.
  bool _leaving = false;
  Timer? _stay;

  /// The servers of this network; [_looking]: there may be more, null before it was looked for.
  final _found = <Uri>[];
  bool? _looking;

  /// The fingerprint of a certificate to accept or not; [_resume]: then connects, as was asked.
  String? _certificate;
  bool _resume = false;

  /// The server that answered: a user and a password can be typed only while the address is its own.
  Uri? _answered;
  bool get _ready => _answered != null && parseAddress(_address.text) == _answered;

  /// Whether the address typed is being asked, and why it won't do.
  bool _checking = false;
  String? _wrong;
  int _check = 0;
  Timer? _soon;

  @override
  void initState() {
    super.initState();
    HardwareKeyboard.instance.addHandler(_otherKey);
    final again = widget.again;
    if (tv) WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _start.requestFocus() : null);
    if (tv) _connectFocus.addListener(_offTheBorder);
    if (_form && again == null) unawaited(_look());
    if (again != null) WidgetsBinding.instance.addPostFrameCallback((_) => _connect(again));
  }

  @override
  void dispose() {
    _soon?.cancel();
    _stay?.cancel();
    _opening?.cancel();
    HardwareKeyboard.instance.removeHandler(_otherKey);
    for (final c in [_address, _user, _password, _userFocus, _passwordFocus, _firstFocus, _addressFocus, _connectFocus, _eyeFocus, _moreFocus, ..._forgetFocus.values]) {
      c.dispose();
    }
    super.dispose();
  }

  /// Fills the address in, unless one is typed already.
  Future<void> _look() async {
    if (_looking != null) return;
    _looking = true;
    await widget.find((base) {
      if (!mounted) return;
      setState(() => _found.add(base));
      if (_address.text.isEmpty) _take(base);
    }, stop: () => !mounted, known: [for (final p in widget.logins.places) p.base]);
    if (mounted) setState(() => _looking = false);
  }

  void _take(Uri base) {
    setState(() {
      _address.text = Place(base).host;
      _certificate = _error = _wrong = null;
      _soon?.cancel();
      _check++;
      _checking = false;
      _answered = base; // it was found because it answers
    });
    if (!tv || _writing != null) return;
    WidgetsBinding.instance.addPostFrameCallback((_) { // once it can be pressed
      if (!mounted) return;
      if (widget.logins.places.isNotEmpty) return _userFocus.requestFocus(); // who else?
      _connectFocus.requestFocus(); // often there is nothing else to say
      _showConnect();
    });
  }

  void _showConnect() => WidgetsBinding.instance.addPostFrameCallback((_) {
        final button = _connectFocus.context;
        if (mounted && button != null) Scrollable.ensureVisible(button, alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtEnd);
      });

  /// Asks the address typed whether a server is there.
  Future<void> _ask() async {
    _soon?.cancel();
    final base = parseAddress(_address.text), check = ++_check;
    if (base == null) {
      return setState(() {
        _checking = false;
        _wrong = _address.text.trim().isEmpty ? null : tr('Type an address such as 192.168.1.20');
      });
    }
    setState(() {
      _checking = true;
      _wrong = _certificate = _error = null;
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
    if (!mounted || check != _check) return; // another address was typed meanwhile
    setState(() {
      _checking = false;
      _wrong = wrong;
      _certificate = certificate;
      _resume = false;
      if (wrong == null) _answered = base;
    });
    if (certificate != null) _showQuestion();
  }

  void _showQuestion() => WidgetsBinding.instance.addPostFrameCallback((_) {
        final shown = _question.currentContext;
        if (shown != null) Scrollable.ensureVisible(shown, alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtEnd);
      });

  /// Under the address: whether a server answers there, or how the search goes. It keeps its room, two lines, when
  /// there is nothing to say: what is under it must not move while one types.
  Widget _state() {
    final wrong = _wrong;
    final text = _checking
        ? tr('Asking this address…')
        : wrong ?? (_ready ? (_found.contains(_answered) ? tr('Found on this network') : tr('The server answers')) : _searching());
    return Container(
      constraints: const BoxConstraints(minHeight: 38),
      margin: const EdgeInsets.only(bottom: 10),
      alignment: Alignment.center,
      child: Text(text ?? '', textAlign: TextAlign.center, style: TextStyle(color: wrong != null ? Look.bad : _ready ? Look.accent : Look.muted, fontSize: 12.5)),
    );
  }

  /// How the search goes, until an address is typed.
  String? _searching() => switch (_looking) {
        final looking? when _found.isEmpty && _address.text.trim().isEmpty =>
          looking ? tr('Looking for the server on this network…') : tr('No server found on this network: type its address'),
        _ => null,
      };

  /// The list of the servers found, under the address, as wide as it.
  Future<void> _choose() async {
    final field = _addressPlace.currentContext!.findRenderObject()! as RenderBox, page = Overlay.of(context).context.findRenderObject()! as RenderBox;
    final at = field.localToGlobal(Offset.zero, ancestor: page) & field.size;
    final base = await showMenu<Uri>(
      context: context,
      color: Look.raised,
      constraints: BoxConstraints.tightFor(width: at.width),
      position: RelativeRect.fromLTRB(at.left, at.bottom + 4, page.size.width - at.right, 0),
      items: [
        for (final base in _found)
          PopupMenuItem(
            value: base,
            child: Row(children: [
              Expanded(child: Line(Place(base).host)),
              if (_ready && base == _answered) const Icon(Icons.check_rounded, size: 18, color: Look.accent),
            ]),
          ),
      ],
    );
    if (base != null && mounted) _take(base);
  }

  Widget _more() => IconButton(
      focusNode: _moreFocus, onPressed: _busy ? null : _choose, tooltip: tr('Found on this network'), icon: const Icon(Icons.arrow_drop_down_rounded, size: 26), color: Look.muted);

  void _edited(TextEditingController text) {
    if (text != _address) {
      if (_error != null) setState(() => _error = null);
      return;
    }
    _soon?.cancel();
    _check++;
    setState(() {
      _certificate = _error = _wrong = null;
      _checking = false;
    });
    if (!_ready) _soon = Timer(const Duration(milliseconds: 700), _ask); // once the typing stops
  }

  Place? _typed() {
    final base = parseAddress(_address.text), user = _user.text.trim();
    return base == null ? null : Place(base, user);
  }

  Future<void> _submit() async {
    final place = _typed();
    if (place == null || !_ready) return _ask();
    await _connect(place, _password.text);
  }

  /// OK or Enter, a field was written: the next one is, and only the password connects. The address first has to answer.
  Future<void> _next(TextEditingController text) async {
    final here = FocusManager.instance.primaryFocus;
    setState(() => _writing = null);
    if (text == _password) return _submit();
    if (!_ready) await _ask();
    if (!mounted) return;
    if (!_ready) {
      if (touch && !tv && _certificate != null) here?.unfocus(); // a phone's keyboard would hide the question
      return;
    }
    WidgetsBinding.instance.addPostFrameCallback((_) { // once it can be used
      if (!mounted || here == null || !here.hasPrimaryFocus) return;
      final (next, focus) = text == _address ? (_user, _userFocus) : (_password, _passwordFocus);
      focus.requestFocus();
      if (tv) _write(next, focus.context!); // a phone's keyboard is open already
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
    final place = _typed();
    if (place == null) return;
    await widget.logins.trust(place.base, fingerprint);
    if (!mounted) return;
    final resume = _resume;
    await _ask();
    if (resume && mounted && _ready) await _submit();
  }

  Future<void> _connect(Place place, [String password = '']) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = _certificate = null;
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
      _certificate = certificate;
      _resume = certificate != null;
      if (ask) _answered = place.base;
      if (ask || certificate != null) {
        _form = true;
        _wrong = certificate == null ? null : error;
        _address.text = place.base.isScheme('https') ? '${place.base.scheme}://${place.host}' : place.host;
        _user.text = place.user;
      }
    });
    if (certificate != null) _showQuestion();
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
      _form = _form || widget.logins.places.isEmpty;
    });
    if (_form) unawaited(_look());
    if (tv) WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _start.requestFocus() : null); // the button is gone
  }

  Widget _field(TextEditingController text, String label, String hint, {bool secret = false, FocusNode? focus, Widget? button}) {
    final field = _box(text, label, hint, secret, focus, tv ? null : button);
    if (!tv || button == null) return field;
    return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Expanded(child: field),
      Padding(padding: const EdgeInsetsDirectional.only(start: 6, top: 4), child: button),
    ]);
  }

  Widget _box(TextEditingController text, String label, String hint, bool secret, FocusNode? focus, Widget? button) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: _remote(text, TextField(
          controller: text,
          textDirection: text == _user ? null : TextDirection.ltr, // an address in an Arabic screen too
          focusNode: focus ?? (tv && text == _address ? _addressFocus : null),
          readOnly: tv && !appleTv && _writing != text,
          autofocus: text == _address && !touch && !tv, // a phone's keyboard would hide the rest
          enabled: !_busy && (text == _address || _ready),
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
      onPressed: _busy || !_ready ? null : () => setState(() => _shown = !_shown),
      tooltip: _shown ? tr('Hide the password') : tr('Show the password'),
      icon: Icon(_shown ? Icons.visibility_off_rounded : Icons.visibility_rounded, size: 20),
      color: Look.muted);

  /// A field takes the arrows for itself: with a remote one would never leave it.
  Widget _remote(TextEditingController text, Widget field) {
    if (!tv) {
      // the user can't be typed yet, and Tab would pass over it, to the arrow at the top: as Enter, it waits for the answer
      final waits = text == _address && !_ready && _certificate == null;
      return CallbackShortcuts(bindings: {if (waits) const SingleActivator(LogicalKeyboardKey.tab): () => unawaited(_next(text))}, child: field);
    }
    return Builder(builder: (context) => _written(context, text, field));
  }

  Widget _written(BuildContext context, TextEditingController text, Widget field) {
    void write() => _write(text, context);
    return Focus(
      canRequestFocus: false,
      skipTraversal: true,
      onKeyEvent: (_, e) => _letter(text, e),
      onFocusChange: (on) => !on && _writing == text ? setState(() => _writing = null) : null,
      child: CallbackShortcuts(bindings: {
        const SingleActivator(LogicalKeyboardKey.arrowDown): () {
          if (text != _address || _ready || _certificate != null) {
            FocusScope.of(context).nextFocus();
            return;
          }
          setState(() => _writing = null); // nothing below can be used yet: the address is written, then asked
          unawaited(_ask());
        },
        const SingleActivator(LogicalKeyboardKey.arrowUp): () => FocusScope.of(context).previousFocus(),
        if (text == _password || text == _address && _found.length > 1)
          SingleActivator(rtl ? LogicalKeyboardKey.arrowLeft : LogicalKeyboardKey.arrowRight): (text == _password ? _eyeFocus : _moreFocus).requestFocus,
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

  Widget _trustBox(String fingerprint) => Column(key: _question, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text(tr('Compare it with the fingerprint the server shows in its own settings, from the home network. Trust it only if they are the same:'),
            textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 13, height: 1.45)),
        const SizedBox(height: 10),
        if (tv) // nothing to select with
          Text(fingerprint, textDirection: TextDirection.ltr, textAlign: TextAlign.center, style: mono.copyWith(fontSize: 12.5, height: 1.5))
        else
          SelectableText(fingerprint, textDirection: TextDirection.ltr, textAlign: TextAlign.center, style: mono.copyWith(fontSize: 12.5, height: 1.5)),
        const SizedBox(height: 12),
        OutlinedButton(autofocus: tv, onPressed: () => _trust(fingerprint), child: Text(tr('They are the same: trust it'))),
      ]);

  Widget _who() => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        _field(_user, tr('User'), tr('Empty: everything'), focus: _userFocus),
        _field(_password, tr('Password'), tr('If the server asks for one'), secret: true, focus: _passwordFocus, button: _eye()),
        Text(tr('A user can only watch, and sees what was chosen for them. Without a user, everything is shown.'),
            textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 12.5, height: 1.4)),
        const SizedBox(height: 14),
        FilledButton(
          focusNode: _connectFocus,
          onPressed: _busy || !_ready ? null : _submit,
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)))
              .copyWith(side: tv ? WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Colors.white, width: 2.5) : null) : null),
          child: Text(tr('Connect')),
        ),
      ]);

  /// "Another user or server".
  void _another() {
    setState(() => _form = true);
    if (tv) WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _start.requestFocus() : null); // on a phone the keyboard would hide the rest
    if (_found.isNotEmpty) return _take(_found.first);
    unawaited(_look());
  }

  /// From the form to those known.
  void _toKnown() {
    _soon?.cancel();
    _check++;
    for (final c in [_address, _user, _password]) {
      c.clear();
    }
    setState(() {
      _form = _checking = _shown = false;
      _error = _wrong = _certificate = null;
      _answered = null;
      _writing = null;
    });
    if (tv) WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _firstFocus.requestFocus() : null);
  }

  void _back() {
    if (_busy && _form) return;
    if (_returns) return _toKnown();
    _stay?.cancel();
    _stay = Timer(const Duration(seconds: 4), () => setState(() => _leaving = false));
    setState(() => _leaving = true);
  }

  /// Any other key: staying. On a computer, Esc is Back, unless something open over the page takes it.
  bool _otherKey(KeyEvent e) {
    if (!hasBack && _returns && !_busy && e is KeyDownEvent && e.logicalKey == LogicalKeyboardKey.escape && (ModalRoute.of(context)?.isCurrent ?? true)) {
      _toKnown();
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
                  if (tv && _form) // beside the name: some televisions cut the borders, and "Connect" would be on the lower one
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
                              onPressed: _busy ? null : _toKnown, tooltip: MaterialLocalizations.of(context).backButtonTooltip, icon: const Icon(Icons.arrow_back_rounded), color: Look.muted),
                        ),
                    ]),
                    const SizedBox(height: 16),
                    _title,
                  ],
                  const VersionLine(align: TextAlign.center),
                  if (_form) ...[
                    const SizedBox(height: 8),
                    Text(_returns ? tr('Another user or server') : tr('Requires a server for BoxDeck TV, such as the BoxDeck plugin'),
                        textAlign: TextAlign.center, style: const TextStyle(color: Look.muted, fontSize: 13.5, height: 1.4)),
                  ],
                  const SizedBox(height: 26),
                  if (!_form) ...[
                    for (final p in widget.logins.places) _known(p),
                    TextButton.icon(
                        onPressed: _busy ? null : _another,
                        icon: const Icon(Icons.add_rounded, size: 18),
                        label: Text(tr('Another user or server'))),
                  ] else ...[
                    KeyedSubtree(
                        key: _addressPlace,
                        child: _field(_address, tr('Server'), tr('192.168.1.20, or https://… from outside'), button: _found.length > 1 ? _more() : null)),
                    _state(),
                    // a certificate to accept or not takes the place of what can't be used until then: nothing moves
                    Stack(alignment: Alignment.topCenter, children: [
                      Visibility(
                        visible: _certificate == null,
                        maintainState: true,
                        maintainAnimation: true,
                        maintainSize: true,
                        child: ExcludeFocus(excluding: _certificate != null, child: _who()),
                      ),
                      if (_certificate case final print?) _trustBox(print),
                    ]),
                  ],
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
