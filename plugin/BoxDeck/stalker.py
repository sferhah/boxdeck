"""Stalker (Ministra) portals, the third kind of IPTV source (sources.py): a provider that knows its boxes by their MAC
address instead of a login.

A portal gives a token first (handshake), which counts once the box has shown itself (get_profile); then its categories,
channels and guide. It gives no fixed address for a channel: only a link, asked for each time (create_link), good for a
moment. So the favourites lists hold an address of BoxDeck's own, http://127.0.0.1:8099/stalker/<source>/<channel>, which
answers the receiver alone: it asks the portal for a link and sends the player there. The Watch page, the app and the
profiles get their link here too, without that detour (iptv.py).

While one of its channels plays, on the TV or through BoxDeck, the portal is told so regularly, as real boxes do (watchdog):
some may end a session that says nothing.

The MAC address is what a login is elsewhere: never sent back to the page, never in the log, only given to its portal.
To try it: tools/stalker_portal.py, a made-up portal."""
from __future__ import annotations
import hashlib
import http.client
import json
import os
import re
import threading
import time
import zlib
from typing import Any, NamedTuple
from urllib.parse import quote, urlencode, urljoin, urlsplit

from . import core, guide, iptv
from .core import Json, Later, controller, log

PORT = 8099  # web.py's: what the lists' addresses name
PREFIX = "stalker:"  # in iptv.Source.ref: an entry whose link is asked for here
AGENT = "Mozilla/5.0 (QtEmbedded; U; Linux; C) AppleWebKit/533.3 (KHTML, like Gecko) MAG200 stbapp ver: 2 rev: 250 Safari/533.3"
VERSION = ("ImageDescription: 0.2.16-250; ImageDate: 18 Mar 2013 19:56:53 GMT+0200; PORTAL version: 4.9.9; API Version: JS API version: 328; "
           "STB API version: 134; Player Engine version: 0x566")  # what portals expect of a MAG 250
MB = 1024 * 1024
MAX_ANSWER = 64 * MB
MAX_SECONDS = 180.0  # for one answer, and for all the pages of a list
MAX_PAGES = 1500
SHORT_GUIDES = 300  # channels asked for one by one, when the portal doesn't give the whole guide
SHORT_SECONDS = 240.0
LIMIT_PAUSE = 2.0  # the stream left a moment ago can still count
TICK = 15.0  # seconds between two looks at what plays
EVERY = 90  # seconds between two signs of life, unless the portal says otherwise
EVERY_MOST, EVERY_LEAST = 300, 30
NO_PORTAL = "This address has no Stalker portal"
MAC_REFUSED = "The provider refused this MAC address"
LOGIN_NEEDED = "Give the username and the password"
LOGIN_REFUSED = "The provider refused the username or password"
TOO_MANY = "The provider allows no more streams at the same time"
NO_LINK = "The channel's server can't be reached"


class Said(iptv.Refused):
    """What went wrong, in words for the page (iptv.Refused alone: the server couldn't be reached, or answered an error)."""


class Moved(Said):
    """The portal's server leads to another one: whether the MAC address may go there is for the user to say."""


class _Denied(Exception):
    """The token isn't good any more, or never was."""


class Entry(NamedTuple):
    """A channel as the portal has it."""
    id: str
    cmd: str
    temporary: bool  # its address must be asked for


class Found(NamedTuple):
    group: str
    name: str
    guide: str  # its id in an XMLTV guide
    entry: Entry


def clean_mac(text: object) -> str:
    """As portals write it; ValueError if it isn't one."""
    digits = re.sub(r"[\s:.-]", "", str(text or "")).upper()
    if not re.match(r"^[0-9A-F]{12}$", digits):
        raise ValueError("Give the MAC address, as 00:1A:79:12:34:56")
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


# ---------------------------------------------------------------- the portals another plugin knows


def _known() -> dict[str, list[str]]:
    """{address: its MAC addresses} in the EStalker plugin's file: a portal's address, then a MAC address per line, maybe with a
    name after it. A line that starts with # is switched off. Only ever read."""
    folder = os.path.join(core.E2DIR, "estalker")
    try:
        for line in core._read_lines(os.path.join(core.E2DIR, "settings")):
            if line.startswith("config.plugins.EStalker.location="):  # there only if it was changed
                folder = line.partition("=")[2].strip()
    except OSError:
        pass
    try:
        lines = core._read_lines(os.path.join(folder, "e-portals.txt"))
    except OSError:
        return {}
    found: dict[str, list[str]] = {}
    macs: list[str] = []
    for line in lines:
        line = line.strip().lstrip("\ufeff")
        off = line.startswith("#")
        line = line.lstrip("# ")
        if re.match(r"^https?://", line, re.I):
            url = line.split()[0]
            macs = [] if off or not _host(url) else found.setdefault(url, [])  # those of a portal left out go nowhere
        elif not off:
            m = re.match(r"^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}(?![0-9A-F:])", line, re.I)
            if m and m.group(0).upper() not in macs:
                macs.append(m.group(0).upper())
    return {url: macs for url, macs in found.items() if macs}


