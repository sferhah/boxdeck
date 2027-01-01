"""The favourites lists' IPTV entries: web streams, passed on as they are (no tuner, no encoder).

The browser or app never sees a stream's own address, which can hold a login: it knows the entry by an
id ("iptv:<id>" where a satellite channel has its service reference) and asks BoxDeck, which fetches the
stream with the headers the entry gives. An HLS stream is a playlist that names other playlists and
short pieces: each address in it is replaced by one of BoxDeck's.

Never an open proxy: only the lists' own entries are fetched, and what their playlists name (under
tokens nobody can make up). What comes from the internet can't lead to a device of the home network.

Each stream is read by a thread of its own; what goes to the browser is written by the web server's."""
from __future__ import annotations
import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple
from urllib.parse import quote, unquote, urljoin, urlsplit

from . import core
from .auth import is_local_name
from .core import Json, controller, log

PREFIX = "iptv:"
Request = Any  # a twisted.web request (Twisted has no type information on this PC)

TIMEOUT = 15.0  # seconds, to connect and for each read
CHUNK = 64 * 1024
WAITING = 4  # pieces read ahead of the browser
REDIRECTS = 6
MAX_PLAYLIST = 4 * 1024 * 1024
MAX_TOKENS = 5000  # addresses kept: hours of one stream's pieces, or a few streams at once
KEEP = 5.0  # seconds an entry's playlist is good for (a live one changes all the time)
LINK_KEEP = 30.0  # seconds without a player, after which a portal's link is forgotten
MAX_STREAMS = 40  # requests served at once
HLS_TYPE = "application/vnd.apple.mpegurl"
# Programs of the receiver that give a satellite channel under a web address (stream server, softcam's
# relay, multistream): they need the dish, and give what a browser can't play
DISH_PORTS = (8001, 8002, 9999, 17999)
OWN_HOSTS = ("localhost", "0.0.0.0", "::1", "::")
EXTENSIONS = (".m3u8", ".ts", ".m4s", ".mp4", ".m4a", ".m4v", ".aac", ".ac3", ".mp3", ".vtt", ".webvtt", ".key")
# Never from an entry: they belong to the connection
OWN_HEADERS = ("host", "range", "connection", "accept-encoding", "content-length", "transfer-encoding", "upgrade", "te")
# What may be sent on under its own type: another site's HTML must never run as BoxDeck's page
SAFE_TYPE = re.compile(r"^(audio/[\w.+-]+|video/[\w.+-]+|text/vtt|application/(mp4|ogg|octet-stream))$")


class Source(NamedTuple):
    """An entry's web address, with the headers it asks for."""
    url: str
    headers: tuple[tuple[str, str], ...]
    ref: str = ""  # the service reference, when a plugin must turn the address into a web one; or stalker.py ("stalker:...")
    # The headers are a login for this server alone (a Stalker portal's): a redirect to another one isn't followed. A list's
    # entry gives its own for the stream, which providers often have on another server: they follow it there
    private: bool = False


class Refused(Exception):
    """The stream can't be had: the message is for the page. status: the server's answer, if it gave one."""

    def __init__(self, message: str, status: int = 0) -> None:
        Exception.__init__(self, message)
        self.status = status


class Moved(Refused):
    """A private source's server leads to another one, which wasn't asked anything. to: that server ("https://host:port")."""

    def __init__(self, to: str) -> None:
        Refused.__init__(self, "The channel's server can't be reached")
        self.to = to


# ---------------------------------------------------------------- addresses only a plugin understands

# What a player understands by itself: no plugin is asked for it
STANDARD = ("http", "https", "rtsp", "rtmp", "rtmps", "rtp", "udp", "mms", "srt", "ftp", "file")


def resolvers() -> list[Any]:
    """The installed plugins that turn a list's code (pluto://5e46ae80...) into a web address when the channel is played.
    Enigma2 asks them all in turn (Navigation.serviceHook), and each knows its own codes; BoxDeck does the same."""
    try:
        from Components.PluginComponent import plugins
        from Plugins.Plugin import PluginDescriptor
        return list(plugins.getPlugins(PluginDescriptor.WHERE_PLAYSERVICE))  # not in every image
    except (ImportError, AttributeError):
        return []


