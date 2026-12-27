"""tools/stalker_portal.py: the made-up portal behaves as it says, so that what is tried against it means something."""
import http.client
import json
import os
import re
import sys
import threading
import time
import unittest
from urllib.parse import urlencode, urlsplit

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import stalker_portal  # noqa: E402

MAC = "00:1A:79:00:00:01"
DENIED = stalker_portal.DENIED.encode()


class Portal(unittest.TestCase):
    def start(self, **how):
        self.portal = stalker_portal.Portal(("127.0.0.1", 0), quiet=True, **how)
        t = threading.Thread(target=self.portal.serve_forever, args=(0.05,))
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.portal.server_close)
        self.addCleanup(self.portal.shutdown)
        self.load = self.portal.base + self.portal.endpoint

    def get(self, path, headers=None, post=None, most=None):
        c = http.client.HTTPConnection("127.0.0.1", self.portal.server_address[1], timeout=20)
        try:
            c.request("GET" if post is None else "POST", path, None if post is None else json.dumps(post),
                      dict(headers or {}, **({"Content-Type": "application/json"} if post is not None else {})))
            with c.getresponse() as r:
                return r.status, r.read(most) if most else r.read()
        finally:
            c.close()

    def ask(self, kind, action, token="", mac=MAC, **more):
        """(code, body), as they come."""
        headers = {"Cookie": "mac=%s; stb_lang=en; timezone=Europe/Paris" % mac.replace(":", "%3A")}
        if token and action == "handshake":
            more["token"] = token  # the one it had, as clients offer it
        elif token:
            headers["Authorization"] = "Bearer " + token
        return self.get("%s?%s" % (self.load, urlencode(dict(type=kind, action=action, JsHttpRequest="1-xml", **more))), headers)

    def js(self, *args, **more):
        code, data = self.ask(*args, **more)
        self.assertEqual(code, 200, data)
        return json.loads(data)["js"]

    def enter(self, mac=MAC):
        token = self.js("stb", "handshake", mac=mac)["token"]
        self.assertEqual(self.js("stb", "get_profile", token, mac=mac)["status"], 0)
        return token

    def link(self, token, number):
        """What create_link answers for a channel, by its number."""
        cmd = next(c["cmd"] for c in self.js("itv", "get_all_channels", token)["data"] if c["number"] == str(number))
        return self.js("itv", "create_link", token, cmd=cmd)

    def path(self, cmd):
        u = urlsplit(cmd.split()[-1])
        return "%s?%s" % (u.path, u.query)

    def test_from_the_handshake_to_the_picture(self):
        self.start()
        token = self.enter()
        genres = self.js("itv", "get_genres", token)
        self.assertEqual([g["id"] for g in genres], ["*", "1", "2", "3", "4"])
        channels = self.js("itv", "get_all_channels", token)["data"]
        self.assertEqual(len(channels), len(stalker_portal.CHANNELS))
        self.assertEqual((channels[1]["id"], channels[1]["number"], channels[1]["cmd"]), ("1002", "2", "ffmpeg http://localhost/ch/1002_"))
        for number in (1, 2, 3, 4, 5, 6, 31, 32, 33, 35, 37, 71):
            self.assertEqual(self.get(self.path(self.link(token, number)["cmd"]), most=188)[1][:1], b"\x47", number)
        text = self.get(self.path(self.link(token, 21)["cmd"]))[1].decode()
        piece = re.findall(r"^[^#\n]+$", text, re.M)[0]
        self.assertEqual(self.get("/play/" + piece)[1][:1], b"\x47")
        self.assertEqual([s["action"] for s in self.portal.seen[:3]], ["handshake", "get_profile", "get_genres"])

    def test_forms_of_an_address(self):
        self.start()
        token = self.enter()
        here = "http://127.0.0.1:%d/" % self.portal.server_address[1]
        for number, form in ((1, "ffmpeg %splay/1001.ts$"), (3, "ffrt %splay/1003.ts\\?"), (4, "auto %s"), (5, "%s"), (31, "  ffmpeg   %s.*  $"),
                             (32, "ffmpeg http://localhost/play/"), (34, "ffmpeg %splay/live.php\\?mac=.*&stream=&")):
            self.assertRegex(self.link(token, number)["cmd"], "^" + form.replace("%s", re.escape(here)))
        self.assertEqual(self.link(token, 36)["cmd"], "udp://@239.255.0.1:1234")
        missing = self.path(self.link(token, 34)["cmd"])
        self.assertEqual(self.get(missing)[0], 404)
        self.assertEqual(self.get(missing.replace("stream=", "stream=1034"), most=1), (200, b"\x47"))

    def test_links_refused(self):
        self.start()
        token = self.enter()
        for number, error in ((51, "nothing_to_play"), (52, "limit"), (53, "access_denied"), (54, "link_fault"), (56, "")):
            answer = self.link(token, number)
            self.assertEqual((answer["cmd"], answer["error"]), ("", error))
        self.assertIs(self.link(token, 55), False)
        self.assertEqual(self.get(self.path(self.link(token, 57)["cmd"]))[0], 403)
        self.assertEqual(self.js("itv", "create_link", token, cmd="ffmpeg http://localhost/ch/9_")["error"], "nothing_to_play")
        self.assertEqual(self.get("/play/1002.ts")[0], 403)  # no link asked for

    def test_links_that_do_not_last(self):
        self.start(faults=["link-once"])
        token = self.enter()
        path = self.path(self.link(token, 2)["cmd"])
        self.assertEqual([self.get(path, most=1)[0] for _ in range(2)], [200, 403])
        self.portal.clear()
        path = self.path(self.link(token, 2)["cmd"])
        self.assertEqual(self.get(path, most=1)[0], 200)
        self.portal.link_seconds = 0.01
        time.sleep(0.05)
        self.assertEqual(self.get(path)[0], 403)

    def test_one_stream_at_a_time(self):
        self.start(streams=1)
        token = self.enter()
        waiting = self.path(self.link(token, 2)["cmd"])
        c = http.client.HTTPConnection("127.0.0.1", self.portal.server_address[1], timeout=20)
        self.addCleanup(c.close)
        c.request("GET", "/play/1001.ts")
        with c.getresponse() as r:
            self.assertEqual(r.read(1), b"\x47")
            self.assertEqual(self.link(token, 2)["error"], "limit")
            self.assertEqual(self.get(waiting)[0], 403)
        c.close()
        for _ in range(50):  # noticed within a second or two
            if self.link(token, 2)["error"] == "":
                return
            time.sleep(0.1)
        self.fail("the place of who left isn't free again")

    def test_the_token(self):
        self.start()
        self.assertEqual(self.ask("itv", "get_genres"), (200, DENIED))
        token = self.js("stb", "handshake")["token"]
        self.assertEqual(self.ask("itv", "get_genres", token), (200, DENIED))  # before get_profile
        self.assertEqual(self.ask("stb", "get_profile", "x"), (200, DENIED))
        self.assertEqual(self.ask("stb", "get_profile", token, mac="00:1A:79:00:00:02"), (200, DENIED))  # another's
        self.assertEqual(self.ask("stb", "handshake", mac="nonsense"), (200, DENIED))
        self.js("stb", "get_profile", token)
        self.js("itv", "get_genres", token)
        again = self.js("stb", "handshake", token)
        self.assertEqual((again["token"], again.get("not_valid")), (token, None))
        other = self.enter()  # another box with the same MAC
        self.assertEqual(self.ask("itv", "get_genres", token), (200, DENIED))
        self.js("itv", "get_genres", other)
        self.portal.expire()
        self.assertEqual(self.ask("itv", "get_genres", other), (200, DENIED))
        again = self.js("stb", "handshake", other)
        self.assertEqual((again["token"] != other, again["not_valid"]), (True, 1))

    def test_a_token_expires(self):
        self.start(token_seconds=60)
        token = self.enter()
        self.js("watchdog", "get_events", token, init=0, cur_play_type=1, event_active_id=0)
        self.portal.token_seconds = 0.01
        time.sleep(0.05)
        self.assertEqual(self.ask("itv", "get_genres", token), (200, DENIED))
        self.portal.faults = {"expired-403"}
        self.assertEqual(self.ask("itv", "get_genres", token)[0], 403)
        self.portal.faults = {"expired-false"}
        self.assertIs(self.js("itv", "get_genres", token), False)

    def test_macs_and_logins(self):
        self.start(macs=[MAC], login="me:secret")
        stranger = "00:1A:79:00:00:02"
        token = self.js("stb", "handshake", mac=stranger)["token"]
        self.assertEqual(self.js("stb", "get_profile", token, mac=stranger)["status"], 1)
        token = self.js("stb", "handshake")["token"]
        self.assertEqual(self.js("stb", "get_profile", token)["status"], 2)
        self.assertEqual(self.ask("itv", "get_genres", token), (200, DENIED))
        self.assertIs(self.js("stb", "do_auth", token, login="me", password="wrong"), False)
        self.assertIs(self.js("stb", "do_auth", token, login="me", password="secret"), True)
        self.assertEqual(self.js("stb", "get_profile", token, auth_second_step=1)["status"], 0)
        self.js("itv", "get_genres", token)

    def test_pages(self):
        self.start(faults=["paged"])
        token = self.enter()
        self.assertEqual(self.js("itv", "get_all_channels", token)["data"], [])
        pages = [self.js("itv", "get_ordered_list", token, genre="*", p=p) for p in (1, 2, 3)]
        total = len(stalker_portal.CHANNELS)
        self.assertEqual([len(p["data"]) for p in pages], [14, total - 14, 0])
        self.assertEqual(pages[0]["total_items"], total)
        self.assertEqual({c["tv_genre_id"] for c in self.js("itv", "get_ordered_list", token, genre="3")["data"]}, {"3"})

    def test_guide(self):
        self.start()
        token = self.enter()
        data = self.js("itv", "get_epg_info", token, period=3)["data"]
        self.assertNotIn("1005", data)
        events = data["1002"]
        self.assertIn(len(events), (6, 7))
        self.assertLessEqual(int(events[0]["start_timestamp"]), time.time())
        self.assertTrue(all(a["stop_timestamp"] == b["start_timestamp"] for a, b in zip(events, events[1:])))
        short = self.js("itv", "get_short_epg", token, ch_id=1002, size=2)
        self.assertEqual([e["ch_id"] for e in short], ["1002"] * 2)
        self.portal.faults = {"short-epg"}
        self.assertEqual(self.js("itv", "get_epg_info", token)["data"], [])
        self.assertEqual(len(self.js("itv", "get_short_epg", token, ch_id=1002, size=2)), 2)
        self.portal.faults = {"no-epg"}
        self.assertEqual(self.js("itv", "get_short_epg", token, ch_id=1002), [])

    def test_faults(self):
        self.start()
        token = self.enter()

        def said(*faults):
            self.portal.faults = set(faults)
            return self.ask("itv", "get_all_channels", token)
        first = json.loads(said("numbers", "map")[1])["js"]["data"]["0"]
        self.assertEqual((first["id"], first["number"], first["cmds"]["0"]["ch_id"], first["name"]), (1001, 1, 1001, "Direct address"))
        self.assertTrue(said("warning")[1].startswith(b"<br />"))
        self.assertTrue(said("bom")[1].startswith(b'\xef\xbb\xbf{"js"'))
        self.assertTrue(said("not-json")[1].startswith(b"<html>"))
        self.assertRaises(http.client.IncompleteRead, said, "cut")
        self.assertEqual([said("forbidden")[0], said("mag-only")[0]], [403, 403])
        self.assertEqual(said("refused"), (200, DENIED))
        self.portal.faults = {"blocked"}
        self.assertEqual(self.js("stb", "get_profile", token)["status"], 1)
        self.portal.faults = {"no-token"}
        self.assertEqual(self.js("stb", "handshake"), {})
        self.assertRaises(ValueError, stalker_portal.Portal, ("127.0.0.1", 0), faults=["nonsense"])

    def test_control(self):
        self.start()
        token = self.enter()

        def control(body):
            code, data = self.get("/control", post=body)
            self.assertEqual(code, 200, data)
            return json.loads(data)
        control({"answer": {"action": "get_genres", "body": "oops", "code": 500}})
        control({"answer": {"action": "get_genres", "body": {"js": None}, "times": 2}})
        self.assertEqual(self.ask("itv", "get_genres", token), (500, b"oops"))
        self.assertEqual([self.js("itv", "get_genres", token) for _ in range(2)], [None, None])
        self.assertEqual(len(self.js("itv", "get_genres", token)), 5)
        control({"answer": {"action": "get_genres", "body": {"js": 1}, "times": 0}})
        self.assertEqual([self.js("itv", "get_genres", token) for _ in range(3)], [1, 1, 1])
        self.assertEqual(control({"clear": True, "faults": ["bom"]})["faults"], ["bom"])
        self.assertEqual(control({"clear": True})["faults"], [])
        self.assertEqual(len(self.js("itv", "get_genres", token)), 5)
        control({"expire": True})
        self.assertEqual(self.ask("itv", "get_genres", token), (200, DENIED))
        self.assertEqual(json.loads(self.get("/control")[1])["seen"][-1]["action"], "get_genres")
        self.assertEqual([self.get("/control", post=b)[0] for b in ({"faults": ["x"]}, {"answer": {"x": 1}})], [400, 400])

    def test_moved(self):
        self.start(moved="http://new.example.com/")
        c = http.client.HTTPConnection("127.0.0.1", self.portal.server_address[1], timeout=20)
        self.addCleanup(c.close)
        c.request("GET", self.load + "?a=b")
        with c.getresponse() as r:
            self.assertEqual((r.status, r.getheader("Location")), (301, "http://new.example.com" + self.load + "?a=b"))

    def test_a_stream_ends_without_signs_of_life(self):
        self.start(watchdog=1.5)
        token = self.enter()
        self.assertEqual(self.js("stb", "get_profile", token)["timeslot"], 1)
        path = self.path(self.link(token, 2)["cmd"])
        began = time.monotonic()
        self.get(path)  # until it ends
        self.assertLess(time.monotonic() - began, 4)
        ended = []
        path = self.path(self.link(token, 2)["cmd"])
        t = threading.Thread(target=lambda: ended.append(self.get(path)))
        t.start()
        for _ in range(8):
            self.js("watchdog", "get_events", token, init=0, cur_play_type=1, event_active_id=0)
            time.sleep(0.5)
        self.assertEqual(ended, [])
        t.join()

    def test_layouts(self):
        for layout, base, endpoint in (("stalker", "/stalker_portal/", "server/load.php"), ("portal", "/", "portal.php")):
            self.start(layout=layout)
            self.assertEqual(self.load, base + endpoint)
            self.enter()
            self.assertEqual([self.get(base + p)[0] for p in ("c", "c/", "c/xpcom.common.js", "misc/logos/320/1.png")], [301, 200, 200, 200])
            self.assertIn(endpoint.encode(), self.get(base + "c/xpcom.common.js")[1])
        self.assertEqual(self.get("/stalker_portal/server/load.php")[0], 404)


if __name__ == "__main__":
    unittest.main()
