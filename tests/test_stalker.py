"""stalker.py: a Stalker portal as an IPTV source; against tools/stalker_portal.py, the made-up portal."""
import http.server
import json
import os
import re
import socket
import stat
import sys
import threading
import time
import types
import unittest
from unittest import mock

import test_sources
from boxstubs import EPG, ROOT, Request
from BoxDeck import guide, iptv, sources, stalker, watch, web

sys.path.insert(0, os.path.join(ROOT, "tools"))
import stalker_portal  # noqa: E402

MAC = "00:1A:79:00:00:01"
WORK, ODD, FAIL, LOCKED = "Channels that work", "Odd addresses", "Channels that fail", "Locked"


class Base(test_sources.Base):
    def setUp(self):
        super().setUp()
        stalker._portals.clear()
        iptv._links.clear()
        iptv._just_seen.clear()
        patch = mock.patch.object(stalker, "LIMIT_PAUSE", 0.05)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(guide, "Later", lambda seconds, fn: self.main.append((fn, ())))  # the guide goes in a few channels at a time
        patch.start()
        self.addCleanup(patch.stop)
        self.start()

    def start(self, **how):
        self.portal = stalker_portal.Portal(("127.0.0.1", 0), quiet=True, **how)
        t = threading.Thread(target=self.portal.serve_forever, args=(0.02,))
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.portal.server_close)
        self.addCleanup(self.portal.shutdown)
        self.url = "http://127.0.0.1:%d%sc/" % (self.portal.server_port, self.portal.base)

    def given(self, **more):
        return dict({"kind": "stalker", "url": self.url, "mac": MAC}, **more)

    def add(self, *groups, **how):
        answer = super().add(*groups, **self.given(**how))
        self.wait(lambda: sources._guiding)
        return answer

    def asked(self, action):
        return [s for s in self.portal.seen if s["action"] == action]

    def entry(self, name):
        """The id of a channel of the lists, by its name."""
        return next(i for i, (_, n) in iptv.entries().items() if n == name)

    def play(self, name, kind=False, most=1):
        """As the Watch page opens it: (code, how it starts)."""
        request = Request(postpath=(self.entry(name),), args={"kind": "1"} if kind else {})
        self.assertEqual(web.Iptv().render_GET(request), 1)
        transfer = next((t for t in iptv.Transfer.running if t.request is request), None)
        self.wait(lambda: not request.finished and len(request.written) < most)
        if transfer:
            transfer.stopProducing()
        self.wait(lambda: iptv.Transfer.running)
        self.main.clear()
        return request.code, request.written

    def redirect(self, path, client="127.0.0.1"):
        """As the TV's player opens it: (code, where it is sent)."""
        request = Request(postpath=path.split("/"), client=client)
        out = web.Stalker().render_GET(request)
        if out != 1:
            return request.code, out.decode()
        self.wait(lambda: not request.finished)
        return request.code, (request.headers.get(b"Location") or request.written).decode()


