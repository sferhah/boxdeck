"""A server for BoxDeck TV without a receiver or Enigma2: the protocol of docs/PROTOCOL.md, with made-up channels.
To try the app without disturbing the TV, and to show that it needs nothing but the protocol.

    python tools/testserver.py                              on this computer only, port 8099
    python tools/testserver.py --lan                        for phones and televisions of the home network too
    python tools/testserver.py --password right --user kids:secret     asks for a login
    python tools/testserver.py --without epg,transcoding    a server that can do less

Python alone is enough: it draws the picture itself (the channel's number above, the seconds of the clock below; no sound)."""
from __future__ import annotations
import argparse
import hmac
import json
import re
import secrets
import socket
import struct
import threading
import time
import zlib
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, NamedTuple, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit

API_VERSION = 2
API_VERSION_MIN = 2  # the oldest an app may be made for
CAPABILITIES = ("epg", "iptv", "log", "logos", "transcoding", "users")
QUALITIES = [{"id": "hd", "label": "HD 720p"}, {"id": "low", "label": "Low 360p"}]  # the picture is the same
AHEAD = 3  # seconds of stream sent at once, then as time passes
VIEWER = re.compile(r"^([0-9a-f]{32})-([0-9]{1,9})$")
COOKIE = "testserver_login"  # any name: the app sends back what it was given
PIECE = 2  # seconds in a piece of an HLS stream
LASTS = 60  # seconds of what has an end
RATE = 8000  # of its sound, a byte each
Json = dict[str, Any]


class Channel(NamedTuple):
    number: int
    ref: str  # any text: the app must give it back as it is
    name: str
    does: str = "play"  # or "end" or "silence", after 10 s; or the HTTP error it answers
    sat: Optional[int] = None

    def shown(self, qualities: list[str]) -> Json:
        """What an app shows of it, and where it opens it."""
        if self.ref.startswith("iptv:"):  # only this server looks at that; one that knows what it sends says so
            if self.ref.startswith("iptv:file"):
                return {"icon": "web", "badge": "IPTV", "qualities": [], "stream": "iptv/" + self.ref[5:], "kind": "file"}
            known = not self.ref.startswith("iptv:hls")
            return {"icon": "web", "badge": "IPTV", "qualities": [], "stream": "iptv/" + self.ref[5:] + (".ts" if known else ""), "kind": "ts" if known else None}
        east = self.sat is not None and self.sat <= 1800
        badge = None if self.sat is None else "%.1f\u00b0%s" % ((self.sat if east else 3600 - self.sat) / 10, "E" if east else "W")
        return {"icon": "satellite", "badge": badge, "qualities": qualities, "stream": "stream?ref=" + quote(self.ref, safe=""), "kind": "ts"}


LISTS: dict[str, tuple[str, list[Channel]]] = {
    "works": ("Channels that work", [
        Channel(1, "one", "Test One", sat=192),
        Channel(2, "a ref/with & every? kind=of #sign:é", "Test Two", sat=3530),
        Channel(3, "three", "Test Three"),
    ]),
    "fails": ("Channels that fail", [
        Channel(11, "ends", "Ends after 10 s", "end"),
        Channel(12, "silent", "Goes silent after 10 s", "silence"),
        Channel(13, "busy", "Busy (409)", "409"),
        Channel(14, "elsewhere", "Never zap (423)", "423"),
        Channel(15, "nosignal", "No signal (502)", "502"),
        Channel(16, "encrypted", "Encrypted (504)", "504"),
    ]),
    "iptv": ("IPTV", [
        Channel(21, "iptv:hls1", "HLS"),
        Channel(22, "iptv:ts1", "MPEG-TS"),
        Channel(23, "iptv:hlsend", "HLS with an end"),
        Channel(24, "iptv:file1", "A sound with an end"),
    ]),
}
CHANNELS = {c.ref: c for _, channels in LISTS.values() for c in channels}

# ---------------------------------------------------------------- the picture: H.264 whose blocks are given as they are

