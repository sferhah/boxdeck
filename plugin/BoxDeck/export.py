"""The building blocks of the IPTV export (xtream.py): the favourites lists with their channels,
the channels' logos, a safe M3U writer, and the XMLTV guide."""
from __future__ import annotations
import os
import re
import time
import unicodedata
from collections.abc import Container, Iterable
from typing import Optional
import xml.etree.ElementTree as ET

from enigma import eEPGCache

from . import iptv
from .core import controller, fix_mojibake, log

PICON_DIR = "/usr/share/enigma2/picon"
QUALITIES = ("raw", "fhd", "hd", "sd", "low")

Channel = tuple[str, str]  # (service reference, or "iptv:<id>" (iptv.py), and name)
Group = tuple[str, str, list[Channel]]  # (favourites list file, its title, its channels)
Attrs = Iterable[tuple[str, Optional[str]]]  # M3U attributes, in order; None: left out


GUIDE_DAYS = 7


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


def _selection(bouquets: list[str]) -> list[Group]:
    """These lists (file names) with their channels, in the order of the box. A list that no
    longer exists, or has no channel in the channel list, is skipped."""
    ctl = controller()
    wanted = set(bouquets)
    files = [f for f in ctl._bouquet_files() if f.endswith(".tv") and f in wanted]
    services = ctl._load_services()
    out = []
    for name in files:
        title, _, entries = ctl._parse_bouquet(name)
        chans = []
        for _, ref, desc in entries:
            kind, key = ctl._classify(ref)
            if key is not None and key in services:
                ref, own = ctl.own_name(ref, desc)
                chans.append((ref, own or services[key] or desc or ref))
            elif kind == "iptv" and iptv.id_of(ref):
                chans.append((iptv.PREFIX + iptv.id_of(ref), iptv.name_of(ref, desc)))
        if chans:
            out.append((name, _clean_title(title, name), chans))
    return out


def _channel_id(ref: str) -> str:
    return "_".join(ref.split(":")[:10])


# ---------------------------------------------------------------- logos


class _PiconCache(object):
    """The logo files and their folders, read again when a folder changes, comes or goes."""
    seen: list[tuple[str, float]] | None = None
    files: dict[str, str] = {}


def _picon_dirs() -> list[str]:
    """The folders Enigma2 takes channel logos from, the first one first: the one chosen in its settings (openATV), its own, then
    those it found on USB sticks and disks. Only folders named "picon": skins add others, with satellites' or providers' logos.
    Network drives only if chosen: one that doesn't answer would hold the TV's interface."""
    found: list[str] = []
    chosen: str | None = None
    try:
        from Components.Renderer import Picon
        found = list(getattr(Picon, "searchPaths", None) or getattr(getattr(Picon, "piconLocator", None), "searchPaths", None) or [])
        if hasattr(Picon, "getPiconPath"):
            chosen = Picon.getPiconPath("channelselection")
    except ImportError:
        pass
    except Exception as e:  # an image that does it another way
        log("logos: %r" % e)
    near = [p for p in found if os.path.basename(os.path.normpath(p)) == "picon" and not p.startswith(("/media/net", "/media/autofs"))]
    return list(dict.fromkeys(os.path.normpath(p) for p in ([chosen] if chosen else []) + [PICON_DIR] + near))


def _picon_files() -> dict[str, str]:
    """{file name: its folder}; of a name in several, the first."""
    seen = []
    for folder in _picon_dirs():
        try:
            seen.append((folder, os.stat(folder).st_mtime))
        except OSError:
            pass  # not there, or its disk was taken out
    if _PiconCache.seen != seen:
        files: dict[str, str] = {}
        for folder, _ in reversed(seen):
            try:
                files.update((f, folder) for f in os.listdir(folder) if f.endswith(".png"))
            except OSError:
                pass
        _PiconCache.seen, _PiconCache.files = seen, files
    return _PiconCache.files


def _snp(name: str) -> str:
    """Picon file name from the channel name, the way Enigma2 builds it."""
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    n = n.replace("&", "and").replace("+", "plus").replace("*", "star").lower()
    return re.sub(r"[^a-z0-9]", "", n)


def _picon(ref: str, name: str, files: Container[str]) -> str | None:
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


def xmltv(base: str, bouquets: list[str]) -> str:
    """The XMLTV guide for these lists, built with ElementTree (which escapes all text and attributes)."""
    files = _picon_files()
    seen: dict[str, str] = {}  # {ref: name}, each channel once
    for _, _, chans in _selection(bouquets):
        for ref, name in chans:
            seen.setdefault(ref, name)
    tv = ET.Element("tv", {"generator-info-name": "BoxDeck"})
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
    known: dict[str, list[str]] = {}  # {what the EPG calls a channel: ours}: IPTV entries can share one
    for r, k in iptv.epg_refs(refs).items():
        known.setdefault(k, []).append(r)
    names = list(known)
    for i in range(0, len(names), 50):
        try:
            rows = epg.lookupEvent(["RBDTSE"] + [(r, 0, -1, -1) for r in names[i:i + 50]]) or []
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
            for r in known.get(ref, []):
                _programme(tv, r, begin, duration, title, desc)
                programmes += 1
                covered.add(r)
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
