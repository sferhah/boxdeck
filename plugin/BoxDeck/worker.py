"""Tuner probe worker for the BoxDeck plugin.

Runs as a separate process (python3 worker.py JOBFILE) while Enigma2 has released the
frontend. Talks to the Linux DVB API directly: sends DiSEqC 1.0 commands, tunes, and reads
SDT/NIT to identify the satellite on each switch port. Prints one JSON object per line.

With "mode": "signal" in the job file it measures instead (see signal_check): "checks" lists the
transponders to tune, one per satellite.

Job file (JSON), all keys optional except frontend:
  {"frontend": 0, "adapter": 0, "demux": 4, "ports": ["A","B","C","D"],
   "first": [192, 3530],            # orbital positions to try first (e.g. already configured)
   "per_sat": 2, "confirm": 4, "lock_timeout": 0.9,
   "lof_low": 9750, "lof_high": 10600, "switch": 11700,
   "satellites_xml": "/etc/tuxbox/satellites.xml"}
Orbital positions use Enigma2 numbering: tenths of a degree, east 0..1800, west 3600 - x.
"""
from __future__ import annotations
import ctypes
import fcntl
import json
import os
import select
import struct
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any, TypedDict

Transponder = tuple[int, int, int, int, int]  # (frequency kHz, symbol rate kS/s, polarisation, system, modulation)
Job = dict[str, Any]  # the job file (see above)
Info = dict[str, Any]  # what a port shows: SDT/NIT data, signal, candidates (sent as JSON)


class Satellite(TypedDict):
    name: str
    tps: list[Transponder]


Satellites = dict[int, Satellite]  # {orbital position: satellite}

# ioctl numbers (Linux DVB API v5, 32-bit ARM)
FE_SET_TONE = 0x6F42
FE_SET_VOLTAGE = 0x6F43
FE_DISEQC_SEND_MASTER_CMD = 0x40076F3F
FE_READ_STATUS = 0x80046F45
FE_READ_SIGNAL_STRENGTH = 0x80026F47
FE_READ_SNR = 0x80026F48
FE_SET_PROPERTY = 0x40086F52
DMX_SET_FILTER = 0x403C6F2B
DMX_SET_SOURCE = 0x40046F31
SEC_TONE_ON, SEC_TONE_OFF = 0, 1
SEC_VOLTAGE_13, SEC_VOLTAGE_18, SEC_VOLTAGE_OFF = 0, 1, 2
FE_HAS_LOCK = 0x10
DMX_CHECK_CRC, DMX_IMMEDIATE_START = 1, 4

DTV_TUNE, DTV_CLEAR, DTV_FREQUENCY, DTV_MODULATION = 1, 2, 3, 4
DTV_INVERSION, DTV_SYMBOL_RATE, DTV_INNER_FEC = 6, 8, 9
DTV_DELIVERY_SYSTEM, DTV_PILOT, DTV_ROLLOFF = 17, 34, 35
SYS_DVBS, SYS_DVBS2 = 5, 6
LINUX_MOD = {0: 0, 1: 0, 2: 9, 4: 10, 5: 11}  # Enigma2 modulation -> Linux (auto -> QPSK)
FEC_AUTO, INVERSION_AUTO, PILOT_AUTO, ROLLOFF_35 = 9, 2, 2, 0

PORTS = "ABCD"

# Satellites tried first when looking for "anything" on a port (Enigma2 positions).
POPULAR = [192, 130, 3530, 282, 235, 3592, 3550, 3300, 260, 420, 70, 90, 160, 48, 390, 360,
           305, 315, 3520, 3560, 100, 255, 450, 3450]

_keep: list[Any] = []  # the ioctl's property buffer, kept alive while the kernel reads it


def emit(**kw: Any) -> None:
    sys.stdout.write(json.dumps(kw) + "\n")
    sys.stdout.flush()


def norm_pos(p: int | str) -> int:
    n = int(p)
    return n + 3600 if n < 0 else n


def pos_name(p: int) -> str:
    return "%.1f%s" % ((p if p <= 1800 else 3600 - p) / 10.0, "E" if p <= 1800 else "W")


def pos_dist(a: int, b: int) -> int:
    d = abs(a - b) % 3600
    return min(d, 3600 - d)


# ---------------------------------------------------------------- satellites.xml

def _int_attr(e: ET.Element, name: str, default: int | None = None) -> int:
    """An integer attribute; ValueError if it is missing (and has no default) or not a number."""
    v = e.get(name)
    if v is None:
        if default is None:
            raise ValueError("%s has no %s" % (e.tag, name))
        return default
    return int(v)


