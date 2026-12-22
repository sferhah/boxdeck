"""Export favourites lists as one M3U playlist (for IPTV apps) plus an XMLTV guide.

Both are built on each request from their address:
/tunersetup/playlist.m3u?bouquets=a.tv,b.tv&q=5 and /tunersetup/epg.xml?bouquets=a.tv,b.tv.
The setup page also saves the ticks on the receiver (SETTINGS), to show them again and as the
default for an address without bouquets or q (before any save: every TV list but "Last Scanned",
raw)."""
import enum
import json
import os
import re
import time
import unicodedata
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

from enigma import eEPGCache

from .core import get_controller, log

SETTINGS = "/etc/enigma2/tunersetup-export.json"
PICON_DIR = "/usr/share/enigma2/picon"
QUALITIES = ("raw", "hd", "sd", "low")


class Quality(enum.IntFlag):
    """Streams as bit flags, so one number in a URL names several: q=9 is raw + low."""
    RAW = 1
    HD = 2
    SD = 4
    LOW = 8


def qualities_from_flags(value):
    """'9' -> ['raw', 'low']; ValueError if it is not a number from 1 to 15."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("q must be a number: the sum of raw=1, hd=2, sd=4, low=8")
    if not 0 < n <= sum(Quality):
        raise ValueError("q must be from 1 to %d: the sum of raw=1, hd=2, sd=4, low=8" % sum(Quality))
    return [q.name.lower() for q in Quality if n & q]


GUIDE_DAYS = 7
NOT_BY_DEFAULT = ("userbouquet.LastScanned.tv",)  # what the last scan found, unsorted


def _clean_title(title, fallback):
    return title.replace("::", "").strip(" |:") or fallback


def _check_qualities(qualities):
    """The chosen qualities in QUALITIES order; ValueError if empty or unknown."""
    if not isinstance(qualities, list) or not all(isinstance(q, str) for q in qualities):
        raise ValueError("qualities must be a list of %s" % ", ".join(QUALITIES))
    unknown = [q for q in qualities if q not in QUALITIES]
    if unknown:
        raise ValueError("Unknown quality: %s (use %s)" % (", ".join(unknown), ", ".join(QUALITIES)))
    if not qualities:
        raise ValueError("Choose at least one stream quality")
    return [q for q in QUALITIES if q in qualities]


def get_settings():
    try:
        with open(SETTINGS) as f:
            s = json.load(f)
    except (IOError, OSError, ValueError):
        s = {}
    qualities = s.get("qualities")
    if not isinstance(qualities, list) and s.get("quality") in QUALITIES:
        qualities = [s["quality"]]  # saved before several qualities could be chosen
    try:
        s["qualities"] = _check_qualities(qualities)
    except ValueError:
        s["qualities"] = ["raw"]
    s.pop("quality", None)
    if not isinstance(s.get("bouquets"), list):
        s["bouquets"] = None  # never saved: every list
    return s


def save_settings(bouquets, qualities):
    ctl = get_controller()
    known = set(ctl._bouquet_files())
    if not isinstance(bouquets, list) or not all(isinstance(b, str) for b in bouquets):
        raise ValueError("bouquets must be a list of favourites list files")
    unknown = [b for b in bouquets if b not in known]
    if unknown:
        raise ValueError("Unknown favourites list: %s" % ", ".join(unknown))
    s = {"bouquets": bouquets, "qualities": _check_qualities(qualities)}
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.rename(tmp, SETTINGS)
    return s


def bouquet_file(name):
    """List file from its name in an address, which may leave out the fixed "userbouquet." and
    ".tv" to keep the address short: "novaler4k_nilsat7.0-02" -> "userbouquet.novaler4k_nilsat7.0-02.tv".
    Only that fixed text is added back and the result is matched exactly, so two lists with
    similar names can never be confused. A full file name is taken as is."""
    if name.startswith("userbouquet.") and name.endswith(".tv"):
        return name
    return "userbouquet.%s.tv" % name


def _selection(bouquets=None):
    """[(group title, [(ref, name)])] for the chosen lists, in the order of the box.
    bouquets: file names, or short names (bouquet_file); None: the saved lists. A list that no
    longer exists is skipped, so an app's address keeps working after a list is deleted."""
    ctl = get_controller()
    if bouquets is None:
        bouquets = get_settings()["bouquets"]
    files = [f for f in ctl._bouquet_files() if f.endswith(".tv")]
    wanted = set(bouquet_file(b) for b in bouquets) if bouquets is not None else set(f for f in files if f not in NOT_BY_DEFAULT)
    files = [f for f in files if f in wanted]
    services = ctl._load_services()
    out = []
    for name in files:
        title, _, entries = ctl._parse_bouquet(name)
        chans = []
        for _, ref, desc in entries:
            kind, key = ctl._classify(ref)
            if kind == "dvb" and key in services:
                chans.append((ref, services[key] or desc or ref))
        if chans:
            out.append((_clean_title(title, name), chans))
    return out


def _channel_id(ref):
    return "_".join(ref.split(":")[:10])


# ---------------------------------------------------------------- logos

