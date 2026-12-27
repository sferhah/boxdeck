"""A made-up Stalker (Ministra) portal, to try BoxDeck's reading of one without a provider. Its channels play: the picture
is tools/testserver.py's, with the channel's number.

    python tools/stalker_portal.py                              on this computer only, port 8098
    python tools/stalker_portal.py --lan                        for a receiver of the home network too
    python tools/stalker_portal.py --layout portal              /c/ and /portal.php instead of /stalker_portal/...
    python tools/stalker_portal.py --mac 00:1A:79:00:00:01 --login me:secret      only this MAC, and a login
    python tools/stalker_portal.py --moved http://new.example.com      sends everybody to another server
    python tools/stalker_portal.py --watchdog 40    ends the stream of who doesn't say "still here" (get_events) that often
    python tools/stalker_portal.py --token-seconds 60 --fault numbers,warning     see --help for every fault

While it runs, from this computer only (JSON):

    GET  /control     what it was asked, and its faults
    POST /control     {"faults": ["slow"]}      these from now on, instead of those before
                      {"expire": true}          every token is forgotten, as when a portal restarts
                      {"answer": {"action": "create_link", "body": {"js": false}, "code": 200, "times": 1, "wait": 0}}
                                                the next answers to that action (times 0: all of them; a body that is a text
                                                is sent as it is, JSON or not)
                      {"clear": true}           no faults, no such answers

The order a client must follow: handshake (gives a token), get_profile (the token counts from then on; one per MAC, so
another box with the same MAC ends it), then the rest, with "Authorization: Bearer TOKEN" and the MAC in a cookie.

What it is made from: the requests, the fields read and the text "Authorization failed." are those of Kodi's client
(kodi-pvr/pvr.stalker). The portal's own code wasn't at hand: the errors of create_link, get_short_epg, account_info,
"random", the "text" beside "js" and the odd forms of an address are written from what is commonly known of portals."""
from __future__ import annotations
import argparse
import json
import re
import secrets
import threading
import time
from collections.abc import Sequence
from typing import Any, NamedTuple, Optional
from urllib.parse import parse_qs, unquote, urlsplit

import testserver
from testserver import Json, Refused

LAYOUTS = {"stalker": ("/stalker_portal/", "server/load.php"), "portal": ("/", "portal.php")}
DENIED = "Authorization failed."  # not JSON, and with the code 200
PAGE = 14  # channels in a page of get_ordered_list
SLOW = 5.0
EVENT = 1800  # seconds in a programme
FAULTS = {
    "forbidden": "HTTP 403 to everything",
    "mag-only": "HTTP 403 unless the User-Agent is a MAG box's",
    "blocked": "get_profile says that the MAC is blocked (status 1)",
    "refused": "'%s' to everything after the handshake" % DENIED,
    "no-token": "the handshake gives no token",
    "expired-403": "a token that isn't good any more: HTTP 403, not the text",
    "expired-false": "the same: {\"js\": false}",
    "not-json": "a web page instead of each answer",
    "warning": "a PHP warning before the JSON",
    "bom": "an invisible mark (BOM) before the JSON",
    "cut": "the connection ends in the middle of each answer",
    "slow": "each answer takes %d s" % SLOW,
    "numbers": "numbers instead of texts (\"id\": 1001, not \"1001\")",
    "map": "lists as objects ({\"0\": ..., \"1\": ...})",
    "paged": "get_all_channels gives nothing: only get_ordered_list, page by page",
    "no-epg": "no programme at all",
    "short-epg": "get_epg_info gives nothing: only get_short_epg, channel by channel",
    "link-once": "a link of create_link opens once only",
}


class Channel(NamedTuple):
    number: int
    name: str
    genre: str
    cmd: str  # {direct}: an address that always works; {id}
    link: str = ""  # what create_link answers: {url}, {host}, {id}, {token}; "!error": refused; "": cmd is enough
    does: str = "play"  # as in testserver.py
    balanced: bool = False
    logo: str = ""

    @property
    def id(self) -> int:
        """Not its number, so that taking one for the other shows."""
        return 1000 + self.number