class Reading(Base):
    def groups(self, **more):
        return self.read(**self.given(**more))[1]

    def test_the_categories(self):
        d = self.groups()
        self.assertEqual([(g["name"], g["channels"]) for g in d["groups"]], [(WORK, 7), (ODD, 6), (FAIL, 9), (LOCKED, 1), ("", 1)])
        self.assertEqual((d["error"], d["guide"], d["name"]), (None, True, "127.0.0.1"))

    def test_whatever_the_answers_look_like(self):
        want = self.groups()["groups"]
        for faults in (["numbers"], ["map"], ["warning"], ["bom"], ["paged"], ["numbers", "map", "warning", "paged"], ["mag-only"]):
            stalker._portals.clear()
            self.portal.faults = set(faults)
            self.assertEqual(self.groups()["groups"], want, faults)

    def test_what_goes_wrong_is_said(self):
        for fault, error in (("forbidden", stalker.MAC_REFUSED), ("blocked", stalker.MAC_REFUSED), ("refused", stalker.MAC_REFUSED),
                             ("no-token", stalker.NO_PORTAL), ("not-json", stalker.NO_PORTAL), ("cut", sources.UNREACHABLE)):
            stalker._portals.clear()
            self.portal.faults = {fault}
            self.assertEqual(self.groups()["error"], error, fault)
        self.assertEqual(self.groups(url=self.base + "/c/")["error"], stalker.NO_PORTAL)  # another kind of server
        self.assertEqual(self.groups(url="http://127.0.0.1:1/c/")["error"], sources.UNREACHABLE)

    def test_wherever_it_answers(self):
        root = "http://127.0.0.1:%d" % self.portal.server_port
        for url in (root, root + "/c/", root + "/stalker_portal/c", root + "/stalker_portal/c/index.html", root + "/stalker_portal/server/load.php"):
            self.assertIsNone(self.groups(url=url)["error"], url)
        self.start(layout="portal")
        root = "http://127.0.0.1:%d" % self.portal.server_port
        for url in (root, root + "/c/", root + "/c/index.html", root + "/portal.php"):
            self.assertIsNone(self.groups(url=url)["error"], url)

    def test_the_mac_does_not_follow_a_redirect_to_another_server(self):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.headers["Host"].partition(":")[0], self.headers["Cookie"], self.headers["Authorization"], self.headers["User-Agent"]))
                hop = self.path.partition("?")[0]
                to = {"/other": "http://localhost:%d/end", "/same": "http://127.0.0.1:%d/end"}.get(hop)
                self.send_response(302 if to else 200)
                if to:
                    self.send_header("Location", to % self.server.server_port)
                self.send_header("Content-Length", "0" if to else "2")
                self.end_headers()
                self.wfile.write(b"" if to else b"{}")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=server.serve_forever, args=(0.02,))
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        root = "http://127.0.0.1:%d" % server.server_port
        p = stalker.Portal(root + "/c/", MAC)
        with mock.patch.object(iptv, "_allowed", return_value=True):  # as if both were on the internet
            p._get(root + "/same", "secret", {"type": "itv"})
            self.assertEqual([s[0] for s in seen], ["127.0.0.1"] * 2)
            self.assertIn(MAC, seen[1][1])
            self.assertEqual(seen[1][1:], seen[0][1:])
            seen.clear()
            with self.assertRaises(iptv.Moved) as caught:
                p._get(root + "/other", "secret", {"type": "itv"})
            self.assertEqual(caught.exception.to, "http://localhost:%d" % server.server_port)
            self.assertEqual([s[0] for s in seen], ["127.0.0.1"])  # the other one isn't asked anything

    def test_a_portal_that_moved_says_where(self):
        look_up = socket.getaddrinfo  # "localhost" by IPv4 at once: Windows loses two seconds on each request otherwise
        patch = mock.patch.object(socket, "getaddrinfo", lambda host, port, family=0, *more: look_up(host, port, socket.AF_INET, *more))
        patch.start()
        self.addCleanup(patch.stop)
        self.add(WORK)
        sid, new = sources.load()[0]["id"], self.portal
        old, there = self.url, "http://localhost:%d" % new.server_port
        self.start(moved=there)
        said = "This portal has moved to %s: give that address instead" % there
        new.seen.clear()
        self.assertEqual(self.groups()["error"], said)
        self.assertEqual(new.seen, [])  # the MAC only goes there once the user says so
        self.assertIsNone(self.groups(url=there)["error"])
        new.seen.clear()
        new.moved = "http://localhost:%d" % self.portal.server_port  # the source kept, whose portal moves
        self.assertIn("has moved", self.refresh()["error"])
        self.assertEqual(self.redirect(sid + "/1002"), (502, stalker.NO_LINK))  # who watches can't do anything about it
        self.assertEqual(old, sources.load()[0]["url"])

    def test_moved_only_if_no_address_of_the_server_is_a_portal(self):
        """Some servers send what they don't know to another site."""
        real = iptv.fetch

        def fetch(url, source, *more):
            if "/portal.php" in url:
                raise iptv.Moved("http://ads.example")
            return real(url, source, *more)
        with mock.patch.object(iptv, "fetch", fetch):
            self.assertIsNone(self.groups(url="http://127.0.0.1:%d/" % self.portal.server_port)["error"])
        for to in ("http://a b/", "http://x/<b>"):  # nothing odd in the message
            with mock.patch.object(iptv, "fetch", side_effect=iptv.Moved(to)):
                stalker._portals.clear()
                self.assertEqual(self.groups()["error"], sources.UNREACHABLE)

    def test_the_login_some_ask_for(self):
        self.start(login="me:secret")
        self.assertEqual(self.groups()["error"], stalker.LOGIN_NEEDED)
        self.assertEqual(self.groups(username="me", password="no")["error"], stalker.LOGIN_REFUSED)
        self.assertIsNone(self.groups(username="me", password="secret")["error"])

    def test_only_a_known_mac(self):
        self.start(macs=[MAC])
        self.assertEqual(self.groups(mac="00:1A:79:00:00:02")["error"], stalker.MAC_REFUSED)
        self.assertIsNone(self.groups(mac="001a79-000001")["error"])  # however it is typed
        for mac in ("", "00:1A:79", "00:1A:79:00:00:0G"):
            self.api("POST", "sources/read", **self.given(mac=mac))
            self.assertEqual(self.code, 400, mac)

    def test_a_token_that_expired(self):
        for fault in ((), ("expired-403",), ("expired-false",)):
            self.portal.faults = set(fault)
            self.assertIsNone(self.groups()["error"])
            self.portal.expire()
            before = len(self.asked("handshake"))
            self.assertIsNone(self.groups()["error"], fault)
            self.assertEqual(len(self.asked("handshake")), before + 1)


