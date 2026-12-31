"""plugins.py: listing the installed plugins (folders, opkg packages, what needs what), removing
them as a job (backups first), restoring and deleting backups, restarting the GUI, and the API.
The tests build a box tree with opkg's info files and status in a temporary root; the commands
are recorded by FakeContainer, and the tests play their output."""
import importlib.util
import json
import marshal
import os
import sys
import time
import types
import unittest

import boxstubs
from boxstubs import FakeBox, FakeContainer, FAKE_SESSION, Request
from BoxDeck import core, plugins, web

P = plugins.PLUGIN_ROOT


class Tree(object):
    """Plugins and opkg packages under box.root."""

    def __init__(self, box):
        self.box = box
        self.status = []  # opkg status blocks

    def path(self, p):
        return os.path.join(self.box.root, p.lstrip("/"))

    def write(self, p, data=b"x" * 10):
        full = self.path(p)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)

    def plugin(self, pid, files=("plugin.py",), size=10):
        for f in files:
            self.write("%s/%s/%s" % (P, pid, f), b"x" * size)

    def package(self, name, files=(), version="1.0", depends=(), description=None, status="install ok installed"):
        """A package owning these box paths (folders listed as opkg does)."""
        lines, dirs = [], set()
        for f in files:
            parts = f.strip("/").split("/")
            for i in range(1, len(parts)):
                dirs.add("/" + "/".join(parts[:i]))
        lines = ["%s\t040755" % d for d in sorted(dirs)] + ["%s\t0100644" % f for f in files]
        self.write("/var/lib/opkg/info/%s.list" % name, ("\n".join(lines) + "\n").encode())
        block = ["Package: %s" % name, "Version: %s" % version]
        if depends:
            block.append("Depends: %s" % ", ".join(depends))
        block.append("Status: %s" % status)
        block.append("Description: " + (description or "%s version 1.0\n Does %s things" % (name, name)))
        self.status.append("\n".join(block))
        self.write("/var/lib/opkg/status", ("\n\n".join(self.status) + "\n").encode())

    def packaged(self, pid, pkg, extra=(), **kw):
        """A plugin folder with one file, from package pkg (plus extra files elsewhere)."""
        self.plugin(pid)
        for f in extra:
            self.write(f)
        self.package(pkg, ["%s/%s/plugin.py" % (P, pid)] + list(extra), **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.tree = Tree(self.box)
        FAKE_SESSION.opened.clear()

    def tearDown(self):
        self.box.close()

    def plugins(self):
        return {p["id"]: p for p in plugins.summary()["plugins"]}


class Listing(Base):

    def test_folders_with_and_without_a_package(self):
        self.tree.packaged("Extensions/PermanentClock", "enigma2-plugin-extensions-permanentclock", version="V1.1-r0",
                           description="enigma2-plugin-extensions-permanentclock version git-r0\n Shows the clock permanent on the screen")
        self.tree.plugin("Extensions/vavoo", files=("plugin.py", "lib/a.py"), size=100)
        self.tree.plugin("SystemPlugins/Hotplug")
        self.tree.write("%s/Extensions/__init__.pyc" % P)
        ps = self.plugins()
        self.assertEqual(sorted(ps), ["Extensions/PermanentClock", "Extensions/vavoo", "SystemPlugins/Hotplug"])
        clock = ps["Extensions/PermanentClock"]
        self.assertEqual((clock["packages"], clock["version"], clock["description"], clock["size"]),
                         (["enigma2-plugin-extensions-permanentclock"], "V1.1-r0", "Shows the clock permanent on the screen", 10))
        vavoo = ps["Extensions/vavoo"]
        self.assertEqual((vavoo["packages"], vavoo["size"], vavoo["title"], vavoo["kind"]), ([], 200, "vavoo", "Extensions"))
        self.assertEqual(ps["SystemPlugins/Hotplug"]["caution"], plugins.CAUTION["SystemPlugins/Hotplug"])

    def test_size_counts_the_package_files_outside_the_folder(self):
        self.tree.packaged("Extensions/Chromium", "chromium2", extra=("/usr/bin/chromium",))
        self.assertEqual(self.plugins()["Extensions/Chromium"]["size"], 20)

    def test_the_page_s_own_plugins_are_needed(self):
        for pid in plugins.NEEDED:
            self.tree.plugin(pid)
        ps = self.plugins()
        self.assertEqual({pid: ps[pid]["needed"] for pid in plugins.NEEDED}, plugins.NEEDED)

    def test_what_needs_a_package(self):
        self.tree.packaged("Extensions/Chromium", "chromium2")
        self.tree.packaged("Extensions/Chromium2HbbTV", "chromium2-hbbtv", depends=["chromium2 (>= 1.0)", "python3-core"])
        self.tree.package("chromium2-cdm", ["/usr/lib/libcdm.so"], depends=["chromium2"])  # no plugin folder
        self.tree.package("hbbtv-extra", ["/usr/lib/libx.so"], depends=["chromium2-hbbtv | other"])  # indirect
        ps = self.plugins()
        self.assertEqual(ps["Extensions/Chromium"]["needed_by"], ["Extensions/Chromium2HbbTV"])
        self.assertEqual(ps["Extensions/Chromium"]["also_removes"], ["chromium2-cdm", "hbbtv-extra"])
        self.assertEqual((ps["Extensions/Chromium2HbbTV"]["needed_by"], ps["Extensions/Chromium2HbbTV"]["also_removes"]),
                         ([], ["hbbtv-extra"]))

    def test_what_the_receiver_s_software_needs_is_needed(self):
        # as on the box: the skin's package and teletext are needed by enigma2, which every plugin needs
        self.tree.packaged("Extensions/MyMetrixLite", "enigma2-plugin-skins-metrix-atv")
        self.tree.packaged("Extensions/Tuxtxt", "libtuxtxt32bpp0")
        self.tree.package("enigma2", ["/usr/bin/enigma2"], depends=["enigma2-plugin-skins-metrix-atv", "libtuxtxt32bpp0"])
        self.tree.packaged("Extensions/IPSAT", "ipsat", depends=["enigma2"])
        ps = self.plugins()
        for pid in ("Extensions/MyMetrixLite", "Extensions/Tuxtxt"):
            p = ps[pid]
            self.assertEqual((p["needed"], p["needed_by"], p["also_removes"]),
                             ("the receiver's own software (enigma2) depends on it", [], []))
            with self.assertRaisesRegex(ValueError, "can't be removed: the receiver's own software"):
                plugins.remove([pid])
        self.assertIsNone(ps["Extensions/IPSAT"]["needed"])

    def test_image_package_groups_stay(self):
        self.tree.packaged("Extensions/CrashReporter", "crashreporter")
        self.tree.packaged("Extensions/Bitrate", "bitrate")
        self.tree.package("packagegroup-oea-distro-openatv", [], depends=["crashreporter", "python3-core"])
        p = self.plugins()["Extensions/CrashReporter"]
        self.assertEqual((p["needed"], p["also_removes"], p["groups"]), (None, [], ["packagegroup-oea-distro-openatv"]))
        plugins.remove(["Extensions/CrashReporter"])
        self.assertIn("opkg remove --force-depends crashreporter || exit 2", FakeContainer.last.command)
        FakeContainer.last.closed(0)
        plugins.remove(["Extensions/Bitrate"])  # in no group: a plain removal
        self.assertIn("opkg remove bitrate || exit 2", FakeContainer.last.command)

    def test_the_skin_in_use_s_settings_get_a_warning(self):
        self.tree.write("/etc/enigma2/settings", b"config.misc.x=1\nconfig.skin.primary_skin=pDreamy-FHD/skin.xml\n")
        self.tree.packaged("Extensions/AtileHD", "atilehd")
        self.tree.packaged("Extensions/Aglare", "aglare")
        loaded = [types.SimpleNamespace(path="%s/Extensions/AtileHD" % P, name="pDreamy-FHD Setup", description="Personalize your Skin"),
                  types.SimpleNamespace(path="%s/Extensions/Aglare" % P, name="Setup Aglare", description="For the Aglare-FHD skin")]
        sys.modules["Components.PluginComponent"] = types.SimpleNamespace(plugins=types.SimpleNamespace(pluginList=loaded))
        try:
            ps = self.plugins()
        finally:
            del sys.modules["Components.PluginComponent"]
        self.assertEqual(ps["Extensions/AtileHD"]["caution"], "the settings of the skin in use (pDreamy-FHD)")
        self.assertIsNone(ps["Extensions/Aglare"]["caution"])

    def test_one_package_with_two_folders(self):
        self.tree.plugin("Extensions/OpenWebif")
        self.tree.plugin("Extensions/WebInterface")
        self.tree.package("openwebif", ["%s/Extensions/OpenWebif/plugin.py" % P, "%s/Extensions/WebInterface/plugin.py" % P])
        ps = self.plugins()
        self.assertEqual(ps["Extensions/OpenWebif"]["same_package"], ["Extensions/WebInterface"])
        self.assertEqual(ps["Extensions/OpenWebif"]["size"], 20)

    def test_packages_no_longer_installed_are_ignored(self):
        self.tree.plugin("Extensions/Old")
        self.tree.package("old", ["%s/Extensions/Old/plugin.py" % P], status="deinstall ok not-installed")
        self.assertEqual(self.plugins()["Extensions/Old"]["packages"], [])

    def test_title_and_description_from_the_loaded_plugins(self):
        self.tree.packaged("Extensions/PermanentClock", "permanentclock")
        # descriptors carry box paths: the plugin's folder, wherever ROOT is
        loaded =[types.SimpleNamespace(path="%s/Extensions/PermanentClock" % P, name="Permanent Clock", description=""),
                  types.SimpleNamespace(path="%s/Extensions/PermanentClock/" % P, name="Permanent Clock", description="Clock on screen")]
        sys.modules["Components.PluginComponent"] = types.SimpleNamespace(plugins=types.SimpleNamespace(pluginList=loaded))
        try:
            p = self.plugins()["Extensions/PermanentClock"]
        finally:
            del sys.modules["Components.PluginComponent"]
        self.assertEqual((p["title"], p["description"]), ("Permanent Clock", "Clock on screen"))


class Removing(Base):

    def setUp(self):
        super().setUp()
        self.tree.packaged("Extensions/Chromium", "chromium2", extra=("/usr/bin/chromium",))
        self.tree.packaged("Extensions/Chromium2HbbTV", "chromium2-hbbtv", depends=["chromium2"])
        self.tree.package("chromium2-cdm", ["/usr/lib/libcdm.so"], depends=["chromium2"])
        self.tree.write("/usr/lib/libcdm.so")
        self.tree.plugin("Extensions/vavoo", files=("plugin.py", "x/y.py"))
        self.tree.plugin("Extensions/BoxDeck")
        self.backups = os.path.join(self.box.root, plugins.BACKUP_DIR.lstrip("/"))

    def remove(self, ids):
        job = plugins.remove(ids)
        return job, FakeContainer.last

    def test_refused(self):
        for ids, error in ((["Extensions/Nope"], "Unknown plugin: Extensions/Nope"),
                           (["Extensions/BoxDeck"], "can't be removed: this plugin"),
                           (["Extensions/Chromium"], "needed by, or comes with, Extensions/Chromium2HbbTV: tick it too"),
                           ([], "Give the plugins"), ("Extensions/vavoo", "Give the plugins"), ([1], "Give the plugins")):
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, error):
                plugins.remove(ids)
        self.assertIsNone(core.controller().job)

    def test_refused_while_a_job_runs(self):
        plugins.remove(["Extensions/vavoo"])
        with self.assertRaisesRegex(core.Busy, "plugins is running"):
            plugins.remove(["Extensions/Chromium2HbbTV"])

    def test_backs_up_everything_then_removes_dependents_first(self):
        job, c = self.remove(["Extensions/Chromium", "Extensions/Chromium2HbbTV", "Extensions/vavoo"])
        units = [u["label"] for u in job.result["units"]]
        self.assertEqual(units, ["vavoo", "chromium2-cdm", "chromium2-hbbtv", "chromium2"])
        cmd = c.command
        order = [cmd.index("@backup %d" % i) for i in range(4)] + [cmd.index("@remove %d" % i) for i in range(4)]
        self.assertEqual(order, sorted(order), "every backup before any removal")
        self.assertIn("opkg remove chromium2-hbbtv || exit 2", cmd)
        self.assertIn("rm -rf %s" % plugins._rooted(P + "/Extensions/vavoo"), cmd.replace("'", ""))
        # each unit: a file list for tar (paths that exist, relative to the root) and a manifest
        stamp = job.result["backups"][0][len("vavoo-"):-len(".tar.gz")]
        with open(os.path.join(self.backups, "chromium2-%s.files" % stamp)) as f:
            self.assertEqual(f.read().split(), ["usr/lib/enigma2/python/Plugins/Extensions/Chromium/plugin.py", "usr/bin/chromium"])
        with open(os.path.join(self.backups, "chromium2-%s.json" % stamp)) as f:
            m = json.load(f)
        self.assertEqual((m["package"], m["plugins"], m["titles"], m["files"]), ("chromium2", ["Extensions/Chromium"], ["Chromium"], 2))
        with open(os.path.join(self.backups, "vavoo-%s.files" % stamp)) as f:
            self.assertEqual(sorted(f.read().split()), ["usr/lib/enigma2/python/Plugins/Extensions/vavoo/plugin.py",
                                                        "usr/lib/enigma2/python/Plugins/Extensions/vavoo/x/y.py"])

    def test_progress_and_success(self):
        job, c = self.remove(["Extensions/vavoo"])
        c.output(b"@backup 0\n")
        self.assertEqual((job.progress, job.message), (0, "Backing up vavoo"))
        c.output(b"@remove 0\nsome output\n")
        self.assertEqual((job.progress, job.message), (50, "some output"))
        self.assertFalse(plugins.summary()["restart_needed"])
        c.closed(0)
        self.assertEqual((job.state, job.result["removed"]), ("done", ["vavoo"]))
        self.assertIn("Restart the TV interface", job.message)
        self.assertTrue(plugins.summary()["restart_needed"])

    def test_a_failed_backup_removes_nothing_and_leaves_no_archive(self):
        job, c = self.remove(["Extensions/vavoo"])
        c.output(b"@backup 0\ntar: something wrong\n")
        c.closed(1)
        self.assertEqual((job.state, job.result["removed"]), ("error", []))
        self.assertIn("nothing was removed", job.message)
        self.assertEqual(os.listdir(self.backups), [])
        self.assertFalse(plugins.summary()["restart_needed"])

    def test_a_failed_removal_says_what_went_before(self):
        job, c = self.remove(["Extensions/Chromium", "Extensions/Chromium2HbbTV"])
        c.output(b"@backup 0\n@backup 1\n@backup 2\n@remove 0\n@remove 1\nCollected errors\n")
        c.closed(2)
        self.assertEqual((job.state, job.result["removed"]), ("error", ["chromium2-cdm"]))
        self.assertEqual(job.message, "Removing chromium2-hbbtv failed (exit 2); removed before it: chromium2-cdm")
        self.assertTrue(plugins.summary()["restart_needed"])

    def test_not_cancelled_halfway(self):
        job, _ = self.remove(["Extensions/vavoo"])
        self.assertFalse(core.controller().cancel())
        self.assertEqual(job.state, "running")


