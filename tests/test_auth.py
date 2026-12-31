"""auth.py and its use in web.py: who may use the page and API (root's password from outside the
home network, over HTTPS only; optional inside), logins, lockouts, CSRF and DNS rebinding checks."""
import base64
import hashlib
import json
import os
import time
import unittest
from unittest import mock

from boxstubs import ROOT_PASSWORD, FakeBox, Request
from BoxDeck import acme, auth, web, xtream

OUTSIDE = "203.0.113.7"  # a public address (documentation range)
HOME = "192.168.52.10"
VPN = "10.6.0.2"


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.site = web._Wrapper(web.Root())

    def tearDown(self):
        self.box.close()

    def let_root_in(self):
        auth.save_settings(outside="all")

    def get(self, path, **kw):
        """What the plugin's own port answers for path: the resource twisted would render."""
        parts = path.split("?")[0].lstrip("/").split("/")
        req = Request("GET", postpath=parts[1:], uri=path.encode(), **kw)
        return self.site.getChildWithDefault(parts[0].encode(), req), req

    def api(self, method, path, body=None, **kw):
        raw = json.dumps(body).encode() if body is not None else b""
        req = Request(method, body=raw, postpath=path.split("/"), **kw)
        data = json.loads(web.Api().render(req))
        return req.code, data, req


class HashTest(unittest.TestCase):
    """sha512_crypt against vectors from the algorithm's specification and from openssl on the box."""

    def test_vectors(self):
        for password, salt, rounds, want in (
                ("Hello world!", "saltstring", None, "$6$saltstring$svn8UoSVapNtMuq1ukKS4tPQd8iKwSMHWjl/O817G3uBnIFNjnQJuesI68u4OTLiBFdcbYEdFCoEOfaS35inz1"),
                ("Hello world!", "saltstringsaltstring", 10000, "$6$rounds=10000$saltstringsaltst$OW1/O6BYHV6BcXZu8QVeXbDWra3Oeqh0sbHbbMCVNSnCM/UrjmM0Dp8vOuZeHBy/YTBmSK6H9qs/y3RnOaw5v."),
                ("a password longer than sixty-four bytes, to cover the long-key branches of the algorithm!!", "x9Yz.Q/w", None,
                 "$6$x9Yz.Q/w$lDSO5/.lxyl2WLOB9PW4ITOr3DOp5VXAuXs9GBpvqgho2/dG5lUNl1ZZNBLkzv0SuKjiv9HIrgKHZkQF0r3hg1"),
                ("é accents and ünïcode", "sixteencharsalt!", None,
                 "$6$sixteencharsalt!$6pQsCzKWmC34ITYGkuLmS7REeYECLMOYQazvwImjOUwToMNwB30DRiEJwMScVX37IRlT/e1BJJNT45vJxYS3s.")):
            self.assertEqual(auth.sha512_crypt(password, salt, rounds), want)


class Password(Base):
    def test_root_password(self):
        self.assertTrue(auth.check_password(ROOT_PASSWORD))
        for wrong in ("", "box-root-pW", ROOT_PASSWORD + " "):
            self.assertFalse(auth.check_password(wrong), wrong)

    def test_a_hash_with_rounds(self):
        with open(auth.SHADOW, "w") as f:
            f.write("root:%s:1:0:99999:7:::\n" % auth.sha512_crypt("pw", "abc", 6000))
        self.assertTrue(auth.check_password("pw"))
        self.assertFalse(auth.check_password("pW"))

    def test_other_hashes_and_no_shadow_refuse_everything(self):
        for field in ("$1$abc$md5hashhere", "*", "!", "", "$y$j9T$yescrypt$x"):
            with open(auth.SHADOW, "w") as f:
                f.write("root:%s:1:0:99999:7:::\n" % field)
            self.assertFalse(auth.check_password("anything"), field)
        os.remove(auth.SHADOW)
        self.assertFalse(auth.check_password(ROOT_PASSWORD))


