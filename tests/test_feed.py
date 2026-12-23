"""feed.py: the plugins of the image's package lists, what opkg may do for one of them, installing it."""
import json
import os
import unittest

import boxstubs  # noqa: F401  (the receiver's modules)
from boxstubs import FakeContainer, Request
from BoxDeck import core, feed, plugins, web
from test_plugins import Base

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


if __name__ == "__main__":
    unittest.main()
