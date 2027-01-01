"""web.py: the profiles API as the page calls it, the page's screens, and the answers before the plugin starts."""
import json
import os
import re
import unittest
from html.parser import HTMLParser

from boxstubs import FakeBox, Request, ref
from BoxDeck import auth, core, web

FR2, TV5 = ref(0x245A), ref(0x1B03, 0x3FE, stype=1)


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.box.channel(FR2, "FRANCE 2")
        self.box.channel(TV5, "TV5MONDE")
        self.box.favourites("userbouquet.fr.tv", "TNT Fr", [FR2])
        self.box.favourites("userbouquet.mix.tv", "Mix", [TV5])

    def tearDown(self):
        self.box.close()


class ProfilesApi(Base):
    def call(self, method, path="profiles", body=None, args=None):
        req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=path.split("/"), args=args)
        return req, json.loads(web.Api().render(req))

    def profile(self, **kw):
        p = {"username": "salon", "password": "secret1", "bouquets": ["userbouquet.fr.tv"], "qualities": ["raw"]}
        p.update(kw)
        return p

    def test_get_gives_profiles_lists_qualities_and_the_server(self):
        req, data = self.call("GET")
        self.assertEqual(req.code, 200)
        self.assertEqual(data["profiles"], [])
        self.assertEqual([b["file"] for b in data["bouquets"]], ["userbouquet.fr.tv", "userbouquet.mix.tv"])
        self.assertEqual(data["qualities"], ["raw", "fhd", "hd", "sd", "low"])
        self.assertEqual(data["server"], "http://192.168.52.184:8099")  # the IPTV addresses are on 8099 only

    def test_add_change_rename_and_delete(self):
        req, data = self.call("POST", body=self.profile())
        self.assertEqual((req.code, [p["username"] for p in data["profiles"]]), (200, ["salon"]))
        _, data = self.call("POST", body=self.profile(original="salon", username="living", bouquets=["userbouquet.mix.tv"]))
        self.assertEqual(data["profiles"], [{"username": "living", "password": "secret1", "bouquets": ["userbouquet.mix.tv"], "qualities": ["raw"]}])
        _, data = self.call("POST", "profiles/delete", {"username": "living"})
        self.assertEqual(data["profiles"], [])

    def test_bad_profiles_are_refused_with_the_reason(self):
        self.call("POST", body=self.profile())
        for bad, reason in ((self.profile(username="Salon"), "already a profile"),  # names differ by case only
                            (self.profile(username="a b"), "username"),
                            (self.profile(username="x", password="p/w"), "password"),
                            (self.profile(username="x", bouquets=[]), "at least one favourites list"),
                            (self.profile(username="x", bouquets=["userbouquet.nope.tv"]), "Unknown favourites list"),
                            (self.profile(username="x", qualities=[]), "at least one stream quality"),
                            (self.profile(username="x", original="gone"), "No profile gone")):
            req, data = self.call("POST", body=bad)
            self.assertEqual(req.code, 400, bad)
            self.assertIn(reason, data["error"])
        self.assertEqual([p["username"] for p in self.call("GET")[1]["profiles"]], ["salon"])

    def test_new_password_is_url_safe(self):
        pw = self.call("GET", "profiles/password")[1]["password"]
        self.assertRegex(pw, r"^[A-Za-z0-9_-]{12}$")

    def test_post_body_must_be_a_json_object(self):
        for raw in (b"[1, 2]", b"\"text\"", b"{broken"):
            req = Request("POST", body=raw, postpath=["profiles"])
            data = json.loads(web.Api().render(req))
            self.assertEqual(req.code, 400, raw)
            self.assertIn("error", data)

