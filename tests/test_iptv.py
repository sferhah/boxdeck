"""iptv.py: the lists' IPTV entries, passed on without their address; against real HTTP servers on this machine."""
import http.server
import json
import sys
import threading
import time
import types
import unittest
from unittest import mock

from boxstubs import EPG, FakeBox, Request, ref
from BoxDeck import core, iptv, watch, web, xtream

FR2 = ref(0x245A)
TS = b"\x47" + b"video" * 60000


def entry(url, name="Web TV", numbers="0:0:0:0", kind=4097):
    return "%d:0:1:%s:0:0:0:%s:%s" % (kind, numbers, url.replace(":", "%3a"), name)


class Server(http.server.BaseHTTPRequestHandler):
    seen = []  # (path, headers)

    def do_GET(self):
        Server.seen.append((self.path, dict(self.headers)))
        port = self.server.server_port
        code, ctype, body, more = 200, "video/mp2t", TS, {}
        if self.path.startswith("/live.m3u8"):
            ctype = "application/x-mpegURL"
            body = ('#EXTM3U\n#EXT-X-VERSION:3\n# http://remark.example/secret\n#EXT-X-KEY:METHOD=AES-128,URI="k.key?login=x"\n'
                    '#EXTINF:6,\nseg/1.ts?login=x\n#EXTINF:6,\nhttp://127.0.0.1:%d/seg/2.ts\n' % port).encode()
        elif self.path == "/moved":
            code, more = 302, {"Location": "/live.m3u8?login=x"}
        elif self.path == "/elsewhere":
            code, more = 302, {"Location": "http://localhost:%d/tv" % port}
        elif self.path == "/radio.m3u":
            ctype, body = "audio/x-mpegurl", b"#EXTM3U\n#EXTINF:-1,Radio\n/radio.mp3\n"
        elif self.path == "/radio.mp3":
            ctype, body = "audio/mpeg", b"ID3sound"
        elif self.path == "/odd.ts":  # an encrypted piece of video, called a playlist
            ctype, body = "application/x-mpegURL", b"\x9c\x01\n\xffvideo\n" * 50
        elif self.path == "/page":
            ctype, body = "text/html", b"<script>alert(1)</script>"
        elif self.path == "/no":
            code, body = 403, b"no"
        elif self.path == "/short":
            more = {"Content-Length": "999999"}
        if self.headers.get("Range") == "bytes=0-3":
            code, body, more = 206, body[:4], {"Content-Range": "bytes 0-3/%d" % len(body)}
        self.send_response(code)
        for k, v in dict({"Content-Type": ctype, "Content-Length": str(len(body))}, **more).items():
            self.send_header(k, v)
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
        self.box.channel(FR2, "FRANCE 2")
        Server.seen = []
        iptv._Index.seen, iptv._Index.ids = None, {}

    def tearDown(self):
        self.box.close()

    def wait(self, request):
        end = time.time() + 10
        while (not request.finished or iptv.Transfer.running) and time.time() < end:
            time.sleep(0.005)
        self.assertTrue(request.finished)
        return request

    def get(self, name, resource=None, **how):
        request = Request(postpath=name if isinstance(name, tuple) else (name,), **how)
        body = (resource or web.Iptv()).render_GET(request)
        if body != 1:
            request.written = body
            return request
        return self.wait(request)

    def add(self, path, **how):
        """A list with this one entry; its id."""
        r = entry(self.base + path, **how)
        self.box.favourites("userbouquet.web.tv", "Web", [r])
        return iptv.id_of(r)


class Entries(unittest.TestCase):
    def test_address_and_headers(self):
        s = iptv.parse(entry("https://tv.example/a?b=1#User-Agent=okhttp/4.12.0&X-Forwarded-For=1.2.3.4&Host=evil&Range=bytes"))
        self.assertEqual(s.url, "https://tv.example/a?b=1")
        self.assertEqual(s.headers, (("User-Agent", "okhttp/4.12.0"), ("X-Forwarded-For", "1.2.3.4")))

    def test_what_cannot_be_fetched(self):
        for url in ("pluto://5e46ae801f?ip=1.2.3.4", "file:///etc/shadow", "/media/film.ts", "http://", "http://127.0.0.1:17999/1:0:19",
                    "http://0.0.0.0:9999/x", "http://localhost:8001/x"):
            self.assertIsNone(iptv.parse(entry(url)), url)
        self.assertIsNone(iptv.parse(FR2))

    def test_no_header_can_be_smuggled(self):
        self.assertEqual(iptv.parse(entry("http://a.example/#User-Agent=x\r\nEvil: 1")).headers, ())


