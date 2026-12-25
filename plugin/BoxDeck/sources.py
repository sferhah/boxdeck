"""IPTV sources: a provider's channels as favourites lists, one per category chosen, read again every day.

A source is a playlist's address (M3U) or an Xtream login. Its lists are ordinary favourites lists, which
Enigma2 shows and plays by itself; only files named userbouquet.boxdeck_<source>_<category>.tv are ever
written or removed, and their lines in bouquets.tv.

The lists that were there already can be looked into: their channels' web addresses, shown and changed one by
one, only after root's password (an address can hold a login).

The page never gets a source's address, username or password back: only the server's name. Enigma2 needs each
channel's full address in the list's file, though, often with the login in it.

A source is read in a thread; files are written on the main loop, which Enigma2's own list editor uses."""
from __future__ import annotations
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
from urllib.parse import quote, unquote, urlencode, urlsplit

from enigma import eDVBDB

from . import core, iptv
from .core import Busy, Json, Later, controller, log

MB = 1024 * 1024
MAX_BYTES = 200 * MB  # of a playlist: a provider's films and series, left out, can be most of it
MAX_JSON = 64 * MB
MAX_SECONDS = 180.0
MAX_CHANNELS = 10000  # in the lists of one source: more would slow the TV's menus down
FIRST_CHECK_SECONDS = 120.0
CHECK_SECONDS = 3600.0
DAY = 24 * 3600.0
RETRY = 3 * 3600.0  # after a failure
SCHEMES = ("http", "https", "rtsp", "rtmp", "udp", "rtp")
FILMS = re.compile(r"/(movie|series)/|\.(mp4|mkv|avi|mov|wmv|flv|mpg|mpeg)$", re.I)
UNREACHABLE = "The provider's server can't be reached"


class Channel(NamedTuple):
    group: str
    name: str
    url: str
    headers: tuple[tuple[str, str], ...] = ()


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


def _write(path: str, text: str, mode: int = 0o644, errors: str = "replace") -> None:
    """Whole or not at all, whatever happens meanwhile."""
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)  # its rights would stay
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="utf-8", errors=errors, newline="\n") as f:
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


def _pieces(url: str, limit: int) -> Iterator[bytes]:
    """What the address gives, decompressed if need be."""
    end = time.monotonic() + MAX_SECONDS
    try:
        answer = iptv.fetch(url, iptv.Source(url, ()))
    except iptv.Refused as e:
        raise Failed("The provider's server refused (error %d): is the login right?" % e.status if e.status else UNREACHABLE) from None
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


def parse_m3u(lines: Iterator[str]) -> Iterator[Channel]:
    """The channels of a playlist; not its films and series."""
    name = group = ""
    headers: dict[str, str] = {}
    started = False
    for line in lines:
        if line.startswith("#EXT-X-"):
            raise Failed("This address is a single channel, not a list of channels")
        if line.startswith("#EXTINF:"):
            started = True
            tags = {k.lower(): v for k, v in _ATTRIBUTE.findall(line)}
            name = _clean(_ATTRIBUTE.sub("", line).partition(",")[2]) or _clean(tags.get("tvg-name", ""))
            group = tags.get("group-title", "") or group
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
                              tuple((k, v) for k, v in headers.items() if v and v.isprintable() and "&" not in v))
            name = group = ""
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
                                 "%s/live/%s/%s/%s.%s" % (server, quote(user, safe=""), quote(password, safe=""), s["stream_id"], kind)))
    yield from sorted(found, key=lambda c: order.get(c.group, len(order)))  # the provider's order of categories


def read(source: Json) -> dict[str, list[Channel]]:
    """{category: its channels}, in the source's order. Failed if there is none."""
    groups: dict[str, list[Channel]] = {}
    seen: set[tuple[str, str]] = set()
    channels = _xtream(source) if source["kind"] == "xtream" else parse_m3u(_lines(_pieces(source["url"], MAX_BYTES)))
    for c in channels:
        if (c.group, c.url) not in seen:
            seen.add((c.group, c.url))
            groups.setdefault(c.group, []).append(c)
    if not groups:
        raise Failed("The provider's list has no channel")
    return groups


