"""xtream.py and its addresses (web.Xtream, web.Live): what an IPTV app with an Xtream login gets."""
import base64
import json
import time
import unittest
import xml.etree.ElementTree as ET

from boxstubs import EPG, FakeBox, Request, ref
from BoxDeck import web, xtream

FR2, TF1, TV5 = ref(0x245A), ref(0x2460), ref(0x1B03, 0x3FE, stype=1)


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        for r, name in ((FR2, "FRANCE 2"), (TF1, "TF1"), (TV5, "TV5MONDE")):
            self.box.channel(r, name)
        self.box.favourites("userbouquet.fr.tv", "19,2 E - TNT Fr", [FR2, TF1])
        self.box.favourites("userbouquet.mix.tv", "Mix", [TV5, FR2])
        self.box.picon(FR2)
        xtream.save_profile({"username": "salon", "password": "pw1", "bouquets": ["userbouquet.fr.tv", "userbouquet.mix.tv"],
                             "qualities": ["raw"]})

    def tearDown(self):
        self.box.close()

    def api(self, **args):
        args = dict({"username": "salon", "password": "pw1"}, **args)
        req = Request(args=args)
        return req, json.loads(web.Xtream("api").render(req))


class Login(Base):
    def test_right_login_gives_account_and_server(self):
        req, data = self.api()
        self.assertEqual(req.code, 200)
        self.assertEqual((data["user_info"]["auth"], data["user_info"]["status"], data["user_info"]["username"]), (1, "Active", "salon"))
        self.assertEqual((data["server_info"]["url"], data["server_info"]["port"], data["server_info"]["server_protocol"]),
                         ("192.168.52.184", "80", "http"))

    def test_wrong_login_is_auth_0(self):
        for args in ({"password": "nope"}, {"username": "other"}, {"username": "", "password": ""}):
            req, data = self.api(**args)
            self.assertEqual((req.code, data), (200, {"user_info": {"auth": 0}}), args)

    def test_unknown_action_is_400(self):
        req, data = self.api(action="get_everything")
        self.assertEqual(req.code, 400)
        self.assertIn("Unknown action", data["error"])


class Channels(Base):
    def test_one_category_per_list(self):
        _, cats = self.api(action="get_live_categories")
        self.assertEqual([c["category_name"] for c in cats], ["19,2 E - TNT Fr", "Mix"])

    def test_streams_with_logo_guide_id_and_category(self):
        _, cats = self.api(action="get_live_categories")
        _, streams = self.api(action="get_live_streams")
        self.assertEqual([s["name"] for s in streams], ["FRANCE 2", "TF1", "TV5MONDE", "FRANCE 2"])
        first = streams[0]
        self.assertEqual(first["stream_icon"], "http://192.168.52.184/picon/1_0_19_245A_440_1_C00000_0_0_0.png")
        self.assertEqual(first["epg_channel_id"], "1_0_19_245A_440_1_C00000_0_0_0")
        self.assertEqual(first["category_id"], cats[0]["category_id"])
        self.assertEqual(streams[1]["stream_icon"], "")
        # a channel in two lists keeps one stream id
        self.assertEqual(streams[0]["stream_id"], streams[3]["stream_id"])
        self.assertEqual([s["num"] for s in streams], [1, 2, 3, 4])

    def test_streams_of_one_category(self):
        _, cats = self.api(action="get_live_categories")
        _, streams = self.api(action="get_live_streams", category_id=cats[1]["category_id"])
        self.assertEqual([s["name"] for s in streams], ["TV5MONDE", "FRANCE 2"])

    def test_numbers_are_kept_when_the_lists_change(self):
        _, before = self.api(action="get_live_streams")
        ids = {s["name"]: s["stream_id"] for s in before}
        xtream.save_profile({"original": "salon", "username": "salon", "password": "pw1",
                             "bouquets": ["userbouquet.mix.tv"], "qualities": ["raw"]})
        _, after = self.api(action="get_live_streams")
        self.assertEqual({s["name"]: s["stream_id"] for s in after}, {"TV5MONDE": ids["TV5MONDE"], "FRANCE 2": ids["FRANCE 2"]})

    def test_several_qualities_repeat_the_lists(self):
        xtream.save_profile({"original": "salon", "username": "salon", "password": "pw1",
                             "bouquets": ["userbouquet.fr.tv"], "qualities": ["sd", "raw"]})
        _, cats = self.api(action="get_live_categories")
        self.assertEqual([c["category_name"] for c in cats], ["19,2 E - TNT Fr (Original)", "19,2 E - TNT Fr (SD)"])
        _, streams = self.api(action="get_live_streams")
        self.assertEqual([xtream.stream_of(str(s["stream_id"])) for s in streams],
                         [(FR2, "raw"), (TF1, "raw"), (FR2, "sd"), (TF1, "sd")])

    def test_fhd_has_a_number_of_its_own(self):
        """The numbers are in the links apps have saved: those of the other qualities stay."""
        self.assertEqual(xtream.QUALITY_CODE, {"raw": 1, "hd": 2, "sd": 3, "low": 4, "fhd": 5})
        xtream.save_profile({"original": "salon", "username": "salon", "password": "pw1",
                             "bouquets": ["userbouquet.fr.tv"], "qualities": ["hd", "fhd"]})
        _, streams = self.api(action="get_live_streams")
        self.assertEqual([xtream.stream_of(str(s["stream_id"])) for s in streams],
                         [(FR2, "fhd"), (TF1, "fhd"), (FR2, "hd"), (TF1, "hd")])

    def test_no_films_or_series(self):
        for action in ("get_vod_categories", "get_vod_streams", "get_series_categories", "get_series"):
            self.assertEqual(self.api(action=action)[1], [], action)


