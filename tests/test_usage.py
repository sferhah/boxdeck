"""usage.py: the receiver's figures, whatever it tells, and who is watching what."""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from boxstubs import FakeBox, Request, ref
from BoxDeck import iptv, usage, viewers, watch, web

STAT = "cpu  100 5 200 5000 40 0 5 0 7 0\ncpu0 60 5 100 2500 20 0 5 0 7 0\ncpu1 40 0 100 2500 20 0 0 0 0 0\nintr 1 2\n"
NET = """Inter-|   Receive  |  Transmit
 face |bytes packets errs drop fifo frame compressed multicast|bytes packets
    lo: 900 1 0 0 0 0 0 0 900 1 0 0 0 0 0 0
  eth0: 100 1 0 0 0 0 0 0 2000 1 0 0 0 0 0 0
 wlan0:30 1 0 0 0 0 0 0 7 1 0 0 0 0 0 0
  tun0: 50 1 0 0 0 0 0 0 50 1 0 0 0 0 0 0
"""


class Figures(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name

    def file(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def given(self, what, text):
        return mock.patch.object(usage, what, self.file(what, text))

    def test_the_processor(self):
        with self.given("STAT", STAT):
            self.assertEqual(usage.processor(), [[310, 5350], [170, 2690], [140, 2660]])

    def test_memory(self):
        with self.given("MEMINFO", "MemTotal: 1000 kB\nMemFree: 300 kB\nMemAvailable:  600 kB\n"):
            self.assertEqual(usage.memory(), {"total": 1024000, "available": 614400})
        with self.given("MEMINFO", "MemTotal: 1000 kB\nMemFree: 300 kB\nBuffers: 20 kB\nCached: 80 kB\n"):  # an old kernel
            self.assertEqual(usage.memory(), {"total": 1024000, "available": 409600})

    def test_the_network_cards_alone(self):
        with self.given("NETWORK", NET):
            self.assertEqual(usage.network(), {"received": 130, "sent": 2007})

    def test_temperature(self):
        for texts, expected in ((["66\n"], 66), (["", "48123"], 48), (["0", "51 C"], 51), (["unknown"], None), (["999"], None), ([], None)):
            paths = [self.file("t%d" % i, t) for i, t in enumerate(texts)]
            with mock.patch.object(usage, "TEMPERATURES", paths):
                self.assertEqual(usage.temperature(), expected, texts)

    def test_disks(self):
        asked = []

        def statvfs(path):
            asked.append(path)
            if path == "/media/gone":
                raise OSError("unplugged")
            return types.SimpleNamespace(f_blocks=100, f_bfree=30, f_bavail=25, f_frsize=4096)
        mounts = ("/dev/root / ext4 rw 0 0\n/dev/sda1 /media/My\\040disk ext4 rw 0 0\n/dev/sda1 /media/again ext4 rw 0 0\n"
                  "/dev/sdb1 /media/gone ext4 rw 0 0\n192.168.1.2:/films /media/net nfs rw 0 0\ntmpfs /media tmpfs rw 0 0\n")
        with self.given("MOUNTS", mounts), mock.patch.object(usage.os, "statvfs", statvfs, create=True):
            found = usage.disks()
        self.assertEqual(asked, ["/", "/media/My disk", "/media/gone"])  # a network folder that doesn't answer would block the receiver
        self.assertEqual(found, [{"path": p, "used": 70 * 4096, "free": 25 * 4096} for p in ("/", "/media/My disk")])

    def test_a_receiver_that_tells_nothing(self):
        gone = os.path.join(self.dir, "none")
        with mock.patch.multiple(usage, STAT=gone, MEMINFO=gone, NETWORK=gone):
            self.assertEqual((usage.processor(), usage.memory(), usage.network()), ([], None, None))


class Playing(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        for of in (iptv._watched, watch._open):  # other tests leave some
            of.clear()
            self.addCleanup(of.clear)
        self.france2 = ref(0x245A)
        self.web = "4097:0:1:0:0:0:0:0:0:0:http%3a//me%3asecret@tv.example.org/live.m3u8:Web TV"
        self.box.channel(self.france2, "FRANCE 2")
        self.box.favourites("userbouquet.a.tv", "A", [self.france2, self.web])
        self.name = "\x86FRANCE\x87 2"
        usage._listed.clear()
        info = types.SimpleNamespace(getName=lambda service: self.name)
        center = types.SimpleNamespace(getInstance=lambda: types.SimpleNamespace(info=lambda service: info))
        for patch in (mock.patch("enigma.eServiceCenter", center), mock.patch.object(usage.os, "statvfs", mock.Mock(side_effect=OSError), create=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_tvs_channel(self):
        for playing, name in ((self.france2, "FRANCE 2"), (self.web, "Web TV"), (self.web.rsplit(":", 1)[0], "IPTV"), (None, None),
                              ("4097:0:0:0:0:0:0:0:0:0:/media/films/private.mkv", None)):
            tuner = types.SimpleNamespace(getFrontendData=lambda: {"tuner_number": 1}) if playing == self.france2 else None
            nav = types.SimpleNamespace(getCurrentlyPlayingServiceOrGroup=lambda: playing and types.SimpleNamespace(toString=lambda: playing),
                                        getCurrentService=lambda: types.SimpleNamespace(frontendInfo=lambda: tuner))
            with mock.patch.object(usage.controller().session, "nav", nav):
                self.assertEqual(usage.television(), {"standby": False, "channel": name, "tuner": "B" if tuner else None})

    def on_tv(self, playing, tuner):
        info = types.SimpleNamespace(getFrontendData=lambda: {"tuner_number": tuner})
        nav = types.SimpleNamespace(getCurrentlyPlayingServiceOrGroup=lambda: playing and types.SimpleNamespace(toString=lambda: playing),
                                    getCurrentService=lambda: types.SimpleNamespace(frontendInfo=lambda: info if tuner is not None else None))
        return mock.patch.object(usage.controller().session, "nav", nav)

    def test_the_streams_tuners(self):
        beside, far, further = ref(7), ref(8, tsid=0x500), ref(9, tsid=0x600)
        for tv, tuner, in_use, streams, expected in (
                (self.france2, 0, "A", [self.france2, beside], {self.france2: "A", beside: "A"}),
                (self.france2, 0, "AB", [beside, far], {beside: "A", far: "B"}),
                (self.france2, 0, "A", [far], {}),  # its tuner isn't there: nothing is made up
                (self.france2, 0, "ABC", [far], {}),  # which of the two?
                (self.france2, 0, "ABC", [far, further], {}),
                (self.web, None, "B", [far], {far: "B"}), (None, None, "", [far], {})):
            with self.on_tv(tv, tuner), mock.patch.object(usage, "open_tuners", return_value=set(in_use)):
                self.assertEqual(usage.tuners_of(streams), expected)

    def test_the_tuners_in_use(self):
        nims = types.SimpleNamespace(nim_slots=[types.SimpleNamespace(slot=0, frontend_id=0), types.SimpleNamespace(slot=1, frontend_id=2)])
        for files, expected in ((["/dev/dvb/adapter0/frontend2", "/dev/dvb/adapter0/demux0", None], {"B"}), (["/dev/dvb/adapter0/frontend1"], set()),
                                (["/dev/dvb/adapter0/frontend0", "/dev/dvb/adapter1/frontend0"], set()), ([], set())):
            def readlink(path):
                target = files[int(os.path.basename(path))]
                if target is None:
                    raise OSError("closed meanwhile")
                return target
            with mock.patch("Components.NimManager.nimmanager", nims), mock.patch.object(usage.os, "listdir", return_value=list(map(str, range(len(files))))), \
                    mock.patch.object(usage.os, "readlink", readlink):
                self.assertEqual(usage.open_tuners(), expected)

    def test_a_channel_enigma2_finds_no_name_for(self):
        self.name = ""
        nameless = ref(0x9999)
        self.box.channel(nameless, "")
        self.box.lists.append(("userbouquet.b.tv", "B", ["#NAME B", "#SERVICE " + nameless, "#DESCRIPTION From the list"]))
        self.box._write()
        other_type = ref(0x245A, stype=1)  # as SD, though the channel list says HD
        for _ in range(2):
            self.assertEqual([usage.channel_name(r) for r in (other_type, nameless, ref(0x1234))], ["FRANCE 2", "From the list", None])
            usage.controller()._load_services = mock.Mock(side_effect=AssertionError)  # not read again each time

    def test_a_stream_and_what_it_is_converted_to(self):
        for quality, expected in (("fhd", {"bitrate": 6000000, "width": 1920, "height": 1080}), ("hd", {"bitrate": 2500000, "width": 1280, "height": 720}), ("raw", None)):
            watch._open.clear()
            request = Request(client="192.168.52.31")
            with mock.patch.object(request, "notifyFinish", return_value=mock.Mock()):
                relay = watch.Relay(request, self.france2, quality)
            relay.sent, relay.flowing = 5000, True
            watch._open.add(relay)
            (found,) = usage.streams()
            self.assertEqual({k: found[k] for k in ("kind", "name", "quality", "converted", "who", "sent")},
                             {"kind": "satellite", "name": "FRANCE 2", "quality": quality, "converted": expected, "who": "192.168.52.31", "sent": 5000})

    def test_who_never_tells_a_password(self):
        request = Request(postpath=["salon", "secret", "12.ts"])
        self.assertEqual(viewers.who(request), "192.168.52.10")  # another address of the same shape
        request.prepath = [b"live"]
        self.assertEqual(viewers.who(request), "salon")

    def test_an_iptv_channels_pieces_are_one_stream(self):
        name = iptv.id_of(self.web)
        with mock.patch.object(iptv.threading, "Thread"):
            self.addCleanup(iptv.Transfer.running.clear)
            self.assertEqual(iptv.serve(Request(), name + ".ts", only_kind=True), 0)
            self.assertEqual(iptv.watched(), [])  # only asked what it is
            self.assertEqual(iptv.serve(Request(), name + ".m3u8"), 0)
            piece = iptv.token("http://tv.example.org/1.ts", iptv.target(name)[1])
            self.assertEqual(iptv.serve(Request(), "s%s.ts" % piece), 0)
            for transfer in list(iptv.Transfer.running):
                if not transfer.only_kind:
                    transfer._write(b"x" * 100)
        (found,) = iptv.watched()
        self.assertEqual((found["name"], found["who"], found["sent"]), ("Web TV", "192.168.52.10", 200))
        self.assertNotIn("secret", json.dumps(found))
        with mock.patch.object(iptv, "WATCHED_KEEP", -1.0):
            self.assertEqual(iptv.watched(), [])

    def test_over_the_web(self):
        body = json.loads(web.Api().render(Request(postpath=["usage"])))
        self.assertEqual(set(body), {"time", "processor", "memory", "disks", "temperature", "network", "television", "streams"})
        self.assertFalse(viewers.may(b"api", Request(postpath=["usage"])))  # not for those who only watch


if __name__ == "__main__":
    unittest.main()