WIDTH, HEIGHT, FPS = 20, 15, 25  # in blocks of 16 pixels: 320x240
FONT = [[7, 5, 5, 5, 7], [2, 6, 2, 2, 7], [7, 1, 7, 4, 7], [7, 1, 7, 1, 7], [5, 5, 7, 1, 1],
        [7, 4, 7, 1, 7], [7, 4, 7, 5, 7], [7, 1, 1, 1, 1], [7, 5, 7, 5, 7], [7, 5, 7, 1, 7]]  # 3 bits a line


def _ue(n: int) -> str:
    """H.264's way to write a number."""
    bits = bin(n + 1)[2:]
    return "0" * (len(bits) - 1) + bits


def _bytes(bits: str) -> bytes:
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _nal(first: int, body: bytes) -> bytes:
    """A unit of the stream; no "start of unit" may appear inside by chance."""
    out = bytearray()
    zeros = 0
    for b in body if len(body) < 1000 else body[:16]:  # the blocks further on hold no two zeros in a row
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return b"\0\0\0\1" + bytes([first]) + bytes(out) + (body[16:] if len(body) >= 1000 else b"")


_SETUP = (_nal(0x67, bytes([66, 0xC0, 30]) + _bytes(_ue(0) + _ue(4) + _ue(2) + _ue(1) + "0" + _ue(WIDTH - 1) + _ue(HEIGHT - 1) + "11001"))
          + _nal(0x68, _bytes(_ue(0) + _ue(0) + "00" + _ue(0) + _ue(0) + _ue(0) + "000" + _ue(0) * 3 + "1001")))
_NEW_PICTURE = b"\0\0\0\1\x09\xF0"


def _block(y: int, cb: int, cr: int) -> bytes:
    return bytes([y]) * 256 + bytes([cb]) * 64 + bytes([cr]) * 64


def _drawn(number: int, second: int) -> bytes:
    """A whole picture."""
    back, white = _block(70, 60 + number * 47 % 140, 60 + number * 83 % 140), _block(235, 128, 128)
    lit: set[tuple[int, int]] = set()
    for top, text in ((1, str(number)), (8, "%02d" % (second % 60))):
        left = (WIDTH - 4 * len(text) + 1) // 2
        for i, digit in enumerate(text):
            for row, line in enumerate(FONT[int(digit)]):
                lit.update((left + 4 * i + col, top + row) for col in range(3) if line & 4 >> col)
    blocks = [white if (x, y) in lit else back for y in range(HEIGHT) for x in range(WIDTH)]
    head = _bytes(_ue(0) + _ue(7) + _ue(0) + "0" * 8 + _ue(0) + "00" + _ue(0) + _ue(1) + _ue(25))
    return _nal(0x65, head + b"\x0D\0".join(blocks) + b"\x80")


def _same(frame: int) -> bytes:
    """The picture before, once more."""
    return _nal(0x41, _bytes(_ue(0) + _ue(5) + _ue(0) + format(frame, "08b") + "000" + _ue(0) + _ue(1) + _ue(WIDTH * HEIGHT) + "1"))


# ---------------------------------------------------------------- MPEG-TS

PMT, VIDEO = 0x100, 0x101