class Where(unittest.TestCase):
    def test_inside_is_any_private_address(self):
        for ip in (HOME, VPN, "172.20.1.1", "127.0.0.1", "169.254.3.4", "::1", "fe80::1%eth0", "fd12:3456::1", "::ffff:10.6.0.2"):
            self.assertTrue(auth.is_inside(ip), ip)
        for ip in (OUTSIDE, "8.8.8.8", "100.64.1.1", "172.32.0.1", "2a01:e0a::1", "::ffff:8.8.8.8", "", "nonsense"):
            self.assertFalse(auth.is_inside(ip), ip)

    def test_local_names(self):
        for host in ("192.168.52.184", "[fe80::1]", "novaler4kpro", "box.local", "box.lan", "localhost", "box.home.arpa"):
            self.assertTrue(auth.is_local_name(host), host)
        for host in ("evil.example.com", "192.168.52.184.nip.io", "home.duckdns.org", ""):
            self.assertFalse(auth.is_local_name(host), host)


class Rule(Base):
    """The rule, through the plugin's own port, as twisted walks it."""

    def assertAllowed(self, path, **kw):
        res, _ = self.get(path, **kw)
        self.assertNotIsInstance(res, web.Refusal, path)
        return res

    def assertRefused(self, path, why, **kw):
        res, req = self.get(path, **kw)
        self.assertIsInstance(res, web.Refusal, path)
        self.assertEqual(res.why, why, path)
        return res, req

    def test_inside_needs_nothing_by_default(self):
        for client in (HOME, VPN):
            for path in ("/", "/watch", "/remote", "/api/status", "/screen", "/stream?ref=x"):
                self.assertAllowed(path, client=client)

    def test_outside_over_http_is_refused_except_iptv_and_logos(self):
        self.let_root_in()
        for path in ("/", "/watch", "/api/status", "/login", "/api/login", "/screen"):
            self.assertRefused(path, "https", client=OUTSIDE, port=8099)
        for path in ("/get.php?username=a&password=b", "/player_api.php", "/xmltv.php", "/live/a/b/1.ts", "/picon/x.png", "/icons/app.svg"):
            self.assertAllowed(path, client=OUTSIDE, port=8099)

    def test_from_outside_only_those_who_watch_by_default(self):
        kw = dict(client=OUTSIDE, port=8443, secure=True, host=b"home.example.org")
        for path in ("/", "/index.html", "/watch", "/remote", "/login"):
            res, req = self.assertRefused(path, "viewers", **kw)
            self.assertIn(b"only IPTV profiles can log in", res.render(req))
            self.assertEqual(req.code, 403)
        for path in ("/api/status", "/screen", "/stream?ref=x", "/iptv/x", "/upload"):
            self.assertRefused(path, "login", **kw)
        for path in ("/api/login", "/api/session", "/get.php", "/player_api.php", "/live/a/b/1.ts", "/picon/x.png"):
            self.assertAllowed(path, **kw)
        for client in (HOME, VPN):  # at home, over HTTPS too, as before
            self.assertAllowed("/", client=client, port=8443, secure=True)

    def test_root_is_kept_out_and_the_password_never_looked_at(self):
        at_home = self.api("POST", "login", {"password": ROOT_PASSWORD}, client=HOME)[2].cookies_in
        basic = {b"Authorization": b"Basic " + base64.b64encode(("root:" + ROOT_PASSWORD).encode())}
        self.assertTrue(auth.logged_in(Request(headers=basic)))  # remembered: no way in either
        kw = dict(client=OUTSIDE, port=8443, secure=True)
        for level in ("viewers", "none"):
            auth.save_settings(outside=level)
            with mock.patch.object(auth, "check_password", side_effect=AssertionError("looked at")):
                for password in (ROOT_PASSWORD, "nope"):
                    code, data, req = self.api("POST", "login", {"password": password}, **kw)
                    self.assertEqual((code, req.cookies_set), (403, []))
                    self.assertIn("only IPTV profiles", data["error"])
                self.assertIsInstance(self.get("/api/status", cookies=at_home, **kw)[0], web.Refusal)
                self.assertIsInstance(self.get("/api/status", headers=basic, **kw)[0], web.Refusal)
        self.assertEqual(auth._failures.get(OUTSIDE, []), [])
        self.let_root_in()
        self.assertAllowed("/api/status", cookies=at_home, **kw)

    def test_nobody_from_outside(self):
        auth.save_settings(outside="none")
        for secure, port in ((True, 8443), (False, 8099)):
            for path in ("/", "/login", "/api/session", "/api/login", "/get.php", "/player_api.php", "/live/a/b/1.ts", "/picon/x.png", "/icons/app.svg", "/lang/fr"):
                res, req = self.assertRefused(path, "closed", client=OUTSIDE, port=port, secure=secure)
                said = res.render(req)
                self.assertEqual(req.code, 403)
                self.assertNotIn(b"BoxDeck", said)
        for path in ("/", "/api/status", "/get.php", "/picon/x.png"):
            self.assertAllowed(path, client=HOME)
            self.assertAllowed(path, client=VPN, port=8443, secure=True)
        self.assertAllowed("/stalker/a/b", client="127.0.0.1")

    def test_outside_over_https_needs_the_password(self):
        self.let_root_in()
        kw = dict(client=OUTSIDE, port=8443, secure=True, host=b"home.example.org")
        for path in ("/", "/watch", "/api/status", "/stream?ref=x", "/screen", "/mpegts.js", "/hls.js", "/iptv/x"):
            self.assertRefused(path, "login", **kw)
        for path in ("/login", "/api/login", "/api/session", "/icons/app.svg", "/get.php"):
            self.assertAllowed(path, **kw)

    def test_a_login_opens_everything(self):
        self.let_root_in()
        kw = dict(client=OUTSIDE, port=8443, secure=True)
        code, _, req = self.api("POST", "login", {"password": ROOT_PASSWORD}, **kw)
        self.assertEqual(code, 200)
        cookies = req.cookies_in
        for path in ("/", "/watch", "/api/status", "/screen"):
            self.assertAllowed(path, cookies=cookies, **kw)
        self.assertRefused("/", "login", cookies={auth.COOKIE: b"forged"}, **kw)

    def test_the_password_inside_too_when_asked(self):
        auth.save_settings(lan_login=True)
        self.assertRefused("/", "login", client=HOME)
        self.assertRefused("/api/status", "login", client=VPN)
        self.assertAllowed("/login", client=HOME)

    def test_a_public_name_needs_the_password_inside(self):
        # DNS rebinding: a page whose own name resolves to the box sends its own name as Host
        self.assertRefused("/api/status", "login", client=HOME, host=b"evil.example.com")
        self.assertAllowed("/api/status", client=HOME, host=b"novaler4kpro")

    def test_the_answers(self):
        self.let_root_in()
        res, req = self.assertRefused("/watch", "login", client=OUTSIDE, port=8443, secure=True)
        self.assertEqual(res.render(req), b"")
        self.assertEqual((req.code, req.headers[b"Location"]), (303, b"/login?next=/watch"))
        res, req = self.assertRefused("/api/status", "login", client=OUTSIDE, port=8443, secure=True)
        self.assertEqual((json.loads(res.render(req)), req.code), ({"error": "Log in first", "login": True}, 401))
        res, req = self.assertRefused("/screen", "login", client=OUTSIDE, port=8443, secure=True)
        self.assertEqual((res.render(req), req.code), (b"Log in first", 401))
        res, req = self.assertRefused("/", "https", client=OUTSIDE, port=8099, host=b"home.example.org")
        page = res.render(req)
        self.assertEqual(req.code, 403)
        self.assertIn(b'href="https://home.example.org:8443/"', page)

    def test_port_80_s_fallback_follows_the_rule(self):
        web.OWN_PORT["listening"] = False
        try:
            auth.save_settings(lan_login=True)
            req = Request("GET", postpath=["watch"], uri=b"/boxdeck/watch")
            web.ToOwnPort(web.Root()).render(req)
            self.assertEqual((req.code, req.headers[b"Location"]), (303, b"/boxdeck/login?next=/boxdeck/watch"))
            req = Request("GET", postpath=["login"], uri=b"/boxdeck/login")
            self.assertIn(b"api/login", web.ToOwnPort(web.Root()).render(req))  # the login page itself
        finally:
            web.OWN_PORT["listening"] = True


