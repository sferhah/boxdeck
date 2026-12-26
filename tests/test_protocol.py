"""docs/PROTOCOL.md: the plugin and the test server (tools/testserver.py) both answer as it says."""
import http.client
import json
import os
import re
import sys
import threading
import time
import types
import unittest
from urllib.parse import quote

from boxstubs import FakeBox, Request, ref
from BoxDeck import watch, web

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import testserver  # noqa: E402

TEXT, NUMBER, MAYBE = str, int, (int, type(None))


class Shape:
    """What an app may count on, whoever answers. ask(path, args) gives the JSON."""

    def programme(self, p):
        if p is not None:
            self.assertEqual([type(p[k]) for k in ("begin", "duration", "title")], [int, int, str])

    def check(self, ask, lists):
        s = ask("session", {})
        self.assertEqual((type(s["logged_in"]), type(s["login_needed"]), s["api_version"]), (bool, bool, 1))
        self.assertTrue(all(isinstance(c, str) for c in s["capabilities"]))
        q = ask("qualities", {})
        self.assertIsInstance(q["original"], bool)
        self.assertTrue(all(isinstance(x["id"], str) and isinstance(x["label"], str) for x in q["qualities"]))
        found = ask("lists", {})["lists"]
        self.assertEqual(len(found), lists)
        for b in found:
            self.assertEqual([type(b[k]) for k in ("id", "name", "channels")], [str, str, int])
            self.assertIn(b["icon"], ("satellite", "web"))
            items = ask("channels", {"list": b["id"]})["items"]
            self.assertEqual(b["numbers"], [f(i["number"] for i in items if i.get("available")) for f in (min, max)])
            for i in items:
                self.assertIsInstance(i["name"], str)
                if i["type"] == "section":
                    continue
                self.assertEqual((i["type"], type(i["ref"]), type(i["available"])), ("channel", str, bool))
                self.assertIsInstance(i["number"], MAYBE)
                if i["logo"] is not None:
                    self.assertRegex(i["logo"], r"^[a-z]+/[\w.~%-]+$")  # an address too
                if i["available"]:
                    self.assertIn(i["icon"], ("satellite", "web"))
                    self.assertIsInstance(i["badge"], (str, type(None)))
                    self.assertLessEqual(set(i["qualities"]), {"raw"} | {x["id"] for x in q["qualities"]})
                    self.assertRegex(i["stream"], r"^[a-z]+[/?][\w.~%=-]+$")  # relative, encoded, with nobody's address
                    self.assertIn(i["kind"], ("ts", "hls", "file", None))
                self.programme(i.get("now"))
                e = ask("epg", {"ref": i["ref"]})
                self.programme(e["now"])
                self.programme(e["next"])


class Plugin(Shape, unittest.TestCase):
    def test_answers_as_written(self):
        box = FakeBox()
        self.addCleanup(box.close)
        box.channel(ref(0x245A), "FRANCE 2")
        box.favourites("userbouquet.a.tv", "A", [ref(0x245A)])

        def ask(path, args):
            req = Request("GET", args=args, postpath=path.split("/"))
            out = web.Api().render(req)
            self.assertEqual(req.code, 200, out)
            return json.loads(out)
        self.check(ask, 1)

    def test_errors_in_the_language_asked_for(self):
        box = FakeBox()
        self.addCleanup(box.close)

        with open(os.path.join(ROOT, "plugin", "BoxDeck", "lang", "fr.json"), encoding="utf-8") as f:
            french = json.load(f)["box"]["Unknown favourites list: {0}"].replace("{0}", "x")

        def said(languages, resource, **how):
            req = Request("GET", headers={b"Accept-Language": languages.encode()} if languages else {}, **how)
            return (resource.render if isinstance(resource, web.Api) else resource.render_GET)(req).decode()
        english = "Unknown favourites list: x"
        for languages, want in (("", english), ("fr-FR", french), ("en-GB, fr;q=0.9", english), ("xx, fr;q=0.8, de;q=0.5", french),
                                ("de;q=0.5, fr;q=0.8", french), ("../../x, *;q=no", english), ("en;q=0, fr", french)):
            self.assertEqual(json.loads(said(languages, web.Api(), args={"list": "x"}, postpath=["channels"]))["error"], want, languages)
        self.assertEqual(said("fr", web.Iptv(), postpath=["s1"]), "No such stream")  # not translated: as it is

    def test_a_refused_stream_says_why_in_that_language(self):
        box = FakeBox()
        self.addCleanup(box.close)
        req = Request("GET", headers={b"Accept-Language": b"fr"})
        req.startedWriting, req.notifyFinish = False, lambda: types.SimpleNamespace(addBoth=lambda f: None)
        watch.Relay(req, ref(0x245A), "hd").fail(423, "Could not reach the receiver's stream server")
        self.assertEqual((req.code, req.written.decode()), (423, "Impossible de joindre le serveur de flux du r\u00e9cepteur"))


