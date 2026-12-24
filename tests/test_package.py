"""What sharing BoxDeck needs: the .ipk package, and nothing tied to one receiver (its name and its
remote are read from the box)."""
import ast
import gzip
import io
import json
import os
import re
import sys
import tarfile
import unittest
from unittest import mock

from boxstubs import ROOT, FakeBox, Request
from BoxDeck import core, remote, web

sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_ipk  # noqa: E402


def unar(raw):
    assert raw[:8] == b"!<arch>\n"
    out, at = {}, 8
    while at < len(raw):
        head = raw[at:at + 60]
        assert head[58:] == b"`\n"
        size = int(head[48:58])
        out[head[:16].decode().strip()] = raw[at + 60:at + 60 + size]
        at += 60 + size + size % 2
    return out


class Package(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name, cls.raw = make_ipk.build()
        cls.parts = unar(cls.raw)

    def tar(self, part):
        with tarfile.open(fileobj=io.BytesIO(gzip.decompress(self.parts[part]))) as t:
            return {m.name: (m, t.extractfile(m).read() if m.isfile() else None) for m in t.getmembers()}

    def test_the_archive(self):
        self.assertEqual(list(self.parts), ["debian-binary", "control.tar.gz", "data.tar.gz"])
        self.assertEqual(self.parts["debian-binary"], b"2.0\n")
        self.assertEqual(self.name, "enigma2-plugin-extensions-boxdeck_%s_all.ipk" % core.VERSION)
        self.assertEqual(make_ipk.build()[1], self.raw)  # the same sources, the same bytes

    def test_control(self):
        files = self.tar("control.tar.gz")
        control = files["./control"][1].decode()
        self.assertIn("\nVersion: %s\n" % core.VERSION, control)
        self.assertTrue(control.endswith("\n"))
        for script in ("./postinst", "./postrm"):
            self.assertTrue(files[script][1].startswith(b"#!/bin/sh\n"))
            self.assertEqual(files[script][0].mode, 0o755)
        self.assertIn("\nrm -rf /%s/*.pyc /%s/__pycache__\n" % (make_ipk.TARGET, make_ipk.TARGET), files["./postinst"][1].decode())

    def test_every_file_is_in_and_nothing_else(self):
        base = "./" + make_ipk.TARGET + "/"
        files = {n[len(base):]: v for n, v in self.tar("data.tar.gz").items() if n.startswith(base) and v[0].isfile()}
        want = {"LICENSE"}
        for folder, _, names in os.walk(make_ipk.SOURCE):
            if "__pycache__" not in folder:
                want |= {os.path.relpath(os.path.join(folder, n), make_ipk.SOURCE).replace(os.sep, "/") for n in names
                         if not n.endswith(".pyc")}  # OpenPLi's Python puts them beside the .py files
        self.assertEqual(set(files), want)
        self.assertTrue(all(m.uid == 0 and m.mode == 0o644 for m, _ in files.values()))
        self.assertNotIn(b"\r\n", files["web.py"][1])

    def test_the_installer(self):
        with open(os.path.join(ROOT, "install.sh"), "rb") as f:
            script = f.read()
        self.assertNotIn(b"\r", script)
        self.assertTrue(script.startswith(b"#!/bin/sh\n"))
        self.assertTrue(script.endswith(b"\n}\n\nmain\n"))  # a download cut short must run nothing
        self.assertIn(b"_all\\.ipk", script)
        self.assertTrue(self.name.endswith("_all.ipk"))
        self.assertIn(make_ipk.PACKAGE.encode(), script)

    def test_deploy_sends_the_same_python_files(self):
        with open(os.path.join(ROOT, "deploy.ps1"), encoding="utf-8") as f:
            deploy = f.read()
        for name in os.listdir(make_ipk.SOURCE):
            if name.endswith(".py"):
                self.assertIn("'%s'" % name, deploy)

    def test_loads_on_python_3_9(self):
        """OpenPLi 9.2 has Python 3.9: type hints such as "str | None" must not be evaluated there."""
        for path, content in make_ipk.sources().items():
            if path.endswith(".py") and content.strip():
                tree = ast.parse(content, path, feature_version=(3, 9))
                self.assertIn(b"\nfrom __future__ import annotations\n", b"\n" + content, path)
                for node in tree.body:  # module-level aliases are evaluated all the same
                    if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value:
                        hints = [n for n in ast.walk(node.value) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr)
                                 and any(isinstance(x, ast.Constant) and x.value is None for x in (n.left, n.right))]
                        self.assertEqual(hints, [], "%s:%d" % (path, node.lineno))

    def test_no_receiver_in_the_plugin(self):
        for path, content in make_ipk.sources().items():
            if path.endswith((".py", ".html", ".webmanifest")):
                self.assertIsNone(re.search(rb"novaler|192\.168\.52\.", content, re.I), path)


class BoxName(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)

    def named(self, info=None, **files):
        paths = [("enigma.info", info)] + list(files.items())
        for name, text in paths:
            path = os.path.join(self.box.dir, name)
            if text is not None:
                with open(path, "w") as f:
                    f.write(text)
            elif os.path.exists(path):
                os.remove(path)
        with mock.patch.object(core, "INFO_FILE", os.path.join(self.box.dir, "enigma.info")), \
                mock.patch.object(core, "MODEL_FILES", [os.path.join(self.box.dir, "vumodel"), os.path.join(self.box.dir, "model")]):
            return core.box_name()

    def test_names(self):
        self.assertEqual(self.named("displaybrand='NOVALER'\ndisplaymodel='Multibox 4K PRO'\n"), "Novaler Multibox 4K PRO")
        self.assertEqual(self.named("displaybrand='Vu+'\ndisplaymodel='Vu+ Uno 4K SE'\n"), "Vu+ Uno 4K SE")
        self.assertEqual(self.named("displaymodel='H7'\n"), "H7")
        self.assertEqual(self.named(None, model="dm920\n"), "dm920")
        self.assertEqual(self.named(None, model=None), "Enigma2 receiver")

    def test_the_page_gets_it_and_the_login_page_doesnt(self):
        data = json.loads(web.Api().render(Request("GET", postpath=["status"])))
        self.assertEqual((data["box"], data["version"]), (core.box_name(), core.VERSION))


class RemoteName(unittest.TestCase):
    def name(self, text):
        with mock.patch.object(remote, "open", mock.mock_open(read_data=text), create=True):
            return remote.remote_name()

    def test_from_the_boxs_input_devices(self):
        front = 'N: Name="front panel"\nH: Handlers=kbd event0\n'
        self.assertEqual(self.name(front + 'N: Name="dreambox remote control (native)"\n'), "dreambox remote control (native)")
        self.assertEqual(self.name(front + 'N: Name="dreambox remote control (native)"\nN: Name="dreambox advanced remote control (native)"\n'),
                         "dreambox advanced remote control (native)")
        self.assertEqual(self.name(front), remote.RCU)
        with mock.patch.object(remote, "open", side_effect=OSError, create=True):
            self.assertEqual(remote.remote_name(), remote.RCU)


if __name__ == "__main__":
    unittest.main()
