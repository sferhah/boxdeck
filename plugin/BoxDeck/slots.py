"""The receiver's systems (images), where it holds several (multiboot), and changing them: which one
starts next, removing one, installing one.

The kind BoxDeck knows: every system is a folder (linuxrootfs1, 2...) of one partition, its kernel a
partition of its own, and the files STARTUP_LINUX_1, 2... of the boot partition say how to start each.
The file STARTUP is a copy of the one the receiver starts. The systems' partition is mounted a second
time for the moment it takes, since a running system only sees its own folder.

This module needs nothing of Enigma2: the slow work (download, check, delete, unpack) runs in a process
of its own, started by images.py: python3 -m BoxDeck.slots '{"do": "install", ...}'. It prints what it
does; lines starting with @ are for images.py ("@step TEXT", "@progress PERCENT", "@error TEXT",
"@committed": from here on it can't be cancelled, "@done TEXT").

Nothing is deleted or written before the new image was read to its end, its checksums, receiver model and
size checked, and the target found to be neither the running system nor the next to start. Where there is
room, the new system is unpacked beside the old one first."""
from __future__ import annotations
import bz2
import json
import os
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import IO, Any

Json = dict[str, Any]

CMDLINE = "/proc/cmdline"  # tells which partition and folder the running system started from
BOOT = "/boot"
BOOT_PARTITION = "bootoptions"  # the boot partition's name, for systems that don't mount it
SYS_BLOCK = "/sys/class/block"
MEMINFO = "/proc/meminfo"
PROC = "/proc"
SHADOW = "/etc/shadow"  # the running system's passwords, as hashes
WORK = "/tmp/boxdeck-image"  # the image file while it is checked and unpacked
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_PLACE = "usr/lib/enigma2/python/Plugins/Extensions/BoxDeck"
UNFINISHED = "boxdeck-unfinished"  # in a system's folder while it is being removed or installed
STAGE = "boxdeck-new"  # beside the systems' folders: where a new one is unpacked
RETURN = "etc/init.d/boxdeck-return"  # in a system started for a try: goes back to the one before
RETURN_FILES = {RETURN: None, RETURN + "-early": None, "etc/rc3.d/S99boxdeck-return": "../init.d/boxdeck-return",
                "etc/rcS.d/S39boxdeck-return": "../init.d/boxdeck-return-early"}  # path: what a link points to
KERNEL_FILE, SYSTEM_FILE = "uImage", "rootfs.tar.bz2"
UIMAGE_MAGIC = 0x27051956
MB = 1 << 20
SPARE = 100 * MB  # room left on the partition after an installation
SPARE_MEMORY = 250 * MB  # and in memory (/tmp is in memory) while the image file is there
MAX_FILE = 1500 * MB
SECTOR = 512


class Failed(ValueError):
    """Can't be done, with a reason to show (the API answers 400 with it)."""


class Cancelled(Exception):
    pass


def log(msg: str) -> None:
    print("[BoxDeck] %s" % msg)


# ---------------------------------------------------------------- where the systems are

def place() -> tuple[str, str, str] | None:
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


def mount(device: str, kind: str, where: str) -> None:
    run = subprocess.run(["mount", "-t", kind, device, where], capture_output=True, timeout=20)
    if run.returncode:
        raise OSError("The receiver's other systems can't be opened: %s" % run.stderr.decode("utf-8", "replace").strip()[:200])


def unmount(where: str) -> None:
    for how in ([], ["-l"]):  # -l: let go of it as soon as nothing uses it
        if subprocess.run(["umount"] + how + [where], capture_output=True, timeout=60).returncode == 0:
            return
    log("systems: %s stays mounted" % where)


@contextmanager
def mounted(device: str, kind: str) -> Iterator[str]:
    """A partition's files, in a folder of their own while this lasts."""
    where = tempfile.mkdtemp(prefix="boxdeck-images-")
    try:
        mount(device, kind, where)
        try:
            yield where
        finally:
            unmount(where)
    finally:
        try:
            os.rmdir(where)  # only ever an empty folder
        except OSError:
            pass


def _alike(mine: str) -> re.Pattern[str]:
    """Matches the names of the systems' folders: linuxrootfs1, 2... beside linuxrootfs2."""
    return re.compile(re.escape(mine.rstrip("0123456789")) + r"\d+$")


def is_system(root: str) -> bool:
    return os.path.isfile(os.path.join(root, "usr/bin/enigma2")) and not os.path.lexists(os.path.join(root, UNFINISHED))