def resolve(source: Source) -> str:
    """The web address of an entry, asked for each time (it holds a token that expires). It can take seconds: from
    a stream's own thread only."""
    if not source.ref:
        return source.url
    if source.ref.startswith(stalker.PREFIX):
        return stalker.open_link(source.ref[len(stalker.PREFIX):])
    from enigma import eServiceReference
    for plugin in resolvers():
        try:
            url, error = plugin(service=eServiceReference(source.ref))
        except Exception as e:
            url, error = None, type(e).__name__
        if error:  # it is this one's code, or it broke: the next may still know it
            log("iptv: the plugin %s gave no address: %s" % (getattr(plugin, "name", "?"), error))
        elif url and urlsplit(str(url)).scheme.lower() in ("http", "https"):
            return str(url)
    raise Refused("The channel's server can't be reached")


# ---------------------------------------------------------------- the entries


def parse(ref: str) -> Source | None:
    """The web address in a service reference: 4097:0:1:0:0:0:0:0:0:0:http%3a//host/path#User-Agent=x&Referer=y:Name.
    None if there is none that BoxDeck can fetch itself."""
    f = ref.split(":")
    if len(f) < 11 or not f[10]:
        return None
    url, _, extra = unquote(f[10]).strip().partition("#")
    if re.search(r"[\x00-\x20\x7f]", url.strip()):
        url = quote(url, safe="%/:=&?~+!$,;'@()*[]")
    try:
        u = urlsplit(url)
        host, port = u.hostname, u.port
    except ValueError:
        return None
    if host and u.scheme.lower() not in STANDARD and resolvers():  # which plugin knows it shows when it is played
        return Source(url, (), ":".join(f[:11]))
    if u.scheme.lower() not in ("http", "https") or not host:
        return None
    if stalker.name_in(url):  # target() completes it: the lists needn't be looked up for each entry here
        return Source(url, (), stalker.PREFIX + stalker.name_in(url))
    if port in DISH_PORTS and (host in OWN_HOSTS or host.startswith("127.")):
        return None
    headers = []
    for part in extra.split("&"):
        name, eq, value = part.partition("=")
        if eq and re.match(r"^[A-Za-z][A-Za-z0-9-]*$", name) and name.lower() not in OWN_HEADERS and value.isprintable():
            headers.append((name, value))
    return Source(url, tuple(headers))


_keys: dict[str, bytes] = {}  # {file: the secret in it}


def _secret() -> bytes:
    """Makes the ids: kept, so a channel keeps its id; secret, so an id says nothing of the address."""
    path = os.path.join(core.E2DIR, "boxdeck-iptv.key")
    if path not in _keys:
        try:
            with open(path, "rb") as f:
                key = f.read()
        except OSError:
            key = b""
        if len(key) < 32:
            key = secrets.token_hex(32).encode()
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        _keys[path] = key
    return _keys[path]


def _sign(text: str) -> str:
    return hmac.new(_secret(), text.encode("utf-8", "surrogateescape"), hashlib.sha256).hexdigest()[:32]


class _Index(object):
    """The entries by id, read again when a list changes."""
    seen: object = None
    entries: dict[str, tuple[str, str]] = {}  # {id: (service reference, name)}
    ids: dict[str, str] = {}  # {service reference: id}


def id_of(ref: str) -> str:
    """The id of an entry; "" if BoxDeck can't fetch it."""
    ref = ":".join(ref.split(":")[:11])  # without the name
    found = _Index.ids.get(ref, "")
    if not found and parse(ref):  # one it can't fetch is looked at again: its plugin may load later
        found = _Index.ids[ref] = _sign(ref)
    return found


def name_of(ref: str, desc: str) -> str:
    return desc or unquote(":".join(ref.split(":")[11:])).strip() or "IPTV"


