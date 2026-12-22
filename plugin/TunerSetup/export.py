"""Export favourites lists as one M3U playlist (for IPTV apps) plus an XMLTV guide.

Both are built on each request: /tunersetup/playlist.m3u?q=5 and /tunersetup/epg.xml.
The lists are the ones ticked on the setup page and saved on the receiver (SETTINGS; before any
save: every TV list but "Last Scanned"). The streams are not saved: they are in the playlist address
as bit flags (q); without q, raw. ?bouquets=a.tv,b.tv overrides the saved lists."""
import enum
import json
import os
import re
import time
import unicodedata
from collections.abc import Iterable
from typing import TypedDict
from urllib.parse import quote
import xml.etree.ElementTree as ET

from enigma import eEPGCache

from .core import Json, controller, fix_mojibake, log

SETTINGS = "/etc/enigma2/tunersetup-export.json"
PICON_DIR = "/usr/share/enigma2/picon"
QUALITIES = ("raw", "hd", "sd", "low")

Channel = tuple[str, str]  # (service reference, name)
Group = tuple[str, list[Channel]]  # (favourites list title, its channels)
Attrs = Iterable[tuple[str, str | None]]  # M3U attributes, in order; None: left out


class Settings(TypedDict):
    bouquets: list[str] | None  # list files; None: never saved (every list but NOT_BY_DEFAULT)


class Quality(enum.IntFlag):
    """Streams as bit flags, so one number in a URL names several: q=9 is raw + low."""
    RAW = 1
    HD = 2
    SD = 4
    LOW = 8


def qualities_from_flags(value: str | int) -> list[str]:
    """'9' -> ['raw', 'low']; ValueError if it is not a number from 1 to 15."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("q must be a number: the sum of raw=1, hd=2, sd=4, low=8")
    if not 0 < n <= sum(Quality):
        raise ValueError("q must be from 1 to %d: the sum of raw=1, hd=2, sd=4, low=8" % sum(Quality))
    return [name for name in QUALITIES if n & Quality[name.upper()]]


GUIDE_DAYS = 7
NOT_BY_DEFAULT = ("userbouquet.LastScanned.tv",)  # what the last scan found, unsorted


def _clean_title(title: str, fallback: str) -> str:
    return title.replace("::", "").strip(" |:") or fallback


def _check_qualities(qualities: object) -> list[str]:
    """The chosen qualities in QUALITIES order; ValueError if empty or unknown."""
    if not isinstance(qualities, list) or not all(isinstance(q, str) for q in qualities):
        raise ValueError("qualities must be a list of %s" % ", ".join(QUALITIES))
    unknown = [q for q in qualities if q not in QUALITIES]
    if unknown:
        raise ValueError("Unknown quality: %s (use %s)" % (", ".join(unknown), ", ".join(QUALITIES)))
    if not qualities:
        raise ValueError("Choose at least one stream quality")
    return [q for q in QUALITIES if q in qualities]


def get_settings() -> Settings:
    """The saved settings. A file that is missing or broken counts as never saved. Older files
    also hold a quality or qualities: no longer used, they're dropped at the next save."""
    try:
        with open(SETTINGS) as f:
            s = json.load(f)
    except (IOError, OSError, ValueError):
        s = {}
    bouquets = s.get("bouquets") if isinstance(s, dict) else None
    if not isinstance(bouquets, list) or not all(isinstance(b, str) for b in bouquets):
        bouquets = None
    return {"bouquets": bouquets}


def save_settings(bouquets: object) -> Settings:
    """bouquets: as the page sends it (any JSON value); ValueError unless it is a non-empty list
    of the receiver's list files."""
    known = set(controller()._bouquet_files())
    if not isinstance(bouquets, list) or not all(isinstance(b, str) for b in bouquets):
        raise ValueError("bouquets must be a list of favourites list files")
    if not bouquets:
        raise ValueError("Choose at least one favourites list")
    unknown = [b for b in bouquets if b not in known]
    if unknown:
        raise ValueError("Unknown favourites list: %s" % ", ".join(unknown))
    s: Settings = {"bouquets": bouquets}
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.rename(tmp, SETTINGS)
    return s


def _selection(bouquets: list[str] | None = None) -> list[Group]:
    """The chosen lists with their channels, in the order of the box.
    bouquets: list file names; None: the saved lists. A list that no longer exists is skipped."""
    ctl = controller()
    if bouquets is None:
        bouquets = get_settings()["bouquets"]
    files = [f for f in ctl._bouquet_files() if f.endswith(".tv")]
    wanted = set(bouquets) if bouquets is not None else set(f for f in files if f not in NOT_BY_DEFAULT)
    files = [f for f in files if f in wanted]
    services = ctl._load_services()
    out = []
    for name in files:
        title, _, entries = ctl._parse_bouquet(name)
        chans = []
        for _, ref, desc in entries:
            _, key = ctl._classify(ref)
            if key is not None and key in services:
                chans.append((ref, services[key] or desc or ref))
        if chans:
            out.append((_clean_title(title, name), chans))
    return out


