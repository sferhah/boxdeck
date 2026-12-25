"""The channel scan of several satellites on one tuner: the next one waits until the tuner is free."""
import types
import unittest
from unittest import mock

import boxstubs
from boxstubs import FakeBox
from BoxDeck import core

SATS = [(3530, "Nilesat"), (192, "Astra")]


class Signal(list):
    def get(self):
        return self


class FakeScan(object):
    """eComponentScan stand-in: can't start while the tuner is held, by the scan before for instance."""
    scanNetworkSearch, scanRemoveServices, scanDontRemoveUnscanned, scanOnlyFree = 1, 2, 4, 8
    held = False
    all = []

    def __init__(self):
        self.newService, self.statusChanged, self.initial = Signal(), Signal(), []
        self.done, self.error = False, 0
        FakeScan.all.append(self)

    def addInitial(self, tp):
        self.initial.append(tp)

    def start(self, slot, flags, network):
        if FakeScan.held:
            return -2
        FakeScan.held = True
        return 0

    def isDone(self):
        return self.done

    def getError(self):
        return self.error

    def getNumServices(self):
        return 700

    def finish(self, error=0):  # the tuner is still held while this runs
        self.done, self.error = True, error
        for cb in list(self.statusChanged):
            cb()


class Timer(object):
    """eTimer stand-in; fire() is its time coming."""

    def __init__(self):
        self.callback, self.due = [], None

    def start(self, ms, once=False):
        self.due = ms

    def stop(self):
        self.due = None

    def fire(self):
        assert self.due is not None
        self.due = None
        for cb in self.callback:
            cb()


class Scan(unittest.TestCase):
    def setUp(self):
        self.saved = []
        nav = types.SimpleNamespace(RecordTimer=None, getCurrentlyPlayingServiceOrGroup=lambda: None, stopService=lambda: None)
        nims = types.SimpleNamespace(satList=SATS, getSatListForNim=lambda slot: SATS,
                                     nim_slots=[types.SimpleNamespace(slot=0, isCompatible=lambda kind: True)])
        setup = types.SimpleNamespace(getInitialTransponderList=lambda tlist, pos: tlist.append(pos))
        db = types.SimpleNamespace(getInstance=lambda: types.SimpleNamespace(saveServicelist=lambda: self.saved.append(1)))
        for p in (mock.patch.object(core, "eComponentScan", FakeScan), mock.patch.object(core, "eTimer", Timer),
                  mock.patch.object(core, "nimmanager", nims), mock.patch.object(core, "eDVBDB", db),
                  mock.patch.dict(boxstubs.sys.modules, {"Screens.ScanSetup": setup})):
            p.start()
            self.addCleanup(p.stop)
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        FakeScan.held, FakeScan.all = False, []
        self.c = core.controller()
        self.c.session = types.SimpleNamespace(nav=nav)
        self.job = self.c.start_scan(positions=[3530, 192])

    def test_the_second_satellite_waits_for_the_tuner(self):
        first = FakeScan.all[0]
        first.finish()
        self.assertEqual((self.job.state, len(FakeScan.all)), ("running", 1))  # not from the first one's callback
        self.c._scan_timer.fire()  # still held
        self.assertEqual(self.job.state, "running")
        FakeScan.held = False
        self.c._scan_timer.fire()
        second = FakeScan.all[-1]
        self.assertEqual((first.initial, second.initial), ([3530], [192]))
        self.assertIsNone(self.c._scan_timer.due)
        second.finish()
        self.assertEqual((self.job.state, self.job.result["services"], self.saved), ("done", 1400, [1]))

    def test_a_tuner_that_stays_busy_ends_it_and_keeps_what_was_found(self):
        FakeScan.all[0].finish()
        for _ in range(10):
            self.c._scan_timer.fire()
        self.assertIsNone(self.c._scan_timer.due)
        self.assertEqual((self.job.state, self.job.message, self.saved),
                         ("error", "The scan of %s failed to start" % core.pos_label(192), [1]))

    def test_an_error_keeps_what_was_found(self):
        FakeScan.all[0].finish(error=3)
        self.assertEqual((self.job.state, self.saved), ("error", [1]))

    def test_cancelled_between_two_satellites(self):
        FakeScan.all[0].finish()
        self.assertTrue(self.c.cancel())
        self.assertIsNone(self.c._scan_timer.due)
        self.assertEqual((self.job.state, len(FakeScan.all)), ("cancelled", 1))


if __name__ == "__main__":
    unittest.main()