def load_sats(path: str) -> Satellites:
    sats: Satellites = {}
    for s in ET.parse(path).getroot().findall("sat"):
        try:
            pos = norm_pos(_int_attr(s, "position"))
        except ValueError:
            continue
        tps = []
        for t in s.findall("transponder"):
            try:
                pol = _int_attr(t, "polarization", 0)
                system = _int_attr(t, "system", 0)
                mod = _int_attr(t, "modulation", 1)
                if pol > 1 or mod not in (0, 1, 2) or _int_attr(t, "is_id", -1) not in (-1, 0, 255):
                    continue  # circular, APSK or multistream: skip as probes
                tps.append((_int_attr(t, "frequency"), _int_attr(t, "symbol_rate") // 1000, pol, system, mod))
            except ValueError:
                continue
        if tps:
            sats[pos] = {"name": s.get("name") or pos_name(pos), "tps": tps}
    return sats


def ku(tp: Transponder) -> bool:
    return 10700000 <= tp[0] <= 12750000


def spread(tps: list[Transponder], n: int) -> list[Transponder]:
    """Pick n transponders spread over band/polarisation, preferring high symbol rates."""
    groups: dict[tuple[bool, int], list[Transponder]] = {}  # {(high band, polarisation): transponders}
    for tp in sorted((t for t in tps if ku(t) and t[1] >= 20000), key=lambda t: -t[1]):
        groups.setdefault((tp[0] >= 11700000, tp[2]), []).append(tp)
    order = [(True, 0), (False, 1), (True, 1), (False, 0)]
    out: list[Transponder] = []
    while len(out) < n and any(groups.get(k) for k in order):
        for k in order:
            if groups.get(k) and len(out) < n:
                out.append(groups[k].pop(0))
    return out


def build_probes(sats: Satellites, first: list[int], per_sat: int, first_n: int = 4) -> list[tuple[int, Transponder]]:
    """Satellites already configured get first_n transponders up front (some listed ones are
    dead), then one transponder of every popular satellite per round."""
    first = [p for p in dict.fromkeys(first) if p in sats]
    probes = [(p, tp) for p in first for tp in spread(sats[p]["tps"], first_n)]
    order = [p for p in POPULAR if p in sats and p not in first]
    picks = {p: spread(sats[p]["tps"], per_sat) for p in order}
    for r in range(per_sat):
        for p in order:
            if r < len(picks[p]):
                probes.append((p, picks[p][r]))
    return probes


def same_tp(a: Transponder, b: Transponder) -> bool:
    return a[2] == b[2] and abs(a[0] - b[0]) <= 4000


def unique_tps(sats: Satellites, pos: int, others: list[int], n: int) -> list[Transponder]:
    mine = [t for t in sats[pos]["tps"] if ku(t) and t[1] >= 10000]
    uniq = [t for t in mine if not any(same_tp(t, o) for q in others for o in sats[q]["tps"])]
    return spread(uniq, n) or spread(mine, n)


# ---------------------------------------------------------------- DVB access

def set_props(fd: int, props: list[tuple[int, int]]) -> None:
    raw = b"".join(struct.pack("<I12sI48sI", cmd, bytes(12), val, bytes(48), 0) for cmd, val in props)
    arr = ctypes.create_string_buffer(raw, len(raw))
    _keep[:] = [arr]
    fcntl.ioctl(fd, FE_SET_PROPERTY, struct.pack("<II", len(props), ctypes.addressof(arr)))


def read_u(fd: int, req: int, fmt: str) -> int | None:
    b = bytearray(struct.calcsize(fmt))
    try:
        fcntl.ioctl(fd, req, b)
    except OSError:
        return None
    return int(struct.unpack(fmt, b)[0])


def pct(v: int | None) -> float | None:
    return None if v is None else round(v * 100.0 / 65535, 1)


def tune(fd: int, job: Job, port: int, tp: Transponder) -> int | None:
    """Send the DiSEqC command for the port and tune; milliseconds to lock, or None."""
    freq_khz, sr, pol, system, mod = tp
    f = freq_khz // 1000
    high = f >= job.get("switch", 11700)
    ifreq = f - (job.get("lof_high", 10600) if high else job.get("lof_low", 9750))
    fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_OFF)
    fcntl.ioctl(fd, FE_SET_VOLTAGE, SEC_VOLTAGE_18 if pol == 0 else SEC_VOLTAGE_13)
    time.sleep(0.03)
    byte = 0xF0 | (port << 2) | (2 if pol == 0 else 0) | (1 if high else 0)
    cmd = struct.pack("6sB", bytes([0xE0, 0x10, 0x38, byte, 0, 0]), 4)
    for _ in range(2):
        fcntl.ioctl(fd, FE_DISEQC_SEND_MASTER_CMD, cmd)
        time.sleep(0.08)
    fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_ON if high else SEC_TONE_OFF)
    time.sleep(0.03)
    set_props(fd, [(DTV_CLEAR, 0)])
    base = [(DTV_DELIVERY_SYSTEM, SYS_DVBS2 if system == 1 else SYS_DVBS),
            (DTV_FREQUENCY, ifreq * 1000), (DTV_SYMBOL_RATE, sr * 1000),
            (DTV_INNER_FEC, FEC_AUTO), (DTV_INVERSION, INVERSION_AUTO),
            (DTV_MODULATION, LINUX_MOD.get(mod, 0))]
    try:
        set_props(fd, base + [(DTV_PILOT, PILOT_AUTO), (DTV_ROLLOFF, ROLLOFF_35), (DTV_TUNE, 0)])
    except OSError:
        set_props(fd, base + [(DTV_TUNE, 0)])
    t0 = time.time()
    deadline = t0 + job.get("lock_timeout", 0.9)
    while time.time() < deadline:
        time.sleep(0.04)
        if (read_u(fd, FE_READ_STATUS, "<I") or 0) & FE_HAS_LOCK:
            return int((time.time() - t0) * 1000)
    return None


