"""What the receiver did to show a channel, step by step, for the Watch page's log: on a receiver nobody here has, the
browser's half of the story doesn't say why there is no picture. Kept in memory only. No addresses, names or logins."""
from __future__ import annotations
import os
import time
import traceback
from collections import deque
from typing import Any

from . import core, slots
from .core import VERSION, Json, box_name, controller, log

_steps: deque[str] = deque(maxlen=150)
# What receivers that can transcode have: all of a line. As openATV looks for them (eEncoder in its encoder.cpp)
ENCODERS = [("/dev/encoder0",), ("/dev/bcm_enc0",), ("/proc/stb/encoder/0",),
            ("/dev/venc0", "/dev/aenc0"),  # Dreambox
            ("/usr/bin/gtx-transcode", "/dev/amvenc_avc"),  # GTMedia
            ("/dev/amvenc_avc", "/dev/videograbber")]  # Dreambox with an Amlogic chip
H6_PROGRAM, H6_NAMES, H6_NAME = "/usr/bin/h6-transcode", "/sys/class/video4linux/video%d/name", "cedrus-enc"  # Allwinner H6
SIZES = "/proc/stb/encoder/0/display_format_choices"  # what the driver can convert to: "480p 576p 720p". Broadcom only
SYNC, PACKET = 0x47, 188
# MPEG-TS stream types (ISO 13818-1 and its amendments), as a programme map lists them
KINDS = {1: "MPEG-1 video", 2: "MPEG-2 video", 0x1B: "H.264 video", 0x24: "H.265 video", 3: "MP2 audio", 4: "MP2 audio",
         0x0F: "AAC audio", 0x11: "AAC audio (LATM)", 0x81: "AC-3 audio"}
PRIVATE = {0x6A: "AC-3 audio", 0x7A: "E-AC-3 audio", 0x59: "subtitles", 0x56: "teletext"}  # type 6, by its descriptor


def step(msg: str) -> None:
    now = time.time()
    _steps.append("%s.%d  %s" % (time.strftime("%H:%M:%S", time.localtime(now)), int(now * 10) % 10, msg))
    log("watch: " + msg)


def why(e: BaseException) -> str:
    """An error and the last places it went through: it can come from the image, or from a plugin that hooks into it."""
    places = traceback.extract_tb(e.__traceback__)[-4:]
    return "%r at %s" % (e, " < ".join("%s:%s (%s)" % (os.path.basename(p.filename), p.lineno, p.name) for p in reversed(places)))


NO_LIST = "no list of its contents yet"


def contents(data: bytes, ref: str = "") -> str:
    """What a piece of MPEG-TS holds: "H.264 video, AAC audio", or why that can't be told. ref: the channel's, since
    the table can name every channel of the frequency. Never fails."""
    try:
        return _contents(data, int((ref.split(":") + [""] * 4)[3] or "0", 16))
    except Exception as e:
        return "unreadable (%r)" % e


def lacks(data: bytes, ref: str = "") -> set[str]:
    """What a piece of a stream says it has but doesn't bring in clear: "video", "audio" (none of its sounds). Without a list of
    its contents (a 4K channel can send it once a second only), "video" if most of it is encrypted, and its largest part is taken for
    the video. Empty if that can't be told. Never fails.
    "key", with "video": it is said to be in clear and isn't a picture, as after the wrong key. "start": no picture begins in it, so
    that can't be told yet."""
    try:
        parts, count, _, arrived = _read(data, int((ref.split(":") + [""] * 4)[3] or "0", 16))
        if not parts:
            if 2 * sum(locked for _, locked in arrived.values()) > count:
                return {"video"}
            largest = max(arrived, key=lambda pid: arrived[pid][0], default=None)
            return set() if largest is None else _unlike_a_picture(data, [largest])
        missing = set()
        for kind in ("video", "audio"):
            pids = [pid for name, pid in parts if kind in name.split()]
            if pids and not any(arrived.get(pid, (0, 0))[0] for pid in pids):
                missing.add(kind)
            elif pids and kind == "video":
                missing |= _unlike_a_picture(data, pids)
        return missing
    except Exception as e:
        log("watch: can't tell what a stream lacks: %r" % e)
        return set()


def _unlike_a_picture(data: bytes, pids: list[int]) -> set[str]:
    """Empty if one picture at least begins as it must, of those said to be in clear. The softcam's relay calls clear all it
    decrypted, with the wrong key too (UHD1 and RTL UHD on 2027-01-02: none of 499 was right). A sound begins in the same way."""
    right = wrong = 0
    for at in range(_first(data), len(data) - PACKET + 1, PACKET):
        p = data[at:at + PACKET]
        if p[1] & 0x40 and p[3] & 0x10 and not p[3] & 0x80 and ((p[1] & 0x1F) << 8 | p[2]) in pids:
            body = p[5 + p[4]:] if p[3] & 0x20 else p[4:]
            if body[:3] == b"\0\0\1":
                right += 1
            elif len(body) >= 3:
                wrong += 1
    return set() if right else {"video", "key"} if wrong else {"start"}