_picons = {"mtime": None, "files": set()}


def _picon_files():
    try:
        m = os.stat(PICON_DIR).st_mtime
    except OSError:
        return set()
    if _picons["mtime"] != m:
        _picons["files"] = set(f for f in os.listdir(PICON_DIR) if f.endswith(".png"))
        _picons["mtime"] = m
    return _picons["files"]


def _snp(name):
    """Picon file name from the channel name, the way Enigma2 builds it."""
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    n = n.replace("&", "and").replace("+", "plus").replace("*", "star").lower()
    return re.sub(r"[^a-z0-9]", "", n)


def _picon(ref, name, files):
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


# ---------------------------------------------------------------- playlist


def stream_url(base, ref, quality):
    """Through the plugin, not straight to port 8001: the stream server only serves a channel the
    tuner can reach right now, so the receiver has to switch to it first."""
    return "%s/tunersetup/stream?ref=%s&q=%s" % (base, quote(ref, safe=":"), quality)

def guide_url(base, bouquets=None):
    url = base + "/tunersetup/epg.xml"
    return url + "?bouquets=" + quote(",".join(bouquets), safe=",") if bouquets else url


def playlist(host, base, bouquets=None, qualities=None):
    """M3U text. host: the receiver's address as the client sees it; base: http://host[:port].
    Each chosen list appears once per chosen quality, as a group named "<quality> - <list>"
    (all lists in raw first, then hd, sd, low); the same channel keeps one tvg-id in every group.
    qualities: names from QUALITIES (qualities_from_flags gives them); None: the saved ones."""
    qualities = _check_qualities(qualities) if qualities else get_settings()["qualities"]
    files = _picon_files()
    guide = guide_url(base, bouquets)  # the guide for the same lists
    lines = ['#EXTM3U url-tvg="%s" x-tvg-url="%s"' % (guide, guide)]
    count = 0
    selection = _selection(bouquets)
    for quality in qualities:
        for group, chans in selection:
            group = ("%s - %s" % (quality, group)).replace('"', "'")
            for ref, name in chans:
                name = name.replace(",", " ").strip()
                attrs = 'tvg-id="%s" tvg-name="%s"' % (_channel_id(ref), name.replace('"', "'"))
                logo = _picon(ref, name, files)
                if logo:
                    attrs += ' tvg-logo="%s/picon/%s"' % (base, logo)
                lines.append('#EXTINF:-1 %s group-title="%s",%s' % (attrs, group, name))
                lines.append(stream_url(base, ref, quality))
                count += 1
    return "\n".join(lines) + "\n", count


# ---------------------------------------------------------------- guide

_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _text(s):
    return escape(_BAD_XML.sub("", s or "").strip())


def _xmltime(t):
    return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(t))


def xmltv(base, bouquets=None):
    files = _picon_files()
    seen = {}
    for _, chans in _selection(bouquets):
        for ref, name in chans:
            seen.setdefault(ref, name)
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="TunerSetup">']
    for ref, name in seen.items():
        logo = _picon(ref, name, files)
        out.append('<channel id="%s"><display-name>%s</display-name>%s</channel>' % (
            _channel_id(ref), _text(name), '<icon src=%s/>' % quoteattr("%s/picon/%s" % (base, logo)) if logo else ""))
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
            desc = (short or "").strip()
            ext = (ext or "").strip()
            if ext and ext != desc:
                desc = (desc + "\n" + ext).strip() if desc and not ext.startswith(desc) else ext
            out.append('<programme start="%s" stop="%s" channel="%s"><title>%s</title>%s</programme>' % (
                _xmltime(begin), _xmltime(begin + duration), _channel_id(ref), _text(title),
                "<desc>%s</desc>" % _text(desc) if desc else ""))
            programmes += 1
            covered.add(ref)
    # Some channels (CNEWS, for one) only carry now/next, which the range query above doesn't return.
    from .watch import _epg_lookup
    missing = [r for r in refs if r not in covered]
    for which in (0, 1):
        for ref, (begin, duration, title) in _epg_lookup(missing, which).items():
            if begin and duration:
                out.append('<programme start="%s" stop="%s" channel="%s"><title>%s</title></programme>' % (
                    _xmltime(begin), _xmltime(begin + duration), _channel_id(ref), _text(title)))
                programmes += 1
    out.append("</tv>")
    log("export: guide with %d channels, %d programmes" % (len(seen), programmes))
    return "\n".join(out) + "\n"


def summary(base):
    """What the setup page needs to build the addresses: the lists, the saved ticks, the qualities
    with their flags, and the two base URLs."""
    from . import watch
    s = get_settings()
    lists = watch.bouquets()["bouquets"]
    chosen = s["bouquets"] if s["bouquets"] is not None else [b["file"] for b in lists if b["file"] not in NOT_BY_DEFAULT]
    return {"bouquets": lists, "selected": chosen, "selected_qualities": s["qualities"],
            "qualities": list(QUALITIES), "quality_flags": {q.name.lower(): int(q) for q in Quality},
            "playlist_url": base + "/tunersetup/playlist.m3u", "guide_url": base + "/tunersetup/epg.xml"}