def read_section(job: Job, pid: int, table_id: int, timeout: float = 3.0) -> bytes | None:
    path = "/dev/dvb/adapter%d/demux%d" % (job.get("adapter", 0), job.get("demux", 4))
    fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        try:
            fcntl.ioctl(fd, DMX_SET_SOURCE, struct.pack("<i", job["frontend"]))
        except OSError as e:
            if job["frontend"] != 0:
                emit(event="note", msg="demux source for frontend %d failed: %s" % (job["frontend"], e))
        params = struct.pack("=H16s16s16s2xII", pid, bytes([table_id] + [0] * 15),
                             bytes([0xFF] + [0] * 15), bytes(16), int(timeout * 1000),
                             DMX_CHECK_CRC | DMX_IMMEDIATE_START)
        fcntl.ioctl(fd, DMX_SET_FILTER, params)
        r, _, _ = select.select([fd], [], [], timeout)
        return os.read(fd, 4096) if r else None
    except OSError:
        return None
    finally:
        os.close(fd)


def text(b: bytes) -> str:
    if b and b[0] < 0x20:
        b = b[1:]
    return bytes(c for c in b if c >= 0x20 and c not in (0x86, 0x87)).decode("latin-1").strip()


def parse_sdt(sec: bytes) -> tuple[int, int, list[str]]:
    """(tsid, onid, service names) from an SDT section."""
    tsid = (sec[3] << 8) | sec[4]
    onid = (sec[8] << 8) | sec[9]
    names = []
    i, end = 11, len(sec) - 4
    while i + 5 <= end:
        loop_len = ((sec[i + 3] & 0x0F) << 8) | sec[i + 4]
        j = i + 5
        while j + 2 <= min(i + 5 + loop_len, end):
            tag, ln = sec[j], sec[j + 1]
            if tag == 0x48 and ln >= 3:
                d = sec[j + 2:j + 2 + ln]
                pl = d[1]
                sl = d[2 + pl]
                n = text(d[3 + pl:3 + pl + sl])
                if n and n != ".":
                    names.append(n)
            j += 2 + ln
        i += 5 + loop_len
    return tsid, onid, names


def bcd(b: bytes) -> int | None:
    s = "".join("%02x" % x for x in b)
    return int(s) if s.isdigit() else None


