"""sources.py: a provider's channels as favourites lists; against a real HTTP server on this machine."""
import base64
import gzip
import http.server
import json
import os
import stat
import sys
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from boxstubs import EPG, ROOT_PASSWORD, FakeBox, Request, ref
from BoxDeck import core, guide, iptv, sources, watch, web

FR2 = ref(0x245A)
M3U = """#EXTM3U
#EXTINF:-1 tvg-id="a" group-title="News;Public",News: 24, live
#EXTVLCOPT:http-user-agent=My Player/1.0
http://tv.example:8080/live/joe/s3cret/1.ts
#EXTINF:-1 tvg-name="Two" group-title="News",
http://tv.example/a%20b/2.m3u8?t=5%25
#EXTINF:-1,Sport One
#EXTGRP:Sport
http://tv.example/3|User-Agent=Kodi&Referer=http://r.example/
#EXTINF:-1 group-title="Films",A film
http://tv.example/movie/joe/s3cret/9.mkv
#EXTINF:-1 group-title="Odd",A file
file:///etc/shadow
#EXTINF:-1,Alone
http://tv.example/4
"""


class Server(http.server.BaseHTTPRequestHandler):
    m3u = M3U
    xmltv = ""
    code = 200
    asked = []

    def do_GET(self):
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        Server.asked.append(self.path)
        code, body = Server.code, b"<html>no</html>"
        if u.path == "/list.m3u":
            body = Server.m3u.encode()
        elif u.path == "/list.gz":
            body = gzip.compress(Server.m3u.encode())
        elif u.path == "/guide.xml":
            body = Server.xmltv.encode()
        elif u.path == "/guide.xml.gz" or u.path == "/xmltv.php" and q == {"username": "joe", "password": "p/w"} and Server.xmltv:
            body = gzip.compress(Server.xmltv.encode())
        elif u.path == "/player_api.php":
            good = (q["username"], q["password"]) == ("joe", "p/w")
            streams = [{"name": "Two", "stream_id": 2, "category_id": "20"}, {"name": "One", "stream_id": 1, "category_id": "10", "epg_channel_id": "a"},
                       {"name": "Lost", "stream_id": "3", "category_id": None}, {"name": "Bad", "stream_id": "../x", "category_id": "10"}]
            body = json.dumps({"user_info": {"auth": int(good), "status": "Active"}} if "action" not in q else
                              [{"category_id": "10", "category_name": "First"}, {"category_id": 20, "category_name": "Second"}]
                              if q["action"] == "get_live_categories" else streams).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.02})
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        self.box.channel(FR2, "FRANCE 2")
        self.box.favourites("userbouquet.fr.tv", "TNT", [FR2])
        Server.m3u, Server.xmltv, Server.code, Server.asked = M3U, "", 200, []
        sources._guiding.clear()
        iptv._Index.seen, iptv._Index.ids = None, {}  # another box's
        self.main = []  # what the reading threads leave to the main loop: wait() is that loop here
        from twisted.internet import reactor
        patch = mock.patch.object(reactor, "callFromThread", lambda f, *a: self.main.append((f, a)))
        patch.start()
        self.addCleanup(patch.stop)
        self.reloads = []
        patch = mock.patch.object(sources.eDVBDB, "reloadBouquets", lambda db: self.reloads.append(1), create=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.wait, lambda: sources._guiding)  # its thread ends before the box does
        sources._busy.clear()
        sources._draft.update(token="", busy=False, source=None, groups={})

    def api(self, method, path, **body):
        req = Request(method, args=body if method == "GET" else None, body=json.dumps(body).encode(), postpath=path.split("/"))
        answer = json.loads(web.Api().render(req))
        self.code = req.code
        return answer

    def wait(self, busy):
        end = time.time() + 5
        while time.time() < end:
            while self.main:
                f, a = self.main.pop(0)
                f(*a)
            if not busy():
                break
            time.sleep(0.01)
        self.assertFalse(busy())

    def read(self, **body):
        token = self.api("POST", "sources/read", **body)["token"]
        self.wait(lambda: self.api("GET", "sources/read", token=token)["busy"])
        return token, self.api("GET", "sources/read", token=token)

    def add(self, *groups, name="Mine", guide_url=None, **body):
        token, _ = self.read(**(body or {"kind": "m3u", "url": self.base + "/list.m3u"}))
        return self.api("POST", "sources", token=token, name=name, groups=list(groups), **({} if guide_url is None else {"guide_url": guide_url}))

    def refresh(self):
        sid = sources.load()[0]["id"]
        self.api("POST", "sources/refresh", id=sid)
        self.wait(lambda: sid in sources._busy or sources._guiding)
        return sources.summary()["sources"][0]

    def text(self, name):
        with open(os.path.join(self.box.dir, name), encoding="utf-8") as f:
            return f.read()

    def ours(self):
        return sorted(f for f in os.listdir(self.box.dir) if f.startswith("userbouquet.boxdeck_"))