def _crc(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = (crc << 1 ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc


def _table(pid: int, table: int, ident: int, body: bytes, count: int) -> bytes:
    data = struct.pack(">BHHBBB", table, 0xB000 | len(body) + 9, ident, 0xC1, 0, 0) + body
    data = b"\0" + data + struct.pack(">I", _crc(data))
    return struct.pack(">BHB", 0x47, 0x4000 | pid, 0x10 | count % 16) + data.ljust(184, b"\xFF")


def _packets(data: bytes, clock: int, count: int) -> list[bytes]:
    """One picture's packets; clock: 90000 a second."""
    out: list[bytes] = []
    while data:
        extra = b""
        if not out:
            extra = b"\x10" + struct.pack(">IH", clock >> 1 & 0xFFFFFFFF, (clock & 1) << 15 | 0x7E00)
        room = 184 - (len(extra) + 1 if extra else 0)
        if len(data) < room:  # the last one is filled up
            fill = room - len(data)
            if not extra:
                fill -= 1  # the length's own byte
                extra = b"\0" if fill else b""
                fill -= len(extra)
                field = bytes([len(extra) + fill]) + extra + b"\xFF" * fill
            else:
                field = bytes([len(extra) + fill]) + extra + b"\xFF" * fill
        else:
            field = bytes([len(extra)]) + extra if extra else b""
        take = 184 - len(field)
        out.append(struct.pack(">BHB", 0x47, (0 if out else 0x4000) | VIDEO, (0x30 if field else 0x10) | (count + len(out)) % 16) + field + data[:take])
        data = data[take:]
    return out


def second_of(number: int, second: int) -> bytes:
    """One second of a channel, always the same for the same second: they follow each other without a gap."""
    def made(start: int) -> list[bytes]:
        out: list[bytes] = []
        for i in range(FPS):
            picture = _NEW_PICTURE + (_SETUP + _drawn(number, second) if i == 0 else _same(i))
            at = (second * FPS + i) * 90000 // FPS % (1 << 33)
            shown = (at + 45000) % (1 << 33)
            stamp = bytes([0x21 | shown >> 29 & 0x0E, shown >> 22 & 0xFF, shown >> 14 & 0xFE | 1, shown >> 7 & 0xFF, shown << 1 & 0xFE | 1])
            out += _packets(b"\0\0\1\xE0\0\0\x80\x80\x05" + stamp + picture, at, start + len(out))
        return out
    global _per_second
    if not _per_second:
        _per_second = len(made(0))  # each second has as many packets, so their count is known without the ones before
    pat = _table(0, 0, 1, struct.pack(">HH", 1, 0xE000 | PMT), second)
    pmt = _table(PMT, 2, 1, struct.pack(">HHBHH", 0xE000 | VIDEO, 0xF000, 0x1B, 0xE000 | VIDEO, 0xF000), second)
    return pat + pmt + b"".join(made(second * _per_second))


_per_second = 0


def sound() -> bytes:
    """A WAV file: a tone that gets lower every 10 seconds, so one hears where one is."""
    data = bytearray()
    for i in range(LASTS * RATE):
        period = 16 + 4 * (i // RATE // 10)
        data.append(108 + abs(i % period * 2 - period) * 40 // period)
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE, 1, 8)
            + b"data" + struct.pack("<I", len(data)) + bytes(data))


def logo(number: int) -> bytes:
    """A PNG: a square of one colour."""
    def part(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    colour = bytes([80 + number * 47 % 170, 80 + number * 83 % 170, 80 + number * 29 % 170])
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress((b"\0" + colour * 64) * 64)) + part(b"IEND", b""))


# ---------------------------------------------------------------- the protocol


class Refused(Exception):
    def __init__(self, code: int, why: str) -> None:
        super().__init__(why)
        self.code = code


class TestServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], password: str = "", users: Optional[dict[str, str]] = None,
                 without: tuple[str, ...] = (), quiet: bool = False, version: int = API_VERSION,
                 version_min: int = API_VERSION_MIN, id: Optional[str] = None) -> None:
        self.password, self.users, self.quiet = password, users or {}, quiet
        self.version, self.version_min, self.id = version, version_min, id
        self.can = [c for c in CAPABILITIES if c not in without]
        self.logins: dict[str, str] = {}  # {token: user, "" for everything}
        self.log: list[str] = []
        self.viewers: dict[str, tuple[int, socket.socket]] = {}  # {an app's own number: (its last count, the connection)}
        self.viewers_lock = threading.Lock()
        self.closing = threading.Event()
        super().__init__(address, Handler)

    def server_close(self) -> None:
        self.closing.set()
        super().server_close()

    def lists(self, user: str) -> dict[str, tuple[str, list[Channel]]]:
        """A user is shown the first list only."""
        return {k: v for k, v in LISTS.items() if (k != "iptv" or "iptv" in self.can) and (not user or k == "works")}


