"""A trusted HTTPS certificate from Let's Encrypt for the box's internet name, so browsers don't warn
from outside (chosen by the user on 2026-12-23, rather than a proxy such as Caddy in front).

Let's Encrypt first checks that the name is ours, in one of two ways (the Security screen's choice):
- "port": it opens an HTTPS connection to the name's port 443 and looks for a certificate made for the
  check (ACME's tls-alpn-01, RFC 8555 and 8737). The router must forward external TCP 443 to BoxDeck's
  HTTPS port. It is always 443: Let's Encrypt's rule. Port 80 stays closed.
- "duckdns": BoxDeck puts a text record on the name through DuckDNS (dns-01), with the account's token.
  No port is needed for the check, so any outside port can lead to BoxDeck.

The name's certificate is used for visitors who ask for that name (SNI); others, such as those using
the box's address, get BoxDeck's own certificate (auth.tls_files). It is renewed when a third of its
life is left; a failed renewal leaves the current one in place and is tried again 12 hours later."""
from __future__ import annotations
import base64
import datetime
import hashlib
import json
import os
import re
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .core import Busy, Json, Later, log

LETS_ENCRYPT = "https://acme-v02.api.letsencrypt.org/directory"
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"  # for tests: browsers don't trust it
ACCOUNT_KEY = "/etc/enigma2/boxdeck-acme.key"
CERT = "/etc/enigma2/boxdeck-acme.pem"  # the private key, then the certificate and its chain
DUCKDNS_TOKEN = "/etc/enigma2/boxdeck-duckdns.token"  # root only; never sent to the page
DUCKDNS = "https://www.duckdns.org/update"
DNS_SECONDS = 60.0  # for DuckDNS's name servers to have the new record
METHODS = {"port": "tls-alpn-01", "duckdns": "dns-01"}
ALPN = b"acme-tls/1"
CHECK_SECONDS = 12 * 3600
FIRST_CHECK_SECONDS = 120  # after a start: leaves the network and the clock time to come up
POLL_SECONDS = 2.0
WAIT_SECONDS = 120.0

# What the Security screen shows. attempt: the name being asked for, or last asked for
STATE: Json = {"name": None, "expires": None, "busy": False, "attempt": None, "error": None, "tested": False}

_lock = threading.Lock()
_contexts: dict[str, Any] = {}  # "name": the trusted certificate's TLS context, "check": during a check


class AcmeError(Exception):
    """A refusal by Let's Encrypt, or no answer; kind: ACME's error type ("connection", "dns"...)."""

    def __init__(self, message: str, kind: str = "") -> None:
        Exception.__init__(self, message)
        self.kind = kind


# ---------------------------------------------------------------- names and files


def clean_name(text: str) -> str:
    """The internet name in what was typed (a pasted https://name:8443/ is fine); ValueError if none."""
    from .auth import is_local_name
    name = re.sub(r"^[a-z]+://", "", text.strip().lower())
    name = re.split(r"[/:?#]", name, maxsplit=1)[0].rstrip(".")
    label = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
    if len(name) > 253 or not re.fullmatch(r"(%s\.)+%s" % (label, label), name) or is_local_name(name):
        raise ValueError("Give the internet name that leads to your home, such as myhome.example.org")
    return name


def clean_token(text: str) -> str:
    """A DuckDNS token as typed, or the saved one if nothing was; ValueError if neither."""
    token = text.strip().lower()
    if not token:
        try:
            with open(DUCKDNS_TOKEN, encoding="ascii") as f:
                token = f.read().strip()
        except OSError:
            pass
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", token):
        raise ValueError("Give the DuckDNS account's token, as shown at the top of duckdns.org once logged in")
    return token


def _write_private(path: str, data: bytes) -> None:
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def split_pem(pem: bytes) -> tuple[bytes, list[bytes]]:
    """The private key and the certificates (the name's own first) of a PEM file."""
    blocks = list(re.finditer(rb"-----BEGIN ([A-Z ]+)-----.+?-----END \1-----\n?", pem, re.S))
    keys = [m.group(0) for m in blocks if m.group(1).endswith(b"PRIVATE KEY")]
    certs = [m.group(0) for m in blocks if m.group(1) == b"CERTIFICATE"]
    if len(keys) != 1 or not certs:
        raise ValueError("Not a private key with its certificate")
    return keys[0], certs


# ---------------------------------------------------------------- keys and certificates


def _new_key() -> Any:
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.generate_private_key(ec.SECP256R1())


def _key_pem(key: Any) -> bytes:
    from cryptography.hazmat.primitives import serialization as s
    return bytes(key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()))


