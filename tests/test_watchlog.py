"""watchlog.py: what a stream holds, and the receiver's half of the Watch page's log."""
import os
import tempfile
import unittest
from unittest import mock

from boxstubs import FakeBox
from BoxDeck import core, watch, watchlog


def packet(pid, section=b"", scrambled=False):
    head = bytes([0x47, 0x40 | pid >> 8, pid & 255, (0x80 if scrambled else 0) | 0x10])
    return (head + b"\0" + section).ljust(188, b"\xff")


def picture(scrambled=False, begins=True, pid=0x100):
    """A packet of video: a picture begins in it, or what the wrong key makes of that."""
    return packet(pid, b"\0\1\xe0" if begins else b"\x5a\xc3\x99", scrambled)


def table(kind, body):
    return bytes([kind, 0xB0 | len(body) + 9 >> 8, len(body) + 9 & 255]) + b"\0\1\xc1\0\0" + body + b"CRC!"


def stream(*kinds, scrambled=0, begins=True):
    """Its tables (each kind: a type, or a type and its descriptor), and a picture's packets."""
    entries = b"".join(bytes([k, 0xE1, 0, 0xF0, 0]) if isinstance(k, int) else bytes([k[0], 0xE1, 0, 0xF0, 3, k[1], 1, 0]) for k in kinds)
    pat = table(0, b"\0\0\xe0\x10" + b"\0\1\xe1\x23")  # the network's table first, then the programme
    pmt = table(2, b"\xe1\0\xf0\0" + entries)
    return packet(0, pat) + packet(0x123, pmt) + b"".join(picture(i < scrambled, begins) for i in range(8))