def programme(channel: Channel, after: int = 0) -> Json:
    begin = (int(time.time()) // 1800 + after) * 1800
    return {"begin": begin, "duration": 1800, "title": "%s, the programme of %s" % (channel.name, time.strftime("%H:%M", time.localtime(begin)))}


class Handler(BaseHTTPRequestHandler):
    server: TestServer

    def log_message(self, format: str, *args: Any) -> None:
        line = "%s %s" % (time.strftime("%H:%M:%S"), format % args)
        self.server.log = self.server.log[-199:] + [line]
        if not self.server.quiet:
            print(line, flush=True)

    def _send(self, code: int, kind: str, body: bytes, cookie: str = "") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, body: Json, code: int = 200, cookie: str = "") -> None:
        self._send(code, "application/json; charset=utf-8", json.dumps(body, ensure_ascii=False).encode(), cookie)

    def _who(self) -> tuple[Optional[str], str]:
        """(who is logged in: a user, "" for everything, None for nobody; their token). Without a password, everybody
        is let in, but a user's app stays that user's."""
        token = self._token()
        user = self.server.logins.get(token)
        if user is not None:
            return user, token
        return (None if self.server.password or token.startswith("user-") else ""), ""

    def _token(self) -> str:
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        return cookies[COOKIE].value if COOKIE in cookies else ""

    def do_GET(self) -> None:
        self._answer({})

    def _body(self) -> bytes:
        """The app sends its JSON in chunks, without saying its length first."""
        if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))
        out = b""
        while True:
            size = int(self.rfile.readline(100).split(b";")[0], 16)
            if not size:
                break
            if size < 0 or len(out) + size > 1 << 20:
                raise ConnectionError("too much")
            out += self.rfile.read(size)
            self.rfile.readline(100)
        while self.rfile.readline(1000).strip():
            pass
        return out

    def do_POST(self) -> None:
        data = self._body()
        if self.headers.get_content_type() != "application/json":
            return self._json({"error": "Send JSON (Content-Type: application/json)"}, 415)
        try:
            body = json.loads(data or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self._json({"error": "Body must be a JSON object"}, 400)
        self._answer(body)

    def _answer(self, body: Json) -> None:
        url = urlsplit(self.path)
        path, query = unquote(url.path).strip("/"), {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if path.startswith("api/"):
                self._api(self.command, path[4:], query, body)
            elif path.startswith("logo/") and "logos" in self.server.can:
                number = path[5:].split(".")[0]
                if not any(str(c.number) == number for c in CHANNELS.values()):
                    raise Refused(404, "No such logo")
                self._send(200, "image/png", logo(int(number)))
            elif path in ("", "watch"):
                self._send(200, "text/plain; charset=utf-8", b"BoxDeck's test server: open this address in BoxDeck TV.")
            else:
                if self._who()[0] is None:
                    raise Refused(401, "Log in first")
                self._watch(path, query)
        except Refused as e:
            if path.startswith("api/") or "kind" in query:
                self._json(dict({"error": str(e)}, **({"login": True} if e.code == 401 else {})), e.code)
            else:
                self._send(e.code, "text/plain; charset=utf-8", str(e).encode())
        except (ConnectionError, TimeoutError):
            pass  # the app left

    def _api(self, method: str, path: str, query: Json, body: Json) -> None:
        server = self.server
        user, token = self._who()
        if (method, path) == ("GET", "session"):
            viewer = self._token().startswith("user-")
            answer: Json = {"logged_in": bool(token), "login_needed": bool(server.password) or viewer, "id": server.id, "api_version": server.version,
                            "api_version_min": server.version_min,
                            "capabilities": [c for c in server.can if c != "log" or not viewer]}
            return self._json(dict(answer, user=user) if viewer else answer)
        if (method, path) == ("POST", "login"):
            name = str(body.get("username") or "")
            right = (server.users.get(name) if "users" in server.can else None) if name else server.password
            if not right or not hmac.compare_digest(str(body.get("password") or "").encode(), right.encode()):
                raise Refused(403, "Wrong username or password" if name else "Wrong password")
            token = ("user-" if name else "all-") + secrets.token_urlsafe(32)
            server.logins[token] = name
            return self._json(dict({"logged_in": True}, **({"user": name} if name else {})),
                              cookie="%s=%s; Max-Age=2592000; Path=/; HttpOnly; SameSite=strict" % (COOKIE, token))
        if user is None:
            raise Refused(401, "Log in first")
        if (method, path) == ("POST", "logout"):
            server.logins.pop(token, None)
            return self._json({"logged_in": False})
        if method != "GET":
            raise Refused(400, "No such endpoint")
        lists = server.lists(user)
        if path == "watch/lists":
            return self._json({"lists": [{"id": k, "name": name, "channels": len(channels), "icon": "web" if k == "iptv" else "satellite",
                                             "numbers": [channels[0].number, channels[-1].number]}
                                            for k, (name, channels) in lists.items()]})
        if path == "watch/channels":
            if query.get("list") not in lists:
                raise Refused(400, "Unknown list")
            title, channels = lists[query["list"]]
            items: list[Json] = [{"type": "section", "name": title}]
            qualities = ["raw"] + ([str(q["id"]) for q in QUALITIES] if "transcoding" in server.can else [])
            for c in channels:
                item: Json = {"type": "channel", "ref": c.ref, "name": c.name, "available": True, "number": c.number,
                              "logo": "logo/%d.png" % c.number if "logos" in server.can else None, **c.shown(qualities)}
                if "epg" in server.can:
                    item.update(now=programme(c), next=programme(c, 1))
                items.append(item)
            return self._json({"items": items})
        if path == "watch/epg" and "epg" in server.can:
            channel = CHANNELS.get(query.get("ref", ""))
            return self._json({"now": programme(channel) if channel else None, "next": programme(channel, 1) if channel else None})
        if path == "watch/qualities":
            return self._json({"qualities": QUALITIES if "transcoding" in server.can else [], "original": True})
        if path == "watch/log" and "log" in server.can:
            if user:
                raise Refused(401, "Log in first")
            return self._json({"box": ["BoxDeck's test server"], "steps": server.log})
        raise Refused(400, "No such endpoint")

    def _only_stream(self) -> None:
        """An app watches one thing at a time: what it opened before is ended, and what comes after a newer request isn't wanted."""
        m = VIEWER.match(self.headers.get("X-Viewer", ""))
        if not m:
            return
        viewers, count = self.server.viewers, int(m[2])
        with self.server.viewers_lock:
            before = viewers.pop(m[1], None)
            if before and count < before[0]:
                viewers[m[1]] = before
                raise ConnectionError("overtaken")
            viewers[m[1]] = count, self.connection
            while len(viewers) > 100:
                del viewers[next(iter(viewers))]
        if before:
            try:
                before[1].shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # it had ended

    def _watch(self, path: str, query: Json) -> None:
        self._only_stream()
        if path == "stream":
            channel = CHANNELS.get(query.get("ref", ""))
            if channel is None or channel.ref.startswith("iptv:"):
                raise Refused(400, "No such channel")
            if channel.does.isdigit():
                time.sleep(1)  # a receiver takes a moment to find out
                raise Refused(int(channel.does), channel.name)
            return self._stream(channel)
        name, _, _ = path[5:].partition(".") if path.startswith("iptv/") and "iptv" in self.server.can else ("", "", "")
        ident, _, piece = name.partition("-")
        channel = CHANNELS.get("iptv:" + ident)
        if channel is None:
            raise Refused(404, "No such stream")
        hls = ident.startswith("hls")
        if "kind" in query:
            return self._json({"kind": "hls" if hls else "file" if ident.startswith("file") else "ts"})
        if ident.startswith("file"):
            return self._file("audio/wav", sound())
        if not hls:
            return self._stream(channel)
        if ident == "hlsend":
            if piece:
                if not piece.isdigit() or int(piece) >= LASTS // PIECE:
                    raise Refused(404, "No such piece")
                return self._send(200, "video/mp2t", b"".join(second_of(channel.number, int(piece) * PIECE + i) for i in range(PIECE)))
            whole = "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:%d\n#EXT-X-PLAYLIST-TYPE:VOD\n" % PIECE
            whole += "".join("#EXTINF:%d,\n%s-%d.ts\n" % (PIECE, ident, n) for n in range(LASTS // PIECE))
            return self._send(200, "application/vnd.apple.mpegurl", (whole + "#EXT-X-ENDLIST\n").encode())
        if piece:
            if not piece.isdigit() or abs(int(piece) - time.time() / PIECE) > 60:
                raise Refused(404, "No such piece")
            first = int(piece) * PIECE
            return self._send(200, "video/mp2t", b"".join(second_of(channel.number, first + i) for i in range(PIECE)))
        last = int(time.time()) // PIECE - 1
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:%d" % PIECE, "#EXT-X-MEDIA-SEQUENCE:%d" % (last - 4)]
        for n in range(last - 4, last + 1):
            lines += ["#EXTINF:%d," % PIECE, "%s-%d.ts" % (ident, n)]  # beside this address, never an address of its own
        self._send(200, "application/vnd.apple.mpegurl", ("\n".join(lines) + "\n").encode())

    def _file(self, kind: str, body: bytes) -> None:
        """All of it, or from the place the player asks for (Range)."""
        asked = re.match(r"^bytes=(\d+)-(\d*)$", self.headers.get("Range", ""))
        first, last = (int(asked[1]), min(int(asked[2] or len(body)), len(body) - 1)) if asked else (0, len(body) - 1)
        if first > last:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % len(body))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(206 if asked else 200)
        if asked:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (first, last, len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(last + 1 - first))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body[first:last + 1])

    def _goes_on(self, seconds: float) -> bool:
        """Whether a stream that began so many seconds ago may go on: tools/stalker_portal.py has a reason to end it."""
        return True

    def _stream(self, channel: Channel) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        began, first, sent = time.monotonic(), int(time.time()) - AHEAD, 0
        while not self.server.closing.is_set() and self._goes_on(time.monotonic() - began):
            wait = sent - AHEAD - (time.monotonic() - began)
            if wait > 0 and self.server.closing.wait(wait):
                return
            if channel.does != "play" and sent >= 10 + AHEAD:
                if channel.does == "silence":
                    self.server.closing.wait(30)
                return
            self.wfile.write(second_of(channel.number, first + sent))
            sent += 1


def main() -> None:
    p = argparse.ArgumentParser(description="A server for BoxDeck TV without a receiver (docs/PROTOCOL.md).")
    p.add_argument("--port", type=int, default=8099)
    p.add_argument("--lan", action="store_true", help="answer the home network too, not only this computer")
    p.add_argument("--password", default="", help="ask for this password")
    p.add_argument("--user", action="append", default=[], metavar="NAME:PASSWORD", help="one who only watches the first list")
    p.add_argument("--without", default="", help="what it can't do, of: " + ",".join(CAPABILITIES))
    p.add_argument("--api-version", type=int, default=API_VERSION, help="to try an app with a newer server")
    p.add_argument("--api-version-min", type=int, default=API_VERSION_MIN, help="the oldest an app may be made for")
    p.add_argument("--id", help="its number: two servers with the same one are one server at two addresses")
    given = p.parse_args()
    without = tuple(x for x in given.without.split(",") if x)
    if set(without) - set(CAPABILITIES) or any(":" not in u for u in given.user):
        p.error("--without takes %s; --user takes NAME:PASSWORD" % ",".join(CAPABILITIES))
    server = TestServer(("" if given.lan else "127.0.0.1", given.port), given.password, dict(u.split(":", 1) for u in given.user), without,
                        version=given.api_version, version_min=given.api_version_min, id=given.id)
    print("In BoxDeck TV, open %s:%d (Ctrl+C stops)" % ("this computer's address" if given.lan else "127.0.0.1", given.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
