"""The TV guide of the IPTV sources: a provider's XMLTV file, put into Enigma2's own guide (EPG).

From there everything has it: the TV's menus, the Watch page, the app, the IPTV profiles. Enigma2 knows a
channel's programmes by its DVB numbers, which a web address doesn't have: numbers() makes some up.

The file is read in a thread, as it comes: it can be hundreds of megabytes, for all the provider's channels.
Enigma2's guide is written on the main loop, a few channels at a time."""
from __future__ import annotations
import hashlib
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from .core import Later, log

DAY = 24 * 3600
DAYS = ((1500, 4), (4000, 2))  # (channels, days of programmes kept for that many); one day for more: they stay in memory
AT_ONCE = 5  # channels, for each turn of the main loop
PAUSE = 0.03
PIECE = 16 * 1024  # bytes read between two breaths
BREATH = 0.004  # seconds left to the TV's interface after each piece: Python runs one thread at a time
TITLE, TEXT = 200, 1200  # characters
Event = tuple[int, int, str, str, str, int]  # begin, seconds, title, subtitle, description, kind: as Enigma2 imports them


class Wanted(NamedTuple):
    """A channel whose programmes are looked for."""
    ref: str  # as the EPG knows it
    guide: str  # its name in the guide's file (tvg-id), if the provider gives one
    name: str


class NoGuide(Exception):
    """What was read is no TV guide."""


def numbers(url: str) -> str:
    """Three DVB numbers for a web address ("SID:TSID:ONID"), always the same ones. The network is one of those left
    for private use: no satellite channel gets this one's programmes."""
    h = hashlib.sha256(url.encode("utf-8", "replace")).digest()
    return "%X:%X:%X" % (1 + int.from_bytes(h[:2], "big") % 0xFFFE, 1 + int.from_bytes(h[2:4], "big") % 0xFFFE, 0xFF00 + h[4] % 0xFE)


# ---------------------------------------------------------------- which channel is which


def _id(text: str) -> str:
    return text.strip().partition("@")[0].casefold()  # "TF1.fr@SD": iptv-org's way to tell the versions of a channel


_QUALITY = re.compile(r"\([^)]*\)|\[[^\]]*\]|\b(u?hd|fhd|sd|4k|8k|hevc|h\.?26[45]|(480|576|720|1080|2160)[pi])\b", re.I)


def _name(text: str) -> str:
    """A channel's name without what differs from one list to another: "TF1 HD (1080p)" is "tf1"."""
    plain = unicodedata.normalize("NFKD", _QUALITY.sub(" ", text)).casefold()
    return "".join(c for c in plain if c.isalnum() or c == "+")  # +: "TF1 +1" is another one


class _Match(object):
    """{channel of the file: ours}: by the provider's id for it, else by its name."""

    def __init__(self, wanted: Iterable[Wanted]) -> None:
        self.ids: dict[str, list[Wanted]] = {}
        self.names: dict[str, list[Wanted]] = {}
        for w in wanted:
            if w.guide:
                self.ids.setdefault(_id(w.guide), []).append(w)
            if _name(w.name):
                self.names.setdefault(_name(w.name), []).append(w)
        self.listed: dict[str, list[str]] = {}  # {channel of the file: its names}
        self.found: dict[str, list[str]] | None = None

    def channel(self, key: str, names: list[str]) -> None:
        self.listed.setdefault(key, []).extend(names)
        self.found = None

    def refs(self, key: str) -> list[str]:
        if self.found is None:
            there = {_id(k) for k in self.listed}
            taken: set[str] = set()  # one channel of the file for each of ours: the first
            self.found = {}
            for k, names in self.listed.items():
                refs = [w.ref for w in self.ids.get(_id(k), ())]
                for name in {_name(n) for n in names}:
                    refs += [w.ref for w in self.names.get(name, ()) if not (w.guide and _id(w.guide) in there)]
                refs = [r for r in dict.fromkeys(refs) if r not in taken]
                taken.update(refs)
                if refs:
                    self.found[k] = refs
        if key not in self.listed:  # a file that doesn't list its channels
            self.channel(key, [])
            return self.refs(key)
        return self.found.get(key, [])


# ---------------------------------------------------------------- reading the file


