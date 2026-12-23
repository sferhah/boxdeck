"""Signal log: how well each dish receives, over days, to see what rain does to it.

Two kinds of readings, kept in LOG_FILE (one JSON object per line, KEEP_DAYS days):

- "watch": while a satellite channel plays (TV on, or a stream), every minute: Enigma2's own
  reading of the tuner (quality %, SNR in dB, AGC %, lock), on whatever transponder is watched.
- "probe": while the box is in standby, every PROBE_EVERY seconds, for each satellite set up on a
  tuner: the worker (worker.py, signal mode) tunes a fixed reference transponder, the one carrying
  the most channels in the channel list, and reads SNR, strength and the SDT. A reading counts as
  that satellite's ("ok") only if the SDT's network IDs are the reference's. A probe that doesn't
  lock is kept too: that is the outage the log is for.

A probe needs the tuner: it never starts during a job, a recording (or one due within
RECORDING_MARGIN), or a browser stream, and it stops at once when the box leaves standby or a
stream starts; live TV then comes back as usual."""
from __future__ import annotations
import json
import os
import time
import traceback
from collections import Counter
from typing import Any, TypedDict

from enigma import eConsoleAppContainer, eDVBResourceManager, eTimer

from . import core
from .core import Busy, Controller, Json, WORKER, log, pos_label

LOG_FILE = "/home/root/boxdeck-signal.jsonl"
JOB_FILE = "/tmp/boxdeck-signal.json"
KEEP_DAYS = 14
WATCH_EVERY = 60  # seconds between readings while watching (also the timer's tick)
PROBE_EVERY = 600  # seconds between readings in standby
FLUSH_EVERY = 600  # seconds between writes of new readings to LOG_FILE (the flash memory wears)
RECORDING_MARGIN = 300  # no probe when a recording starts within this many seconds
KU_LOW = 10700000  # kHz: reference transponders are Ku band, as the dishes receive


class Reference(TypedDict):
    """The transponder a satellite is measured on in standby."""
    slot: int
    port: str
    orbital: int
    tp: list[int]  # frequency kHz, symbol rate kS/s, polarisation, system, modulation (worker.tune)
    tsid: int
    onid: int
    channels: int  # how many channels of the channel list it carries


def pct(v: int | None) -> float | None:
    return None if v is None else round(v * 100.0 / 65535, 1)


# ---------------------------------------------------------------- reference transponders


