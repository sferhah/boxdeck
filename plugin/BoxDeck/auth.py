"""Who may use BoxDeck's page and API. The IPTV addresses check a profile's own login instead.

The rule, chosen by the user on 2026-12-23:
- From outside the home network (a public address, which only a router port forward lets in), a login
  is always needed, and only over HTTPS (port 8443), so a password never crosses the internet in
  clear. Plain HTTP from outside is refused. Who may come in at all is chosen on the Security screen
  (setting outside, 2026-12-29): "viewers", the default: the IPTV profiles alone (viewers.py, and the
  IPTV addresses), root's password not even being looked at; "all": root too; "none": nobody.
- Inside (any private address: the home network, and a VPN into it), no password by default. The
  Security screen can ask for it there too (setting lan_login).
- Without a password, the box must be addressed by its IP or a local name. Otherwise a web page
  could point its own name at the box (DNS rebinding) and use the API.
Logging in gives a cookie for 30 days. Logins survive TV interface restarts and end when the root
password changes. Scripts can send the password with HTTP Basic instead. 5 wrong passwords from one
address lock it out for 15 minutes.
Users who only watch have logins of their own, which open nothing else: viewers.py."""
from __future__ import annotations
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import subprocess
import time
from typing import Any, Callable

from .core import Json, log

SETTINGS = "/etc/enigma2/boxdeck-settings.json"
SESSIONS = "/etc/enigma2/boxdeck-sessions.json"
ZAP = ("smart", "always", "never")  # whether watching changes the TV's channel (watch.py); the first is the default
OUTSIDE = ("viewers", "all", "none")  # who may come in from outside the home network; the first is the default
SHADOW = "/etc/shadow"
TLS_KEY = "/etc/enigma2/boxdeck-tls.key"
TLS_CERT = "/etc/enigma2/boxdeck-tls.crt"
COOKIE = b"boxdeck_session"
SESSION_DAYS = 30
MAX_FAILURES = 5  # wrong passwords from one address...
MIN_PASSWORD = 10  # characters, for a new root password; a shorter one in use gets a warning
LOCK_SECONDS = 15 * 60  # ...within this time lock it out for this time
Request = Any

# Inside the network: private IPv4 ranges, loopback, link-local, and their IPv6 equivalents.
# 100.64.0.0/10 (carrier-grade NAT) is not in it: it is someone else's network.
INSIDE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
                                            "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10")]
# Names that only resolve on the home network: no DNS rebinding through them
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")


class Refused(Exception):
    """A login refused: code is the HTTP status (403 wrong password, 429 locked out)."""

    def __init__(self, code: int, message: str) -> None:
        Exception.__init__(self, message)
        self.code = code


# ---------------------------------------------------------------- where the request comes from


def is_inside(ip: str) -> bool:
    """True for an address of the home network or a VPN into it (private ranges)."""
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr.version == net.version and addr in net for net in INSIDE)


