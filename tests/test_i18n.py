"""The languages: every text of the pages and of the receiver has its translation, and the TV screen
and the pages find it."""
import csv
import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from boxstubs import ROOT, Request
from BoxDeck import i18n, web

sys.path.insert(0, os.path.join(ROOT, "tools"))
import i18n as texts  # noqa: E402  (tools/i18n.py)

sys.modules.pop("i18n", None)
LANGS = list(i18n.names())  # the finished ones: a file without its name is still being written


def read(*path):
    with open(os.path.join(texts.PLUGIN, *path), encoding="utf-8") as f:
        return f.read()


class Catalogues(unittest.TestCase):
    def test_nothing_is_missing_or_left_over(self):
        """A new or changed text fails here until each language has it: python tools/i18n.py lists them.
        BOXDECK_WAITING=kab lets that language miss some (they show in English), to try a change on the receiver."""
        waiting = os.environ.get("BOXDECK_WAITING", "").split(",")
        for lang in LANGS:
            with self.subTest(lang):
                self.assertEqual([p for p in texts.problems(lang) if lang not in waiting or " missing: " not in p], [])

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "app")), "app/ isn't here (on a receiver)")
    def test_the_apps_texts(self):
        """The same for the app: python tools/i18n.py --app lists them. Its Kabyle waits while the file has no name."""
        with mock.patch.multiple(texts, LANG_DIR=os.path.join(texts.APP, "lang"), PARTS=("texts",)):
            for lang in texts.languages():
                with self.subTest(lang):
                    waiting = not texts.load(lang)["name"]
                    self.assertEqual([p for p in texts.problems(lang) if not waiting or " missing: " not in p], [])
            self.assertEqual(texts.languages(), sorted(i18n.names()))
        for path in texts.glob.glob(os.path.join(texts.APP, "lib", "**", "*.dart"), recursive=True):
            with open(path, encoding="utf-8") as f:
                src = f.read()
            self.assertEqual(re.findall(r"(?:Text|tooltip:|message:|hintText:|title:|ApiError)\s*\(?'(?!BoxDeck TV|Not an address)[A-Z][^']*", src), [], path)  # without tr()
            self.assertEqual(re.findall(r"(?<!String )\btr\((?!\s*')[^)]*", src), [], path)  # the tool finds only plain strings

    def test_the_menu_offers_the_files_that_have_a_name(self):
        self.assertEqual(i18n.names(), {**i18n.names(), "de": "Deutsch", "fr": "Français", "kab": "Taqbaylit", "ar": "العربية", "es": "Español",
                                          "it": "Italiano", "nl": "Nederlands", "pl": "Polski", "ru": "Русский", "tr": "Türkçe",
                                          "cs": "Čeština", "el": "Ελληνικά", "hu": "Magyar", "pt": "Português", "sk": "Slovenčina",
                                          "fa": "فارسی", "ro": "Română", "uk": "Українська"})
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(i18n, "LANG_DIR", folder):
            for name, content in (("it", '\ufeff{"name": "Italiano", "page": {}, "box": {}}'), ("kab", '{"name": "", "page": {}, "box": {}}'),
                                  ("xx", "{broken"), ("yy", '{"name": "No texts"}'), ("zz", "[]")):
                with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                    f.write(content)
            self.assertEqual(i18n.names(), {"it": "Italiano"})  # a broken file doesn't take the others away
            req = Request("GET", postpath=["list"])
            self.assertEqual(web.Lang().render_GET(req), b'LANG_NAMES = {"it": "Italiano"}')
            self.assertEqual(web.Lang().render_GET(Request("GET", postpath=["xx"])), b'TEXTS = {"page": {}, "box": {}}')
        with mock.patch.object(i18n, "LANG_DIR", os.path.join(folder, "gone")):
            self.assertEqual(i18n.names(), {})

    def test_the_menus_order(self):
        self.assertEqual(list(i18n.names()), ["cs", "de", "es", "fr", "it", "hu", "nl", "pl", "pt", "ro", "sk", "kab", "tr", "el", "ru", "uk", "ar", "fa"])

    def test_a_new_file_keeps_what_is_there(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(texts, "LANG_DIR", folder):
            with mock.patch.object(sys, "argv", ["i18n.py", "--new", "kab"]):
                texts.main()
                data = texts.load("kab")
                self.assertEqual((data["name"], set(data["box"].values())), ("", {""}))
                data["name"], data["page"]["Tuners"] = "Taqbaylit", "x"
                texts.save("kab", data)
                texts.main()
            self.assertEqual((texts.load("kab")["name"], texts.load("kab")["page"]["Tuners"]), ("Taqbaylit", "x"))

    def test_the_finder(self):
        found, _ = texts.literals("a(T`One ${T`two ${n}` + 'x'} three`, /['\"`]/, 'it\\'s'); // don't `\nb = T`last`;")
        self.assertEqual([(x.text, x.tagged) for x in found],
                         [("two {0}", True), ("x", False), ("One {0} three", True), ("it's", False), ("last", True)])
        page = texts._Page('<p title="A tip">Some <b>text</b></p><p data-t>On <b>one</b> line</p><code>not this</code><p>TV</p>')
        self.assertEqual(page.texts, {"A tip", "Some", "text", "On <b>one</b> line"})
        self.assertEqual(texts.key_of("Scanning %s: %d%%, %.1f MB"), "Scanning {0}: {1}%, {2} MB")

    def test_the_scripts_texts_are_marked(self):
        """A text without its T`` stays in English, and a variable named T hides the function."""
        for name in texts.PAGES:
            for script in texts._Page(read("web", name)).scripts:
                self.assertEqual([x.text for x in texts.literals(script)[0]
                                  if x.quote == "`" and not x.tagged and re.match(r"\s*[A-Z][a-z]+ [a-z]", x.text)], [], name)
                self.assertNotRegex(script, r"\b(T|tr|isolate) =[ >]")

    def test_no_translation_brings_a_tag(self):
        for lang in LANGS:
            for part in (texts.load(lang)[p] for p in ("page", "box")):
                for key, text in part.items():
                    self.assertEqual("<script" in text or "<img" in text, False, key)


class Sheet(unittest.TestCase):
    """The CSV with every language side by side: out for Excel, and back."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lang, self.csv = os.path.join(folder.name, "lang"), os.path.join(folder.name, "texts.csv")
        shutil.copytree(texts.LANG_DIR, self.lang)
        patch = mock.patch.object(texts, "LANG_DIR", self.lang)
        patch.start()
        self.addCleanup(patch.stop)

    def files(self):
        out = {}
        for name in os.listdir(self.lang):
            with open(os.path.join(self.lang, name), "rb") as f:
                out[name] = f.read()
        return out

    def write(self, rows, sep=",", encoding="utf-8-sig"):
        with open(self.csv, "w", encoding=encoding, newline="") as f:
            csv.writer(f, delimiter=sep).writerows(rows)

    def test_there_and_back_changes_nothing(self):
        before = self.files()
        for sep in ",;":
            with mock.patch.object(texts, "separator", return_value=sep):
                texts.export_csv(self.csv, ["xk"])
            with open(self.csv, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f, delimiter=sep))
            self.assertEqual((rows[0][:2], rows[0][-1], rows[1][:2]), (["part", "en"], "xk", ["name", "English"]))
            self.assertFalse([r[1] for r in rows if r[1][:1] in "=+@"])  # Excel would take it for a formula
            texts.import_csv(self.csv)
            self.assertEqual(self.files(), before)  # no empty xk.json either

    def test_a_new_language_and_a_correction(self):
        self.write([["part", "en", "fr", "xk"], ["name", "English", "Français", "New one"], ["page", "Tuners", "Syntoniseurs", " x "],
                    ["page", "Gone since", "a", "b"], ["page", "Dish signal", texts.load("fr")["page"]["Dish signal"], "Dish signal"], []], ";")
        de = self.files()["de.json"]
        out = texts.import_csv(self.csv)
        left = sum(" missing: " in p for p in texts.problems("fr")) if os.environ.get("BOXDECK_WAITING") else 0
        self.assertIn("fr: 0 added, 1 changed, 0 emptied; %d still to translate" % left, out)
        self.assertRegex(out[1], r"^xk: 3 added, 0 changed, 0 emptied; \d+ still")
        self.assertTrue([x for x in out if "Gone since" in x] and [x for x in out if "same as the English" in x])
        new = texts.load("xk")
        self.assertEqual((new["name"], new["page"]["Tuners"], new["page"]["Tuners and channels"]), ("New one", "x", ""))
        self.assertEqual(self.files()["de.json"], de)

    def test_a_mistake_writes_nothing(self):
        key = "Tuner {0}"
        before = self.files()
        for rows, says in (([["part", "en", "fr"], ["page", "Tuners", "x"], ["page", key, "Tuner"]], "Row 3, fr: not the same values"),
                           ([["part", "en", "fr"], ["page", "Tuners", "x"], ["page", "Tuners", "y"]], "twice"),
                           ([["part", "en", "fr", "fr"], ["page", "Tuners", "x", "y"]], "twice"),
                           ([["part", "en", "../fr"], ["page", "Tuners", "x"]], "Not a language code"),
                           ([["page", "Tuners", "x"]], "first row"), ([], "first row")):
            self.write(rows)
            with self.assertRaisesRegex(ValueError, says):
                texts.import_csv(self.csv)
        self.write([["part", "en", "fr"], ["page", "Tuners", "é"]], encoding="cp1252")
        with self.assertRaisesRegex(ValueError, "CSV UTF-8"):
            texts.import_csv(self.csv)
        self.assertEqual(self.files(), before)


class OnTheTv(unittest.TestCase):
    def speak(self, lang):
        module = types.SimpleNamespace(language=types.SimpleNamespace(getLanguage=lambda: lang))
        return mock.patch.dict(sys.modules, {"Components.Language": module})

    def test_the_receivers_language(self):
        with self.speak("fr_FR"):
            self.assertEqual(i18n._("Detect dishes"), "Détecter paraboles")
            self.assertEqual(i18n._("Web page and API: %s") % "http://x/", "Page web et API\u00a0: http://x/")
            self.assertEqual(i18n._("Not translated"), "Not translated")
        for other in ("en_GB", "xx_XX"):
            with self.speak(other):
                self.assertEqual(i18n._("Detect dishes"), "Detect dishes")
        with self.speak("kab_DZ"):
            self.assertEqual(i18n.language(), "kab")
        self.assertEqual(i18n._("Detect dishes"), "Detect dishes")  # an image without that module

    def test_messages_are_recognised_by_their_wording(self):
        with self.speak("de_DE"):
            self.assertEqual(i18n.tr("Port 8099 is taken by another program"), "Port 8099 ist von einem anderen Programm belegt")
            self.assertEqual(i18n.tr("Tuner A: not connected"), "Tuner A: nicht angeschlossen")  # the value is a text too
            self.assertEqual(i18n.tr("Scanning 7.0W: 50%, 12 services"), "Suche auf 7.0W: 50%, 12 Sender")
            self.assertEqual(i18n.tr("NewOS is installed, with BoxDeck, your SSH keys"), "NewOS ist installiert, mit BoxDeck, Ihre SSH-Schlüssel")
            self.assertEqual(i18n.tr("Aborted, going back: stopping oscam"), "Abgebrochen, zurück: oscam wird beendet")
            self.assertEqual(i18n.tr("Something else"), "Something else")

    def test_every_text_with_values_can_be_filled(self):
        """%s in _() are filled in the order of the English: each language has to keep it there."""
        tv = re.findall(r'\b_\("([^"]*%s[^"]*)"\)', read("plugin.py"))
        self.assertTrue(tv)
        for lang in LANGS:
            with self.speak(lang):
                for text in tv:
                    self.assertNotEqual(i18n._(text), "", text)
                    i18n._(text) % tuple("ab"[:text.count("%s")])


class Served(unittest.TestCase):
    def get(self, name):
        req = Request("GET", postpath=name.split("/"))
        return req, web.Lang().render_GET(req)

    def test_a_language_is_a_script(self):
        _, body = self.get("fr")
        self.assertTrue(body.startswith(b"TEXTS = {"))
        self.assertEqual(json.loads(body[8:]), {p: texts.load("fr")[p] for p in ("page", "box")})
        req, body = self.get("ru")
        self.assertIn("Тюнер".encode("utf-8"), body)

    def test_only_files_of_the_folder(self):
        for bad in ("xx", "../web/index", "", "fr.json"):
            _, body = self.get(bad)
            self.assertEqual(body, b"No such language")

    def test_open_before_logging_in(self):
        """The login page needs them, and they hold nothing private."""
        for path in (b"i18n.js", b"lang"):
            self.assertIn(path, web.OPEN_PATHS)
            self.assertIn(path, web.Root().children)

    def test_each_page_loads_the_script_first(self):
        for page in texts.PAGES:
            source = read("web", page)
            self.assertEqual(source.count('<script src="i18n.js"></script>'), 1, page)
            self.assertIn('<script src="lang/list"></script>\n<script src="i18n.js">', source, page)
            self.assertLess(source.index("i18n.js"), source.index("<style>"), page)
            self.assertIn("translatePage();", source, page)
