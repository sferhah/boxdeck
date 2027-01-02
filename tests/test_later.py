"""core.Later (timers that also wake the web server's loop), and the stream relay's use of it."""
import os
import socket
import types
import unittest
from unittest import mock
from urllib.parse import unquote

from boxstubs import FakeBox
from BoxDeck import core, watch, web
from test_watchlog import packet, stream


class FakeRequest(object):
    def __init__(self):
        self.code, self.body, self.finished, self.startedWriting = 200, b"", False, False

    def notifyFinish(self):
        return mock.Mock()

    def getHeader(self, name):
        return None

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


class SoftcamRelay(unittest.TestCase):
    LISTED, OTHER = "1:0:19:6C:C:85:C00000:0:0:0:", "1:0:19:1:1:0:DCA0000:0:0:0:"

    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        with open(os.path.join(core.E2DIR, watch.SOFTCAM_LIST), "w") as f:
            f.write("# a remark\n\n1:0:19:6c:C:85:c00000:0:0:0:\n")
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.server.close)
        self.port = self.server.getsockname()[1]

    def asked(self, ref, quality, url=(127, 0, 0, 1)):
        """(host, port, what is asked for) of the connection made for a stream."""
        misc = types.SimpleNamespace(softcam_streamrelay_url=types.SimpleNamespace(value=url),
                                     softcam_streamrelay_port=types.SimpleNamespace(value=self.port))
        relay = watch.Relay(FakeRequest(), ref, quality)
        with mock.patch.object(watch.config, "misc", misc, create=True), mock.patch.object(watch.reactor, "connectTCP", create=True) as connect:
            relay._connect()
        return (*connect.call_args[0][:2], relay.path.decode())

    def test_the_encoder_reads_a_listed_channel_there(self):
        for url in ([127, 0, 0, 1], "127.0.0.1"):  # the setting's two kinds
            host, port, path = self.asked(self.LISTED, "hd", url)
            self.assertEqual((host, port), ("127.0.0.1", 8001))
            ref, params = path[1:].split("?", 1)
            self.assertEqual(unquote(ref), self.LISTED + "http%%3A//127.0.0.1%%3A%d/%s:x" % (self.port, self.LISTED.replace(":", "%3A")))
            self.assertTrue(params.startswith("bitrate="))

    def test_as_broadcast_straight_from_it(self):
        self.assertEqual(self.asked(self.LISTED, "raw"), ("127.0.0.1", self.port, "/" + self.LISTED))

    def test_both_kinds_of_line_ends(self):
        """The relay's are \\n alone; the picture's own bytes are never taken for the end of the head."""
        for end in (b"\n", b"\r\n"):
            for cut in (5, 24, 200):
                relay = watch.Relay(FakeRequest(), self.LISTED, "raw")
                up = watch._Upstream(relay)
                up.transport = relay.upstream = mock.Mock()
                body = b"G\r\n\r\nG\n\nG"
                data = end.join([b"HTTP/1.0 200 OK", b"Connection: Close", b"", body])
                up.dataReceived(data[:cut])
                up.dataReceived(data[cut:])
                self.assertEqual(b"".join(relay.prebuf), body, (end, cut))

    def test_the_stream_server_for_the_others(self):
        self.assertEqual(self.asked(self.OTHER, "raw"), ("127.0.0.1", 8001, "/" + self.OTHER))
        os.remove(os.path.join(core.E2DIR, watch.SOFTCAM_LIST))
        self.assertEqual(self.asked(self.LISTED, "raw"), ("127.0.0.1", 8001, "/" + self.LISTED))

    def test_the_stream_server_when_it_does_not_answer(self):
        self.server.close()
        watch.watchlog._steps.clear()
        host, port, path = self.asked(self.LISTED, "hd")
        self.assertEqual((host, port, path.split("?")[0]), ("127.0.0.1", 8001, "/" + self.LISTED))
        self.assertIn("stream relay doesn't answer", watch.watchlog._steps[-1])

    def test_an_image_without_its_settings(self):
        with mock.patch.object(watch.config, "misc", types.SimpleNamespace(), create=True), \
                mock.patch.object(watch.socket, "create_connection") as connect:
            self.assertEqual(watch.softcam_relay(self.LISTED), ("127.0.0.1", 17999))
        self.assertTrue(connect.return_value.close.called)