class Reading(Base):
    def test_a_playlist(self):
        _, d = self.read(kind="m3u", url=self.base + "/list.m3u")
        self.assertEqual(d["groups"], [{"name": "News", "channels": 2}, {"name": "Sport", "channels": 1}, {"name": "", "channels": 1}])
        self.assertEqual((d["name"], d["error"]), ("127.0.0.1", None))

    def test_a_compressed_one(self):
        self.assertEqual(len(self.read(kind="m3u", url=self.base + "/list.gz")[1]["groups"]), 3)

    def test_names_and_headers(self):
        a, b, c, d = sources.parse_m3u(iter(M3U.split("\n")))
        self.assertEqual((a.name, a.headers), ("News: 24, live", (("User-Agent", "My Player/1.0"),)))
        self.assertEqual((b.name, b.headers), ("Two", ()))
        self.assertEqual((c.url, dict(c.headers)["Referer"]), ("http://tv.example/3", "http://r.example/"))

    def test_the_xtream_login(self):
        _, d = self.read(kind="xtream", url=self.base + "/get.php", username="joe", password="p/w")
        self.assertEqual([g["name"] for g in d["groups"]], ["First", "Second", ""])
        self.assertEqual(sources._draft["groups"]["First"][0].url, self.base + "/live/joe/p%2Fw/1.ts")
        self.assertEqual(self.read(kind="xtream", url=self.base, username="joe", password="no")[1]["error"],
                         "The provider refused the username or password")

    def test_what_goes_wrong_is_said(self):
        for path, error in (("/page", "This address gives no playlist"), ("/player_api.php?username=a&password=b", "This address gives no playlist")):
            self.assertEqual(self.read(kind="m3u", url=self.base + path)[1]["error"], error)
        Server.m3u = "#EXTM3U\n#EXT-X-VERSION:3\n"
        self.assertIn("single channel", self.read(kind="m3u", url=self.base + "/list.m3u")[1]["error"])
        Server.code = 403
        self.assertIn("(error 403)", self.read(kind="m3u", url=self.base + "/list.m3u")[1]["error"])
        self.assertEqual(self.read(kind="m3u", url="http://127.0.0.1:1/x")[1]["error"], sources.UNREACHABLE)

    def test_too_big(self):
        with mock.patch.object(sources, "MAX_BYTES", 100):
            self.assertIn("too big", self.read(kind="m3u", url=self.base + "/list.gz")[1]["error"])

    def test_bad_addresses(self):
        for url in ("", "file:///etc/shadow", "http://", "http://a b/", "http://a:99999/"):
            self.api("POST", "sources/read", kind="m3u", url=url)
            self.assertEqual(self.code, 400, url)
        self.api("POST", "sources/read", kind="xtream", url=self.base, username="joe")
        self.assertEqual(self.code, 400)


