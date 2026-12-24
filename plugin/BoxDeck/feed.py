"""Installing plugins from the image's own package lists (its opkg feeds), or from a file sent by the browser.

The lists are read again into a folder of our own (LISTS), so the image's stay as they are. Before
anything is installed, opkg says what it would do (--noaction): it goes on only if all of that is new.
A package that would upgrade or remove something installed is refused, and so is one that brings a
kernel: on an image its maker changed, or one older than its lists, that could stop it from starting.
A file may replace the version of itself that is installed: that one is backed up first."""
from __future__ import annotations
import json
import os
import re
import shlex
import shutil
import time
from typing import TypedDict

from enigma import eConsoleAppContainer

from . import plugins
from .core import PLUGIN_DIR, Busy, Job, Json, log
from .uploads import Incoming

LISTS = "/tmp/boxdeck-opkg"
FRESH = 3600.0  # seconds before the lists are read again
RETRY = 20.0  # and after a failure
# What the lists call plugins; not their development files
_KINDS = {"extensions": "Extensions", "systemplugins": "SystemPlugins"}
_NAME = re.compile(r"^enigma2-plugin-(extensions|systemplugins)-([A-Za-z0-9][A-Za-z0-9.+_-]*)$")
_EXTRA = re.compile(r"-(dev|dbg|src|doc|staticdev|meta|locale(-.*)?)$")
_BOOT = re.compile(r"^(kernel(-image.*|-\d.*)?|openmultiboot)$")  # changes how the receiver starts
_STEP = re.compile(r"^(Installing|Upgrading|Downgrading|Reinstalling|Removing)\s+(?:package\s+)?(\S+)(?:\s+\(([^)]*)\))?")
SPARE = 100 * 1024 * 1024  # bytes to leave free
UNPACKED = 4  # how many times its download a package may take once unpacked (the lists don't say)
FILE = "/tmp/boxdeck-plugin/upload.ipk"
FILE_MAX = 100 * 1024 * 1024  # /tmp is in memory
OWN = "Extensions/BoxDeck"  # may be updated from a file


class Offer(TypedDict):
    package: str
    name: str
    kind: str  # Extensions or SystemPlugins
    version: str
    size: int  # of the download
    description: str


_offers: dict[str, Offer] = {}
_sizes: dict[str, int] = {}  # of every package in the lists, for what comes along
_read_at = 0.0  # when the lists were last asked for
_error = ""
_reading: "_Read | None" = None
incoming = Incoming(b"!<arch>\n", "This isn't a plugin package (.ipk)")


def _free() -> int:
    s = os.statvfs(plugins.ROOT)
    return s.f_bavail * s.f_frsize


def _opkg(words: str) -> str:
    return "opkg -l %s %s" % (shlex.quote(plugins._rooted(LISTS)), words)


# ---------------------------------------------------------------- the lists

class _Read(object):
    """opkg update into our folder, in the background."""

    def __init__(self) -> None:
        self.output = b""
        self.container = eConsoleAppContainer()
        self.container.dataAvail.append(self._data)
        self.container.appClosed.append(self._closed)

    def start(self) -> None:
        folder = plugins._rooted(LISTS)
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        self.container.execute("(%s) </dev/null 2>&1" % _opkg("update"))

    def _data(self, data: bytes) -> None:
        self.output += data

    def _closed(self, retval: int | None) -> None:
        global _reading, _error, _offers, _sizes
        _reading = None
        _offers, _sizes = parse(plugins._rooted(LISTS))
        lines = [x.strip(" *\t") for x in self.output.decode("utf-8", "replace").splitlines()
                 if x.strip() and not x.startswith(("Downloading ", "Updated "))]
        _error = ""
        if not _offers:  # one list that can't be reached doesn't matter if others were read
            _error = ("The image's package lists could not be read: %s" % lines[-1] if retval and lines
                      else "The image's package lists name no plugin")
        log("feed: %d plugins in the package lists%s" % (len(_offers), " (exit %s)" % retval if retval else ""))