def _account_key() -> Any:
    """BoxDeck's key at Let's Encrypt, made once (no e-mail or name is given with it)."""
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    if not os.path.exists(ACCOUNT_KEY):
        _write_private(ACCOUNT_KEY, _key_pem(_new_key()))
    with open(ACCOUNT_KEY, "rb") as f:
        return load_pem_private_key(f.read(), None)


def _csr(key: Any, name: str) -> bytes:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    builder = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([]))
    builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
    return builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


def check_certificate(name: str, key_authorization: str) -> bytes:
    """The certificate Let's Encrypt looks for (RFC 8737): self-signed, for the name, with the
    digest of the key authorization in a critical extension. PEM, private key first."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    key = _new_key()
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "BoxDeck check")])
    now = datetime.datetime.now(datetime.timezone.utc)
    digest = hashlib.sha256(key_authorization.encode()).digest()
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=7))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
            .add_extension(x509.UnrecognizedExtension(x509.ObjectIdentifier("1.3.6.1.5.5.7.1.31"),
                                                      b"\x04\x20" + digest), critical=True)  # OCTET STRING
            .sign(key, hashes.SHA256()))
    return _key_pem(key) + cert.public_bytes(serialization.Encoding.PEM)


def validity(pem: bytes) -> tuple[float, float]:
    """From when to when (Unix times) the certificate is valid."""
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(split_pem(pem)[1][0])
    if hasattr(cert, "not_valid_after_utc"):
        return cert.not_valid_before_utc.timestamp(), cert.not_valid_after_utc.timestamp()
    # cryptography before 42 (OpenPLi 9.2 has 3.3): the same times in UTC, without saying so
    utc = datetime.timezone.utc
    return cert.not_valid_before.replace(tzinfo=utc).timestamp(), cert.not_valid_after.replace(tzinfo=utc).timestamp()


# ---------------------------------------------------------------- Let's Encrypt's API (ACME)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _http(url: str, body: bytes | None = None, method: str | None = None) -> tuple[int, dict[str, str], bytes]:
    """(status, headers in lower case, body); an HTTP error is an answer like another."""
    headers = {"User-Agent": "BoxDeck ACME client"}
    if body is not None:
        headers["Content-Type"] = "application/jose+json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, headers, method=method), timeout=30) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except OSError as e:
        raise AcmeError("No answer from Let's Encrypt: %s" % e)


def _problem(error: Json) -> AcmeError:
    kind = str(error.get("type", "")).rsplit(":", 1)[-1]
    return AcmeError(str(error.get("detail") or kind or "Refused by Let's Encrypt"), kind)


class Client(object):
    """One conversation with Let's Encrypt: each request is signed with the account's key."""

    def __init__(self, directory: str, key: Any) -> None:
        self.key = key
        numbers = key.public_key().public_numbers()
        self.jwk = {"crv": "P-256", "kty": "EC", "x": _b64(numbers.x.to_bytes(32, "big")),
                    "y": _b64(numbers.y.to_bytes(32, "big"))}
        self.kid: str | None = None
        self.nonce: str | None = None
        code, _, raw = _http(directory)
        if code != 200:
            raise AcmeError("Let's Encrypt answered %d" % code)
        self.urls: Json = json.loads(raw)

    def thumbprint(self) -> str:
        return _b64(hashlib.sha256(json.dumps(self.jwk, sort_keys=True, separators=(",", ":")).encode()).digest())

    def _sign(self, url: str, payload: Json | None) -> bytes:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        head: Json = {"alg": "ES256", "nonce": self.nonce, "url": url}
        head.update({"kid": self.kid} if self.kid else {"jwk": self.jwk})
        protected = _b64(json.dumps(head).encode())
        body = "" if payload is None else _b64(json.dumps(payload).encode())  # None: only reads
        r, s = decode_dss_signature(self.key.sign(("%s.%s" % (protected, body)).encode(), ec.ECDSA(hashes.SHA256())))
        signature = _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return json.dumps({"protected": protected, "payload": body, "signature": signature}).encode()

    def post(self, url: str, payload: Json | None = None) -> tuple[dict[str, str], bytes]:
        for _ in range(4):
            if self.nonce is None:
                self.nonce = _http(self.urls["newNonce"], method="HEAD")[1].get("replay-nonce")
            code, headers, raw = _http(url, self._sign(url, payload))
            self.nonce = headers.get("replay-nonce")
            if code < 400:
                return headers, raw
            try:
                error = _problem(json.loads(raw))
            except ValueError:
                error = AcmeError("Let's Encrypt answered %d" % code)
            if error.kind != "badNonce":  # an expired one: sign again with the new one
                raise error
        raise error

    def wait(self, url: str, pending: tuple[str, ...]) -> Json:
        """Asks again until the order or authorization leaves these states."""
        end = time.monotonic() + WAIT_SECONDS
        while True:
            answer: Json = json.loads(self.post(url)[1])
            if answer.get("status") not in pending:
                return answer
            if time.monotonic() > end:
                raise AcmeError("Let's Encrypt took too long to answer")
            time.sleep(POLL_SECONDS)


def _duckdns(name: str, token: str, **params: str) -> None:
    """One DuckDNS update of the name's text record (its address isn't touched). Errors never show
    the request's address: the token is in it."""
    query = urllib.parse.urlencode(dict({"domains": name.split(".")[0], "token": token}, **params))
    try:
        with urllib.request.urlopen(urllib.request.Request(DUCKDNS + "?" + query, headers={"User-Agent": "BoxDeck"}),
                                    timeout=30) as r:
            ok = r.read(200).strip().startswith(b"OK")
    except OSError as e:
        raise AcmeError("No answer from DuckDNS (%s)" % type(e).__name__) from None
    if not ok:
        raise AcmeError("DuckDNS refused: is the token right, and is %s one of that account's names?" % name)