class Contents(unittest.TestCase):
    def test_transcoded_and_broadcast(self):
        self.assertEqual(watchlog.contents(stream(0x1B, 0x0F)), "H.264 video, AAC audio")
        self.assertEqual(watchlog.contents(stream(2, 3, (6, 0x6A), (6, 0x56), 0x99)),
                         "MPEG-2 video, MP2 audio, AC-3 audio, teletext, type 153")

    def test_starting_inside_a_packet(self):
        self.assertEqual(watchlog.contents(b"\1\2\3" + stream(0x24)), "H.265 video")

    def test_encrypted(self):
        self.assertEqual(watchlog.contents(stream(0x1B, scrambled=5)), "H.264 video, 50 % of it encrypted")

    def test_the_right_channel_of_the_frequency(self):
        pat = table(0, b"\0\1\xe1\x23" + b"\x24\x68\xe1\x24")
        maps = [packet(p, table(2, b"\xe1\0\xf0\0" + bytes([k, 0xE1, 0, 0xF0, 0]))) for p, k in ((0x123, 2), (0x124, 0x1B))]
        data = packet(0, pat) + b"".join(maps) + packet(0x100) * 4
        self.assertEqual(watchlog.contents(data, "1:0:19:2468:440:1:C00000:0:0:0:"), "H.264 video")
        self.assertEqual(watchlog.contents(data, "1:0:19:1:440:1:C00000:0:0:0:"), "MPEG-2 video")

    @staticmethod
    def long_list(*kinds):
        """A channel many cards open: its list says so first, and goes on in other packets."""
        section = table(2, b"\xe1\0\xf2\x20" + b"\x09\x0f" * 272 + b"".join(bytes([k, 0xE1, i, 0xF0, 0]) for i, k in enumerate(kinds)))
        rest = [section[i:i + 184] for i in range(183, len(section), 184)]
        return [packet(0, table(0, b"\0\1\xe1\x23")), packet(0x123, section[:183])] + [
            (bytes([0x47, 1, 0x23, 0x10]) + r).ljust(188, b"\xff") for r in rest]

    def test_a_list_longer_than_a_packet(self):
        lists = self.long_list(0x24, 0x0F)
        self.assertEqual(len(lists), 5)
        mixed = b"".join(p + picture() for p in lists)
        for data in (b"".join(lists) + picture() * 4, mixed):
            self.assertEqual(watchlog.contents(data), "H.265 video, AAC audio")
        self.assertEqual(watchlog.lacks(b"".join(lists) + picture(begins=False) * 4), {"video", "key", "audio"})
        for cut in range(0, len(mixed), 47):
            self.assertNotIn("unreadable", watchlog.contents(mixed[:cut]))
            self.assertNotIn("unreadable", watchlog.contents(mixed[:cut] + b"\xff\xff\xff" + mixed[cut + 3:]))

    def test_what_it_lacks(self):
        def made(video, sound, listed=(0x1B, 0x0F), tables=True):  # packets of each: (clear, encrypted)
            entries = b"".join(bytes([k, 0xE1, i, 0xF0, 0]) for i, k in enumerate(listed))
            maps = packet(0, table(0, b"\0\1\xe1\x23")) + packet(0x123, table(2, b"\xe1\0\xf0\0" + entries)) if tables else b""
            return maps + b"".join(picture(n >= clear, pid=0x100 + i) for i, (clear, locked) in enumerate((video, sound)) for n in range(clear + locked))
        for data, expected in ((made((9, 0), (2, 0)), set()), (made((1, 9), (2, 0)), set()), (made((0, 9), (2, 0)), {"video"}),
                               (made((0, 0), (9, 0)), {"video"}), (made((9, 0), (0, 0)), {"audio"}), (made((0, 9), (0, 9)), {"video", "audio"}),
                               (made((9, 0), (0, 0), (3,)), set()),  # a radio channel: no picture is said to be there
                               (made((9, 0), (0, 0), (0x1B,)), set()),  # nor a sound
                               (made((1, 9), (0, 0), tables=False), {"video"}), (made((9, 1), (0, 0), tables=False), set()),
                               (b"", set()), (b"<html>" * 400, set())):
            self.assertEqual(watchlog.lacks(data), expected)

    def test_what_the_wrong_key_gives_isnt_a_picture(self):
        wrong, lists = stream(0x1B, begins=False), stream(0x1B)[:376]
        on = bytearray(picture())  # the picture goes on in it
        on[1] &= 0xBF
        filled = bytes([0x47, 0x41, 0, 0x30, 7]) + b"\0" + b"\xff" * 6 + b"\0\0\1\xe0" + b"\x11" * 172
        short = bytes([0x47, 0x41, 0, 0x30, 181]) + b"\xff" * 181 + b"\0\0"  # too little of it to tell
        self.assertEqual({len(filled), len(short)}, {188})
        for data, expected in ((wrong, {"video", "key"}), (wrong + picture(), set()),  # one that is right is enough
                               (stream(0x1B, scrambled=7, begins=False), {"video", "key"}), (stream(0x1B, scrambled=8, begins=False), {"video"}),
                               (lists + bytes(on) * 8, {"start"}), (lists + bytes(on) * 8 + filled, set()), (lists + short * 8, {"start"}),
                               (wrong[376:], {"video", "key"}), (bytes(on) * 8, {"start"}),  # without a list
                               (packet(0x12, b"\x4e") + picture() * 8, set()), (packet(0x12, b"\x4e") + picture(begins=False) * 8, {"video", "key"}),
                               (b"\1\2\3" + wrong, {"video", "key"}), (b"\1\2\3" + stream(0x1B), set())):
            self.assertEqual(watchlog.lacks(data), expected)

    def test_anything_else_never_fails(self):
        self.assertEqual(watchlog.contents(b""), "nothing")
        self.assertIn("not MPEG-TS", watchlog.contents(b"<html>" * 400))
        self.assertIn("no list", watchlog.contents(packet(0x100) * 8))
        whole = stream(2, (6, 0x6A))
        for cut in range(0, 376):  # damaged anywhere in its tables
            self.assertNotIn("unreadable", watchlog.contents(whole[:cut] + b"\xff\xff\xff" + whole[cut + 3:]))


