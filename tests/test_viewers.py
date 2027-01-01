"""viewers.py: users who only watch, with an IPTV profile's name and password."""
import json
import os
import unittest
from unittest import mock

from boxstubs import ROOT_PASSWORD, FakeBox, Request, ref
from BoxDeck import auth, viewers, watchlog, web, xtream

FR2, TF1 = ref(0x245A), ref(0x2460)
OUTSIDE = {"client": "203.0.113.7", "secure": True, "port": 8443, "host": b"tv.example.org"}


class Viewers(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        p = mock.patch.object(viewers, "SESSIONS", os.path.join(self.box.dir, "viewers.json"))
        p.start()
        self.addCleanup(p.stop)
        self.box.channel(FR2, "FRANCE 2")
        self.box.channel(TF1, "TF1")
        self.box.favourites("userbouquet.kids.tv", "Kids", [FR2])
        self.box.favourites("userbouquet.all.tv", "All", [FR2, TF1])
        self.save()

    def save(self, original=None, password="secret-1", **more):
        xtream.save_profile(dict({"original": original, "username": "kids", "password": password,
                                  "bouquets": ["userbouquet.kids.tv"], "qualities": ["hd"]}, **more))

    def ask(self, method, path, body=None, args=None, cookies=None, **where):
        """(code, answer, request), through the guard as from the network."""
        first, *rest = path.split("/")
        req = Request(method, args=args, body=json.dumps(body or {}).encode(), postpath=rest, cookies=cookies, **(where or OUTSIDE))
        refused = web.guard(first.encode(), req, "/")
        out = (refused or web.Api()).render(req) if refused or first == "api" else b"{}"
        return req.code, json.loads(out) if out[:1] == b"{" else out, req

    def login(self, name="kids", password="secret-1", **where):
        return self.ask("POST", "api/login", {"username": name, "password": password}, **where)

    def cookies(self):
        return self.login()[2].cookies_in

    def test_shown_their_lists_and_qualities(self):
        me = self.cookies()
        self.assertEqual(self.ask("GET", "api/session", cookies=me)[1], {
            "logged_in": True, "login_needed": True, "user": "kids",
            "id": web.server_id(), "api_version": 2, "api_version_min": 2, "capabilities": ["epg", "iptv", "logos", "transcoding", "users"]})  # the log is root's
        self.assertEqual([b["name"] for b in self.ask("GET", "api/watch/lists", cookies=me)[1]["lists"]], ["Kids"])
        self.assertEqual(self.ask("GET", "api/watch/channels", args={"list": "userbouquet.kids.tv"}, cookies=me)[1]["items"][0]["name"], "FRANCE 2")
        self.assertEqual(self.ask("GET", "api/watch/channels", args={"list": "userbouquet.kids.tv"}, cookies=me)[1]["items"][0]["qualities"], ["hd"])
        self.assertEqual(self.ask("GET", "api/watch/channels", args={"list": "userbouquet.all.tv"}, cookies=me)[0], 400)
        got = self.ask("GET", "api/watch/qualities", cookies=me)[1]
        self.assertEqual(([q["id"] for q in got["qualities"]], got["original"]), (["hd"], False))
        for path in ("stream", "iptv/abc.m3u8"):
            self.assertEqual(self.ask("GET", path, cookies=me)[0], 200, path)

    def test_everything_without_a_user(self):
        self.assertEqual(self.ask("GET", "api/watch/lists", client="192.168.52.10")[1]["lists"], [
            {"id": "userbouquet.kids.tv", "name": "Kids", "channels": 1, "icon": "satellite", "numbers": [1, 1]},
            {"id": "userbouquet.all.tv", "name": "All", "channels": 2, "icon": "satellite", "numbers": [2, 3]}])

    def test_nothing_else_wherever_they_are(self):
        me = self.cookies()
        for where in (OUTSIDE, {"client": "192.168.52.10"}):  # at home, where no password is asked
            for method, path in (("GET", "api/security"), ("GET", "api/bouquets"), ("GET", "api/profiles"), ("GET", "api/status"), ("GET", "api/watch/log"), ("GET", "api/settings"), ("POST", "api/settings"), ("GET", "api/lists"), ("GET", "api/watch"), ("GET", "api/x/lists"), ("GET", "api/images"),
                                 ("GET", "api/watch/channels/x"), ("POST", "api/watch/channels"), ("POST", "api/restart"), ("POST", "api/remote"), ("POST", "api/apply"),
                                 ("POST", "api/logout/all"), ("POST", "api/security/password"), ("POST", "upload"), ("GET", "screen"), ("GET", "remote"),
                                 ("GET", ""), ("GET", "index.html")):
                self.assertIn(self.ask(method, path, cookies=me, **where)[0], (401, 303, 403), (path, where))

    def test_never_taken_for_roots(self):
        auth.save_settings(outside="all")
        me = self.cookies()
        self.assertEqual([c[0] for c in self.login()[2].cookies_set], [b"boxdeck_viewer"])
        token = me[viewers.COOKIE]
        self.assertEqual(self.ask("GET", "api/security", cookies={auth.COOKIE: token})[0], 401)
        self.assertEqual(self.login("root", "secret-1")[0], 403)
        self.assertEqual(self.login("kids", ROOT_PASSWORD)[0], 403)
        root = self.ask("POST", "api/login", {"password": ROOT_PASSWORD})[2].cookies_in
        self.assertEqual(self.ask("GET", "api/watch/lists", cookies={viewers.COOKIE: root[auth.COOKIE]})[0], 401)
        self.assertEqual(self.ask("GET", "api/security", cookies={**me, **root})[0], 200)  # root's comes first
        self.assertEqual(self.login("root", ROOT_PASSWORD)[2].cookies_set[0][0], auth.COOKIE)

    def test_over_https_only_from_outside(self):
        plain = dict(OUTSIDE, secure=False, port=8099)
        self.assertEqual(self.login(**plain)[0], 403)
        self.assertEqual(self.ask("GET", "api/watch/lists", cookies=self.cookies(), **plain)[0], 403)
        self.assertTrue(self.login()[2].cookies_set[0][2]["secure"])

    def test_who_may_come_in_from_outside(self):
        me = self.cookies()  # by default they may
        root = self.ask("POST", "api/login", {"password": ROOT_PASSWORD}, client="192.168.52.10")[2].cookies_in
        self.assertEqual(self.ask("GET", "api/session", cookies={**me, **root})[1]["user"], "kids")  # root's login counts for nothing there
        self.assertEqual(self.ask("GET", "api/security", cookies={**me, **root})[0], 401)
        auth.save_settings(outside="none")
        for path in ("api/session", "api/watch/lists", "stream"):
            self.assertEqual(self.ask("GET", path, cookies=me)[0], 403, path)
        self.assertEqual(self.login()[0], 403)
        self.assertEqual(self.ask("GET", "api/watch/lists", cookies=me, client="192.168.52.10")[0], 200)

    def test_ends_with_the_profile_even_at_home(self):
        for change in (lambda: self.save("kids", "another-1"), lambda: xtream.delete_profile("kids")):
            me = self.login(password=xtream.profiles()[0]["password"])[2].cookies_in
            self.assertEqual(self.ask("GET", "api/watch/lists", cookies=me)[0], 200)
            change()
            for where in (OUTSIDE, {"client": "192.168.52.10"}):  # not everything all of a sudden
                self.assertEqual(self.ask("GET", "api/watch/lists", cookies=me, **where)[0], 401)
            self.assertFalse(self.ask("GET", "api/session", cookies=me)[1]["logged_in"])

    def test_lasts_as_long_as_it_is_used(self):
        me, day = self.cookies(), 86400
        start = viewers.time.time()

        def on(days):
            with mock.patch.object(viewers.time, "time", return_value=start + days * day):
                return self.ask("GET", "api/watch/lists", cookies=me)[0]
        self.assertEqual([on(d) for d in (29, 200, 500, 860)], [200] * 4)  # never a year apart
        self.assertEqual(on(860 + viewers.UNUSED_DAYS + 1), 401)

    def test_renewed_once_a_day_and_never_in_the_way(self):
        me = self.cookies()
        with mock.patch.object(auth, "_write_json", side_effect=OSError("disk full")) as write:
            self.assertEqual(self.ask("GET", "api/watch/lists", cookies=me)[0], 200)
            write.assert_not_called()
            later = viewers.time.time() + 2 * 86400
            with mock.patch.object(viewers.time, "time", return_value=later):
                self.assertEqual(self.ask("GET", "api/watch/lists", cookies=me)[0], 200)
            write.assert_called()

    def test_new_lists_show_without_another_login(self):
        me = self.cookies()
        self.save("kids", bouquets=["userbouquet.all.tv"], qualities=["raw", "sd"])
        self.assertEqual([b["name"] for b in self.ask("GET", "api/watch/lists", cookies=me)[1]["lists"]], ["All"])
        self.assertTrue(self.ask("GET", "api/watch/qualities", cookies=me)[1]["original"])

    def test_logout_ends_this_login_only(self):
        me, other = self.cookies(), self.cookies()
        self.assertEqual(self.ask("POST", "api/logout", cookies=dict(me))[0], 200)
        self.assertEqual([self.ask("GET", "api/watch/lists", cookies=c)[0] for c in (me, other)], [401, 200])

    def test_guessing_locks_out(self):
        auth.save_settings(outside="all")
        for _ in range(auth.MAX_FAILURES):
            self.assertEqual(self.login(password="no")[0], 403)
        self.assertEqual(self.login()[0], 429)
        self.assertEqual(self.ask("POST", "api/login", {"password": ROOT_PASSWORD})[0], 429)  # one count for both

    def test_no_token_nor_password_on_disk(self):
        token = self.cookies()[viewers.COOKIE].decode()
        with open(viewers.SESSIONS) as f:
            text = f.read()
        self.assertNotIn(token, text)
        self.assertNotIn("secret-1", text)

    def test_everybody_else_as_before(self):
        self.assertEqual(self.ask("GET", "api/watch/lists")[0], 401)
        got = self.ask("GET", "api/watch/qualities", client="192.168.52.10")[1]
        self.assertTrue(got["original"] and len(got["qualities"]) == 4)

    def test_a_receiver_that_cannot_convert(self):
        home = {"client": "192.168.52.10"}
        with mock.patch.object(watchlog, "cannot_convert", lambda: True):
            self.assertEqual(self.ask("GET", "api/watch/qualities", **home)[1], {"qualities": [], "original": True})
            self.assertNotIn("transcoding", self.ask("GET", "api/session", **home)[1]["capabilities"])
            items = self.ask("GET", "api/watch/channels", args={"list": "userbouquet.all.tv"}, **home)[1]["items"]
            self.assertEqual([i["qualities"] for i in items], [["raw"], ["raw"]])


if __name__ == "__main__":
    unittest.main()