def _prove_by_port(name: str) -> Callable[[str | None], None]:
    return lambda answer: _show_check(None if answer is None else check_certificate(name, answer))


def _prove_by_duckdns(name: str, token: str) -> Callable[[str | None], None]:
    def prove(answer: str | None) -> None:
        if answer is None:
            try:
                _duckdns(name, token, txt="", clear="true")
            except AcmeError as e:  # a leftover record does no harm
                log("acme: the check's DuckDNS record was not removed: %s" % e)
            return
        _duckdns(name, token, txt=_b64(hashlib.sha256(answer.encode()).digest()))
        time.sleep(DNS_SECONDS)
    return prove


def obtain(name: str, kind: str, prove: Callable[[str | None], None], directory: str = LETS_ENCRYPT) -> bytes:
    """Gets a certificate for name; the PEM file's content (private key first). kind: the ACME check
    to pass; prove(key authorization) must make its answer visible, and prove(None) take it back."""
    client = Client(directory, _account_key())
    headers, _ = client.post(client.urls["newAccount"], {"termsOfServiceAgreed": True})
    client.kid = headers["location"]
    headers, raw = client.post(client.urls["newOrder"], {"identifiers": [{"type": "dns", "value": name}]})
    order_url, order = headers["location"], json.loads(raw)
    for url in order["authorizations"]:
        authorization = json.loads(client.post(url)[1])
        if authorization["status"] == "valid":  # checked not long ago
            continue
        challenge = next((c for c in authorization["challenges"] if c["type"] == kind), None)
        if challenge is None:
            raise AcmeError("Let's Encrypt doesn't offer this check for this name")
        try:
            prove("%s.%s" % (challenge["token"], client.thumbprint()))
            client.post(challenge["url"], {})
            authorization = client.wait(url, ("pending", "processing"))
        finally:
            prove(None)
        if authorization["status"] != "valid":
            raise _problem(next((c["error"] for c in authorization["challenges"] if c.get("error")), {}))
    key = _new_key()
    client.post(order["finalize"], {"csr": _b64(_csr(key, name))})
    order = client.wait(order_url, ("pending", "ready", "processing"))
    if order["status"] != "valid":
        raise _problem(order.get("error") or {})
    pem = _key_pem(key) + client.post(order["certificate"])[1]
    validity(pem)  # raises if it isn't a certificate
    return pem


# ---------------------------------------------------------------- serving it


def _options(pem: bytes) -> Any:
    from OpenSSL import crypto
    from twisted.internet import ssl
    key, certs = split_pem(pem)
    loaded = [crypto.load_certificate(crypto.FILETYPE_PEM, c) for c in certs]
    return ssl.CertificateOptions(privateKey=crypto.load_privatekey(crypto.FILETYPE_PEM, key), certificate=loaded[0],
                                  extraCertChain=loaded[1:]).getContext()


def _show_check(pem: bytes | None) -> None:
    """Serves the check's certificate for the name asked for, for the seconds the check lasts."""
    if pem is None:
        _contexts.pop("check", None)
        return
    from OpenSSL import SSL
    context = _options(pem)
    context.set_alpn_select_callback(lambda conn, offered: ALPN if ALPN in offered else SSL.NO_OVERLAPPING_PROTOCOLS)
    _contexts["check"] = context


def pick(connection: Any) -> None:
    """OpenSSL's callback once a visitor has said which name it wants: the certificate for it.
    Any other name, or none, keeps BoxDeck's own certificate."""
    asked = (connection.get_servername() or b"").decode("ascii", "replace").lower()
    context = None
    if asked and asked == STATE["attempt"]:
        context = _contexts.get("check")
    if context is None and asked and asked == STATE["name"]:
        context = _contexts.get("name")
    if context is not None:
        connection.set_context(context)


