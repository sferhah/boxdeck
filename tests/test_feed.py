"""feed.py: the plugins of the image's package lists, what opkg may do for one of them, installing it."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import boxstubs  # noqa: F401  (the receiver's modules)
from boxstubs import FakeContainer, ROOT, Request
from BoxDeck import auth, core, feed, ipk, plugins, web
from test_plugins import Base

sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_ipk  # noqa: E402

CLOCK = "enigma2-plugin-extensions-permanentclock"
LIST = """Package: %s
Version: 1.1-r0
Depends: python3-core
Section: base
Size: 2000
Description: enigma2-plugin-extensions-permanentclock version git-r0
 Shows the clock

Package: enigma2-plugin-extensions-vavoo
Version: 1.97
Section: misc
Size: 11000000
Description: enigma2-plugin-extensions-vavoo version git-r0

Package: enigma2-plugin-extensions-vavoo-dev
Version: 1.97
Section: devel
Size: 700
Description: development

Package: enigma2-plugin-systemplugins-hotplug
Version: 2
Size: 5
Description: systemplugins-hotplug

Package: enigma2-plugin-extensions-webinterface
Version: 1
Size: 9

Package: enigma2-plugin-skins-big
Version: 1
Size: 9

Package: enigma2-plugin-extensions-$(reboot)
Version: 1
Size: 9