def _channel_id(ref: str) -> str:
    return "_".join(ref.split(":")[:10])


# ---------------------------------------------------------------- logos


class _PiconCache(object):
    """The logo file names, read again when the folder changes."""
    mtime: float | None = None
    files: set[str] = set()


def _picon_files() -> set[str]:
    try:
        m = os.stat(PICON_DIR).st_mtime
    except OSError:
        return set()
    if _PiconCache.mtime != m:
        _PiconCache.files = set(f for f in os.listdir(PICON_DIR) if f.endswith(".png"))
        _PiconCache.mtime = m
    return _PiconCache.files


def _snp(name: str) -> str:
    """Picon file name from the channel name, the way Enigma2 builds it."""
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    n = n.replace("&", "and").replace("+", "plus").replace("*", "star").lower()
    return re.sub(r"[^a-z0-9]", "", n)


def _picon(ref: str, name: str, files: set[str]) -> str | None:
    parts = ref.split(":")[:10]
    candidates = ["_".join(parts).upper()]
    if len(parts) > 2:
        p = list(parts); p[2] = "1"  # logos are usually named with service type 1
        candidates.append("_".join(p).upper())
    snp = _snp(name)
    candidates += [snp, re.sub(r"(fhd|uhd|hd|sd|4k)$", "", snp)]
    for c in candidates:
        if c and c + ".png" in files:
            return c + ".png"
    return None


# ---------------------------------------------------------------- M3U writer
#
# Extended M3U as IPTV players read it: a "#EXTM3U" header line, then two lines per entry:
#   #EXTINF:-1 key="value" key="value",Title
#   http://stream-address
# It is a convention, not a standard: there is no way to escape anything. So every value is made
# safe instead: no line break (it would end the entry early and shift every following line), no
# control character, no double quote inside an attribute (it would end the value), no comma in a
# title (some players take the title from the last comma).

_M3U_BREAKS = re.compile("[\t\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]+")  # line/paragraph breaks, tabs
_M3U_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f]")  # what is left, e.g. DVB emphasis marks 0x86/0x87


def m3u_text(s: str | None) -> str:
    """Any text made fit for an M3U line: encoding repaired, breaks turned into spaces, control
    characters removed, runs of spaces collapsed."""
    s = _M3U_BREAKS.sub(" ", fix_mojibake(s or ""))
    return " ".join(_M3U_CONTROL.sub("", s).split())


def m3u_attr(s: str | None) -> str:
    return m3u_text(s).replace('"', "'")


def m3u_title(s: str | None) -> str:
    return " ".join(m3u_text(s).replace(",", " ").split())


class M3UWriter(object):
    """Builds an extended M3U playlist; every value goes through the functions above.

        m3u = M3UWriter([("url-tvg", guide)])
        m3u.add("FRANCE 2", "http://...", [("tvg-id", "..."), ("group-title", "raw - TNT")])
        text = m3u.text()
    """

    def __init__(self, header_attrs: Attrs = ()) -> None:
        self._lines = ["#EXTM3U" + self._attrs(header_attrs)]
        self.count = 0

    @staticmethod
    def _attrs(attrs: Attrs) -> str:
        out = ""
        for key, value in attrs:
            if not re.match(r"^[a-z][a-z0-9-]*$", key):
                raise ValueError("Bad M3U attribute name: %r" % key)
            if value is not None:
                out += ' %s="%s"' % (key, m3u_attr(value))
        return out

    def add(self, title: str, url: str, attrs: Attrs = ()) -> None:
        if not url or re.search(r"\s", url):
            raise ValueError("Bad stream address for %r: %r" % (title, url))
        self._lines.append("#EXTINF:-1%s,%s" % (self._attrs(attrs), m3u_title(title)))
        self._lines.append(url)
        self.count += 1

    def text(self) -> str:
        return "\n".join(self._lines) + "\n"


# ---------------------------------------------------------------- playlist


def stream_url(base: str, ref: str, quality: str) -> str:
    """Through the plugin, not straight to port 8001: the stream server only serves a channel the
    tuner can reach right now, so the receiver has to switch to it first."""
    return "%s/tunersetup/stream?ref=%s&q=%s" % (base, quote(ref, safe=":"), quality)


def guide_url(base: str, bouquets: list[str] | None = None) -> str:
    url = base + "/tunersetup/epg.xml"
    return url + "?bouquets=" + quote(",".join(bouquets), safe=",") if bouquets else url


