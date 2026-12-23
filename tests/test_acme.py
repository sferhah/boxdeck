"""acme.py: the trusted certificate from Let's Encrypt, against a fake ACME server that checks the
signatures. Making keys and certificates needs the cryptography package: those tests are skipped
without it (the box has it)."""
import base64
import datetime
import hashlib
import json
import os
import time
import types
import unittest
from unittest import mock

from boxstubs import FakeBox, Request
from BoxDeck import acme, auth, web
from BoxDeck.core import Busy

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
except ImportError:
    x509 = None

NAME = "home.example.org"
DUCK = "myhome.duckdns.org"
TOKEN = "01234567-89ab-cdef-0123-456789abcdef"


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class FakeAcme(object):
    """Let's Encrypt, as acme._http sees it: checks each signature and nonce, and looks at the
    check's certificate when the challenge is accepted."""

    def __init__(self, fail=None, days=90, bad_nonces=0, name=NAME):
        self.name, self.txt = name, None  # txt: the name's text record at DuckDNS
        self.fail, self.days, self.bad_nonces = fail, days, bad_nonces
        self.nonces, self.n, self.status, self.csr = set(), 0, "pending", None
        self.shown, self.history, self.jwk = None, [], None

    def show(self, pem):
        self.shown = pem
        self.history.append(pem)

    def _answer(self, code, obj, **headers):
        self.n += 1
        self.nonces.add("n%d" % self.n)
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        return code, dict({"replay-nonce": "n%d" % self.n}, **headers), raw

    def http(self, url, body=None, method=None):
        path = url.rsplit("/", 1)[1]
        if path == "directory":
            return 200, {}, json.dumps({k: "https://acme/" + k for k in ("newNonce", "newAccount", "newOrder")}).encode()
        if path == "newNonce":
            return self._answer(200, b"")
        msg = json.loads(body)
        head = json.loads(unb64(msg["protected"]))
        assert head["url"] == url and head["alg"] == "ES256"
        self.nonces.remove(head["nonce"])  # KeyError: used twice, or never given
        if "jwk" in head:
            assert path == "newAccount"
            self.jwk = head["jwk"]
        else:
            assert head["kid"] == "https://acme/account1"
        sig = unb64(msg["signature"])
        x, y = (int.from_bytes(unb64(self.jwk[k]), "big") for k in "xy")
        ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key().verify(
            encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")),
            ("%s.%s" % (msg["protected"], msg["payload"])).encode(), ec.ECDSA(hashes.SHA256()))
        payload = json.loads(unb64(msg["payload"])) if msg["payload"] else None
        if self.bad_nonces:
            self.bad_nonces -= 1
            return self._answer(400, {"type": "urn:ietf:params:acme:error:badNonce"})
        return getattr(self, "do_" + path)(payload)

    def do_newAccount(self, payload):
        assert payload == {"termsOfServiceAgreed": True}  # nothing about the user
        return self._answer(201, {}, location="https://acme/account1")

    def do_newOrder(self, payload):
        assert payload["identifiers"] == [{"type": "dns", "value": self.name}]
        return self._answer(201, self.order(), location="https://acme/order")

    def order(self):
        return {"status": "valid" if self.csr else self.status, "authorizations": ["https://acme/authz"],
                "finalize": "https://acme/finalize", "certificate": "https://acme/cert"}

    def do_order(self, payload):
        return self._answer(200, self.order())

    def do_authz(self, payload):
        c = {"type": "tls-alpn-01", "url": "https://acme/challenge", "token": "tok"}
        if self.status == "invalid":
            c["error"] = {"type": "urn:ietf:params:acme:error:" + self.fail, "detail": "the detail"}
        return self._answer(200, {"status": self.status, "challenges": [{"type": "http-01"}, c,
                                  dict(c, type="dns-01", url="https://acme/dnschallenge")]})

    def do_dnschallenge(self, payload):
        thumb = hashlib.sha256(json.dumps(self.jwk, sort_keys=True, separators=(",", ":")).encode()).digest()
        answer = b"tok." + base64.urlsafe_b64encode(thumb).rstrip(b"=")
        assert self.txt == base64.urlsafe_b64encode(hashlib.sha256(answer).digest()).rstrip(b"=").decode()
        self.status = "invalid" if self.fail else "valid"
        return self._answer(200, {})

    def duckdns(self, name, token, **params):
        assert (name, token) == (DUCK, TOKEN)
        self.txt = None if params.get("clear") else params["txt"]

    def do_challenge(self, payload):
        assert payload == {}
        cert = x509.load_pem_x509_certificate(acme.split_pem(self.shown)[1][0])
        ext = cert.extensions.get_extension_for_oid(x509.ObjectIdentifier("1.3.6.1.5.5.7.1.31"))
        thumb = hashlib.sha256(json.dumps(self.jwk, sort_keys=True, separators=(",", ":")).encode()).digest()
        want = hashlib.sha256(b"tok." + base64.urlsafe_b64encode(thumb).rstrip(b"=")).digest()
        assert ext.critical and ext.value.value == b"\x04\x20" + want
        assert cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName) == [NAME]
        self.status = "invalid" if self.fail else "valid"
        return self._answer(200, {})

    def do_finalize(self, payload):
        self.csr = x509.load_der_x509_csr(unb64(payload["csr"]))
        assert self.csr.is_signature_valid
        return self._answer(200, self.order())

    def do_cert(self, payload):
        return self._answer(200, certificate(self.csr.public_key(), self.days))