def _time(text: str | None) -> int:
    """20261226203000 +0100; the minutes, seconds and zone may be missing. 0 if it can't be read."""
    m = re.match(r"^\s*(\d{8})(\d{2})?(\d{2})?(\d{2})?\s*([+-])?(\d{2})?:?(\d{2})?", text or "")
    if not m:
        return 0
    try:
        day = datetime.strptime(m.group(1), "%Y%m%d").replace(tzinfo=timezone.utc)
        day += timedelta(hours=int(m.group(2) or 0), minutes=int(m.group(3) or 0), seconds=int(m.group(4) or 0))
        zone = timedelta(hours=int(m.group(6) or 0), minutes=int(m.group(7) or 0))
        return int((day + zone if m.group(5) == "-" else day - zone).timestamp())
    except (ValueError, OverflowError):
        return 0


def plain(text: object, most: int) -> str:
    """On one line."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())[:most]


def _text(e: ET.Element, tag: str, most: int) -> str:
    return plain(e.findtext(tag), most)


def _elements(pieces: Iterator[bytes]) -> Iterator[ET.Element]:
    """The channels and programmes of an XMLTV file. One cut short gives what it had."""
    parser: Any = ET.XMLPullParser(events=("start", "end"))
    root: Any = None
    given = 0

    def all_then_the_end() -> Iterator[bytes | None]:
        for piece in pieces:
            for at in range(0, len(piece), PIECE):
                yield piece[at:at + PIECE]
        yield None
    try:
        for piece in all_then_the_end():
            if piece is not None:
                parser.feed(piece)
            else:  # the parser can keep the last part back until told that it is
                with suppress(ET.ParseError):
                    parser.close()
            for what, e in parser.read_events():
                if root is None:
                    root = e
                    if e.tag != "tv":
                        raise NoGuide
                elif what == "end" and e.tag in ("channel", "programme"):
                    given += 1
                    yield e
                    root.clear()  # else the whole file stays in memory
            time.sleep(BREATH)
    except ET.ParseError:
        if not given:
            raise NoGuide from None
    if root is None:
        raise NoGuide


def parse(pieces: Iterator[bytes], wanted: list[Wanted], now: float) -> dict[str, list[Event]]:
    """{our channel: its programmes}, from now on."""
    match = _Match(wanted)
    end = now + DAY * next((days for most, days in DAYS if len(wanted) <= most), 1)
    found: dict[str, list[Event]] = {}
    for e in _elements(pieces):
        if e.tag == "channel":
            match.channel(e.get("id") or "", [n.text or "" for n in e.findall("display-name")])
            continue
        refs = match.refs(e.get("channel") or "")
        begin, stop = (_time(e.get("start")), _time(e.get("stop"))) if refs else (0, 0)
        if not begin or begin > end or (stop or begin + DAY) <= now:
            continue
        event = (begin, max(0, stop - begin), _text(e, "title", TITLE), _text(e, "sub-title", TITLE), _text(e, "desc", TEXT), 0)
        for ref in refs:
            found.setdefault(ref, []).append(event)
    return {ref: events for ref, events in ((r, in_order(x, now)) for r, x in found.items()) if events}


def in_order(events: list[Event], now: float) -> list[Event]:
    """By time, one at a time; one without an end lasts until the next."""
    out: list[Event] = []
    events = sorted(events, key=lambda e: e[0])
    for i, e in enumerate(events):
        after = next((x[0] for x in events[i + 1:i + 4] if x[0] > e[0]), 0)
        seconds = e[1] or (after - e[0] if after else 0)
        if e[2] and 0 < seconds <= DAY and e[0] + seconds > now and (not out or e[0] >= out[-1][0] + out[-1][1]):
            out.append((e[0], seconds) + e[2:])
    return out


# ---------------------------------------------------------------- into Enigma2's guide


def store(found: dict[str, list[Event]], then: Callable[[int], None]) -> None:
    """Gives Enigma2 the programmes, then calls then(channels). On the main loop."""
    from enigma import eEPGCache
    rest = list(found.items())
    cache: Any = eEPGCache.getInstance()

    def some() -> None:
        try:
            for ref, events in rest[:AT_ONCE]:
                cache.importEvents(ref, events)
        except Exception as e:
            log("guide: not stored: %s" % e)
            return then(0)
        del rest[:AT_ONCE]
        if rest:
            Later(PAUSE, some)
        else:
            then(len(found))
    some()


def lost(refs: Iterable[str]) -> bool:
    """Whether Enigma2 has nothing on now for any of these channels: it keeps its guide in memory, and saves it only
    when it stops properly."""
    from enigma import eEPGCache
    query: list[Any] = ["RBDT"] + [(r, 0, -1) for r in refs]
    try:
        return len(query) > 1 and not any(row and row[0] and row[3] for row in eEPGCache.getInstance().lookupEvent(query) or [])
    except Exception as e:
        log("guide: %s" % e)
        return False