class Lists(Base):
    def test_a_list_shows_them_without_their_address(self):
        r = entry("http://user:secret@tv.example/live", "Arte")
        self.box.favourites("userbouquet.web.tv", "Web", [r])
        self.assertEqual(watch.bouquets()["bouquets"], [{"file": "userbouquet.web.tv", "name": "Web", "channels": 1, "iptv": 1, "icon": "web", "numbers": [1, 1]}])
        data = watch.channels("userbouquet.web.tv")
        self.assertNotIn("secret", json.dumps(data))
        self.assertNotIn("tv.example", json.dumps(data))
        self.assertEqual((data["items"][0]["name"], data["items"][0]["available"]), ("Arte", True))
        self.assertEqual(watch.epg(data["items"][0]["ref"])["name"], "Arte")

    def test_what_an_app_needs_to_show_and_open_it(self):
        self.box.channel(FR2, "FRANCE 2")
        self.box.favourites("userbouquet.mix.tv", "Mix", [FR2, entry("http://a.example/1", "A")])
        self.assertEqual(watch.bouquets()["bouquets"][0]["icon"], "satellite")
        fr2, web = watch.channels("userbouquet.mix.tv")["items"]
        self.assertEqual([fr2[k] for k in ("icon", "badge", "qualities", "kind")], ["satellite", "19.2\u00b0E", ["raw", "fhd", "hd", "sd", "low"], "ts"])
        self.assertEqual(fr2["stream"], "stream?ref=" + FR2.replace(":", "%3A"))
        self.assertEqual([web[k] for k in ("icon", "badge", "qualities", "kind")], ["web", "IPTV", [], None])
        self.assertEqual(web["stream"], "iptv/" + web["ref"][5:])
        self.assertIn(web["stream"][5:], iptv.entries())

    def test_the_guide_by_the_dvb_numbers_they_carry(self):
        self.box.favourites("userbouquet.web.tv", "Web", [entry("http://a.example/1", "A", "11D4:162:1:2"), entry("http://a.example/2", "B")])
        EPG.nownext = {("1:0:1:11D4:162:1:2:0:0:0:", 0): (1798000000, 60, "News")}
        items = watch.channels("userbouquet.web.tv")["items"]
        self.assertEqual([i.get("now", {}).get("title") for i in items], ["News", None])

    def test_logos_by_the_real_reference(self):
        r = entry("http://a.example/1", "A", "11D4:162:1:2")
        self.box.picon(r)
        self.box.favourites("userbouquet.web.tv", "Web", [r, entry("http://a.example/2", "B")])
        self.assertEqual([i["logo"] for i in watch.channels("userbouquet.web.tv")["items"]], ["picon/4097_0_1_11D4_162_1_2_0_0_0.png", None])

    def test_a_long_list_reads_the_lists_dates_once_or_so(self):
        self.box.favourites("userbouquet.web.tv", "Web", [entry("http://a.example/%d" % i, "C", "1:2:3:4") for i in range(300)])
        with mock.patch.object(core.Controller, "_bouquet_files", autospec=True, side_effect=core.Controller._bouquet_files) as looked:
            watch.channels("userbouquet.web.tv")
        self.assertLess(looked.call_count, 6)

    def test_the_id_stays_and_a_removed_entry_is_gone(self):
        name = self.add("/a")
        iptv._keys.clear()
        iptv._Index.seen, iptv._Index.ids = None, {}
        self.assertIn(name, iptv.entries())
        self.box.lists.clear()
        self.box._write()
        self.assertEqual(self.get(name).code, 404)


