"""docs/PROTOCOL.md: the plugin and the test servers (tools/testserver.py, tools/testserver-iis) all answer as it says."""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import types
import unittest
from urllib.parse import quote

from boxstubs import FakeBox, Request, ref
from BoxDeck import core, watch, web

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import testserver  # noqa: E402

TEXT, NUMBER, MAYBE = str, int, (int, type(None))
ICONS = ("satellite", "cable", "antenna", "radio", "web")


class Shape:
    """What an app may count on, whoever answers. ask(path, args) gives the JSON."""

    def programme(self, p):
        if p is not None:
            self.assertEqual([type(p[k]) for k in ("begin", "duration", "title")], [int, int, str])

    def check(self, ask, lists):
        s = ask("session", {})
        self.assertEqual((type(s["logged_in"]), type(s["login_needed"]), s["api_version"], s["api_version_min"]), (bool, bool, 2, 2))
        self.assertTrue(all(isinstance(c, str) for c in s["capabilities"]))
        self.assertRegex(s["id"] or "none", r"^\S+$")
        self.assertEqual(s["id"], ask("session", {})["id"])
        q = ask("watch/qualities", {})
        self.assertIsInstance(q["original"], bool)
        self.assertTrue(all(isinstance(x["id"], str) and isinstance(x["label"], str) for x in q["qualities"]))
        found = ask("watch/lists", {})["lists"]
        self.assertEqual(len(found), lists)
        for b in found:
            self.assertEqual([type(b[k]) for k in ("id", "name", "channels")], [str, str, int])
            self.assertIn(b["icon"], ICONS)
            items = ask("watch/channels", {"list": b["id"]})["items"]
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
                    self.assertIn(i["icon"], ICONS)
                    self.assertIsInstance(i["badge"], (str, type(None)))
                    self.assertLessEqual(set(i["qualities"]), {"raw"} | {x["id"] for x in q["qualities"]})
                    self.assertRegex(i["stream"], r"^[a-z]+[/?][\w.~%=-]+$")  # relative, encoded, with nobody's address
                    self.assertIn(i["kind"], ("ts", "hls", "file", None))
                self.programme(i.get("now"))
                e = ask("watch/epg", {"ref": i["ref"]})
                self.programme(e["now"])
                self.programme(e["next"])