def parse_nit(sec: bytes) -> tuple[str | None, list[tuple[int, int, int]]]:
    """(network name, [(tsid, onid, orbital position)]) from a NIT section."""
    net_len = ((sec[8] & 0x0F) << 8) | sec[9]
    name = None
    j = 10
    while j + 2 <= 10 + net_len:
        tag, ln = sec[j], sec[j + 1]
        if tag == 0x40:
            name = text(sec[j + 2:j + 2 + ln])
        j += 2 + ln
    i = 10 + net_len
    ts_len = ((sec[i] & 0x0F) << 8) | sec[i + 1]
    i += 2
    end = min(i + ts_len, len(sec) - 4)
    out = []
    while i + 6 <= end:
        tsid = (sec[i] << 8) | sec[i + 1]
        onid = (sec[i + 2] << 8) | sec[i + 3]
        dl = ((sec[i + 4] & 0x0F) << 8) | sec[i + 5]
        j = i + 6
        while j + 2 <= i + 6 + dl:
            tag, ln = sec[j], sec[j + 1]
            if tag == 0x43 and ln >= 11:
                d = sec[j + 2:j + 2 + ln]
                pos = bcd(d[4:6])
                if pos is not None:
                    out.append((tsid, onid, pos if d[6] & 0x80 else (3600 - pos) % 3600))
            j += 2 + ln
        i += 6 + dl
    return name, out


def identify(job: Job) -> Info:
    info: Info = {}
    sdt = read_section(job, 0x11, 0x42)
    if sdt:
        tsid, onid, names = parse_sdt(sdt)
        info.update(tsid=tsid, onid=onid, services=names[:6])
    nit = read_section(job, 0x10, 0x40, timeout=4.0)
    if nit:
        name, entries = parse_nit(nit)
        info["network"] = name
        mine = [p for t, o, p in entries if info.get("tsid") == t and info.get("onid") == o]
        allp = [p for t, o, p in entries]
        if mine:
            info["nit_orbital"] = mine[0]
        elif allp:
            info["nit_orbital"] = max(set(allp), key=allp.count)
    return info


# ---------------------------------------------------------------- detection

def announced(s: Info, hint: int | None) -> bool:
    return hint is not None and pos_dist(s["orbital"], hint) <= 3


def evidence(s: Info, hint: int | None) -> int:
    """The transponders that locked, and the position the network announces as one more."""
    return int(s["hits"]) + announced(s, hint)


def rank(scores: list[Info], hint: int | None, centre: int) -> Info | None:
    """Sort the candidates, best first, and return the one the port sees (None if too ambiguous).
    The amount of evidence comes first, then the announced one, and the share of locks only after that: a
    satellite with a single transponder of its own to try would get 1 out of 1 by chance, ahead of the
    right one with 2 out of 4 (seen on 7W with an old satellite list, taken for 25.5E)."""
    def key(s: Info) -> tuple[int, bool, float, int]:
        return (-evidence(s, hint), not announced(s, hint), -(s["hits"] / s["tried"] if s["tried"] else 0), pos_dist(s["orbital"], centre))
    scores.sort(key=key)
    best = scores[0] if scores else None
    return best if best and best["confirmed"] > 0 else None  # first without its own confirmation: ambiguous


