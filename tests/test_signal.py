"""signallog.py: reference transponders, readings while watching, probes in standby, the file."""
import json
import os
import time
import types
import unittest

import boxstubs
from boxstubs import FakeBox, FakeContainer, FakeResourceManager, Request, ref
from TunerSetup import core, signallog, web
from TunerSetup.core import Busy

NILE, ASTRA = 3530, 192
NS_NILE, NS_ASTRA = 0x0DCA0000, 0x00C00000
TUNERS = [{"slot": 0, "dvbs": True, "configMode": "simple",
           "ports": {"A": {"orbital": NILE}, "B": None, "C": None, "D": {"orbital": ASTRA}}},
          {"slot": 1, "dvbs": True, "configMode": "nothing"}]


class FakeStandby(object):
    def __init__(self):
        self.onClose = []

    def close(self):
        for cb in list(self.onClose):
            cb()


class FakeNav(object):
    def __init__(self):
        self.RecordTimer = types.SimpleNamespace(isRecording=lambda: False, getNextRecordingTime=lambda: -1)
        self.service = None  # what getCurrentService gives
        self.playing = None  # what getCurrentlyPlayingServiceOrGroup gives (an object with toString)
        self.played = []
        self.stopped = 0

    def getCurrentService(self):
        return self.service

    def getCurrentlyPlayingServiceOrGroup(self):
        return self.playing

    def stopService(self):
        self.stopped += 1

    def playService(self, r, forceRestart=False):
        self.played.append((r.toString() if hasattr(r, "toString") else r, forceRestart))


class FakeFrontendInfo(object):
    def __init__(self, data, quality=48000, db=1150, power=40000, lock=1):
        self.data, self.values = data, {1: quality, 2: db, 3: power, 4: lock}

    # As on the box: the frontend data has only the tuner; the transponder data has the rest
    def getFrontendData(self):
        return {k: v for k, v in self.data.items() if k in ("tuner_number", "tuner_type")}

    def getTransponderData(self, original):
        assert original is True
        return {k: v for k, v in self.data.items() if k != "tuner_number"}

    def getFrontendInfo(self, what):
        return self.values[what]


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        # Nilesat: a busy Ku transponder, a quieter one, and a C-band one with more channels
        self.box.transponder(NS_NILE, 0x48, 0x1, 12561000, 27500000, 0, -70)
        self.box.transponder(NS_NILE, 0x1, 0x2A, 11137000, 27500000, 0, -70, system=1, modulation=2)
        self.box.transponder(NS_NILE, 0x9, 0x9, 3900000, 27500000, 0, -70)
        self.box.transponder(NS_ASTRA, 0x440, 0x1, 12168000, 29700000, 1, 192, system=1, modulation=2)
        for sid in range(3):
            self.box.channel(ref(0x100 + sid, 0x48, 0x1, NS_NILE), "N%d" % sid)
        self.box.channel(ref(0x200, 0x1, 0x2A, NS_NILE), "Q")
        for sid in range(5):
            self.box.channel(ref(0x300 + sid, 0x9, 0x9, NS_NILE), "C%d" % sid)
        self.box.channel(ref(0x2460, 0x440, 0x1, NS_ASTRA), "TF1")
        self.ctl = core._controller
        self.ctl.tuners = lambda: TUNERS
        self.ctl.sat_name = lambda p: {NILE: "Nilesat", ASTRA: "Astra"}.get(p, str(p))
        self.nav = FakeNav()
        self.ctl.session = types.SimpleNamespace(nav=self.nav)
        FakeResourceManager.busy = False
        boxstubs.sys.modules["Screens.Standby"].inStandby = None
        self.log = signallog.SignalLog(self.ctl)

    def tearDown(self):
        boxstubs.sys.modules["Screens.Standby"].inStandby = None
        self.box.close()

    def standby(self):
        s = FakeStandby()
        boxstubs.sys.modules["Screens.Standby"].inStandby = s
        return s

    def worker_says(self, *events):
        c = FakeContainer.last
        for ev in events:
            c.output(json.dumps(ev).encode() + b"\n")
        c.closed(0)


