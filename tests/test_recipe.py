"""The recipes the images' teams build BoxDeck with (packaging/): they must follow the plugin."""
import ast
import hashlib
import os
import re
import sys
import unittest

from boxstubs import ROOT

sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_ipk  # noqa: E402

# Python's modules by package. Where openATV (its own split) and OpenEmbedded differ, both are needed.
PACKAGES = {
    "core": "__future__ binascii collections importlib marshal re select unicodedata sys",
    "misc core": "base64 contextlib datetime ipaddress os shutil signal stat struct subprocess time traceback types typing",
    "misc crypt": "hashlib", "misc netclient": "hmac secrets", "misc threading": "threading", "misc compression": "bz2 tarfile",
    "compression": "zipfile", "core compression": "zlib", "core fcntl": "fcntl", "core netclient": "urllib", "misc io": "io socket ssl", "io": "tempfile", "netclient": "http",
    "shell": "shlex", "ctypes": "ctypes", "html": "html", "json": "json", "xml": "xml", "twisted-web": "twisted",
    "cryptography": "cryptography", "pyopenssl": "OpenSSL"}
ENIGMA2 = {"enigma", "Components", "Plugins", "Screens", "Tools", "BoxDeck"}


class OeAlliance(unittest.TestCase):
    FOLDER, LICENCES = "oe-alliance", 2

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "packaging", cls.FOLDER, "enigma2-plugin-extensions-boxdeck.bb"), encoding="utf-8") as f:
            cls.text = f.read()

    def names(self, variable):
        found = re.search(r'^%s:\$\{PN\} = "([^"]*)"' % variable, self.text, re.M)
        self.assertTrue(found, variable)
        return set(found.group(1).replace("\\\n", " ").split())

    def test_the_licences_are_the_ones_it_was_written_for(self):
        sums = re.findall(r"file://(\S+);md5=([0-9a-f]{32})", self.text)
        self.assertEqual(len(sums), self.LICENCES)
        for path, md5 in sums:  # a build stops when a licence file changes
            with open(os.path.join(ROOT, path), "rb") as f:
                self.assertEqual(hashlib.md5(f.read().replace(b"\r\n", b"\n")).hexdigest(), md5, path)

    def test_every_python_module_has_its_package(self):
        packages = {module: names.split() for names, modules in PACKAGES.items() for module in modules.split()}
        needs = self.names("RDEPENDS") | self.names("RRECOMMENDS")
        for path, content in make_ipk.sources().items():
            if not path.endswith(".py"):
                continue
            for node in ast.walk(ast.parse(content, path)):
                modules = ([a.name for a in node.names] if isinstance(node, ast.Import)
                           else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
                for module in {m.split(".")[0] for m in modules} - ENIGMA2:
                    self.assertIn(module, packages, "%s: which package has it? Add it here and to the recipe" % path)
                    for package in packages[module]:
                        self.assertIn("python3-" + package, needs, "%s imports %s" % (path, module))

    def test_the_same_extras_as_our_package(self):
        found = re.search(r"^Recommends: (.*)$", make_ipk.CONTROL, re.M)
        self.assertEqual(self.names("RRECOMMENDS"), set(found.group(1).split(", ")))

    def test_the_sources_are_in_and_only_releases_are_built(self):
        self.assertNotRegex(self.text, r"(?m)^\s*(require|inherit)\b.*compileall")  # it would leave the .py files out
        self.assertIn(";branch=release\"", self.text)
        self.assertNotIn("\r", self.text)


class OpenPli(OeAlliance):
    FOLDER, LICENCES = "openpli", 3

    def test_the_revision_is_left_to_their_own_file(self):  # reporefs.conf, where they fix it for a release
        self.assertNotIn("SRCREV", self.text)


if __name__ == "__main__":
    unittest.main()