class OwnPort(Base):
    """The plugin's own port has everything, so it works without OpenWebif; links keep the port."""

    def setUp(self):
        super().setUp()
        from BoxDeck import xtream
        xtream.save_profile({"original": None, "username": "salon", "password": "secret1",
                             "bouquets": ["userbouquet.fr.tv"], "qualities": ["raw"]})
        self.box.picon(FR2)

    def test_the_own_port_serves_everything_at_the_top(self):
        root = web.Root()
        children = web._Wrapper(root).children
        for path in (b"api", b"stream", b"watch", b"remote", b"screen", b"mpegts.js", b"hls.js", b"iptv",
                     b"player_api.php", b"get.php", b"xmltv.php", b"live", b"picon"):
            self.assertIn(path, children)
        self.assertNotIn(b"boxdeck", children)  # no folder: :8099/ is the page
        self.assertIs(children[b"api"], root.children[b"api"])  # the same resources as port 80's /boxdeck/

    def test_the_page_is_at_the_top_of_the_own_port(self):
        wrapper = web._Wrapper(web.Root())
        for path in (b"", b"index.html"):
            self.assertIs(wrapper.getChild(path, Request("GET")), wrapper)
        req = Request("GET", postpath=[""])
        req.path = b"/"
        self.assertIn(b"port-warning", wrapper.render_GET(req))
        self.assertIsInstance(wrapper.getChild(b"boxdeck", Request("GET")), web.resource.NoResource)

    def test_links_keep_the_port_the_app_used(self):
        auth = {"username": "salon", "password": "secret1"}
        m3u = web.Xtream("m3u").render(Request("GET", args=auth, port=web.FALLBACK_PORT)).decode()
        self.assertIn("http://192.168.52.184:8099/live/salon/secret1/", m3u)
        self.assertIn('tvg-logo="http://192.168.52.184:8099/picon/', m3u)
        self.assertIn("http://192.168.52.184:8099/xmltv.php?", m3u)
        on80 = web.Xtream("m3u").render(Request("GET", args=auth)).decode()
        self.assertIn("http://192.168.52.184/live/salon/secret1/", on80)
        info = json.loads(web.Xtream("api").render(Request("GET", args=auth, port=web.FALLBACK_PORT)))
        self.assertEqual((info["server_info"]["url"], info["server_info"]["port"]), ("192.168.52.184", "8099"))

    def test_logos_only_from_the_picon_folder(self):
        name = "_".join(FR2.split(":")[:10]).upper() + ".png"
        req = Request("GET", postpath=[name])
        self.assertEqual(web.Picon().render_GET(req), b"")
        self.assertEqual((req.code, req.headers[b"Content-Type"]), (200, b"image/png"))
        for bad in ("../lamedb5", "nothere.png", "picon/../../x.png"):
            req = Request("GET", postpath=bad.split("/"))
            web.Picon().render_GET(req)
            self.assertEqual(req.code, 404, bad)