class Icons(unittest.TestCase):
    def test_the_app_draws_each_name_of_the_protocol(self):
        with open(os.path.join(ROOT, "docs", "PROTOCOL.md"), encoding="utf-8") as f:
            said = re.search(r"- `icon` \(\*optional\*\): (.*?)\. An app", f.read(), re.S)
        with open(os.path.join(ROOT, "app", "lib", "ui", "theme.dart"), encoding="utf-8") as f:
            drawn = re.findall(r"^ +'(\w+)' => \(icon:", f.read(), re.M)
        self.assertEqual(sorted(re.findall(r"`(\w+)`", said[1])), sorted(ICONS))
        self.assertEqual(sorted(drawn), sorted(ICONS))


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

    def test_its_number_stays_and_says_nothing(self):
        numbers = []
        for _ in range(2):
            box = FakeBox()
            self.addCleanup(box.close)
            path = os.path.join(core.E2DIR, "boxdeck-id")
            numbers.append(web.server_id())
            self.assertRegex(numbers[-1], "^[0-9a-f]{32}$")
            web._ids.clear()  # the TV interface restarts
            self.assertEqual(web.server_id(), numbers[-1])
            with open(path, "w") as f:
                f.write("half")  # damaged
            web._ids.clear()
            self.assertRegex(web.server_id(), "^[0-9a-f]{32}$")
            os.remove(path)
            os.mkdir(path)  # can't be read nor kept: none, not another one each time
            web._ids.clear()
            self.assertIsNone(web.server_id())
            os.rmdir(path)
        self.assertNotEqual(*numbers)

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
            self.assertEqual(json.loads(said(languages, web.Api(), args={"list": "x"}, postpath=["watch", "channels"]))["error"], want, languages)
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
        self.assertEqual([self.get(p)[0] for p in ("api/session", "api/watch/lists", "stream?ref=one", "logo/1.png")], [200, 401, 401, 200])
        self.assertEqual(self.get("api/login", post={"password": "wrong"})[0], 403)
        self.assertEqual(self.get("api/login", post={"username": "kids", "password": "right"})[0], 403)
        root = self.get("api/login", post={"password": "right"})[2]
        kids = self.get("api/login", post={"username": "kids", "password": "secret"})[2]
        self.assertNotEqual(root, kids)
        self.assertEqual([len(json.loads(self.get("api/watch/lists", c)[1])["lists"]) for c in (root, kids)], [3, 1])
        s = json.loads(self.get("api/session", kids)[1])
        self.assertEqual((s["user"], s["logged_in"], "log" in s["capabilities"]), ("kids", True, False))
        self.assertEqual([self.get("api/watch/log", c)[0] for c in (root, kids)], [200, 401])
        self.assertEqual(self.get("api/watch/lists", kids.replace("user-", "all-"))[0], 401)
        self.get("api/logout", root, post={})
        self.assertEqual([self.get("api/watch/lists", c)[0] for c in (root, kids)], [401, 200])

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
        self.assertEqual(self.ask("watch/qualities", {}), {"qualities": [], "original": True})
        self.assertEqual(len(self.ask("watch/lists", {})["lists"]), 2)
        self.assertNotIn("now", self.ask("watch/channels", {"list": "works"})["items"][1])
        self.assertEqual([self.get(p)[0] for p in ("api/watch/epg?ref=one", "iptv/hls1?kind=1", "logo/1.png")], [400, 404, 404])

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

    def test_an_app_has_one_stream(self):
        """X-Viewer: the next request ends the one before, also on the way to an IPTV channel; another app's goes on."""
        self.start()
        me, other = "a" * 32, "b" * 32

        def ask(viewer, path="stream?ref=one"):
            c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
            self.addCleanup(c.close)
            c.request("GET", "/" + path, headers={"X-Viewer": viewer} if viewer else {})
            r = c.getresponse()
            self.addCleanup(r.close)
            self.assertEqual((r.status, len(r.read(188))), (200, 188))
            return r

        def ended(r):
            """Within seconds: the stream alone would go on for ever."""
            until = time.monotonic() + 5
            try:
                while time.monotonic() < until:
                    if not r.read(188 * 50):
                        return True
            except (OSError, http.client.HTTPException):
                return True
            return False
        theirs, silent, first = ask(other + "-1"), ask(""), ask(me + "-1")
        second = ask(me + "-3", "stream?ref=three")
        self.assertTrue(ended(first))
        with self.assertRaises((OSError, http.client.HTTPException)):
            ask(me + "-2")  # it was overtaken on its way
        self.assertEqual([len(r.read(188 * 50)) for r in (second, theirs, silent)], [188 * 50] * 3)
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(c.close)
        c.request("GET", "/iptv/hls1?kind=1", headers={"X-Viewer": me + "-4"})
        with c.getresponse() as r:
            self.assertEqual(json.loads(r.read()), {"kind": "hls"})
        self.assertTrue(ended(second))

    def test_each_channel_is_where_it_says(self):
        self.start()
        for file in ("works", "iptv"):
            for c in self.ask("watch/channels", {"list": file})["items"][1:]:
                address = c["stream"]
                if c["kind"] is None:
                    self.assertEqual(json.loads(self.get(address + "?kind=1")[1]), {"kind": "hls"})
                    self.assertTrue(self.get(address + ".m3u8")[1].startswith(b"#EXTM3U"))
                elif c["kind"] == "file":
                    self.assertEqual(self.get(address, most=4)[1], b"RIFF")
                else:
                    self.assertEqual(self.get(address + ("&q=raw" if c["qualities"] else ""), most=188)[1][:1], b"\x47", address)

    def test_what_has_an_end(self):
        """A list of pieces that says it is whole; a file, from any place in it."""
        self.start()
        text = self.get("iptv/hlsend.m3u8")[1].decode()
        pieces = re.findall(r"^[^#\n]+$", text, re.M)
        self.assertEqual((len(pieces), text.splitlines()[-1]), (30, "#EXT-X-ENDLIST"))
        self.assertEqual(self.get("iptv/" + pieces[-1])[1], testserver.second_of(23, 58) + testserver.second_of(23, 59))
        self.assertEqual(self.get("iptv/hlsend-30.ts")[0], 404)
        whole = testserver.sound()
        for asked, code, want in ((None, 200, whole), ("bytes=0-", 206, whole), ("bytes=400000-", 206, whole[400000:]), ("bytes=10-19", 206, whole[10:20]), ("bytes=900000-", 416, b"")):
            c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
            self.addCleanup(c.close)
            c.request("GET", "/iptv/file1", headers={"Range": asked} if asked else {})
            with c.getresponse() as r:
                self.assertEqual((r.status, r.read() == want), (code, True), asked)
                self.assertEqual(r.getheader("Content-Length"), str(len(want)), asked)
                if code == 206:
                    self.assertRegex(r.getheader("Content-Range"), r"^bytes \d+-\d+/%d$" % len(whole))
                if code == 200:
                    self.assertEqual(r.getheader("Accept-Ranges"), "bytes")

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


def dotnet():
    """The program that builds and runs tools/testserver-iis, if this computer has one recent enough."""
    found = shutil.which("dotnet")
    if not found or not os.path.isdir(CSHARP):
        return None
    sdks = subprocess.run([found, "--list-sdks"], capture_output=True, text=True).stdout
    return found if any(int(v) >= 11 for v in re.findall(r"^(\d+)\.", sdks, re.M)) else None


CSHARP = os.path.join(ROOT, "tools", "testserver-iis")