@contextmanager
def others() -> Iterator[list[tuple[str, str]]]:
    """The other systems: [(folder's name, its path while this lasts)]."""
    here = place()
    if here is None:
        yield []
        return
    device, kind, mine = here
    with mounted(device, kind) as where:
        names = sorted((n for n in os.listdir(where) if n != mine and _alike(mine).match(n)), key=lambda n: (len(n), n))
        yield [(n, os.path.join(where, n)) for n in names if is_system(os.path.join(where, n))]


def facts(path: str) -> dict[str, str]:
    """A file of name=value lines."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return _pairs(f.read())
    except OSError:
        return {}


def _pairs(text: str) -> dict[str, str]:
    return {k: v.strip("'\"") for k, v in (l.strip().split("=", 1) for l in text.splitlines() if "=" in l)}


def _name_of(info: dict[str, str], old: dict[str, str], otherwise: str) -> str:
    name = info.get("displaydistro") or info.get("distro") or old.get("distro") or ""
    version = info.get("imageversion") or old.get("imageversion") or old.get("version") or ""
    return ("%s %s" % (name, version)).strip()[:60] if name else otherwise


def system_name(root: str, folder: str) -> str:
    """"OpenPLi 9.2", or its folder's name."""
    return _name_of(facts(os.path.join(root, "usr/lib/enigma.info")), facts(os.path.join(root, "etc/image-version")), folder)


def _models(info: dict[str, str]) -> set[str]:
    """What an image calls the receiver it is made for."""
    return {info[k].strip().lower() for k in ("machinebuild", "model", "imagedir") if info.get(k, "").strip()}


# ---------------------------------------------------------------- how each one starts

@contextmanager
def boot() -> Iterator[str]:
    """The boot partition's folder; mounted for the moment if this system doesn't."""
    if os.path.isfile(os.path.join(BOOT, "STARTUP")):
        yield BOOT
        return
    with mounted(boot_device(), "vfat") as where:
        yield where


def boot_device() -> str:
    for name in sorted(os.listdir(SYS_BLOCK)) if os.path.isdir(SYS_BLOCK) else []:
        if facts(os.path.join(SYS_BLOCK, name, "uevent")).get("PARTNAME") == BOOT_PARTITION:
            return "/dev/" + name
    raise Failed("The receiver's boot partition was not found")


def _entry(path: str) -> Json:
    """What a STARTUP file says: {"file", "root", "folder", "kernel", "first", "sectors"}."""
    try:
        with open(path, encoding="latin-1") as f:
            text = f.read()
    except OSError:
        text = ""
    args = dict(w.split("=", 1) for w in re.sub(r"^\w+=(?=\w+=)", "", text, flags=re.M).split() if "=" in w)
    read = re.search(r"mmc read \d+ 0x[0-9A-Fa-f]+ 0x([0-9A-Fa-f]+) 0x([0-9A-Fa-f]+)", text)
    return {"file": os.path.basename(path), "root": args.get("root", ""), "folder": args.get("rootsubdir", ""),
            "kernel": args.get("kernel", ""), "first": int(read.group(1), 16) if read else -1,
            "sectors": int(read.group(2), 16) if read else 0}


def _entries(where: str, device: str) -> dict[str, Json]:
    """{folder: its STARTUP_LINUX_ file} of the systems on this partition."""
    out: dict[str, Json] = {}
    for name in sorted(os.listdir(where)):
        if re.match(r"^STARTUP_LINUX_\d+$", name):
            e = _entry(os.path.join(where, name))
            if e["root"] == device and e["folder"] and e["folder"] not in out:
                out[e["folder"]] = e
    return out


def _number(path: str) -> int:
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return -1


def _is_block(path: str) -> bool:
    try:
        return stat.S_ISBLK(os.stat(path).st_mode)
    except OSError:
        return False


def _kernel_trouble(e: Json, entries: dict[str, Json]) -> str | None:
    """Why BoxDeck won't write this system's kernel, or None: the partition named must be the very one
    the receiver reads at start, and no other system's."""
    device = str(e["kernel"])
    if not re.match(r"^/dev/\w+$", device) or not _is_block(device):
        return "its kernel has no partition of its own"
    about = os.path.join(SYS_BLOCK, os.path.basename(device))
    if e["first"] < 0 or _number(os.path.join(about, "start")) != e["first"]:
        return "its kernel's partition isn't the one read at start"
    if not 0 < _number(os.path.join(about, "size")) <= e["sectors"]:
        return "its kernel's partition is larger than what is read at start"
    if [x["kernel"] for x in entries.values()].count(device) != 1:
        return "it shares its kernel's partition with another system"
    return None


