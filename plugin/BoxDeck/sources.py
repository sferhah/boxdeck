"""IPTV sources: a provider's channels as favourites lists, one per category chosen, read again every day.

A source is a playlist's address (M3U), an Xtream login, or a Stalker portal with a MAC address (stalker.py). Its lists are ordinary favourites lists, which
Enigma2 shows and plays by itself; only files named userbouquet.boxdeck_<source>_<category>.tv are ever
written or removed, and their lines in bouquets.tv.

The lists that were there already can be downloaded, as they are or as an M3U playlist, only after root's
password (an address can hold a login).

The page never gets a source's address, username or password back: only the server's name. Enigma2 needs each
channel's full address in the list's file, though, often with the login in it.

A source is read in a thread; files are written on the main loop, which Enigma2's own list editor uses."""
from __future__ import annotations
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

from enigma import eDVBDB

from . import core, guide, iptv, stalker
from .core import Busy, Json, Later, controller, log

MB = 1024 * 1024
MAX_BYTES = 200 * MB  # of a playlist: a provider's films and series, left out, can be most of it
MAX_JSON = 64 * MB
MAX_GUIDE = 600 * MB  # a guide's file, uncompressed: it is read as it comes
GUIDE_SECONDS = 420.0  # for all the guides a playlist names
MAX_SECONDS = 180.0
MAX_CHANNELS = 10000  # in the lists of one source: more would slow the TV's menus down
FIRST_CHECK_SECONDS = 120.0
CHECK_SECONDS = 3600.0
DAY = 24 * 3600.0
RETRY = 3 * 3600.0  # after a failure
SCHEMES = ("http", "https", "rtsp", "rtmp", "udp", "rtp")
FILMS = re.compile(r"/(movie|series)/|\.(mp4|mkv|avi|mov|wmv|flv|mpg|mpeg)$", re.I)
UNREACHABLE = "The provider's server can't be reached"
REFUSED = "The provider's server refused (error %d): is the login right?"
NOT_A_GUIDE = "The TV guide's address gives no TV guide (XMLTV)"


class Channel(NamedTuple):
    group: str
    name: str
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    guide: str = ""  # what the provider's TV guide calls it
    portal: stalker.Entry | None = None  # as a Stalker portal has it


class Groups(dict[str, list[Channel]]):
    """{category: its channels}, and the addresses of the TV guide that the playlist names."""
    guides: tuple[str, ...] = ()
    own_guide = False  # a portal's, which has no address


class Failed(Exception):
    """The source can't be read: the message is for the page."""


# ---------------------------------------------------------------- the sources kept


def _path() -> str:
    return os.path.join(core.E2DIR, "boxdeck-sources.json")


def load() -> list[Json]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    return [s for s in data["sources"] if re.match(r"^[0-9a-f]{8}$", s["id"])]


def _write(path: str, text: str, mode: int = 0o644) -> None:
    """Whole or not at all, whatever happens meanwhile."""
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)  # its rights would stay
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def _keep(source: Json) -> None:
    """Adds the source, or replaces it."""
    kept = load()
    at = next((i for i, s in enumerate(kept) if s["id"] == source["id"]), len(kept))
    kept[at:at + 1] = [source]
    _write(_path(), json.dumps({"sources": kept}, ensure_ascii=False, indent=1), 0o600)


def _backup(path: str) -> None:
    folder = os.path.join(core.E2DIR, os.path.basename(core.BACKUP_DIR))
    os.makedirs(folder, exist_ok=True)
    shutil.copy2(path, os.path.join(folder, "%s.%s" % (os.path.basename(path), time.strftime("%Y%m%d-%H%M%S"))))


def _find(sid: object) -> Json:
    for s in load():
        if s["id"] == sid:
            return s
    raise ValueError("This source is no longer there")


# ---------------------------------------------------------------- reading a source