def _in_thread(source: Json, then: Callable[[dict[str, list[Channel]], str | None], None]) -> None:
    """Reads the source, then calls then(categories, error) on the main loop."""
    def work() -> None:
        from twisted.internet import reactor
        groups: dict[str, list[Channel]] = {}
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
    headers = "&".join("%s=%s" % h for h in c.headers)
    return "4097:0:1:0:0:0:0:0:0:0:%s:%s" % (_escape(c.url + ("#" + headers if headers else "")), _escape(c.name))


def _list_text(source: Json, group: str, channels: list[Channel]) -> str:
    lines = ["#NAME %s" % (" - ".join(x for x in (source["name"], group) if x))]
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


def _update(source: Json, groups: dict[str, list[Channel]]) -> None:
    """The source's lists as it is now. A category that isn't there any more keeps its list as it was."""
    chosen = {g: groups[g] for g in source["groups"] if g in groups}
    count = sum(len(c) for c in chosen.values())
    if count > MAX_CHANNELS:
        raise ValueError("That makes %d channels: choose fewer categories (at most %d channels)" % (count, MAX_CHANNELS))
    _apply(source, {_file(source, g): _list_text(source, g, c) for g, c in chosen.items()}, {_file(source, g) for g in source["groups"]})
    now = time.time()
    source.update(channels=count, missing=[g for g in source["groups"] if g not in groups], updated=now, tried=now, error=None)
    _keep(source)
    log("sources: %s: %d lists, %d channels" % (source["id"], len(chosen), count))


# ---------------------------------------------------------------- what the page does

_busy: set[str] = set()  # the sources being refreshed
_draft: Json = {"token": "", "busy": False, "error": None, "source": None, "groups": {}}  # the one being added or edited


def summary() -> Json:
    return {"lists": others(), "sources": [{"id": s["id"], "name": s["name"], "kind": s["kind"], "server": urlsplit(s["url"]).hostname or "",
                         "groups": s["groups"], "channels": s["channels"], "missing": s["missing"], "updated": s["updated"],
                         "error": s["error"], "busy": s["id"] in _busy} for s in load()]}


def start_reading(body: Json) -> Json:
    """{"kind", "url", "username", "password"} of a new source; {"id"} for one kept, with what changes. Gives the token
    that reading() and save() want."""
    old = _find(body["id"]) if body.get("id") else None
    kind = old["kind"] if old else body.get("kind")
    if kind not in ("m3u", "xtream"):
        raise ValueError("Give {kind: m3u or xtream}")
    url = old["url"] if old and not body.get("url") else _address(body.get("url"))
    source: Json = dict(old or {"id": secrets.token_hex(4), "name": "", "groups": [], "channels": 0, "missing": [], "updated": None}, kind=kind, url=url)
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
    token = secrets.token_hex(8)
    _draft.update(token=token, busy=True, error=None, source=source, groups={})

    def done(groups: dict[str, list[Channel]], error: str | None) -> None:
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
    return {"busy": d["busy"], "error": d["error"], "name": s["name"] or urlsplit(s["url"]).hostname, "chosen": s["groups"],
            "groups": [{"name": g, "channels": len(c)} for g, c in d["groups"].items()], "most": MAX_CHANNELS}


def save(body: Json) -> Json:
    """{"token", "name", "groups": [...]}: keeps the source and writes its lists."""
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
    _update(source, d["groups"])
    _draft.update(token="", source=None, groups={})
    return summary()


def refresh(sid: object) -> Json:
    source = _find(sid)
    if source["id"] not in _busy:
        _busy.add(source["id"])

        def done(groups: dict[str, list[Channel]], error: str | None) -> None:
            try:
                _refreshed(source["id"], groups, error)
            finally:
                _busy.discard(source["id"])
        _in_thread(source, done)
    return summary()


def _refreshed(sid: str, groups: dict[str, list[Channel]], error: str | None) -> None:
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
    _write(_path(), json.dumps({"sources": [s for s in load() if s["id"] != sid]}, ensure_ascii=False, indent=1), 0o600)
    return summary()


# ---------------------------------------------------------------- the lists that were there already

OPEN_SECONDS = 3600.0
_opened: dict[str, tuple[float, str, dict[int, str]]] = {}  # {token: (until when, list file, {line: its text})}