class Document(unittest.TestCase):
    def test_names_every_capability_and_address(self):
        path = os.path.join(ROOT, "docs", "PROTOCOL.md")
        if not os.path.exists(path):
            self.skipTest("docs/ isn't here (on a receiver)")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(web.CAPABILITIES, testserver.CAPABILITIES)
        for name in web.CAPABILITIES:
            self.assertIn("| `%s` |" % name, text)
        self.assertIn("version %d" % web.API_VERSION, text)


class Server(Shape, unittest.TestCase):
    def start(self, **how):
        self.server = testserver.TestServer(("127.0.0.1", 0), quiet=True, **how)
        t = threading.Thread(target=self.server.serve_forever, args=(0.05,))
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, cookie="", post=None, most=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        try:
            headers = {"Cookie": cookie} if cookie else {}
            if post is not None:
                headers["Content-Type"] = "application/json"
            c.request("GET" if post is None else "POST", "/" + path, None if post is None else json.dumps(post), headers)
            r = c.getresponse()
            with r:
                return r.status, r.read(most) if most else r.read(), (r.getheader("Set-Cookie") or "").split(";")[0]
        finally:
            c.close()

    def ask(self, path, args):
        code, data, _ = self.get("api/%s?%s" % (path, "&".join("%s=%s" % (k, quote(v, safe="")) for k, v in args.items())))
        self.assertEqual(code, 200, data)
        return json.loads(data)

    def test_answers_as_written(self):
        self.start()
        self.check(self.ask, 3)
        code, data, _ = self.get("logo/1.png")
        self.assertEqual((code, data[:4]), (200, b"\x89PNG"))

    def test_logins(self):
        self.start(password="right", users={"kids": "secret"})
        self.assertEqual([self.get(p)[0] for p in ("api/session", "api/lists", "stream?ref=one", "logo/1.png")], [200, 401, 401, 200])
        self.assertEqual(self.get("api/login", post={"password": "wrong"})[0], 403)
        self.assertEqual(self.get("api/login", post={"username": "kids", "password": "right"})[0], 403)
        root = self.get("api/login", post={"password": "right"})[2]
        kids = self.get("api/login", post={"username": "kids", "password": "secret"})[2]
        self.assertNotEqual(root, kids)
        self.assertEqual([len(json.loads(self.get("api/lists", c)[1])["lists"]) for c in (root, kids)], [3, 1])
        s = json.loads(self.get("api/session", kids)[1])
        self.assertEqual((s["user"], s["logged_in"], "log" in s["capabilities"]), ("kids", True, False))
        self.assertEqual([self.get("api/watch/log", c)[0] for c in (root, kids)], [200, 401])
        self.assertEqual(self.get("api/lists", kids.replace("user-", "all-"))[0], 401)
        self.get("api/logout", root, post={})
        self.assertEqual([self.get("api/lists", c)[0] for c in (root, kids)], [401, 200])

    def test_a_body_in_chunks(self):
        """As the app sends it."""
        self.start(password="right", users={"kids": "secret"})
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        self.addCleanup(c.close)
        c.request("POST", "/api/login", iter([b'{"username": "kids", ', b'"password": "secret"}']), {"Content-Type": "application/json"}, encode_chunked=True)
        with c.getresponse() as r:
            self.assertEqual((r.status, json.loads(r.read())), (200, {"logged_in": True, "user": "kids"}))

    def test_can_do_less(self):
        self.start(without=("epg", "iptv", "transcoding", "logos"))
        self.assertEqual(self.ask("session", {})["capabilities"], ["log", "users"])
        self.assertEqual(self.ask("qualities", {}), {"qualities": [], "original": True})
        self.assertEqual(len(self.ask("lists", {})["lists"]), 2)
        self.assertNotIn("now", self.ask("channels", {"list": "works"})["items"][1])
        self.assertEqual([self.get(p)[0] for p in ("api/epg?ref=one", "iptv/hls1?kind=1", "logo/1.png")], [400, 404, 404])

    def packets(self, data):
        """{pid: the counts of its packets that carry something}."""
        self.assertEqual(len(data) % 188, 0)
        counts = {}
        for i in range(0, len(data), 188):
            self.assertEqual(data[i], 0x47, i)
            counts.setdefault((data[i + 1] & 0x1F) << 8 | data[i + 2], []).append(data[i + 3] & 15)
        return counts

    def test_streams(self):
        self.start()
        for channel in ("one", testserver.LISTS["works"][1][1].ref):
            code, data, _ = self.get("stream?ref=%s&q=raw" % quote(channel, safe=""), most=188 * 1000)
            self.assertEqual((code, set(self.packets(data))), (200, {0, testserver.PMT, testserver.VIDEO}))
        self.assertEqual([self.get("stream?ref=" + r)[0] for r in ("busy", "nosignal", "none")], [409, 502, 400])

    def test_each_channel_is_where_it_says(self):
        self.start()
        for file in ("works", "iptv"):
            for c in self.ask("channels", {"list": file})["items"][1:]:
                address = c["stream"]
                if c["kind"] is None:
                    self.assertEqual(json.loads(self.get(address + "?kind=1")[1]), {"kind": "hls"})
                    self.assertTrue(self.get(address + ".m3u8")[1].startswith(b"#EXTM3U"))
                else:
                    self.assertEqual(self.get(address + ("&q=raw" if c["qualities"] else ""), most=188)[1][:1], b"\x47", address)

    def test_hls_pieces_follow_each_other(self):
        self.start()
        self.assertEqual(json.loads(self.get("iptv/hls1?kind=1")[1]), {"kind": "hls"})
        self.assertEqual(json.loads(self.get("iptv/ts1?kind=1")[1]), {"kind": "ts"})
        text = self.get("iptv/hls1.m3u8")[1].decode()
        pieces = re.findall(r"^[^#\n]+$", text, re.M)
        self.assertEqual(len(pieces), 5)
        data = b"".join(self.get("iptv/" + p)[1] for p in pieces)
        for pid, counts in self.packets(data).items():
            self.assertTrue(all(b == (a + 1) % 16 for a, b in zip(counts, counts[1:])), "a gap in %#x" % pid)

    def test_pictures_have_no_false_start(self):
        """Every start code belongs to a unit: 3 for the first picture's setup, one for each picture, one to announce it."""
        data = testserver._NEW_PICTURE + testserver._SETUP + testserver._drawn(21, int(time.time())) + b"".join(testserver._same(i) for i in range(1, 25))
        self.assertEqual([data[m.end()] for m in re.finditer(b"\0\0\1", data)], [0x09, 0x67, 0x68, 0x65] + [0x41] * 24)


if __name__ == "__main__":
    unittest.main()