LOCAL = "ffmpeg http://localhost/ch/{id}_"  # what most portals list: only create_link makes something of it
LIVE = "ffmpeg http://{host}/play/live.php?mac=00:1A:79:00:00:00&stream=%s&extension=ts&play_token={token}"
GENRES = [("1", "Channels that work", "0"), ("2", "Odd addresses", "0"), ("3", "Channels that fail", "0"), ("4", "Locked", "1")]
CHANNELS = [
    Channel(1, "Direct address", "1", "ffmpeg {direct}", logo="1.png"),
    Channel(2, "Temporary link", "1", LOCAL, "ffmpeg {url}", logo="2.png"),
    Channel(3, "With ffrt", "1", "ffrt http://localhost/ch/{id}_", "ffrt {url}"),
    Channel(4, "With auto", "1", "auto http://localhost/ch/{id}_", "auto {url}"),
    Channel(5, "Without a word before", "1", "http://localhost/ch/{id}_", "{url}"),
    Channel(6, "Été: \"100%\" & <more>", "1", LOCAL, "ffmpeg {url}", logo="http://{host}/logo/6.png"),
    Channel(21, "HLS", "1", LOCAL, "ffmpeg http://{host}/play/hls1.m3u8?play_token={token}"),
    Channel(31, "Spaces around", "2", LOCAL, "  ffmpeg   {url}  "),
    Channel(32, "Says localhost: it is the portal", "2", LOCAL, "ffmpeg http://localhost/play/{id}.ts?play_token={token}"),
    Channel(33, "live.php", "2", LOCAL, LIVE % "{id}"),
    Channel(34, "live.php without its number: it is in cmd", "2", LOCAL, LIVE % ""),
    Channel(35, "Load balancing", "2", LOCAL, "ffmpeg {url}", balanced=True),
    Channel(36, "Multicast", "2", "udp://@239.255.0.1:1234"),
    Channel(37, "In no category", "99", LOCAL, "ffmpeg {url}"),
    Channel(51, "nothing_to_play", "3", LOCAL, "!nothing_to_play"),
    Channel(52, "limit", "3", LOCAL, "!limit"),
    Channel(53, "access_denied", "3", LOCAL, "!access_denied"),
    Channel(54, "link_fault", "3", LOCAL, "!link_fault"),
    Channel(55, "No answer (false)", "3", LOCAL, "!false"),
    Channel(56, "No address, no error", "3", LOCAL, "!"),
    Channel(57, "A link that is refused (403)", "3", LOCAL, "ffmpeg {url}", "403"),
    Channel(58, "Ends after 10 s", "3", LOCAL, "ffmpeg {url}", "end"),
    Channel(59, "Goes silent after 10 s", "3", LOCAL, "ffmpeg {url}", "silence"),
    Channel(71, "Asks for the parents' code", "4", LOCAL, "ffmpeg {url}"),
]
BY_ID = {c.id: c for c in CHANNELS}
NO_PROGRAMMES = 5  # this number has none: it isn't in the guide


class Answer(NamedTuple):
    """One decided beforehand."""
    body: Any
    code: int = 200
    wait: float = 0.0


def _faults(names: Sequence[str]) -> set[str]:
    if set(names) - set(FAULTS):
        raise ValueError("No such fault: %s" % ", ".join(sorted(set(names) - set(FAULTS))))
    return set(names)


class Portal(testserver.TestServer):
    def __init__(self, address: tuple[str, int], layout: str = "stalker", macs: Sequence[str] = (), login: str = "", token_seconds: float = 0,
                 link_seconds: float = 30, streams: int = 0, faults: Sequence[str] = (), quiet: bool = False,
                 moved: str = "", watchdog: float = 0) -> None:
        self.base, self.endpoint = LAYOUTS[layout]
        self.macs = {m.upper() for m in macs}  # none: any
        self.login = login  # NAME:PASSWORD
        self.token_seconds, self.link_seconds = token_seconds, link_seconds  # 0: for ever
        self.streams = streams  # at the same time; 0: no limit
        self.faults = _faults(faults)
        self.moved = moved.rstrip("/")  # http://host:port, where it sends everybody
        self.watchdog = watchdog  # seconds of silence after which a stream ends; 0: never
        self.heard: dict[str, float] = {}  # {MAC: its last get_events}
        self.tokens: dict[str, tuple[str, float]] = {}  # {token: (MAC, when it was given)}
        self.active: dict[str, str] = {}  # {MAC: the token that counts}
        self.authed: set[str] = set()  # tokens that gave the login
        self.links: dict[str, tuple[int, float, str]] = {}  # {play_token: (channel's id, when it was given, to which MAC)}
        self.playing = 0
        self.seen: list[Json] = []  # what was asked
        self.lock = threading.Lock()
        self.decided: dict[str, list[tuple[Answer, int]]] = {}
        super().__init__(address, quiet=quiet)
        self.RequestHandlerClass = PortalHandler

    def answer(self, action: str, body: Any, code: int = 200, times: int = 1, wait: float = 0.0) -> None:
        """Decides the next answers to an action, after those decided before. times 0: all of them."""
        with self.lock:
            self.decided.setdefault(action, []).append((Answer(body, code, wait), times))

    def next_answer(self, action: str) -> Optional[Answer]:
        with self.lock:
            waiting = self.decided.get(action)
            if not waiting:
                return None
            answer, times = waiting[0]
            if times == 1:
                waiting.pop(0)
            elif times:
                waiting[0] = (answer, times - 1)
            return answer

    def expire(self) -> None:
        self.tokens.clear()
        self.active.clear()
        self.authed.clear()

    def clear(self) -> None:
        with self.lock:
            self.decided.clear()
        self.faults = set()

    def good(self, token: str, mac: str) -> bool:
        """Given to this MAC, and not too long ago."""
        owner, since = self.tokens.get(token, ("", 0.0))
        return bool(token) and owner == mac and not (self.token_seconds and time.monotonic() - since > self.token_seconds)