def entries() -> dict[str, tuple[str, str]]:
    ctl = controller()
    files = [f for f in ctl._bouquet_files() if f.endswith(".tv")]
    seen = (core.E2DIR, bool(resolvers()), [(f, os.stat(os.path.join(core.E2DIR, f)).st_mtime_ns) for f in files])
    if seen != _Index.seen:
        _Index.ids = {}
        found: dict[str, tuple[str, str]] = {}
        for f in files:
            for _, ref, desc in ctl._parse_bouquet(f)[2]:
                if ctl._classify(ref)[0] == "iptv" and id_of(ref):
                    found.setdefault(id_of(ref), (ref, name_of(ref, desc)))
        _Index.entries, _Index.seen = found, seen
    return _Index.entries


def find(ref: str) -> tuple[str, str] | None:
    """(service reference, name) of "iptv:<id>"."""
    return entries().get(ref[len(PREFIX):].strip(":")) if ref.startswith(PREFIX) else None


def epg_refs(refs: Iterable[str]) -> dict[str, str]:
    """{channel: the service reference the EPG knows it by}: its own for a satellite channel; for an IPTV entry,
    the DVB numbers it carries (EPG importers use them), left out if it has none."""
    known = entries()  # once: it looks at every list's date
    out: dict[str, str] = {}
    for ref in refs:
        if not ref.startswith(PREFIX):
            out[ref] = ref
        elif ref[len(PREFIX):] in known:
            f = known[ref[len(PREFIX):]][0].split(":")
            if any(x.strip("0") for x in f[3:7]):
                out[ref] = "1:0:%s:0:0:0:" % ":".join(f[2:7])
    return out


# ---------------------------------------------------------------- fetching


def _place(url: str) -> tuple[str, int]:
    u = urlsplit(url)
    return (u.hostname or "").lower(), u.port or (443 if u.scheme.lower() == "https" else 80)


def _allowed(ip: str, url: str, source: Source) -> bool:
    """Whether this address may be fetched for this entry: anything on the internet; at home, only the very
    device and port the entry itself names."""
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.is_global and not addr.is_multicast:
        return True
    return _place(url) == _place(source.url) and is_local_name(_place(url)[0])


def _connect(url: str, source: Source) -> socket.socket:
    """Connected to one of the addresses checked: the name isn't looked up again in between."""
    host, port = _place(url)
    error: Exception = Refused("The channel's server can't be reached")
    for family, kind, proto, _, addr in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        if not _allowed(str(addr[0]), url, source):
            log("iptv: refused an address of the home network that the entry doesn't name")
            continue
        s = socket.socket(family, kind, proto)
        try:
            s.settimeout(TIMEOUT)
            s.connect(addr)
            return s
        except OSError as e:
            s.close()
            error = e
    raise error


_tls: list[ssl.SSLContext] = []  # made once: reading the certificates takes time


def _tls_context() -> ssl.SSLContext:
    if not _tls:
        _tls.append(ssl.create_default_context())
    return _tls[0]