class OwnPortConflict(Base):
    """When another program has port 8099, the API's status, the page and the TV screen say so."""

    def setUp(self):
        super().setUp()
        import sys
        self.reactor = sys.modules["twisted.internet"].reactor
        self.saved = (self.reactor.listenTCP, dict(web.OWN_PORT))

    def tearDown(self):
        self.reactor.listenTCP = self.saved[0]
        web.OWN_PORT.clear()
        web.OWN_PORT.update(self.saved[1])
        super().tearDown()

    def listen(self, error=None):
        def fake(port, site):
            if error:
                raise error
        self.reactor.listenTCP = fake
        web.listen_own_port(web.Root())

    def status(self):
        req = Request("GET", postpath=["status"])
        return json.loads(web.Api().render(req))["own_port"]

    def test_a_taken_port_is_reported(self):
        self.listen(OSError("Couldn't listen on any:8099: [Errno 98] Address already in use."))
        self.assertEqual(self.status(), {"port": 8099, "listening": False, "error": "Port 8099 is taken by another program"})
        from BoxDeck import plugin
        self.assertIn("Port 8099 is taken by another program", plugin.url_line())

    def test_another_failure_gives_its_reason(self):
        self.listen(OSError("Permission denied"))
        self.assertIn("could not be opened: Permission denied", self.status()["error"])

    def test_an_open_port(self):
        self.listen()
        self.assertEqual(self.status(), {"port": 8099, "listening": True, "error": None})
        from BoxDeck import plugin
        from unittest import mock
        with mock.patch.object(plugin, "_ip", lambda: "192.168.52.184"):
            self.assertEqual(plugin.page_url(), "http://192.168.52.184:8099/")  # the TV screen and its QR code
            self.assertEqual(plugin.url_line(), "Web page and API: http://192.168.52.184:8099/")
            self.listen(OSError("Address already in use"))  # then only OpenWebif's folder has it
            self.assertEqual(plugin.page_url(), "http://192.168.52.184/boxdeck/")

    def test_the_iptv_server_is_the_own_port_wherever_the_page_was_opened(self):
        self.listen()
        req = Request("GET", postpath=["profiles"])  # the page opened on port 80
        self.assertEqual(json.loads(web.Api().render(req))["server"], "http://192.168.52.184:8099")
        self.listen(OSError("Address already in use"))  # the IPTV addresses are on 8099 only, taken or not
        self.assertEqual(json.loads(web.Api().render(Request("GET", postpath=["profiles"])))["server"], "http://192.168.52.184:8099")

    def test_openwebif_gets_only_the_redirect(self):
        import sys
        import types
        mounted = []
        names = ["Plugins.Extensions", "Plugins.Extensions.WebInterface", "Plugins.Extensions.WebInterface.WebChilds",
                 "Plugins.Extensions.WebInterface.WebChilds.Toplevel"]
        for n in names:
            sys.modules[n] = types.ModuleType(n)
        sys.modules[names[-1]].addExternalChild = lambda child: mounted.append(child) or True
        try:
            self.reactor.listenTCP = lambda port, site: None
            self.assertTrue(web.register())
        finally:
            for n in names:
                del sys.modules[n]
        self.assertEqual([c[0] for c in mounted], ["boxdeck"])  # no player_api.php, get.php... on port 80
        self.assertIsInstance(mounted[0][1], web.ToOwnPort)

    def test_port_80_sends_browsers_to_the_own_port(self):
        self.listen()
        for uri, to in ((b"/boxdeck/", b"/"), (b"/boxdeck", b"/"), (b"/boxdeck?x=1", b"/?x=1"),
                        (b"/boxdeck/watch?worker=0", b"/watch?worker=0"), (b"/boxdeck/api/status", b"/api/status"),
                        (b"/boxdeck/#plugins", b"/#plugins")):
            req = Request("GET", postpath=uri.split(b"?")[0].decode().split("/")[2:], uri=uri)
            self.assertEqual(web.ToOwnPort(web.Root()).render(req), b"")
            self.assertEqual(req.code, 307)
            self.assertEqual(req.headers[b"Location"], b"http://192.168.52.184:8099" + to, uri)

    def test_port_80_serves_the_plugin_when_the_own_port_is_not_open(self):
        self.listen(OSError("Address already in use"))
        req = Request("GET", postpath=["api", "status"], uri=b"/boxdeck/api/status")
        status = json.loads(web.ToOwnPort(web.Root()).render(req))
        self.assertEqual((req.code, status["own_port"]["listening"]), (200, False))
        req = Request("GET", postpath=[""], uri=b"/boxdeck/")
        req.path = b"/boxdeck/"
        self.assertIn(b"port-warning", web.ToOwnPort(web.Root()).render(req))

    def test_the_page_shows_the_warning_on_every_screen(self):
        with open(web.PAGE, encoding="utf-8") as f:
            page = f.read()
        warning = page.index('id="port-warning"')
        self.assertLess(warning, page.index('<section'))  # outside the screens' sections
        self.assertIn("showPortWarning(s.own_port)", page)