def playlist(host: str, base: str, bouquets: list[str] | None = None,
             qualities: list[str] | None = None) -> tuple[str, int]:
    """M3U text. host: the receiver's address as the client sees it; base: http://host[:port].
    Each chosen list appears once per chosen quality, as a group named "<quality> - <list>"
    (all lists in raw first, then hd, sd, low); the same channel keeps one tvg-id in every group.
    qualities: names from QUALITIES (qualities_from_flags gives them); None (no q): raw."""
    qualities = _check_qualities(qualities) if qualities else ["raw"]
    files = _picon_files()
    guide = guide_url(base, bouquets)  # the guide for the same lists
    m3u = M3UWriter([("url-tvg", guide), ("x-tvg-url", guide)])
    selection = _selection(bouquets)
    for quality in qualities:
        for group, chans in selection:
            for ref, name in chans:
                name = m3u_text(name)
                logo = _picon(ref, name, files)
                m3u.add(name, stream_url(base, ref, quality), [
                    ("tvg-id", _channel_id(ref)), ("tvg-name", name),
                    ("tvg-logo", "%s/picon/%s" % (base, logo) if logo else None),
                    ("group-title", "%s - %s" % (quality, m3u_text(group)))])
    return m3u.text(), m3u.count


# ---------------------------------------------------------------- guide

_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _text(s: str | None) -> str:
    """Text as it goes into the guide: encoding repaired first (see fix_mojibake), then the
    characters XML 1.0 doesn't allow removed. ElementTree escapes the rest (& < > quotes)."""
    return _BAD_XML.sub("", fix_mojibake(s or "")).strip()


def _xmltime(t: float) -> str:
    return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(t))


def _add(parent: ET.Element, tag: str, attrs: dict[str, str] | None = None, text: str | None = None) -> ET.Element:
    e = ET.SubElement(parent, tag, attrs or {})
    if text is not None:
        e.text = text
    return e


def _programme(tv: ET.Element, ref: str, begin: int, duration: int, title: str, desc: str = "") -> None:
    p = _add(tv, "programme", {"start": _xmltime(begin), "stop": _xmltime(begin + duration), "channel": _channel_id(ref)})
    _add(p, "title", text=_text(title))
    desc = _text(desc)
    if desc:
        _add(p, "desc", text=desc)


def xmltv(base: str, bouquets: list[str] | None = None) -> str:
    """The XMLTV guide, built with ElementTree (which escapes all text and attributes)."""
    files = _picon_files()
    seen: dict[str, str] = {}  # {ref: name}, each channel once
    for _, chans in _selection(bouquets):
        for ref, name in chans:
            seen.setdefault(ref, name)
    tv = ET.Element("tv", {"generator-info-name": "TunerSetup"})
    for ref, name in seen.items():
        ch = _add(tv, "channel", {"id": _channel_id(ref)})
        _add(ch, "display-name", text=_text(name))
        logo = _picon(ref, name, files)
        if logo:
            _add(ch, "icon", {"src": "%s/picon/%s" % (base, logo)})
    now = time.time()
    until = now + GUIDE_DAYS * 86400
    epg = eEPGCache.getInstance()
    programmes = 0
    refs = list(seen)
    covered = set()
    for i in range(0, len(refs), 50):
        try:
            rows = epg.lookupEvent(["RBDTSE"] + [(r, 0, -1, -1) for r in refs[i:i + 50]]) or []
        except Exception as e:
            log("export EPG lookup: %s" % e)
            continue
        for row in rows:
            ref, begin, duration, title, short, ext = (list(row) + [None] * 6)[:6]
            if not ref or not begin or not duration or not title or begin > until:
                continue
            desc = fix_mojibake(short or "").strip()  # each part on its own, before they're combined
            ext = fix_mojibake(ext or "").strip()
            if ext and ext != desc:
                desc = (desc + "\n" + ext).strip() if desc and not ext.startswith(desc) else ext
            _programme(tv, ref, begin, duration, title, desc)
            programmes += 1
            covered.add(ref)
    # Some channels (CNEWS, for one) only carry now/next, which the range query above doesn't return.
    from .watch import _epg_lookup
    missing = [r for r in refs if r not in covered]
    for which in (0, 1):
        for ref, (begin, duration, title) in _epg_lookup(missing, which).items():
            if begin and duration:
                _programme(tv, ref, begin, duration, title)
                programmes += 1
    for child in tv:
        child.tail = "\n"  # one channel or programme per line, as before
    tv.text = "\n"
    log("export: guide with %d channels, %d programmes" % (len(seen), programmes))
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(tv, encoding="unicode") + "\n"


def summary(base: str) -> Json:
    """What the setup page needs to build the addresses: the lists, the saved ones, the qualities
    with their flags, and the two base URLs."""
    from . import watch
    s = get_settings()
    lists = watch.bouquets()["bouquets"]
    chosen = s["bouquets"] if s["bouquets"] is not None else [b["file"] for b in lists if b["file"] not in NOT_BY_DEFAULT]
    return {"bouquets": lists, "selected": chosen,
            "qualities": list(QUALITIES), "quality_flags": {name: int(Quality[name.upper()]) for name in QUALITIES},
            "playlist_url": base + "/tunersetup/playlist.m3u", "guide_url": base + "/tunersetup/epg.xml"}