def is_local_name(host: str) -> bool:
    """The name the browser used for the box: an IP address, or a name only the home network has
    (no dot, or a local suffix). A public name could be a DNS rebinding attack."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("[") and "]" in host:  # [IPv6]
        host = host[1:host.index("]")]
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return bool(host) and ("." not in host or host == "localhost" or host.endswith(LOCAL_SUFFIXES))


def client_ip(request: Request) -> str:
    addr = request.getClientAddress()
    return str(getattr(addr, "host", "") or "")


def allowed(ip: str) -> str:
    """Who may come in from this address, one of OUTSIDE: "all" inside the home network."""
    return "all" if is_inside(ip) else str(settings()["outside"])


def _hostname(request: Request) -> str:
    host = request.getRequestHostname()
    return host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")


# ---------------------------------------------------------------- the root password


_ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_ORDER = [(0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45), (25, 46, 4), (47, 5, 26), (6, 27, 48),
          (28, 49, 7), (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32), (12, 33, 54), (34, 55, 13),
          (56, 14, 35), (15, 36, 57), (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19), (62, 20, 41)]


def sha512_crypt(password: str, salt: str, rounds: int | None = None) -> str:
    """The "$6$" hash of /etc/shadow (Ulrich Drepper's SHA-crypt; Python 3.14 has no crypt module)."""
    key, s = password.encode("utf-8"), salt.encode("utf-8")[:16]
    n_rounds = 5000 if rounds is None else min(max(rounds, 1000), 999999999)
    H = hashlib.sha512
    b = H(key + s + key).digest()
    a = H(key + s)
    n = len(key)
    while n > 64:
        a.update(b)
        n -= 64
    a.update(b[:n])
    n = len(key)
    while n:
        a.update(b if n & 1 else key)
        n >>= 1
    c = a.digest()
    dp = H(key * len(key)).digest()
    p = (dp * (len(key) // 64 + 1))[:len(key)]
    ds = H(s * (16 + c[0])).digest()
    sp = (ds * (len(s) // 64 + 1))[:len(s)]
    for i in range(n_rounds):
        h = H(p if i & 1 else c)
        if i % 3:
            h.update(sp)
        if i % 7:
            h.update(p)
        h.update(c if i & 1 else p)
        c = h.digest()
    out = []
    for x, y, z in _ORDER:
        w = (c[x] << 16) | (c[y] << 8) | c[z]
        for _ in range(4):
            out.append(_ITOA64[w & 0x3F])
            w >>= 6
    w = c[63]
    for _ in range(2):
        out.append(_ITOA64[w & 0x3F])
        w >>= 6
    prefix = "$6$" + ("rounds=%d$" % n_rounds if rounds is not None else "")
    return prefix + s.decode("utf-8", "replace") + "$" + "".join(out)


def _root_field() -> str | None:
    """root's password field in /etc/shadow; None if there is none to read."""
    try:
        with open(SHADOW, encoding="utf-8", errors="surrogateescape") as f:
            for line in f:
                fields = line.rstrip("\n").split(":")
                if fields[0] == "root" and len(fields) > 1:
                    return fields[1]
    except OSError as e:
        log("auth: can't read %s: %s" % (SHADOW, e))
    return None


def _root_hash() -> str:
    return _root_field() or ""


def _matches(password: str, stored: str) -> bool:
    parts = stored.split("$")
    if len(parts) < 4 or parts[1] != "6":
        return False
    rounds = None
    if parts[2].startswith("rounds="):
        if len(parts) < 5:
            return False
        rounds, salt = int(parts[2][7:]), parts[3]
    else:
        salt = parts[2]
    return hmac.compare_digest(sha512_crypt(password, salt, rounds).encode(), stored.encode("utf-8", "replace"))


def root_password() -> str:
    """"set", "none" (boxes come that way: an empty field, a locked one, or the empty password's hash),
    or "unknown" (a kind of hash BoxDeck can't check, or no file to read)."""
    stored = _root_field()
    if stored is None:
        return "unknown"
    if stored.strip("*!") == "" or _matches("", stored):
        return "none"
    return "set" if stored.startswith("$6$") else "unknown"


def check_password(password: str) -> bool:
    """True if password is root's (a "$6$" hash, as on this box; anything else is refused)."""
    return bool(password) and _matches(password, _root_hash())


def _write_root_hash(hashed: str) -> None:
    """Puts root's new hash in /etc/shadow: a full copy with only root's line changed takes the
    file's place at once, so a power cut leaves the old file or the new one, never half of one."""
    with open(SHADOW, encoding="utf-8", errors="surrogateescape", newline="") as f:
        lines = f.read().splitlines(keepends=True)
    found = False
    for i, line in enumerate(lines):
        fields = line.split(":")
        if fields[0] == "root" and len(fields) > 2:
            fields[1], fields[2] = hashed, str(int(time.time() // 86400))  # the day it was changed
            lines[i], found = ":".join(fields), True
    if not found:
        raise OSError("no root line in %s" % SHADOW)
    was = os.stat(SHADOW)
    tmp = SHADOW + ".boxdeck"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write("".join(lines))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, was.st_mode & 0o7777)
        if hasattr(os, "chown"):
            os.chown(tmp, was.st_uid, was.st_gid)
        os.replace(tmp, SHADOW)
    except OSError:
        os.unlink(tmp)
        raise


def confirm(request: Request, password: str) -> None:
    """For what must need the root password every time, logged in or not (SSH keys)."""
    state = root_password()
    if state == "none":
        raise ValueError("Choose a root password first")
    if state == "unknown":
        raise ValueError("BoxDeck can't check this box's root password")
    try_password(client_ip(request), password)


def change_password(request: Request, current: str, new: str) -> Json:
    """Changes the box's root password (SSH, FTP and telnet use it too). The current one is always
    needed, even where BoxDeck asks for no login; a box without one takes its first from inside the
    home network only. Ends every login; this browser, if it was logged in, gets a new one."""
    state, ip = root_password(), client_ip(request)
    if state == "unknown":
        raise ValueError("BoxDeck can't check this box's root password: change it over SSH, with passwd")
    if len(new) < MIN_PASSWORD:
        raise ValueError("The new password needs at least %d characters" % MIN_PASSWORD)
    if len(new) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in new):
        raise ValueError("The new password is too long, or has characters that can't be typed")
    was_logged_in = logged_in(request)
    if state == "set":
        try_password(ip, current)
        if new == current:
            raise ValueError("The new password is the same as the current one")
    elif not is_inside(ip) or not is_local_name(_hostname(request)):
        raise Refused(403, "The first root password can only be set from inside the home network")
    _write_root_hash(sha512_crypt(new, secrets.token_hex(8)))
    if not check_password(new):  # read back from the file
        raise OSError("the new password was not saved")
    _basic_ok.clear()  # logins end by themselves (_password_tag)
    if was_logged_in:
        set_cookie(request, new_session(ip))
    log("auth: root password changed from %s" % ip)
    return {"changed": True}


def _password_tag() -> str:
    """A fingerprint of the root password's hash: logins end when it changes."""
    return hashlib.sha256(_root_hash().encode()).hexdigest()[:16]


# ---------------------------------------------------------------- settings


def settings() -> Json:
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return {"lan_login": bool(data.get("lan_login", False)),
            "outside": data["outside"] if data.get("outside") in OUTSIDE else OUTSIDE[0],
            # the trusted certificate (acme.py): its name, and how Let's Encrypt checks it
            "https_name": str(data.get("https_name") or ""),
            "https_check": "duckdns" if data.get("https_check") == "duckdns" else "port",
            "zap": data["zap"] if data.get("zap") in ZAP else ZAP[0]}


def save_settings(**changes: object) -> Json:
    data = dict(settings(), **changes)
    _write_json(SETTINGS, data)
    return data


def _write_json(path: str, data: object) -> None:
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # sessions: root only
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- logins (sessions) and lockouts


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()  # the file keeps no usable token


def _load_sessions() -> dict[str, Json]:
    try:
        with open(SESSIONS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if data.get("password") != _password_tag():  # the root password changed: everyone logs in again
        return {}
    now = time.time()
    return {k: v for k, v in data.get("sessions", {}).items() if v.get("expires", 0) > now}


def _save_sessions(sessions: dict[str, Json]) -> None:
    _write_json(SESSIONS, {"password": _password_tag(), "sessions": sessions})


def new_session(ip: str, weak: bool = False) -> str:
    """weak: the password used is shorter than MIN_PASSWORD (only seen while it is typed)."""
    token = secrets.token_urlsafe(32)
    sessions = _load_sessions()
    now = time.time()
    sessions[_digest(token)] = {"created": int(now), "expires": int(now + SESSION_DAYS * 86400), "from": ip,
                                 "weak": weak}
    _save_sessions(sessions)
    return token


def end_sessions(token: str | None = None) -> int:
    """Ends one login (its token), or every one (None). Returns how many are left."""
    sessions = {} if token is None else {k: v for k, v in _load_sessions().items() if k != _digest(token)}
    _save_sessions(sessions)
    return len(sessions)


def session_count() -> int:
    return len(_load_sessions())


_failures: dict[str, list[float]] = {}  # address -> times of its recent wrong passwords
_basic_ok: dict[str, float] = {}  # digest of a checked "Authorization: Basic" header -> until when


def locked_for(ip: str) -> int:
    """Seconds this address stays locked out (0: not locked)."""
    now = time.time()
    recent = [t for t in _failures.get(ip, []) if now - t < LOCK_SECONDS]
    _failures[ip] = recent
    if len(recent) < MAX_FAILURES:
        return 0
    return int(LOCK_SECONDS - (now - recent[-1])) + 1


def try_password(ip: str, password: str) -> None:
    """Checks root's password for a client; raises Refused if locked out or wrong, or if root may not
    come in from there: the password isn't looked at then, so nobody can guess it."""
    if allowed(ip) != "all":
        raise Refused(403, "From outside the home network, only IPTV profiles can log in, with BoxDeck TV or an IPTV app")
    attempt(ip, lambda: check_password(password), "Wrong password")


def attempt(ip: str, right: Callable[[], bool], wrong: str) -> None:
    """A password's check for a client: nothing is even looked at while it is locked out."""
    wait = locked_for(ip)
    if wait:
        raise Refused(429, "Too many wrong passwords: try again in %d minutes" % ((wait + 59) // 60))
    if not right():
        _failures.setdefault(ip, []).append(time.time())
        log("auth: wrong password from %s" % ip)
        raise Refused(403, wrong)
    _failures.pop(ip, None)


def _session_token(request: Request) -> str | None:
    value = request.getCookie(COOKIE)
    return value.decode("ascii", "replace") if value else None


def logged_in(request: Request) -> bool:
    """A valid login cookie, or root's password sent with HTTP Basic (for scripts). Never from where root
    may not come in, even with a login made at home."""
    if allowed(client_ip(request)) != "all":
        return False
    token = _session_token(request)
    if token and _digest(token) in _load_sessions():
        return True
    header = request.getHeader(b"authorization") or b""
    if isinstance(header, str):
        header = header.encode("latin-1", "replace")
    if not header.lower().startswith(b"basic "):
        return False
    key = hashlib.sha256(header).hexdigest()
    if _basic_ok.get(key, 0) > time.time():
        return True
    try:
        user, _, password = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except ValueError:
        return False
    try:
        if user != "root":
            raise Refused(403, "Wrong user")
        try_password(client_ip(request), password)
    except Refused:
        return False
    _basic_ok[key] = time.time() + 600  # the check costs ~5000 hashes: not again for 10 minutes
    return True


def set_cookie(request: Request, token: str | None) -> None:
    """Gives the browser its login (token), or takes it back (None)."""
    request.addCookie(COOKIE, token or "", path=b"/", max_age=str(SESSION_DAYS * 86400 if token else 0),
                      httpOnly=True, secure=True if request.isSecure() else None, sameSite=b"strict")


def login(request: Request, password: str) -> Json:
    ip = client_ip(request)
    try_password(ip, password)
    set_cookie(request, new_session(ip, weak=len(password) < MIN_PASSWORD))
    log("auth: login from %s" % ip)
    return {"logged_in": True}


def logout(request: Request, everywhere: bool = False) -> Json:
    left = end_sessions(None if everywhere else (_session_token(request) or ""))
    set_cookie(request, None)
    log("auth: logout from %s%s" % (client_ip(request), " (everywhere)" if everywhere else ""))
    return {"logged_in": False, "sessions": left}


# ---------------------------------------------------------------- the decision


def login_needed(request: Request) -> bool:
    """Whether this client needs root's password (logged in or not)."""
    return (not is_inside(client_ip(request)) or settings()["lan_login"]
            or not is_local_name(_hostname(request)))


def refusal(request: Request) -> str | None:
    """Why this request may not use the page or API: "https" (from outside over plain HTTP),
    "login" (root's password needed), or None (allowed)."""
    if not is_inside(client_ip(request)) and not request.isSecure():
        return "https"
    if login_needed(request) and not logged_in(request):
        return "login"
    return None


def same_origin(request: Request) -> bool:
    """For a POST: false if a browser says it comes from another site's page (CSRF)."""
    origin = request.getHeader(b"origin")
    if not origin:
        return True  # not a browser's cross-site request (scripts, same-origin GET-style)
    if isinstance(origin, bytes):
        origin = origin.decode("latin-1", "replace")
    host = request.getHeader(b"host") or b""
    if isinstance(host, bytes):
        host = host.decode("latin-1", "replace")
    return bool(origin.split("://", 1)[-1].rstrip("/").lower() == host.lower())


def status(request: Request) -> Json:
    """The Security screen's facts about this client and the settings."""
    ip, known = client_ip(request), logged_in(request)
    # that the password is short is only told to those who know it
    weak = known and any(s.get("weak") for s in _load_sessions().values())
    return {"root_password": root_password(), "weak_password": weak, "min_password": MIN_PASSWORD, "client": ip, "inside": is_inside(ip), "https": bool(request.isSecure()),
            "local_name": is_local_name(_hostname(request)), "login_needed": login_needed(request),
            "logged_in": known, "sessions": session_count(), **settings()}


# ---------------------------------------------------------------- HTTPS


def tls_files() -> tuple[bytes, bytes]:
    """The HTTPS key and certificate (PEM), made once: BoxDeck's own (self-signed), so browsers warn
    on the first visit; the Security screen shows its fingerprint to check against."""
    if not (os.path.exists(TLS_KEY) and os.path.exists(TLS_CERT)):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", "3650", "-subj", "/CN=BoxDeck", "-keyout", TLS_KEY, "-out", TLS_CERT],
                       check=True, capture_output=True, timeout=60)
        os.chmod(TLS_KEY, 0o600)
        log("auth: made the HTTPS certificate")
    with open(TLS_KEY, "rb") as f:
        key = f.read()
    with open(TLS_CERT, "rb") as f:
        cert = f.read()
    return key, cert


def fingerprint(cert_pem: bytes) -> str:
    """SHA-256 of the certificate, as browsers show it (AB:CD:...)."""
    lines = cert_pem.decode("ascii").splitlines()
    der = base64.b64decode("".join(l for l in lines if l and not l.startswith("-----")))
    return ":".join("%02X" % b for b in hashlib.sha256(der).digest())
