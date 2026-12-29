"""What the receiver is using now: processor, memory, disk, temperature, network, and the streams BoxDeck is sending.

Read only when the Receiver usage screen asks, and nothing is kept: the processor's and the network's figures are counters
that only go up, and the page works out the use from two readings. What a receiver doesn't tell is None or left out.
Not shown, because this can't be told (tried on 2026-12-29 on a HiSilicon receiver): the graphics chip's use (its driver
always says 0) and whether a video converter is taken (its files say the same with and without a stream)."""
from __future__ import annotations
import os
import re
import time
from typing import Any

from .core import Json, controller, fix_mojibake, log, tuner_letter

STAT, MEMINFO, NETWORK, MOUNTS = "/proc/stat", "/proc/meminfo", "/proc/net/dev", "/proc/mounts"
# The first that answers. The last is in thousandths of a degree
TEMPERATURES = ("/proc/stb/fp/temp_sensor_avs", "/proc/stb/fp/temp_sensor", "/proc/stb/sensors/temp0/value",
                "/sys/class/thermal/thermal_zone0/temp")
OPEN_FILES = "/proc/self/fd"
DISK_FOLDERS = ("/media/", "/mnt/")
NOT_CARDS = re.compile(r"^(lo|tun|tap|wg|ppp|br|veth|docker|sit|ip6|dummy|bond)")  # their traffic goes through a card as well


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def processor() -> list[list[int]]:
    """[busy, total] of the whole, then of each core, since the start. Waiting for the disk isn't busy."""
    out = []
    for line in _read(STAT).splitlines():
        f = line.split()
        if f and re.match(r"^cpu\d*$", f[0]):
            v = [int(x) for x in f[1:9]]  # after these, guests' time: already in the first ones
            out.append([sum(v) - sum(v[3:5]), sum(v)])
    return out


def memory() -> Json | None:
    """In bytes. available: what programs can still get, the files kept in memory included."""
    kb = {m[0]: int(m[1]) for m in re.findall(r"^(\w+):\s+(\d+)", _read(MEMINFO), re.M)}
    if not kb.get("MemTotal"):
        return None
    available = kb.get("MemAvailable", sum(v for k, v in kb.items() if re.match("^(MemFree|Buffers|Cached)$", k)))  # kernels before 3.14
    return {"total": kb["MemTotal"] * 1024, "available": available * 1024}


def disks() -> list[Json]:
    """The receiver's own, then the disks plugged in; never a network folder, which can hang."""
    places, seen = ["/"], set()
    for line in _read(MOUNTS).splitlines():
        device, path = (line.split() + ["", ""])[:2]
        path = re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), path)
        if device.startswith("/dev/") and path.startswith(DISK_FOLDERS) and device not in seen:
            seen.add(device)
            places.append(path)
    out = []
    for path in places:
        try:
            s = os.statvfs(path)
        except OSError:
            continue
        if s.f_blocks:
            out.append({"path": path, "used": (s.f_blocks - s.f_bfree) * s.f_frsize, "free": s.f_bavail * s.f_frsize})
    return out


def temperature() -> int | None:
    for path in TEMPERATURES:
        found = re.match(r"\s*(\d+)", _read(path))
        value = int(found[1]) if found else 0
        value = value // 1000 if value >= 1000 else value
        if 0 < value < 150:
            return value
    return None


def network() -> Json | None:
    """Bytes through the network cards since the start."""
    received = sent = 0
    found = False
    for line in _read(NETWORK).splitlines():
        name, colon, rest = line.partition(":")
        f = rest.split()
        if colon and len(f) >= 9 and not NOT_CARDS.match(name.strip()):
            found, received, sent = True, received + int(f[0]), sent + int(f[8])
    return {"received": received, "sent": sent} if found else None


_listed: dict[str, str | None] = {}  # {service reference: its name}, for the channels Enigma2 finds no name for


def _listed_name(ref: str) -> str | None:
    """As the Watch page names it. Enigma2 finds nothing when a favourites list gives a channel another type than the channel
    list does (HD for SD, say), or when it is broadcast without a name. Looked up once: it reads the files."""
    if ref not in _listed:
        if len(_listed) > 200:
            _listed.clear()
        ctl = controller()
        key = ctl._classify(ref)[1]
        name = ctl._load_services().get(key) if key is not None else None
        for file in [] if name else ctl._bouquet_files():
            name = name or next((desc for _, r, desc in ctl._parse_bouquet(file)[2] if r == ref and desc), None)
        _listed[ref] = fix_mojibake(name).strip() or None if name else None
    return _listed[ref]