Package: python3-core
Version: 3.14
Size: 500
""" % CLOCK


class Feed(Base):
    def setUp(self):
        super().setUp()
        self.saved = {n: getattr(feed, n) for n in ("_free", "_offers", "_sizes", "_read_at", "_error", "_reading")}
        feed._free = lambda: 10 ** 9
        feed._offers, feed._sizes, feed._read_at, feed._error, feed._reading = {}, {}, 0.0, "", None
        self.tree.package("enigma2", ["/usr/bin/enigma2"])

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(feed, n, v)
        super().tearDown()

    def read(self, text=LIST, retval=0, output=b""):
        self.assertTrue(feed.available()["busy"])
        c = FakeContainer.last
        if text:
            self.tree.write(feed.LISTS + "/openatv-all", text.encode())
        c.output(output)
        c.closed(retval)
        return feed.available()

    def test_the_plugins_of_the_lists(self):
        self.tree.plugin("Extensions/Vavoo")
        d = self.read()
        self.assertIn("opkg -l ", FakeContainer.last.command)
        self.assertEqual((d["busy"], d["error"]), (False, ""))
        self.assertEqual([(p["name"], p["kind"], p["size"], p["description"], p["present"]) for p in d["plugins"]],
                         [("hotplug", "SystemPlugins", 5, "", False), ("permanentclock", "Extensions", 2000, "Shows the clock", False),
                          ("vavoo", "Extensions", 11000000, "", True)])
        self.tree.package(CLOCK, [])
        self.assertEqual([p["name"] for p in feed.available()["plugins"]], ["hotplug", "vavoo"])

    def test_lists_that_cannot_be_read(self):
        d = self.read(text="", retval=1, output=b"Downloading x\n * wget: bad address\nDownloading y\n")
        self.assertEqual((d["busy"], d["error"]), (False, "The image's package lists could not be read: wget: bad address"))
        feed._read_at -= feed.RETRY + 1
        self.assertTrue(feed.available()["busy"], "asked again later")

    def test_one_list_missing_is_no_error(self):
        self.assertEqual(self.read(retval=1, output=b"one failed\n")["error"], "")

    def test_what_is_refused(self):
        have = {"ffmpeg": None, "enigma2": None}
        for lines, why in ((["Installing lib (1) on root", "Installing p (1.0) on root"], ""),
                           (["Installing p (1) on root", "Upgrading ffmpeg (1) to ffmpeg (2) on root"], "upgrade ffmpeg"),
                           (["Upgrading ffmpeg from 1 to 2 on root.", "Installing p (1) on root"], "upgrade ffmpeg"),
                           (["Removing package enigma2 from root...", "Installing p (1) on root"], "remove enigma2"),
                           (["Installing enigma2 (2) on root", "Installing p (1) on root"], "replace enigma2"),
                           (["Installing kernel-image-uimage-4.4.176 (4.4.176) on root", "Installing p (1) on root"], "a kernel"),
                           (["Installing kernel-4.4.176 (4.4.176) on root", "Installing p (1) on root"], "a kernel"),
                           (["Installing openmultiboot (1.0) on root", "Installing p (1) on root"], "a boot manager"),
                           (["Installing p (10.5+git1) on root."], ""),
                           (["Installing kernel-module-tun (4) on root", "Installing p (1) on root"], ""),
                           ([], "doesn't say")):
            with self.subTest(lines=lines):
                got = feed.plan(lines, "p", have)[1]
                self.assertTrue(got == "" if not why else why in got, got)

    def test_installs(self):
        self.read()
        job = feed.install(CLOCK)
        c = FakeContainer.last
        self.assertIn("--noaction install %s" % CLOCK, c.command)
        c.output(b"@check 0\nInstalling python3-core (3.14) on root\nInstalling %s (1.1) on root\n" % CLOCK.encode())
        c.closed(0)
        self.assertEqual((job.state, job.progress), ("running", 0))
        self.assertIsNot(FakeContainer.last, c)
        c = FakeContainer.last
        self.assertNotIn("--noaction", c.command)
        c.output(b"@install 0\nConfiguring\n")
        self.assertEqual(job.progress, 50)
        self.assertTrue(any("It needs 1 more: python3-core" in x for x in job.log))
        self.tree.package("python3-core", [])
        self.tree.package(CLOCK, [])
        c.closed(0)
        self.assertEqual((job.state, job.message), ("done", "Installed permanentclock. Restart the TV interface to load it."))
        self.assertEqual(job.result["installed"], [CLOCK, "python3-core"])
        self.assertTrue(plugins.summary()["restart_needed"])

    def refused(self, output, retval=0):
        self.read()
        job = feed.install(CLOCK)
        c = FakeContainer.last
        c.output(b"@check 0\n" + output)
        c.closed(retval)
        self.assertIs(FakeContainer.last, c, "nothing more is run")
        self.assertEqual(job.state, "error")
        self.assertIn("Nothing was changed", job.message)
        return job

    def test_an_upgrade_is_refused(self):
        job = self.refused(b"Installing %s (1) on root\nUpgrading ffmpeg (1) to ffmpeg (2) on root\n" % CLOCK.encode())
        self.assertIn("it would also upgrade ffmpeg", job.message)

    def test_opkg_cannot(self):
        job = self.refused(b" * nothing provides libx\n", 255)
        self.assertTrue(any("nothing provides libx" in x for x in job.log))

    def test_no_room(self):
        feed._free = lambda: feed.SPARE
        self.assertIn("enough room", self.refused(b"Installing %s (1) on root\n" % CLOCK.encode()).message)

    def test_a_failed_installation_says_what_is_there(self):
        self.read()
        job = feed.install(CLOCK)
        FakeContainer.last.output(b"@check 0\nInstalling python3-core (3) on root\nInstalling %s (1) on root\n" % CLOCK.encode())
        FakeContainer.last.closed(0)
        self.tree.package("python3-core", [])
        FakeContainer.last.output(b"@install 0\n")
        FakeContainer.last.closed(255)
        self.assertEqual(job.message, "Installing permanentclock failed (exit 255); installed before that: python3-core")

    def test_only_plugins_of_the_lists(self):
        self.read()
        for name in ("python3-core", "enigma2-plugin-extensions-$(reboot)", "enigma2-plugin-extensions-vavoo-dev", "/tmp/x.ipk", None, 3):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Not a plugin"):
                feed.install(name)
        with self.assertRaisesRegex(ValueError, "this page depends on it"):
            feed.install("enigma2-plugin-extensions-webinterface")
        self.tree.package(CLOCK, [])
        with self.assertRaisesRegex(ValueError, "already installed"):
            feed.install(CLOCK)

    def test_one_thing_at_a_time(self):
        self.read()
        feed._read_at -= feed.FRESH + 1
        feed.available()
        with self.assertRaisesRegex(core.Busy, "being read"):
            feed.install(CLOCK)

    def test_api(self):
        def call(method, path, body=None):
            req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=path.split("/"))
            return json.loads(web.Api().render(req)), req.code
        self.assertTrue(call("GET", "plugins/available")[0]["busy"])
        self.read()
        self.assertEqual(call("POST", "plugins/install", {"package": "nope"})[1], 400)
        d, code = call("POST", "plugins/install", {"package": CLOCK})
        self.assertEqual((code, d["job"]["params"]["action"]), (200, "install"))
        self.assertEqual(call("POST", "plugins/install", {"package": CLOCK})[1], 409)


class FromAFile(Base):
    """A package sent by the browser."""
    NAME = "enigma2-plugin-extensions-mine"

    def setUp(self):
        super().setUp()
        self.saved = {n: getattr(feed, n) for n in ("_free", "_offers", "_sizes", "_read_at", "_reading")}
        feed._free = lambda: 10 ** 9
        feed._offers, feed._sizes, feed._read_at, feed._reading = {"x": {}}, {}, feed.time.monotonic(), None
        feed.incoming.close()
        self.tree.package("enigma2", ["/usr/bin/enigma2"])
        patch = mock.patch.object(auth, "check_password", lambda password: password == "right")
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(feed, n, v)
        super().tearDown()

    def call(self, path, body):
        req = Request("POST", body=json.dumps(body).encode(), postpath=path.split("/"))
        return json.loads(web.Api().render(req)), req.code

    def piece(self, token, at, data):
        req = Request("POST", {"token": token, "at": str(at)}, data, headers={b"content-type": b"application/octet-stream"})
        return json.loads(web.Upload().render(req)), req.code

    def package(self, name=NAME, files=("Extensions/Mine/plugin.py",), root=plugins.PLUGIN_ROOT, control=None):
        control = "Package: %s\nVersion: 2.0\n" % name if control is None else control
        return make_ipk.ar([("debian-binary", b"2.0\n"), ("control.tar.gz", make_ipk.tar_gz({"control": (control.encode(), 0o644)})),
                            ("data.tar.gz", make_ipk.tar_gz({(root + "/" + f).lstrip("/"): (b"x" * 10, 0o644) for f in files}))])

    def send(self, data, size=700):
        d, code = self.call("plugins/upload", {"size": len(data), "password": "right"})
        self.assertEqual(code, 200, d)
        for at in range(0, len(data), size):
            self.assertEqual(self.piece(d["token"], at, data[at:at + size])[1], 200)
        return d["token"]

    def start(self, data, dry=None, retval=0):
        """Send it, install it, and play the check: ipk.py's own answer, then opkg's."""
        d, code = self.call("plugins/install", {"upload": self.send(data)})
        self.assertEqual(code, 200, d)
        self.job, c = core.controller().job, FakeContainer.last
        self.assertIn("ipk.py", c.command)
        self.assertIn("--noaction --force-reinstall --force-downgrade install", c.command)
        try:
            info = ipk.read(self.tree.path(feed.FILE))
        except Exception as e:
            info, retval = {"error": str(e)}, 1
        c.output(b"@check 0\n" + json.dumps(info).encode() + b"\n" + (b"Installing %s (2.0) on root\n" % self.NAME.encode() if dry is None else dry))
        c.closed(retval)
        return c

    def test_a_new_plugin(self):
        first = self.start(self.package())
        c = FakeContainer.last
        self.assertIsNot(c, first)
        self.assertNotIn("--noaction", c.command)
        self.assertNotIn("@backup", c.command)
        c.output(b"@install 0\n")
        self.tree.package(self.NAME, [plugins.PLUGIN_ROOT + "/Extensions/Mine/plugin.py"], version="2.0")
        c.closed(0)
        self.assertEqual((self.job.state, self.job.message), ("done", "Installed mine. Restart the TV interface to load it."))
        self.assertEqual(self.job.result["installed"], [self.NAME])
        self.assertTrue(plugins.summary()["restart_needed"])
        self.assertFalse(os.path.exists(self.tree.path(feed.FILE)))

    def test_the_lists_are_read_first_if_they_are_old(self):
        self.assertNotIn(" update", self.start(self.package()).command)
        FakeContainer.last.closed(1)
        feed._read_at -= feed.FRESH + 1
        self.assertIn(" update >/dev/null 2>&1; opkg", self.start(self.package()).command)

    def test_the_version_there_is_backed_up(self):
        self.tree.packaged("Extensions/Mine", self.NAME)
        self.tree.plugin("Extensions/Mine", files=("added.py", "__pycache__/plugin.pyc"))
        self.start(self.package())
        c = FakeContainer.last
        self.assertLess(c.command.index("@backup 0; tar czf"), c.command.index("@install 0"))
        manifest = plugins._rooted(plugins.BACKUP_DIR + "/" + self.job.result["backups"][0][:-7] + ".json")
        with open(manifest) as f:
            d = json.load(f)
        self.assertEqual((d["package"], d["version"], d["plugins"], d["files"]), (self.NAME, "1.0", ["Extensions/Mine"], 2))
        c.output(b"@backup 0\n")
        c.closed(1)
        self.assertEqual(self.job.message, "A backup failed (exit 1): nothing was changed")
        self.assertFalse(os.path.exists(manifest))

    def test_a_folder_without_a_package_is_backed_up(self):
        self.tree.plugin("Extensions/My plugin (1)")
        self.start(self.package(files=("Extensions/My plugin (1)/plugin.py",)))
        self.assertRegex(self.job.result["backups"][0], r"^My_plugin__1_-\d{8}-\d{6}\.tar\.gz$")

    def refused(self, why, data, **more):
        first = self.start(data, **more)
        self.assertIs(FakeContainer.last, first, "nothing more is run")
        self.assertEqual(self.job.state, "error")
        self.assertIn(why, self.job.message)
        self.assertFalse(os.path.exists(self.tree.path(feed.FILE)))

    def test_what_is_refused(self):
        self.tree.package("ffmpeg", ["/usr/bin/ffmpeg"])
        ours = b"Installing %s (2.0) on root\n" % self.NAME.encode()
        self.refused("also upgrade ffmpeg", self.package(), dry=ours + b"Upgrading ffmpeg from 1 to 2 on root\n")
        self.refused("also remove ffmpeg", self.package(), dry=ours + b"Removing ffmpeg (1) from root\n")
        self.refused("also install a kernel", self.package(), dry=ours + b"Installing kernel-5.1 (5) on root\n")
        self.refused("opkg can't install it", self.package(), dry=b"does not have a compatible architecture\n", retval=255)
        self.assertTrue(any("compatible architecture" in x for x in self.job.log))
        self.assertFalse(any('"package"' in x for x in self.job.log))
        self.refused("it isn't a plugin", self.package("busybox", ("busybox",), "/bin"), dry=b"Installing busybox (2) on root\n")
        self.refused("it isn't a plugin", self.package("enigma2"), dry=b"Installing enigma2 (2) on root\n")
        self.refused("how the receiver starts", self.package(files=("STARTUP",), root="/boot"))
        self.refused("this page depends on it", self.package(files=("Extensions/OpenWebif/plugin.py",)))
        self.refused("This isn't a plugin package (.ipk)", self.package(control="Version: 1\n"))
        self.refused("This isn't a plugin package (.ipk)", self.package()[:-300])
        feed._free = lambda: feed.SPARE
        self.refused("enough room", self.package())

    def test_boxdeck_itself_is_taken(self):
        first = self.start(self.package(files=("Extensions/BoxDeck/plugin.py",)))
        self.assertIsNot(FakeContainer.last, first)

    def test_sending(self):
        self.assertEqual(self.call("plugins/upload", {"size": 5, "password": "wrong"})[1], 403)
        self.assertEqual(self.call("plugins/upload", {"size": 5})[1], 403)
        self.assertEqual(self.call("plugins/upload", {"size": feed.FILE_MAX + 1, "password": "right"})[0]["error"], "The file is too large (100 MB at most)")
        token = self.call("plugins/upload", {"size": 20, "password": "right"})[0]["token"]
        self.assertEqual(self.piece(token, 0, b"PK12")[0]["error"], "This isn't a plugin package (.ipk)")
        self.assertEqual(self.piece("other", 0, ipk.MAGIC)[1], 400)
        self.assertEqual(self.piece("\u00e9", 0, ipk.MAGIC)[1], 400)
        self.assertEqual(self.piece(token, 0, ipk.MAGIC)[0], {"received": 8})
        for wrong in (token, "other", True, [1]):
            self.assertEqual(self.call("plugins/install", {"upload": wrong})[1], 400)
        token = self.send(self.package())
        self.assertEqual(self.call("plugins/install", {"upload": token})[1], 200)
        self.assertEqual(self.call("plugins/install", {"upload": token})[1], 400, "a token is used once")

    def test_reading_a_package(self):
        d = ipk.read(self.write(make_ipk.build()[1]))
        self.assertEqual((d["package"], d["version"], d["plugins"], d["boot"]), (make_ipk.PACKAGE, core.VERSION, ["Extensions/BoxDeck"], []))
        self.assertGreater(d["size"], 500000)
        out = subprocess.run([sys.executable, "-I", ipk.__file__, self.write(b"!<arch>\nrubbish")], stdout=subprocess.PIPE)
        self.assertEqual((out.returncode, list(json.loads(out.stdout))), (1, ["error"]))

    def write(self, data):
        self.tree.write("/tmp/a.ipk", data)
        return self.tree.path("/tmp/a.ipk")


if __name__ == "__main__":
    unittest.main()