def parse(folder: str) -> tuple[dict[str, Offer], dict[str, int]]:
    """The plugins in the lists opkg wrote there, and the download size of every package."""
    offers: dict[str, Offer] = {}
    sizes: dict[str, int] = {}
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        try:
            with open(os.path.join(folder, name), "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        for block in text.split("\n\n"):
            m = re.search(r"^Package: *(\S+)", block, re.M)
            if not m:
                continue
            package = m.group(1)
            size = re.search(r"^Size: *(\d+)", block, re.M)
            sizes[package] = max(sizes.get(package, 0), int(size.group(1)) if size else 0)
            plugin = _NAME.match(package)
            if not plugin or _EXTRA.search(package) or re.search(r"^Section: *devel", block, re.M):
                continue
            version = re.search(r"^Version: *(\S+)", block, re.M)
            about = re.search(r"^Description: *(.*(?:\n[ \t].*)*)", block, re.M)
            text_ = plugins._describe("\n".join(x.strip() for x in about.group(1).split("\n"))) if about else ""
            if text_.startswith(package) or text_ == package[len("enigma2-plugin-"):]:
                text_ = ""  # only its name again, as many have
            offers.setdefault(package, {"package": package, "name": plugin.group(2), "kind": _KINDS[plugin.group(1)],
                                        "version": version.group(1) if version else "", "size": sizes[package],
                                        "description": text_})
    return offers, sizes


def available() -> Json:
    """The plugins that can be installed; reads the lists first if that wasn't done lately (busy meanwhile)."""
    global _reading, _read_at
    age = time.monotonic() - _read_at
    if _reading is None and (not _read_at or age > (FRESH if _offers else RETRY)):
        plugins._check_idle()  # opkg does one thing at a time
        _read_at = time.monotonic()
        _reading = _Read()
        _reading.start()
    installed = plugins._packages()
    folders = _folders()
    ours = {pid.split("/")[1].lower() for pid in plugins.NEEDED}  # this page depends on them: not replaced from here
    return {"busy": _reading is not None, "error": _error if _reading is None else "",
            "plugins": [dict(o, present=o["name"].lower() in folders)
                        for o in sorted(_offers.values(), key=lambda o: o["name"].lower())
                        if o["package"] not in installed and o["name"].lower() not in ours]}


def _folders() -> set[str]:
    """The names (lower case) of the plugin folders there are."""
    out: set[str] = set()
    for kind in plugins.KINDS:
        try:
            out |= {n.lower() for n in os.listdir(plugins._rooted(plugins.PLUGIN_ROOT + "/" + kind))}
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- installing

def plan(lines: list[str], package: str, installed: "dict[str, plugins.Package]", replace: bool = False) -> tuple[list[str], str]:
    """What opkg said it would do: the packages it would install, and why that is refused ("" if it isn't).
    replace: the package itself may be installed already."""
    new: list[str] = []
    changed: list[str] = []
    for line in lines:
        m = _STEP.match(line)
        if not m:
            continue
        name = m.group(2)
        if replace and name == package:
            if m.group(1) != "Removing" and name not in new:
                new.append(name)
        elif m.group(1) != "Installing" or name in installed:
            changed.append("%s %s" % ({"Installing": "replace"}.get(m.group(1)) or
                                      {"Upgrading": "upgrade", "Downgrading": "downgrade", "Reinstalling": "reinstall",
                                       "Removing": "remove"}[m.group(1)], name))
        elif name not in new:
            new.append(name)
    boot = [n for n in new if _BOOT.match(n)]
    if boot:
        return new, "it would also install a %s (%s), which could stop this image from starting" % (
            "kernel" if boot[0].startswith("kernel") else "boot manager", boot[0])
    if changed:
        return new, "it would also %s%s, which this image uses" % (
            ", ".join(changed[:4]), " and change %d more" % (len(changed) - 4) if len(changed) > 4 else "")
    if package not in new:
        return new, "opkg doesn't say that it would install it"
    return new, ""


def install(package: object) -> Job:
    """Install a plugin of the lists, as a job: what opkg would do is looked at first."""
    offer = _offers.get(package) if isinstance(package, str) else None
    if offer is None:
        raise ValueError("Not a plugin of the image's package lists: %s" % package)
    plugins._check_idle()
    if _reading is not None:
        raise Busy("The package lists are being read: wait for that to end")
    before = plugins._packages()
    if offer["package"] in before:
        raise ValueError("%s is already installed" % offer["name"])
    if any(pid.split("/")[1].lower() == offer["name"].lower() for pid in plugins.NEEDED):
        raise ValueError("%s can't be installed from here: this page depends on it" % offer["name"])
    name, quoted = offer["name"], shlex.quote(offer["package"])
    job = Job("plugins", {"action": "install", "package": offer["package"]})
    job.result = {"action": "install", "package": offer["package"], "installed": []}
    job.add("Installing %s" % name)

    def refuse(why: str) -> None:
        job.end("error", "%s was not installed: %s. Nothing was changed" % (name, why))
        log("feed: %s" % job.message)

    def checked(run: plugins._Run, retval: int | None) -> None:
        new, why = plan(run.lines, offer["package"], before)
        if retval:
            for line in run.lines[-12:]:
                job.add(line)
            return refuse("opkg can't install it (see the log)")
        if why:
            return refuse(why)
        size = sum(_sizes.get(n, 0) for n in new)
        if _free() < size * UNPACKED + SPARE:
            return refuse("there may not be enough room (it is a download of %.0f MB)" % (size / 1048576.0))
        along = [n for n in new if n != offer["package"]]
        if along:
            job.add("It needs %d more: %s" % (len(along), ", ".join(along)))
        plugins._start(job, "(echo @install 0; %s) </dev/null 2>&1" % _opkg("install " + quoted), 2,
                       lambda step, n: "Downloading and installing (%.1f MB)" % (size / 1048576.0), ended, before=1)

    def ended(run: plugins._Run, retval: int | None) -> None:
        now = plugins._packages()
        job.result["installed"] = sorted(set(now) - set(before))
        if job.result["installed"]:
            plugins._restart_needed = True
        if not retval and offer["package"] in now:
            job.end("done", "Installed %s. Restart the TV interface to load it." % name)
        else:
            others = [n for n in job.result["installed"] if n != offer["package"]]
            job.end("error", "Installing %s failed (exit %s)%s" % (
                name, retval, "; installed before that: %s" % ", ".join(others) if others else ": nothing was installed"))
        log("feed: %s" % job.message)

    return plugins._start(job, "(echo @check 0; %s) </dev/null 2>&1" % _opkg("--noaction install " + quoted), 2,
                          lambda step, n: "Checking what it would change", checked, quiet=True)


# ---------------------------------------------------------------- from a file

def open_upload(size: int) -> Json:
    plugins._check_idle()
    if not 0 < size <= FILE_MAX:
        raise ValueError("The file is empty" if size < 1 else "The file is too large (%d MB at most)" % (FILE_MAX >> 20))
    path = plugins._rooted(FILE)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    return incoming.open(path, size)


def _refused(info: Json) -> str:
    """Why a package isn't taken, from what it holds ("" if it is)."""
    package, folders = str(info["package"]), info["plugins"]
    if package in plugins.CORE or not (package.startswith("enigma2-plugin-") or folders):
        return "it isn't a plugin"
    if info["boot"] or _BOOT.match(package):
        return "it would change how the receiver starts"
    return ""


def install_file(token: object) -> Job:
    """Install the package that was sent, as a job: what it holds and what opkg would do are looked at
    first; the version of it that is there, if any, is backed up."""
    path = incoming.whole(token)
    plugins._check_idle()
    if _reading is not None:
        raise Busy("The package lists are being read: wait for that to end")
    incoming.close()
    before = plugins._packages()
    read_lists = not _offers or time.monotonic() - _read_at > FRESH  # what it needs may come from them
    job = Job("plugins", {"action": "install", "package": ""})
    job.result = {"action": "install", "package": "", "installed": [], "backups": []}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    info: Json = {}
    units: list[plugins._Unit] = []

    def end(state: str, message: str) -> None:
        if os.path.exists(path):
            os.remove(path)
        job.end(state, message)
        log("feed: %s" % message)

    def checked(run: plugins._Run, retval: int | None) -> None:
        global _offers, _sizes, _read_at
        for line in run.lines:
            if line.startswith("{") and not info:
                info.update(json.loads(line))
        if "package" not in info:
            job.add(str(info.get("error") or "exit %s" % retval))
            return end("error", "This isn't a plugin package (.ipk)")
        if read_lists:
            offers, sizes = parse(plugins._rooted(LISTS))
            if offers:
                _offers, _sizes, _read_at = offers, sizes, time.monotonic()
        package = job.result["package"] = str(info["package"])
        m = _NAME.match(package)
        name = m.group(2) if m else package
        new, why = plan(run.lines, package, before, replace=True)
        why = _refused(info) or ("opkg can't install it (see the log)" if retval else why)
        if retval:
            for line in [x for x in run.lines if not x.startswith("{")][-12:]:
                job.add(line)
        along = [n for n in new if n != package]
        found, titles = plugins.replaced(package, info["plugins"])
        units.extend(found)
        size = info["size"] + sum(_sizes.get(n, 0) for n in along) * UNPACKED + sum(plugins._size(u["files"]) for u in units)
        if not why and _free() < size + SPARE:
            why = "there may not be enough room (it takes %.0f MB)" % (size / 1048576.0)
        if any(pid in plugins.NEEDED and pid != OWN for pid in info["plugins"]):
            return end("error", "%s can't be installed from here: this page depends on it" % name)
        if why:
            return end("error", "%s was not installed: %s. Nothing was changed" % (name, why))
        if along:
            job.add("It needs %d more: %s" % (len(along), ", ".join(along)))
        steps: list[str] = []
        if units:
            job.result["backups"] = plugins._prepare_backups(units, titles, stamp)
            steps = plugins._backup_steps(units, stamp)
        steps.append("echo @install 0; %s" % _opkg("--force-reinstall --force-downgrade install " + shlex.quote(path)))

        def describe(step: str, n: int) -> str:
            return "Backing up %s" % units[n]["label"] if step == "backup" else "Installing %s" % name

        def ended(run: plugins._Run, retval: int | None) -> None:
            if not any(step == "install" for step, n in run.marks):
                plugins._drop_backups(units, stamp)
                job.result["backups"] = []
                return end("error", "A backup failed (exit %s): nothing was changed" % retval)
            now = plugins._packages()
            job.result["installed"] = sorted((set(now) - set(before)) | ({package} & set(now) if not retval else set()))
            plugins._restart_needed = True  # even after a failure: files may have been replaced
            if not retval and package in now:
                end("done", "Installed %s. Restart the TV interface to load it." % name)
            else:
                others = [n for n in job.result["installed"] if n != package]
                end("error", "Installing %s failed (exit %s)%s" % (
                    name, retval, "; installed before that: %s" % ", ".join(others) if others else ""))

        plugins._start(job, "(%s) </dev/null 2>&1" % "; ".join(steps), 2 + len(units), describe, ended, before=1)

    look = "python3 -I %s %s || exit 1; " % (shlex.quote(os.path.join(PLUGIN_DIR, "ipk.py")), shlex.quote(path))
    lists = "mkdir -p %s; %s >/dev/null 2>&1; " % (shlex.quote(plugins._rooted(LISTS)), _opkg("update")) if read_lists else ""
    dry = _opkg("--noaction --force-reinstall --force-downgrade install " + shlex.quote(path))
    return plugins._start(job, "(echo @check 0; %s%s%s) </dev/null 2>&1" % (look, lists, dry), 2,
                          lambda step, n: "Checking what it would change", checked, quiet=True)