def channel_name(ref: str) -> str | None:
    """Enigma2's own name for it, which costs nothing to ask; else the lists'. Never an address."""
    from enigma import eServiceCenter, eServiceReference
    from . import iptv
    kind, _ = controller()._classify(ref)
    if kind == "iptv":
        return iptv.name_of(ref, "") if "%3a//" in ref.lower() else None  # else a file of the receiver's
    if kind != "dvb":
        return None
    try:
        service = eServiceReference(ref)
        info = eServiceCenter.getInstance().info(service)
        name = info.getName(service) if info else ""
        return fix_mojibake(re.sub("[\x86\x87]|\xc2[\x86\x87]", "", name)).strip() or _listed_name(ref)
    except Exception as e:
        log("usage: no name for a channel: %r" % e)
        return None


def _on_tv() -> tuple[str | None, str | None]:
    """What the TV is on: its service reference, and its tuner's letter (None for IPTV)."""
    try:
        nav = controller().session.nav
        ref = nav.getCurrentlyPlayingServiceOrGroup()
        if ref is None:
            return None, None
        service = nav.getCurrentService()
        info = service and service.frontendInfo()
        number = info.getFrontendData().get("tuner_number") if info else None
        return str(ref.toString()), tuner_letter(number) if isinstance(number, int) and number >= 0 else None
    except Exception as e:
        log("usage: can't tell what the TV shows: %r" % e)
        return None, None


def television() -> Json:
    from .signallog import in_standby
    ref, tuner = _on_tv()
    return {"standby": in_standby(), "channel": channel_name(ref) if ref else None, "tuner": tuner}


def open_tuners() -> set[str]:
    """The letters of the tuners in use: Enigma2, in whose process this runs, keeps them open. Empty if one can't be named."""
    from Components.NimManager import nimmanager
    letters: dict[int, str] = {}
    for s in nimmanager.nim_slots:
        number = getattr(s, "frontend_id", None)
        letters[int(s.slot if number is None else number)] = tuner_letter(s.slot)
    out = set()
    try:
        for name in os.listdir(OPEN_FILES):
            try:
                path = os.readlink(os.path.join(OPEN_FILES, name))
            except OSError:  # closed meanwhile
                continue
            found = re.match(r"^/dev/dvb/adapter(\d+)/frontend(\d+)$", path)
            if found:
                if found[1] != "0" or int(found[2]) not in letters:
                    return set()
                out.add(letters[int(found[2])])
    except OSError:
        pass
    return out


def tuners_of(refs: list[str]) -> dict[str, str]:
    """{service reference: its tuner's letter} for satellite streams. Enigma2 doesn't say it (its stream server's details are
    empty, 2026-12-29), but channels of one frequency always share a tuner: the TV's, or the only other one in use. Left out
    when it isn't certain."""
    def frequency(ref: str) -> str:
        return ":".join(ref.split(":")[4:7]).upper()
    tv, tuner = _on_tv()
    out = {r: tuner for r in refs if tv and tuner and frequency(r) == frequency(tv)}
    others = [r for r in refs if r not in out]
    if len({frequency(r) for r in others}) == 1:
        left = open_tuners() - {tuner}
        if len(left) == 1:
            out.update(dict.fromkeys(others, left.pop()))
    return out


def streams() -> list[Json]:
    """Those BoxDeck is sending. sent: bytes so far; converted: what the receiver was asked to make of the channel, or None."""
    from . import iptv, viewers, watch
    out: list[Json] = []
    tuners = tuners_of([r.ref for r in watch._open if r.flowing])
    for r in sorted(watch._open, key=lambda r: r.began):
        preset = watch.QUALITIES.get(r.quality)
        out.append({"id": "tv%x" % id(r), "kind": "satellite", "name": channel_name(r.ref), "quality": r.quality,
                    "converted": {k: v for k, v in preset.items() if k != "label"} if preset else None,
                    "who": viewers.who(r.request), "tuner": tuners.get(r.ref), "seconds": int(time.time() - r.began), "sent": r.sent})
    return out + iptv.watched()


def summary() -> Json:
    return {"time": time.monotonic(), "processor": processor(), "memory": memory(), "disks": disks(), "temperature": temperature(),
            "network": network(), "television": television(), "streams": streams()}
