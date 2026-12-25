"""The receiver's systems (slots.py, images.py) on a made-up partition with four places."""
import bz2
import io
import json
import os
import re
import struct
import tarfile
import types
import unittest
import zipfile
import zlib
from contextlib import redirect_stdout
from unittest import mock

from boxstubs import ROOT_PASSWORD, FakeBox, FakeContainer, FakeSession, Request
from BoxDeck import certs, core, images, slots, sshkeys, web

DEVICE = "/dev/mmcblk0p23"
INFO = "displaydistro='%s'\nimageversion='%s'\nmodel='boxpro'\nmachinebuild='maker4k'\nimagedir='boxpro'\n"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f me"


def kernel(body=b"kernel" * 100, magic=slots.UIMAGE_MAGIC):
    def head(crc):
        return struct.pack(">7I4B32s", magic, crc, 1, len(body), 0x2000000, 0x2000000, zlib.crc32(body), 5, 2, 2, 0, b"Linux")
    return head(zlib.crc32(head(0))) + body


def image(folder="boxpro", info=INFO % ("NewOS", "1.0"), extra=(), k=None, enigma=True, spoil=False):
    """An image file (zip) as the makers give it; extra: (name, content or TarInfo) more in its archive."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        files = [("usr/lib/enigma.info", info), ("etc/passwd", "root::0:0:root:/home/root:/bin/sh\n"), ("home/root/.profile", "")]
        if enigma:
            files.append(("usr/bin/enigma2", "new"))
        for name, content in files + list(extra):
            if isinstance(content, tarfile.TarInfo):
                tar.addfile(content)
                continue
            t = tarfile.TarInfo("./" + name if not name.startswith(("/", "..")) else name)
            t.size, t.mode = len(content), 0o644
            tar.addfile(t, io.BytesIO(content.encode()))
    packed = bz2.compress(raw.getvalue()[:4096]) + bz2.compress(raw.getvalue()[4096:])  # several streams, as pbzip2 makes
    if spoil:
        packed = packed[:60] + bytes([packed[60] ^ 255]) + packed[61:]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("readme.txt", "hello")
        z.writestr(folder + "/uImage", kernel() if k is None else k)
        z.writestr(folder + "/rootfs.tar.bz2", packed)
    return out.getvalue()


class Systems(unittest.TestCase):
    """1 OpenPLi, 2 openATV (running, next to start), 3 PurE2, 4 empty."""

    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        d = self.box.dir
        self.part, self.bootdir, self.dev, self.sys = (os.path.join(d, n) for n in ("part", "bootpart", "dev", "sys"))
        for path in (self.part, self.bootdir, self.dev, self.sys, os.path.join(self.part, "media")):
            os.makedirs(path)
        self.system(1, "OpenPLi", "9.2")
        self.system(2, "openATV", "8.1")
        self.system(3, "PurE2", "7.3")
        self.put("media/film", "android's")
        for n in (1, 2, 3, 4):
            first = 0x1000 * n
            self.write(os.path.join(self.bootdir, "STARTUP_LINUX_%d" % n),
                       "bootcmd=setenv bootargs $(bootargs) $(bootargs_common); mmc read 0 0x1000000 0x%X 0x8000; bootm 0x1000000\n"
                       "bootargs=root=%s rootsubdir=linuxrootfs%d rootfstype=ext4 kernel=/dev/k%d\n" % (first, DEVICE, n, n))
            os.makedirs(os.path.join(self.sys, "k%d" % n))
            self.write(os.path.join(self.sys, "k%d" % n, "start"), "%d\n" % first)
            self.write(os.path.join(self.sys, "k%d" % n, "size"), "32768\n")
            with open(self.kernel_of(n), "wb") as f:
                f.write(kernel(b"old%d" % n).ljust(5000, b"\xff"))
        self.write(os.path.join(self.bootdir, "STARTUP_LINUX_5"), "bootargs=root=/dev/mmcblk0p15 rootsubdir=linuxrootfs5 kernel=/dev/k1\n")
        self.write(os.path.join(self.bootdir, "STARTUP_ANDROID"), "bootcmd=android\n")
        os.makedirs(os.path.join(self.sys, "boot4"))
        self.write(os.path.join(self.sys, "boot4", "uevent"), "MAJOR=179\nPARTNAME=bootoptions\n")
        self.set_next(2)
        cmdline = os.path.join(d, "cmdline")
        self.write(cmdline, "root=%s rootsubdir=linuxrootfs2 rootfstype=ext4 quiet" % DEVICE)
        self.free = 4000 * slots.MB
        self.work = os.path.join(d, "work")
        os.makedirs(self.work)
        self.mounts = 0
        real_open = open
        fakes = {"CMDLINE": cmdline, "BOOT": self.bootdir, "SYS_BLOCK": self.sys, "WORK": self.work, "MEMINFO": os.path.join(d, "none"), "SHADOW": os.path.join(d, "shadow"),
                 "mount": self.mount, "unmount": self.unmount, "_free": lambda where: (self.free, 5000 * slots.MB),
                 "size_of": lambda root: 100 * slots.MB, "_is_block": lambda p: os.path.exists(self.real(p)),
                 "open": lambda p, *a, **k: real_open(self.real(p), *a, **k)}
        for name, new in fakes.items():
            self.patch(slots, name, new, create=name == "open")
        self.patch(slots.tempfile, "mkdtemp", lambda prefix: self.part)
        self.patch(sshkeys, "SSH_DIR", os.path.join(d, "ssh"))
        self.patch(images, "_in_thread", lambda work: work())
        for state, start in ((images._sizes, {"busy": False, "of": {}, "wanted": True}),
                             (images._catalog, {"busy": False, "at": 0.0, "images": [], "error": None}),
                             (images._page, {"busy": False, "at": 0.0, "url": None, "images": [], "hidden": 0, "error": None})):
            state.update(start)
        images._active = None
        images.incoming.close()

    def patch(self, *a, **k):
        p = mock.patch.object(*a, **k)
        p.start()
        self.addCleanup(p.stop)

    def real(self, path):
        return os.path.join(self.dev, path[5:]) if isinstance(path, str) and path.startswith("/dev/") else path

    def mount(self, device, kind, where):
        self.mounts += 1

    def unmount(self, where):
        self.mounts -= 1

    def tearDown(self):
        self.assertEqual(self.mounts, 0)
        self.assertEqual(self.read("media/film"), "android's")

    def write(self, path, text):
        with open(path, "w", newline="") as f:
            f.write(text)

    def put(self, name, text):
        os.makedirs(os.path.dirname(os.path.join(self.part, name)), exist_ok=True)
        self.write(os.path.join(self.part, name), text)

    def read(self, name):
        with open(os.path.join(self.part, name), encoding="utf-8") as f:
            return f.read()

    def there(self, name):
        return os.path.lexists(os.path.join(self.part, name))

    def system(self, n, name, version):
        root = "linuxrootfs%d/" % n
        self.put(root + "usr/bin/enigma2", "")
        self.put(root + "usr/lib/enigma.info", INFO % (name, version))
        self.put(root + "etc/passwd", "root:x:0:0:root:/home/root:/bin/sh\n")
        for d in ("home/root", "etc/init.d", "etc/rc3.d", "etc/rcS.d"):
            os.makedirs(os.path.join(self.part, root + d))

    def kernel_of(self, n):
        return os.path.join(self.dev, "k%d" % n)

    def kernel_bytes(self, n):
        with open(self.kernel_of(n), "rb") as f:
            return f.read()

    def set_next(self, n):
        with open(os.path.join(self.bootdir, "STARTUP_LINUX_%d" % n)) as f:
            self.write(os.path.join(self.bootdir, "STARTUP"), f.read())

    def next(self):
        with open(os.path.join(self.bootdir, "STARTUP")) as f:
            return re.search(r"linuxrootfs\d", f.read()).group(0)

    def run_child(self, **order):
        """What the process does and prints: (exit code, its last @ line)."""
        out = io.StringIO()
        with redirect_stdout(out):
            code = slots.main(order)
        self.out = out.getvalue()
        return code, [l for l in self.out.splitlines() if l.startswith("@")][-1]

    def install(self, n, data, **more):
        with open(os.path.join(self.work, "upload.zip"), "wb") as f:
            f.write(data)
        return self.run_child(do="install", folder="linuxrootfs%d" % n, source=os.path.join(self.work, "upload.zip"), **more)

    def api(self, method, path, body=None):
        r = Request(method, body=json.dumps(body or {}).encode(), postpath=path.split("/"))
        return r.code if False else (lambda data: (r.code, json.loads(data)))(web.Api().render(r))


class Listing(Systems):
    def test_the_list(self):
        code, d = self.api("GET", "images")
        self.assertEqual((code, d["supported"]), (200, True))
        self.assertEqual([(s["id"][-1], s["state"], s["name"], s["running"], s["next"], bool(s["locked"]), s["size"]) for s in d["slots"]],
                         [("1", "system", "OpenPLi 9.2", False, False, False, 100 * slots.MB), ("2", "system", "openATV 8.1", True, True, True, 100 * slots.MB),
                          ("3", "system", "PurE2 7.3", False, False, False, 100 * slots.MB), ("4", "empty", None, False, False, False, None)])
        self.assertEqual(d["models"], ["boxpro", "maker4k"])

    def test_not_this_kind_of_receiver(self):
        self.write(slots.CMDLINE, "root=/dev/mmcblk0p5 rootfstype=ext4")
        d = self.api("GET", "images")[1]
        self.assertEqual((d["supported"], d["slots"]), (False, []))
        self.assertEqual(self.api("POST", "images/start", {"id": "linuxrootfs1", "password": ROOT_PASSWORD})[0], 400)

    def test_names_of_the_receiver_are_kept(self):
        self.put("linuxrootfs1/usr/lib/enigma.info", "displaydistro='OpenPLi'\nmodel='boxse'\nimagedir='x'\n")
        self.assertIn("boxse", self.api("GET", "images")[1]["models"])
        slots.shutil.rmtree(os.path.join(self.part, "linuxrootfs1"))
        self.assertIn("boxse", self.api("GET", "images")[1]["models"])

    def test_locked(self):
        def why(n):
            return slots.summary()["slots"][n - 1]["locked"]
        self.write(os.path.join(self.sys, "k3", "start"), "77")
        self.assertIn("isn't the one read at start", why(3))
        self.write(os.path.join(self.sys, "k1", "size"), "99999")
        self.assertIn("larger", why(1))
        os.unlink(self.kernel_of(4))
        self.assertIn("no partition", why(4))
        self.set_next(3)
        self.assertIn("next system", why(3))
        self.write(os.path.join(self.bootdir, "STARTUP"), "bootcmd=android")
        self.assertIn("can't tell which", why(1))

    def test_a_folder_with_something_else(self):
        self.put("linuxrootfs4/holiday.jpg", "photo")
        slot = slots.summary()["slots"][3]
        self.assertEqual(slot["state"], "unknown")
        self.assertIn("doesn't know", slot["locked"])

    def test_catalog(self):
        def fetch(url):
            if "openpli" in url:
                return []
            if url.endswith("maker4k"):
                day = {str(i): {"link": "https://x.org/os-%d.zip" % i, "name": "os-%d.zip" % i, "size": 5, "date": i} for i in (3, 9, 5)}  # the same day: the name decides
                return {"7.6 EOL": {"z": {"link": "https://x.org/z-20261230.zip", "size": 1, "date": 1}}, "8.0 release": day, "8.1 BETA": {"a": {"link": "https://x.org/b.zip", "size": 6, "date": 9999999}, "b": {"link": "ftp://x/b.zip"}}}
            return []
        with mock.patch.object(images, "_fetch", fetch):
            self.api("GET", "images/catalog")
            d = self.api("GET", "images/catalog")[1]
        self.assertEqual([(i["title"], i["name"]) for i in d["images"]], [("openATV 8.1 BETA", "b.zip"), ("openATV 8.0 release", "os-9.zip"), ("openATV 7.6 EOL", "z-20261230.zip")])
        self.assertEqual(d["images"][2]["date"], "2026-12-30")  # built, not put online
        self.assertEqual((d["busy"], d["error"]), (False, None))

    PAGE = """<a href="/up/openatv/atv-8-maker4k-20261101_multi.zip">get</a> <a href='/up/openatv/atv-8-maker4k-20261220_multi.zip'>get</a>
        <a href="/up/openatv/atv-maker4k-backup-20261222.zip"><b>get</b></a> <a href="/up/pli/my%20pli-boxpro&amp;x.zip">get</a><a href="/up/pli/my pli-boxpro&x.zip">again</a>
        <a href="/up/pli/pli-otherbox.zip">get</a> <a href="/about">about</a> <a href="javascript:x.zip">no</a> <a>none</a>"""

    def test_a_web_page_with_images(self):
        self.assertEqual(self.api("GET", "images/page")[1], {"url": None, "busy": False, "images": [], "hidden": 0, "error": None})
        self.assertEqual(self.api("POST", "images/page", {"url": "file:///etc"})[0], 400)
        with mock.patch.object(images, "_get_page", lambda url: ("https://x.org/new/page", self.PAGE)):
            d = self.api("POST", "images/page", {"url": " https://x.org/page "})[1]
        self.assertEqual(d["url"], "https://x.org/page")
        d = self.api("GET", "images/page")[1]
        self.assertEqual([(i["maker"], i["name"], i["date"], i["backup"]) for i in d["images"]],
                         [("openatv", "atv-8-maker4k-20261220_multi.zip", "2026-12-20", False), ("openatv", "atv-8-maker4k-20261101_multi.zip", "2026-11-01", False),
                          ("openatv", "atv-maker4k-backup-20261222.zip", "2026-12-22", True), ("pli", "my pli-boxpro&x.zip", None, False)])
        self.assertEqual((d["images"][3]["url"], d["hidden"], d["error"]), ("https://x.org/up/pli/my%20pli-boxpro&x.zip", 1, None))
        self.assertEqual(images._source({"url": d["images"][3]["url"]}), d["images"][3]["url"])
        images._page.update(url=None, at=0.0, images=[])  # after a restart: remembered
        with mock.patch.object(images, "_get_page", lambda url: (url, self.PAGE)):
            self.assertEqual(self.api("GET", "images/page")[1]["url"], "https://x.org/page")

    def test_a_page_without_images_is_not_remembered(self):
        with mock.patch.object(images, "_get_page", lambda url: (url, "<p>hello")):
            self.assertIn("No image file", self.api("POST", "images/page", {"url": "https://x.org/"})[1]["error"])
        with mock.patch.object(images, "_get_page", side_effect=OSError("down")):
            self.assertIn("could not be read: down", self.api("POST", "images/page", {"url": "https://x.org/"})[1]["error"])
        self.assertFalse(os.path.exists(images._page_file()))

    def test_catalog_without_network(self):
        with mock.patch.object(images, "_fetch", side_effect=OSError("down")):
            self.api("GET", "images/catalog")
            self.assertEqual(self.api("GET", "images/catalog")[1]["error"], "No answer from openATV and OpenPLi")


class Starting(Systems):
    def start(self, n=1, **more):
        FakeSession.opened.clear()
        return self.api("POST", "images/start", dict({"id": "linuxrootfs%d" % n, "password": ROOT_PASSWORD}, **more))

    def setUp(self):
        super().setUp()
        slots_standby = types.SimpleNamespace(TryQuitMainloop="quit", inStandby=None)
        p = mock.patch.dict("sys.modules", {"Screens.Standby": slots_standby})
        p.start()
        self.addCleanup(p.stop)
        self.patch(os, "symlink", lambda target, link: self.write(link, "-> " + target))  # Windows needs rights for links

    def test_start_and_come_back(self):
        self.assertEqual(self.start(), (200, {"restarting": True, "name": "OpenPLi 9.2"}))
        self.assertEqual(self.next(), "linuxrootfs1")
        script = self.read("linuxrootfs1/etc/init.d/boxdeck-return")
        self.assertNotIn("@", script)
        self.assertIn("mount -t vfat /dev/boot4 $D", script)
        self.assertIn("cp $D/STARTUP_LINUX_2 $D/STARTUP", script)
        self.assertIn("next start: openATV 8.1", script)
        self.assertEqual(self.read("linuxrootfs1/etc/rc3.d/S99boxdeck-return"), "-> ../init.d/boxdeck-return")
        self.assertTrue(self.there("linuxrootfs1/etc/rcS.d/S39boxdeck-return"))
        self.assertEqual(slots.summary()["slots"][0]["returns_to"], "openATV 8.1")
        images._timer.callback[0]()
        self.assertEqual(FakeSession.opened, [("quit", (2,))])

    def test_start_to_stay(self):
        self.start()
        self.set_next(2)
        self.assertEqual(self.start(back=False)[0], 200)
        self.assertFalse([p for p in slots.RETURN_FILES if self.there("linuxrootfs1/" + p)])
        self.assertEqual(self.next(), "linuxrootfs1")

    def keep(self, n=2, **more):
        return self.api("POST", "images/keep", dict({"id": "linuxrootfs%d" % n, "password": ROOT_PASSWORD}, **more))

    def test_keep_the_running_system(self):
        for path in slots.RETURN_FILES:
            self.put("linuxrootfs2/" + path, "cp STARTUP_LINUX_1 STARTUP")
        self.set_next(1)  # as the script does at each start
        proc = os.path.join(self.box.dir, "proc")
        for pid, line in (("70", "/bin/sh\0/etc/rc3.d/S99boxdeck-return\0start\0"), ("71", "vi\0/etc/init.d/boxdeck-return\0"), ("72", ""), ("net", "x")):
            os.makedirs(os.path.join(proc, pid))
            self.write(os.path.join(proc, pid, "cmdline"), line)
        self.patch(slots, "PROC", proc)
        killed = []
        self.patch(os, "kill", lambda pid, sig: killed.append(pid))
        self.assertEqual(slots.summary()["slots"][1]["returns_to"], "OpenPLi 9.2")
        self.assertEqual(self.keep(password="wrong")[0], 403)
        self.assertEqual(self.keep(1)[0], 400)  # not the running one
        self.assertEqual((self.next(), killed), ("linuxrootfs1", []))
        FakeSession.opened.clear()
        code, d = self.keep()
        self.assertEqual((code, d["slots"][1]["returns_to"], d["slots"][1]["next"]), (200, None, True))
        self.assertFalse([p for p in slots.RETURN_FILES if self.there("linuxrootfs2/" + p)])
        self.assertEqual((self.next(), killed, FakeSession.opened), ("linuxrootfs2", [70], []))

    def test_not_kept_while_something_runs(self):
        core.controller().job = core.Job("scan", {})
        self.assertEqual(self.keep()[0], 409)

    def test_refused(self):
        self.assertEqual(self.start(password="wrong")[0], 403)
        self.assertEqual(self.start(2)[0], 400)
        self.assertEqual(self.start(4)[0], 400)
        self.assertEqual(self.start(5)[0], 400)
        with open(self.kernel_of(1), "r+b") as f:
            f.seek(65)
            f.write(b"?")
        self.assertIn("would not start", self.start()[1]["error"])
        self.assertEqual(self.next(), "linuxrootfs2")
        os.rmdir(os.path.join(self.part, "linuxrootfs3/etc/rcS.d"))
        self.assertIn("can't be made to come back", self.start(3)[1]["error"])
        self.assertEqual(self.next(), "linuxrootfs2")

    def test_power(self):
        import sys
        screen = sys.modules["Screens.Standby"]
        fake = types.SimpleNamespace(Standby="standby", TryQuitMainloop="quit", inStandby=None)
        with mock.patch.object(sys.modules["Screens"], "Standby", fake, create=True), mock.patch.dict("sys.modules", {"Screens.Standby": fake}):
            FakeSession.opened.clear()
            self.assertEqual(self.api("POST", "power", {"do": "wake"}), (200, {"standby": False}))
            self.api("POST", "power", {"do": "standby"})
            self.assertEqual(FakeSession.opened, [("standby", ())])
            fake.inStandby = types.SimpleNamespace(Power=lambda: setattr(fake, "inStandby", None))
            self.api("POST", "power", {"do": "standby"})  # already
            self.assertEqual(len(FakeSession.opened), 1)
            self.assertEqual(self.api("POST", "power", {"do": "wake"})[1], {"standby": False})
            self.assertEqual(self.api("POST", "power", {"do": "off"})[0], 400)
            self.assertEqual(self.api("POST", "power", {"do": "restart"})[0], 200)
            images._timer.callback[0]()
            self.assertEqual(FakeSession.opened[-1], ("quit", (2,)))
            core.controller().job = core.Job("scan", {})
            self.assertEqual(self.api("POST", "power", {"do": "restart"})[0], 409)
        self.assertEqual(self.next(), "linuxrootfs2")
        self.assertIsNotNone(screen)

    def test_somebody_watching_is_no_obstacle(self):
        core.controller().active_streams = 1
        self.assertEqual(self.start()[0], 200)
        with self.assertRaises(core.Busy):
            core.controller()._check_free()  # still one for a scan

    def test_not_while_something_runs(self):
        core.controller().job = core.Job("scan", {})
        self.assertEqual(self.start()[0], 409)
        self.assertEqual(self.next(), "linuxrootfs2")


class Removing(Systems):
    def test_remove(self):
        self.put("linuxrootfs1/etc/init.d/boxdeck-return", "cp STARTUP_LINUX_3 STARTUP")
        code, line = self.run_child(do="remove", folder="linuxrootfs3")
        self.assertEqual((code, line), (0, "@done PurE2 7.3 is removed: 4000 MB free"))
        self.assertFalse(self.there("linuxrootfs3"))
        self.assertTrue(self.there("linuxrootfs1/usr/bin/enigma2") and self.there("linuxrootfs2/usr/bin/enigma2"))
        self.assertFalse(self.there("linuxrootfs1/etc/init.d/boxdeck-return"))  # it would start nothing

    def test_never_these(self):
        for folder in ("linuxrootfs2", "media", "linuxrootfs5", "linuxrootfs4", "..", ""):
            self.assertEqual(self.run_child(do="remove", folder=folder)[0], 1, folder)
        self.set_next(3)
        self.assertIn("next system", self.run_child(do="remove", folder="linuxrootfs3")[1])
        self.assertTrue(all(self.there("linuxrootfs%d/usr/bin/enigma2" % n) for n in (1, 2, 3)))

    def test_stopped_halfway(self):
        real = os.unlink

        def fail(path, *a, **k):
            if str(path).endswith("enigma.info"):
                raise OSError("storage error")
            real(path, *a, **k)
        with mock.patch.object(slots.shutil, "rmtree", side_effect=OSError("storage error")):
            self.assertEqual(self.run_child(do="remove", folder="linuxrootfs3"), (1, "@error storage error"))
        slot = slots.summary()["slots"][2]
        self.assertEqual((slot["state"], slot["locked"]), ("unfinished", None))
        self.assertEqual(self.run_child(do="remove", folder="linuxrootfs3")[0], 0)

    def test_name_and_password(self):
        def ask(**body):
            return self.api("POST", "images/remove", dict({"id": "linuxrootfs3"}, **body))
        self.assertEqual(ask(password=ROOT_PASSWORD)[0], 400)
        self.assertEqual(ask(password=ROOT_PASSWORD, confirm="OpenPLi 9.2")[0], 400)
        self.assertEqual(ask(confirm="PurE2 7.3")[0], 403)
        self.assertEqual(self.api("POST", "images/remove", {"id": "linuxrootfs2", "confirm": "openATV 8.1", "password": ROOT_PASSWORD})[0], 400)
        code, d = ask(confirm="pure2 7.3", password=ROOT_PASSWORD)
        self.assertEqual((code, d["job"]["kind"], d["job"]["state"]), (200, "images", "running"))
        order = json.loads(slots_order(FakeContainer.last.command))
        self.assertEqual((order["do"], order["folder"]), ("remove", "linuxrootfs3"))


def slots_order(command):
    import shlex
    words = shlex.split(command)
    return words[words.index("BoxDeck.slots") + 1]


class Installing(Systems):
    def untouched(self, n=3):
        self.assertTrue(self.there("linuxrootfs%d/usr/bin/enigma2" % n))
        self.assertTrue(self.kernel_bytes(n).startswith(kernel(b"old%d" % n)))
        self.assertEqual(os.listdir(self.work), [])

    def test_install_in_an_empty_place(self):
        code, line = self.install(4, image())
        self.assertEqual((code, line), (0, "@done NewOS 1.0 is installed"), self.out)
        self.assertEqual(self.read("linuxrootfs4/usr/bin/enigma2"), "new")
        self.assertTrue(self.kernel_bytes(4).startswith(kernel()))
        self.assertEqual([s["state"] for s in slots.summary()["slots"]], ["system"] * 4)
        self.assertEqual(self.next(), "linuxrootfs2")
        for n in (1, 2, 3):
            self.untouched(n)
        self.assertIn("@committed", self.out)

    def test_replace_with_extras(self):
        os.makedirs(sshkeys.SSH_DIR)
        self.write(sshkeys._path(), KEY + "\n")
        self.patch(certs, "FOLDER", self.box.dir)
        for name in certs.OWN:
            self.write(os.path.join(self.box.dir, name), name)
        self.put("linuxrootfs3/etc/old", "")
        code, line = self.install(3, image(), keys=True, boxdeck=True, root_password=True, certificate=True)
        self.assertEqual((code, line), (0, "@done NewOS 1.0 is installed, with BoxDeck, your root password, your SSH keys, your HTTPS certificate"), self.out)
        self.assertEqual(self.read("linuxrootfs3/etc/enigma2/" + certs.OWN[0]), certs.OWN[0])
        self.assertFalse(self.there("linuxrootfs3/etc/old"))
        self.assertEqual(self.read("linuxrootfs3/home/root/.ssh/authorized_keys"), KEY + "\n")
        self.assertTrue(self.there("linuxrootfs3/%s/web/index.html" % slots.PLUGIN_PLACE))
        self.assertFalse(self.there("linuxrootfs3/%s/__pycache__" % slots.PLUGIN_PLACE))
        self.assertTrue(slots.summary()["slots"][2]["boxdeck"])

    def test_the_root_password_comes_along(self):
        shadow = "daemon:*:1:0:99999:7:::\nroot:$6$theirs$x:0:0:99999:7:::\nftp:!:1::::::\n"
        files = [("etc/shadow", shadow), ("etc/passwd", "root:x:0:0:root:/home/root:/bin/sh\n")]
        plain = image(extra=[f for f in files])  # etc/passwd twice: the last one stays, as with tar
        self.assertEqual(self.install(4, plain, root_password=True), (0, "@done NewOS 1.0 is installed, with your root password"), self.out)
        with open(slots.SHADOW) as f:
            mine = next(l for l in f.read().splitlines() if l.startswith("root:")).split(":")
        self.assertTrue(mine[1].startswith("$6$"))
        self.assertEqual(self.read("linuxrootfs4/etc/shadow"), shadow.replace("$6$theirs$x:0:", "%s:%s:" % (mine[1], mine[2])))
        self.assertEqual(self.install(3, plain)[0], 0)  # not asked for
        self.assertEqual(self.read("linuxrootfs3/etc/shadow"), shadow)
        self.assertNotIn(mine[1], self.out)

    def test_the_root_password_elsewhere(self):
        root = os.path.join(self.part, "linuxrootfs3")
        self.put("linuxrootfs3/etc/passwd", "root::0:0:root:/home/root:/bin/sh\nnobody:x:9:9::/:\n")  # no shadow file
        self.assertTrue(slots.copy_password(root))
        self.assertRegex(self.read("linuxrootfs3/etc/passwd"), r"^root:\$6\$[^:]+:0:0:root:/home/root:/bin/sh\nnobody:x:9:9::/:\n$")
        self.put("linuxrootfs3/etc/passwd", "root:x:0:0:root:/home/root:/bin/sh\n")
        with self.assertRaisesRegex(slots.Failed, "where they should be"):
            slots.copy_password(root)
        self.write(slots.SHADOW, "root::20000:0:99999:7:::\n")  # none here: nothing to give
        self.assertFalse(slots.copy_password(root))

    def test_refused_before_anything_is_deleted(self):
        link = tarfile.TarInfo("./etc/way")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc"
        hard = tarfile.TarInfo("./etc/hard")
        hard.type, hard.linkname = tarfile.LNKTYPE, "../../linuxrootfs2/etc/passwd"
        bad = kernel()
        for why, data in (
                ("another receiver \\(otherbox\\)", image("otherbox")),
                ("another receiver \\(foo", image(info="model='foo'\n")),
                ("damaged", image(spoil=True)), ("damaged", image()[:-300]), ("damaged", b"PK nothing"),
                ("kernel is damaged", image(k=bad[:-1] + b"?")), ("isn't one this", image(k=kernel(magic=5))), ("cut short", image(k=b"")),
                ("Enigma2 isn't in it", image(enigma=False)),
                ("outside its own folder", image(extra=[("../linuxrootfs2/etc/passwd", "x")])),
                ("outside its own folder", image(extra=[("/etc/passwd", "x")])),
                ("outside its own folder", image(extra=[("", link), ("etc/way/passwd", "x")])),
                ("outside its own folder", image(extra=[("", link), ("etc/way", "x")])),
                ("outside its own folder", image(extra=[("", hard)]))):
            code, line = self.install(3, data)
            self.assertEqual(code, 1)
            self.assertRegex(line, "^@error .*" + why)
            self.untouched()
        self.free = 10 * slots.MB
        self.assertRegex(self.install(4, image())[1], "remove another system first")
        self.free = 4000 * slots.MB
        self.write(os.path.join(self.sys, "k3", "size"), "1")
        self.assertRegex(self.install(3, image())[1], "too big for its partition")
        self.untouched()

    def test_never_these(self):
        for n in (2, 5):
            self.assertRegex(self.install(n, image())[1], "^@error Not touched")
        self.untouched(2)

    def test_the_kernel_can_not_be_written(self):
        with mock.patch.object(slots, "_write_kernel", side_effect=OSError("storage error")):
            self.assertRegex(self.install(3, image())[1], "^@error The installation failed.*storage error")
        self.assertEqual(slots.summary()["slots"][2]["state"], "unfinished")
        self.assertEqual(self.install(3, image())[0], 0)
        self.assertEqual(slots.summary()["slots"][2]["state"], "system")

    def test_unpacked_beside_the_old_one_if_there_is_room(self):
        def fail(package, root, progress):
            self.seen = self.there("linuxrootfs3/usr/bin/enigma2")
            raise OSError("storage error")
        with mock.patch.object(slots.Package, "unpack", fail):
            self.assertEqual(self.install(3, image())[1], "@error The installation failed; PurE2 7.3 is still there: storage error")
            self.assertTrue(self.seen)
            self.untouched()
            self.free = 80 * slots.MB  # with the old one's 100 MB, enough
            self.assertRegex(self.install(3, image())[1], "failed: storage error")
            self.assertFalse(self.seen)
        self.free = 4000 * slots.MB
        self.assertEqual(self.install(3, image())[0], 0, self.out)
        self.assertFalse(self.there(slots.STAGE))

    def test_left_over_from_a_power_cut(self):
        self.put(slots.STAGE + "/" + slots.UNFINISHED, "")
        self.put(slots.STAGE + "/usr/old", "")
        self.assertEqual(self.install(4, image())[0], 0, self.out)
        self.assertFalse(self.there(slots.STAGE) or self.there("linuxrootfs4/usr/old"))
        self.put(slots.STAGE + "/mine", "not BoxDeck's")
        self.assertEqual(self.install(3, image())[0], 1)
        self.assertTrue(self.there(slots.STAGE + "/mine"))
        self.untouched()

    def test_cancelled(self):
        flag = os.path.join(self.work, "cancel")
        self.write(flag, "")
        self.assertEqual(self.install(3, image(), flag=flag), (1, "@cancelled"))
        self.untouched()

    def test_download(self):
        data = image()

        class Answer(io.BytesIO):
            headers = {"Content-Length": str(len(data))}
        with mock.patch.object(slots.urllib.request, "urlopen", lambda ask, timeout: Answer(data)):
            self.assertEqual(self.run_child(do="install", folder="linuxrootfs4", source="https://x.org/i.zip")[0], 0, self.out)
        with mock.patch.object(slots.urllib.request, "urlopen", lambda ask, timeout: Answer(data[:-5])):
            self.assertRegex(self.run_child(do="install", folder="linuxrootfs3", source="https://x.org/i.zip")[1], "cut short")
        with mock.patch.object(slots.urllib.request, "urlopen", lambda ask, timeout: Answer(b"<html>")):
            self.assertRegex(self.run_child(do="install", folder="linuxrootfs3", source="https://x.org/i.zip")[1], "doesn't give an image")
        self.assertRegex(self.run_child(do="install", folder="linuxrootfs3", source="file:///etc/passwd")[1], "must start with")
        self.untouched()

    def test_no_room_in_memory(self):
        self.write(slots.MEMINFO, "MemTotal: 900000 kB\nMemAvailable:   300000 kB\n")
        with self.assertRaisesRegex(slots.Failed, "43 MB free|42 MB free"):
            slots.room_for(60 * slots.MB)
        slots.room_for(30 * slots.MB)


class Job(Systems):
    def upload(self, data, piece=700):
        code, d = self.api("POST", "images/upload", {"size": len(data), "password": ROOT_PASSWORD})
        self.assertEqual(code, 200, d)
        for at in range(0, len(data), piece):
            self.assertEqual(self.piece(d["token"], at, data[at:at + piece])[0], 200)
        return d["token"]

    def piece(self, token, at, data, ctype=b"application/octet-stream", **more):
        r = Request("POST", {"token": token, "at": str(at)}, data, headers=dict({b"content-type": ctype}, **more))
        return (lambda out: (r.code, json.loads(out)))(web.Upload().render(r))

    def test_upload_and_install(self):
        data = image()
        self.assertEqual(self.api("POST", "images/upload", {"size": 5, "password": "no"})[0], 403)
        token = self.upload(data)
        with open(os.path.join(self.work, "upload.zip"), "rb") as f:
            self.assertEqual(f.read(), data)
        code, d = self.api("POST", "images/install", {"id": "linuxrootfs4", "upload": token, "keys": True, "password": ROOT_PASSWORD})
        self.assertEqual(code, 200, d)
        order = json.loads(slots_order(FakeContainer.last.command))
        self.assertEqual((order["folder"], order["keys"], order["boxdeck"], order["models"]), ("linuxrootfs4", True, False, ["boxpro", "maker4k"]))
        self.assertEqual(self.run_child(**order)[0], 0)
        self.assertEqual(self.piece(token, len(data), b"x")[0], 400)

    def test_upload_refused(self):
        token = self.api("POST", "images/upload", {"size": 10, "password": ROOT_PASSWORD})[1]["token"]
        self.assertEqual(self.piece(token, 0, b"PK12", ctype=b"text/plain")[0], 403)
        self.assertEqual(self.piece(token, 0, b"PK12", **{"origin": b"http://evil.example"} if False else {})[0], 200)
        self.assertEqual(self.piece(token, 0, b"PK12"), (200, {"received": 4}))  # sent again after a lost answer
        self.assertEqual(self.piece("other", 4, b"x")[0], 400)
        self.assertEqual(self.piece(token, 6, b"x")[0], 400)
        self.assertEqual(self.piece(token, 4, b"1234567")[0], 400)
        self.assertEqual(self.api("POST", "images/install", {"id": "linuxrootfs4", "upload": token, "password": ROOT_PASSWORD})[0], 400)

    def test_following_the_process(self):
        body = {"id": "linuxrootfs4", "url": "https://x.org/i.zip", "password": ROOT_PASSWORD}
        self.assertEqual(self.api("POST", "images/install", dict(body, url="ftp://x/i.zip"))[0], 400)
        self.assertEqual(self.api("POST", "images/install", body)[0], 200)
        self.assertEqual(self.api("POST", "images/install", body)[0], 409)
        run, job = FakeContainer.last, core.controller().job
        run.output(b"@step Downloading\n@progress 12.5\nplain")
        self.assertEqual((job.message, job.progress, job.result["abortable"]), ("Downloading", 12.5, True))
        self.assertTrue(core.controller().cancel())
        self.assertTrue(os.path.exists(os.path.join(self.work, "cancel")))
        run.output(b" line\n@committed\n")
        self.assertFalse(core.controller().cancel())
        run.output(b"@done It is installed\n")
        run.closed(0)
        self.assertEqual((job.state, job.message), ("done", "It is installed"))

    def test_ends(self):
        for last, state in ((b"@error No room\n", "error"), (b"@cancelled\n", "cancelled"), (b"Killed\n", "error")):
            self.api("POST", "images/install", {"id": "linuxrootfs4", "url": "https://x.org/i.zip", "password": ROOT_PASSWORD})
            FakeContainer.last.output(last)
            FakeContainer.last.closed(1)
            self.assertEqual(core.controller().job.state, state)


if __name__ == "__main__":
    unittest.main()