class Answer(object):
    """An open answer of a stream's server."""

    def __init__(self, url: str, sock: socket.socket, connection: http.client.HTTPConnection, response: http.client.HTTPResponse) -> None:
        self.url, self.sock, self.connection, self.response = url, sock, connection, response
        self.first = b""  # read already, to see what it is

    def header(self, name: str) -> str:
        return self.response.getheader(name) or ""

    def peek(self) -> bytes:
        if not self.first:
            self.first = self.response.read1(CHUNK)
        return self.first

    def read(self) -> bytes:
        data, self.first = self.first or self.response.read1(CHUNK), b""
        if not data and self.response.length:
            raise EOFError("cut short")
        return data

    def read_all(self) -> bytes:
        data = self.first + self.response.read(MAX_PLAYLIST)
        self.first = b""
        if data[:2] == b"\x1f\x8b":  # compressed all the same
            data = zlib.decompress(data, 47)  # 47: gzip's kind
        return data

    def abort(self) -> None:
        """From another thread: ends a read that is waiting."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self) -> None:
        self.response.close()
        self.connection.close()


def fetch(url: str, source: Source, byte_range: str = "") -> Answer:
    """Asks for a stream (or a piece of it), following redirects. Refused if it can't be had."""
    asked = _place(url)[0]
    for _ in range(REDIRECTS):
        u = urlsplit(url)
        host, port = _place(url)
        headers = {"user-agent": "Mozilla/5.0", "accept": "*/*", "accept-encoding": "identity", "connection": "close",
                   "host": u.netloc.rpartition("@")[2]}
        if u.username:
            login = "%s:%s" % (unquote(u.username), unquote(u.password or ""))
            headers["authorization"] = "basic " + base64.b64encode(login.encode("utf-8")).decode()
        for name, value in source.headers:
            headers[name.lower()] = value
        if byte_range:
            headers["range"] = byte_range
        connection = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        try:
            sock = _connect(url, source)
            connection.sock = sock  # closed with it from here on
            if u.scheme.lower() == "https":
                sock = connection.sock = _tls_context().wrap_socket(sock, server_hostname=host)
            path = quote((u.path or "/") + ("?" + u.query if u.query else ""), safe="%/:=&?~+!$,;'@()*[]|")
            connection.request("GET", path, headers={k.title(): v for k, v in headers.items()})
            response = connection.getresponse()
        except (OSError, http.client.HTTPException, UnicodeError) as e:
            connection.close()
            log("iptv: %s from %s" % (type(e).__name__, host))
            raise Refused("The channel's server can't be reached") from None
        except BaseException:
            connection.close()
            raise
        answer = Answer(url, sock, connection, response)
        to = response.getheader("location")
        if response.status in (301, 302, 303, 307, 308) and to:
            answer.close()
            url = urljoin(url, to)
            if urlsplit(url).scheme.lower() not in ("http", "https"):
                break
            if source.private and _place(url)[0] != asked:
                raise Moved("%s://%s" % (urlsplit(url).scheme.lower(), urlsplit(url).netloc.rpartition("@")[2]))
            continue
        if response.status not in (200, 206):
            answer.close()
            raise Refused("The channel's server refused the stream (error %d)" % response.status, response.status)
        return answer
    raise Refused("The channel's server can't be reached")


# ---------------------------------------------------------------- playlists


_tokens: OrderedDict[str, tuple[str, Source]] = OrderedDict()  # {token: (address, the entry it comes from)}
_lock = threading.Lock()


def token(url: str, source: Source) -> str:
    """BoxDeck's name for an address a playlist gives: the same each time, as players expect."""
    name = _sign("%s\n%r" % (url, source))
    with _lock:
        _tokens[name] = (url, source)
        _tokens.move_to_end(name)
        while len(_tokens) > MAX_TOKENS:
            _tokens.popitem(last=False)
    return name


def rewrite(text: str, base: str, source: Source) -> str:
    """An HLS playlist with BoxDeck's addresses, relative to the playlist's own."""
    def ours(uri: str) -> str:
        url = urljoin(base, uri.strip())
        if urlsplit(url).scheme.lower() not in ("http", "https"):
            return uri  # data:, or a protected stream's key: not to be fetched
        ext = os.path.splitext(urlsplit(url).path)[1].lower()
        return "s" + token(url, source) + (ext if ext in EXTENSIONS else "")

    out = []
    for line in text.lstrip("\ufeff").splitlines():
        if line.startswith("#EXT"):
            out.append(re.sub(r'([A-Z0-9-]*(?:URI|ASSET-LIST))="([^"]*)"', lambda m: '%s="%s"' % (m.group(1), ours(m.group(2))), line))
        elif line.strip() and not line.startswith("#"):  # a remark could hold an address: left out
            out.append(ours(line))
    return "\n".join(out) + "\n"


def _is_playlist(answer: Answer) -> bool:
    """By what it holds: Pluto TV's server gives some pieces of video a playlist's type."""
    start = answer.peek()
    if start[:2] == b"\x1f\x8b":  # compressed: only its type can tell
        return "mpegurl" in answer.header("Content-Type").lower()
    start = start.lstrip(b"\xef\xbb\xbf \r\n")
    return start.startswith(b"#EXTM3U") or ("mpegurl" in answer.header("Content-Type").lower() and start.startswith((b"http://", b"https://", b"#EXT")))