class ShortEpg(Base):
    def test_coming_events_base64_with_now_playing(self):
        now = int(time.time())
        EPG.events = [(FR2, now - 7200, 3600, "OLD", "", ""), (FR2, now - 600, 1800, "JT", "Infos", ""),
                      (FR2, now + 1200, 3600, "Film", "", "Drame")]
        _, streams = self.api(action="get_live_streams")
        _, data = self.api(action="get_short_epg", stream_id=str(streams[0]["stream_id"]))
        items = data["epg_listings"]
        self.assertEqual([base64.b64decode(i["title"]).decode() for i in items], ["JT", "Film"])
        self.assertEqual(base64.b64decode(items[0]["description"]).decode(), "Infos")
        self.assertEqual(base64.b64decode(items[1]["description"]).decode(), "Drame")
        self.assertEqual([i["now_playing"] for i in items], [1, 0])
        self.assertEqual(items[0]["start_timestamp"], str(now - 600))
        _, data = self.api(action="get_short_epg", stream_id=str(streams[0]["stream_id"]), limit="1")
        self.assertEqual(len(data["epg_listings"]), 1)

    def test_now_next_when_no_schedule(self):
        now = int(time.time())
        EPG.nownext = {(TF1, 0): (now - 60, 600, "MIDI"), (TF1, 1): (now + 540, 600, "APRES")}
        _, streams = self.api(action="get_live_streams")
        _, data = self.api(action="get_simple_data_table", stream_id=str(streams[1]["stream_id"]))
        self.assertEqual([base64.b64decode(i["title"]).decode() for i in data["epg_listings"]], ["MIDI", "APRES"])

    def test_unknown_stream_has_no_events(self):
        self.assertEqual(self.api(action="get_short_epg", stream_id="999999")[1], {"epg_listings": []})


class PlaylistAndGuide(Base):
    def get(self, kind, **args):
        args = dict({"username": "salon", "password": "pw1"}, **args)
        req = Request(args=args)
        return req, web.Xtream(kind).render(req).decode("utf-8")

    def test_m3u_with_the_apps_stream_links_and_the_guide(self):
        req, text = self.get("m3u", type="m3u_plus", output="ts")
        self.assertEqual(req.headers[b"Content-Type"], b"audio/x-mpegurl; charset=utf-8")
        lines = text.strip().split("\n")
        self.assertEqual(lines[0], '#EXTM3U url-tvg="http://192.168.52.184/xmltv.php?username=salon&password=pw1"'
                                   ' x-tvg-url="http://192.168.52.184/xmltv.php?username=salon&password=pw1"')
        _, streams = self.api(action="get_live_streams")
        self.assertEqual(lines[2], "http://192.168.52.184/live/salon/pw1/%d.ts" % streams[0]["stream_id"])
        self.assertIn('group-title="19,2 E - TNT Fr"', lines[1])

    def test_guide_has_the_profiles_channels(self):
        req, text = self.get("xmltv")
        root = ET.fromstring(text.encode("utf-8"))
        self.assertEqual([c.findtext("display-name") for c in root.iter("channel")], ["FRANCE 2", "TF1", "TV5MONDE"])

    def test_wrong_login_is_401(self):
        for kind in ("m3u", "xmltv"):
            req, _ = self.get(kind, password="nope")
            self.assertEqual(req.code, 401, kind)


class LiveStream(Base):
    def setUp(self):
        super().setUp()
        self.started = []
        self._real = web.start_stream
        web.start_stream = lambda request, r, q: self.started.append((r, q)) or b"streaming"

    def tearDown(self):
        web.start_stream = self._real
        super().tearDown()

    def get(self, *parts):
        req = Request(postpath=parts)
        return req, web.Live().render_GET(req)

    def test_link_starts_the_channel_in_the_profiles_quality(self):
        _, streams = self.api(action="get_live_streams")
        _, body = self.get("salon", "pw1", "%d.ts" % streams[1]["stream_id"])
        self.assertEqual((body, self.started), (b"streaming", [(TF1, "raw")]))

    def test_refused_links(self):
        _, streams = self.api(action="get_live_streams")
        sid = streams[0]["stream_id"]
        for parts, code in ((("salon", "nope", "%d.ts" % sid), 401), (("salon", "pw1", "999999.ts"), 404),
                            (("salon", "pw1", "abc.ts"), 404), (("salon", "pw1"), 404)):
            req, _ = self.get(*parts)
            self.assertEqual(req.code, code, parts)
        self.assertEqual(self.started, [])


class ProfilesFile(Base):
    def test_a_broken_file_counts_as_no_profiles(self):
        with open(xtream.PROFILES, "w") as f:
            f.write("{broken")
        self.assertEqual(xtream.profiles(), [])
        self.assertIsNone(xtream.authenticate("salon", "pw1"))

    def test_delete_unknown_is_refused(self):
        with self.assertRaises(ValueError):
            xtream.delete_profile("nobody")


if __name__ == "__main__":
    unittest.main()