class Logins(Base):
    def setUp(self):
        super().setUp()
        self.let_root_in()

    def test_login_sets_a_strict_cookie_and_keeps_no_token_on_disk(self):
        code, data, req = self.api("POST", "login", {"password": ROOT_PASSWORD}, client=OUTSIDE, secure=True, port=8443)
        self.assertEqual((code, data), (200, {"logged_in": True}))
        (name, token, opts), = req.cookies_set
        self.assertEqual(name, auth.COOKIE)
        self.assertEqual((opts["httpOnly"], opts["sameSite"], opts["secure"], opts["path"]), (True, b"strict", True, b"/"))
        self.assertEqual(opts["max_age"], str(30 * 86400))
        with open(auth.SESSIONS) as f:
            stored = f.read()
        self.assertNotIn(token, stored)
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(), stored)

    def test_no_secure_flag_over_http(self):
        _, _, req = self.api("POST", "login", {"password": ROOT_PASSWORD})
        self.assertIsNone(req.cookies_set[0][2]["secure"])

    def test_wrong_password_then_lockout(self):
        for _ in range(auth.MAX_FAILURES):
            code, data, _ = self.api("POST", "login", {"password": "nope"}, client=OUTSIDE, secure=True)
            self.assertEqual((code, data["error"]), (403, "Wrong password"))
        code, data, _ = self.api("POST", "login", {"password": ROOT_PASSWORD}, client=OUTSIDE, secure=True)
        self.assertEqual(code, 429)
        self.assertIn("15 minutes", data["error"])
        self.assertEqual(self.api("POST", "login", {"password": ROOT_PASSWORD}, client=HOME)[0], 200)  # another address
        later = time.time() + auth.LOCK_SECONDS + 1
        with mock.patch.object(auth.time, "time", return_value=later):
            self.assertEqual(self.api("POST", "login", {"password": ROOT_PASSWORD}, client=OUTSIDE, secure=True)[0], 200)

    def test_logins_survive_a_restart_and_end_with_a_new_password(self):
        _, _, req = self.api("POST", "login", {"password": ROOT_PASSWORD}, client=OUTSIDE, secure=True)
        auth._failures.clear()  # a restart forgets everything in memory; the session file stays
        self.assertTrue(auth.logged_in(Request(cookies=req.cookies_in)))
        self.box.set_root_password("changed-pw")
        self.assertFalse(auth.logged_in(Request(cookies=req.cookies_in)))

    def test_sessions_expire(self):
        _, _, req = self.api("POST", "login", {"password": ROOT_PASSWORD})
        with mock.patch.object(auth.time, "time", return_value=time.time() + 31 * 86400):
            self.assertFalse(auth.logged_in(Request(cookies=req.cookies_in)))

    def test_logout_and_logout_everywhere(self):
        a = self.api("POST", "login", {"password": ROOT_PASSWORD})[2].cookies_in
        b = self.api("POST", "login", {"password": ROOT_PASSWORD})[2].cookies_in
        self.assertEqual(auth.session_count(), 2)
        code, data, req = self.api("POST", "logout", {}, cookies=a)
        self.assertEqual((code, data), (200, {"logged_in": False, "sessions": 1}))
        self.assertEqual(req.cookies_set[0][2]["max_age"], "0")
        self.assertFalse(auth.logged_in(Request(cookies=a)))
        self.assertTrue(auth.logged_in(Request(cookies=b)))
        self.api("POST", "logout/all", {}, cookies=b)
        self.assertFalse(auth.logged_in(Request(cookies=b)))
        self.assertEqual(auth.session_count(), 0)

    def test_http_basic_for_scripts(self):
        def basic(user, pw):
            return {b"Authorization": b"Basic " + base64.b64encode(("%s:%s" % (user, pw)).encode())}
        self.assertTrue(auth.logged_in(Request(headers=basic("root", ROOT_PASSWORD))))
        self.assertFalse(auth.logged_in(Request(headers=basic("admin", ROOT_PASSWORD))))
        self.assertFalse(auth.logged_in(Request(headers=basic("root", "nope"))))
        self.assertFalse(auth.logged_in(Request(headers={b"Authorization": b"Basic !!!"})))
        with mock.patch.object(auth, "check_password", side_effect=AssertionError("not checked again")):
            self.assertTrue(auth.logged_in(Request(headers=basic("root", ROOT_PASSWORD))))  # remembered 10 minutes

    def test_session_endpoint(self):
        code, data, _ = self.api("GET", "session", client=OUTSIDE, secure=True)
        api = {"id": web.server_id(), "api_version": 2, "api_version_min": 2, "capabilities": ["epg", "iptv", "log", "logos", "transcoding", "users"]}  # not the plugin's version
        self.assertEqual((code, data), (200, dict(api, logged_in=False, login_needed=True)))
        self.assertEqual(self.api("GET", "session")[1], dict(api, logged_in=False, login_needed=False))