def programmes(channel: Channel, start: float, end: float) -> list[Json]:
    """Those between the two; the same each time."""
    if channel.number == NO_PROGRAMMES:
        return []
    out: list[Json] = []
    for begin in range(int(start) // EVENT * EVENT, int(end), EVENT):
        stop = begin + EVENT
        clock = [time.localtime(t) for t in (begin, stop)]
        out.append({"id": str(begin // EVENT * 100 + channel.number), "ch_id": str(channel.id), "real_id": "%d_%d" % (channel.id, begin),
                    "name": "%s, the programme of %s" % (channel.name, time.strftime("%H:%M", clock[0])),
                    "descr": "Made up.\nOn two lines.", "category": "", "director": "", "actor": "", "duration": str(EVENT),
                    "time": time.strftime("%Y-%m-%d %H:%M:%S", clock[0]), "time_to": time.strftime("%Y-%m-%d %H:%M:%S", clock[1]),
                    "t_time": time.strftime("%H:%M", clock[0]), "t_time_to": time.strftime("%H:%M", clock[1]),
                    "start_timestamp": str(begin), "stop_timestamp": str(stop), "mark_memo": "0", "mark_archive": "0"})
    return out


def _numbers(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_numbers(v) for v in value]
    return int(value) if isinstance(value, str) and re.match(r"^[0-9]{1,15}$", value) else value


def _maps(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _maps(v) for k, v in value.items()}
    return {str(i): _maps(v) for i, v in enumerate(value)} if isinstance(value, list) else value


def _whole(text: Any, otherwise: int) -> int:
    return int(text) if re.match(r"^[0-9]{1,9}$", str(text)) else otherwise


class PortalHandler(testserver.Handler):
    server: Portal

    def _answer(self, body: Json) -> None:
        url = urlsplit(self.path)
        path, query = unquote(url.path), {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        base, faults = self.server.base, self.server.faults
        try:
            if path == "/control":
                return self._control(body)
            if self.command != "GET":
                raise Refused(405, "GET only")
            if self.server.moved and not path.startswith("/play/"):
                return self._redirect(self.server.moved + self.path)
            if path == base + self.server.endpoint:
                return self._load(query)
            if path.startswith("/play/"):
                return self._play(path[6:], query)
            logo = re.match(r"^(?:%smisc/logos/320|/logo)/([0-9]{1,3})\.png$" % re.escape(base), path)
            if logo:
                return self._send(200, "image/png", testserver.logo(int(logo.group(1))))
            if "forbidden" in faults:
                raise Refused(403, "Forbidden")
            if path == base + "c":
                return self._redirect(base + "c/")
            if path in (base + "c/", base + "c/index.html"):
                return self._send(200, "text/html; charset=utf-8", b'<html><head><title>stalker_portal</title><script src="xpcom.common.js"></script></head></html>')
            if path == base + "c/xpcom.common.js":  # where a box learns which address answers
                text = "this.ajax_loader = this.portal_protocol + '://' + this.portal_ip + '/' + this.portal_path + '/%s';\n" % self.server.endpoint
                return self._send(200, "application/javascript", text.encode())
            raise Refused(404, "Not found")
        except Refused as e:
            self._send(e.code, "text/plain; charset=utf-8", str(e).encode())
        except (ConnectionError, TimeoutError):
            pass  # the client left

    def _redirect(self, to: str) -> None:
        self.send_response(301)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ------------------------------------------------------------ what decides of the rest

    def _control(self, body: Json) -> None:
        server = self.server
        if self.client_address[0] != "127.0.0.1":
            raise Refused(403, "From this computer only")
        try:
            if body.get("clear"):
                server.clear()
            if "faults" in body:
                server.faults = _faults(body["faults"])
            if body.get("expire"):
                server.expire()
            if "answer" in body:
                server.answer(**body["answer"])
        except (TypeError, ValueError) as e:
            raise Refused(400, str(e)) from None
        self._json({"faults": sorted(server.faults), "playing": server.playing, "seen": server.seen})

    # ------------------------------------------------------------ load.php

    def _reply(self, js: Any) -> None:
        """What the portal's code answers, with the faults it was given."""
        faults = self.server.faults
        if "numbers" in faults:
            js = _numbers(js)
        if "map" in faults:
            js = _maps(js)
        data = json.dumps({"js": js, "text": "generated in: 0.01s; query counter: 7; cache hits: 0; cache miss: 0;"}).encode()
        if "warning" in faults:
            data = b"<br />\n<b>Warning</b>:  Undefined variable $x in <b>/var/www/stalker_portal/server/load.php</b> on line <b>12</b><br />\n" + data
        if "bom" in faults:
            data = b"\xef\xbb\xbf" + data
        if "not-json" in faults:
            data = b"<html><body><h1>Under maintenance</h1></body></html>"
        if "cut" in faults:
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[:len(data) // 2])
            return
        self._send(200, "text/javascript; charset=utf-8", data)

    def _denied(self) -> None:
        self._send(200, "text/html; charset=utf-8", DENIED.encode())

    def _mac(self) -> str:
        """In the cookie, encoded or not. Read by hand: a timezone's "/" would make Python's own reader give up."""
        for part in self.headers.get("Cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == "mac":
                value = unquote(value).upper()
                return value if re.match(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$", value) else ""
        return ""

    def _load(self, query: Json) -> None:
        server, faults = self.server, self.server.faults
        kind, action, mac = query.get("type", ""), query.get("action", ""), self._mac()
        word, _, token = self.headers.get("Authorization", "").partition(" ")
        token = token.strip() if word.lower() == "bearer" else ""
        server.seen = server.seen[-199:] + [{"type": kind, "action": action, "query": query, "mac": mac, "token": token,
                                             "agent": self.headers.get("User-Agent", "")}]
        if "slow" in faults:
            server.closing.wait(SLOW)
        decided = server.next_answer(action)
        if decided:
            server.closing.wait(decided.wait)
            data = decided.body if isinstance(decided.body, str) else json.dumps(decided.body)
            return self._send(decided.code, "text/javascript; charset=utf-8", data.encode())
        if "forbidden" in faults or "mag-only" in faults and "MAG" not in self.headers.get("User-Agent", ""):
            raise Refused(403, "Forbidden")
        if not mac:
            return self._denied()
        if (kind, action) == ("stb", "handshake"):
            return self._handshake(query, mac)
        if "refused" in faults:
            return self._denied()
        starting = kind == "stb" and action in ("get_profile", "do_auth")
        if not server.good(token, mac) or not starting and server.active.get(mac) != token:
            if "expired-403" in faults:
                raise Refused(403, "Forbidden")
            return self._reply(False) if "expired-false" in faults else self._denied()
        if starting:
            return self._profile(mac, token) if action == "get_profile" else self._auth(query, token)
        self._reply(self._asked(kind, action, query, mac))

    def _handshake(self, query: Json, mac: str) -> None:
        """A token that is still good is given back; another is replaced."""
        if "no-token" in self.server.faults:
            return self._reply({})
        offered = query.get("token", "")
        js: Json = {"token": offered, "random": secrets.token_hex(20)}
        if not self.server.good(offered, mac):
            js["token"] = secrets.token_hex(16).upper()
            self.server.tokens[js["token"]] = (mac, time.monotonic())
            if offered:
                js["not_valid"] = 1
        self._reply(js)

    def _profile(self, mac: str, token: str) -> None:
        server = self.server
        if "blocked" in server.faults or server.macs and mac not in server.macs:
            return self._reply({"id": None, "status": 1, "msg": "Your STB is blocked.", "block_msg": "Your STB is blocked.<br> Call the provider."})
        if server.login and token not in server.authed:
            return self._reply({"id": None, "status": 2, "msg": "", "block_msg": ""})
        server.active[mac] = token
        self._reply({"id": "7", "name": "Test", "login": server.login.partition(":")[0], "mac": mac, "status": 0, "msg": "", "block_msg": "",
                     "stb_type": "MAG250", "locale": "en_GB.utf8", "default_timezone": "Europe/Paris", "parent_password": "0000",
                     "store_auth_data_on_stb": False, "watchdog_timeout": 120,
                     "timeslot": max(1, int(server.watchdog / 2)) if server.watchdog else 90})

    def _auth(self, query: Json, token: str) -> None:
        right = not self.server.login or "%s:%s" % (query.get("login", ""), query.get("password", "")) == self.server.login
        if right:
            self.server.authed.add(token)
        self._reply(right)

    def _asked(self, kind: str, action: str, query: Json, mac: str) -> Any:
        faults, now = self.server.faults, time.time()
        if (kind, action) == ("watchdog", "get_events"):
            self.server.heard[mac] = time.monotonic()
            return {"data": {"msgs": 0, "additional_services_on": "1"}}
        if (kind, action) == ("account_info", "get_main_info"):
            return {"mac": mac, "phone": "December 31, 2037, 12:00 am"}  # many portals write the end of the subscription there
        if kind != "itv":
            return False
        if action == "get_genres":
            return [{"id": "*", "title": "All", "alias": "all", "censored": 0}] + [
                {"id": i, "title": title, "alias": title.lower(), "number": i, "censored": int(locked)} for i, title, locked in GENRES]
        if action == "get_all_channels":
            found = [] if "paged" in faults else [self._channel(c) for c in CHANNELS]
            return {"total_items": len(found), "max_page_items": PAGE, "selected_item": 0, "cur_page": 0, "data": found}
        if action == "get_ordered_list":
            genre, page = query.get("genre", "*"), max(1, _whole(query.get("p"), 1))
            chosen = [c for c in CHANNELS if genre in ("*", c.genre)]
            if query.get("sortby") == "name":
                chosen.sort(key=lambda c: c.name)
            return {"total_items": len(chosen), "max_page_items": PAGE, "selected_item": 0, "cur_page": page,
                    "data": [self._channel(c) for c in chosen[(page - 1) * PAGE:page * PAGE]]}
        if action == "create_link":
            return self._link(query.get("cmd", ""), mac)
        if action == "get_epg_info":
            if faults & {"no-epg", "short-epg"}:
                return {"data": []}
            hours = min(_whole(query.get("period"), 24), 24 * 7)
            guide = {str(c.id): programmes(c, now, now + hours * 3600) for c in CHANNELS}
            return {"data": {k: v for k, v in guide.items() if v}}
        if action == "get_short_epg":
            channel = None if "no-epg" in faults else BY_ID.get(_whole(query.get("ch_id"), 0))
            return programmes(channel, now, now + 86400)[:min(_whole(query.get("size"), 4), 48)] if channel else []
        return False

    def _host(self) -> str:
        """As the client calls it."""
        return self.headers.get("Host") or "127.0.0.1:%d" % self.server.server_port

    def _cmd(self, c: Channel) -> str:
        return c.cmd.format(id=c.id, direct="http://%s/play/%d.ts" % (self._host(), c.id))

    def _channel(self, c: Channel) -> Json:
        cmd = self._cmd(c)
        temporary, balanced = str(int(bool(c.link) and not c.balanced)), str(int(c.balanced))
        return {"id": str(c.id), "name": c.name, "number": str(c.number), "cmd": cmd, "tv_genre_id": c.genre, "logo": c.logo.format(host=self._host()),
                "xmltv_id": "test%d" % c.number, "censored": str(int(c.genre == "4")), "status": 1, "hd": "0", "archive": 0, "lock": 0, "fav": 0,
                "use_http_tmp_link": temporary, "use_load_balancing": balanced,
                "cmds": [{"id": str(c.id * 10), "ch_id": str(c.id), "priority": "0", "url": cmd, "status": "1",
                          "use_http_tmp_link": temporary, "use_load_balancing": balanced}]}

    def _link(self, cmd: str, mac: str) -> Any:
        """cmd: as listed, or without the word before the address."""
        given = cmd.strip()
        c = next((c for c in CHANNELS if given and given in (self._cmd(c), self._cmd(c).partition(" ")[2])), None)
        error = "nothing_to_play" if c is None else c.link[1:] if c.link.startswith("!") else ""
        if error == "false":
            return False
        if self.server.streams and self.server.playing >= self.server.streams:
            error = error or "limit"
        if c is None or error or c.link.startswith("!"):
            return {"id": str(c.id) if c else "0", "cmd": "", "error": error}
        token = secrets.token_urlsafe(8)
        self.server.links[token] = (c.id, time.monotonic(), mac)
        url = "http://%s/play/%d.ts?play_token=%s" % (self._host(), c.id, token)
        return {"id": str(c.id), "cmd": c.link.format(url=url, host=self._host(), id=c.id, token=token) if c.link else self._cmd(c),
                "streamer_id": 0, "link_id": 0, "load": 0, "error": ""}

    # ------------------------------------------------------------ the streams

    viewer = ""  # the MAC whose link this is; "" for a fixed address

    def _goes_on(self, seconds: float) -> bool:
        silence = min(seconds, time.monotonic() - self.server.heard.get(self.viewer, float("-inf")))
        return not (self.server.watchdog and self.viewer and silence > self.server.watchdog)

    def _play(self, name: str, query: Json) -> None:
        server = self.server
        if re.match(r"^hls1-[0-9]+\.ts$", name):
            return self._watch("iptv/" + name, {})  # testserver's, whose picture says 21 too
        hls = name == "hls1.m3u8"
        ident = 1021 if hls else _whole(query.get("stream") if name == "live.php" else name[:-3] if name.endswith(".ts") else "", 0)
        c = BY_ID.get(ident)
        if c is None:
            raise Refused(404, "No such stream")
        if c.link:
            owner, since, self.viewer = server.links.get(query.get("play_token", ""), (0, 0.0, ""))
            # A player asks for an HLS list again and again: its link lasts
            if owner != c.id or not hls and server.link_seconds and time.monotonic() - since > server.link_seconds:
                raise Refused(403, "This link isn't good any more")
            if "link-once" in server.faults and not hls:
                server.links.pop(query["play_token"], None)
        if c.does.isdigit():
            raise Refused(int(c.does), c.name)
        if hls:
            return self._watch("iptv/hls1.m3u8", {})
        with server.lock:
            if server.streams and server.playing >= server.streams:
                raise Refused(403, "Too many streams")
            server.playing += 1
        try:
            self._stream(testserver.Channel(c.number, "", c.name, c.does))
        finally:
            with server.lock:
                server.playing -= 1


def main() -> None:
    p = argparse.ArgumentParser(description="A made-up Stalker portal.", formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="faults:\n" + "\n".join("  %-14s %s" % f for f in FAULTS.items()))
    p.add_argument("--port", type=int, default=8098)
    p.add_argument("--lan", action="store_true", help="answer the home network too, not only this computer")
    p.add_argument("--layout", choices=sorted(LAYOUTS), default="stalker", help="which addresses it has")
    p.add_argument("--mac", action="append", default=[], help="let only this MAC in (may be repeated); without it, any")
    p.add_argument("--login", default="", metavar="NAME:PASSWORD", help="ask for a login too")
    p.add_argument("--token-seconds", type=float, default=0, help="how long a token is good, used or not (0: for ever)")
    p.add_argument("--link-seconds", type=float, default=30, help="how long a link of create_link can be opened (0: for ever)")
    p.add_argument("--streams", type=int, default=0, help="how many at the same time (0: no limit)")
    p.add_argument("--moved", default="", metavar="http://HOST:PORT", help="send everybody to this other server")
    p.add_argument("--watchdog", type=float, default=0, help="end a stream (not HLS) after so many seconds without get_events (0: never)")
    p.add_argument("--fault", default="", metavar="NAME,NAME", help="what goes wrong, of those below")
    given = p.parse_args()
    if given.login and ":" not in given.login:
        p.error("--login takes NAME:PASSWORD")
    try:
        _faults(faults := [f for f in given.fault.split(",") if f])
    except ValueError as e:
        p.error(str(e))
    server = Portal(("" if given.lan else "127.0.0.1", given.port), given.layout, given.mac, given.login, given.token_seconds,
                    given.link_seconds, given.streams, faults, moved=given.moved,
                    watchdog=given.watchdog)
    print("The portal: http://%s:%d%sc/   MAC: %s   (Ctrl+C stops)" % ("THIS-COMPUTER" if given.lan else "127.0.0.1", given.port, server.base,
                                                                      ", ".join(sorted(server.macs)) or "any"), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