class References(Base):
    def test_busiest_ku_transponder_of_each_satellite_set_up(self):
        refs = signallog.references(signallog.ports_in_use(TUNERS), signallog._read_lamedb())
        self.assertEqual([(r["port"], r["orbital"], r["tsid"], r["onid"], r["channels"]) for r in refs],
                         [("A", NILE, 0x48, 0x1, 3), ("D", ASTRA, 0x440, 0x1, 1)])
        self.assertEqual(refs[1]["tp"], [12168000, 29700, 1, 1, 2])  # kHz, kS/s, V, DVB-S2, 8PSK

    def test_a_satellite_without_channels_has_no_reference(self):
        tuners = [{"slot": 0, "dvbs": True, "configMode": "simple", "ports": {"A": {"orbital": 130}}}]
        self.assertEqual(signallog.references(signallog.ports_in_use(tuners), signallog._read_lamedb()), [])


class Watching(Base):
    def play(self, lock=1):
        self.nav.service = types.SimpleNamespace(frontendInfo=lambda: FakeFrontendInfo(
            {"tuner_number": 0, "tuner_type": "DVB-S", "orbital_position": ASTRA, "frequency": 12168000}, lock=lock))
        self.nav.playing = types.SimpleNamespace(toString=lambda: ref(0x2460, 0x440, 0x1, NS_ASTRA))

    def test_reading_of_the_channel_being_watched(self):
        self.play()
        self.log.tick(1000.0)
        s = self.log.samples[-1]
        self.assertEqual((s["src"], s["orbital"], s["port"], s["lock"], s["q"], s["db"], s["freq"], s["tsid"], s["onid"]),
                         ("watch", ASTRA, "D", True, 73.2, 11.5, 12168, 0x440, 0x1))

    def test_no_lock_is_kept_without_quality(self):
        self.play(lock=0)
        self.log.tick(1000.0)
        self.assertEqual((self.log.samples[-1]["lock"], self.log.samples[-1]["q"]), (False, None))

    def test_nothing_playing_nothing_logged(self):
        self.log.tick(1000.0)
        self.assertEqual(self.log.samples, [])


class Probe(Base):
    def test_in_standby_the_worker_measures_each_reference(self):
        self.standby()
        self.log.tick()
        self.assertTrue(self.log.probing)
        self.assertTrue(FakeResourceManager.frontend.closed)
        self.assertIn("worker.py", FakeContainer.last.command)
        with open(signallog.JOB_FILE) as f:
            job = json.load(f)
        self.assertEqual((job["mode"], job["frontend"]), ("signal", 0))
        self.assertEqual([(c["port"], c["orbital"]) for c in job["checks"]], [("A", NILE), ("D", ASTRA)])
        self.worker_says({"event": "signal", "port": "A", "orbital": NILE, "locked": True, "snr": 61.0, "strength": 70.0, "tsid": 0x48, "onid": 1},
                         {"event": "signal", "port": "D", "orbital": ASTRA, "locked": False},
                         {"event": "done"})
        self.assertFalse(self.log.probing)
        self.assertFalse(FakeResourceManager.frontend.closed)
        a, d = self.log.samples
        self.assertEqual((a["src"], a["port"], a["lock"], a["q"], a["ok"]), ("probe", "A", True, 61.0, True))
        self.assertEqual((d["port"], d["lock"], d["q"], d["ok"]), ("D", False, None, False))
        with open(signallog.LOG_FILE) as f:  # written at the end of a probe
            self.assertEqual(len(f.readlines()), 2)

    def test_a_reading_from_another_network_is_not_ok(self):
        self.standby()
        self.log.tick()
        self.worker_says({"event": "signal", "port": "A", "orbital": NILE, "locked": True, "snr": 50.0, "tsid": 0x440, "onid": 1})
        self.assertEqual((self.log.samples[0]["lock"], self.log.samples[0]["ok"]), (True, False))

    def test_waits_for_the_interval(self):
        self.standby()
        self.log.tick()
        self.worker_says()
        FakeContainer.last = None
        self.log.tick()
        self.assertIsNone(FakeContainer.last)

    def test_never_while_a_job_a_stream_or_a_recording(self):
        self.standby()
        self.ctl.active_streams = 1
        self.assertIn("watched", self.log.blocked())
        self.ctl.active_streams = 0
        self.nav.RecordTimer.isRecording = lambda: True
        self.assertIn("recording", self.log.blocked())
        self.nav.RecordTimer.isRecording = lambda: False
        self.nav.RecordTimer.getNextRecordingTime = lambda: time.time() + 60
        self.assertIn("starts soon", self.log.blocked())
        FakeContainer.last = None
        self.log.tick()
        self.assertIsNone(FakeContainer.last)

    def test_not_in_standby_only_when_asked_and_live_tv_comes_back(self):
        self.log.tick()
        self.assertFalse(self.log.probing)
        self.nav.playing = types.SimpleNamespace(toString=lambda: "1:0:19:2460:440:1:C00000:0:0:0:")
        self.log.start_probe(manual=True)
        self.assertEqual(self.nav.stopped, 1)
        self.worker_says()
        self.assertFalse(self.log.probing)

    def test_leaving_standby_stops_the_probe_and_restarts_live_tv(self):
        screen = self.standby()
        self.log.tick()
        self.nav.playing = types.SimpleNamespace(toString=lambda: "1:0:19:2460:440:1:C00000:0:0:0:")
        boxstubs.sys.modules["Screens.Standby"].inStandby = None
        screen.close()
        self.assertTrue(FakeContainer.last.killed)
        self.assertFalse(self.log.probing)
        self.assertFalse(FakeResourceManager.frontend.closed)
        self.assertEqual(self.nav.played, [("1:0:19:2460:440:1:C00000:0:0:0:", True)])

    def test_jobs_wait_for_the_probe(self):
        self.standby()
        self.log.tick()
        with self.assertRaisesRegex(Busy, "being measured"):
            self.ctl._check_free()

    def test_busy_tuner_gives_no_reading(self):
        self.standby()
        FakeResourceManager.busy = True
        FakeContainer.last = None
        self.log.tick()
        self.assertIsNone(FakeContainer.last)
        self.assertFalse(self.log.probing)