def kernel_size(data: bytes, whole: bool = True) -> int:
    """The length of the kernel (a U-Boot uImage) data starts with; Failed unless it is intact."""
    if len(data) < 64:
        raise Failed("the kernel is cut short")
    magic, crc, _, size, _, _, body_crc = struct.unpack(">7I", data[:28])
    if magic != UIMAGE_MAGIC or zlib.crc32(data[:4] + b"\0" * 4 + data[8:64]) != crc:
        raise Failed("the kernel isn't one this receiver can start")
    end = 64 + int(size)
    if whole and (len(data) < end or zlib.crc32(data[64:end]) != body_crc):
        raise Failed("the kernel is damaged")
    return end


def _read_kernel(device: str) -> bytes:
    """The kernel in a partition, checked."""
    try:
        with open(device, "rb") as f:
            head = f.read(64)
            data = head + f.read(min(kernel_size(head, whole=False), 64 * MB) - 64)
    except OSError as e:
        raise Failed("its kernel can't be read (%s)" % e) from None
    kernel_size(data)
    return data


def _returns_to(root: str) -> str | None:
    """The STARTUP_LINUX_ file a system's return script starts next, if it has the script."""
    try:
        with open(os.path.join(root, RETURN), encoding="utf-8", errors="replace") as f:
            found = re.search(r"STARTUP_LINUX_\d+", f.read())
    except OSError:
        return None
    return found.group(0) if found else None


def _free(where: str) -> tuple[int, int]:
    s = os.statvfs(where)
    return s.f_bavail * s.f_frsize, s.f_blocks * s.f_frsize


class Layout(object):
    """The systems as they are, while their partition and the boot partition are at hand."""

    def __init__(self, where: str, boot_folder: str, device: str, mine: str) -> None:
        self.where, self.boot, self.mine = where, boot_folder, mine
        self.entries = _entries(boot_folder, device)
        following = _entry(os.path.join(boot_folder, "STARTUP"))
        self.next = str(following["folder"]) if following["root"] == device else None

    def path(self, folder: str) -> str:
        return os.path.join(self.where, folder)

    def state(self, folder: str) -> str:
        """"system", "unfinished" (an installation or removal that didn't end), "empty" or "unknown"."""
        root = self.path(folder)
        if os.path.islink(root) or os.path.isfile(root):
            return "unknown"
        if not os.path.isdir(root) or not os.listdir(root):
            return "empty"
        if os.path.lexists(os.path.join(root, UNFINISHED)):
            return "unfinished"
        return "system" if is_system(root) else "unknown"

    def name(self, folder: str) -> str:
        return system_name(self.path(folder), folder)

    def why_not_change(self, folder: str) -> str | None:
        """Why this system can't be removed or replaced, or None."""
        if folder not in self.entries or not _alike(self.mine).match(folder):
            return "it isn't one of the receiver's places for a system"
        if folder == self.mine:
            return "it is the running system"
        if self.next is None:
            return "BoxDeck can't tell which system starts next"
        if folder == self.next:
            return "it is the next system to start"
        if self.mine not in self.entries:
            return "BoxDeck can't tell how the running system starts"
        if self.state(folder) == "unknown":
            return "its folder holds something BoxDeck doesn't know"
        return _kernel_trouble(self.entries[folder], self.entries)

    def models(self) -> set[str]:
        """What the installed images call this receiver."""
        found: set[str] = set()
        for folder in self.entries:
            if self.state(folder) == "system":
                found |= _models(facts(os.path.join(self.path(folder), "usr/lib/enigma.info")))
        return found


@contextmanager
def layout() -> Iterator[Layout]:
    here = place()
    if here is None:
        raise Failed("This receiver holds one system, or several in a way BoxDeck doesn't know")
    device, kind, mine = here
    with boot() as boot_folder, mounted(device, kind) as where:
        found = Layout(where, boot_folder, device, mine)
        if not found.entries:
            raise Failed("This receiver starts its systems in a way BoxDeck doesn't know")
        yield found