class Left(unittest.TestCase):
    def test_a_browser_that_left_while_the_line_was_slow(self):
        for gone in (False, True):
            request = mock.Mock(getHeader=lambda name: None)
            request.transport.transport.disconnecting = gone
            transfer = iptv.Transfer(request, "http://tv.example/1", iptv.Source("http://tv.example/1", ()))
            transfer.answer = mock.Mock()
            transfer._write(b"x")
            self.assertEqual((transfer.closed, transfer.answer.abort.called, request.write.called, request.transport.transport.abortConnection.called),
                             (gone, gone, not gone, gone))

    def test_the_same_page_asks_for_another(self):
        request = mock.Mock(getHeader=lambda name: None)
        transfer = iptv.Transfer(request, "http://tv.example/1", iptv.Source("http://tv.example/1", ()))
        transfer.answer = mock.Mock()
        for _ in range(2):  # once is enough
            transfer.replaced()
        self.assertEqual((transfer.closed, request.finish.call_count, transfer.answer.abort.call_count), (True, 1, 1))


class Numbers(Base):
    def test_on_from_list_to_list_with_the_missing_ones_but_not_the_titles(self):
        self.box.favourites("userbouquet.a.tv", "A", [ref(0x9999), FR2], markers=[(1, "Title")])
        self.box.favourites("userbouquet.b.tv", "B", [entry("pluto://x"), FR2, entry("http://a.example/")])
        def numbers(f):
            return [(i["name"], i["number"]) for i in watch.channels(f)["items"] if i["type"] == "channel" and i["available"]]
        self.assertEqual(numbers("userbouquet.a.tv"), [("FRANCE 2", 2)])
        self.assertEqual(numbers("userbouquet.b.tv"), [("FRANCE 2", 4), ("Web TV", 5)])
        self.assertEqual([b["numbers"] for b in watch.bouquets()["bouquets"]], [[2, 2], [4, 5]])  # of those that can be watched
        with mock.patch.object(core.config, "usage", types.SimpleNamespace(alternative_number_mode=types.SimpleNamespace(value=True)), create=True):
            self.assertEqual(numbers("userbouquet.b.tv"), [("FRANCE 2", 2), ("Web TV", 3)])
            self.assertEqual([b["numbers"] for b in watch.bouquets()["bouquets"]], [None, None])  # a number names one in each


class Proxy(Base):
    def test_a_stream_as_it_is(self):
        name = self.add("/tv#User-Agent=okhttp")
        r = self.get(name + ".ts")
        self.assertEqual((r.code, r.written, r.headers[b"Content-Type"]), (200, TS, b"video/mp2t"))
        self.assertEqual(Server.seen[0][1]["User-Agent"], "okhttp")
        self.assertEqual(Server.seen[0][1]["Host"], self.base[7:])

    def test_hls_through_a_redirect_with_no_address_left(self):
        r = self.get(self.add("/moved") + ".m3u8")
        text = r.written.decode()
        self.assertEqual(r.headers[b"Content-Type"], b"application/vnd.apple.mpegurl")
        for secret in ("127.0.0.1", "login", "http", "seg", "remark"):
            self.assertNotIn(secret, text)
        lines = text.splitlines()
        self.assertEqual(self.get(lines[4]).written, TS)
        self.assertEqual(Server.seen[-1][0], "/seg/1.ts?login=x")
        self.assertTrue(lines[2].endswith('.key"'))
        self.assertEqual(self.get(self.add("/moved")).written, r.written)  # the same names each time

    def test_what_an_entry_gives_follows_it_to_another_server(self):
        """Many providers redirect to the server that has the stream. (A Stalker portal's MAC doesn't: test_stalker.py.)"""
        source = iptv.Source(self.base + "/elsewhere", (("Cookie", "a=b"), ("Authorization", "Bearer x"), ("User-Agent", "okhttp")))
        with mock.patch.object(iptv, "_allowed", return_value=True):  # as if both were on the internet
            iptv.fetch(source.url, source).close()
        path, headers = Server.seen[-1]
        self.assertEqual((path, headers["Host"].partition(":")[0]), ("/tv", "localhost"))
        self.assertEqual([headers.get(k) for k in ("Cookie", "Authorization", "User-Agent")], ["a=b", "Bearer x", "okhttp"])

    def test_what_it_is(self):
        for path, kind in (("/live.m3u8", "hls"), ("/tv", "ts"), ("/radio.m3u", "file")):
            r = self.get(self.add(path), args={"kind": "1"})
            self.assertEqual(json.loads(r.written), {"kind": kind}, path)

    def test_the_playlist_is_not_fetched_twice_in_a_row(self):
        name = self.add("/live.m3u8")
        self.get(name, args={"kind": "1"})
        first = self.get(name + ".m3u8").written
        self.assertEqual(len(Server.seen), 1)
        self.assertEqual(self.get(name + ".m3u8").written, first)  # but a player asking again gets a new one
        self.assertEqual(len(Server.seen), 2)

    def test_a_piece_of_video_called_a_playlist(self):
        r = self.get(self.add("/odd.ts"))
        self.assertEqual((r.code, r.written, r.headers[b"Content-Type"]), (200, b"\x9c\x01\n\xffvideo\n" * 50, b"video/mp2t"))
        self.assertEqual(len(Server.seen), 1)

    def test_a_piece_of_a_file(self):
        r = self.get(self.add("/radio.mp3"), headers={b"Range": b"bytes=0-3"})
        self.assertEqual((r.code, r.written, r.headers[b"Content-Range"]), (206, b"ID3s", b"bytes 0-3/8"))

    def test_another_sites_page_never_comes_as_a_page(self):
        r = self.get(self.add("/page"))
        self.assertEqual((r.headers[b"Content-Type"], r.headers[b"X-Content-Type-Options"]), (b"application/octet-stream", b"nosniff"))

    def test_refused_by_the_server(self):
        r = self.get(self.add("/no"), args={"kind": "1"})
        self.assertEqual((r.code, json.loads(r.written)), (502, {"error": "The channel's server refused the stream (error 403)"}))

    def test_cut_short_closes_the_connection(self):
        closed = []
        with mock.patch.object(Request, "transport", types.SimpleNamespace(loseConnection=lambda: closed.append(1)), create=True):
            self.get(self.add("/short"))
        self.assertEqual(closed, [1])

    def test_the_browser_leaving_ends_the_thread(self):
        request = Request(postpath=(self.add("/tv"),))
        request.registerProducer = lambda producer, streaming: producer.pauseProducing()  # a browser that doesn't read
        web.Iptv().render_GET(request)
        time.sleep(0.2)
        self.assertEqual(len(iptv.Transfer.running), 1)
        request.gone()
        end = time.time() + 5
        while iptv.Transfer.running and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(iptv.Transfer.running)

    def test_unknown_names(self):
        self.add("/tv")
        for name in ("", "nope", "s" + "0" * 32 + ".ts", "http://a.example/"):
            self.assertEqual(self.get(name).code, 404, name)