def sounds(data: bytes) -> set[int]:
    """The PIDs of the sounds a converted stream lists: it holds one channel."""
    return {pid for name, pid in _read(data, 0)[0] if "audio" in name.split()}


def brings(data: bytes, pids: set[int]) -> bool:
    """Whether a piece of a stream has any of these, in clear. It needs no list: an encoder can send one a second only."""
    arrived = _read(data, 0)[3]
    return any(arrived.get(pid, (0, 0))[0] for pid in pids)


def _contents(data: bytes, sid: int) -> str:
    parts, count, scrambled, _ = _read(data, sid)
    if not count:
        return "not MPEG-TS, starts with %s" % data[:16].hex() if data else "nothing"
    return "%s%s" % (", ".join(name for name, _ in parts) or "MPEG-TS, " + NO_LIST,
                     ", %d %% of it encrypted" % (100 * scrambled // count) if scrambled else "")


def _first(data: bytes) -> int:
    """Where its first whole packet is; its end if it has none."""
    return next((i for i in range(min(PACKET, len(data))) if data[i::PACKET][:5] == bytes([SYNC]) * 5), len(data))


def _read(data: bytes, sid: int) -> tuple[list[tuple[str, int]], int, int, dict[int, tuple[int, int]]]:
    """The channel's parts (name, PID), the packets, those encrypted, and for each PID those with something in them: clear, encrypted."""
    pmt, scrambled, count = -1, 0, 0
    streams: list[tuple[str, int]] = []
    arrived: dict[int, tuple[int, int]] = {}
    begun = b""  # the channel's list, which goes on in other packets if it is long (631 bytes for UHD1)
    for at in range(_first(data), len(data) - PACKET + 1, PACKET):
        p = data[at:at + PACKET]
        count += 1
        scrambled += p[3] >> 6 != 0
        pid = (p[1] & 0x1F) << 8 | p[2]
        if p[3] & 0x10:
            clear, locked = arrived.get(pid, (0, 0))
            arrived[pid] = (clear, locked + 1) if p[3] & 0x80 else (clear + 1, locked)
        if streams or not p[3] & 0x10 or pid not in (0, pmt) or not (p[1] & 0x40 or begun and pid == pmt):
            continue
        body = p[5 + p[4]:] if p[3] & 0x20 else p[4:]
        section = begun + body if not p[1] & 0x40 else body[1 + body[0]:] if body else b""
        if len(section) < 12:
            continue
        end = min(len(section), 3 + ((section[1] & 0x0F) << 8 | section[2]) - 4)  # before its checksum
        if pid == 0 and section[0] == 0:
            for i in range(8, end - 3, 4):
                number = section[i] << 8 | section[i + 1]
                if number and (number == sid or pmt < 0):  # 0: the network's own table
                    pmt = (section[i + 2] & 0x1F) << 8 | section[i + 3]
        elif pid == pmt and section[0] == 2:
            begun = section if len(section) < 3 + ((section[1] & 0x0F) << 8 | section[2]) else b""
            streams = [] if begun else _streams(section, end)
    if begun and not streams:  # cut: what there is of it
        streams = _streams(begun, len(begun))
    return streams, count, scrambled, arrived


def _streams(section: bytes, end: int) -> list[tuple[str, int]]:
    found = []
    i = 12 + ((section[10] & 0x0F) << 8 | section[11])
    while i + 5 <= end:
        kind, size = section[i], (section[i + 3] & 0x0F) << 8 | section[i + 4]
        name = KINDS.get(kind)
        d = i + 5
        while name is None and kind == 6 and d + 2 <= min(i + 5 + size, end):
            name = PRIVATE.get(section[d])
            d += 2 + section[d + 1]
        found.append((name or "type %d" % kind, (section[i + 1] & 0x1F) << 8 | section[i + 2]))
        i += 5 + size
    return found


def _checksum(data: bytes) -> bytes:
    """MPEG's CRC-32 (not zlib's)."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = (crc << 1 ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc.to_bytes(4, "big")


class Mute(object):
    """Takes the sounds out of a converted stream's list of contents. Players wait for all it names: with a sound that never
    comes, they don't show the picture either."""
    def __init__(self) -> None:
        self.pmt = -1
        self.rest = b""  # the start of a packet
        self.seen: tuple[bytes, bytes] = (b"", b"")  # a list and what it became

    def __call__(self, data: bytes) -> bytes:
        data = self.rest + data
        at = 0
        out = []
        while at + PACKET <= len(data):
            if data[at] != SYNC:  # inside a packet: on to the next one
                after = data.find(SYNC, at + 1)
                after = len(data) if after < 0 else after
                out.append(data[at:after])
                at = after
                continue
            p = data[at:at + PACKET]
            out.append(self._packet(p) if p[1] & 0x40 and p[3] & 0x10 else p)
            at += PACKET
        self.rest = data[at:]
        return b"".join(out)

    def _packet(self, p: bytes) -> bytes:
        pid = (p[1] & 0x1F) << 8 | p[2]
        if pid not in (0, self.pmt):
            return p
        at = 5 + p[4] if p[3] & 0x20 else 4  # an encoder can fill the packet up before the list rather than after it
        if at >= PACKET:
            return p
        if p[at:] == self.seen[0]:
            return p[:at] + self.seen[1]
        start = at + 1 + p[at]
        section = p[start:]
        if len(section) < 12:
            return p
        end = 3 + ((section[1] & 0x0F) << 8 | section[2]) - 4  # before its checksum
        if end + 4 > len(section):  # goes on in another packet: left alone
            return p
        if pid == 0:
            for i in range(8, end - 3, 4) if section[0] == 0 else ():
                if section[i] or section[i + 1]:
                    self.pmt = (section[i + 2] & 0x1F) << 8 | section[i + 3]
            return p
        if section[0] != 2:
            return p
        i = 12 + ((section[10] & 0x0F) << 8 | section[11])
        kept = section[:i]
        for name, _ in _streams(section, end):
            size = 5 + ((section[i + 3] & 0x0F) << 8 | section[i + 4])
            if "audio" not in name.split():
                kept += section[i:i + size]
            i += size
        length = len(kept) + 4 - 3
        kept = kept[:1] + bytes([kept[1] & 0xF0 | length >> 8, length & 0xFF]) + kept[3:]
        body = (p[at:start] + kept + _checksum(kept)).ljust(PACKET - at, b"\xff")
        self.seen = p[at:], body
        return p[:at] + body


def playing(nav: Any) -> str:
    """What the receiver has on now, and whether its tuner receives it. Never fails: a channel must play without it."""
    try:
        return _playing(nav)
    except Exception as e:
        return "unknown (%r)" % e


def _playing(nav: Any) -> str:
    from enigma import iFrontendInformation
    cur = nav.getCurrentlyPlayingServiceOrGroup()
    if cur is None:
        return "nothing on"
    ref = cur.toString()
    service = nav.getCurrentService()
    info = service and service.frontendInfo()
    # an IPTV entry's reference holds its address
    return "%s on, %s" % (":".join(ref.split(":")[:10]), "no tuner" if not info else
                          "locked" if info.getFrontendInfo(iFrontendInformation.lockState) else "not locked")


def _h6() -> bool:
    for i in range(16) if os.path.exists(H6_PROGRAM) else []:
        try:
            with open(H6_NAMES % i, encoding="ascii", errors="replace") as f:
                if H6_NAME in f.read().split():
                    return True
        except OSError:
            pass
    return False


def encoders() -> list[str]:
    """What this receiver has to transcode with. [] isn't a proof that it can't: only for what is said, never to refuse a stream."""
    return [" + ".join(paths) for paths in ENCODERS if all(map(os.path.exists, paths))] + ([H6_PROGRAM] if _h6() else [])


def _said(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def cannot_convert() -> bool:
    """Whether the image says so and no encoder is found either. Both of its lines count: "transcoding" alone is False on
    receivers that convert (Multibox 4K PRO, GTX). Without them, it isn't known: False."""
    lines = [line.replace(" ", "") for line in _said(core.INFO_FILE).splitlines()]
    return "transcoding=False" in lines and "multitranscoding=False" in lines and not encoders()


def no_1080p() -> bool:
    """Whether the driver lists the sizes it converts to, without 1080p. Most list none: False."""
    sizes = _said(SIZES).split()
    return bool(sizes) and not any(s.startswith("1080") for s in sizes)


def _encoder() -> str:
    found = encoders()
    for name, path in (("codecs", "/proc/stb/encoder/0/vcodec_choices"), ("sizes", SIZES)):
        if _said(path):
            found.append("%s: %s" % (name, _said(path)))
    return ", ".join(found) or ("none found, and the image says this receiver can't transcode" if cannot_convert() else
                                "none found: this receiver may not be able to transcode")


def report() -> Json:
    from .signallog import in_standby
    ctl = controller()
    tuners = ["%s %s (%s)" % (t["name"], t["description"], t.get("configMode", "not satellite")) for t in ctl.tuners()]
    return {"box": ["BoxDeck %s on %s, %s" % (VERSION, box_name(), slots.system_name("/", "unknown image")),
                    "encoder: " + _encoder(), "tuners: " + (", ".join(tuners) or "none"),
                    "now: %s%s, %d streams open" % (playing(ctl.session.nav), ", standby" if in_standby() else "", ctl.active_streams)],
            "steps": list(_steps)}