def open_stream(url: str, source: Source, byte_range: str = "") -> tuple[Answer, str | None]:
    """(answer, playlist): the playlist's text for HLS, None for a stream or a piece. A simple playlist (a radio's
    .m3u, with one address) is followed."""
    for _ in range(3):
        answer = fetch(url, source, byte_range)
        try:
            if not _is_playlist(answer):
                return answer, None
            text = answer.read_all().decode("utf-8", "replace")
        except (OSError, EOFError, http.client.HTTPException):
            answer.close()
            raise Refused("The channel's server can't be reached") from None
        answer.close()
        if "#EXT-X-" in text:
            return answer, text
        link = next((x.strip() for x in text.splitlines() if x.strip() and not x.startswith("#")), "")
        url = urljoin(answer.url, link)
        if not link or urlsplit(url).scheme.lower() not in ("http", "https"):
            break
    raise Refused("The channel's server can't be reached")


_just_seen: dict[Source, tuple[float, str, str]] = {}  # {entry: (when, its playlist's address, the playlist)}


def remember(source: Source, url: str, playlist: str) -> None:
    """The page asks what an entry is, then for the entry: its playlist needn't be fetched twice."""
    with _lock:
        for old in [s for s, seen in _just_seen.items() if time.monotonic() - seen[0] > KEEP]:
            del _just_seen[old]
        _just_seen[source] = (time.monotonic(), url, playlist)


def recall(source: Source) -> tuple[str, str] | None:
    """Once: (address, playlist) if it was fetched a moment ago."""
    with _lock:
        seen = _just_seen.pop(source, None)
    return seen[1:] if seen and time.monotonic() - seen[0] <= KEEP else None


_links: dict[Source, tuple[float, str]] = {}  # {a portal's channel in HLS: (when it was last read, its link)}


def current(source: Source) -> str:
    """The link a player is reading an HLS channel from: it asks for the playlist every few seconds, and the portal
    shouldn't be asked for a new link each time. "" if there is none."""
    with _lock:
        for old in [s for s, (when, _) in _links.items() if time.monotonic() - when > LINK_KEEP]:
            del _links[old]
        return _links[source][1] if source in _links else ""


def portal_channels() -> set[str]:
    """The portals' channels ("stalker:...") that BoxDeck is passing on now."""
    with _lock:
        read = {s.ref for s, (when, _) in _links.items() if time.monotonic() - when <= LINK_KEEP}
    return {ref for ref in read | {t.source.ref for t in list(Transfer.running)} if ref.startswith(stalker.PREFIX)}


def _content_type(answer: Answer) -> str:
    given = answer.header("Content-Type").split(";")[0].strip().lower()
    if answer.peek()[:1] == b"\x47" and not given.startswith("audio/"):
        return "video/mp2t"  # MPEG-TS, under whatever name
    if SAFE_TYPE.match(given):
        return given
    return "video/mp2t" if urlsplit(answer.url).path.lower().endswith(".ts") else "application/octet-stream"


# ---------------------------------------------------------------- answering


class Watched(object):
    """An entry somebody watches: over HLS it is one short request after another, counted together."""
    def __init__(self, name: str, who: str) -> None:
        self.name, self.who = name, who
        self.began = self.last = time.monotonic()
        self.sent = 0

    def add(self, size: int) -> None:
        self.last = time.monotonic()
        self.sent += size


WATCHED_KEEP = 20.0  # seconds without anything asked for or sent, after which nobody watches it any more
_watched: dict[tuple[Source, str], Watched] = {}  # used on the web server's loop alone
_names: dict[Source, str] = {}  # the entries played: their pieces' addresses don't say which one they are of


def _watching(source: Source, request: Request) -> Watched:
    from . import viewers
    who = viewers.who(request)
    _forget_gone()
    found = _watched.setdefault((source, who), Watched(_names.get(source, "IPTV"), who))
    found.add(0)
    return found


def _forget_gone() -> None:
    now = time.monotonic()
    for key in [k for k, w in _watched.items() if now - w.last > WATCHED_KEEP]:
        del _watched[key]