class Pluto(Base):
    """pluto:// and other codes: a plugin gives their address, as it does to Enigma2."""
    CODE = "pluto://5e46ae80?ip=1.2.3.4"

    def plugin(self, *answers):
        self.asked = []
        class Plugin(object):
            def __init__(self, answer):
                self.answer, self.name = answer, "Any"

            def __call__(plugin, service):
                self.asked.append(service)
                if isinstance(plugin.answer, Exception):
                    raise plugin.answer
                return plugin.answer
        found = [Plugin(a) for a in answers]
        descriptor = types.SimpleNamespace(WHERE_PLAYSERVICE=99)
        component = types.SimpleNamespace(plugins=types.SimpleNamespace(getPlugins=lambda where: found if where == 99 else []))
        for patch in (mock.patch.dict("sys.modules", {"Components.PluginComponent": component}),
                      mock.patch.object(sys.modules["Plugins.Plugin"], "PluginDescriptor", descriptor),
                      mock.patch.object(iptv, "_allowed", return_value=True)):  # the test's server is on this machine
            patch.start()
            self.addCleanup(patch.stop)

    def test_played_through_the_plugin_with_a_new_address_each_time(self):
        self.box.favourites("userbouquet.web.tv", "Web", [entry(self.CODE)])
        self.assertEqual(watch.bouquets()["bouquets"], [])  # no plugin: not shown
        self.plugin((self.base + "/live.m3u8?login=token", None))
        name = watch.channels("userbouquet.web.tv")["items"][0]["ref"][5:]
        self.assertEqual(json.loads(self.get(name, args={"kind": "1"}).written), {"kind": "hls"})
        text = self.get(name + ".m3u8").written.decode()
        self.assertEqual(self.asked, [entry(self.CODE).rsplit(":", 1)[0]])  # once for both
        self.assertNotIn("token", text)
        self.get(name + ".m3u8")
        self.assertEqual(len(self.asked), 2)

    def test_its_pieces_do_not_ask_the_plugin(self):
        self.plugin((self.base + "/live.m3u8", None))
        self.box.favourites("userbouquet.web.tv", "Web", [entry(self.CODE)])
        source = iptv.parse(entry(self.CODE))
        self.assertEqual(iptv.target("s" + iptv.token("http://cdn.example/1.ts", source))[0], "http://cdn.example/1.ts")
        self.assertEqual(self.asked, [])

    def test_a_plugins_address_cannot_lead_home(self):
        self.assertFalse(iptv._allowed("127.0.0.1", "http://127.0.0.1/x", iptv.Source(self.CODE, (), "x")))

    def test_a_failure(self):
        self.box.favourites("userbouquet.web.tv", "Web", [entry(self.CODE)])
        self.plugin((None, "no token"))
        r = self.get(iptv.id_of(entry(self.CODE)), args={"kind": "1"})
        self.assertEqual((r.code, json.loads(r.written)), (502, {"error": "The channel's server can't be reached"}))

    def test_the_plugins_are_asked_in_turn_whatever_the_code(self):
        self.plugin((None, None), RuntimeError("broken"), (None, "not mine"), ("file:///etc/shadow", None), ("http://a.example/", None), ("http://b.example/", None))
        self.assertEqual(iptv.resolve(iptv.parse(entry("other://x"))), "http://a.example/")
        self.assertEqual(len(self.asked), 5)

    def test_what_a_player_understands_is_never_asked(self):
        self.plugin(("http://a.example/", None))
        self.assertEqual(iptv.resolve(iptv.parse(entry("https://tv.example/1"))), "https://tv.example/1")
        for url in ("rtmp://tv.example/1", "udp://239.0.0.1:1234", "file://x/etc/shadow"):
            self.assertIsNone(iptv.parse(entry(url)), url)
        self.assertEqual(self.asked, [])


