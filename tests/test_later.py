"""core.Later (timers that also wake the web server's loop), and the stream relay's use of it."""
import unittest
from unittest import mock

from boxstubs import FakeBox
from BoxDeck import core, watch


class FakeRequest(object):
    def __init__(self):
        self.code, self.body, self.finished, self.startedWriting = 200, b"", False, False

    def notifyFinish(self):
        return mock.Mock()

    def setResponseCode(self, code):
        self.code = code

    def setHeader(self, *a):
        pass

    def write(self, data):
        self.startedWriting = True
        self.body += data

    def unregisterProducer(self):
        pass

    def finish(self):
        self.finished = True


class Timers(unittest.TestCase):
    def test_runs_once(self):
        calls = []
        t = core.Later(1.5, lambda: calls.append(1))
        self.assertIn(t, core.Later._pending)
        t._fire()
        t._fire()
        self.assertEqual(calls, [1])
        self.assertNotIn(t, core.Later._pending)

    def test_cancelled_even_when_already_on_its_way(self):
        calls = []
        t = core.Later(1, lambda: calls.append(1))
        t.cancel()
        t._run()
        t.cancel()
        self.assertEqual(calls, [])


class RelayEnds(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        self.request = FakeRequest()
        self.relay = watch.Relay(self.request, "1:0:19:1:1:0:DCA0000:0:0:0:", "raw")

    def test_no_picture_in_time(self):
        self.relay._connect()
        self.relay.watchdog._fire()
        self.assertEqual((self.request.code, self.request.finished), (504, True))

    def test_the_picture_stops_the_watchdog(self):
        self.relay._connect()
        self.relay.feed(b"G" * watch.PREBUFFER)
        self.relay.watchdog._fire()
        self.assertEqual((self.request.code, len(self.request.body), self.request.finished), (200, watch.PREBUFFER, False))
        self.relay.upstream_lost()
        self.assertEqual((self.request.code, len(self.request.body), self.request.finished), (200, watch.PREBUFFER, True))

    def test_a_stream_ending_without_a_picture_is_an_error(self):
        self.relay.feed(b"G")
        self.relay.upstream_lost()
        self.assertEqual((self.request.code, self.request.finished), (502, True))


class FakeNav(object):
    def __init__(self, ref=None, locked=True):
        self.ref, self.locked, self.calls = ref, locked, []

    def getCurrentlyPlayingServiceOrGroup(self):
        return self.ref and mock.Mock(toString=lambda: self.ref)

    def getCurrentService(self):
        return mock.Mock(frontendInfo=lambda: mock.Mock(getFrontendInfo=lambda what: self.locked))

    def stopService(self):
        self.calls.append("stop")

    def playService(self, ref):
        self.calls.append(ref)


class ChangingChannel(unittest.TestCase):
    A, B = "1:0:19:1:1:0:DCA0000:0:0:0:", "1:0:19:2:1:1:C00000:0:0:0:"

    def setUp(self):
        self.nav = FakeNav(self.A)
        self.ctl = mock.Mock(signal=None, active_streams=0)
        self.ctl.session.nav = self.nav
        patch = mock.patch.object(watch, "controller", lambda: self.ctl)
        patch.start()
        self.addCleanup(patch.stop)
        self.later = []
        patch = mock.patch.object(watch, "Later", lambda s, fn: self.later.append(fn) or mock.Mock())
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(watch._open.clear)

    def relay(self, ref):
        r = watch.Relay(FakeRequest(), ref, "hd")
        r.start()
        return r

    def test_already_on_the_channel(self):
        self.relay(self.A)
        self.assertEqual((self.nav.calls, self.ctl.active_streams), ([], 1))

    def test_on_the_channel_without_a_signal_plays_it_again(self):
        self.nav.locked = False
        self.relay(self.A)
        self.assertEqual(self.nav.calls, ["stop", self.A])

    def test_waits_for_the_previous_stream_to_end(self):
        old = self.relay(self.A)
        self.later.clear()
        self.relay(self.B)
        self.assertEqual((self.nav.calls, self.ctl.active_streams), ([], 1))
        self.later.pop()()
        self.assertEqual(self.nav.calls, [])  # still there
        old._client_gone(None)
        self.later.pop()()
        self.assertEqual((self.nav.calls, self.ctl.active_streams, len(watch._open)), ([self.B], 1, 1))

    def test_streams_once_locked(self):
        r = self.relay(self.B)
        self.nav.ref, self.nav.locked = self.B, False
        with mock.patch.object(r, "_connect") as connect:
            self.later.pop(0)()
            self.assertFalse(connect.called)
            self.nav.locked = True
            self.later.pop(0)()
            self.assertTrue(connect.called)
        self.assertEqual((self.nav.calls, self.later), ([self.B], []))

    def test_without_a_lock_plays_again_once_then_streams_anyway(self):
        r = self.relay(self.B)
        self.nav.ref, self.nav.locked = self.B, False
        with mock.patch.object(r, "_connect") as connect:
            while self.later:
                self.assertFalse(connect.called)
                self.later.pop(0)()
        self.assertEqual((self.nav.calls, connect.call_count), ([self.B, "stop", self.B], 1))

    def test_not_for_ever(self):  # another viewer, who stays
        self.relay(self.A)
        self.later.clear()
        self.relay(self.B)
        for _ in range(watch.LEAVE_STEPS):
            self.assertEqual(self.nav.calls, [])
            self.later.pop()()
        self.assertEqual(self.nav.calls, [self.B])

    def test_left_while_waiting(self):
        self.relay(self.A)
        self.later.clear()
        new = self.relay(self.B)
        new._client_gone(None)
        self.later.pop()()
        self.assertEqual((self.nav.calls, self.ctl.active_streams), ([], 1))


if __name__ == "__main__":
    unittest.main()