class Backups(Base):

    def setUp(self):
        super().setUp()
        self.dir = os.path.join(self.box.root, plugins.BACKUP_DIR.lstrip("/"))
        os.makedirs(self.dir)
        self.add("vavoo-20261222-101500", {"label": "vavoo", "package": None, "titles": ["vavoo"], "created": "2026-12-22 10:15:00"})
        self.add("permanentclock-20261223-090000", {"label": "permanentclock", "package": "permanentclock",
                                                     "titles": ["PermanentClock"], "created": "2026-12-23 09:00:00"})

    def add(self, base, manifest):
        with open(os.path.join(self.dir, base + ".tar.gz"), "wb") as f:
            f.write(b"x" * 5)
        with open(os.path.join(self.dir, base + ".json"), "w") as f:
            json.dump(manifest, f)

    def test_listed_newest_first(self):
        b = plugins.summary()["backups"]
        self.assertEqual([x["file"] for x in b], ["permanentclock-20261223-090000.tar.gz", "vavoo-20261222-101500.tar.gz"])
        self.assertEqual((b[0]["size"], b[0]["package"]), (5, "permanentclock"))

    def test_restore(self):
        job = plugins.restore("permanentclock-20261223-090000.tar.gz")
        c = FakeContainer.last
        self.assertIn("tar xzf %s -C %s" % (os.path.join(self.dir, "permanentclock-20261223-090000.tar.gz"), self.box.root),
                      c.command.replace("'", ""))
        c.output(b"@restore 0\n")
        c.closed(0)
        self.assertEqual(job.state, "done")
        self.assertIn("Restored PermanentClock", job.message)
        self.assertIn("opkg no longer lists the package permanentclock", job.message)
        self.assertTrue(plugins.summary()["restart_needed"])
        self.assertEqual([b["file"] for b in plugins.backups()], ["vavoo-20261222-101500.tar.gz"], "the same as what is installed: gone")
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith("permanentclock")], [])
        self.assertIn("&& sync", c.command)  # on the disk before the backup goes

    def test_restore_failing(self):
        job = plugins.restore("vavoo-20261222-101500.tar.gz")
        FakeContainer.last.closed(2)
        self.assertEqual((job.state, job.message), ("error", "Restoring vavoo failed (exit 2)"))
        self.assertEqual(len(plugins.backups()), 2, "the backup is kept")
        self.assertFalse(plugins.summary()["restart_needed"])

    def test_only_listed_backups(self):
        for name in ("nope-20261222-101500.tar.gz", "../vavoo-20261222-101500.tar.gz", None, 3):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "No such backup"):
                plugins.restore(name)

    def test_delete(self):
        r = plugins.delete_backup("vavoo-20261222-101500.tar.gz")
        self.assertEqual([b["file"] for b in r["backups"]], ["permanentclock-20261223-090000.tar.gz"])
        self.assertEqual(sorted(os.listdir(self.dir)), ["permanentclock-20261223-090000.json", "permanentclock-20261223-090000.tar.gz"])