def summary() -> Json:
    """For the Images screen. Failed where this kind of multiboot isn't there."""
    with layout() as l:
        by_file = {str(e["file"]): folder for folder, e in l.entries.items()}
        slots: list[Json] = []
        for folder in sorted(l.entries, key=lambda n: (len(n), n)):
            state = l.state(folder)
            back = by_file.get(_returns_to(l.path(folder)) or "") if state == "system" else None
            slots.append({"id": folder, "state": state, "name": l.name(folder) if state == "system" else None,
                          "running": folder == l.mine, "next": folder == l.next,
                          "locked": l.why_not_change(folder),
                          "returns_to": l.name(back) if back and back != folder else None,
                          "boxdeck": os.path.isfile(os.path.join(l.path(folder), PLUGIN_PLACE, "plugin.py"))})
        free, total = _free(l.where)
        return {"slots": slots, "free": free, "total": total, "models": sorted(l.models())}


def size_of(root: str) -> int:
    run = subprocess.run(["du", "-skx", root], capture_output=True, timeout=120)
    words = run.stdout.split()
    if not words:
        raise Failed("The size of %s can't be read" % os.path.basename(root))
    return int(words[0]) * 1024


def sizes() -> dict[str, int]:
    """The room each system takes; slow the first time (several seconds)."""
    with layout() as l:
        return {folder: size_of(l.path(folder)) for folder in l.entries if l.state(folder) in ("system", "unfinished")}


# ---------------------------------------------------------------- starting another one

