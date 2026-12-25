"""The HTTPS certificates on the receiver's other systems (images): the trusted one (acme.py), so the
internet name keeps working whichever system runs, and BoxDeck's own (auth.py), so its fingerprint stays
the same. Given to a new system by its installation, or to those already there from the Security screen.

Private keys are in it: always with the root password, and only ever to this receiver's own systems.
A system that has a certificate for the same name keeps it: it renews it by itself when it runs.

Like slots.py, this module needs nothing of Enigma2: the installation runs in a process of its own."""
from __future__ import annotations
import json
import os

from .slots import Json, _inside, log, others, system_name

FOLDER = "/etc/enigma2"
THERE = "etc/enigma2"  # the same, in another system's folder
SETTINGS = "boxdeck-settings.json"  # auth.py's: the name, and how Let's Encrypt checks it
OWN = ("boxdeck-tls.key", "boxdeck-tls.crt")
CERT = "boxdeck-acme.pem"
ACCOUNT_KEY = "boxdeck-acme.key"
TOKEN = "boxdeck-duckdns.token"


def _read(folder: str, name: str) -> bytes:
    """b"" if it isn't there."""
    try:
        with open(os.path.join(folder, name), "rb") as f:
            return f.read()
    except OSError:
        return b""


def _settings(folder: str) -> Json:
    try:
        data = json.loads(_read(folder, SETTINGS))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _name(folder: str) -> str:
    """The internet name a system has a trusted certificate for; "" if none."""
    return str(_settings(folder).get("https_name") or "") if _read(folder, CERT) else ""


def _write(root: str, name: str, data: bytes) -> None:
    """At once, for root only; never through a link."""
    path = _inside(root, THERE + "/" + name)
    tmp = path + ".boxdeck"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        os.unlink(tmp)
        raise


def copy_to(root: str) -> bool:
    """This system's certificates to another one; False if there is nothing to give, or it has them."""
    there, name = os.path.join(root, THERE), _name(FOLDER)
    files = {n: _read(FOLDER, n) for n in OWN}
    if not all(files.values()) or files == {n: _read(there, n) for n in OWN}:
        files = {}
    trusted = bool(name) and _name(there) != name
    if trusted:
        settings = _settings(FOLDER)
        files.update({n: _read(FOLDER, n) for n in (ACCOUNT_KEY, TOKEN, CERT)})
        files[SETTINGS] = json.dumps(dict(_settings(there), https_name=name, https_check=settings.get("https_check") or "port"),
                                     indent=1).encode()  # last: only then is the certificate used
    if not files:
        return False
    if not os.path.isdir(there):
        os.mkdir(_inside(root, THERE), 0o755)
    for n, data in files.items():
        if data:
            _write(root, n, data)
    return True


def has(root: str) -> bool:
    """Whether another system has a trusted certificate for this one's name."""
    name = _name(FOLDER)
    return bool(name) and _name(os.path.join(root, THERE)) == name


def install() -> list[Json]:
    """On every other system; one that fails doesn't stop the rest: [{"name", "done": bool (False: nothing
    to do), "error"}]."""
    if not _name(FOLDER):
        raise ValueError("This system has no trusted certificate")
    out: list[Json] = []
    with others() as systems:
        for folder, root in systems:
            result: Json = {"name": system_name(root, folder), "done": False, "error": None}
            try:
                result["done"] = not has(root) and copy_to(root)
                if result["done"]:
                    log("certificate: copied to %s" % result["name"])
            except (OSError, ValueError) as e:
                result["error"] = str(e)
                log("certificate: %s: %s" % (result["name"], e))
            out.append(result)
    return out