def _clean(text: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _address(text: object) -> str:
    """A web address as typed; ValueError if it isn't one."""
    url = str(text or "").strip()
    if url and "://" not in url:
        url = "http://" + url
    try:
        u = urlsplit(url)
        good = u.scheme.lower() in ("http", "https") and bool(u.hostname) and (u.port is None or u.port > 0)
    except ValueError:
        good = False
    if not good or not url.isprintable() or " " in url:
        raise ValueError("Give the address in full, as http://server:port/...")
    return url


def _pieces(url: str, limit: int, named_by: str = "") -> Iterator[bytes]:
    """What the address gives, decompressed if need be. named_by: the source it comes from, if nobody typed it: it can't
    lead to another device of the home network then."""
    end = time.monotonic() + MAX_SECONDS
    try:
        answer = iptv.fetch(url, iptv.Source(named_by or url, ()))
    except iptv.Refused as e:
        raise Failed(REFUSED % e.status if e.status else UNREACHABLE) from None
    try:
        unzip = zlib.decompressobj(47) if answer.peek()[:2] == b"\x1f\x8b" else None
        total = 0
        while True:
            data = answer.read()
            if not data:
                if unzip:
                    yield unzip.flush()
                return
            while data:
                piece = unzip.decompress(data, MB) if unzip else data
                data = unzip.unconsumed_tail if unzip else b""
                total += len(piece)
                if total > limit:
                    raise Failed("The provider's list is too big")
                yield piece
            if time.monotonic() > end:
                raise Failed("The provider's server is too slow")
    except (OSError, EOFError, zlib.error, http.client.HTTPException):
        raise Failed(UNREACHABLE) from None
    finally:
        answer.close()


def _lines(pieces: Iterator[bytes]) -> Iterator[str]:
    rest = b""
    for piece in pieces:
        *whole, rest = (rest + piece).split(b"\n")
        if len(rest) > MB:
            raise Failed("This address gives no playlist")
        for line in whole:
            yield line.decode("utf-8", "replace").strip("\ufeff\r ")
    yield rest.decode("utf-8", "replace").strip("\ufeff\r ")


_ATTRIBUTE = re.compile(r'([\w-]+)="([^"]*)"')
_HEADERS = {"http-user-agent": "User-Agent", "http-referrer": "Referer", "http-referer": "Referer", "http-origin": "Origin"}


def parse_m3u(lines: Iterator[str], guides: list[str] | None = None) -> Iterator[Channel]:
    """The channels of a playlist; not its films and series. guides: gets the addresses of its TV guide."""
    name = group = tvg = ""
    headers: dict[str, str] = {}
    started = False
    for line in lines:
        if line.startswith("#EXT-X-"):
            raise Failed("This address is a single channel, not a list of channels")
        if line.startswith("#EXTM3U") and guides is not None:
            tags = {k.lower(): v for k, v in _ATTRIBUTE.findall(line)}
            guides += [x.strip() for x in (tags.get("x-tvg-url") or tags.get("url-tvg") or "").split(",") if x.strip()]
        elif line.startswith("#EXTINF:"):
            started = True
            tags = {k.lower(): v for k, v in _ATTRIBUTE.findall(line)}
            name = _clean(_ATTRIBUTE.sub("", line).partition(",")[2]) or _clean(tags.get("tvg-name", ""))
            group = tags.get("group-title", "") or group
            tvg = tags.get("tvg-id", "").strip()
        elif line.startswith("#EXTGRP:"):
            group = line[8:]
        elif line.startswith("#EXTVLCOPT:"):
            key, _, value = line[11:].partition("=")
            if key.strip().lower() in _HEADERS:
                headers[_HEADERS[key.strip().lower()]] = value.strip()
        elif line and not line.startswith("#"):
            url, _, more = line.partition("|")  # Kodi's way: address|User-Agent=x&Referer=y
            for part in more.split("&"):
                key, eq, value = part.partition("=")
                if eq and re.match(r"^[A-Za-z][A-Za-z-]*$", key):
                    headers[key] = value
            url = url.partition("#")[0]
            if started and _playable(url) and not FILMS.search(url.partition("?")[0]):
                # several categories ("News;Public"): the first
                yield Channel(_clean(group.split(";")[0]), name or _clean(url.rpartition("/")[2]) or "IPTV", url,
                              tuple((k, v) for k, v in headers.items() if v and v.isprintable() and "&" not in v), tvg)
            name = group = tvg = ""
            headers = {}
    if not started:
        raise Failed("This address gives no playlist")


def _playable(url: str) -> bool:
    try:
        u = urlsplit(url)
        return u.scheme.lower() in SCHEMES and bool(u.netloc) and url.isprintable() and (u.port or 1) > 0
    except ValueError:
        return False


def _xtream(source: Json) -> Iterator[Channel]:
    server, user, password = source["url"].rstrip("/"), source["username"], source["password"]

    def ask(**more: str) -> Any:
        query = urlencode(dict(username=user, password=password, **more))
        try:
            return json.loads(b"".join(_pieces("%s/player_api.php?%s" % (server, query), MAX_JSON)).decode("utf-8", "replace"))
        except ValueError:
            raise Failed("This server has no Xtream login") from None

    account = ask()
    info = account.get("user_info") if isinstance(account, dict) else None
    if not isinstance(info, dict):
        raise Failed("This server has no Xtream login")
    if str(info.get("auth", 1)) != "1":
        raise Failed("The provider refused the username or password")
    if str(info.get("status") or "Active").lower() != "active":
        raise Failed("The provider says this login is no longer active")
    formats = info.get("allowed_output_formats") or ["ts"]
    kind = "ts" if "ts" in formats else "m3u8"
    groups, streams = ask(action="get_live_categories"), ask(action="get_live_streams")
    if not isinstance(groups, list) or not isinstance(streams, list):
        raise Failed("This server has no Xtream login")
    names = {str(g.get("category_id")): _clean(str(g.get("category_name") or "")) for g in groups if isinstance(g, dict)}
    order = {name: i for i, name in enumerate(names.values())}
    found = []
    for s in streams:
        if isinstance(s, dict) and re.match(r"^\d+$", str(s.get("stream_id"))):
            found.append(Channel(names.get(str(s.get("category_id")), ""), _clean(str(s.get("name") or "")) or "IPTV",
                                 "%s/live/%s/%s/%s.%s" % (server, quote(user, safe=""), quote(password, safe=""), s["stream_id"], kind),
                                 guide=str(s.get("epg_channel_id") or "").strip()))
    yield from sorted(found, key=lambda c: order.get(c.group, len(order)))  # the provider's order of categories


def _said(e: iptv.Refused) -> Failed:
    """In words about the provider, not about one channel."""
    if isinstance(e, stalker.Said):
        return Failed(str(e))
    return Failed(REFUSED % e.status if e.status else UNREACHABLE)


def _stalker(source: Json) -> Iterator[Channel]:
    try:
        found = stalker.channels(source)
    except iptv.Refused as e:
        raise _said(e) from None
    for c in found:
        url = stalker.direct(c.entry)
        web = urlsplit(url).scheme.lower() in ("http", "https")  # opened through BoxDeck too: it says who asks
        if not web and url and not _playable(url):
            continue
        yield Channel(_clean(c.group), _clean(c.name) or "IPTV", url if url and not web else stalker.own_address(source["id"], c.entry.id),
                      () if url and not web else (("User-Agent", stalker.AGENT),), c.guide, c.entry)


def read(source: Json) -> Groups:
    """{category: its channels}, in the source's order. Failed if there is none."""
    groups = Groups()
    guides: list[str] = []
    seen: set[tuple[str, str]] = set()
    channels = _xtream(source) if source["kind"] == "xtream" else _stalker(source) if source["kind"] == "stalker" else parse_m3u(
        _lines(_pieces(source["url"], MAX_BYTES)), guides)
    groups.own_guide = source["kind"] == "stalker"
    for c in channels:
        if (c.group, c.url) not in seen:
            seen.add((c.group, c.url))
            groups.setdefault(c.group, []).append(c)
    if not groups:
        raise Failed("The provider's list has no channel")
    if source["kind"] == "xtream":
        guides = ["%s/xmltv.php?%s" % (source["url"].rstrip("/"), urlencode({"username": source["username"], "password": source["password"]}))]
    groups.guides = tuple(dict.fromkeys(urljoin(source["url"], g) for g in guides))
    return groups


def read_guide(addresses: tuple[str, ...], named_by: str, wanted: list[guide.Wanted]) -> dict[str, list[guide.Event]]:
    """{channel: its programmes}: from the first address, then from the next for the channels still without any."""
    found: dict[str, list[guide.Event]] = {}
    error: Failed | None = None
    end = time.monotonic() + GUIDE_SECONDS
    for url in addresses:
        rest = [w for w in wanted if w.ref not in found]
        if not rest or time.monotonic() > end:
            break
        try:
            if urlsplit(url).scheme.lower() not in ("http", "https"):
                raise guide.NoGuide
            found.update(guide.parse(_pieces(url, MAX_GUIDE, named_by), rest, time.time()))
        except guide.NoGuide:
            error = Failed(NOT_A_GUIDE)
        except Failed as e:
            error = e
    if error and not found:
        raise error
    return found


def _in_thread(source: Json, then: Callable[[Groups, str | None], None]) -> None:
    """Reads the source, then calls then(categories, error) on the main loop."""
    def work() -> None:
        from twisted.internet import reactor
        groups = Groups()
        error = None
        try:
            groups = read(source)
        except Failed as e:
            error = str(e)
        except Exception as e:
            log("sources: %s" % type(e).__name__)  # its message could hold the address
            error = UNREACHABLE
        reactor.callFromThread(then, groups, error)
    threading.Thread(target=work, name="boxdeck-sources", daemon=True).start()


# ---------------------------------------------------------------- the lists


def _file(source: Json, group: str) -> str:
    """The same each time, so the profiles that have the list keep it."""
    return "userbouquet.boxdeck_%s_%s.tv" % (source["id"], hashlib.sha256(group.encode("utf-8", "replace")).hexdigest()[:8])


def _escape(text: str) -> str:
    return text.replace("%", "%25").replace(":", "%3a")  # Enigma2 undoes both


def _ref(c: Channel) -> str:
    """With DVB numbers of its own, by which Enigma2 knows its programmes."""
    headers = "&".join("%s=%s" % h for h in c.headers)
    return "4097:0:1:%s:0:0:0:0:%s:%s" % (guide.numbers(c.url), _escape(c.url + ("#" + headers if headers else "")), _escape(c.name))


def _list_text(source: Json, group: str, channels: list[Channel]) -> str:
    lines = ["#NAME %s" % (" | ".join(x for x in (source["name"], group) if x))]
    for c in channels:
        lines += ["#SERVICE %s" % _ref(c), "#DESCRIPTION %s" % c.name]
    return "\n".join(lines) + "\n"


def _registered(lines: list[str]) -> dict[str, int]:
    """{list file: its line in bouquets.tv}"""
    found = ((re.search(r'FROM BOUQUET "([^"]+)"', line), i) for i, line in enumerate(lines))
    return {m.group(1): i for m, i in found if m}


def _apply(source: Json, texts: dict[str, str], wanted: set[str]) -> None:
    """Writes these lists of the source ({file: its text}), and removes those not wanted any more. New ones go to the
    end, so the other lists' channels keep their numbers."""
    if controller().busy():
        raise Busy("Another job is running: try again when it has ended")
    changed = False
    for name, text in texts.items():
        path = os.path.join(core.E2DIR, name)
        try:
            with open(path, encoding="utf-8") as f:
                same = f.read() == text
        except (OSError, ValueError):
            same = False
        if not same:
            _write(path, text)
            changed = True
    top = os.path.join(core.E2DIR, "bouquets.tv")
    lines = core._read_lines(top)
    ours = re.compile(r"^userbouquet\.boxdeck_%s_[0-9a-f]{8}\.tv$" % source["id"])
    there = _registered(lines)
    gone = {i for name, i in there.items() if ours.match(name) and name not in wanted}
    kept = [line for i, line in enumerate(lines) if i not in gone]
    while kept and not kept[-1].strip():
        kept.pop()
    kept += ['#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "%s" ORDER BY bouquet' % name for name in texts if name not in there]
    if [x for x in lines if x.strip()] != [x for x in kept if x.strip()]:
        _backup(top)
        _write(top, "\n".join(kept) + "\n")
        changed = True
    for name in os.listdir(core.E2DIR):
        if ours.match(name) and name not in wanted:
            os.remove(os.path.join(core.E2DIR, name))
    if changed:
        eDVBDB.getInstance().reloadBouquets()


def _update(source: Json, groups: Groups) -> None:
    """The source's lists as it is now. A category that isn't there any more keeps its list as it was."""
    chosen = {g: groups[g] for g in source["groups"] if g in groups}
    count = sum(len(c) for c in chosen.values())
    if count > MAX_CHANNELS:
        raise ValueError("That makes %d channels: choose fewer categories (at most %d channels)" % (count, MAX_CHANNELS))
    _apply(source, {_file(source, g): _list_text(source, g, c) for g, c in chosen.items()}, {_file(source, g) for g in source["groups"]})
    if source["kind"] == "stalker":
        # Those of a category that isn't there any more stay: its list does
        links = {i: row for i, row in stalker.kept(source["id"]).items() if row[0] in source["groups"] and row[0] not in groups}
        links.update({c.portal.id: [g, c.portal.cmd, c.portal.temporary] for g, found in chosen.items() for c in found if c.portal})
        _write(stalker.path(source["id"]), json.dumps(links, ensure_ascii=False), 0o600)
    now = time.time()
    source.update(channels=count, missing=[g for g in source["groups"] if g not in groups], updated=now, tried=now, error=None)
    _keep(source)
    log("sources: %s: %d lists, %d channels" % (source["id"], len(chosen), count))
    _guide(source, [c for channels in chosen.values() for c in channels], groups)


# ---------------------------------------------------------------- their TV guide

_guiding: dict[str, object] = {}  # {source whose guide is being read: which reading}


def _guide(source: Json, channels: list[Channel], groups: Groups) -> None:
    """Reads the source's guide: the one typed for it, else the provider's own."""
    sid, own = source["id"], source.get("guide_url") or ""
    addresses = (own,) if own else groups.guides
    if not addresses and not groups.own_guide:
        _guiding.pop(sid, None)
        source["guide"] = None
        return _keep(source)
    wanted = {r: guide.Wanted(r, c.guide, c.name) for c in channels for r in [_epg_ref(c)]}
    ids = {c.portal.id: _epg_ref(c) for c in channels if c.portal}
    total = sum(len(c) for c in groups.values())
    mine = _guiding[sid] = object()

    def done(found: dict[str, list[guide.Event]], error: str | None) -> None:
        if _guiding.get(sid) is mine:  # else it was read again since, or deleted
            guide.store(found, lambda count: kept(count, error))

    def kept(count: int, error: str | None) -> None:
        if _guiding.get(sid) is not mine:
            return
        try:
            now = next((s for s in load() if s["id"] == sid), None)
            if now is not None:
                now["guide"] = {"channels": count, "error": error}
                _keep(now)
            log("sources: %s: TV guide for %d channels%s" % (sid, count, ", " + error if error else ""))
        finally:
            _guiding.pop(sid, None)

    def work() -> None:
        from twisted.internet import reactor
        found: dict[str, list[guide.Event]] = {}
        error = None
        try:
            found = read_guide(addresses, "" if own else source["url"], list(wanted.values())) if addresses else stalker.programmes(source, ids, total)
        except iptv.Refused as e:
            error = str(_said(e))
        except Failed as e:
            error = str(e)
        except Exception as e:
            log("sources: guide: %s" % type(e).__name__)  # its message could hold the address
            error = NOT_A_GUIDE
        reactor.callFromThread(done, found, error)
    threading.Thread(target=work, name="boxdeck-guide", daemon=True).start()


def _epg_ref(c: Channel) -> str:
    return "1:0:1:%s:0:0:0:0:" % guide.numbers(c.url)


def _guide_lost(source: Json) -> bool:
    if not (source.get("guide") or {}).get("channels"):
        return False
    refs = [r for g in source["groups"] for _, r, _ in controller()._parse_bouquet(_file(source, g))[2]]
    return guide.lost("1:0:1:%s:0:0:0:0:" % ":".join(r.split(":")[3:6]) for r in refs)


# ---------------------------------------------------------------- what the page does

_busy: set[str] = set()  # the sources being refreshed
_draft: Json = {"token": "", "busy": False, "error": None, "source": None, "groups": {}}  # the one being added or edited


def summary() -> Json:
    return {"lists": others(), "portals": stalker.known(), "logins": logins(), "sources": [{"id": s["id"], "name": s["name"], "kind": s["kind"], "server": urlsplit(s["url"]).hostname or "",
                         "groups": s["groups"], "channels": s["channels"], "missing": s["missing"], "updated": s["updated"],
                         "error": s["error"], "busy": s["id"] in _busy or s["id"] in _guiding,
                         "guide": s.get("guide"), "own_guide": bool(s.get("guide_url")), "guide_busy": s["id"] in _guiding} for s in load()]}


def start_reading(body: Json) -> Json:
    """{"kind", "url", "username", "password", "mac"} of a new source; {"id"} for one kept, with what changes;
    {"from": {"portal", "mac"}} for a portal that another plugin knows (stalker.known()), {"from": {"login"}} for an
    Xtream login that another one knows (logins()). Gives the token that reading() and save() want."""
    name = ""
    if isinstance(body.get("from"), dict) and "login" in body["from"]:
        body = _login(body["from"]["login"])
        name = body["name"]
    elif isinstance(body.get("from"), dict):
        body = {"kind": "stalker", "username": body.get("username"), "password": body.get("password"), **stalker.known_login(body["from"])}
    old = _find(body["id"]) if body.get("id") else None
    kind = old["kind"] if old else body.get("kind")
    if kind not in ("m3u", "xtream", "stalker"):
        raise ValueError("Give {kind: m3u, xtream or stalker}")
    url = old["url"] if old and not body.get("url") else _address(body.get("url"))
    source: Json = dict(old or {"id": secrets.token_hex(4), "name": name, "groups": [], "channels": 0, "missing": [], "updated": None}, kind=kind, url=url)
    if kind == "xtream":
        u = urlsplit(url)
        source["url"] = "%s://%s%s" % (u.scheme, u.netloc, re.sub(r"/[\w.-]+\.php$", "", u.path).rstrip("/"))
        for key in ("username", "password"):
            given = str(body.get(key) or "").strip()
            # the login kept is never sent to another server: it would give it away
            if not given and (old is None or source["url"] != old["url"]):
                raise ValueError("Give the username and the password")
            if given:
                source[key] = given
    if kind == "stalker":
        source["url"] = urlsplit(url)._replace(query="", fragment="").geturl()
        moved = old is None or source["url"] != old["url"]
        if body.get("mac") or moved:  # as above: what is kept only goes to its own portal
            source["mac"] = stalker.clean_mac(body.get("mac"))
        for key in ("username", "password"):  # few portals want them
            given = str(body.get(key) or "").strip()
            if given or moved:
                source[key] = given
    token = secrets.token_hex(8)
    _draft.update(token=token, busy=True, error=None, source=source, groups={})

    def done(groups: Groups, error: str | None) -> None:
        if _draft["token"] == token:  # else another one was started since
            _draft.update(busy=False, error=error, groups=groups)
    _in_thread(source, done)
    return {"token": token}


def _drafted(token: object) -> Json:
    if not token or token != _draft["token"]:
        raise ValueError("The categories were read too long ago: read them again")
    return _draft


def reading(token: object) -> Json:
    """How far the reading is, then the categories."""
    d = _drafted(token)
    s = d["source"]
    return {"busy": d["busy"], "error": d["error"], "guide": bool(getattr(d["groups"], "guides", ()) or getattr(d["groups"], "own_guide", False)), "name": s["name"] or urlsplit(s["url"]).hostname, "chosen": s["groups"],
            "groups": [{"name": g, "channels": len(c)} for g, c in d["groups"].items()], "most": MAX_CHANNELS}


def save(body: Json) -> Json:
    """{"token", "name", "groups": [...], "guide_url"}: keeps the source and writes its lists. guide_url: a TV guide's address,
    "" for the provider's own; left out, it stays as it was."""
    d = _drafted(body.get("token"))
    wanted = body.get("groups")
    if d["busy"] or not d["groups"] or not isinstance(wanted, list):
        raise ValueError("The categories were read too long ago: read them again")
    source = dict(d["source"], name=_clean(str(body.get("name") or ""))[:40])
    if not source["name"]:
        raise ValueError("Give the source a name")
    if any(s["id"] != source["id"] and s["name"].lower() == source["name"].lower() for s in load()):
        raise ValueError("Another source has this name")
    source["groups"] = [g for g in d["groups"] if g in wanted]
    if not source["groups"]:
        raise ValueError("Choose at least one category")
    if body.get("guide_url") is not None:
        source["guide_url"] = _address(body["guide_url"]) if str(body["guide_url"]).strip() else ""
    _update(source, d["groups"])
    _draft.update(token="", source=None, groups={})
    return summary()


def refresh(sid: object) -> Json:
    source = _find(sid)
    if source["id"] not in _busy:
        _busy.add(source["id"])

        def done(groups: Groups, error: str | None) -> None:
            try:
                _refreshed(source["id"], groups, error)
            finally:
                _busy.discard(source["id"])
        _in_thread(source, done)
    return summary()


def _refreshed(sid: str, groups: Groups, error: str | None) -> None:
    source = next((s for s in load() if s["id"] == sid), None)  # as it is now: edited, or deleted, meanwhile
    if source is None:
        return
    if not error:
        # A list deleted on the TV or in OpenWebif stays deleted
        there = _registered(core._read_lines(os.path.join(core.E2DIR, "bouquets.tv")))
        source["groups"] = [g for g in source["groups"] if _file(source, g) in there]
        try:
            _update(source, groups)
            return
        except (Busy, ValueError, OSError) as e:
            error = str(e)
    source.update(error=error, tried=time.time())  # the lists stay as they were
    _keep(source)
    log("sources: %s not refreshed: %s" % (sid, error))


def delete(sid: object) -> Json:
    """The source, with its lists."""
    source = _find(sid)
    _apply(source, {}, set())
    _guiding.pop(source["id"], None)
    if os.path.exists(stalker.path(source["id"])):
        os.remove(stalker.path(source["id"]))
    _write(_path(), json.dumps({"sources": [s for s in load() if s["id"] != sid]}, ensure_ascii=False, indent=1), 0o600)
    return summary()


# ---------------------------------------------------------------- the lists that were there already

def _split(ref: str) -> tuple[str, dict[str, str]] | None:
    """(address, the headers it asks for) of a list's entry; None if it has none, a code that only a plugin of the
    receiver can turn into one (pluto://...), or one of the receiver's own programs (a satellite channel by a detour)."""
    f = ref.split(":")
    if "//" not in ref or len(f) < 11 or controller()._classify(ref)[0] != "iptv":
        return None
    url, _, more = unquote(f[10]).strip().partition("#")
    if not url.isprintable() or " " in url:
        url = quote(url, safe="%/:=&?~+!$,;'@()*[]")
    own = re.match(r"^\w+://([^/?]*@)?(localhost|127\.[\d.]+|0\.0\.0\.0):(\d+)", url)
    if not _playable(url) or own and int(own.group(3)) in iptv.DISH_PORTS:
        return None
    headers = (part.partition("=") for part in more.split("&"))
    return url, {k: v for k, eq, v in headers if eq and re.match(r"^[A-Za-z][A-Za-z0-9-]*$", k) and v.isprintable()}


def _title(title: str, name: str) -> str:
    return title.replace("::", "").strip(" |:") or name


def others() -> list[Json]:
    """The lists with web addresses that aren't BoxDeck's own. No address here."""
    out = []
    for name in controller()._bouquet_files():
        if not name.startswith("userbouquet.boxdeck_"):
            title, _, entries = controller()._parse_bouquet(name)
            count = sum(1 for _, ref, _ in entries if _split(ref))
            if count:
                out.append({"file": name, "name": _title(title, name), "channels": count})
    return out


def download(name: object, kind: object) -> Json:
    """A list as a file, in base64: Enigma2's own ("list": as it is, byte for byte) or an M3U playlist ("m3u"). After
    root's password only."""
    if name not in [b["file"] for b in others()]:
        raise ValueError("Unknown favourites list: %s" % name)
    if kind == "list":
        with open(os.path.join(core.E2DIR, str(name)), "rb") as f:
            data = f.read()
    elif kind == "m3u":
        data = _m3u(str(name)).encode("utf-8", "replace")
    else:
        raise ValueError("Give {as: list or m3u}")
    return {"data": base64.b64encode(data).decode("ascii")}


def _logins() -> dict[str, Json]:
    """The Xtream logins in the XStreamity plugin's file, one per line: http://server:port/get.php?username=...&password=...,
    maybe with a name after " #". A line that starts with # is switched off. Only ever read."""
    found: dict[str, Json] = {}
    for i, line in enumerate(core.plugin_lines("XStreamity", "xstreamity", "playlists.txt")):
        address, _, name = line.partition(" #")
        try:
            u = urlsplit(_address(address) if re.match(r"^https?://", address, re.I) else "")
        except ValueError:
            continue
        given = {k: v[0].strip() for k, v in parse_qs(u.query).items()}
        if u.hostname and given.get("username") and given.get("password"):
            server = "%s://%s" % (u.scheme, u.netloc.rpartition("@")[2])
            # Its line and its server: nothing of the login
            found["%d-%s" % (i, hashlib.sha256(server.encode("utf-8", "replace")).hexdigest()[:12])] = {
                "kind": "xtream", "url": server, "username": given["username"], "password": given["password"], "name": _clean(name)[:40]}
    return found


def logins() -> list[Json]:
    """Those for the page: only the server's name, and the name given to it there."""
    return [{"id": i, "name": x["name"], "server": urlsplit(x["url"]).hostname} for i, x in _logins().items()]


def _login(which: object) -> Json:
    found = _logins().get(str(which))
    if found is None:
        raise ValueError("This source is no longer there")
    return found


def _m3u(name: str) -> str:
    title, _, entries = controller()._parse_bouquet(name)
    group = _clean(_title(title, name)).replace('"', "'")
    lines = ["#EXTM3U"]
    for _, ref, desc in entries:
        found = _split(ref)
        if not found:
            continue
        url, headers = found
        lines.append('#EXTINF:-1 group-title="%s",%s' % (group, _clean(iptv.name_of(ref, desc))))
        for key, option in (("user-agent", "http-user-agent"), ("referer", "http-referrer")):
            lines += ["#EXTVLCOPT:%s=%s" % (option, v) for k, v in headers.items() if k.lower() == key]
        rest = {k: v for k, v in headers.items() if k.lower() not in ("user-agent", "referer")}
        if rest:  # no common way: some apps read this one, the others take it for a remark
            lines.append("#EXTHTTP:%s" % json.dumps(rest))
        lines.append(url)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- every day


def due(source: Json, now: float) -> bool:
    since = now - float(source["tried"] or 0)
    return since > (RETRY if source["error"] else DAY) or since < -DAY  # the clock was wrong then


def _tick(first: bool = False) -> None:
    try:
        now = time.time()
        if now > 1.7e9 and not controller().busy():  # else the clock isn't set yet
            for s in load():
                if due(s, now) or first and _guide_lost(s):
                    refresh(s["id"])
    except Exception as e:
        log("sources: %s" % type(e).__name__)
    Later(CHECK_SECONDS, _tick)


def start() -> None:
    Later(FIRST_CHECK_SECONDS, lambda: _tick(True))
    stalker.start()