class HomeNetwork(unittest.TestCase):
    def allowed(self, ip, url, source):
        return iptv._allowed(ip, url, iptv.Source(source, ()))

    def test_only_the_device_and_port_the_entry_names(self):
        web_tv, home = "https://tv.example/x", "http://192.168.1.5:8088/x"
        self.assertTrue(self.allowed("93.184.216.34", "http://cdn.example/1.ts", web_tv))
        for ip in ("127.0.0.1", "192.168.1.1", "10.6.0.1", "169.254.1.1", "0.0.0.0", "::1", "fe80::1%eth0", "::ffff:192.168.1.1"):
            self.assertFalse(self.allowed(ip, "http://cdn.example/1.ts", web_tv), ip)
            self.assertFalse(self.allowed(ip, "https://tv.example/2.ts", web_tv), ip)  # its own name, made to lead home
        self.assertTrue(self.allowed("192.168.1.5", "http://192.168.1.5:8088/2.ts", home))
        self.assertFalse(self.allowed("192.168.1.5", "http://192.168.1.5:80/", home))
        self.assertFalse(self.allowed("192.168.1.1", "http://192.168.1.1:8088/", home))


class Access(Base):
    def test_iptv_needs_the_login_like_the_page(self):
        with mock.patch("BoxDeck.auth.refusal", return_value="login"):
            self.assertIsNotNone(web.guard(b"iptv", Request(postpath=("x",)), "/"))


class Apps(Base):
    def setUp(self):
        super().setUp()
        self.add("/live.m3u8?login=x")
        xtream.save_profile({"username": "salon", "password": "pw1", "bouquets": ["userbouquet.web.tv"], "qualities": ["raw"]})

    def test_the_apps_link_leads_to_the_playlist_then_its_pieces(self):
        profile = xtream.authenticate("salon", "pw1")
        stream = xtream.streams(profile, "http://box")[0]
        self.assertEqual(stream["name"], "Web TV")
        self.assertNotIn("login", xtream.m3u(profile, "http://box"))
        r = self.get(("salon", "pw1", "%d.ts" % stream["stream_id"]), web.Live())
        self.assertEqual((r.code, r.headers[b"Location"]), (302, b"/live/salon/pw1/%d.m3u8" % stream["stream_id"]))
        r = self.get(("salon", "pw1", "%d.m3u8" % stream["stream_id"]), web.Live())
        piece = r.written.decode().splitlines()[4]
        self.assertEqual(self.get(("salon", "pw1", piece), web.Live()).written, TS)
        self.assertEqual(self.get(("salon", "wrong", piece), web.Live()).code, 401)


if __name__ == "__main__":
    unittest.main()