def certificate(public_key, days=90, age=0):
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Fake CA")])
    start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=age)
    return (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(public_key).serial_number(1)
            .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=days))
            .sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        patches = [mock.patch.object(acme, "POLL_SECONDS", 0), mock.patch.object(acme, "DNS_SECONDS", 0), mock.patch.object(acme, "_options", lambda pem: ("context", pem)),
                   mock.patch.object(acme.threading, "Thread", self.thread)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.box.close()

    @staticmethod
    def thread(target, args, **_):  # runs at once
        return types.SimpleNamespace(start=lambda: target(*args))

    def post(self, body):
        req = Request("POST", body=json.dumps(body).encode(), postpath=["security", "certificate"])
        return req, json.loads(web.Api().render(req))


class Names(unittest.TestCase):
    def test_clean_name(self):
        for text in (NAME, " Home.Example.ORG. ", "https://home.example.org:8443/watch"):
            self.assertEqual(acme.clean_name(text), NAME)
        for text in ("", "192.168.52.184", "novaler", "box.local", "a b.example.org", "-x.example.org", "x..org", "*.example.org",
                     "home.example.org\n.x", "a" * 64 + ".org"):
            with self.assertRaises(ValueError, msg=text):
                acme.clean_name(text)


@unittest.skipIf(x509 is None, "needs the cryptography package")
class Obtain(Base):
    def test_the_whole_conversation(self):
        ca = FakeAcme(bad_nonces=1)
        with mock.patch.object(acme, "_http", ca.http):
            pem = acme.obtain(NAME, "tls-alpn-01", lambda a: ca.show(a and acme.check_certificate(NAME, a)))
        key, certs = acme.split_pem(pem)
        mine = serialization.load_pem_private_key(key, None).public_key()
        self.assertEqual(x509.load_pem_x509_certificate(certs[0]).public_key().public_numbers(), mine.public_numbers())
        self.assertEqual((len(ca.history), ca.shown), (2, None))  # the check's certificate shown, then taken back

    def test_a_failed_check_is_explained_and_changes_nothing(self):
        for kind, words in (("connection", "443"), ("dns", "can't find this name")):
            ca = FakeAcme(fail=kind)
            with mock.patch.object(acme, "_http", ca.http), mock.patch.object(acme, "_show_check", ca.show):
                acme.request(NAME)
            self.assertIn(words, acme.STATE["error"])
            self.assertIn("the detail", acme.STATE["error"])
            self.assertEqual((acme.STATE["busy"], acme.STATE["name"], ca.shown), (False, None, None))
            self.assertEqual(auth.settings()["https_name"], "")
            self.assertFalse(os.path.exists(acme.CERT))

    def test_from_the_screen_then_stop(self):
        ca = FakeAcme()
        with mock.patch.object(acme, "_http", ca.http), mock.patch.object(acme, "_show_check", ca.show), \
                mock.patch.dict(web.TLS, listening=True):
            self.post({"name": NAME})
        self.assertEqual((acme.STATE["name"], acme.STATE["error"], auth.settings()["https_name"]), (NAME, None, NAME))
        self.assertAlmostEqual(acme.STATE["expires"], time.time() + 90 * 86400, delta=60)
        auth.save_settings(lan_login=True)  # another setting keeps it
        self.assertEqual(auth.settings()["https_name"], NAME)
        auth.save_settings(lan_login=False)
        self.assertFalse(acme.due())
        req, data = self.post({"name": ""})
        self.assertEqual((req.code, data["certificate"]["name"], data["https_name"]), (200, None, ""))
        self.assertFalse(os.path.exists(acme.CERT))
        self.assertNotIn("name", acme._contexts)

    def test_through_duckdns(self):
        ca = FakeAcme(name=DUCK)
        with mock.patch.object(acme, "_http", ca.http), mock.patch.object(acme, "_duckdns", ca.duckdns), \
                mock.patch.dict(web.TLS, listening=True):
            req, data = self.post({"name": DUCK, "check": "duckdns", "token": " %s " % TOKEN.upper()})
            self.assertEqual((req.code, data["certificate"]["error"], data["https_check"]), (200, None, "duckdns"))
            self.assertIsNone(ca.txt)  # taken back
            self.assertNotIn(TOKEN, json.dumps(data))
            with open(acme.DUCKDNS_TOKEN) as f:
                self.assertEqual(f.read(), TOKEN)
            ca.status, ca.csr = "pending", None
            with mock.patch.object(acme, "due", return_value=True):  # renewed with the saved token
                acme._tick()
        self.assertEqual((acme.STATE["error"], ca.status), (None, "valid"))
        self.post({"name": ""})
        self.assertFalse(os.path.exists(acme.DUCKDNS_TOKEN))
        self.assertEqual(auth.settings()["https_check"], "port")

    def test_a_rehearsal_keeps_nothing(self):
        ca, asked = FakeAcme(), []
        with mock.patch.object(acme, "_http", lambda url, *a, **k: asked.append(url) or ca.http(url, *a, **k)), \
                mock.patch.object(acme, "_show_check", ca.show):
            acme.request(NAME, test=True)
        self.assertEqual(asked[0], acme.STAGING)
        self.assertEqual((acme.STATE["tested"], acme.STATE["name"]), (True, None))
        self.assertFalse(os.path.exists(acme.CERT))

    def test_renewed_in_the_last_third_and_a_failure_keeps_the_old_one(self):
        key = ec.generate_private_key(ec.SECP256R1())
        for age, due in ((10, False), (59, False), (61, True), (95, True)):
            pem = acme._key_pem(key) + certificate(key.public_key(), 90, age)
            acme._write_private(acme.CERT, pem)
            acme._use(NAME, pem)
            self.assertEqual(acme.due(), due, age)
        with mock.patch.object(acme, "_http", side_effect=acme.AcmeError("No answer")):
            acme._tick()
        self.assertEqual((acme.STATE["error"], acme.STATE["name"]), ("No answer", NAME))
        self.assertEqual(acme._contexts["name"], ("context", pem))
        ca = FakeAcme()
        with mock.patch.object(acme, "_http", ca.http), mock.patch.object(acme, "_show_check", ca.show):
            acme._tick()
        self.assertIsNone(acme.STATE["error"])
        self.assertFalse(acme.due())

    def test_loaded_at_start(self):
        key = ec.generate_private_key(ec.SECP256R1())
        acme._write_private(acme.CERT, acme._key_pem(key) + certificate(key.public_key()))
        auth.save_settings(https_name=NAME)
        context = mock.Mock()
        acme.start(context)
        context.getContext().set_tlsext_servername_callback.assert_called_once_with(acme.pick)
        self.assertEqual(acme.STATE["name"], NAME)
        self.assertIn("name", acme._contexts)


class DuckDns(Base):
    def answer(self, body=b"OK", error=None):
        r = mock.MagicMock()
        r.__enter__.return_value.read.return_value = body
        return mock.patch.object(acme.urllib.request, "urlopen", return_value=r, side_effect=error)

    def test_the_request(self):
        with self.answer() as opened:
            acme._duckdns(DUCK, TOKEN, txt="abc")
        self.assertEqual(opened.call_args[0][0].full_url,
                         "https://www.duckdns.org/update?domains=myhome&token=%s&txt=abc" % TOKEN)

    def test_errors_never_show_the_token(self):
        for kw in ({"body": b"KO"}, {"error": OSError("https://x/?token=" + TOKEN)}):
            with self.answer(**kw), self.assertRaises(acme.AcmeError) as e:
                acme._duckdns(DUCK, TOKEN, txt="abc")
            self.assertNotIn(TOKEN, str(e.exception))

    def test_what_it_needs(self):
        with mock.patch.dict(web.TLS, listening=True):
            for body in ({"name": NAME, "check": "duckdns", "token": TOKEN}, {"name": DUCK, "check": "duckdns"},
                         {"name": DUCK, "check": "duckdns", "token": "x&y"}, {"name": NAME, "check": "http"}):
                self.assertEqual(self.post(body)[0].code, 400, body)
        self.assertFalse(acme.STATE["busy"])


class Serving(Base):
    def picked(self, asked):
        conn = mock.Mock()
        conn.get_servername.return_value = asked
        acme.pick(conn)
        return conn.set_context.call_args[0][0] if conn.set_context.called else None

    def test_the_certificate_follows_the_name(self):
        acme._contexts["name"] = "trusted"
        acme.STATE.update(name=NAME, attempt=NAME)
        self.assertEqual(self.picked(b"Home.example.org"), "trusted")
        for other in (None, b"other.example.org", b"\xff"):
            self.assertIsNone(self.picked(other))  # BoxDeck's own
        acme._contexts["check"] = "check"
        self.assertEqual(self.picked(NAME.encode()), "check")
        self.assertIsNone(self.picked(None))


class Screen(Base):
    def test_refusals(self):
        with mock.patch.dict(web.TLS, listening=True):
            req, data = self.post({"name": "192.168.52.184"})
            self.assertEqual(req.code, 400)
            acme.STATE["busy"] = True
            self.assertEqual(self.post({"name": NAME})[0].code, 409)
            self.assertEqual(self.post({"name": ""})[0].code, 409)
            with self.assertRaises(Busy):
                acme.request(NAME)
        acme.STATE["busy"] = False
        with mock.patch.dict(web.TLS, listening=False):
            self.assertEqual(self.post({"name": NAME})[0].code, 409)

    def test_needs_the_login_from_outside(self):
        req = Request("POST", postpath=["security", "certificate"], client="203.0.113.7", secure=True)
        self.assertEqual(web.guard(b"api", req, "/").why, "login")


if __name__ == "__main__":
    unittest.main()