class CSharpServer(Server):
    """The same server for IIS, run here without IIS: all that the other one is asked, and what it does more."""

    @classmethod
    def setUpClass(cls):
        cls.dotnet = dotnet()
        if not cls.dotnet:
            raise unittest.SkipTest("needs the .NET SDK, 11 or newer")
        built = subprocess.run([cls.dotnet, "build", CSHARP, "-c", "Release", "-nologo", "-v", "q"], capture_output=True, text=True)
        if built.returncode:
            raise AssertionError(built.stdout + built.stderr)

    def start(self, password="", users=None, without=(), **settings):
        args = [self.dotnet, os.path.join(CSHARP, "bin", "Release", "net11.0", "TestServer.dll"), "--urls", "http://127.0.0.1:0"]
        given = dict({"Password": password, "Without": ",".join(without)}, **settings)
        given.update({"Users:" + name: secret for name, secret in (users or {}).items()})
        for name, value in given.items():
            args.append("--TestServer:%s=%s" % (name, value))
        # Its own folder: its settings are looked for in the current one
        p = subprocess.Popen(args, cwd=os.path.dirname(args[1]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        said = ""
        for line in p.stdout:
            said += line
            port = re.search(r"listening on: http://127\.0\.0\.1:(\d+)", line)
            if port:
                self.server = types.SimpleNamespace(server_address=("127.0.0.1", int(port.group(1))))
                return
        self.fail("It didn't start: " + said)

    def test_pictures_have_no_false_start(self):
        """The same bytes as the other server's, whose pictures are looked at there."""
        self.start()
        pieces = re.findall(r"^hls1-(\d+)\.ts$", self.get("iptv/hls1.m3u8")[1].decode(), re.M)
        self.assertEqual(len(pieces), 5)
        for n in map(int, pieces):
            self.assertEqual(self.get("iptv/hls1-%d.ts" % n)[1], testserver.second_of(21, n * 2) + testserver.second_of(21, n * 2 + 1))
        data = self.get("stream?ref=one", most=len(testserver.second_of(1, 0)) * 3)[1]
        now = int(time.time())
        self.assertIn(data, [b"".join(testserver.second_of(1, s + i) for i in range(3)) for s in range(now - 6, now)])

    def test_the_same_answers(self):
        """But for the time of the programmes, which could change between the two."""
        self.start(Id="abc")
        mine = {}
        for path in ("session", "watch/lists", "watch/qualities", "watch/channels?list=works", "watch/channels?list=fails", "watch/channels?list=iptv"):
            mine[path] = json.loads(self.get("api/" + path)[1])
        Server.start(self, id="abc")
        for path, answer in mine.items():
            other = json.loads(self.get("api/" + path)[1])
            for item in answer.get("items", []) + other.get("items", []):
                item.pop("now", None), item.pop("next", None)
            self.assertEqual(answer, other, path)

    def test_users_alone_ask_for_a_login(self):
        self.start(users={"review": "secret"})
        self.assertTrue(self.ask("session", {})["login_needed"])
        self.assertEqual([self.get("api/watch/lists")[0], self.get("api/login", post={"password": ""})[0]], [401, 403])
        cookie = self.get("api/login", post={"username": "review", "password": "secret"})[2]
        self.assertEqual([b["id"] for b in json.loads(self.get("api/watch/lists", cookie)[1])["lists"]], ["works"])

    def test_too_many_tries(self):
        self.start(users={"review": "secret"}, Tries=3)
        tries = [self.get("api/login", post={"username": "review", "password": p})[0] for p in ("a", "secret", "a", "b", "c", "secret")]
        self.assertEqual(tries, [403, 200, 403, 403, 403, 429])  # a right one starts the count again

    def test_too_many_streams(self):
        self.start(StreamsEach=1)
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        self.addCleanup(c.close)
        c.request("GET", "/stream?ref=one")
        r = c.getresponse()
        self.addCleanup(r.close)
        self.assertEqual((r.status, r.read(1)), (200, b"\x47"))
        self.assertEqual(self.get("stream?ref=three")[0], 503)
        r.close()
        c.close()
        for _ in range(50):  # it notices within a second or two that nobody is there
            if self.get("stream?ref=three", most=1)[0] == 200:
                return
            time.sleep(0.1)
        self.fail("the place of who left isn't free again")

    def test_only_the_proxy_says_who_the_visitor_is(self):
        def tries():
            out = []
            for i in range(3):
                c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
                c.request("POST", "/api/login", b'{"password": "x"}', {"Content-Type": "application/json", "X-Forwarded-For": "203.0.113.%d" % i})
                with c.getresponse() as r:
                    out.append(r.status)
                c.close()
            return out
        self.start(password="right", Tries=1)
        self.assertEqual(tries(), [403, 429, 429])
        self.start(password="right", Tries=1, Proxy="127.0.0.1")
        self.assertEqual(tries(), [403, 403, 403])


if __name__ == "__main__":
    unittest.main()
