"""The SSH keys that may log in to the box as root, without its password: ~root/.ssh/authorized_keys,
which its SSH server (Dropbear) reads. The Security screen lists, adds and removes them.

A key is full access to the box, and changing the root password doesn't end it: adding or removing one
always needs the root password (auth.confirm), even inside the home network.
Lines BoxDeck doesn't understand (comments, other kinds of keys) are kept as they are."""
from __future__ import annotations
import base64
import binascii
import hashlib
import os
import stat
import struct

from .core import Json, log

SSH_DIR = os.path.expanduser("~root/.ssh")
CURVES = {"ecdsa-sha2-nistp256": (b"nistp256", 65), "ecdsa-sha2-nistp384": (b"nistp384", 97),
          "ecdsa-sha2-nistp521": (b"nistp521", 133)}  # the curve's name, and its points' length
TYPES = ["ssh-ed25519", "ssh-rsa"] + list(CURVES)
MIN_RSA_BITS = 2048


def _path() -> str:
    return os.path.join(SSH_DIR, "authorized_keys")


def _fields(blob: bytes) -> list[bytes]:
    """The length-prefixed fields a public key is made of; ValueError if they don't fill it exactly."""
    out, at = [], 0
    while at < len(blob):
        if at + 4 > len(blob):
            raise ValueError("cut short")
        size = struct.unpack(">I", blob[at:at + 4])[0]
        if at + 4 + size > len(blob):
            raise ValueError("cut short")
        out.append(blob[at + 4:at + 4 + size])
        at += 4 + size
    return out


def _fingerprint(blob: bytes) -> str:
    """As ssh-keygen -l shows it."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).rstrip(b"=").decode()


def _check(kind: str, blob: bytes) -> None:
    """ValueError unless blob is a whole public key of this kind."""
    try:
        f = _fields(blob)
        if f[0] != kind.encode():
            raise ValueError("another kind inside")
        if kind == "ssh-ed25519":
            good = len(f) == 2 and len(f[1]) == 32
        elif kind == "ssh-rsa":
            good = len(f) == 3 and len(f[1]) > 0
        else:
            curve, size = CURVES[kind]
            good = len(f) == 3 and f[1] == curve and len(f[2]) == size and f[2][:1] == b"\x04"
    except (ValueError, IndexError):
        good = False
    if not good:
        raise ValueError("This key is damaged or incomplete: copy the whole line of the .pub file")
    if kind == "ssh-rsa" and int.from_bytes(f[2], "big").bit_length() < MIN_RSA_BITS:
        raise ValueError("This RSA key is too short (%d bits at least): make an ed25519 one" % MIN_RSA_BITS)


def parse(text: str) -> tuple[str, bytes, str]:
    """(kind, key, name) of a public key as pasted: the one line of a .pub file."""
    if "PRIVATE KEY" in text or "PuTTY-User-Key-File" in text:
        raise ValueError("That is the private key: keep it to yourself, and paste the public one (the .pub file)")
    if "BEGIN SSH2 PUBLIC KEY" in text:
        raise ValueError("Paste the key in OpenSSH's format: one line starting with ssh-ed25519 or ssh-rsa")
    lines = [l for l in text.strip().splitlines() if l.strip()]
    if len(lines) != 1:
        raise ValueError("Paste one public key: the one line of the .pub file")
    words = lines[0].split(None, 2)
    if len(words) < 2 or words[0] not in TYPES:
        raise ValueError("Not a public key BoxDeck knows: it starts with one of %s" % ", ".join(TYPES))
    try:
        blob = base64.b64decode(words[1], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("This key is damaged or incomplete: copy the whole line of the .pub file") from None
    _check(words[0], blob)
    name = "".join(c for c in (words[2] if len(words) > 2 else "") if c.isprintable()).strip()[:100]
    return words[0], blob, name


def _read() -> list[str]:
    try:
        with open(_path(), encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


def _describe(line: str) -> Json | None:
    """A line of the file as the screen shows it, or None (comment, or not a key we know). It may
    start with options (command="..."), written by hand."""
    if line.lstrip().startswith("#"):
        return None
    words = line.split()
    for i, word in enumerate(words[:-1]):
        if word in TYPES:
            try:
                blob = base64.b64decode(words[i + 1], validate=True)
            except (binascii.Error, ValueError):
                return None
            name = " ".join(words[i + 2:]).encode("utf-8", "replace").decode("utf-8")
            return {"type": word, "name": name, "fingerprint": _fingerprint(blob)}
    return None


def keys() -> list[Json]:
    try:
        return [k for k in map(_describe, _read()) if k]
    except OSError as e:
        log("ssh keys: can't read %s: %s" % (_path(), e))
        return []


def _write(lines: list[str]) -> None:
    """The whole file, put in place at once. Dropbear ignores it if others may write to it, to its
    folder or to root's home: those rights are taken away."""
    os.makedirs(SSH_DIR, mode=0o700, exist_ok=True)
    for folder in (os.path.dirname(SSH_DIR), SSH_DIR):
        mode = stat.S_IMODE(os.stat(folder).st_mode)
        if mode & 0o022:
            os.chmod(folder, mode & ~0o022)
            log("ssh keys: only root may write to %s now (the SSH server asks for it)" % folder)
    tmp = _path() + ".boxdeck"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write("".join(l + "\n" for l in lines))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _path())
    except OSError:
        os.unlink(tmp)
        raise


def add(text: str) -> None:
    kind, blob, name = parse(text)
    mark = _fingerprint(blob)
    lines = _read()
    if any(k and k["fingerprint"] == mark for k in map(_describe, lines)):
        raise ValueError("This key is already there")
    _write(lines + [" ".join(filter(None, (kind, base64.b64encode(blob).decode(), name)))])
    log("ssh keys: added %s %s" % (mark, name))


def remove(fingerprint: str) -> None:
    lines = _read()
    kept = [l for l in lines if (_describe(l) or {}).get("fingerprint") != fingerprint]
    if len(kept) == len(lines):
        raise ValueError("No such key: reload the page")
    _write(kept)
    log("ssh keys: removed %s" % fingerprint)