class Posts(Base):
    """Another site's page can't make the browser POST to the API (CSRF)."""

    def test_json_only(self):
        for ctype in (None, b"text/plain", b"application/x-www-form-urlencoded", b"multipart/form-data; boundary=x"):
            req = Request("POST", body=b'{"name":"x"}', postpath=["softcam"], headers={b"Content-Type": ctype} if ctype else {})
            if ctype is None:
                del req.request_headers[b"content-type"]
            web.Api().render(req)
            self.assertEqual(req.code, 415, ctype)

    def test_another_sites_origin_is_refused(self):
        for origin, code in ((b"http://evil.example.com", 403), (b"http://192.168.52.184:8099", 200), (b"null", 403)):
            req = Request("POST", body=b"{}", postpath=["cancel"], port=8099, headers={b"Origin": origin})
            web.Api().render(req)
            self.assertEqual(req.code, code, origin)


class ChangePassword(Base):
    NEW = "a much longer one: é$"

    def change(self, current, new, **kw):
        return self.api("POST", "security/password", {"current": current, "new": new}, **kw)

    def shadow(self, field):
        with open(auth.SHADOW, "w", newline="") as f:
            f.write("daemon:*:20000:0:99999:7:::\nroot:%s:20000:0:99999:7:::\nsam:$6$a$b:1::::::\n" % field)

    def raw(self):
        with open(auth.SHADOW, encoding="utf-8") as f:
            return f.read()

    def test_changes_only_roots_line_and_ends_the_other_logins(self):
        self.shadow(auth._root_hash())
        mine = self.api("POST", "login", {"password": ROOT_PASSWORD})[2].cookies_in
        other = dict(self.api("POST", "login", {"password": ROOT_PASSWORD})[2].cookies_in)
        code, data, req = self.change(ROOT_PASSWORD, self.NEW, cookies=mine)
        self.assertEqual((code, data), (200, {"changed": True}))
        self.assertTrue(auth.check_password(self.NEW))
        self.assertFalse(auth.check_password(ROOT_PASSWORD))
        self.assertFalse(auth.logged_in(Request(cookies=other)))
        self.assertTrue(auth.logged_in(Request(cookies=req.cookies_in)))
        lines = self.raw().split("\n")
        self.assertEqual((lines[0], lines[2], lines[3]), ("daemon:*:20000:0:99999:7:::", "sam:$6$a$b:1::::::", ""))
        fields = lines[1].split(":")
        self.assertEqual((fields[0], int(fields[2]), fields[3:]), ("root", int(time.time() // 86400), ["0", "99999", "7", "", "", ""]))
        self.assertEqual(os.listdir(self.box.dir).count("shadow.boxdeck"), 0)
        self.assertNotIn(self.NEW, self.raw())

    def test_the_current_one_is_needed_even_inside_and_guessing_locks_out(self):
        before = self.raw()
        for _ in range(auth.MAX_FAILURES):
            self.assertEqual(self.change("wrong", self.NEW)[0], 403)
        self.assertEqual(self.change(ROOT_PASSWORD, self.NEW)[0], 429)
        self.assertEqual(self.raw(), before)

    def test_bad_new_ones(self):
        before = self.raw()
        for new in ("", "short", "x" * 129, "with a\nnew line", ROOT_PASSWORD):
            self.assertEqual(self.change(ROOT_PASSWORD, new)[0], 400, new)
        self.assertEqual(self.raw(), before)

    def test_not_logged_in_stays_so(self):
        req = self.change(ROOT_PASSWORD, self.NEW)[2]
        self.assertEqual(req.cookies_set, [])

    def test_basic_logins_with_the_old_one_end_at_once(self):
        old = {b"Authorization": b"Basic " + base64.b64encode(("root:" + ROOT_PASSWORD).encode())}
        self.assertTrue(auth.logged_in(Request(headers=old)))
        self.change(ROOT_PASSWORD, self.NEW)
        self.assertFalse(auth.logged_in(Request(headers=old)))

    def test_the_first_password_of_a_box_without_one(self):
        for field in ("", "*", "!", auth.sha512_crypt("", "abc")):
            self.shadow(field)
            self.assertEqual(auth.root_password(), "none", field)
            for kw in ({"client": OUTSIDE, "secure": True}, {"host": b"evil.example.com"}):
                self.assertEqual(self.change("", self.NEW, **kw)[0], 403)
            self.assertEqual(auth.root_password(), "none")
            self.assertEqual(self.change("", self.NEW)[0], 200)
            self.assertEqual(auth.root_password(), "set")
            self.assertTrue(auth.check_password(self.NEW))

    def test_a_hash_it_cant_check_is_left_alone(self):
        self.shadow("$y$j9T$abc$def")
        self.assertEqual(auth.root_password(), "unknown")
        self.assertEqual(self.change("x", self.NEW)[0], 400)
        self.assertIn("$y$j9T$abc$def", self.raw())
        os.remove(auth.SHADOW)
        self.assertEqual(self.change("", self.NEW)[0], 400)

    def test_a_failed_write_keeps_the_old_one(self):
        before = self.raw()
        with mock.patch.object(auth.os, "replace", side_effect=OSError("disk full")):
            self.assertEqual(self.change(ROOT_PASSWORD, self.NEW)[0], 500)
        self.assertEqual(self.raw(), before)
        self.assertFalse(os.path.exists(auth.SHADOW + ".boxdeck"))

    def test_a_short_one_is_told_only_to_those_logged_in(self):
        self.box.set_root_password("short1")
        cookies = self.api("POST", "login", {"password": "short1"})[2].cookies_in
        self.assertTrue(self.api("GET", "security", cookies=cookies)[1]["weak_password"])
        self.assertFalse(self.api("GET", "security")[1]["weak_password"])
        cookies = self.change("short1", self.NEW, cookies=cookies)[2].cookies_in
        self.assertFalse(self.api("GET", "security", cookies=cookies)[1]["weak_password"])

    def test_from_outside_it_needs_the_login_first(self):
        req = Request("POST", postpath=["security", "password"], client=OUTSIDE, secure=True)
        self.assertEqual(web.guard(b"api", req, "/").why, "login")


class SecurityScreen(Base):
    def test_status(self):
        code, data, _ = self.api("GET", "security", client=VPN)
        self.assertEqual(code, 200)
        self.assertEqual({k: data[k] for k in ("client", "inside", "https", "login_needed", "logged_in", "lan_login", "sessions")},
                         {"client": VPN, "inside": True, "https": False, "login_needed": False, "logged_in": False,
                          "lan_login": False, "sessions": 0})
        self.assertIn("fingerprint", data["tls"])
        # where a port forward must point, even when the browser came through one by another name
        data = self.api("GET", "security", client=OUTSIDE, secure=True, port=8443, host=b"home.example.org")[1]
        self.assertEqual((data["box_address"], data["inside"]), ("192.168.52.184", False))

    def test_turning_the_inside_password_on_logs_this_browser_in(self):
        code, data, _ = self.api("POST", "security", {"lan_login": True})
        self.assertEqual((code, data["error"]), (403, "Wrong password"))
        self.assertFalse(auth.settings()["lan_login"])
        code, data, req = self.api("POST", "security", {"lan_login": True, "password": ROOT_PASSWORD})
        self.assertEqual(code, 200)
        self.assertTrue(data["lan_login"] and data["logged_in"] and data["login_needed"])
        self.assertTrue(auth.settings()["lan_login"])
        self.assertTrue(auth.logged_in(Request(cookies=req.cookies_in)))
        code, data, _ = self.api("POST", "security", {"lan_login": False}, cookies=req.cookies_in)
        self.assertEqual((code, data["lan_login"], auth.settings()["lan_login"]), (200, False, False))

    def test_choosing_who_comes_in_from_outside(self):
        self.assertEqual(self.api("GET", "security")[1]["outside"], "viewers")
        auth.save_settings(lan_login=True)
        for level in ("none", "all", "viewers"):
            code, data, _ = self.api("POST", "security", {"outside": level})
            self.assertEqual((code, data["outside"], auth.settings()["outside"]), (200, level, level))
            self.assertTrue(auth.settings()["lan_login"])  # the other setting stays
        for wrong in ("everyone", None, ["all"], True):
            self.assertEqual(self.api("POST", "security", {"outside": wrong})[0], 400, wrong)
        self.api("POST", "security", {"outside": "none"})
        self.api("POST", "security", {"lan_login": False})
        self.assertEqual((auth.settings()["outside"], auth.settings()["lan_login"]), ("none", False))
        for text in ('{"outside": "everyone"}', '{"outside": ["all"]}', "not JSON"):  # a damaged file never lets root in
            with open(auth.SETTINGS, "w") as f:
                f.write(text)
            self.assertEqual(auth.settings()["outside"], "viewers")

    def test_the_page_has_the_screen_and_a_login_page(self):
        with open(web.PAGE, encoding="utf-8") as f:
            page = f.read()
        self.assertIn('data-screen="security"', page)
        self.assertIn("toLogin()", page)
        with open(os.path.join(web.WEB_DIR, "login.html"), encoding="utf-8") as f:
            login = f.read()
        self.assertIn("fetch('api/login'", login)
        self.assertIn("!n.startsWith('//')", login)  # never sent to another site after logging in


class Https(Base):
    PEM = b"-----BEGIN CERTIFICATE-----\n" + base64.b64encode(b"not really DER") + b"\n-----END CERTIFICATE-----\n"

    def test_fingerprint(self):
        want = ":".join("%02X" % b for b in hashlib.sha256(b"not really DER").digest())
        self.assertEqual(auth.fingerprint(self.PEM), want)

    def test_listens_with_the_certificate(self):
        import sys
        reactor = sys.modules["twisted.internet"].reactor
        calls = []
        saved = dict(web.TLS)
        try:
            with mock.patch.object(auth, "tls_files", return_value=(b"KEY", self.PEM)), \
                    mock.patch.object(reactor, "listenSSL", lambda port, site, opts: calls.append((port, opts)), create=True):
                web.listen_tls(web.Root())
            self.assertEqual(calls[0][0], 8443)
            self.assertEqual(calls[0][1].pem, self.PEM + b"\nKEY")
            self.assertIs(calls[0][1].picker, acme.pick)
            self.assertEqual((web.TLS["listening"], web.TLS["fingerprint"]), (True, auth.fingerprint(self.PEM)))
            with mock.patch.object(auth, "tls_files", side_effect=OSError("openssl failed")):
                web.listen_tls(web.Root())
            self.assertFalse(web.TLS["listening"])
            self.assertIn("openssl failed", web.TLS["error"])
        finally:
            web.TLS.clear()
            web.TLS.update(saved)

    def test_links_over_https_through_a_port_forward(self):
        # outside port 443 forwarded to the box's 8443: links keep what the app used
        req = Request(host=b"home.example.org", port=8443, secure=True)
        req.request_headers[b"host"] = b"home.example.org"
        self.assertEqual(web._base(req), "https://home.example.org")
        self.assertEqual(web._app_base(req), "https://home.example.org")
        req.request_headers[b"host"] = b"home.example.org:4443"
        self.assertEqual(web._base(req), "https://home.example.org:4443")
        self.assertEqual(web._app_base(Request(port=8099)), "http://192.168.52.184:8099")

    def test_xtream_says_https(self):
        from boxstubs import ref
        self.box.channel(ref(0x245A), "FRANCE 2")
        self.box.favourites("userbouquet.fr.tv", "TNT Fr", [ref(0x245A)])
        xtream.save_profile({"original": None, "username": "salon", "password": "secret1",
                             "bouquets": ["userbouquet.fr.tv"], "qualities": ["raw"]})
        req = Request("GET", args={"username": "salon", "password": "secret1"}, host=b"home.example.org", port=8443, secure=True)
        info = json.loads(web.Xtream("api").render(req))["server_info"]
        self.assertEqual((info["server_protocol"], info["https_port"], info["port"]), ("https", "8443", "8443"))
        req = Request("GET", args={"username": "salon", "password": "secret1"}, port=8099)
        info = json.loads(web.Xtream("api").render(req))["server_info"]
        self.assertEqual((info["server_protocol"], info["https_port"], info["port"]), ("http", "", "8099"))


if __name__ == "__main__":
    unittest.main()