class PageScreens(unittest.TestCase):
    """index.html: the menu's screens and the sections that make them up must match."""

    @classmethod
    def setUpClass(cls):
        class Collect(HTMLParser):
            def __init__(self):
                super().__init__()
                self.links, self.sections, self.ids = [], [], []

            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if "id" in a:
                    self.ids.append(a["id"])
                if tag == "a" and "data-screen" in a:
                    self.links.append((a["data-screen"], a.get("href")))
                if tag == "section":
                    self.sections.append(a.get("data-screen"))

        with open(web.PAGE, encoding="utf-8") as f:
            cls.text = f.read()
        cls.page = Collect()
        cls.page.feed(cls.text)

    def test_ticking_a_channel_moves_no_row(self):
        self.assertLess(self.page.ids.index("fav-items"), self.page.ids.index("fav-ticked"))  # the bar opens below them

    def test_watch_opens_in_its_own_tab(self):
        # a named target: clicking again goes back to the same tab, not a second stream on the tuner
        self.assertRegex(self.text, r'<a href="watch"[^>]* target="boxdeck-watch"')
        self.assertRegex(self.text, r'<a href="remote"[^>]* target="boxdeck-remote"')

    def test_a_profiles_password_waits_for_its_eye(self):
        self.assertIn("...hiddenPassword(p)", self.text)
        self.assertNotIn("el('code', {}, p.password)", self.text)
        self.assertIn("shown ? p.password : '••••••••'", self.text)

    def test_every_menu_link_has_a_screen_and_every_screen_a_link(self):
        linked = [s for s, _ in self.page.links]
        self.assertEqual(len(linked), len(set(linked)))
        self.assertEqual(set(linked), {s for s in self.page.sections if s})
        for s, href in self.page.links:
            self.assertEqual(href, "#" + s)

    def test_the_script_knows_every_screen(self):
        for s, _ in self.page.links:
            self.assertRegex(self.text, r"\b%s: T`" % s)

    def test_only_the_job_card_is_on_every_screen(self):
        self.assertEqual(self.page.sections.count(None), 1)

    def test_questions_are_asked_in_the_pages_own_window(self):
        # the browser's own boxes ignore the page's language and theme, and can be blocked: askFirst() instead
        folder = os.path.dirname(web.PAGE)
        for name in ("index.html", "watch.html", "remote.html", "login.html", "i18n.js"):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r"\b(alert|confirm|prompt)\(", name)
        calls = re.findall(r"(\w+) askFirst\([^)]", self.text)  # without await the answer would always count as yes
        self.assertEqual(set(calls), {"await", "function"})
        self.assertEqual(len(calls), len(re.findall(r"\baskFirst\([^)]", self.text)))

    def test_the_watch_page_chooses_the_channel_of_a_broadcast(self):
        """A frequency's table names all its channels: without the patch, the player takes the first."""
        folder = os.path.dirname(web.PAGE)
        with open(os.path.join(folder, "vendor", "mpegts.js"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("program_number_"), 3)
        with open(os.path.join(folder, "watch.html"), encoding="utf-8") as f:
            self.assertIn("config.programNumber = parseInt(it.ref.split(':')[3], 16)", f.read())

    def test_the_signal_screen_always_says_which_satellites_are_read(self):
        # an almost empty graph looks like a dish that doesn't work, when its satellite just wasn't being watched
        note = self.text.index('<p class="sig-note">With the TV on, only the satellite of the channel being watched is read.')
        self.assertLess(note, self.text.index('<div id="sig-charts"'))

    def test_an_installed_plugins_backup_has_its_buttons_beside_it(self):
        # at the row's end they seemed to act on the plugin, as if it had been removed
        start = self.text.index("function installedRow(")
        row = self.text[start:self.text.index("function removedRow(")]
        self.assertRegex(row, r"T`Older backup: .*`, backupButtons\(b\)\)")
        self.assertEqual(row.count("backupButtons"), 1)

    def test_the_icon_beside_the_name_opens_the_logins(self):
        head = self.text[self.text.index('<div class="head">'):self.text.index('<div class="links">')]
        self.assertIn('onclick="openAccount()"', head)
        popup = self.text[self.text.index('<dialog id="account"'):]
        popup = popup[:popup.index("</dialog>")]
        for button in ('id="account-logout" hidden onclick="logout(false)"', 'id="account-logout-all" hidden onclick="logout(true)"'):
            self.assertIn(button, popup)
        # always there, greyed when this browser has no login
        self.assertIn("show('account-logout', true); document.getElementById('account-logout').disabled = !sec.logged_in;", self.text)

    def test_a_dragged_row_survives_the_rows_being_drawn_again(self):
        # scrolling a long list while dragging draws more of it: the pointer is held by the box, and the rows are found again
        self.assertIn("box.setPointerCapture(pointer)", self.text)
        self.assertNotIn("grip.setPointerCapture", self.text)
        self.assertNotRegex(self.text, r"cursor: ?grab")  # the browser's own hand, always white: not the system's, as on the rest of the row
        for what in ("lists", "items"):
            self.assertIn("  box.scrollTop = top;\n  if (FAV.drag) FAV.drag('%s');" % what, self.text)

    def test_the_root_password_is_asked_for_in_the_window(self):
        # one field for every action, in the question's window; only changing the password has its own form
        fields = re.findall(r'<input type="password" id="([^"]+)"', self.text)
        self.assertEqual(set(fields), {"ask-pass", "pw-current", "pw-new", "pw-again", "cert-token", "src-pass"})
        calls = re.findall(r"(\w+) withPassword\([^)]", self.text)
        self.assertLessEqual(set(calls), {"await", "function"})
        self.assertIn("data.error === 'Wrong password'", self.text)  # auth.py's wording: the window then asks again
        with self.assertRaises(auth.Refused) as refused:
            auth.try_password("192.168.52.77", "wrong")
        self.assertEqual((refused.exception.code, str(refused.exception)), (403, "Wrong password"))

    def test_no_element_id_is_a_screen_name(self):
        # the browser would scroll to that element instead of the top of the screen
        self.assertFalse({s for s, _ in self.page.links} & set(self.page.ids))
        self.assertEqual(len(self.page.ids), len(set(self.page.ids)))


class BeforeThePluginStarts(Base):
    """Enigma2 can serve OpenWebif before our session start has created the controller."""

    def setUp(self):
        super().setUp()
        core._controller = None  # FakeBox.close() puts it back

    def test_api_answers_503(self):
        req = Request(postpath=["status"])
        self.assertEqual(json.loads(web.Api().render(req)), {"error": "Plugin not started yet"})
        self.assertEqual(req.code, 503)

    def test_stream_answers_503(self):
        req = Request(args={"ref": FR2})
        self.assertEqual(web.Stream().render_GET(req), b"Plugin not started yet")
        self.assertEqual(req.code, 503)


class Icons(unittest.TestCase):
    """The icons: the Plugin Browser's, and each page's for the browser tab and phone home screens."""

    def png_size(self, path):
        with open(path, "rb") as f:
            head = f.read(24)
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n", path)  # a CRLF conversion would break this
        return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")

    def test_plugin_browser_icon_has_the_skins_size(self):
        import os
        self.assertEqual(self.png_size(os.path.join(core.PLUGIN_DIR, "plugin.png")), (150, 60))

    def test_each_page_links_its_icons_and_they_exist(self):
        import os
        for page, name in ((web.PAGE, "app"), (web.WATCH_PAGE, "watch"), (os.path.join(web.WEB_DIR, "remote.html"), "remote")):
            with open(page, encoding="utf-8") as f:
                text = f.read()
            for link in ('rel="icon" href="icons/%s.svg"', 'rel="apple-touch-icon" href="icons/%s.png"',
                         'rel="manifest" href="icons/%s.webmanifest"'):
                self.assertIn(link % name, text, page)
            self.assertEqual(self.png_size(os.path.join(web.ICON_DIR, name + ".png")), (512, 512))
            with open(os.path.join(web.ICON_DIR, name + ".webmanifest"), encoding="utf-8") as f:
                manifest = json.load(f)
            for icon in manifest["icons"]:  # relative to the manifest, in icons/
                self.assertTrue(os.path.exists(os.path.join(web.ICON_DIR, icon["src"])), icon)
            self.assertEqual(manifest["start_url"], "../" if name == "app" else "../" + name)

    def test_every_job_has_its_place_on_its_screen(self):
        import re
        with open(web.PAGE, encoding="utf-8") as f:
            text = f.read()
        screens = dict(re.findall(r"(\w+): '(\w+)'", re.search(r"const JOB_SCREEN = \{(.*?)\}", text).group(1)))
        places = {}
        for section in re.findall(r"<section .*?</section>", text, re.S):
            for kind in re.findall(r'data-job="(\w+)"', section):
                places[kind] = re.search(r'data-screen="(\w+)"', section).group(1)
        self.assertEqual(places, screens)
        self.assertGreaterEqual(set(screens), {"detect", "scan", "softcam", "plugins", "images"})

    def test_served_with_their_types(self):
        for name, ctype in (("app.svg", b"image/svg+xml"), ("watch.png", b"image/png"),
                            ("remote.webmanifest", b"application/manifest+json")):
            req = Request("GET", postpath=[name])
            self.assertTrue(web.Icons().render_GET(req))
            self.assertEqual((req.code, req.headers[b"Content-Type"]), (200, ctype), name)
        self.assertIn(b"icons", web.Root().children)

    def test_only_files_of_the_icons_folder(self):
        for bad in ("../index.html", "nothere.png", "x/../../web.py", ""):
            req = Request("GET", postpath=bad.split("/"))
            web.Icons().render_GET(req)
            self.assertEqual(req.code, 404, bad)


if __name__ == "__main__":
    unittest.main()