def _use(name: str, pem: bytes) -> None:
    context, (_, expires) = _options(pem), validity(pem)
    _contexts["name"] = context
    STATE.update(name=name, expires=int(expires))


def start(options: Any) -> None:
    """Called when the HTTPS port opens, with its TLS options: loads the certificate and plans the
    renewals. A certificate that can't be read leaves BoxDeck's own in use, and is asked for again."""
    from .auth import settings
    options.getContext().set_tlsext_servername_callback(pick)
    name = settings()["https_name"]
    if name:
        try:
            with open(CERT, "rb") as f:
                _use(name, f.read())
        except Exception as e:
            log("acme: can't use %s: %s" % (CERT, e))
            STATE.update(name=name, expires=None, error="The certificate could not be read: %s" % e)
    Later(FIRST_CHECK_SECONDS, _tick)


# ---------------------------------------------------------------- asking and renewing


def due() -> bool:
    """Whether the certificate has less than a third of its life left (or can't be read)."""
    if not STATE["name"]:
        return False
    try:
        with open(CERT, "rb") as f:
            begins, ends = validity(f.read())
    except Exception:
        return True
    return time.time() > ends - (ends - begins) / 3


def _tick() -> None:
    try:
        if due():
            from .auth import settings
            request(STATE["name"], settings()["https_check"])
    except Exception as e:
        log("acme: renewal not started: %s" % e)
    Later(CHECK_SECONDS, _tick)


def _explain(e: AcmeError, method: str) -> str:
    if method == "duckdns" and e.kind in ("dns", "unauthorized"):
        return "Let's Encrypt did not find the check's record at DuckDNS: try again in a few minutes (%s)" % e
    if e.kind in ("connection", "tls", "unauthorized"):
        return ("Let's Encrypt could not check the name (%s). Is external TCP port 443 forwarded on the router "
                "to BoxDeck's HTTPS port, and does the name lead to your home?" % e)
    if e.kind == "dns":
        return "Let's Encrypt can't find this name: %s" % e
    if e.kind == "rateLimited":
        return "Let's Encrypt asks to wait before trying again: %s" % e
    return str(e)


def _run(name: str, method: str, token: str, test: bool) -> None:
    """In a thread: the TV interface must not wait for the network."""
    from .auth import save_settings
    try:
        prove = _prove_by_duckdns(name, token) if method == "duckdns" else _prove_by_port(name)
        pem = obtain(name, METHODS[method], prove, STAGING if test else LETS_ENCRYPT)
        if test:
            STATE.update(tested=True)
            log("acme: test passed")
        else:
            _write_private(CERT, pem)
            _use(name, pem)
            if token:
                _write_private(DUCKDNS_TOKEN, token.encode())
            else:
                _remove(DUCKDNS_TOKEN)
            save_settings(https_name=name, https_check=method)
            log("acme: new certificate installed")
    except AcmeError as e:
        STATE.update(error=_explain(e, method))
        log("acme: failed (%s): %s" % (e.kind, e))
    except Exception as e:
        STATE.update(error="%s: %s" % (type(e).__name__, e))
        log("acme: failed: %s" % traceback.format_exc())
    finally:
        STATE.update(busy=False)


def _remove(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)


def request(name: str, method: str = "port", token: str = "", test: bool = False) -> None:
    """Asks for a certificate, in the background: STATE tells how it goes. test: a rehearsal with
    Let's Encrypt's test service; its certificate isn't kept. token: DuckDNS's ("": the saved one)."""
    name = clean_name(name)
    if method not in METHODS:
        raise ValueError("check must be one of: %s" % ", ".join(METHODS))
    if method == "duckdns":
        if not re.fullmatch(r"[^.]+\.duckdns\.org", name):
            raise ValueError("The DuckDNS check needs a DuckDNS name, such as myhome.duckdns.org")
        token = clean_token(token)
    else:
        token = ""
    with _lock:
        if STATE["busy"]:
            raise Busy("A certificate is already being asked for")
        STATE.update(busy=True, attempt=name, error=None, tested=False)
    threading.Thread(target=_run, args=(name, method, token, test), name="boxdeck-acme", daemon=True).start()


def forget() -> None:
    """Back to BoxDeck's own certificate only; no more renewals."""
    from .auth import save_settings
    with _lock:
        if STATE["busy"]:
            raise Busy("A certificate is being asked for: try again in a minute")
        save_settings(https_name="", https_check="port")
        _contexts.pop("name", None)
        STATE.update(name=None, expires=None, attempt=None, error=None, tested=False)
    _remove(CERT)
    _remove(DUCKDNS_TOKEN)
    log("acme: certificate removed")