def watched() -> list[Json]:
    """For the Receiver usage screen: never an address."""
    _forget_gone()
    return [{"id": "web%x" % id(w), "kind": "iptv", "name": w.name, "quality": None, "converted": None, "who": w.who, "tuner": None,
             "seconds": int(time.monotonic() - w.began), "sent": w.sent} for w in _watched.values()]


class Transfer(object):
    """One request: a thread fetches, the web server's loop writes. Works as the request's producer too, which
    tells the thread to wait while the browser is slower than the stream."""
    running: set["Transfer"] = set()

    def __init__(self, request: Request, url: str, source: Source, only_kind: bool = False, hls_address: str = "") -> None:
        self.request, self.url, self.source = request, url, source
        self.only_kind, self.hls_address = only_kind, hls_address
        self.closed = False
        self.answer: Answer | None = None
        self.go = threading.Event()
        self.go.set()
        self.room = threading.Semaphore(WAITING)
        value = request.getHeader(b"range") or b""
        value = value.decode("latin-1") if isinstance(value, bytes) else str(value)
        self.range = value if re.match(r"^bytes=[0-9, -]+$", value) and not only_kind else ""
        request.notifyFinish().addErrback(lambda _: self.stopProducing())

    def start(self) -> None:
        Transfer.running.add(self)
        self.watched = None if self.only_kind else _watching(self.source, self.request)
        threading.Thread(target=self._work, name="boxdeck-iptv", daemon=True).start()

    # the producer's side: the web server's loop calls these
    def pauseProducing(self) -> None:
        self.go.clear()

    def resumeProducing(self) -> None:
        self.go.set()

    def stopProducing(self) -> None:
        """The browser left."""
        self.closed = True
        self.go.set()
        self.room.release()
        if self.answer is not None:
            self.answer.abort()

    def replaced(self) -> None:
        """The same page asks for something else (core.only_stream())."""
        if not self.closed:
            try:
                self._end()
            except Exception:  # its browser has just left
                pass
            self.stopProducing()

    # the thread's side
    def _loop(self, fn: Callable[..., None], *args: object) -> None:
        from twisted.internet import reactor

        def run() -> None:
            if not self.closed:
                fn(*args)
        reactor.callFromThread(run)

    def _work(self) -> None:
        try:
            self._serve()
        except Refused as e:
            self._loop(self._refuse, str(e))
        except Exception as e:  # the stream broke off, or the browser left
            if not self.closed:
                log("iptv: the stream ended: %s" % type(e).__name__)
            self._loop(self._broken)
        finally:
            if self.answer is not None:
                self.answer.close()
            Transfer.running.discard(self)

    def _serve(self) -> None:
        seen = recall(self.source) if self.url == self.source.url and not self.only_kind and not self.hls_address else None
        if seen:
            self._loop(self._whole, 200, HLS_TYPE, rewrite(seen[1], seen[0], self.source).encode("utf-8"))
            return
        self.answer, playlist = self._open()
        if self.closed:
            return
        if self.only_kind:
            kind = "hls" if playlist is not None else "ts" if _content_type(self.answer) == "video/mp2t" else "file"
            if playlist is not None:
                remember(self.source, self.answer.url, playlist)
            self.answer.close()  # before the page asks again: some servers allow one connection
            self._loop(self._whole, 200, "application/json", json.dumps({"kind": kind}).encode())
            return
        if playlist is not None:
            if self.hls_address:  # an app asked for .ts: the address tells it what it gets
                remember(self.source, self.answer.url, playlist)
                self._loop(self._redirect)
                return
            self._loop(self._whole, 200, HLS_TYPE, rewrite(playlist, self.answer.url, self.source).encode("utf-8"))
            return
        headers = [("Content-Type", _content_type(self.answer))]
        for name in ("Content-Length", "Content-Range", "Accept-Ranges"):
            if re.match(r"^[\w /*-]+$", self.answer.header(name)):
                headers.append((name, self.answer.header(name)))
        self._loop(self._begin, self.answer.response.status, headers)
        while not self.closed:
            data = self.answer.read()
            if not data:
                break
            self.go.wait()
            self.room.acquire()
            self._loop(self._write, data)
        self._loop(self._end)

    def _open(self) -> tuple[Answer, str | None]:
        if self.url != self.source.url:
            return open_stream(self.url, self.source, self.range)
        link = current(self.source)
        opened = None
        if link:
            try:
                opened = open_stream(link, self.source, self.range)
            except Refused:  # it has expired
                pass
        if opened is None:
            link = resolve(self.source)
            opened = open_stream(link, self.source, self.range)
        if self.source.ref.startswith(stalker.PREFIX):
            with _lock:
                _links.pop(self.source, None)
                if opened[1] is not None:
                    _links[self.source] = (time.monotonic(), link)
        return opened

    # back on the web server's loop
    def _begin(self, code: int, headers: list[tuple[str, str]]) -> None:
        self.request.setResponseCode(code)
        self.request.setHeader(b"Cache-Control", b"no-store")
        self.request.setHeader(b"X-Content-Type-Options", b"nosniff")
        for name, value in headers:
            self.request.setHeader(name.encode(), value.encode("latin-1"))
        if self.request.method == b"HEAD":
            self._end()
            self.stopProducing()
            return
        self.request.registerProducer(self, True)
        self.producing = True

    producing = False
    watched: Watched | None = None

    def _broken(self) -> None:
        if not self.producing:
            self._refuse("The channel's server can't be reached")
            return
        transport = getattr(self.request, "transport", None)
        self._end()
        if transport is not None:  # else the browser would wait for the bytes announced
            transport.loseConnection()

    def _refuse(self, why: str) -> None:
        from . import i18n
        why = i18n.answer(self.request, why)
        body = json.dumps({"error": why}) if self.only_kind else why
        self._whole(502, "application/json" if self.only_kind else "text/plain; charset=utf-8", body.encode("utf-8"))

    def _write(self, data: bytes) -> None:
        if core.left_unnoticed(self.request):
            self.stopProducing()
            return
        self.request.write(data)
        if self.watched:
            self.watched.add(len(data))
        self.room.release()

    def _end(self) -> None:
        if self.producing:
            self.request.unregisterProducer()
        self.closed = True
        self.request.finish()

    def _whole(self, code: int, ctype: str, body: bytes) -> None:
        self.request.setResponseCode(code)
        self.request.setHeader(b"Content-Type", ctype.encode())
        self.request.setHeader(b"Cache-Control", b"no-store")
        self.request.setHeader(b"X-Content-Type-Options", b"nosniff")
        self.request.setHeader(b"Content-Length", str(len(body)).encode())
        self.request.write(body)
        if self.watched:
            self.watched.add(len(body))
        self._end()

    def _redirect(self) -> None:
        self.request.setHeader(b"Location", self.hls_address.encode())
        self._whole(302, "text/plain; charset=utf-8", b"")


def target(name: str) -> tuple[str, Source] | None:
    """What an address of BoxDeck's stands for: "<id>.m3u8" an entry, "s<token>.ts" an address of its playlists."""
    name = name.split(".")[0]
    if name.startswith("s"):
        with _lock:
            known = _tokens.get(name[1:])
            if known:
                _tokens.move_to_end(name[1:])
        return known
    found = entries().get(name)
    source = parse(found[0]) if found else None
    if source and source.ref.startswith(stalker.PREFIX):
        source = stalker.source_of(source.ref)
    return (source.url, source) if source else None


def serve(request: Request, name: str, only_kind: bool = False, hls_address: str = "") -> int:
    """Starts answering; the HTTP error code if it can't (0: started)."""
    what = target(name)
    if what is None:
        return 404
    if len(Transfer.running) >= MAX_STREAMS:
        return 503
    entry = entries().get(name.split(".")[0])
    if entry:
        _names[what[1]] = entry[1]
    transfer = Transfer(request, what[0], what[1], only_kind, hls_address)
    if core.only_stream(request, transfer):
        transfer.start()
    else:
        transfer.replaced()
    return 0


from . import stalker  # noqa: E402  (at the end: it is built on this module)