class ListsWritten(Base):
    """Which plugin writes a favourites list: from the file names in the plugins' code."""

    def code(self, pid, source, magic=importlib.util.MAGIC_NUMBER):
        self.tree.write("%s/%s/plugin.pyc" % (P, pid), magic + b"\0" * 12 + marshal.dumps(compile(source, "plugin.py", "exec")))

    def answer(self):
        for _ in range(200):
            data = plugins.lists_written()
            if data["ready"]:
                return data["lists"]
            time.sleep(0.02)
        self.fail("never ready")

    def lists(self, *names):
        for n in names:
            self.box.favourites(n, n, [])

    def test_from_compiled_code_source_and_libraries(self):
        self.code("Extensions/Alpha", "def f(c):\n def g():\n  return f'userbouquet.alpha_{c}.tv'\n return g")
        self.tree.write("%s/Extensions/Beta/lib/a.py" % P, b"NAME = 'userbouquet.beta_%s.tv'\n")
        self.tree.write("%s/SystemPlugins/Gamma/g.so" % P, b"\x7fELF\0\xffuserbouquet.gamma.\0more\0")
        self.lists("userbouquet.alpha_fr.tv", "userbouquet.beta_x.tv", "userbouquet.gamma.main.radio", "userbouquet.mine.tv")
        self.assertFalse(plugins.lists_written()["ready"])  # read on a thread
        self.assertEqual(self.answer(), {"userbouquet.alpha_fr.tv": "Alpha", "userbouquet.beta_x.tv": "Beta", "userbouquet.gamma.main.radio": "Gamma"})
        self.tree.plugin("Extensions/New")  # a plugin more: read again
        self.assertFalse(plugins.lists_written()["ready"])
        self.answer()

    def test_never_a_plugin_that_only_mentions_a_list(self):
        self.code("Extensions/Alpha", "a = 'userbouquet.favourites.tv', 'userbouquet.LastScanned.tv', 'userbouquet.', 'userbouquet.%s.tv', 'userbouquet.*.tv'")
        self.code("Extensions/Old", "a = 'userbouquet.old_'", magic=b"old!")  # another Python's: not read
        self.tree.write("%s/Extensions/Broken/plugin.pyc" % P, importlib.util.MAGIC_NUMBER + b"\0" * 12 + b"userbouquet.broken_")
        self.code("Extensions/One", "a = 'userbouquet.both_'")
        self.code("Extensions/Two", "a = 'userbouquet.both_'")
        self.code("Extensions/BoxDeck", "a = 'userbouquet.boxdeck_'")
        self.lists("userbouquet.favourites.tv", "userbouquet.LastScanned.tv", "userbouquet.old_a.tv", "userbouquet.broken_a.tv", "userbouquet.both_a.tv", "userbouquet.boxdeck_1_2.tv")
        self.assertEqual(self.answer(), {})

    def test_the_most_precise_name_wins(self):
        self.code("Extensions/Tool", "a = 'userbouquet.tv_'")
        self.code("Extensions/Maker", "a = 'userbouquet.tv_maker_'")
        self.lists("userbouquet.tv_maker_fr.tv")
        self.assertEqual(self.answer(), {"userbouquet.tv_maker_fr.tv": "Maker"})