def _split(line: str) -> tuple[list[str], str, str] | None:
    """(the reference's fields, web address, headers after it) of a list's line; None if it has no address, or one of the
    receiver's own programs (a satellite channel by a detour)."""
    if not line.startswith("#SERVICE ") or "//" not in line:
        return None
    f = line[9:].rstrip("\r").split(":")
    if len(f) < 11 or controller()._classify(":".join(f))[0] != "iptv":
        return None
    url, mark, headers = unquote(f[10], errors="surrogateescape").strip().partition("#")
    own = re.match(r"^\w+://([^/?]*@)?(localhost|127\.[\d.]+|0\.0\.0\.0):(\d+)", url)
    if "://" not in url or own and int(own.group(3)) in iptv.DISH_PORTS:
        return None
    return f, url, mark + headers


def _raw_lines(name: str) -> list[str]:
    """Every byte kept, whatever the encoding, so that the rest of the file is written back as it was."""
    with open(os.path.join(core.E2DIR, name), encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read().split("\n")


def others() -> list[Json]:
    """The lists with web addresses that aren't BoxDeck's own. No address here."""
    out = []
    for name in controller()._bouquet_files():
        if not name.startswith("userbouquet.boxdeck_"):
            title, lines, _ = controller()._parse_bouquet(name)
            count = sum(1 for line in lines if _split(line))
            if count:
                out.append({"file": name, "name": title.replace("::", "").strip(" |:") or name, "channels": count})
    return out


def open_list(name: object) -> Json:
    """The addresses of a list, and the token to change them with. After root's password only."""
    if name not in [b["file"] for b in others()]:
        raise ValueError("Unknown favourites list: %s" % name)
    lines, items = _raw_lines(str(name)), []
    known: dict[int, str] = {}
    for i, line in enumerate(lines):
        parts = _split(line)
        if parts:
            known[i] = line
            after = lines[i + 1] if i + 1 < len(lines) else ""
            desc = after[13:].strip() if after.startswith("#DESCRIPTION ") else ""
            items.append({"line": i, "name": _shown(iptv.name_of(":".join(parts[0]), desc)), "url": _shown(parts[1])})
    now = time.monotonic()
    for old in [t for t, (until, _, _) in _opened.items() if until < now]:
        del _opened[old]
    token = secrets.token_hex(16)
    _opened[token] = (now + OPEN_SECONDS, str(name), known)
    return {"token": token, "file": name, "items": items}


def _shown(text: str) -> str:
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def change_address(body: Json) -> Json:
    """{"token", "line", "url"}: another web address for a channel. Its name, numbers and headers stay."""
    until, name, known = _opened.get(str(body.get("token")), (0.0, "", {}))
    line = body.get("line")
    if until < time.monotonic() or not isinstance(line, int) or line not in known:
        raise ValueError("The list was opened too long ago: open it again")
    url = str(body.get("url") or "").strip().partition("#")[0]
    if " " in url or not _playable(url):
        raise ValueError("Give the address in full, as http://server:port/...")
    if controller().busy():
        raise Busy("Another job is running: try again when it has ended")
    lines = _raw_lines(name) if name in controller()._bouquet_files() else []
    parts = _split(lines[line]) if line < len(lines) and lines[line] == known[line] else None
    if parts is None:
        raise ValueError("The list has changed meanwhile: open it again")
    f, old, headers = parts
    if url != old:
        f[10] = _escape(url + headers)
        lines[line] = known[line] = "#SERVICE " + ":".join(f) + ("\r" if lines[line].endswith("\r") else "")
        path = os.path.join(core.E2DIR, name)
        _backup(path)
        _write(path, "\n".join(lines), errors="surrogateescape")
        eDVBDB.getInstance().reloadBouquets()
        log("sources: an address changed in %s" % name)
    return {"url": url}


# ---------------------------------------------------------------- every day


def due(source: Json, now: float) -> bool:
    since = now - float(source["tried"] or 0)
    return since > (RETRY if source["error"] else DAY) or since < -DAY  # the clock was wrong then


def _tick() -> None:
    try:
        now = time.time()
        if now > 1.7e9 and not controller().busy():  # else the clock isn't set yet
            for s in load():
                if due(s, now):
                    refresh(s["id"])
    except Exception as e:
        log("sources: %s" % type(e).__name__)
    Later(CHECK_SECONDS, _tick)


def start() -> None:
    Later(FIRST_CHECK_SECONDS, _tick)