def confirm(fd: int, job: Job, sats: Satellites, port: int, pname: str, hint: int | None, probe_sat: int,
            locked_tp: Transponder) -> tuple[Info | None, list[Info]]:
    """Decide which satellite a port sees. Candidates: satellites near the position the network
    announces (hint, can be wrong) and near the satellite whose transponder locked. Each one is
    scored by probing transponders that only it carries; the first lock counts for every
    candidate that lists that transponder. When the first two are close (an old satellite list, with
    many transponders gone), more are probed for both. Returns (best or None, scores)."""
    near: Callable[[int], list[int]] = lambda c: [p for p in sats if pos_dist(p, c) <= 15]
    nearby = set(near(probe_sat))
    if hint is not None:
        nearby |= set(near(hint))
    cands = sorted(nearby, key=lambda q: (min(pos_dist(q, probe_sat), pos_dist(q, hint) if hint is not None else 9999), q))[:8]
    scores: list[Info] = []
    count = job.get("confirm", 4)

    def probe(p: int, skip: int) -> tuple[int, int]:
        """(locked, tried) for the next transponders only p carries, after the first skip ones."""
        tps = unique_tps(sats, p, [q for q in cands if q != p], skip + count)[skip:]
        hits = 0
        for tp in tps:
            ms = tune(fd, job, port, tp)
            emit(event="confirm", port=pname, sat=p, freq=tp[0] // 1000, pol="HV"[tp[2]], locked=ms is not None, ms=ms)
            hits += ms is not None
        return hits, len(tps)

    for p in cands:
        hits, tried = probe(p, 0)
        listed = any(same_tp(locked_tp, t) for t in sats[p]["tps"])
        scores.append({"orbital": p, "name": sats[p]["name"], "hits": hits + listed, "tried": tried + listed,
                       "confirmed": hits})
    best = rank(scores, hint, probe_sat)
    if len(scores) > 1 and scores[1]["confirmed"] and evidence(scores[0], hint) - evidence(scores[1], hint) < 2:
        for s in scores[:2]:
            hits, tried = probe(s["orbital"], count)
            for name, more in (("hits", hits), ("confirmed", hits), ("tried", tried)):
                s[name] += more
        best = rank(scores, hint, probe_sat)
    return best, scores


def detect(job: Job) -> None:
    sats = load_sats(job.get("satellites_xml", "/etc/tuxbox/satellites.xml"))
    probes = build_probes(sats, [norm_pos(p) for p in job.get("first", [])], job.get("per_sat", 2))
    path = "/dev/dvb/adapter%d/frontend%d" % (job.get("adapter", 0), job["frontend"])
    fd = os.open(path, os.O_RDWR)
    ports = job.get("ports", list(PORTS))
    try:
        for pi, pname in enumerate(ports):
            port = PORTS.index(pname)
            result = None
            for n, (sat, tp) in enumerate(probes):
                ms = tune(fd, job, port, tp)
                emit(event="probe", port=pname, port_index=pi, ports=len(ports), i=n + 1, n=len(probes),
                     sat=sat, freq=tp[0] // 1000, pol="HV"[tp[2]], locked=ms is not None, ms=ms)
                if ms is None:
                    continue
                time.sleep(0.2)
                info = identify(job)
                info.update(freq=tp[0] // 1000, pol="HV"[tp[2]], sr=tp[1],
                            snr=pct(read_u(fd, FE_READ_SNR, "<H")),
                            strength=pct(read_u(fd, FE_READ_SIGNAL_STRENGTH, "<H")))
                if "onid" not in info and "nit_orbital" not in info:
                    emit(event="note", port=pname, msg="locked on %d but no SI data" % (tp[0] // 1000))
                    continue
                info["probe_sat"] = sat
                best, scores = confirm(fd, job, sats, port, pname, info.get("nit_orbital"), sat, tp)
                info["candidates"] = scores
                if best:
                    info.update(orbital=best["orbital"], name=best["name"])
                result = info  # without a confirmed satellite the port is reported as unknown
                break
            emit(event="port", port=pname, found=result)
    finally:
        try:
            fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_OFF)
            fcntl.ioctl(fd, FE_SET_VOLTAGE, SEC_VOLTAGE_OFF)
        except OSError:
            pass
        os.close(fd)


def median(values: list[int | None]) -> int | None:
    """The middle reading, ignoring failed ones; None if all failed."""
    ok = sorted(v for v in values if v is not None)
    return ok[len(ok) // 2] if ok else None


def signal_check(job: Job) -> None:
    """The signal log's reading in standby (signal.py): for each check {port, orbital, tp: a
    transponder from the channel list}, tune it, read SNR and strength (median of 5 readings), and
    the SDT's network IDs, so the reading is confirmed to come from that satellite."""
    path = "/dev/dvb/adapter%d/frontend%d" % (job.get("adapter", 0), job["frontend"])
    fd = os.open(path, os.O_RDWR)
    try:
        for c in job["checks"]:
            tp = tuple(c["tp"])
            ms = tune(fd, job, PORTS.index(c["port"]), (tp[0], tp[1], tp[2], tp[3], tp[4]))
            res: Info = {"port": c["port"], "orbital": c["orbital"], "locked": ms is not None, "ms": ms}
            if ms is not None:
                time.sleep(0.5)  # let the reading settle after lock
                snrs, strengths = [], []
                for _ in range(5):
                    snrs.append(read_u(fd, FE_READ_SNR, "<H"))
                    strengths.append(read_u(fd, FE_READ_SIGNAL_STRENGTH, "<H"))
                    time.sleep(0.1)
                res.update(snr=pct(median(snrs)), strength=pct(median(strengths)))
                sdt = read_section(job, 0x11, 0x42)
                if sdt:
                    res["tsid"], res["onid"], _ = parse_sdt(sdt)
            emit(event="signal", **res)
    finally:
        try:
            fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_OFF)
            fcntl.ioctl(fd, FE_SET_VOLTAGE, SEC_VOLTAGE_OFF)
        except OSError:
            pass
        os.close(fd)


def main() -> None:
    with open(sys.argv[1]) as f:
        job = json.load(f)
    try:
        if job.get("mode") == "signal":
            signal_check(job)
        else:
            detect(job)
        emit(event="done")
    except Exception as e:
        emit(event="error", msg="%s: %s" % (type(e).__name__, e))
        sys.exit(1)


if __name__ == "__main__":
    main()