def _set_next(l: Layout, folder: str) -> None:
    """Make STARTUP the copy of this system's file, checked; as before if it can't be written."""
    target = os.path.join(l.boot, "STARTUP")
    with open(os.path.join(l.boot, str(l.entries[folder]["file"])), "rb") as f:
        wanted = f.read()
    with open(target, "rb") as f:
        before = f.read()

    def write(data: bytes) -> bool:
        try:
            with open(target, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            with open(target, "rb") as back:
                return back.read() == data
        except OSError as e:
            log("images: STARTUP: %s" % e)
            return False
    if not write(wanted):
        raise Failed("The next system to start could not be changed%s" % ("" if write(before) else
                     ", and the file STARTUP of the boot partition is damaged: copy STARTUP_LINUX_... over it before any restart"))


def _drop_return(root: str) -> None:
    for path in RETURN_FILES:
        if os.path.lexists(os.path.join(root, path)):
            os.unlink(os.path.join(root, path))


def _stop_return() -> None:
    """End the running system's return script: deleted, it would still watch the network and go back."""
    for pid in filter(str.isdigit, os.listdir(PROC)):
        try:
            with open(os.path.join(PROC, pid, "cmdline"), "rb") as f:
                words = f.read().decode("utf-8", "replace").rstrip("\0").split("\0")
            if words[-1] == "start" and any(w.endswith("boxdeck-return") for w in words):
                os.kill(int(pid), signal.SIGTERM)
        except OSError:  # it ended meanwhile
            pass


def keep(folder: str) -> str:
    """The running system was started for a try: stay with it. Gives its name."""
    with layout() as l:
        if folder != l.mine or folder not in l.entries:
            raise Failed("No such system: reload the page")
        _set_next(l, folder)  # its script made the other one the next at each start
        _drop_return(l.path(folder))
        _stop_return()
        log("images: %s is kept: it no longer goes back" % folder)
        return l.name(folder)


def _inside(root: str, path: str) -> str:
    """The path of a file to write in another system; Failed if a link leads out of that system:
    followed from here, it would change this one."""
    full = os.path.join(root, path)
    real = os.path.realpath(root) + os.sep
    if not (os.path.realpath(os.path.dirname(full)) + os.sep).startswith(real):
        raise Failed("%s of that system is a link to somewhere else" % os.path.dirname(path))
    return full


def _put_return(l: Layout, folder: str) -> None:
    """Have a system go back to the running one: at its next restart, and by itself without network."""
    root, home = l.path(folder), l.entries.get(l.mine)
    if home is None:
        raise Failed("BoxDeck can't tell how the running system starts, so it can't be returned to")
    missing = [d for d in ("etc/init.d", "etc/rc3.d", "etc/rcS.d") if not os.path.isdir(os.path.join(root, d))]
    if missing:
        raise Failed("That system starts in a way BoxDeck doesn't know (no %s), so it can't be made to come back" % missing[0])
    with open(os.path.join(PLUGIN_DIR, "return.sh"), encoding="utf-8") as f:
        text = f.read()
    for mark, value in (("@FILE@", str(home["file"])), ("@DEVICE@", boot_device()),
                        ("@NAME@", re.sub(r"[^\w .+~-]", "", l.name(l.mine)) or "the other system")):
        text = text.replace(mark, value)
    _drop_return(root)
    for path, link in RETURN_FILES.items():
        full = _inside(root, path)
        if link:
            os.symlink(link, full)
            continue
        with open(full, "w", encoding="utf-8", newline="\n") as f:
            f.write(text if path == RETURN else "#!/bin/sh\n/etc/init.d/boxdeck-return prepare\nexit 0\n")
        os.chmod(full, 0o755)


def prepare_start(folder: str, back: bool) -> str:
    """Make a system the next to start (the restart itself is images.py's). back: it returns to the
    running one at its own next restart, or by itself without network. Gives its name."""
    with layout() as l:
        if folder not in l.entries:
            raise Failed("No such system: reload the page")
        if folder == l.mine:
            raise Failed("It is the running system")
        if l.state(folder) != "system":
            raise Failed("There is no complete system there")
        name = l.name(folder)
        try:
            _read_kernel(str(l.entries[folder]["kernel"]))
        except Failed as e:
            raise Failed("%s would not start: %s" % (name, e)) from None
        if back:
            _put_return(l, folder)
        else:
            _drop_return(l.path(folder))
        _set_next(l, folder)
        log("images: next start: %s (%s), %s" % (name, folder, "coming back" if back else "to stay"))
        return name


# ---------------------------------------------------------------- the image file

def _say(kind: str, text: object = "") -> None:
    print(("@%s %s" % (kind, text)).rstrip(), flush=True)


class Progress(object):
    """Moves the progress from one percentage to another as something of a known size advances; stops
    the work when the page asked for it (the file flag appears), until commit()."""

    def __init__(self, flag: str | None) -> None:
        self.flag = flag
        self.first, self.last, self.total = 0.0, 0.0, 1
        self.shown = -1.0

    def step(self, text: str, first: float, last: float, total: int = 1) -> None:
        self.check()
        self.first, self.last, self.total, self.shown = first, last, max(1, total), -1.0
        _say("step", text)
        self.at(0)

    def at(self, done: int) -> None:
        now = self.first + (self.last - self.first) * min(1.0, done / self.total)
        if now - self.shown >= 0.5:
            self.shown = now
            self.check()
            _say("progress", "%.1f" % now)

    def check(self) -> None:
        if self.flag and os.path.exists(self.flag):
            raise Cancelled()

    def commit(self) -> None:
        """The last moment to stop."""
        self.check()
        self.flag = None
        _say("committed")


def room_for(size: int) -> None:
    """Failed unless an image file of this size fits in /tmp and in the memory it is made of."""
    if size > MAX_FILE:
        raise Failed("This file is too big to be an image")
    free = _free(os.path.dirname(WORK))[0]
    found = re.search(r"^MemAvailable:\s+(\d+) kB", _text(MEMINFO), re.M)
    if found:
        free = min(free, int(found.group(1)) * 1024 - SPARE_MEMORY)
    if size > free:
        raise Failed("The image file (%d MB) doesn't fit in the receiver's memory: %d MB free" % (size // MB, max(0, free) // MB))


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def download(url: str, target: str, progress: Progress) -> None:
    if not re.match(r"^https?://", url, re.I):
        raise Failed("The address must start with https:// or http://")
    try:
        ask = urllib.request.Request(url, headers={"User-Agent": "BoxDeck"})
        with urllib.request.urlopen(ask, timeout=30) as answer, open(target, "wb") as out:
            size = int(answer.headers.get("Content-Length") or 0)
            room_for(size)
            progress.step("Downloading the image (%s)" % ("%d MB" % (size // MB) if size else "size unknown"), 0, 30, size or 150 * MB)
            done = 0
            while True:
                data = answer.read(256 * 1024)
                if not data:
                    break
                if not done and not data.startswith(b"PK"):
                    raise Failed("That address doesn't give an image file (.zip)")
                done += len(data)
                if done > MAX_FILE:
                    raise Failed("This file is too big to be an image")
                out.write(data)
                progress.at(done)
    except Failed:
        raise
    except (OSError, ValueError) as e:  # URLError is an OSError
        raise Failed("The download failed: %s" % (getattr(e, "reason", None) or e)) from None
    if size and done != size:
        raise Failed("The download was cut short")


class _Counted(object):
    """A file being read, telling the progress how far."""

    def __init__(self, f: IO[bytes], progress: Progress) -> None:
        self.f, self.progress, self.done = f, progress, 0

    def read(self, size: int = -1) -> bytes:
        data = self.f.read(size)
        self.done += len(data)
        self.progress.at(self.done)
        return data


@contextmanager
def _archive(image: zipfile.ZipFile, entry: zipfile.ZipInfo, progress: Progress) -> Iterator[tarfile.TarFile]:
    """The system's files, one after the other; at the end the rest is read, which checks the sums."""
    with image.open(entry) as packed:
        counted: Any = _Counted(packed, progress)  # read() is all bz2 needs
        with bz2.BZ2File(counted) as plain, tarfile.open(fileobj=plain, mode="r|", errorlevel=2) as tar:
            yield tar
            while plain.read(MB):
                pass


def _safe(tar: tarfile.TarFile) -> Iterator[tarfile.TarInfo]:
    """The archive's files; Failed on one that would land outside its folder."""
    links: set[str] = set()

    def check(name: str) -> str:
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if name.startswith("/") or ".." in parts or any("/".join(parts[:i]) in links for i in range(1, len(parts) + 1)):
            raise Failed("The image is refused: it would write outside its own folder (%s)" % name[:100])
        return "/".join(parts)
    for m in tar:
        path = check(m.name)
        if m.islnk():
            check(m.linkname)
        if m.issym():
            links.add(path)
        yield m


class Package(object):
    """An image file, checked: its kernel, the archive of its files, and what it says of itself."""

    def __init__(self, image: zipfile.ZipFile, models: set[str], progress: Progress) -> None:
        self.image = image
        entries = {i.filename: i for i in image.infolist() if not i.is_dir()}
        pairs = [n[:-len(SYSTEM_FILE)] for n in entries if os.path.basename(n) == SYSTEM_FILE and n[:-len(SYSTEM_FILE)] + KERNEL_FILE in entries]
        if len(pairs) != 1:
            raise Failed("This isn't an image for this kind of receiver: it needs one %s and one %s" % (KERNEL_FILE, SYSTEM_FILE))
        made_for = os.path.basename(pairs[0].rstrip("/")).lower()
        if made_for not in models:
            raise Failed("This image is for another receiver (%s); this one is known as %s"
                         % (made_for or "no name", ", ".join(sorted(models)) or "nothing BoxDeck can read"))
        self.system = entries[pairs[0] + SYSTEM_FILE]
        kernel = entries[pairs[0] + KERNEL_FILE]
        if kernel.file_size > 64 * MB:
            raise Failed("The image's kernel is too big")
        self.kernel = image.read(kernel)
        try:
            kernel_size(self.kernel)
        except Failed as e:
            raise Failed("The image is refused: %s" % e) from None
        progress.step("Checking the image", 30, 55, self.system.compress_size)
        self.size, self.files = 0, 0
        texts = {"usr/lib/enigma.info": "", "etc/image-version": ""}
        try:
            self._read_through(progress, texts)
        except (OSError, EOFError, tarfile.TarError, zlib.error) as e:  # bz2 says OSError for damaged data
            raise Failed("The image file is damaged: %s" % e) from None
        if "enigma2" not in texts:
            raise Failed("The image is refused: Enigma2 isn't in it")
        info = _pairs(texts["usr/lib/enigma.info"])
        said = _models(info)
        if said and not said & models:
            raise Failed("The image is refused: it is for another receiver (%s)" % ", ".join(sorted(said)))
        self.name = _name_of(info, _pairs(texts["etc/image-version"]), "The new system")

    def _read_through(self, progress: Progress, texts: dict[str, str]) -> None:
        """The whole archive: its size, and the files that say what it is (into texts)."""
        with _archive(self.image, self.system, progress) as tar:
            for m in _safe(tar):
                self.size += (m.size + 4095) // 4096 * 4096 if m.isreg() else 4096 if m.isdir() else 0
                self.files += 1
                name = m.name[2:] if m.name.startswith("./") else m.name
                if name == "usr/bin/enigma2":
                    texts["enigma2"] = "there"
                if name in texts and m.isreg() and m.size < MB:
                    f = tar.extractfile(m)
                    texts[name] = f.read().decode("utf-8", "replace") if f else ""

    def unpack(self, root: str, progress: Progress) -> None:
        how: Json = {"filter": "fully_trusted"} if hasattr(tarfile, "fully_trusted_filter") else {}
        with _archive(self.image, self.system, progress) as tar:
            tar.extractall(root, members=_safe(tar), numeric_owner=True, **how)


# ---------------------------------------------------------------- removing and installing

def _sync() -> None:
    if hasattr(os, "sync"):
        os.sync()


def _mark_unfinished(root: str) -> None:
    with open(os.path.join(root, UNFINISHED), "w") as f:
        f.write("BoxDeck was removing or installing this system on %s\n" % time.strftime("%F %T"))
        f.flush()
        os.fsync(f.fileno())


def _clear(l: Layout, folder: str) -> None:
    """Delete a system's folder. The other systems no longer return to it: nothing would start."""
    root = l.path(folder)
    for other in l.entries:
        if other != folder and l.state(other) == "system" and _returns_to(l.path(other)) == l.entries[folder]["file"]:
            _drop_return(l.path(other))
            _say("log", "%s no longer returns to it" % l.name(other))
    if os.path.isdir(root):
        _mark_unfinished(root)  # first: if this stops halfway, what is left isn't taken for a system
        for name in os.listdir(root):
            path = os.path.join(root, name)
            if name == UNFINISHED:
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        os.unlink(os.path.join(root, UNFINISHED))
        os.rmdir(root)
    _sync()


def _changeable(l: Layout, folder: str) -> None:
    why = l.why_not_change(folder)
    if why:
        raise Failed("Not touched: %s" % why)


def remove(folder: str, progress: Progress) -> str:
    with layout() as l:
        _changeable(l, folder)
        if l.state(folder) == "empty":
            raise Failed("There is no system there")
        name = l.name(folder) if l.state(folder) == "system" else "The unfinished system"
        progress.commit()
        progress.step("Removing %s" % name, 10, 90)
        _clear(l, folder)
        return "%s is removed: %d MB free" % (name, _free(l.where)[0] // MB)


def _write_kernel(device: str, data: bytes) -> None:
    """Into its partition, then read back from the storage itself."""
    with open(device, "r+b") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    if _read_kernel(device) != data[:kernel_size(data)]:
        raise Failed("the kernel written differs from the image's")


def _root_line(path: str) -> list[str]:
    """root's line of a passwd or shadow file, in its fields; [] if there is none."""
    return next((l.split(":") for l in _text(path).splitlines() if l.startswith("root:")), [])


def copy_password(root: str) -> bool:
    """Give another system this one's root password (its hash, as it is); False if this one has none."""
    mine = _root_line(SHADOW)
    if len(mine) < 3 or not mine[1].startswith("$"):
        return False
    account = _root_line(os.path.join(root, "etc/passwd"))
    if len(account) < 2:
        raise Failed("it has no root account")
    in_shadow = account[1] == "x"
    path = _inside(root, "etc/shadow" if in_shadow else "etc/passwd")
    if os.path.islink(path) or not _root_line(path):
        raise Failed("its passwords aren't where they should be")
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        lines = f.read().split("\n")
    for i, line in enumerate(lines):
        if line.startswith("root:"):
            fields = line.split(":")
            fields[1] = mine[1]
            if in_shadow and len(fields) > 2:
                fields[2] = mine[2]  # the day it was chosen: 0 would ask for another at the first login
            lines[i] = ":".join(fields)
    was, new = os.stat(path), path + ".boxdeck"
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write("\n".join(lines))
            f.flush()
            os.fsync(f.fileno())
        if hasattr(os, "chown"):
            os.chown(new, was.st_uid, was.st_gid)
        os.chmod(new, stat.S_IMODE(was.st_mode))
        os.replace(new, path)  # at once: never half a file
    except OSError:
        os.unlink(new)
        raise
    return True


def _extras(root: str, keys: bool, boxdeck: bool, password: bool, certificate: bool) -> list[str]:
    """What the new system gets from the running one; a failure here doesn't spoil the installation."""
    added = []

    def attempt(what: str, do: Callable[[], object]) -> None:
        try:
            if do() is not False:
                added.append(what)
        except (OSError, ValueError, Failed) as e:
            _say("log", "Warning: %s not added: %s" % (what, e))
    if boxdeck:
        def copy() -> None:
            target = _inside(root, PLUGIN_PLACE)
            if os.path.isdir(target):
                shutil.rmtree(target)
            shutil.copytree(PLUGIN_DIR, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        attempt("BoxDeck", copy)
    if password:
        attempt("your root password", lambda: copy_password(root))
    if keys:
        from . import sshkeys
        attempt("your SSH keys", lambda: sshkeys.copy_to(root))
    if certificate:
        from . import certs
        attempt("your HTTPS certificate", lambda: certs.copy_to(root))
    return added


def install(folder: str, source: str, models: set[str], keys: bool, boxdeck: bool, password: bool, certificate: bool,
            progress: Progress) -> str:
    """source: an address, or the path of an uploaded file."""
    with layout() as l:  # a mistake shows before a long download
        _changeable(l, folder)
        models = models | l.models()
    path = source
    if re.match(r"^\w+://", source):
        path = os.path.join(WORK, "download.zip")
        download(source, path, progress)
    try:
        with zipfile.ZipFile(path) as image:
            package = Package(image, models, progress)
            return _install(folder, package, keys, boxdeck, password, certificate, progress)
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, zlib.error) as e:
        raise Failed("The image file is damaged: %s" % e) from None


def _install(folder: str, package: Package, keys: bool, boxdeck: bool, password: bool, certificate: bool, progress: Progress) -> str:
    with layout() as l:  # again: time has passed
        _changeable(l, folder)
        root, entry = l.path(folder), l.entries[folder]
        room = _number(os.path.join(SYS_BLOCK, os.path.basename(str(entry["kernel"])), "size")) * SECTOR
        if len(package.kernel) > room:
            raise Failed("The image's kernel is too big for its partition")
        old = l.state(folder)
        _drop_stage(l)
        free, need = _free(l.where)[0], package.size + SPARE
        beside = need <= free  # room for both: the old system is deleted once the new one is unpacked
        if not beside and need > free + (size_of(root) if old != "empty" else 0):
            raise Failed("%s needs %d MB, and there are only %d MB free: remove another system first"
                         % (package.name, need // MB, free // MB))
        stage = l.path(STAGE)

        def unpack() -> None:
            os.mkdir(stage, 0o755)
            _mark_unfinished(stage)
            progress.step("Unpacking %s (%d files)" % (package.name, package.files), 55, 90, package.system.compress_size)
            package.unpack(stage, progress)

        def clear() -> None:
            progress.commit()
            if old != "empty":
                progress.step("Removing %s" % (l.name(folder) if old == "system" else "what is there"), progress.last, progress.last)
            _clear(l, folder)
        try:
            if beside:
                unpack()
                clear()
            else:
                clear()
                unpack()
            os.rename(stage, root)
            progress.step("Writing its kernel", 92, 95)
            _write_kernel(str(entry["kernel"]), package.kernel)
            added = _extras(root, keys, boxdeck, password, certificate)
            progress.step("Making sure everything is written", 95, 100)
            _sync()
            os.unlink(os.path.join(root, UNFINISHED))  # last: only now is it a system
            _sync()
        except (OSError, tarfile.TarError, EOFError, zlib.error, Failed) as e:
            state = l.state(folder)
            raise Failed("The installation failed%s: %s" % (
                "" if state == "empty" else "; %s is still there" % l.name(folder) if state == "system"
                else ", and that system won't start until it is installed again", e)) from None
        finally:
            _drop_stage(l)
        return "%s is installed%s" % (package.name, ", with %s" % ", ".join(added) if added else "")


def _drop_stage(l: Layout) -> None:
    """Delete what an installation that didn't end left beside the systems (BoxDeck's own folder only)."""
    stage = l.path(STAGE)
    if os.path.isfile(os.path.join(stage, UNFINISHED)) and not os.path.islink(stage):
        shutil.rmtree(stage)
    elif os.path.isdir(stage) and not os.listdir(stage):
        os.rmdir(stage)


def clean_work() -> None:
    """Delete the image files of the work folder (BoxDeck's own names only)."""
    for name in ("download.zip", "upload.zip", "cancel"):
        try:
            os.unlink(os.path.join(WORK, name))
        except OSError:
            pass


def main(order: Json) -> int:
    progress = Progress(str(order["flag"]) if order.get("flag") else None)
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    try:
        if order["do"] == "remove":
            done = remove(str(order["folder"]), progress)
        else:
            done = install(str(order["folder"]), str(order["source"]), set(order.get("models") or []),
                           bool(order.get("keys")), bool(order.get("boxdeck")), bool(order.get("root_password")),
                           bool(order.get("certificate")), progress)
        _say("done", done)
        return 0
    except Cancelled:
        _say("cancelled")
    except (Failed, OSError, subprocess.SubprocessError) as e:
        _say("error", str(e).replace("\n", " "))
    finally:
        clean_work()
    return 1


if __name__ == "__main__":
    sys.exit(main(json.loads(sys.argv[1])))
