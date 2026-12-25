"""sources.py: a provider's channels as favourites lists; against a real HTTP server on this machine."""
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

from boxstubs import ROOT_PASSWORD, FakeBox, Request, ref
from BoxDeck import core, iptv, sources, watch, web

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
        elif u.path == "/player_api.php":
            good = (q["username"], q["password"]) == ("joe", "p/w")
            streams = [{"name": "Two", "stream_id": 2, "category_id": "20"}, {"name": "One", "stream_id": 1, "category_id": "10"},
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
        Server.m3u, Server.code, Server.asked = M3U, 200, []
        self.reloads = []
        patch = mock.patch.object(sources.eDVBDB, "reloadBouquets", lambda db: self.reloads.append(1), create=True)
        patch.start()
        self.addCleanup(patch.stop)
        sources._busy.clear()
        sources._draft.update(token="", busy=False, source=None, groups={})

    def api(self, method, path, **body):
        req = Request(method, args=body if method == "GET" else None, body=json.dumps(body).encode(), postpath=path.split("/"))
        answer = json.loads(web.Api().render(req))
        self.code = req.code
        return answer

    def wait(self, busy):
        end = time.time() + 5
        while busy() and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(busy())

    def read(self, **body):
        token = self.api("POST", "sources/read", **body)["token"]
        self.wait(lambda: self.api("GET", "sources/read", token=token)["busy"])
        return token, self.api("GET", "sources/read", token=token)

    def add(self, *groups, name="Mine", **body):
        token, _ = self.read(**(body or {"kind": "m3u", "url": self.base + "/list.m3u"}))
        return self.api("POST", "sources", token=token, name=name, groups=list(groups))

    def refresh(self):
        sid = sources.load()[0]["id"]
        self.api("POST", "sources/refresh", id=sid)
        self.wait(lambda: sid in sources._busy)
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
        self.assertEqual([(b["name"], b["channels"]) for b in lists], [("TNT", 1), ("Mine - News", 2), ("Mine", 1)])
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
        for secret in ("joe", "p/w", "p%2Fw", str(self.server.server_port)):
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
        news = [b["file"] for b in watch.bouquets()["bouquets"] if b["name"] == "Mine - News"]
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
        self.assertEqual([b["name"] for b in watch.bouquets()["bouquets"]], ["TNT", "B - Sport"])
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

    def open(self, name="userbouquet.web.tv", password=ROOT_PASSWORD):
        return self.api("POST", "sources/list", file=name, password=password)

    def test_which(self):
        self.add("News")
        answer = self.api("GET", "sources")
        self.assertEqual([(b["name"], b["channels"]) for b in answer["lists"]], [("Radios", 1), ("Pluto", 1)])
        self.assertNotIn("s3cret", json.dumps(answer))

    def test_the_addresses_need_the_password(self):
        self.assertNotIn("items", self.open(password="wrong"))
        self.assertEqual(self.code, 403)
        self.assertEqual([(i["name"], i["url"]) for i in self.open()["items"]], [("Radio A", "http://joe:s3cret@r.example/a%20b")])
        self.add("News")
        self.open(self.ours()[0])  # a source's own list: never
        self.assertEqual(self.code, 400)

    def test_changing_one(self):
        d = self.open()
        new = "https://new.example:8443/x%20y?a=1"
        self.assertEqual(self.api("POST", "sources/address", token=d["token"], line=d["items"][0]["line"], url=new), {"url": new})
        with open(self.path, "rb") as f:
            after = f.read()
        self.assertEqual(after, self.before.replace(b"http%3a//joe%3as3cret@r.example/a%2520b", b"https%3a//new.example%3a8443/x%2520y?a=1"))
        self.assertEqual(self.reloads, [1])
        copies = os.listdir(os.path.join(self.box.dir, "boxdeck-backup"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(self.open()["items"][0]["url"], new)
        self.api("POST", "sources/address", token=d["token"], line=d["items"][0]["line"], url="http://third.example/")  # once more
        self.assertEqual(self.code, 200)

    def test_refused(self):
        d = self.open()
        line = d["items"][0]["line"]
        for change in ({"token": "x"}, {"line": 0}, {"line": "1"}, {"url": ""}, {"url": "file:///etc/shadow"}, {"url": "http://a b/"}, {"url": "http://a/\nb"}):
            self.api("POST", "sources/address", **dict({"token": d["token"], "line": line, "url": "http://a.example/"}, **change))
            self.assertEqual(self.code, 400, change)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.before)
        with open(self.path, "wb") as f:
            f.write(b"#NAME Radios\n" + self.before)
        self.assertIn("changed", self.api("POST", "sources/address", token=d["token"], line=line, url="http://a.example/")["error"])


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


if __name__ == "__main__":
    unittest.main()
