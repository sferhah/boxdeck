"""The SSH keys that may log in to the box as root, without its password: ~root/.ssh/authorized_keys,
which its SSH server (Dropbear) reads. The Security screen lists, adds and removes them.

A key is full access to the box, and changing the root password doesn't end it: adding or removing one
always needs the root password (auth.confirm), even inside the home network.
Lines BoxDeck doesn't understand (comments, other kinds of keys) are kept as they are.

Receivers that hold several systems (images) in folders of one partition (linuxrootfs1, 2...: multiboot)
can have a key on all of them: each has its own authorized_keys. The partition is mounted a second time
for the moment it takes, since a running system only sees its own folder."""
from __future__ import annotations
import base64
import binascii
import hashlib
import os
import re
import stat
import struct
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

from .core import Json, log

SSH_DIR = os.path.expanduser("~root/.ssh")
CMDLINE = "/proc/cmdline"  # tells which partition and folder the running system started from
CURVES = {"ecdsa-sha2-nistp256": (b"nistp256", 65), "ecdsa-sha2-nistp384": (b"nistp384", 97),
          "ecdsa-sha2-nistp521": (b"nistp521", 133)}  # the curve's name, and its points' length
TYPES = ["ssh-ed25519", "ssh-rsa"] + list(CURVES)
MIN_RSA_BITS = 2048


def _path(folder: str | None = None) -> str:
    """folder: another system's .ssh; None: this one's."""
    return os.path.join(folder or SSH_DIR, "authorized_keys")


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


def _read(folder: str | None = None) -> list[str]:
    try:
        with open(_path(folder), encoding="utf-8", errors="surrogateescape", newline="") as f:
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


def _write(lines: list[str], ssh_dir: str | None = None) -> None:
    """The whole file, put in place at once. Dropbear ignores it if others may write to it, to its
    folder or to root's home: those rights are taken away."""
    ssh_dir = ssh_dir or SSH_DIR
    os.makedirs(ssh_dir, mode=0o700, exist_ok=True)
    for folder in (os.path.dirname(ssh_dir), ssh_dir):
        mode = stat.S_IMODE(os.stat(folder).st_mode)
        if mode & 0o022:
            os.chmod(folder, mode & ~0o022)
            log("ssh keys: only root may write to %s now (the SSH server asks for it)" % folder)
    tmp = _path(ssh_dir) + ".boxdeck"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write("".join(l + "\n" for l in lines))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _path(ssh_dir))
    except OSError:
        os.unlink(tmp)
        raise


def _mark(line: str) -> str | None:
    """The fingerprint of the key on this line, if there is one."""
    key = _describe(line)
    return str(key["fingerprint"]) if key else None


def add(text: str) -> None:
    kind, blob, name = parse(text)
    mark = _fingerprint(blob)
    lines = _read()
    if mark in map(_mark, lines):
        raise ValueError("This key is already there")
    _write(lines + [" ".join(filter(None, (kind, base64.b64encode(blob).decode(), name)))])
    log("ssh keys: added %s %s" % (mark, name))


def remove(fingerprint: str) -> None:
    lines = _read()
    kept = [l for l in lines if _mark(l) != fingerprint]
    if len(kept) == len(lines):
        raise ValueError("No such key: reload the page")
    _write(kept)
    log("ssh keys: removed %s" % fingerprint)


# ---------------------------------------------------------------- the receiver's other systems

def _place() -> tuple[str, str, str] | None:
    """(partition, file system, folder) the running system started from; None if it has a partition of
    its own (one system, or a kind of multiboot BoxDeck doesn't know)."""
    try:
        with open(CMDLINE) as f:
            args = dict(w.split("=", 1) for w in f.read().split() if "=" in w)
    except OSError:
        return None
    device, folder = args.get("root", ""), args.get("rootsubdir", "")
    if not device.startswith("/dev/") or not re.match(r"^[A-Za-z0-9_-]*[A-Za-z_-]\d+$", folder):
        return None
    return device, args.get("rootfstype", "ext4"), folder


def _mount(device: str, kind: str, where: str) -> None:
    run = subprocess.run(["mount", "-t", kind, device, where], capture_output=True, timeout=20)
    if run.returncode:
        raise OSError("The receiver's other systems can't be opened: %s" % run.stderr.decode("utf-8", "replace").strip()[:200])


def _unmount(where: str) -> None:
    for how in ([], ["-l"]):  # -l: let go of it as soon as nothing uses it
        if subprocess.run(["umount"] + how + [where], capture_output=True, timeout=20).returncode == 0:
            return
    log("ssh keys: %s stays mounted" % where)


