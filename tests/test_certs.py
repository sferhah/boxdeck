"""certs.py: the HTTPS certificates given to the receiver's other systems."""
import json
import os
import stat
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import boxstubs  # noqa: F401  (the fakes)
from boxstubs import ROOT_PASSWORD, FakeBox, Request
from BoxDeck import acme, auth, certs, slots, web

NAME = "tv.example.org"
FILES = {"boxdeck-tls.key": "own key", "boxdeck-tls.crt": "own crt", "boxdeck-acme.key": "account", "boxdeck-acme.pem": "key and chain"}


class Certs(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        self.part = os.path.join(self.box.dir, "part")
        for n in (1, 2, 3):
            for d in ("usr/bin", "etc/enigma2"):
                os.makedirs(os.path.join(self.part, "linuxrootfs%d" % n, d))
            self.put(n, "usr/bin/enigma2", "")
        cmdline = os.path.join(self.box.dir, "cmdline")
        self.write(cmdline, "root=/dev/mmcblk0p23 rootsubdir=linuxrootfs2 rootfstype=ext4")
        for thing, name, new in ((slots, "CMDLINE", cmdline), (slots, "mount", lambda *a: None), (slots, "unmount", lambda *a: None),
                                 (slots.tempfile, "mkdtemp", lambda prefix: self.part), (certs, "FOLDER", self.box.dir)):
            p = mock.patch.object(thing, name, new)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def write(path, text):
        with open(path, "w", newline="") as f:
            f.write(text)

    def put(self, n, name, text):
        self.write("%s/linuxrootfs%d/%s" % (self.part, n, name), text)

    def on(self, n):
        folder = "%s/linuxrootfs%d/etc/enigma2" % (self.part, n)
        out = {}
        for name in os.listdir(folder):
            with open(folder + "/" + name) as f:
                out[name] = f.read()
        return out

    def trusted(self, **settings):
        for name, text in FILES.items():
            self.write("%s/%s" % (self.box.dir, name), text)
        auth.save_settings(https_name=NAME, **settings)

    def post(self, body):
        req = Request("POST", body=json.dumps(body).encode(), postpath=["security", "certificate"])
        return web.Api().render(req), req

    def test_the_same_files_as_the_others_use(self):
        self.assertEqual([os.path.basename(p) for p in (auth.SETTINGS, auth.TLS_KEY, auth.TLS_CERT, acme.CERT, acme.ACCOUNT_KEY, acme.DUCKDNS_TOKEN)],
                         [certs.SETTINGS, *certs.OWN, certs.CERT, certs.ACCOUNT_KEY, certs.TOKEN])

    def test_on_the_other_systems(self):
        self.trusted(lan_login=True)
        self.put(1, "etc/enigma2/boxdeck-settings.json", '{"lan_login": false, "x": 1}')
        self.assertEqual([(r["name"], r["done"], r["error"]) for r in certs.install()],
                         [("linuxrootfs1", True, None), ("linuxrootfs3", True, None)])
        got = self.on(1)
        self.assertEqual(json.loads(got.pop("boxdeck-settings.json")), {"lan_login": False, "x": 1, "https_name": NAME, "https_check": "port"})
        self.assertEqual(got, FILES)
        self.assertEqual(self.on(2), {})  # this one, whose files are in FOLDER
        if os.name == "posix":
            self.assertEqual({stat.S_IMODE(os.stat("%s/linuxrootfs1/etc/enigma2/%s" % (self.part, n)).st_mode) for n in FILES}, {0o600})

    def test_one_that_renewed_it_keeps_its_own(self):
        self.trusted()
        certs.install()
        self.put(1, "etc/enigma2/boxdeck-acme.pem", "renewed there")
        self.assertEqual([r["done"] for r in certs.install()], [False, False])
        self.assertEqual(self.on(1)["boxdeck-acme.pem"], "renewed there")

    def test_a_new_system_gets_boxdecks_own_too(self):
        root = self.part + "/linuxrootfs3"
        self.assertFalse(certs.copy_to(root))
        for name in certs.OWN:
            self.write("%s/%s" % (self.box.dir, name), FILES[name])
        self.assertTrue(certs.copy_to(root))
        self.assertEqual(sorted(self.on(3)), sorted(certs.OWN))
        with self.assertRaises(ValueError):
            certs.install()  # the screen's button is for a trusted one

    def test_the_root_password_is_needed(self):
        self.trusted()
        for password in ("", "wrong"):
            self.post({"images": True, "password": password})
            self.assertEqual(self.on(1), {})
        raw, req = self.post({"images": True, "password": ROOT_PASSWORD})
        self.assertEqual((req.code, [i["done"] for i in json.loads(raw)["images"]]), (200, [True, True]))
        self.assertEqual(auth.settings()["https_name"], NAME)  # and it isn't taken for "stop using it"

    def test_one_that_fails_does_not_stop_the_rest(self):
        self.trusted()
        real = certs._write

        def write(root, name, data):
            if "linuxrootfs1" in root:
                raise OSError("disk full")
            real(root, name, data)
        with mock.patch.object(certs, "_write", write):
            self.assertEqual([(r["done"], r["error"]) for r in certs.install()], [(False, "disk full"), (True, None)])


if __name__ == "__main__":
    unittest.main()