class FakeNav(object):  # what the TV is on
    def __init__(self, ref=None, locked=True):
        self.ref, self.locked, self.calls = ref, locked, []
        self.width = -1  # of the TV's picture

    def getCurrentlyPlayingServiceOrGroup(self):
        return self.ref and mock.Mock(toString=lambda: self.ref)

    def getCurrentService(self):
        return mock.Mock(frontendInfo=lambda: mock.Mock(getFrontendInfo=lambda what: self.locked),
                         info=lambda: mock.Mock(getInfo=lambda what: self.width))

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
        # free: a tuner for it beside the TV's channel; freed: one if the TV leaves its own
        patch = mock.patch.object(watch, "_playable", lambda ref, leaving="": self.free or (self.freed if leaving else False))
        self.free, self.freed = False, True
        patch.start()
        self.addCleanup(patch.stop)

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

    def test_a_browser_that_left_while_the_line_was_slow(self):
        """Its HTTPS session has ended, the connection never closes and nothing says so: the tuner is given back all the same."""
        old = self.relay(self.A)
        old.flowing, old.upstream = True, mock.Mock()
        link = mock.Mock(disconnecting=False)
        old.request.transport = mock.Mock(transport=link)
        old.feed(b"x")
        self.assertEqual((old.request.body, old.closed, link.abortConnection.called), (b"x", False, False))
        link.disconnecting = True
        old.feed(b"y")
        self.assertEqual((old.request.body, old.closed, link.abortConnection.call_count), (b"x", True, 1))
        self.assertEqual((old.upstream.loseConnection.called, self.ctl.active_streams, len(watch._open)), (True, 0, 0))
        old._client_gone(None)  # the web server says so after all
        self.assertEqual(self.ctl.active_streams, 0)

    def test_a_page_has_one_stream(self):
        """What a page opened before ends when it asks for more; another page's stream, and one that says nothing, go on."""
        self.addCleanup(core._last_stream.clear)
        me, other = "a" * 32, "b" * 32

        def ask(said, ref=self.A):
            r = self.relay(ref)
            r.request.getHeader = lambda name: said.encode() if name == b"x-viewer" else None
            return r, core.only_stream(r.request, r)
        theirs, silent, wrong = ask(other + "-1")[0], ask("")[0], ask("x-1")[0]
        first, _ = ask(me + "-1")
        third, _ = ask(me + "-3")
        self.assertEqual((first.closed, first.request.finished, third.closed), (True, True, False))
        self.assertEqual(ask(me + "-2")[1], False)  # it was overtaken on its way
        self.assertFalse(third.closed)
        self.assertTrue(core.only_stream(mock.Mock(getHeader=lambda name: (me + "-4").encode())))  # asks what an IPTV entry is
        self.assertEqual([r.closed for r in (third, theirs, silent, wrong)], [True, False, False, False])
        for n in range(core.MAX_VIEWERS):
            core.only_stream(mock.Mock(getHeader=lambda name: b"%032x-1" % n))
        self.assertEqual(len(core._last_stream), core.MAX_VIEWERS)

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

    def test_a_tuner_another_viewer_keeps(self):
        """The TV isn't switched for nothing: it would lose its picture, and the new viewer would get none."""
        for zap in ("always", "smart"):
            with self.subTest(zap=zap):
                self.mode(zap)
                self.freed = False
                old = self.relay(self.A)
                self.later.clear()
                new = self.relay(self.B)
                for _ in range(watch.LEAVE_STEPS):
                    self.assertFalse(new.closed)  # the other stream may be about to end
                    self.later.pop()()
                self.assertEqual((self.nav.calls, new.request.code, new.request.finished), ([], 429, True))
                self.assertEqual((new.request.body.decode(), old.closed, len(watch._open)), (watch.HELD, False, 1))
                self.freed = None  # Enigma2 can't tell: tried, as before
                self.later.clear()
                self.relay(self.B)
                while not self.nav.calls:
                    self.later.pop()()
                self.assertEqual(self.nav.calls, [self.B])
                self.nav.calls.clear()
                watch._open.clear()

    def test_without_another_viewer_the_tv_is_switched_whatever_enigma2_says(self):
        self.freed = False
        self.relay(self.B)
        self.assertEqual(self.nav.calls, [self.B])

    def test_left_while_waiting(self):
        self.relay(self.A)
        self.later.clear()
        new = self.relay(self.B)
        new._client_gone(None)
        self.later.pop()()
        self.assertEqual((self.nav.calls, self.ctl.active_streams), ([], 1))

    def test_a_free_tuner_leaves_the_tv_alone(self):
        self.free = True
        r = self.relay(self.B)
        r.feed(b"G" * watch.PREBUFFER)
        r.upstream_lost()
        self.assertEqual((self.nav.calls, r.request.code, r.request.finished), ([], 200, True))
        self.assertEqual((self.ctl.active_streams, len(watch._open)), (0, 0))

    def test_no_picture_beside_the_tv_leaves_it_alone(self):
        """Always zap is suggested, whatever came: nothing, a little, or all but the picture; and if the stream ends."""
        sound = stream(0x1B)[:376] + packet(0x101) * 9
        self.assertEqual(watch.watchlog.lacks(sound), {"video"})
        for zap in ("smart", "never"):
            self.mode(zap)
            for ending in ("_no_picture", "upstream_lost"):
                for came in (b"", b"G", sound, self.ENCRYPTED):
                    with self.subTest(zap=zap, ending=ending, came=len(came)):
                        self.free = True
                        r = self.relay(self.B)
                        r.feed(came)
                        getattr(r, ending)()
                        self.assertEqual((r.request.code, r.request.finished, self.nav.calls), (428, True, []))
                        self.assertIn("Always zap", r.request.body.decode())
                        self.assertEqual((self.ctl.active_streams, len(watch._open)), (0, 0))

    def mode(self, zap):
        patch = mock.patch.object(watch.auth, "settings", lambda: {"zap": zap})
        patch.start()
        self.addCleanup(patch.stop)

    def test_always_switches_even_with_a_free_tuner(self):
        self.mode("always")
        self.free = True
        self.relay(self.B)
        self.assertEqual(self.nav.calls, [self.B])

    def test_an_image_that_fails_to_switch(self):
        """Beside the TV's channel if a tuner can, else a proper error; the reason is in the log. Never tried in a loop."""
        self.mode("always")
        self.nav.playService = mock.Mock(side_effect=AttributeError("no such setting"))
        for self.free in (True, False):
            with self.subTest(free=self.free):
                watch.watchlog._steps.clear()
                self.nav.playService.reset_mock()
                r = self.relay(self.B)
                if self.free:
                    self.assertEqual((r.apart, r.closed), (True, False))
                    r.upstream_lost()  # nothing came
                self.assertEqual((r.request.code, r.request.finished, self.nav.playService.call_count), (502, True, 1))
                self.assertRegex("\n".join(watch.watchlog._steps), r"failed to switch: AttributeError\('no such setting'\) at \S+:\d+ \(\w+\)")
                self.assertEqual((self.ctl.active_streams, len(watch._open)), (0, 0))

    def test_an_image_that_fails_the_second_time(self):
        self.relay(self.B)
        self.nav.ref, self.nav.locked = self.B, False
        self.nav.stopService = mock.Mock(side_effect=RuntimeError)
        while self.later:
            self.later.pop(0)()
        self.assertEqual((self.ctl.active_streams, len(watch._open)), (0, 0))

    def test_any_other_error_is_told_too(self):
        request = FakeRequest()
        ctl = mock.Mock(busy=lambda: False, _classify=lambda ref: ("dvb", (1,)))
        with mock.patch.object(web, "get_controller", lambda: ctl), mock.patch.object(watch, "_tuned", side_effect=KeyError("x")):
            web.start_stream(request, self.B, "hd")
        self.assertEqual((request.code, request.finished), (502, True))
        self.assertIn("failed: KeyError('x')", watch.watchlog._steps[-2])

    def test_never_refuses_without_a_free_tuner(self):
        self.mode("never")
        r = self.relay(self.B)
        while self.later:
            self.assertFalse(r.closed)
            self.later.pop(0)()
        self.assertEqual((self.nav.calls, r.request.code, r.request.finished), ([], 423, True))
        self.assertEqual((self.ctl.active_streams, len(watch._open)), (0, 0))

    def test_never_takes_a_tuner_freed_meanwhile(self):
        self.mode("never")
        r = self.relay(self.B)
        self.free = True
        with mock.patch.object(r, "_connect") as connect:
            self.later.pop(0)()
        self.assertEqual((self.nav.calls, connect.call_count, self.later), ([], 1, []))

    def test_never_doesnt_switch_after_a_stream_without_a_picture(self):
        self.mode("never")
        self.free = True
        r = self.relay(self.B)
        r._no_picture()
        self.assertEqual((self.nav.calls, r.request.code, r.request.finished), ([], 428, True))

    def test_never_still_plays_the_tvs_own_channel(self):
        self.mode("never")
        self.nav.locked = False
        self.relay(self.A)
        self.assertEqual(self.nav.calls, ["stop", self.A])

    ENCRYPTED = stream(0x1B, scrambled=8) * (watch.PREBUFFER // 1880 + 1)

    def test_no_picture_though_the_tv_has_it_is_told_apart(self):
        for width, code in ((1920, 424), (-1, 504)):
            for came in (b"G", self.ENCRYPTED):
                with self.subTest(width=width, came=len(came)):
                    self.nav.width = width
                    r = self.relay(self.A)
                    r.feed(came)
                    r._no_picture()
                    self.assertEqual((r.request.code, r.request.finished, self.nav.calls), (code, True, []))
                    self.assertEqual(r.request.body.startswith(b"The TV shows this channel"), code == 424)

    def test_the_tvs_picture_of_another_channel_says_nothing(self):
        self.mode("never")
        self.free, self.nav.width = True, 1920
        r = self.relay(self.B)
        r._no_picture()
        self.assertEqual(r.request.code, 428)
        self.assertIn("Always zap", r.request.body.decode())

    def test_always_zap_isnt_suggested_to_who_has_it(self):
        self.mode("always")
        self.free = True
        self.nav.playService = mock.Mock(side_effect=RuntimeError)  # so beside the TV's channel after all
        r = self.relay(self.B)
        self.assertTrue(r.apart)
        r.feed(self.ENCRYPTED)
        r._no_picture()
        self.assertEqual(r.request.code, 504)

    def test_the_wrong_key_from_the_softcams_relay_then_the_stream_server(self):
        wrong = stream(0x1B, begins=False) * (watch.PREBUFFER // 1880 + 1)
        with mock.patch.object(watch, "softcam_relay", lambda ref: ("127.0.0.1", 17999)), \
                mock.patch.object(watch.reactor, "connectTCP", create=True) as connect:
            r = watch.Relay(FakeRequest(), self.A, "raw")
            r.start()
            r.feed(wrong)
            r._no_picture()
            self.assertEqual((self.asked(connect), r.closed, r.unseen, r.wrong_key), (["relay", "server"], False, False, False))
            r.feed(self.ENCRYPTED)
            r._no_picture()
        self.assertEqual((r.request.code, r.request.finished), (504, True))

    def test_a_picture_that_comes_a_little_later_plays(self):
        r = self.relay(self.A)
        r.feed(self.ENCRYPTED)
        clear = stream(0x1B) * (watch.PREBUFFER // 1880 + 1)
        r.feed(clear)
        r._no_picture()  # too late to matter
        self.assertEqual((r.request.code, r.request.finished, r.request.body == clear), (200, False, True))
    def asked(self, connect):
        """Of each connection made: from the softcam's relay or not."""
        return ["relay" if c[0][1] == 17999 else "server" for c in connect.call_args_list]

    def test_the_softcams_relay_gives_nothing_so_the_stream_server_is_asked_once(self):
        for ending in ("_no_picture", "upstream_lost"):
            with self.subTest(ending), mock.patch.object(watch, "softcam_relay", lambda ref: ("127.0.0.1", 17999)), \
                    mock.patch.object(watch.reactor, "connectTCP", create=True) as connect:
                r = watch.Relay(FakeRequest(), self.A, "raw")
                r.start()
                old = r.upstream = mock.Mock()
                r.feed(b"G")
                getattr(r, ending)()
                self.assertEqual((self.asked(connect), old.loseConnection.called, r.prebuf_len, r.closed), (["relay", "server"], True, 0, False))
                getattr(r, ending)()
                self.assertEqual((self.asked(connect), r.request.finished), (["relay", "server"], True))
                self.assertIn(r.request.code, (502, 504))
                self.assertEqual((self.nav.calls, self.ctl.active_streams, len(watch._open)), ([], 0, 0))

    def test_beside_the_tv_the_relay_then_the_stream_server(self):
        self.free = True
        with mock.patch.object(watch, "softcam_relay", lambda ref: ("127.0.0.1", 17999)), \
                mock.patch.object(watch.reactor, "connectTCP", create=True) as connect:
            r = watch.Relay(FakeRequest(), self.B, "raw")
            r.start()
            r._no_picture()
            self.assertEqual((self.asked(connect), r.closed), (["relay", "server"], False))
            r._no_picture()
        self.assertEqual((self.nav.calls, self.asked(connect), r.request.code), ([], ["relay", "server"], 428))

    def test_a_refused_conversion_says_whether_there_is_an_encoder(self):
        for quality, status, found, code in (("hd", b"409 Conflict", [], 501), ("hd", b"409 Conflict", ["/dev/encoder0"], 503),
                                             ("raw", b"409 Conflict", [], 502), ("hd", b"400 Bad Request", [], 502)):
            with self.subTest(quality=quality, status=status, found=found), mock.patch.object(watch.watchlog, "encoders", lambda: found):
                r = watch.Relay(FakeRequest(), self.A, quality)
                r.start()
                up = watch._Upstream(r)
                up.transport = r.upstream = mock.Mock()
                up.dataReceived(b"HTTP/1.0 " + status + b"\r\nConnection: Close\r\n\r\nEncoder busy\r\n")
                self.assertEqual((r.request.code, r.request.finished, self.ctl.active_streams), (code, True, 0))

    def test_a_given_up_connection_says_nothing_more(self):
        self.free = True
        r = self.relay(self.B)
        up = watch._Upstream(r)
        up.transport = mock.Mock()
        r.upstream = mock.Mock()  # the next one
        up.dataReceived(b"HTTP/1.0 200 OK\r\n\r\nG")
        up.connectionLost(None)
        self.assertEqual((r.prebuf_len, r.closed, self.nav.calls), (0, False, []))


class ZapSetting(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)

    def ask(self, method, **body):
        return web.Api().dispatch(core.controller(), method, "settings", body)

    def test_smart_unless_chosen_and_kept(self):
        self.assertEqual(self.ask("GET"), {"zap": "smart"})
        for zap in ("never", "always", "smart"):
            self.assertEqual(self.ask("POST", zap=zap), {"zap": zap})
            self.assertEqual(self.ask("GET"), {"zap": zap})
        self.ask("POST", zap="never")
        watch.auth.save_settings(lan_login=False)  # another setting keeps it
        self.assertEqual(self.ask("GET"), {"zap": "never"})

    def test_nothing_else(self):
        for zap in (None, "", "often", ["never"]):
            with self.assertRaises(ValueError):
                self.ask("POST", zap=zap)


class Reachable(unittest.TestCase):
    def test_enigma2_decides(self):
        for answer, expected in ((1, True), (0, False)):
            info = mock.Mock(isPlayable=lambda ref, ignore: answer)
            with mock.patch.object(watch, "eServiceCenter", mock.Mock(getInstance=lambda: mock.Mock(info=lambda ref: info))), \
                    mock.patch.object(watch, "eServiceReference", lambda *a: a):
                self.assertIs(watch._reachable("1:0:1:1:1:1:1:0:0:0:"), expected)

    def test_the_tvs_channel_can_be_counted_as_left(self):
        info = mock.Mock()
        with mock.patch.object(watch, "eServiceCenter", mock.Mock(getInstance=lambda: mock.Mock(info=lambda ref: info))), \
                mock.patch.object(watch, "eServiceReference", lambda *a: a):
            watch._playable("new", "tv")
            watch._playable("new")
        self.assertEqual([c[0] for c in info.isPlayable.call_args_list], [(("new",), ("tv",)), (("new",), ())])

    def test_unknown_means_no(self):
        with mock.patch.object(watch, "eServiceCenter", mock.Mock(getInstance=mock.Mock(side_effect=RuntimeError))):
            self.assertFalse(watch._reachable("1:0:1:1:1:1:1:0:0:0:"))
            self.assertIsNone(watch._playable("1:0:1:1:1:1:1:0:0:0:", "1:0:1:2:1:1:1:0:0:0:"))


if __name__ == "__main__":
    unittest.main()