@contextmanager
def _others() -> Iterator[list[tuple[str, str]]]:
    """The other systems: [(folder's name, its path while this lasts)]."""
    place = _place()
    if place is None:
        yield []
        return
    device, kind, mine = place
    where = tempfile.mkdtemp(prefix="boxdeck-images-")
    try:
        _mount(device, kind, where)
        try:
            alike = re.compile(re.escape(mine.rstrip("0123456789")) + r"\d+$")
            names = sorted((n for n in os.listdir(where) if n != mine and alike.match(n)), key=lambda n: (len(n), n))
            yield [(n, os.path.join(where, n)) for n in names if os.path.isfile(os.path.join(where, n, "usr/bin/enigma2"))]
        finally:
            _unmount(where)
    finally:
        try:
            os.rmdir(where)  # only ever an empty folder
        except OSError:
            pass


def _facts(path: str) -> dict[str, str]:
    """A file of name=value lines."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            pairs = [l.strip().split("=", 1) for l in f if "=" in l]
    except OSError:
        return {}
    return {k: v.strip("'\"") for k, v in pairs}


def _system_name(root: str, folder: str) -> str:
    """"OpenPLi 9.2", or its folder's name."""
    info, old = _facts(os.path.join(root, "usr/lib/enigma.info")), _facts(os.path.join(root, "etc/image-version"))
    name = info.get("displaydistro") or info.get("distro") or old.get("distro") or ""
    version = info.get("imageversion") or old.get("imageversion") or old.get("version") or ""
    return ("%s %s" % (name, version)).strip()[:60] if name else folder


def _ssh_dir(root: str) -> str:
    """The .ssh folder of the system in root. ValueError if a link leads out of that system: followed
    from here, it would change this one."""
    home = "/home/root"
    try:
        with open(os.path.join(root, "etc/passwd"), encoding="utf-8", errors="replace") as f:
            for line in f:
                words = line.split(":")
                if words[0] == "root" and len(words) > 5 and words[5].startswith("/"):
                    home = words[5]
    except OSError:
        pass
    folder = os.path.join(root, home.strip("/"), ".ssh")
    if not os.path.isdir(os.path.dirname(folder)):
        raise ValueError("root's home folder is missing")
    real = os.path.realpath(root) + os.sep
    for path in (folder, _path(folder)):
        if not os.path.realpath(path).startswith(real):
            raise ValueError("its SSH folder is a link to somewhere else")
    return folder


def images() -> list[Json]:
    """The other systems and the keys each has: {"id", "name", "keys": [fingerprints], "error"}."""
    out: list[Json] = []
    with _others() as systems:
        for folder, root in systems:
            found: Json = {"id": folder, "name": _system_name(root, folder), "keys": [], "error": None}
            try:
                found["keys"] = [m for m in map(_mark, _read(_ssh_dir(root))) if m]
            except (OSError, ValueError) as e:
                found["error"] = str(e)
            out.append(found)
    return out


def _on_others(what: str, fingerprint: str, line: str = "") -> list[Json]:
    """Put a key's line on every other system ("added"), or take the key off ("removed"). One that fails
    doesn't stop the rest: [{"name", "done": bool (False: nothing to do), "error"}]."""
    out: list[Json] = []
    with _others() as systems:
        for folder, root in systems:
            result: Json = {"name": _system_name(root, folder), "done": False, "error": None}
            try:
                ssh_dir = _ssh_dir(root)
                lines = _read(ssh_dir)
                there = fingerprint in map(_mark, lines)
                if there != (what == "added"):
                    _write([l for l in lines if _mark(l) != fingerprint] if there else lines + [line], ssh_dir)
                    result["done"] = True
                    log("ssh keys: %s %s on %s" % (what, fingerprint, result["name"]))
            except (OSError, ValueError) as e:
                result["error"] = str(e)
                log("ssh keys: %s: %s" % (result["name"], e))
            out.append(result)
    return out


def install(fingerprint: str) -> list[Json]:
    """Copy one of this system's keys to the others: its line as it is, with any options written by hand
    (they may limit what the key can do)."""
    line = next((l for l in _read() if _mark(l) == fingerprint), None)
    if line is None:
        raise ValueError("No such key: reload the page")
    return _on_others("added", fingerprint, line)


def remove_elsewhere(fingerprint: str) -> list[Json]:
    return _on_others("removed", fingerprint)


def fingerprint_of(text: str) -> str:
    """Of a public key as pasted."""
    return _fingerprint(parse(text)[1])