def _transponders(lines: list[str]) -> dict[tuple[int, int, int], list[int]]:
    """{(namespace, tsid, onid): [freq kHz, symbol rate kS/s, pol, system, modulation, orbital]}
    from lamedb5's "t:" lines, satellite ones only:
    t:00c00000:0440:0001,s:12168000:29700000:1:2:192:2:0:1:2:1:2 (orbital -70 is 7.0°W)."""
    out: dict[tuple[int, int, int], list[int]] = {}
    for line in lines:
        if not line.startswith("t:"):
            continue
        head, _, rest = line[2:].partition(",")
        if not rest.startswith("s:"):
            continue
        try:
            ns, tsid, onid = (int(x, 16) for x in head.split(":")[:3])
            f = [int(x) for x in rest[2:].split(":")]
            orbital = f[4] if f[4] >= 0 else 3600 + f[4]
            out[(ns, tsid, onid)] = [f[0], f[1] // 1000, f[2], f[7] if len(f) > 7 else 0, f[8] if len(f) > 8 else 1, orbital]
        except (ValueError, IndexError):
            continue
    return out


def _channel_counts(lines: list[str]) -> Counter[tuple[int, int, int]]:
    """How many channels each (namespace, tsid, onid) carries, from lamedb5's "s:" lines."""
    counts: Counter[tuple[int, int, int]] = Counter()
    for line in lines:
        if line.startswith("s:"):
            f = line[2:].partition(",")[0].split(":")
            try:
                counts[(int(f[1], 16), int(f[2], 16), int(f[3], 16))] += 1
            except (ValueError, IndexError):
                continue
    return counts


def ports_in_use(tuners: list[Json]) -> list[tuple[int, str, int]]:
    """(tuner slot, port letter, orbital position) for every satellite set up on a tuner."""
    out = []
    for t in tuners:
        if t.get("dvbs") and t.get("configMode") == "simple":
            for port, p in sorted((t.get("ports") or {}).items()):
                if p:
                    out.append((int(t["slot"]), port, int(p["orbital"])))
    return out


def references(ports: list[tuple[int, str, int]], lamedb: list[str]) -> list[Reference]:
    """For each satellite set up, its Ku transponder with the most channels."""
    tps, counts = _transponders(lamedb), _channel_counts(lamedb)
    out: list[Reference] = []
    for slot, port, orbital in ports:
        best = max(((counts[k], -v[0], k) for k, v in tps.items() if v[5] == orbital and v[0] >= KU_LOW and counts[k]), default=None)
        if best is None:
            continue
        n, _, key = best
        out.append({"slot": slot, "port": port, "orbital": orbital, "tp": tps[key][:5], "tsid": key[1], "onid": key[2], "channels": n})
    return out


def _read_lamedb() -> list[str]:
    path = os.path.join(core.E2DIR, "lamedb5")
    return core._read_lines(path) if os.path.exists(path) else []


def in_standby() -> bool:
    try:
        from Screens import Standby
        return Standby.inStandby is not None
    except Exception:
        return False


# ---------------------------------------------------------------- the log


class SignalLog(object):
    def __init__(self, ctl: Controller) -> None:
        self.ctl = ctl
        ctl.signal = self
        self.samples: list[Json] = self._load()
        self.pending: list[Json] = []  # not written to LOG_FILE yet
        self.last_probe = 0.0
        self.last_flush = time.time()
        self._trim_day = time.strftime("%Y%m%d")
        self.probing = False
        self.error: str | None = None  # the last error, shown by the API (Enigma2's output isn't kept)
        self.skipped: str | None = None  # why the last minute gave no reading while watching
        self._queue: list[tuple[int, list[Reference]]] = []
        self._refs: list[Reference] = []
        self._container: Any = None
        self._buf = b""
        self._fe: Any = None
        self._raw: Any = None
        self._stopped_live = False  # a probe asked from the page while TV was on
        self._standby: Any = None  # the Standby screen we follow, to stop when it closes
        self.timer = eTimer()
        self.timer.callback.append(self.tick)
        self.timer.start(WATCH_EVERY * 1000, False)

    # ------------------------------------------------------------ readings

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        try:
            if self.probing:
                pass
            elif in_standby():
                if now - self.last_probe >= PROBE_EVERY and self.blocked() is None:
                    try:
                        self.start_probe()
                    except Busy as e:  # nothing to measure: try again at the next interval
                        self.last_probe = now
                        log("signal: no reading: %s" % e)
            else:
                s = self.read_watching(now)
                if s:
                    self.add(s)
            if now - self.last_flush >= FLUSH_EVERY:
                self.flush(now)
        except Exception:
            self.error = "%s: %s" % (time.strftime("%H:%M:%S"), traceback.format_exc().strip().splitlines()[-1])
            log("signal: %s" % traceback.format_exc())

    def _port_of(self, slot: int | None, orbital: int) -> str | None:
        for s, port, o in ports_in_use(self.ctl.tuners()):
            if o == orbital and (slot is None or s == slot):
                return port
        return None

    def read_watching(self, now: float) -> Json | None:
        """Enigma2's reading of the tuner the channel being watched is on; None if no satellite
        channel plays."""
        from enigma import iFrontendInformation as F
        nav = self.ctl.session.nav
        service = nav.getCurrentService()
        fi = service and service.frontendInfo()
        if not fi:
            self.skipped = "no channel playing"
            return None
        # the frontend data has only the tuner (number, type); the satellite and frequency are in
        # the transponder data (original: as tuned, not converted for display)
        data = dict(fi.getTransponderData(True) or {})
        data.update(fi.getFrontendData() or {})
        if "orbital_position" not in data or not str(data.get("tuner_type", "DVB-S")).startswith("DVB-S"):
            self.skipped = "not a satellite channel (%s)" % data.get("tuner_type")
            return None
        self.skipped = None
        orbital = int(data["orbital_position"])
        locked = bool(fi.getFrontendInfo(F.lockState))
        db = fi.getFrontendInfo(F.signalQualitydB)
        ref = nav.getCurrentlyPlayingServiceOrGroup()
        f = ref.toString().split(":") if ref else []
        s: Json = {"t": int(now), "src": "watch", "orbital": orbital, "port": self._port_of(data.get("tuner_number"), orbital),
                   "lock": locked, "q": pct(fi.getFrontendInfo(F.signalQuality)) if locked else None,
                   "db": round(db / 100.0, 1) if locked and db else None, "agc": pct(fi.getFrontendInfo(F.signalPower)),
                   "freq": int(data.get("frequency", 0)) // 1000}
        if len(f) > 6:
            try:
                s["tsid"], s["onid"] = int(f[4], 16), int(f[5], 16)
            except ValueError:
                pass
        return s

    def add(self, s: Json) -> None:
        self.samples.append(s)
        self.pending.append(s)

    # ------------------------------------------------------------ probes in standby

    def blocked(self) -> str | None:
        """Why a probe can't run now; None if it can."""
        ctl = self.ctl
        if self.probing:
            return "A signal reading is already running"
        if ctl.busy():
            return "A %s is running" % ctl.current_job().kind
        if ctl.active_streams:
            return "A channel is being watched in a browser or an IPTV app"
        rt = getattr(ctl.session.nav, "RecordTimer", None)
        if rt is not None:
            if rt.isRecording():
                return "A recording is running"
            nxt = getattr(rt, "getNextRecordingTime", lambda: -1)()
            if nxt and 0 < nxt - time.time() < RECORDING_MARGIN:
                return "A recording starts soon"
        return None

    def start_probe(self, manual: bool = False) -> None:
        """Measure every satellite set up, on its reference transponder. manual: asked from the
        page; with the TV on, live TV stops for the reading and comes back after."""
        reason = self.blocked()
        if reason:
            raise Busy(reason)
        standby = in_standby()
        if not standby and not manual:
            return
        self._refs = references(ports_in_use(self.ctl.tuners()), _read_lamedb())
        if not self._refs:
            raise Busy("No satellite with channels is set up on a tuner")
        slots = sorted(set(r["slot"] for r in self._refs))
        self._queue = [(slot, [r for r in self._refs if r["slot"] == slot]) for slot in slots]
        self.probing = True
        self._stopped_live = False
        if not standby:
            self.ctl._stop_service()
            self._stopped_live = True
        else:
            try:
                from Screens import Standby
                self._standby = Standby.inStandby
                self._standby.onClose.append(self._standby_left)
            except Exception:
                self._standby = None
        log("signal: probing %s" % ", ".join("%s on port %s" % (pos_label(r["orbital"]), r["port"]) for r in self._refs))
        self._probe_next()

    def _probe_next(self) -> None:
        if not self.probing or not self._queue:
            self._probe_end()
            return
        slot, checks = self._queue.pop(0)
        res_mgr = eDVBResourceManager.getInstance()
        raw = res_mgr.allocateRawChannel(slot) if res_mgr else None
        if isinstance(raw, tuple):
            raw = raw[-1]
        fe = raw.getFrontend() if raw else None
        if isinstance(fe, tuple):
            fe = fe[-1]
        if not fe:
            log("signal: tuner %s busy, no reading" % core.tuner_letter(slot))
            self._probe_next()
            return
        self._raw, self._fe = raw, fe
        rc = fe.closeFrontend()
        if rc not in (0, None):
            rc = fe.closeFrontend(True)
        if rc not in (0, None):
            log("signal: could not release tuner %s (%s)" % (core.tuner_letter(slot), rc))
            self._release()
            self._probe_next()
            return
        with open(JOB_FILE, "w") as f:
            json.dump({"mode": "signal", "frontend": slot, "adapter": 0, "demux": 4, "lock_timeout": 3.0,
                       "checks": [{"port": r["port"], "orbital": r["orbital"], "tp": r["tp"]} for r in checks]}, f)
        self._buf = b""
        self._container = eConsoleAppContainer()
        self._container.dataAvail.append(self._data)
        self._container.appClosed.append(self._closed)
        self._container.execute("python3 %s %s" % (WORKER, JOB_FILE))

    def _data(self, data: bytes | str) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        self._buf += data
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            try:
                ev = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if ev.get("event") == "signal":
                self.add(self.probe_sample(ev))
            elif ev.get("event") == "error":
                log("signal: worker error %s" % ev.get("msg"))

    def probe_sample(self, ev: Json, now: float | None = None) -> Json:
        """A worker "signal" line as a reading: confirmed ("ok") when the SDT's network IDs are
        the reference transponder's."""
        ref = next((r for r in self._refs if r["port"] == ev.get("port") and r["orbital"] == ev.get("orbital")), None)
        locked = bool(ev.get("locked"))
        s: Json = {"t": int(time.time() if now is None else now), "src": "probe", "orbital": ev.get("orbital"), "port": ev.get("port"),
                   "lock": locked, "q": ev.get("snr") if locked else None, "agc": ev.get("strength") if locked else None,
                   "freq": ref["tp"][0] // 1000 if ref else None}
        if "tsid" in ev:
            s["tsid"], s["onid"] = ev["tsid"], ev.get("onid")
        s["ok"] = bool(locked and ref and ev.get("tsid") == ref["tsid"] and ev.get("onid") == ref["onid"])
        return s

    def _release(self) -> None:
        if self._fe:
            try:
                self._fe.reopenFrontend()
            except Exception as e:
                log("signal: reopenFrontend: %s" % e)
        self._fe = self._raw = None

    def _closed(self, retval: int | None) -> None:
        if self._container is None:
            return  # handled already (abort runs this itself; appClosed may follow)
        if self._buf:
            self._data(b"\n")
        self._container = None
        self._release()
        self._probe_next()

    def abort(self) -> None:
        """Stop a probe now (the box left standby, a stream starts)."""
        if not self.probing:
            return
        log("signal: reading stopped")
        self._queue = []
        if self._container is not None:
            try:
                self._container.kill()
            except Exception:
                pass
            self._closed(None)
        else:
            self._probe_end()

    def _standby_left(self) -> None:
        self.abort()

    def _probe_end(self) -> None:
        if not self.probing:
            return
        self.probing = False
        self.last_probe = time.time()
        if self._standby is not None:
            try:
                self._standby.onClose.remove(self._standby_left)
            except ValueError:
                pass
            self._standby = None
        if self._stopped_live:
            self._stopped_live = False
            self.ctl._restore_service()
        elif not in_standby():
            self._resume_tv()
        self.flush()

    def _resume_tv(self) -> None:
        """The box left standby during a probe: its live channel may have failed to start while
        the probe held the tuner. Start it again."""
        nav = self.ctl.session.nav
        ref = nav.getCurrentlyPlayingServiceOrGroup()
        if ref is None:
            try:
                from Components.config import config
                from enigma import eServiceReference
                ref = eServiceReference(config.tv.lastservice.value)
            except Exception:
                return
        log("signal: starting live TV again: %s" % ref.toString())
        try:
            nav.playService(ref, forceRestart=True)
        except TypeError:
            nav.stopService()
            nav.playService(ref)

    # ------------------------------------------------------------ the file

    def _load(self) -> list[Json]:
        since = time.time() - KEEP_DAYS * 86400
        out: list[Json] = []
        try:
            with open(LOG_FILE) as f:
                for line in f:
                    try:
                        s = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(s, dict) and isinstance(s.get("t"), int) and s["t"] >= since:
                        out.append(s)
        except (IOError, OSError):
            pass
        return out

    def flush(self, now: float | None = None) -> None:
        """New readings to LOG_FILE; once a day the file is rewritten without the old ones."""
        now = time.time() if now is None else now
        self.last_flush = now
        day = time.strftime("%Y%m%d", time.localtime(now))
        try:
            if day != self._trim_day:
                self._trim_day = day
                since = now - KEEP_DAYS * 86400
                self.samples = [s for s in self.samples if s["t"] >= since]
                tmp = LOG_FILE + ".tmp"
                with open(tmp, "w") as f:
                    f.writelines(json.dumps(s, separators=(",", ":")) + "\n" for s in self.samples)
                os.replace(tmp, LOG_FILE)
            elif self.pending:
                with open(LOG_FILE, "a") as f:
                    f.writelines(json.dumps(s, separators=(",", ":")) + "\n" for s in self.pending)
            self.pending = []
        except (IOError, OSError) as e:
            log("signal: could not write %s: %s" % (LOG_FILE, e))

    # ------------------------------------------------------------ the page

    def summary(self, hours: float) -> Json:
        now = time.time()
        since = now - hours * 3600
        refs = references(ports_in_use(self.ctl.tuners()), _read_lamedb())
        standby = in_standby()
        return {"now": int(now), "standby": standby, "probing": self.probing,
                "last_probe": int(self.last_probe) or None,
                "next_probe": int(max(now, self.last_probe + PROBE_EVERY)) if standby else None,
                "blocked": self.blocked() if standby else None,
                "error": self.error, "skipped": None if standby else self.skipped,
                "every": {"watch": WATCH_EVERY, "probe": PROBE_EVERY}, "keep_days": KEEP_DAYS,
                "satellites": [{"orbital": r["orbital"], "port": r["port"], "name": self.ctl.sat_name(r["orbital"]),
                                "label": pos_label(r["orbital"]), "freq": r["tp"][0] // 1000, "pol": "HVLR"[r["tp"][2] % 4],
                                "tsid": r["tsid"], "onid": r["onid"], "channels": r["channels"]} for r in refs],
                "samples": [s for s in self.samples if s["t"] >= since]}