class Lists(Base):
    def test_one_list_per_category(self):
        before = self.text("userbouquet.fr.tv")
        s = self.add("News", "")["sources"][0]
        self.assertEqual((s["channels"], s["groups"], s["error"]), (3, ["News", ""], None))
        self.assertEqual(len(self.ours()), 2)
        self.assertEqual(self.text("userbouquet.fr.tv"), before)
        lists = watch.bouquets()["bouquets"]
        self.assertEqual([(b["name"], b["channels"]) for b in lists], [("TNT", 1), ("Mine | News", 2), ("Mine", 1)])
        items = watch.channels(lists[1]["file"])["items"]
        self.assertEqual([i["name"] for i in items], ["News: 24, live", "Two"])
        self.assertEqual(self.reloads, [1])

    def test_the_address_survives_enigma2s_way_of_writing_it(self):
        self.add("News", "Sport")
        found = {name: iptv.parse(r) for r, name in iptv.entries().values()}
        self.assertEqual(found["Two"].url, "http://tv.example/a%20b/2.m3u8?t=5%25")
        self.assertEqual(found["News: 24, live"], iptv.Source("http://tv.example:8080/live/joe/s3cret/1.ts", (("User-Agent", "My Player/1.0"),)))
        self.assertEqual(dict(found["Sport One"].headers), {"User-Agent": "Kodi", "Referer": "http://r.example/"})

    def test_the_login_is_never_given_back(self):
        token, d = self.read(kind="xtream", url=self.base, username="joe", password="p/w")
        answers = json.dumps([d, self.api("POST", "sources", token=token, name="X", groups=["First"]), self.api("GET", "sources")])
        for secret in ("joe", "p/w", "p%2Fw", ":%d" % self.server.server_port):  # with its colon: a time can hold the same digits
            self.assertNotIn(secret, answers)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(os.stat(sources._path()).st_mode), 0o600)

    def test_the_login_kept_never_goes_to_another_server(self):
        self.add("First", kind="xtream", url=self.base, username="joe", password="p/w")
        sid = sources.load()[0]["id"]
        self.api("POST", "sources/read", id=sid, url="http://127.0.0.1:1")
        self.assertEqual(self.code, 400)
        self.assertEqual(self.read(id=sid)[1]["chosen"], ["First"])

    def test_choosing_other_categories(self):
        self.add("News", "Sport")
        news = [b["file"] for b in watch.bouquets()["bouquets"] if b["name"] == "Mine | News"]
        token, _ = self.read(id=sources.load()[0]["id"])
        self.api("POST", "sources", token=token, name="Mine", groups=["News"])
        self.assertEqual(self.ours(), news)
        self.assertNotIn("Sport", self.text("bouquets.tv"))
        self.assertEqual(len(sources.load()), 1)

    def test_deleting_takes_only_its_own_lists(self):
        before = self.text("bouquets.tv")
        self.add("News", name="A")
        self.add("Sport", name="B")
        self.api("POST", "sources/delete", id=sources.load()[0]["id"])
        self.assertEqual([b["name"] for b in watch.bouquets()["bouquets"]], ["TNT", "B | Sport"])
        self.api("POST", "sources/delete", id=sources.load()[0]["id"])
        self.assertEqual((self.ours(), self.text("bouquets.tv")), ([], before))

    def test_refused(self):
        self.assertIn("at least one", self.add()["error"])
        self.add("News")
        self.assertIn("this name", self.add("Sport")["error"])
        with mock.patch.object(sources, "MAX_CHANNELS", 1):
            self.assertIn("fewer categories", self.add("News", name="Other")["error"])
        self.api("POST", "sources", token="old", name="x", groups=["News"])
        self.assertEqual(self.code, 400)
        core._controller.job = core.Job("scan", {})
        self.add("News", name="Other")
        self.assertEqual((self.code, len(sources.load())), (409, 1))