class Known(Base):
    """The portals of the EStalker plugin's file."""
    def file(self, text, folder="estalker"):
        os.makedirs(os.path.join(self.box.dir, folder), exist_ok=True)
        with open(os.path.join(self.box.dir, folder, "e-portals.txt"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_none(self):
        self.assertEqual(self.api("GET", "sources")["portals"], [])
        self.file("")
        self.assertEqual(self.api("GET", "sources")["portals"], [])

    def test_what_is_read(self):
        self.file("\ufeff00:1A:79:00:00:09\nhttp://one.example:8080/c/\n00:1a:79:00:00:01 # Living room\n00:1A:79:00:00:01\n#00:1A:79:00:00:02\n"
                  "00:1A:79:00:00\n\n# http://off.example/c/\n00:1A:79:00:00:03\n\nhttp://[bad/c/\n00:1A:79:00:00:04\n"
                  "http://none.example/c/\nhttps://two.example/c/\n00:1A:79:00:00:05\n00:1A:79:00:00:06\n")
        self.assertEqual(stalker._known(), {"http://one.example:8080/c/": [MAC], "https://two.example/c/": ["00:1A:79:00:00:05", "00:1A:79:00:00:06"]})
        answer = self.api("GET", "sources")
        self.assertEqual([(p["server"], p["macs"]) for p in answer["portals"]], [("one.example", 1), ("two.example", 2)])
        self.assertNotIn("1A:79", json.dumps(answer))
        self.assertNotIn("/c/", json.dumps(answer))

    def test_a_folder_of_its_own(self):
        self.file("http://one.example/c/\n%s\n" % MAC, "elsewhere")
        with open(os.path.join(self.box.dir, "settings"), "a", encoding="utf-8") as f:
            f.write("\nconfig.plugins.EStalker.location=%s\n" % os.path.join(self.box.dir, "elsewhere"))
        self.assertEqual(len(stalker.known()), 1)

    def test_import(self):
        self.start(macs=[MAC])
        text = "%s\n00:1A:79:00:00:02\n%s\n" % (self.url, MAC)
        self.file(text)
        which = self.api("GET", "sources")["portals"][0]["id"]
        self.assertEqual(self.read(**{"from": {"portal": which, "mac": 0}})[1]["error"], stalker.MAC_REFUSED)
        # An address sent along counts for nothing: the MAC address only goes to its own portal
        token, d = self.read(**{"from": {"portal": which, "mac": 1}, "url": self.base + "/c/"})
        self.assertIsNone(d["error"])
        answer = self.api("POST", "sources", token=token, name="Mine", groups=[WORK])
        self.wait(lambda: sources._guiding)
        self.assertEqual((answer["sources"][0]["kind"], answer["sources"][0]["channels"]), ("stalker", 7))
        self.assertNotIn(MAC, json.dumps([d, answer]))
        self.assertEqual(sources.load()[0]["mac"], MAC)
        self.assertIsNone(self.refresh()["error"])
        with open(os.path.join(self.box.dir, "estalker", "e-portals.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_one_that_is_gone(self):
        self.file("http://one.example/c/\n%s\n" % MAC)
        which = stalker.known()[0]["id"]
        for wrong in ({"portal": which, "mac": 1}, {"portal": which, "mac": -1}, {"portal": which, "mac": "0"}, {"portal": "x", "mac": 0}, {}):
            self.api("POST", "sources/read", **{"from": wrong})
            self.assertEqual(self.code, 400, wrong)


class Lists(Base):
    def test_no_link_in_them_and_no_mac_given_back(self):
        answer = self.add(WORK, ODD, name="Mine")
        self.assertEqual(self.code, 200, answer)
        lists = "".join(self.text(f) for f in self.ours())
        sid = sources.load()[0]["id"]
        self.assertIn("http%%3a//127.0.0.1%%3a8099/stalker/%s/1002#" % sid, lists)
        self.assertIn("udp%3a//@239.255.0.1%3a1234", lists)  # the player's own business
        self.assertNotIn(":" + str(self.portal.server_port), lists.replace("%3a", ":"))
        for secret in (MAC, MAC.replace(":", "%3a"), ":%d" % self.portal.server_port):  # with its colon: a time can hold the same digits
            self.assertNotIn(secret, lists)
            self.assertNotIn(secret, json.dumps([answer, self.api("GET", "sources"), watch.bouquets()]))
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(os.stat(stalker.path(sid)).st_mode), 0o600)

    def test_the_mac_kept_never_goes_to_another_server(self):
        self.add(WORK)
        sid = sources.load()[0]["id"]
        self.api("POST", "sources/read", id=sid, url="http://127.0.0.1:1/c/")
        self.assertEqual(self.code, 400)
        token, d = self.read(id=sid)
        self.assertEqual((d["chosen"], d["error"]), ([WORK], None))
        self.api("POST", "sources", token=token, name="Mine", groups=[ODD])
        self.assertEqual({row[0] for row in stalker.kept(sid).values()}, {ODD})
        self.wait(lambda: sources._guiding)

    def test_a_category_that_is_gone_keeps_its_channels(self):
        self.add(WORK, ODD)
        sid = sources.load()[0]["id"]
        with mock.patch.object(stalker_portal, "GENRES", [g for g in stalker_portal.GENRES if g[1] != ODD]):
            self.assertEqual(self.refresh()["missing"], [ODD])
        self.assertEqual({row[0] for row in stalker.kept(sid).values()}, {WORK, ODD})

    def test_deleted_with_all_it_had(self):
        self.add(WORK)
        sid = sources.load()[0]["id"]
        self.api("POST", "sources/delete", id=sid)
        self.assertFalse(os.path.exists(stalker.path(sid)))
        self.assertEqual((self.ours(), self.redirect(sid + "/1002")[0]), ([], 502))


class Playing(Base):
    def setUp(self):
        super().setUp()
        self.add(WORK, ODD, FAIL)
        self.sid = sources.load()[0]["id"]
        self.portal.seen.clear()

    def test_on_the_watch_page(self):
        for c in stalker_portal.CHANNELS:
            if c.genre in "12" and c.number not in (21, 36):
                code, data = self.play(c.name)
                self.assertEqual((code, data[:1]), (200, b"\x47"), c.name)
        self.assertEqual(len(self.asked("handshake")), 0)  # the token it had
        self.assertEqual(json.loads(self.play("Temporary link", kind=True)[1]), {"kind": "ts"})

    def test_hls_with_one_link_as_long_as_it_is_read(self):
        self.assertEqual(json.loads(self.play("HLS", kind=True)[1]), {"kind": "hls"})
        for _ in range(3):
            code, data = self.play("HLS")
            self.assertTrue(data.startswith(b"#EXTM3U"))
        self.assertNotIn(b"play_token", data)
        self.assertEqual(len(self.asked("create_link")), 1)
        self.portal.links.clear()  # it expires all the same
        self.assertTrue(self.play("HLS")[1].startswith(b"#EXTM3U"))
        self.assertEqual(len(self.asked("create_link")), 2)
        piece = re.search(rb"^s\w+\.ts$", data, re.M).group().decode()
        request = Request(postpath=(piece,))
        web.Iptv().render_GET(request)
        self.wait(lambda: iptv.Transfer.running or not request.finished)
        self.assertEqual(request.written[:1], b"\x47")

    def test_on_the_tv(self):
        code, to = self.redirect(self.sid + "/1002")
        self.assertEqual(code, 302)
        self.assertRegex(to, r"^http://127\.0\.0\.1:%d/play/1002\.ts\?play_token=" % self.portal.server_port)
        self.assertNotEqual(self.redirect(self.sid + "/1002")[1], to)  # a new one each time
        self.assertEqual(len(self.asked("create_link")), 2)
        self.portal.expire()
        self.assertEqual(self.redirect(self.sid + "/1002")[0], 302)

    def test_a_fixed_address_is_not_asked_for(self):
        for cmd, temporary, want in (("ffmpeg http://t.example/1.ts", False, "http://t.example/1.ts"), ("ffmpeg http://t.example/1.ts", True, ""),
                                     ("ffmpeg http://localhost/ch/1_", False, ""), ("ffmpeg http://127.0.0.1/1", False, ""), ("ffmpeg", False, "")):
            self.assertEqual(stalker.direct(stalker.Entry("1", cmd, temporary)), want)
        self.assertEqual(stalker.link({}, stalker.Entry("1", "auto http://t.example/1.ts", False)), "http://t.example/1.ts")

    def test_for_the_receiver_alone(self):
        for client in ("192.168.52.10", "8.8.8.8", ""):
            self.assertEqual(self.redirect(self.sid + "/1002", client)[0], 403)
        for path in ("", "x", self.sid, self.sid + "/9", "00000000/1002", self.sid + "/../1002", "../boxdeck-sources/1"):
            self.assertEqual(self.redirect(path)[0], 502, path)
        self.assertEqual(self.portal.seen, [])

    def test_no_link(self):
        for name, why in (("nothing_to_play", stalker.NO_LINK), ("limit", stalker.TOO_MANY), ("access_denied", stalker.NO_LINK), ("link_fault", stalker.NO_LINK),
                          ("No answer (false)", stalker.NO_LINK), ("No address, no error", stalker.NO_LINK)):
            self.assertEqual(self.play(name), (502, why.encode()), name)
        self.assertIn(b"403", self.play("A link that is refused (403)")[1])

    def test_the_stream_just_left_still_counts(self):
        self.portal.answer("create_link", {"js": {"cmd": "", "error": "limit"}})
        self.assertEqual(self.redirect(self.sid + "/1002")[0], 302)

    def test_what_a_portal_can_make_of_an_address(self):
        base, cmd = "https://p.example:8443/c/", "ffmpeg http://localhost/ch/7_"
        for given, want in (("ffmpeg http://t.example/1?a=b", "http://t.example/1?a=b"), ("  auto   http://t.example/1  ", "http://t.example/1"),
                            ("http://localhost:80/x/1.ts", "https://p.example:8443/x/1.ts"), ("ffmpeg http:///x/1.ts", "https://p.example:8443/x/1.ts"),
                            ("ffmpeg /x/1.ts", "https://p.example:8443/x/1.ts"), ("ffmpeg http://t.example/l?stream=&e=ts", "http://t.example/l?stream=7&e=ts"),
                            ("", ""), ("ffmpeg", ""), ("file:///etc/shadow", ""), ("rtmp://t.example/1", ""), ("http://[bad/", "")):
            self.assertEqual(stalker.address(given, base, cmd), want, given)


class StillHere(Base):
    def setUp(self):
        super().setUp()
        self.add(WORK, name="A")
        self.sid = sources.load()[0]["id"]
        self.on = None
        nav = mock.Mock()
        nav.getCurrentlyPlayingServiceOrGroup.side_effect = lambda: self.on
        patch = mock.patch.object(stalker.controller(), "session", types.SimpleNamespace(nav=nav))
        patch.start()
        self.addCleanup(patch.stop)
        self.portal.seen.clear()

    def tick(self):
        """One look at what plays; how many times the portal was told so far."""
        with mock.patch.object(stalker, "Later") as later:
            stalker._tick()
        later.assert_called_once_with(stalker.TICK, stalker._tick)  # whatever happens
        self.wait(lambda: any(t.name == "boxdeck-stalker" for t in threading.enumerate()))
        return len(self.asked("get_events"))

    def tv(self, name):
        ref = next(r for r, n in iptv.entries().values() if n == name)
        self.on = types.SimpleNamespace(toString=lambda: ref)

    def later(self, seconds):
        for p in stalker._portals.values():
            p.told -= seconds

    def test_only_while_a_channel_plays_on_the_tv(self):
        self.assertEqual(self.tick(), 0)
        self.on = types.SimpleNamespace(toString=lambda: test_sources.FR2)
        self.assertEqual(self.tick(), 0)
        self.tv("Temporary link")
        self.assertEqual([self.tick(), self.tick()], [1, 1])  # not at each look
        self.later(90)
        self.assertEqual(self.tick(), 2)
        self.assertEqual({k: v for k, v in self.asked("get_events")[0]["query"].items() if k != "JsHttpRequest"},
                         {"type": "watchdog", "action": "get_events", "init": "0", "cur_play_type": "1", "event_active_id": "0"})
        self.on = None  # standby
        self.later(90)
        self.assertEqual(self.tick(), 2)

    def test_through_boxdeck_too(self):
        source = stalker.source_of("stalker:%s/1002" % self.sid)
        transfer = mock.Mock(source=source)
        with mock.patch.object(iptv.Transfer, "running", {transfer}):
            self.assertEqual(stalker.playing(), {self.sid + "/1002"})
            self.assertEqual(self.tick(), 1)
        self.assertEqual(stalker.playing(), set())
        self.play("HLS")  # nothing is open between two readings of its playlist
        self.assertEqual(stalker.playing(), {self.sid + "/1021"})
        for source, (when, link) in list(iptv._links.items()):
            iptv._links[source] = (when - iptv.LINK_KEEP - 1, link)
        self.assertEqual(stalker.playing(), set())

    def test_as_often_as_the_portal_says(self):
        for watchdog, every in ((0, 90), (100, 50), (10, stalker.EVERY_LEAST), (9999, stalker.EVERY_MOST)):
            self.portal.watchdog = watchdog
            p = stalker.Portal(self.url, MAC)
            p.ask("itv", "get_genres")
            self.assertEqual(p.every, every)

    def test_a_portal_that_does_not_answer_that(self):
        """Nobody logs in again for it, and what plays goes on."""
        self.tv("Temporary link")
        for body in ({"js": False}, {"js": None}, {"js": []}, "oops"):
            self.portal.answer("get_events", body)
            self.later(90)
            self.tick()
        self.assertEqual((len(self.asked("get_events")), self.asked("handshake")), (4, []))

    def test_a_token_that_expired_meanwhile(self):
        self.tv("Temporary link")
        self.portal.expire()
        self.assertEqual(self.tick(), 2)  # refused, then taken
        self.assertEqual(len(self.asked("handshake")), 1)
        self.portal.faults = {"refused"}
        self.later(90)
        self.tick()
        self.assertLessEqual(len(self.asked("handshake")), 2)  # no endless tries

    def test_two_sources_of_the_same_portal_are_one_box(self):
        self.add(ODD, name="B")
        other = next(s["id"] for s in sources.load() if s["id"] != self.sid)
        self.portal.seen.clear()
        with mock.patch.object(stalker, "playing", return_value={self.sid + "/1002", other + "/1031", "00000000/1"}):
            self.assertEqual(self.tick(), 1)


class Guide(Base):
    def titles(self):
        self.wait(lambda: sources._guiding)
        return {title.partition(",")[0] for _, _, _, title, _, _ in EPG.events}

    def test_from_the_portal(self):
        self.add(WORK)
        self.assertEqual(self.titles(), {c.name for c in stalker_portal.CHANNELS if c.genre == "1" and c.number != stalker_portal.NO_PROGRAMMES})
        self.assertEqual(sources.summary()["sources"][0]["guide"], {"channels": 6, "error": None})
        begin = [e[1] for e in EPG.events]
        self.assertLessEqual(min(begin), time.time())
        self.assertGreater(max(begin), time.time() + 86400)  # until it is read again, and more
        EPG.nownext = {(r, 0): (b, d, t) for r, b, d, t, _, _ in EPG.events if b <= time.time() < b + d}
        items = watch.channels(self.ours()[0])["items"]
        self.assertTrue(items[0]["now"]["title"].startswith("Direct address, "))

    def test_channel_by_channel(self):
        self.portal.faults = {"short-epg", "map"}
        self.add(WORK)
        self.assertEqual(len(self.titles()), 6)

    def test_none(self):
        self.portal.faults = {"no-epg"}
        self.add(WORK)
        self.assertEqual(sources.summary()["sources"][0]["guide"], {"channels": 0, "error": None})

    def test_another_one_instead(self):
        test_sources.Server.xmltv = "<tv><programme start='%s' stop='%s' channel='test2'><title>Else</title></programme></tv>" % (
            test_sources.when(time.time() - 60), test_sources.when(time.time() + 600))
        self.add(WORK, guide_url=self.base + "/guide.xml")
        self.assertEqual(self.titles(), {"Else"})
        self.assertEqual(self.asked("get_epg_info"), [])

    def test_the_numbers_do_not_change(self):
        """Else the guide, and the channels' ids in the profiles and the app, would be lost."""
        self.assertEqual(guide.numbers(stalker.own_address("0123abcd", "1002")), "F5E1:CF74:FF58")


if __name__ == "__main__":
    unittest.main()