class Relayed(unittest.TestCase):
    def test_nothing_is_sent_until_the_picture_is_clear(self):
        relay = watch.Relay(mock.Mock(transport=None), "1:0:19:1:440:1:C00000:0:0:0:", "raw")
        locked, clear = stream(0x1B, scrambled=8), stream(0x1B)
        for _ in range(3):
            relay.feed(locked * (watch.PREBUFFER // len(locked) + 1))
            self.assertEqual((relay.flowing, relay.prebuf), (False, []))  # not kept in memory
        self.assertRegex(watchlog._steps[-1], "no picture in it so far: H.264 video, .* encrypted")
        relay.feed(clear * (watch.PREBUFFER // len(clear) + 1))
        self.assertTrue(relay.flowing)

    def test_what_the_wrong_key_gives_is_never_sent(self):
        """Encrypted at first, as from the softcam's relay, then called clear. Said once in the log."""
        relay = watch.Relay(mock.Mock(transport=None), "1:0:19:1:440:1:C00000:0:0:0:", "raw")
        watchlog._steps.clear()
        for data in (stream(0x1B, scrambled=8), *[stream(0x1B, begins=False)] * 3):
            relay.feed(data * (watch.PREBUFFER // len(data) + 1))
            self.assertEqual((relay.flowing, relay.prebuf), (False, []))
        self.assertEqual([s.endswith("wrong key") for s in watchlog._steps], [False, True])
        relay.feed(stream(0x1B) * (watch.PREBUFFER // 1880 + 1))  # the right one came
        self.assertTrue(relay.flowing)

    def test_a_large_picture_is_waited_for_and_kept(self):
        on = bytearray(picture())
        on[1] &= 0xBF
        for begins in (True, False, None):  # a picture, the wrong key's, and none at all: sent in the end, since it can't be told
            with self.subTest(begins=begins):
                sent = []
                relay = watch.Relay(mock.Mock(transport=None, write=sent.append), "1:0:19:1:440:1:C00000:0:0:0:", "raw")
                first = stream(0x1B)[:376] + bytes(on) * (watch.PREBUFFER // 188 + 1)
                relay.feed(first)
                self.assertEqual((relay.flowing, relay.prebuf), (False, [first]))
                more = (b"" if begins is None else picture(begins=begins)) + bytes(on) * (watch.PREBUFFER // 188 + 1)
                relay.feed(more)
                if begins is None:
                    self.assertFalse(relay.flowing)
                    while not relay.flowing:
                        self.assertLess(relay.prebuf_len, watch.START_WAIT)
                        relay.feed(more)
                self.assertEqual(relay.flowing, begins is not False)
                self.assertEqual(b"".join(sent)[:len(first + more)], b"" if begins is False else first + more)

    def test_a_partly_encrypted_start_is_looked_at_again(self):
        relay = watch.Relay(mock.Mock(transport=None), "1:0:19:1:440:1:C00000:0:0:0:", "raw")
        partly, clear = stream(0x1B, scrambled=4), stream(0x1B)
        relay.feed(partly * (watch.PREBUFFER // len(partly) + 1))
        self.assertIn("encrypted", watchlog._steps[-1])
        for _ in range(watch.LOOK_AGAIN // (100 * len(clear)) + 1):
            relay.feed(clear * 100)
        self.assertRegex(watchlog._steps[-1], "now: H.264 video$")
        self.assertIsNone(relay.sample)  # not kept in memory


class Silent(unittest.TestCase):
    """A converted stream with a picture, and a sound that is listed but doesn't come."""
    REF = "1:0:19:1:440:1:C00000:0:0:0:"

    @staticmethod
    def filled(pid, section):
        """As this receiver's encoder does: filled up before the list."""
        return bytes([0x47, 0x40 | pid >> 8, pid & 255, 0x30, 182 - len(section), 0]) + b"\xff" * (181 - len(section)) + b"\0" + section

    def test_a_list_filled_up_before_it(self):
        entries = bytes([0x1B, 0xE1, 0, 0xF0, 0, 0x0F, 0xE1, 1, 0xF0, 0])
        for packed in (packet, self.filled):
            data = packed(0, table(0, b"\0\1\xe1\x23")) + packed(0x123, table(2, b"\xe1\0\xf0\0" + entries)) + picture() * 8
            self.assertEqual((len(data), watchlog.contents(data)), (1880, "H.264 video, AAC audio"))
            out = watchlog.Mute()(data * 3)
            self.assertEqual((len(out), watchlog.contents(out), watchlog.contents(out[1880:])), (5640, "H.264 video", "H.264 video"))
            section = out[out.index(b"\2\xb0"):]  # its length and checksum are right
            size = 3 + section[2]
            self.assertEqual(watchlog._checksum(section[:size]), b"\0" * 4)

    @staticmethod
    def made(sound=0, n=300):
        entries = bytes([0x1B, 0xE1, 0, 0xF0, 0, 0x0F, 0xE1, 1, 0xF0, 0])
        lists = packet(0, table(0, b"\0\1\xe1\x23")) + packet(0x123, table(2, b"\xe1\0\xf0\0" + entries))
        return (lists + picture() * 20 + packet(0x101) * sound) * (n // 22)

    def setUp(self):
        self.later = []
        for name, new in (("Later", lambda s, fn: self.later.append(fn) or mock.Mock()), ("reactor", mock.Mock()),
                          ("controller", mock.Mock()), ("softcam_relay", lambda ref: None)):
            patch = mock.patch.object(watch, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.sent = []
        self.relay = watch.Relay(mock.Mock(transport=None, write=self.sent.append), self.REF, "hd")

    def test_a_sound_that_comes_a_little_later(self):
        self.relay.feed(self.made(n=600))
        self.assertEqual((self.relay.flowing, self.sent), (False, []))
        self.relay.feed(self.made(n=300))
        self.assertFalse(self.relay.flowing)
        self.relay.feed(self.made(sound=2))
        self.assertEqual((self.relay.flowing, self.relay.mute), (True, None))
        self.assertEqual(b"".join(self.sent), self.made(n=600) + self.made(n=300) + self.made(sound=2))  # all that was kept
        self.later[-1]()  # too late to matter
        self.assertEqual(len(self.sent), 1)

    def test_asked_once_more_then_the_picture_alone(self):
        first = self.relay.upstream = mock.Mock()
        self.relay.feed(self.made(n=600))
        self.later.pop()()
        self.assertEqual((first.loseConnection.called, self.relay.prebuf_len, self.sent), (True, 0, []))
        self.later.pop()()  # after a pause
        self.assertEqual(watch.reactor.connectTCP.call_count, 1)
        self.later.clear()
        self.relay.feed(self.made(n=600))
        self.later.pop()()
        self.relay.feed(self.made()[:1000])  # cut anywhere
        self.relay.feed(self.made()[1000:])
        out = b"".join(self.sent)
        self.assertEqual(len(out), len(self.made(n=600) + self.made()))
        self.assertEqual((watchlog.contents(out), watchlog.lacks(out)), ("H.264 video", set()))
        self.assertIn("the picture alone", "".join(watchlog._steps))

    def test_the_second_time_may_be_right(self):
        self.relay.feed(self.made(n=600))
        self.later.pop()()
        self.later.pop()()
        self.relay.feed(self.made(sound=2, n=600))
        self.assertEqual((self.relay.flowing, self.relay.mute), (True, None))

    def test_original_is_sent_as_it_is(self):
        relay = watch.Relay(mock.Mock(transport=None, write=self.sent.append), self.REF, "raw")
        relay.feed(self.made(n=600))
        self.assertEqual(b"".join(self.sent), self.made(n=600))

    def test_left_while_waiting_for_it(self):
        self.relay.feed(self.made(n=600))
        self.relay._client_gone(None)
        self.later.pop()()
        self.assertEqual((self.later, self.sent), ([], []))

    def test_the_checksum(self):
        self.assertEqual(watchlog._checksum(b"123456789").hex(), "0376e6e7")  # the published check value of CRC-32/MPEG-2

    def test_damaged_lists_never_fail(self):
        whole = self.made(n=22)
        for cut in range(376):
            watchlog.Mute()(whole[:cut] + b"\xff\xff\xff" + whole[cut + 3:])


class Encoders(unittest.TestCase):
    def found(self, *there):
        with mock.patch.object(watchlog.os.path, "exists", lambda p: p in there):
            return watchlog.encoders()

    def test_each_kind_needs_all_its_parts(self):
        self.assertEqual(self.found(), [])
        self.assertEqual(self.found("/dev/encoder0"), ["/dev/encoder0"])
        self.assertEqual(self.found("/dev/amvenc_avc"), [])
        self.assertEqual(self.found("/dev/amvenc_avc", "/usr/bin/gtx-transcode"), ["/usr/bin/gtx-transcode + /dev/amvenc_avc"])
        self.assertEqual(self.found("/dev/venc0"), [])

    def test_allwinner_by_the_name_of_its_device(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(watchlog, "H6_NAMES", os.path.join(folder, "name%d")):
            for name, expected in (("cedrus-dec", []), ("cedrus-enc", [watchlog.H6_PROGRAM])):
                with open(os.path.join(folder, "name3"), "w") as f:
                    f.write(name + "\n")
                self.assertEqual(self.found(watchlog.H6_PROGRAM), expected)
            self.assertEqual(self.found(), [])  # without its program


class Offered(unittest.TestCase):
    """What the receiver says it can't convert to isn't offered; what isn't known is."""
    ALL = ["raw", "fhd", "hd", "sd", "low"]

    def offered(self, info=None, sizes=None, encoders=(), of=None):
        with tempfile.TemporaryDirectory() as folder:
            paths = {"INFO_FILE": info, "SIZES": sizes}
            for name, text in paths.items():
                paths[name] = os.path.join(folder, name)
                if text is not None:
                    with open(paths[name], "w") as f:
                        f.write(text + "\n")
            with mock.patch.object(core, "INFO_FILE", paths["INFO_FILE"]), \
                    mock.patch.multiple(watchlog, encoders=lambda: list(encoders), SIZES=paths["SIZES"]):
                return watch.offered(of)

    @staticmethod
    def info(one, several):
        return "model='x'\nmultitranscoding=%s\nsocfamily='y'\ntranscoding=%s" % (several, one)

    def test_only_original_where_the_image_says_it_cannot_convert(self):
        self.assertEqual(self.offered(self.info(False, False)), ["raw"])

    def test_all_where_it_is_not_sure(self):
        for info in (None, "", "transcoding=False", "multitranscoding=False", self.info(False, True), self.info(True, False)):
            self.assertEqual(self.offered(info), self.ALL, info)
        self.assertEqual(self.offered(self.info(False, False), encoders=["/dev/encoder0"]), self.ALL)

    def test_no_fhd_where_the_driver_lists_its_sizes_without_it(self):
        self.assertEqual(self.offered(sizes="480p 576p 720p", encoders=["/dev/bcm_enc0"]), ["raw", "hd", "sd", "low"])
        for sizes in (None, "", "480p 720p 1080p", "720p 1080p25"):
            self.assertEqual(self.offered(sizes=sizes), self.ALL, sizes)

    def test_a_profile_is_never_left_with_nothing_nor_given_more(self):
        self.assertEqual(self.offered(self.info(False, False), of=["hd"]), ["hd"])
        self.assertEqual(self.offered(sizes="720p", of=["fhd"]), ["fhd"])
        self.assertEqual(self.offered(sizes="720p", of=["fhd", "low"]), ["low"])


class Report(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()

    def tearDown(self):
        self.box.close()

    def test_an_iptv_address_is_never_in_it(self):
        class Nav:
            def getCurrentlyPlayingServiceOrGroup(self):
                return self

            def toString(self):
                return "4097:0:1:0:0:0:0:0:0:0:http%3a//me%3asecret@example.org/x:Name"

            def getCurrentService(self):
                return None
        self.assertEqual(watchlog.playing(Nav()), "4097:0:1:0:0:0:0:0:0:0 on, no tuner")

    def test_a_failure_to_look_is_only_told(self):
        self.assertIn("unknown", watchlog.playing(object()))

    def test_steps_are_timed_and_bounded(self):
        for i in range(500):
            watchlog.step("step %d" % i)
        self.assertEqual(len(watchlog._steps), 150)
        self.assertRegex(watchlog._steps[-1], r"^\d\d:\d\d:\d\d\.\d  step 499$")


if __name__ == "__main__":
    unittest.main()