class Logins(Base):
    """The Xtream logins of the XStreamity plugin's file."""
    def file(self, text, folder="xstreamity"):
        os.makedirs(os.path.join(self.box.dir, folder), exist_ok=True)
        with open(os.path.join(self.box.dir, folder, "playlists.txt"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_none(self):
        self.assertEqual(self.api("GET", "sources")["logins"], [])
        self.file("")
        self.assertEqual(self.api("GET", "sources")["logins"], [])

    def test_what_is_read(self):
        self.file("\ufeffhttp://one.example:8080/get.php?username=joe&password=s3cret&type=m3u_plus&output=ts #Living room\n"
                  "#http://off.example/get.php?username=joe&password=s3cret\n# \n\nhttp://none.example/list.m3u\nhttp://half.example/get.php?username=joe&password=\n"
                  "http://bad.example:99999/get.php?username=joe&password=s3cret\nhttp://[x/get.php?username=joe&password=s3cret\nnot an address\n"
                  "https://two.example/get.php?password=p%2Fw&username=ann\nhttps://two.example/get.php?username=bob&password=s3cret\n")
        self.assertEqual([(x["url"], x["username"], x["password"], x["name"]) for x in sources._logins().values()],
                         [("http://one.example:8080", "joe", "s3cret", "Living room"), ("https://two.example", "ann", "p/w", ""), ("https://two.example", "bob", "s3cret", "")])
        answer = self.api("GET", "sources")
        self.assertEqual([(x["name"], x["server"]) for x in answer["logins"]], [("Living room", "one.example"), ("", "two.example"), ("", "two.example")])
        for secret in ("joe", "s3cret", "p/w", "get.php", "8080"):
            self.assertNotIn(secret, json.dumps(answer))

    def test_a_folder_of_its_own(self):
        self.file("http://one.example/get.php?username=a&password=b\n", "elsewhere")
        with open(os.path.join(self.box.dir, "settings"), "a", encoding="utf-8") as f:
            f.write("\nconfig.plugins.XStreamity.location=%s\n" % os.path.join(self.box.dir, "elsewhere"))
        self.assertEqual(len(sources.logins()), 1)

    def test_import(self):
        text = "%s/get.php?username=joe&password=p%%2Fw&type=m3u_plus&output=ts #My provider\n" % self.base
        self.file(text)
        which = {"login": sources.logins()[0]["id"]}
        # What is sent along counts for nothing: the login only goes to its own server
        token, d = self.read(**{"from": which, "kind": "m3u", "url": "http://127.0.0.1:1/x", "username": "eve"})
        self.assertEqual((d["error"], d["name"], [g["name"] for g in d["groups"]]), (None, "My provider", ["First", "Second", ""]))
        answer = self.api("POST", "sources", token=token, name=d["name"], groups=["First"])
        self.assertEqual((answer["sources"][0]["kind"], answer["sources"][0]["channels"]), ("xtream", 1))
        self.assertNotIn("p/w", json.dumps([d, answer]))
        self.assertIsNone(self.refresh()["error"])
        with open(os.path.join(self.box.dir, "xstreamity", "playlists.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)
        self.file("http://other.example/get.php?username=joe&password=x\n")  # another one in its place
        for wrong in (which, {"login": None}, {"login": "0"}):
            self.api("POST", "sources/read", **{"from": wrong})
            self.assertEqual(self.code, 400, wrong)


class OtherLists(Base):
    def setUp(self):
        super().setUp()
        self.box.favourites("userbouquet.web.tv", "Radios", [FR2, "4097:0:1:7:0:0:0:0:0:0:http%3a//joe%3as3cret@r.example/a%2520b#User-Agent=X:Radio A",
                                                             "4097:0:0:0:0:0:0:0:0:0:/media/film.ts:Film"])
        self.box.favourites("userbouquet.relay.tv", "Relay", ["1:0:1:1:0:0:0:0:0:0:http%3a//127.0.0.1%3a17999/1%3a0%3a1:Sat"])
        self.box.favourites("userbouquet.pluto_tv_fr.tv", "Pluto", ["5002:0:1:1:0:0:0:0:0:0:pluto%3a//abc:P"])
        self.path = os.path.join(self.box.dir, "userbouquet.web.tv")
        with open(self.path, "ab") as f:
            f.write(b"#SERVICE 1:64:0:0:0:0:0:0:0:0::Caf\xe9\r\n")  # not UTF-8, another line end
        with open(self.path, "rb") as f:
            self.before = f.read()

    def get(self, name="userbouquet.web.tv", kind="m3u", password=ROOT_PASSWORD):
        return base64.b64decode(self.api("POST", "sources/download", file=name, password=password, **{"as": kind}).get("data", ""))

    def test_which(self):
        self.add("News")
        answer = self.api("GET", "sources")
        self.assertEqual([(b["name"], b["channels"]) for b in answer["lists"]], [("Radios", 1)])
        self.assertNotIn("s3cret", json.dumps(answer))

    def test_the_password_is_needed(self):
        for kind in ("m3u", "list"):
            self.assertEqual((self.get(kind=kind, password="wrong"), self.code), (b"", 403))
            self.assertIn(b"s3cret", self.get(kind=kind))

    def test_what_can_be_had(self):
        self.add("News")
        for name, kind in ((self.ours()[0], "m3u"), (self.ours()[0], "list"), ("../shadow", "list"), ("lamedb5", "list"),
                           ("userbouquet.fr.tv", "list"), ("userbouquet.pluto_tv_fr.tv", "list"), ("userbouquet.web.tv", "x")):
            self.assertEqual((self.get(name, kind), self.code), (b"", 400), name)

    def test_enigma2s_own_file_as_it_is(self):
        self.assertEqual(self.get(kind="list"), self.before)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.before)

    def test_as_m3u(self):
        self.box.favourites("userbouquet.h.tv", ':: A "B" ::', ["4097:0:1:0:0:0:0:0:0:0:http%3a//t.example/1#User-Agent=X&Referer=http%3a//r/&X-Key=a%250ab:One, two",
                                                             "4097:0:1:0:0:0:0:0:0:0:http%3a//t.example/a b%0a2:Three"])
        m3u = self.get("userbouquet.h.tv").decode()
        self.assertEqual(m3u.split("\n"), ["#EXTM3U", "#EXTINF:-1 group-title=\"A 'B'\",One, two", "#EXTVLCOPT:http-user-agent=X",
                                                "#EXTVLCOPT:http-referrer=http://r/", '#EXTHTTP:{"X-Key": "a%0ab"}', "http://t.example/1",
                                                "#EXTINF:-1 group-title=\"A 'B'\",Three", "http://t.example/a%20b%0A2", ""])
        a, b = sources.parse_m3u(iter(m3u.split("\n")))  # BoxDeck reads it back
        self.assertEqual((a.name, a.group, a.url, dict(a.headers)["User-Agent"]), ("One, two", "A 'B'", "http://t.example/1", "X"))
        self.assertEqual(b.name, "Three")


class Refreshing(Base):
    def test_a_changed_playlist(self):
        self.add("News", "Sport")
        self.assertIsNone(self.refresh()["error"])
        self.assertEqual(len(self.reloads), 1)  # nothing new: the TV's lists aren't loaded again
        Server.m3u = M3U.replace("Two", "Deux").replace("#EXTGRP:Sport", "#EXTGRP:Sports")
        s = self.refresh()
        self.assertEqual((s["channels"], s["missing"]), (2, ["Sport"]))
        self.assertEqual(len(self.ours()), 2)  # the category gone keeps its list
        self.assertIn("Deux", "".join(self.text(f) for f in self.ours()))

    def test_a_failure_changes_nothing(self):
        self.add("News")
        before = self.text(self.ours()[0])
        for code, m3u in ((500, M3U), (200, "#EXTM3U\n#EXTINF:-1,x\n")):
            Server.code, Server.m3u = code, m3u
            self.assertTrue(self.refresh()["error"])
            self.assertEqual(self.text(self.ours()[0]), before)

    def test_a_list_deleted_on_the_tv_stays_deleted(self):
        self.add("News", "Sport")
        top = os.path.join(self.box.dir, "bouquets.tv")
        lines = self.text("bouquets.tv").split("\n")
        with open(top, "w", encoding="utf-8") as f:
            f.write("\n".join(lines[:3] + lines[4:]))
        self.assertEqual(self.refresh()["groups"], ["News"])
        self.assertEqual(len(self.ours()), 1)

    def test_when(self):
        now = 1.8e9
        for tried, error, want in ((now - 3600, None, False), (now - 90000, None, True), (now - 3600, "x", False), (now - 4 * 3600, "x", True)):
            self.assertEqual(sources.due({"tried": tried, "error": error}, now), want)
        self.add("News")
        with mock.patch.object(sources, "Later") as later, mock.patch.object(sources, "refresh") as refresh:
            sources._tick()
            refresh.assert_not_called()
            with mock.patch.object(sources, "due", return_value=True):
                sources._tick()
            refresh.assert_called_once()
            self.assertEqual(later.call_count, 2)


def when(seconds):
    return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(seconds))


class Guide(Base):
    def setUp(self):
        super().setUp()
        self.now = int(time.time()) // 60 * 60
        self.address = self.base + "/guide.xml"
        Server.xmltv = self.xmltv()

    def xmltv(self, more=""):
        def programme(channel, begin, minutes, title):
            return '<programme start="%s" stop="%s" channel="%s"><title>%s</title><sub-title>Sub</sub-title><desc>About\nit &amp; more</desc></programme>' % (
                when(self.now + begin * 60), when(self.now + (begin + minutes) * 60), channel, title)
        return "<?xml version='1.0' encoding='UTF-8'?><!DOCTYPE tv SYSTEM 'xmltv.dtd'><tv><channel id='A'><display-name>Whatever</display-name></channel>" \
            "<channel id='x2'><display-name>TWO HD</display-name></channel><channel id='x9'><display-name>Nobody</display-name></channel>" \
            + programme("A", -10, 30, "Now on A") + programme("A", 20, 30, "Next on A") + programme("A", -90, 60, "Over") + programme("A", 60 * 24 * 9, 30, "Far") \
            + programme("x2", -5, 60, "On Two") + programme("x9", -5, 60, "On none") + more + "</tv>"

    def names(self, index=1):
        """{channel: what is on now}, as the Watch page has it."""
        self.wait(lambda: sources._guiding)
        EPG.nownext = {(r, 0): (b, d, t) for r, b, d, t, _, _ in EPG.events if b <= time.time() < b + d}
        items = watch.channels(watch.bouquets()["bouquets"][index]["file"])["items"]
        return {i["name"]: (i.get("now") or {}).get("title") for i in items}

    def test_the_guide_the_playlist_names(self):
        for header in ('x-tvg-url="%s"' % self.address, 'url-tvg="%s/page,/guide.xml.gz"' % self.base):  # the second of two, and relative
            with self.subTest(header):
                EPG.events = []
                Server.m3u = M3U.replace("#EXTM3U", "#EXTM3U " + header, 1)
                self.assertTrue(self.read(kind="m3u", url=self.base + "/list.m3u")[1]["guide"])
                self.add("News", name=header[:5])
                self.assertEqual(self.names(), {"News: 24, live": "Now on A", "Two": "On Two"})
                self.assertEqual([(e[1] - self.now, e[2], e[3], e[4], e[5]) for e in EPG.events if "A" == e[3][-1]],
                                 [(-600, 1800, "Now on A", "Sub", "About it & more"), (1200, 1800, "Next on A", "Sub", "About it & more")])
                self.assertEqual(sources.summary()["sources"][-1]["guide"], {"channels": 2, "error": None})

    def test_the_xtream_login_s_own(self):
        self.add("First", "Second", kind="xtream", url=self.base, username="joe", password="p/w")
        self.assertEqual((self.names(1), self.names(2)), ({"One": "Now on A"}, {"Two": "On Two"}))
        self.assertNotIn("p%2Fw", json.dumps(self.api("GET", "sources")))

    def test_one_given_instead_then_the_provider_s_again(self):
        self.assertFalse(self.read(kind="m3u", url=self.base + "/list.m3u")[1]["guide"])
        self.add("News", guide_url=self.address)
        self.assertEqual(self.names()["Two"], "On Two")
        answer = self.api("GET", "sources")
        self.assertTrue(answer["sources"][0]["own_guide"])
        self.assertNotIn("guide.xml", json.dumps(answer))
        EPG.events = []
        self.refresh()  # every day
        self.assertEqual(self.names()["Two"], "On Two")
        sid = sources.load()[0]["id"]
        for given, own in (({}, True), ({"guide_url": ""}, False)):
            token, _ = self.read(id=sid)
            self.api("POST", "sources", token=token, name="Mine", groups=["News"], **given)
            self.wait(lambda: sources._guiding)
            self.assertEqual(sources.summary()["sources"][0]["own_guide"], own)
        self.assertIsNone(sources.summary()["sources"][0]["guide"])
        token, _ = self.read(id=sid)
        self.api("POST", "sources", token=token, name="Mine", groups=["News"], guide_url="file:///etc/shadow")
        self.assertEqual(self.code, 400)

    def test_what_goes_wrong_leaves_the_lists(self):
        for path, error in (("/page", sources.NOT_A_GUIDE), ("/list.m3u", sources.NOT_A_GUIDE)):
            self.add("News", name=path, guide_url=self.base + path)
            self.wait(lambda: sources._guiding)
            s = sources.summary()["sources"][-1]
            self.assertEqual((s["guide"], s["error"], s["channels"]), ({"channels": 0, "error": error}, None, 2))
        self.assertEqual(EPG.events, [])

    def test_a_playlist_can_t_lead_into_the_home_network(self):
        Server.m3u = M3U.replace("#EXTM3U", '#EXTM3U url-tvg="http://127.0.0.2:%d/guide.xml"' % self.server.server_port, 1)
        self.add("News")
        self.wait(lambda: sources._guiding)
        self.assertEqual(sources.summary()["sources"][0]["guide"], {"channels": 0, "error": sources.UNREACHABLE})
        self.assertNotIn("/guide.xml", Server.asked)

    def test_read_again_when_enigma2_lost_it(self):
        self.add("News", guide_url=self.address)
        self.names()
        with mock.patch.object(sources, "Later"), mock.patch.object(sources, "refresh") as refresh:
            sources._tick(True)
            refresh.assert_not_called()
            EPG.nownext = {}
            sources._tick()
            refresh.assert_not_called()  # only at the start: a guide can have gaps
            sources._tick(True)
            refresh.assert_called_once()

    def test_each_channel_has_numbers_of_its_own(self):
        self.add("News", "Sport", "")
        refs = [r.split(":") for r, _ in iptv.entries().values()]
        self.assertEqual(len({tuple(r[3:6]) for r in refs}), 4)
        for r in refs:
            self.assertTrue(all(0 < int(x, 16) < 0xFFFF for x in r[3:6]), r)
            self.assertGreaterEqual(int(r[5], 16), 0xFF00)


class GuideFile(unittest.TestCase):
    NOW = 1798000000

    def parse(self, body, *wanted):
        return guide.parse(iter([b"<tv>" + body.encode() + b"</tv>"]), [guide.Wanted(*w) for w in wanted], self.NOW)

    def test_times(self):
        for text, want in (("20261223042640 +0000", self.NOW), ("20261223052640 +0100", self.NOW), ("20261223002640 -0400", self.NOW),
                           ("20261223042640", self.NOW), ("202612230426", self.NOW - 40), ("20261399", 0), ("", 0), (None, 0), ("soon", 0)):
            self.assertEqual(guide._time(text), want, text)

    def test_names(self):
        for a, b in (("TF1 HD", "tf1"), ("France 2 (1080p)", "FRANCE 2"), ("T\u00e9l\u00e9 4K", "Tele"), ("Canal+ [Geo-blocked]", "canal+")):
            self.assertEqual(guide._name(a), guide._name(b))
        self.assertNotEqual(guide._name("TF1 +1"), guide._name("TF1"))

    def test_the_id_comes_before_the_name(self):
        body = '<channel id="n"><display-name>One</display-name></channel><channel id="One.fr"><display-name>1</display-name></channel>' + "".join(
            '<programme start="20261223050000 +0000" stop="20261223060000 +0000" channel="%s"><title>%s</title></programme>' % x for x in (("n", "by name"), ("One.fr", "by id")))
        found = self.parse(body, ("r1", "one.fr@SD", "One"), ("r2", "gone.fr", "One HD"), ("r3", "", "Other"))
        self.assertEqual({r: [e[2] for e in events] for r, events in found.items()}, {"r1": ["by id"], "r2": ["by name"]})

    def test_without_ends_overlapping_and_without_titles(self):
        def p(start, title, stop=""):
            return '<programme start="2026122305%s00 +0000" %s channel="a"><title>%s</title></programme>' % (start, 'stop="2026122305%s00 +0000"' % stop if stop else "", title)
        found = self.parse(p("20", "Second") + p("00", "First") + p("30", "Inside", "35") + p("25", "") + p("40", "Last", "50"), ("r", "a", ""))
        self.assertEqual([(e[1], e[2]) for e in found["r"]], [(1200, "First"), (300, "Second"), (300, "Inside"), (600, "Last")])

    def test_cut_short(self):
        good = b'<tv><programme start="20261223050000" stop="20261223060000" channel="a"><title>T</title></programme><program'
        self.assertEqual(len(guide.parse(iter([good]), [guide.Wanted("r", "a", "")], self.NOW)), 1)
        for bad in (b"", b"<html></html>", b"#EXTM3U", b'{"a": 1}'):
            with self.assertRaises(guide.NoGuide):
                guide.parse(iter([bad]), [], self.NOW)

    def test_fewer_days_for_many_channels(self):
        body = "".join('<programme start="202612%02d050000" stop="202612%02d060000" channel="a"><title>T</title></programme>' % (d, d) for d in range(23, 31))
        for many, days in ((1, 4), (2000, 2), (5000, 1)):
            self.assertEqual(len(self.parse(body, *[("r%d" % i, "a" if not i else "z%d" % i, "") for i in range(many)])["r0"]), days)

    def test_stored_a_few_at_a_time(self):
        later, ended = [], []
        EPG.events = []
        self.addCleanup(setattr, EPG, "events", [])
        with mock.patch.object(guide, "Later", lambda s, fn: later.append(fn)):
            guide.store({"r%d" % i: [(1, 2, "t", "", "", 0)] for i in range(guide.AT_ONCE + 1)}, ended.append)
            self.assertEqual((len(EPG.events), ended), (guide.AT_ONCE, []))
            later.pop()()
            self.assertEqual((len(EPG.events), ended, later), (guide.AT_ONCE + 1, [guide.AT_ONCE + 1], []))


if __name__ == "__main__":
    unittest.main()