class Restart(Base):

    def test_opens_enigma2_s_restart_screen(self):
        standby = sys.modules["Screens.Standby"]  # boxstubs' stand-in
        standby.TryQuitMainloop = "TryQuitMainloop"
        try:
            self.assertEqual(plugins.restart(), {"restarting": True, "gui_started": core.STARTED})
            self.assertEqual(FAKE_SESSION.opened, [], "the answer leaves first")
            for cb in plugins._restart_timer.callback:  # the timer fires (a fresh one per restart)
                cb()
        finally:
            del standby.TryQuitMainloop
        self.assertEqual(FAKE_SESSION.opened, [("TryQuitMainloop", (3,))])


class Api(Base):

    def call(self, method, path, body=None):
        req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=path.split("/"))
        data = json.loads(web.Api().render(req))
        return req.code, data

    def test_routes(self):
        self.tree.plugin("Extensions/vavoo")
        self.tree.plugin("Extensions/BoxDeck")
        code, data = self.call("GET", "plugins")
        self.assertEqual((code, [p["id"] for p in data["plugins"]]), (200, ["Extensions/BoxDeck", "Extensions/vavoo"]))
        self.assertEqual(self.call("POST", "plugins/remove", {"ids": ["Extensions/BoxDeck"]})[0], 400)
        code, data = self.call("POST", "plugins/remove", {"ids": ["Extensions/vavoo"]})
        self.assertEqual((code, data["job"]["kind"], data["job"]["state"]), (200, "plugins", "running"))
        self.assertEqual(self.call("POST", "plugins/remove", {"ids": ["Extensions/vavoo"]})[0], 409)
        self.assertEqual(self.call("POST", "restart", {})[0], 409)
        self.assertEqual(self.call("POST", "plugins/restore", {"backup": "x"})[0], 400)
        self.assertEqual(self.call("POST", "plugins/nothing", {})[0], 400)


if __name__ == "__main__":
    unittest.main()
