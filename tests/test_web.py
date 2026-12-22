"""web.py: the playlist and guide addresses, and the export API, as an IPTV app or the page call them."""
import json
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from boxstubs import FakeBox, Request, ref
from TunerSetup import core, export, web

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


class PlaylistAddress(Base):
    def get(self, **args):
        req = Request(args=args)
        body = web.Export("m3u").render_GET(req)
        return req, body.decode("utf-8")

    def streams(self, text):
        return [line.rsplit("&q=", 1)[1] for line in text.split("\n") if line.startswith("http")]

    def test_flags_choose_the_streams(self):
        req, text = self.get(q="9")
        self.assertEqual(req.code, 200)
        self.assertEqual(req.headers[b"Content-Type"], b"audio/x-mpegurl; charset=utf-8")
        self.assertEqual(self.streams(text), ["raw", "raw", "low", "low"])

    def test_no_q_means_raw(self):
        self.assertEqual(self.streams(self.get()[1]), ["raw", "raw"])

    def test_a_single_name_still_works(self):
        self.assertEqual(self.streams(self.get(q="sd")[1]), ["sd", "sd"])

    def test_bad_flags_answer_400_with_the_reason(self):
        for q in ("0", "16", "abc"):
            req, text = self.get(q=q)
            self.assertEqual(req.code, 400, q)
            self.assertIn("raw=1, hd=2, sd=4, low=8", text)

    def test_saved_lists_and_override(self):
        export.save_settings(["userbouquet.mix.tv"])
        self.assertIn("TV5MONDE", self.get()[1])
        self.assertNotIn("FRANCE 2", self.get()[1])
        self.assertIn("FRANCE 2", self.get(bouquets="userbouquet.fr.tv")[1])

    def test_download_names_the_file(self):
        req, _ = self.get(download="1")
        self.assertEqual(req.headers[b"Content-Disposition"], b'attachment; filename="receiver.m3u"')


class GuideAddress(Base):
    def test_is_well_formed_xmltv(self):
        req = Request()
        root = ET.fromstring(web.Export("xml").render_GET(req))
        self.assertEqual(req.headers[b"Content-Type"], b"application/xml; charset=utf-8")
        self.assertEqual([c.findtext("display-name") for c in root.iter("channel")], ["FRANCE 2", "TV5MONDE"])


class ExportApi(Base):
    def call(self, method, body=None):
        req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=["export"])
        return req, json.loads(web.Api().render(req))

    def test_get_gives_lists_flags_and_addresses(self):
        req, data = self.call("GET")
        self.assertEqual(req.code, 200)
        self.assertEqual(data["selected"], ["userbouquet.fr.tv", "userbouquet.mix.tv"])
        self.assertEqual(data["playlist_url"], "http://192.168.52.184/tunersetup/playlist.m3u")

    def test_post_saves_the_lists(self):
        req, data = self.call("POST", {"bouquets": ["userbouquet.mix.tv"]})
        self.assertEqual((req.code, data), (200, {"bouquets": ["userbouquet.mix.tv"]}))
        self.assertEqual(self.call("GET")[1]["selected"], ["userbouquet.mix.tv"])

    def test_post_refuses_bad_input_with_400(self):
        for body in ({"bouquets": []}, {"bouquets": ["userbouquet.nope.tv"]}, {}):
            req, data = self.call("POST", body)
            self.assertEqual(req.code, 400, body)
            self.assertIn("error", data)

    def test_post_body_must_be_a_json_object(self):
        for raw in (b"[1, 2]", b"\"text\"", b"{broken"):
            req = Request("POST", body=raw, postpath=["export"])
            data = json.loads(web.Api().render(req))
            self.assertEqual(req.code, 400, raw)
            self.assertIn("error", data)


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

    def test_every_menu_link_has_a_screen_and_every_screen_a_link(self):
        linked = [s for s, _ in self.page.links]
        self.assertEqual(len(linked), len(set(linked)))
        self.assertEqual(set(linked), {s for s in self.page.sections if s})
        for s, href in self.page.links:
            self.assertEqual(href, "#" + s)

    def test_the_script_knows_every_screen(self):
        for s, _ in self.page.links:
            self.assertRegex(self.text, r"\b%s: '" % s)

    def test_only_the_job_card_is_on_every_screen(self):
        self.assertEqual(self.page.sections.count(None), 1)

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


if __name__ == "__main__":
    unittest.main()