class LogFile(Base):
    def test_readings_survive_a_restart_and_old_ones_go(self):
        now = time.time()
        self.log.add({"t": int(now - 20 * 86400), "src": "watch", "orbital": ASTRA, "lock": True, "q": 50.0})
        self.log.add({"t": int(now), "src": "watch", "orbital": ASTRA, "lock": True, "q": 60.0})
        self.log.flush(now)
        self.assertEqual([s["q"] for s in signallog.SignalLog(self.ctl).samples], [60.0])
        self.log._trim_day = "19700101"  # a new day: the file is rewritten without the old reading
        self.log.flush(now)
        with open(signallog.LOG_FILE) as f:
            self.assertEqual([json.loads(line)["q"] for line in f], [60.0])

    def test_a_broken_line_is_skipped(self):
        with open(signallog.LOG_FILE, "w") as f:
            f.write('{"t": %d, "q": 1}\nnot json\n' % int(time.time()))
        self.assertEqual(len(signallog.SignalLog(self.ctl).samples), 1)


class Api(Base):
    def call(self, method, path, args=None):
        req = Request(method, postpath=path.split("/"), args=args)
        return req, json.loads(web.Api().render(req))

    def test_summary_for_the_page(self):
        self.log.add({"t": int(time.time()) - 3 * 3600, "src": "watch", "orbital": ASTRA, "lock": True, "q": 60.0})
        self.log.add({"t": int(time.time()), "src": "watch", "orbital": ASTRA, "lock": True, "q": 61.0})
        req, data = self.call("GET", "signal", {"hours": "2"})
        self.assertEqual(req.code, 200)
        self.assertEqual([s["q"] for s in data["samples"]], [61.0])
        self.assertEqual([(s["label"], s["port"], s["freq"], s["pol"]) for s in data["satellites"]],
                         [("7.0°W", "A", 12561, "H"), ("19.2°E", "D", 12168, "V")])
        self.assertFalse(data["standby"])

    def test_measure_now(self):
        self.standby()
        req, data = self.call("POST", "signal/probe")
        self.assertEqual((req.code, data), (200, {"probing": True}))
        req, data = self.call("POST", "signal/probe")
        self.assertEqual(req.code, 409)


if __name__ == "__main__":
    unittest.main()