def _name(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8", "replace")).hexdigest()[:16]


def known() -> list[Json]:
    """Those portals for the page: no address in full, and no MAC address, only how many."""
    return [{"id": _name(url), "server": _host(url), "macs": len(macs)} for url, macs in _known().items()]


def known_login(which: Json) -> Json:
    """{"url", "mac"} of {"portal": its id above, "mac": which one, from 0}. Never for the page."""
    n = which.get("mac")
    for url, macs in _known().items():
        if _name(url) == which.get("portal") and type(n) is int and 0 <= n < len(macs):
            return {"url": url, "mac": macs[n]}
    raise ValueError("This portal is no longer on the receiver")


def _rows(js: Any) -> list[Json]:
    """A list of the portal's: some send {"0": ..., "1": ...}, or put it in "data"."""
    if isinstance(js, dict) and "data" in js:
        js = js["data"]
    if isinstance(js, dict):
        js = list(js.values())
    return [x for x in js if isinstance(x, dict)] if isinstance(js, list) else []


def _int(value: Any) -> int:
    return int(value) if re.match(r"^[0-9]{1,12}$", str(value)) else 0


# ---------------------------------------------------------------- talking to a portal


def endpoints(url: str) -> list[str]:
    """Where the portal may answer, for the address people are given (http://host/c/, http://host/stalker_portal/c/...)."""
    u = urlsplit(url)
    root = "%s://%s" % (u.scheme, u.netloc)
    if u.path.endswith(".php"):
        return [root + u.path]
    base = re.sub(r"(^|/)c/(index\.html)?$", r"\1", re.sub(r"/*$", "/", u.path) if not u.path.endswith(".html") else u.path)
    names = ["server/load.php", "portal.php"] if "stalker_portal" in base else ["portal.php", "server/load.php"]
    found = [root + base + n for n in names] + [root + "/stalker_portal/server/load.php", root + "/portal.php"]
    return list(dict.fromkeys(found))


class Portal(object):
    """One MAC address at one portal. Its token is shared by all that BoxDeck does there: a portal keeps only the last one
    it gave to a MAC."""

    def __init__(self, url: str, mac: str, username: str = "", password: str = "") -> None:
        self.url, self.mac, self.username, self.password = url, mac, username, password
        self.endpoint = ""  # the one that answered
        self.token = ""
        self.every = EVERY
        self.told = float("-inf")  # when it was last told that a channel plays
        self.silent = False  # it didn't take that: said once in the log
        self.lock = threading.Lock()  # held while getting a token, not while reading a long list

    def _get(self, endpoint: str, token: str, query: Json) -> bytes:
        headers = [("User-Agent", AGENT), ("X-User-Agent", "Model: MAG250; Link: WiFi"), ("Referer", endpoint.rpartition("/")[0] + "/"),
                   ("Cookie", "mac=%s; stb_lang=en; timezone=%s" % (self.mac, quote("Europe/London", safe="")))]
        if token:
            headers.append(("Authorization", "Bearer " + token))
        answer = iptv.fetch("%s?%s" % (endpoint, urlencode(dict(query, JsHttpRequest="1-xml"))), iptv.Source(self.url, tuple(headers), private=True))
        end, out = time.monotonic() + MAX_SECONDS, bytearray()
        try:
            unzip = zlib.decompressobj(47) if answer.peek()[:2] == b"\x1f\x8b" else None
            while True:
                data = answer.read()
                if not data:
                    return bytes(out)
                out += unzip.decompress(data, MAX_ANSWER) if unzip else data
                if len(out) >= MAX_ANSWER:
                    raise Said("The provider's list is too big")
                if time.monotonic() > end:
                    raise Said("The provider's server is too slow")
        except (OSError, EOFError, zlib.error, http.client.HTTPException):
            raise iptv.Refused(NO_LINK) from None
        finally:
            answer.close()

    def _call(self, endpoint: str, token: str, query: Json) -> Any:
        """The answer's "js", whatever stands before or after it (a PHP warning, an invisible mark)."""
        try:
            data = self._get(endpoint, token, query)
        except iptv.Moved as e:
            if not re.match(r"^https?://[\w.:\[\]-]{1,200}$", e.to):
                raise iptv.Refused(NO_LINK) from None
            raise Moved("This portal has moved to %s: give that address instead" % e.to) from None
        except iptv.Refused as e:
            if e.status in (401, 403):
                raise _Denied from None
            raise
        start = re.search(rb'\{\s*"js"\s*:', data)
        if start is None:
            if b"authorization failed" in data[:1000].lower():
                raise _Denied
            raise Said(NO_PORTAL)
        try:
            return json.JSONDecoder().raw_decode(data[start.start():].decode("utf-8", "replace"))[0]["js"]
        except ValueError:
            raise Said(NO_PORTAL) from None

    def _enter(self) -> None:
        """Gets a token, and makes it count. The lock is held."""
        denied = False
        moved: Moved | None = None  # another address of the same server may still be a portal's
        error: iptv.Refused = Said(NO_PORTAL)
        for endpoint in [self.endpoint] if self.endpoint else endpoints(self.url):
            try:
                js = self._call(endpoint, "", {"type": "stb", "action": "handshake", "token": ""})
            except _Denied:
                denied = True
                continue
            except Moved as e:
                moved = moved or e
                continue
            except iptv.Refused as e:
                if not e.status and not isinstance(e, Said):
                    raise  # nobody answers: the other addresses are the same server's
                if e.status >= 500:
                    error = e
                continue
            token = str(js.get("token") or "") if isinstance(js, dict) else ""
            if token:
                self._show(endpoint, token)
                self.endpoint, self.token = endpoint, token
                return
        self.endpoint = ""  # looked for again the next time
        raise moved or (Said(MAC_REFUSED) if denied else error)

    def _show(self, endpoint: str, token: str) -> None:
        profile: Json = {"type": "stb", "action": "get_profile", "stb_type": "MAG250", "sn": "0000000000000", "ver": VERSION, "not_valid_token": 0,
                         "auth_second_step": 0, "hd": 1, "num_banks": 1, "image_version": 216, "hw_version": "1.7-BD-00"}
        try:
            js = self._call(endpoint, token, profile)
            if isinstance(js, dict) and str(js.get("status")) == "2":
                if not self.username:
                    raise Said(LOGIN_NEEDED)
                login = {"type": "stb", "action": "do_auth", "login": self.username, "password": self.password}
                if not self._call(endpoint, token, login):
                    raise Said(LOGIN_REFUSED)
                js = self._call(endpoint, token, dict(profile, auth_second_step=1))
        except _Denied:
            raise Said(MAC_REFUSED) from None
        if not isinstance(js, dict) or str(js.get("status") or "0") != "0":
            raise Said(MAC_REFUSED)
        self.every = min(EVERY_MOST, max(EVERY_LEAST, _int(js.get("timeslot")) or EVERY))

    def ask(self, kind: str, action: str, **query: object) -> Any:
        """The portal's answer; None if it has none to give. A token that isn't good any more is replaced, once."""
        denied = False
        for _ in range(2):
            with self.lock:
                if not self.token:
                    self._enter()
                endpoint, token = self.endpoint, self.token
            try:
                js = self._call(endpoint, token, dict(query, type=kind, action=action))
                if js is not None and js is not False:
                    return js
                denied = False
            except _Denied:
                denied = True
            with self.lock:
                if self.token == token:  # else another thread has a new one already
                    self.token = ""
        if denied:
            raise Said(MAC_REFUSED)
        return None


    def still_here(self) -> None:
        """Tells the portal that a channel is playing. Whatever it answers is fine, nothing included (ask() would log in again
        for that), but for a token that isn't good any more: replaced, once."""
        try:
            for last in (False, True):
                with self.lock:
                    if not self.token:
                        self._enter()
                    endpoint, token = self.endpoint, self.token
                try:
                    self._call(endpoint, token, {"type": "watchdog", "action": "get_events", "init": 0, "cur_play_type": 1, "event_active_id": 0})
                    break
                except _Denied:
                    with self.lock:
                        if self.token == token:
                            self.token = ""
                    if last:
                        raise Said(MAC_REFUSED) from None
            self.silent = False
        except Exception as e:  # what plays goes on
            if not self.silent:
                log("stalker: the portal wasn't told that a channel plays: %s" % type(e).__name__)
            self.silent = True


_portals: dict[tuple[str, str, str, str], Portal] = {}


def portal(source: Json) -> Portal:
    key = (source["url"], source["mac"], source.get("username") or "", source.get("password") or "")
    return _portals.setdefault(key, Portal(*key))


# ---------------------------------------------------------------- its channels


def channels(source: Json) -> list[Found]:
    """In the portal's order of categories, then of channels."""
    p = portal(source)
    names = {str(g.get("id")): str(g.get("title") or "") for g in _rows(p.ask("itv", "get_genres")) if str(g.get("id")) != "*"}
    order = {genre: i for i, genre in enumerate(names)}
    rows = _rows(p.ask("itv", "get_all_channels")) or _pages(p)
    found = []
    for r in rows:
        ident, cmd, genre = str(r.get("id")), str(r.get("cmd") or "").strip(), str(r.get("tv_genre_id"))
        if re.match(r"^[\w-]{1,40}$", ident, re.A) and cmd:
            temporary = _int(r.get("use_http_tmp_link")) > 0 or _int(r.get("use_load_balancing")) > 0
            found.append((order.get(genre, len(order)), Found(names.get(genre, ""), str(r.get("name") or ""), str(r.get("xmltv_id") or "").strip(),
                                                              Entry(ident, cmd, temporary))))
    return [f for _, f in sorted(found, key=lambda x: x[0])]


def _pages(p: Portal) -> list[Json]:
    """The channels a page at a time, for a portal that doesn't give them all at once."""
    end = time.monotonic() + MAX_SECONDS
    rows: dict[str, Json] = {}
    for page in range(1, MAX_PAGES + 1):
        js = p.ask("itv", "get_ordered_list", genre="*", fav=0, sortby="number", p=page)
        before = len(rows)
        for r in _rows(js):
            rows.setdefault(str(r.get("id")), r)
        if len(rows) == before or len(rows) >= (_int(js.get("total_items")) or len(rows) + 1):
            break
        if time.monotonic() > end:
            raise Said("The provider's server is too slow")
    return list(rows.values())


# ---------------------------------------------------------------- a channel's link


def direct(entry: Entry) -> str:
    """Its address, if it is a fixed one that anybody can open; else ""."""
    url = next((x for x in entry.cmd.split() if "://" in x), "")
    host = _host(url)
    return url if host and not entry.temporary and host not in iptv.OWN_HOSTS and not host.startswith("127.") else ""


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def address(answer: str, base: str, cmd: str) -> str:
    """The web address in what a portal answers: "ffmpeg http://...", "auto http://localhost/..." (that is the portal
    itself), or with the channel's number left out, which cmd has. "" if there is none."""
    url = next((x for x in answer.split() if "://" in x or x.startswith("/")), "")
    url = urljoin(base, url) if url.startswith("/") else url
    if not re.match(r"^https?://(?!\[)", url, re.I):
        return ""
    host = _host(url)
    if not host or host in iptv.OWN_HOSTS or host.startswith("127."):
        url = urlsplit(url)._replace(scheme=urlsplit(base).scheme, netloc=urlsplit(base).netloc).geturl()
    number = re.search(r"/ch/(\d+)", cmd)
    return re.sub(r"([?&]stream=)(?=&|$)", lambda m: m.group(1) + number.group(1), url) if number else url


def link(source: Json, entry: Entry) -> str:
    """Where the channel can be opened now. Refused if it can't."""
    fixed = direct(entry)
    if fixed:
        return fixed
    error = ""
    for last in (False, True):
        try:
            js = portal(source).ask("itv", "create_link", cmd=entry.cmd, series="", forced_storage="undefined", disable_ad=0)
        except Moved:  # for the IPTV sources screen, not for who is watching
            raise Said(NO_LINK) from None
        js = js if isinstance(js, dict) else {}
        url, error = address(str(js.get("cmd") or ""), source["url"], entry.cmd), str(js.get("error") or "")
        if url:
            return url
        if error != "limit" or last:
            break
        time.sleep(LIMIT_PAUSE)
    log("stalker: no link: %s" % (error if re.match(r"^\w{1,40}$", error) else "?"))
    raise Said(TOO_MANY if error == "limit" else NO_LINK)


# ---------------------------------------------------------------- the lists' own addresses


def own_address(sid: str, ident: str) -> str:
    return "http://127.0.0.1:%d/stalker/%s/%s" % (PORT, sid, ident)


def name_in(url: str) -> str:
    """"<source>/<channel>" of such an address; "" for any other."""
    m = re.match(r"^http://127\.0\.0\.1:%d/stalker/([0-9a-f]{8}/[\w-]{1,40})$" % PORT, url, re.A)
    return m.group(1) if m else ""


def path(sid: str) -> str:
    """The source's channels, as link() needs them: {channel: [category, cmd, temporary]}."""
    return os.path.join(core.E2DIR, "boxdeck-stalker-%s.json" % sid)


def kept(sid: str) -> dict[str, list[Any]]:
    try:
        with open(path(sid), encoding="utf-8") as f:
            data: dict[str, list[Any]] = json.load(f)
            return data
    except (OSError, ValueError):
        return {}


def _find(name: str) -> tuple[Json, Entry] | None:
    from . import sources
    sid, _, ident = name.partition("/")
    source = next((s for s in sources.load() if s["id"] == sid and s["kind"] == "stalker"), None)
    row = kept(sid).get(ident) if source else None
    return (source, Entry(ident, row[1], row[2])) if source and row else None


def source_of(ref: str) -> iptv.Source | None:
    """What iptv.py needs to know to fetch this entry: the portal is the device it may lead to, even at home."""
    found = _find(ref[len(PREFIX):])
    return iptv.Source(found[0]["url"], (("User-Agent", AGENT),), ref) if found else None


def open_link(name: str) -> str:
    """A new link for "<source>/<channel>". It asks the portal, which can take seconds: never on the main loop."""
    found = _find(name)
    if found is None:
        raise Said(NO_LINK)
    return link(*found)


# ---------------------------------------------------------------- while a channel plays


def playing() -> set[str]:
    """The channels ("<source>/<channel>") that play now: on the TV, on the Watch page, in the app or in a profile's."""
    refs = iptv.portal_channels()
    try:
        on = controller().session.nav.getCurrentlyPlayingServiceOrGroup()  # None in standby
        source = iptv.parse(on.toString()) if on else None
        if source and source.ref.startswith(PREFIX):
            refs.add(source.ref)
    except Exception as e:
        log("stalker: can't tell what the TV plays: %s" % type(e).__name__)
    return {ref[len(PREFIX):] for ref in refs}


def _tick() -> None:
    try:
        sids = {name.partition("/")[0] for name in playing()}
        if sids:
            from . import sources
            now = time.monotonic()
            for p in {id(p): p for p in (portal(s) for s in sources.load() if s["id"] in sids and s["kind"] == "stalker")}.values():
                if now - p.told >= p.every - TICK / 2:
                    p.told = now
                    threading.Thread(target=p.still_here, name="boxdeck-stalker", daemon=True).start()
    except Exception as e:
        log("stalker: %s" % type(e).__name__)
    Later(TICK, _tick)


def start() -> None:
    Later(TICK, _tick)


# ---------------------------------------------------------------- its guide


def programmes(source: Json, wanted: dict[str, str], total: int) -> dict[str, list[guide.Event]]:
    """{ref: its programmes}. wanted: {channel's id: ref}. total: the portal's channels, whose guide comes all at once."""
    p, now = portal(source), time.time()
    hours = max(30, min(24 * 4, 20000 // max(1, total)))  # it is read once a day
    js = p.ask("itv", "get_epg_info", period=hours)
    data = js.get("data") if isinstance(js, dict) else None
    found: dict[str, list[guide.Event]] = {}
    if isinstance(data, dict):
        for ident, ref in wanted.items():
            found[ref] = _events(data.get(ident), now)
    if not any(found.values()):
        end = time.monotonic() + SHORT_SECONDS
        for i, (ident, ref) in enumerate(list(wanted.items())[:SHORT_GUIDES]):
            if time.monotonic() > end or i == 20 and not any(found.values()):
                break
            js = p.ask("itv", "get_short_epg", ch_id=ident, size=20)
            if js is None:  # it doesn't know the question
                break
            found[ref] = _events(js, now)
    return {ref: events for ref, events in found.items() if events}


def _events(rows: Any, now: float) -> list[guide.Event]:
    out: list[guide.Event] = []
    for r in _rows(rows):
        begin, stop = _int(r.get("start_timestamp")), _int(r.get("stop_timestamp"))
        if begin and stop > now:
            out.append((begin, max(0, stop - begin), guide.plain(r.get("name"), guide.TITLE), "", guide.plain(r.get("descr"), guide.TEXT), 0))
    return guide.in_order(out, now)
