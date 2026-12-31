"""The installed Enigma2 plugins: listing them, removing them (each backed up first), restoring a
backup, and restarting the GUI so the TV's menus follow.

A plugin is a folder in Plugins/Extensions or Plugins/SystemPlugins, its id "Extensions/Name".
Most come from an opkg package, found by the files each package lists in /var/lib/opkg/info; some
were copied in by hand (no package). Removing works on "units": a package (all its files, every
plugin folder in it) or a folder without a package. Each unit is archived to BACKUP_DIR (tar.gz,
with a JSON manifest beside it) before anything is removed; a restore unpacks the archive again.
A restored package comes back as files only: opkg no longer lists it."""
from __future__ import annotations
import importlib.util
import json
import marshal
import os
import re
import shlex
import threading
import time
import types
from collections.abc import Callable
from typing import TypedDict

from enigma import eConsoleAppContainer, eTimer

from . import core
from .core import Busy, Job, Json, controller, log

ROOT = "/"  # where the box's paths start (a temporary folder in the tests)
PLUGIN_ROOT = "/usr/lib/enigma2/python/Plugins"
KINDS = ("Extensions", "SystemPlugins")
OPKG_INFO = "/var/lib/opkg/info"
OPKG_STATUS = "/var/lib/opkg/status"
BACKUP_DIR = "/home/root/boxdeck-backups/plugins"

# Never removed from here: the page itself depends on them
NEEDED = {
    "Extensions/BoxDeck": "this plugin",
    "Extensions/OpenWebif": "the web interface this page runs in",
    "Extensions/WebInterface": "puts this page in OpenWebif",
}
# Removable, with a warning
CAUTION = {
    "Extensions/NovacamPro": "the control panel of the NovacamPro softcam",
    "SystemPlugins/ServiceHisilicon": "this receiver's player for media files and IPTV streams",
    "SystemPlugins/ServiceApp": "players for IPTV streams",
    "SystemPlugins/TranscodingSettings": "settings of the stream transcoding the Watch page uses",
    "SystemPlugins/Hotplug": "detects USB drives when they are plugged in",
}
# The receiver's own software: a plugin whose removal would take one of these along is needed
CORE = {"enigma2"}
# The image's lists of what it installs (meta packages): removing a plugin keeps the group, and only
# skips its dependency check (opkg --force-depends); an image update may install the plugin again
GROUP_PREFIX = "packagegroup-"
SETTINGS = "/etc/enigma2/settings"
_BACKUP_NAME = re.compile(r"^[A-Za-z0-9._+-]+-\d{8}-\d{6}\.tar\.gz$")


class Package(TypedDict):
    version: str
    depends: list[str]
    description: str


def _rooted(path: str) -> str:
    return os.path.join(ROOT, path.lstrip("/"))


# ---------------------------------------------------------------- what is installed

def _packages() -> dict[str, Package]:
    """Installed packages from opkg's status file: version and the packages each depends on."""
    out: dict[str, Package] = {}
    try:
        with open(_rooted(OPKG_STATUS), "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return out
    for block in text.split("\n\n"):
        fields: dict[str, str] = {}
        key = ""
        for line in block.split("\n"):
            if line[:1] in (" ", "\t") and key:
                fields[key] += "\n" + line.strip()
            elif ":" in line:
                key, _, value = line.partition(":")
                fields[key] = value.strip()
        name = fields.get("Package")
        if not name or "installed" not in fields.get("Status", "installed").split():
            continue
        depends = [re.split(r"[\s(]", alt.strip(), maxsplit=1)[0]
                   for dep in fields.get("Depends", "").split(",") for alt in dep.split("|") if alt.strip()]
        out[name] = {"version": fields.get("Version", ""), "depends": depends,
                     "description": _describe(fields.get("Description", ""))}
    return out


def _describe(text: str) -> str:
    """The useful part of a package description: its second line if the first is the generic
    "name version x" line openATV writes."""
    lines = [x for x in text.split("\n") if x.strip()]
    if len(lines) > 1 and re.search(r"\bversion\b", lines[0]):
        return " ".join(lines[1:])
    return " ".join(lines)


def _package_files() -> dict[str, list[str]]:
    """{package: its files (box paths, not folders)} for the packages with files under Plugins/."""
    out: dict[str, list[str]] = {}
    info = _rooted(OPKG_INFO)
    try:
        names = os.listdir(info)
    except OSError:
        return out
    for n in names:
        if not n.endswith(".list"):
            continue
        try:
            with open(os.path.join(info, n), "rb") as f:
                data = f.read()
        except OSError:
            continue
        if b"/Plugins/" not in data:
            continue
        files = []
        for line in data.decode("utf-8", "replace").splitlines():
            path, _, mode = line.partition("\t")
            if path and not mode.startswith("04"):  # 04xxxx: a folder
                files.append(path)
        out[n[:-len(".list")]] = files
    return out


def _plugin_id(path: str) -> str | None:
    """"Extensions/Name" for a path inside a plugin folder."""
    if not path.startswith(PLUGIN_ROOT + "/"):
        return None
    parts = path[len(PLUGIN_ROOT) + 1:].split("/")
    if len(parts) < 3 or parts[0] not in KINDS:  # Kind/Name/file at least
        return None
    return parts[0] + "/" + parts[1]


def _descriptors() -> dict[str, tuple[str, str]]:
    """{plugin id: (title, description)} from the plugins Enigma2 loaded."""
    out: dict[str, tuple[str, str]] = {}
    try:
        from Components.PluginComponent import plugins
        loaded = list(getattr(plugins, "pluginList", []))
    except Exception:
        return out
    for p in loaded:
        path = getattr(p, "path", None)
        pid = _plugin_id((path or "").rstrip("/") + "/x")
        if not pid:
            continue
        title, desc = str(getattr(p, "name", "") or ""), str(getattr(p, "description", "") or "")
        if pid not in out or (desc and not out[pid][1]):
            out[pid] = (title, desc)
    return out


def _size(paths: list[str]) -> int:
    total = 0
    for p in paths:
        try:
            total += os.lstat(_rooted(p)).st_size
        except OSError:
            pass
    return total


def _folder_files(pid: str) -> list[str]:
    """Box paths of the files in a plugin folder."""
    base = PLUGIN_ROOT + "/" + pid
    out = []
    for dirpath, _dirs, files in os.walk(_rooted(base)):
        rel = os.path.relpath(dirpath, _rooted(base)).replace(os.sep, "/")
        for f in files:
            out.append(base + ("" if rel == "." else "/" + rel) + "/" + f)
    return out


def _state() -> tuple[list[Json], dict[str, Package], dict[str, list[str]]]:
    """The plugins, with what removing one involves; plus the packages and their files."""
    packages = _packages()
    files = {p: f for p, f in _package_files().items() if p in packages}
    owners: dict[str, list[str]] = {}
    for pkg, paths in files.items():
        for pid in sorted({i for i in map(_plugin_id, paths) if i}):
            owners.setdefault(pid, []).append(pkg)
    dependents: dict[str, set[str]] = {}
    for name, p in packages.items():
        for dep in p["depends"]:
            dependents.setdefault(dep, set()).add(name)
    folders_of: dict[str, list[str]] = {}
    for pid, pkgs in owners.items():
        for pkg in pkgs:
            folders_of.setdefault(pkg, []).append(pid)
    descs = _descriptors()
    skin = _active_skin()
    plugins: list[Json] = []
    for kind in KINDS:
        try:
            names = sorted(os.listdir(_rooted(PLUGIN_ROOT + "/" + kind)), key=str.lower)
        except OSError:
            continue
        for name in names:
            pid = kind + "/" + name
            if not os.path.isdir(_rooted(PLUGIN_ROOT + "/" + pid)) or name.startswith((".", "__")):
                continue
            pkgs = owners.get(pid, [])
            # every installed package that needs one of these, directly or not (groups aside)
            needing: set[str] = set()
            groups: set[str] = set()
            todo = list(pkgs)
            while todo:
                for d in dependents.get(todo.pop(), ()):
                    if d.startswith(GROUP_PREFIX):
                        groups.add(d)
                    elif d not in needing and d not in pkgs:
                        needing.add(d)
                        todo.append(d)
            title, desc = descs.get(pid, ("", ""))
            if not desc and pkgs:
                desc = packages[pkgs[0]]["description"]
            paths = [f for pkg in pkgs for f in files[pkg]] if pkgs else _folder_files(pid)
            needed = NEEDED.get(pid)
            core = sorted(CORE & (needing | set(pkgs)))
            if core and not needed:
                needed = "the receiver's own software (%s) depends on it" % ", ".join(core)
            if needed:  # not removable: what would go with it doesn't matter
                needing, groups = set(), set()
            caution = CAUTION.get(pid)
            if not caution and skin and skin.lower() in (title + " " + desc).lower():
                caution = "the settings of the skin in use (%s)" % skin
            plugins.append({
                "id": pid, "name": name, "kind": kind, "title": title or name, "description": desc,
                "packages": pkgs, "version": packages[pkgs[0]]["version"] if pkgs else "",
                "size": _size(paths), "needed": needed, "caution": caution,
                # plugins (to tick too) and packages without a plugin folder (removed along) that need it
                "needed_by": sorted({f for d in needing for f in folders_of.get(d, [])}),
                "also_removes": sorted(d for d in needing if d not in folders_of),
                # other plugin folders of the same package: they go too
                "same_package": sorted({f for pkg in pkgs for f in folders_of.get(pkg, []) if f != pid}),
                # image package groups listing it: kept (an image update may install it again)
                "groups": sorted(groups),
            })
    return plugins, packages, files


def _active_skin() -> str:
    """The skin's name (pDreamy-FHD for pDreamy-FHD/skin.xml), "" if unknown."""
    try:
        with open(_rooted(SETTINGS), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("config.skin.primary_skin="):
                    return line.split("=", 1)[1].strip().split("/")[0]
    except OSError:
        pass
    return ""


def backups() -> list[Json]:
    """The backups in BACKUP_DIR, newest first: their manifest, file name and size."""
    out: list[Json] = []
    folder = _rooted(BACKUP_DIR)
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for n in names:
        if not _BACKUP_NAME.match(n):
            continue
        manifest: Json = {}
        try:
            with open(os.path.join(folder, n[:-len(".tar.gz")] + ".json"), encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError):
            pass
        out.append(dict(manifest, file=n, size=os.path.getsize(os.path.join(folder, n))))
    return sorted(out, key=lambda b: str(b.get("created", "")) + b["file"], reverse=True)


_restart_needed = False


def summary() -> Json:
    plugins, _, _ = _state()
    return {"plugins": plugins, "backups": backups(), "backup_dir": BACKUP_DIR,
            "restart_needed": _restart_needed}


# ---------------------------------------------------------------- the favourites lists a plugin writes
# A plugin that writes lists has the start of their file names in its code ("userbouquet.pluto_tv_"): no plugin is named here.
# Reading the code takes seconds: on a thread, once, and again when a plugin's folder changed.

_LIST_NAME = re.compile(r"(?:user|sub)bouquet\.([^\s\"'/\\]*)")
_ENIGMA2_LISTS = ("favourites", "lastscanned")  # its own: plugins only mention them
_Folders = tuple[tuple[str, float], ...]
_list_names: dict[str, set[str]] = {}  # {start of a list's file name: the plugins with it in their code}
_names_from: _Folders | None = None  # the folders they were read from
_reading_names = False


def _folders() -> _Folders:
    out: list[tuple[str, float]] = []
    for kind in KINDS:
        base = _rooted(PLUGIN_ROOT + "/" + kind)
        try:
            out += [(e.path, e.stat().st_mtime) for e in os.scandir(base) if e.is_dir() and not e.name.startswith((".", "__"))]
        except OSError:
            pass
    return tuple(sorted(out))


def _strings(code: types.CodeType) -> list[str]:
    out: list[str] = []
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            out += _strings(c)
        else:
            out += [x for x in (c if isinstance(c, (tuple, frozenset)) else (c,)) if isinstance(x, str)]
    return out


def _names_in(path: str) -> set[str]:
    """The starts of lists' file names in a file of code, up to what is filled in when it runs."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        if b"bouquet." not in data:
            return set()
        if path.endswith(".pyc"):
            if data[:4] != importlib.util.MAGIC_NUMBER:  # another Python's
                return set()
            code = marshal.loads(data[16:])
            texts = _strings(code) if isinstance(code, types.CodeType) else []
        else:
            texts = data.decode("utf-8", "replace").split("\0")
    except (OSError, ValueError, EOFError, TypeError):
        return set()
    starts = {re.split(r"[%{<*]", name)[0] for text in texts for name in _LIST_NAME.findall(text)}
    return {s for s in starts if len(s) > 2 and not s.lower().startswith(_ENIGMA2_LISTS)}


def _read_names(folders: _Folders) -> None:
    global _list_names, _names_from, _reading_names
    found: dict[str, set[str]] = {}
    try:
        for folder, _ in folders:
            pid = "/".join(folder.replace(os.sep, "/").split("/")[-2:])
            if pid == "Extensions/BoxDeck":  # an IPTV source's lists are marked as such
                continue
            for where, _dirs, files in os.walk(folder):
                for name in files:
                    if name.endswith((".py", ".pyc", ".so")):
                        for start in _names_in(os.path.join(where, name)):
                            found.setdefault(start, set()).add(pid)
                        time.sleep(0.001)  # the TV first
        _list_names, _names_from = found, folders
    except Exception as e:
        log("plugins: can't read which lists they write: %s" % e)
        _list_names, _names_from = {}, folders
    finally:
        _reading_names = False


def lists_written(files: list[str] | None = None) -> Json:
    """{"ready": False} while the plugins are being read, then {"lists": {favourites file: the plugin's title}}, of these files
    (they may be gone) or of those there are."""
    global _reading_names
    folders = _folders()
    if folders != _names_from:
        if not _reading_names:
            _reading_names = True
            threading.Thread(target=_read_names, args=(folders,), name="boxdeck-plugins", daemon=True).start()
        return {"ready": False, "lists": {}}
    titles, out = _descriptors(), dict[str, str]()
    for file in os.listdir(core.E2DIR) if files is None else files:
        m = re.fullmatch(r"(?:user|sub)bouquet\.(.+\.(?:tv|radio))", file)
        starts = [s for s in _list_names if m and m.group(1).startswith(s)]
        pids = _list_names[max(starts, key=len)] if starts else set[str]()
        if len(pids) == 1:  # two with the same name: no telling which
            pid = next(iter(pids))
            out[file] = titles.get(pid, ("", ""))[0] or pid.split("/")[1]
    return {"ready": True, "lists": out}


# ---------------------------------------------------------------- removing and restoring

class _Unit(TypedDict):
    label: str  # the package, or the folder's name
    package: str | None
    version: str
    plugins: list[str]  # plugin ids
    files: list[str]  # box paths
    remove: str  # the shell command that removes it


def _units(ids: list[str], plugins: list[Json], packages: dict[str, Package],
           files: dict[str, list[str]]) -> list[_Unit]:
    """What removing these plugins removes, in the order to remove it (what needs a package goes
    before it). ValueError if one is needed, or another plugin needs one and isn't in ids."""
    by_id = {p["id"]: p for p in plugins}
    for pid in ids:
        if pid not in by_id:
            raise ValueError("Unknown plugin: %s" % pid)
        p = by_id[pid]
        if p["needed"]:
            raise ValueError("%s can't be removed: %s" % (p["title"], p["needed"]))
        missing = [x for x in p["needed_by"] + p["same_package"] if x not in ids]
        if missing:
            raise ValueError("%s is needed by, or comes with, %s: tick %s too"
                             % (p["title"], ", ".join(missing), "it" if len(missing) == 1 else "them"))
    pkgs: dict[str, list[str]] = {}
    units: list[_Unit] = []
    for pid in ids:
        p = by_id[pid]
        for pkg in p["packages"] + p["also_removes"]:
            pkgs.setdefault(pkg, [])
            if pkg in p["packages"]:
                pkgs[pkg].append(pid)
        if not p["packages"]:
            folder = PLUGIN_ROOT + "/" + pid
            units.append({"label": p["name"], "package": None, "version": "", "plugins": [pid],
                          "files": _folder_files(pid), "remove": "rm -rf %s" % shlex.quote(_rooted(folder))})
    # dependents first: a package goes once nothing left in the set depends on it
    left = set(pkgs)
    while left:
        ready = sorted(x for x in left if not any(x in packages[o]["depends"] for o in left if o != x))
        if not ready:  # a cycle: opkg sorts it out
            ready = sorted(left)
        for pkg in ready:
            left.discard(pkg)
            # a package group listing it stays: only its dependency check is skipped
            grouped = any(g.startswith(GROUP_PREFIX) and pkg in p["depends"] for g, p in packages.items())
            units.append({"label": pkg, "package": pkg, "version": packages[pkg]["version"],
                          "plugins": sorted(set(pkgs[pkg])), "files": files.get(pkg, []),
                          "remove": "opkg remove %s%s" % ("--force-depends " if grouped else "", shlex.quote(pkg))})
    return units


def _archive_paths(base: str) -> tuple[str, str, str]:
    return base + ".tar.gz", base + ".json", base + ".files"


def command(units: list[_Unit], stamp: str) -> str:
    """Back up every unit, then remove them in order; "@backup N" and "@remove N" mark the steps.
    Nothing is removed unless every backup worked."""
    steps = _backup_steps(units, stamp)
    for i, u in enumerate(units):
        steps.append("echo @remove %d; %s || exit 2" % (i, u["remove"]))
    return "(%s) </dev/null 2>&1" % "; ".join(steps)


def _backup_steps(units: list[_Unit], stamp: str) -> list[str]:
    """The commands that archive the units: exit 1 if one fails."""
    folder = _rooted(BACKUP_DIR)
    steps = ["mkdir -p %s || exit 1" % shlex.quote(folder)]
    for i, u in enumerate(units):
        archive, _, listing = _archive_paths(os.path.join(folder, "%s-%s" % (u["label"], stamp)))
        steps.append("echo @backup %d; tar czf %s -C %s -T %s || exit 1; rm -f %s"
                     % (i, shlex.quote(archive), shlex.quote(ROOT), shlex.quote(listing), shlex.quote(listing)))
    return steps


def _prepare_backups(units: list[_Unit], titles: dict[str, str], stamp: str) -> list[str]:
    """Write what _backup_steps needs, and the manifests; gives the archives' names."""
    folder = _rooted(BACKUP_DIR)
    os.makedirs(folder, exist_ok=True)
    archives = []
    for u in units:
        archive, manifest, listing = _archive_paths(os.path.join(folder, "%s-%s" % (u["label"], stamp)))
        present = [f.lstrip("/") for f in u["files"] if os.path.lexists(_rooted(f))]
        with open(listing, "w", encoding="utf-8") as f:
            f.write("".join(p + "\n" for p in present))
        with open(manifest, "w", encoding="utf-8") as f:
            json.dump({"label": u["label"], "package": u["package"], "version": u["version"],
                       "plugins": u["plugins"], "titles": [titles.get(i, i) for i in u["plugins"]],
                       "files": len(present), "created": time.strftime("%Y-%m-%d %H:%M:%S")}, f, indent=1)
        archives.append(os.path.basename(archive))
    return archives


def _drop_backups(units: list[_Unit], stamp: str) -> None:
    """Remove those of a run that changed nothing."""
    for u in units:
        for path in _archive_paths(os.path.join(_rooted(BACKUP_DIR), "%s-%s" % (u["label"], stamp))):
            if os.path.exists(path):
                os.remove(path)


def replaced(package: str, ids: list[str]) -> tuple[list[_Unit], dict[str, str]]:
    """What installing this package with these plugin folders replaces, to back up first: the package if
    it is installed, and the folders already there without one. With the plugins' titles."""
    plugins, packages, files = _state()
    units: list[_Unit] = []
    if files.get(package):
        own = sorted(p["id"] for p in plugins if package in p["packages"])
        # with what was added to its folders since: the new version may replace that too
        added = {f for pid in own for f in _folder_files(pid) if "/__pycache__/" not in f}
        units.append({"label": package, "package": package, "version": packages[package]["version"],
                      "files": sorted(added | set(files[package])), "plugins": own, "remove": ""})
    for p in plugins:
        if p["id"] in ids and not p["packages"]:
            units.append({"label": re.sub(r"[^A-Za-z0-9._+-]", "_", p["name"]), "package": None, "version": "",
                          "files": _folder_files(p["id"]), "plugins": [p["id"]], "remove": ""})
    return units, {p["id"]: str(p["title"]) for p in plugins}


class _Run(object):
    """One command run for a job: its output goes to the job's log, and each "@step N" marker it
    prints moves the progress (steps: how many markers to expect; before: how many an earlier command
    of the job printed) and is kept in marks. quiet: the output is kept in lines, not logged."""

    def __init__(self, job: Job, cmd: str, steps: int, describe: Callable[[str, int], str],
                 on_end: "Callable[[_Run, int | None], None]", before: int = 0, quiet: bool = False) -> None:
        self.job, self.cmd, self.steps, self.before, self.quiet = job, cmd, steps, before, quiet
        self.lines: list[str] = []
        self.describe, self.on_end = describe, on_end
        self.marks: list[tuple[str, int]] = []
        self.buf = b""
        self.container = eConsoleAppContainer()
        self.container.dataAvail.append(self._data)
        self.container.appClosed.append(self._closed)

    def start(self) -> None:
        self.container.execute(self.cmd)

    def _data(self, data: bytes) -> None:
        self.buf += data
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            text = line.decode("utf-8", "replace").strip()
            m = re.match(r"^@(\w+) (\d+)$", text)
            if m:
                self.marks.append((m.group(1), int(m.group(2))))
                self.job.progress = 100.0 * (self.before + len(self.marks) - 1) / self.steps
                self.job.add(self.describe(m.group(1), int(m.group(2))))
            elif text and self.quiet:
                self.lines.append(text)
            elif text:
                self.job.add(text)

    def _closed(self, retval: int | None) -> None:
        global _active
        self._data(b"\n")
        _active = None
        self.on_end(self, retval)


_active: _Run | None = None  # keeps the running command (and its container) alive


def _check_idle() -> None:
    ctl = controller()
    if ctl.busy():
        raise Busy("A %s is running: wait for it to end" % ctl.current_job().kind)


def _start(job: Job, cmd: str, steps: int, describe: Callable[[str, int], str],
           on_end: Callable[[_Run, int | None], None], before: int = 0, quiet: bool = False) -> Job:
    global _active
    controller().job = job
    _active = _Run(job, cmd, steps, describe, on_end, before, quiet)
    _active.start()
    return job


def remove(ids: object) -> Job:
    """Back up, then remove, the plugins with these ids (as the page sends them), as a job."""
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise ValueError("Give the plugins to remove: {\"ids\": [\"Extensions/Name\", ...]}")
    _check_idle()
    wanted = list(dict.fromkeys(ids))
    plugins, packages, files = _state()
    units = _units(wanted, plugins, packages, files)
    titles = {p["id"]: p["title"] for p in plugins}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    archives = _prepare_backups(units, titles, stamp)
    job = Job("plugins", {"action": "remove", "plugins": wanted})
    job.result = {"action": "remove", "units": [{k: u[k] for k in ("label", "package", "plugins")} for u in units],
                  "backups": archives, "removed": []}
    job.add("Removing %s (%d %s)" % (", ".join(titles.get(i, i) for i in wanted), len(units),
                                     "package or folder" if len(units) == 1 else "packages or folders"))

    def describe(step: str, n: int) -> str:
        return ("Backing up %s" if step == "backup" else "Removing %s") % units[n]["label"]

    def ended(run: _Run, retval: int | None) -> None:
        global _restart_needed
        removing = [n for step, n in run.marks if step == "remove"]
        done = removing if not retval else removing[:-1]  # the last one started failed
        job.result["removed"] = [units[n]["label"] for n in done]
        if done:
            _restart_needed = True
        if not retval:
            job.end("done", "Removed: %s. Backups in %s. Restart the TV interface to update its menus."
                    % (", ".join(job.result["removed"]), BACKUP_DIR))
        elif not removing:  # a backup failed: nothing was removed, drop this run's archives
            _drop_backups(units, stamp)
            job.result["backups"] = []
            job.end("error", "A backup failed (exit %s): nothing was removed" % retval)
        else:
            job.end("error", "Removing %s failed (exit %s)%s" % (
                units[removing[-1]]["label"], retval,
                "; removed before it: %s" % ", ".join(job.result["removed"]) if done else ": nothing was removed"))
        log("plugins: %s" % job.message)

    return _start(job, command(units, stamp), 2 * len(units), describe, ended)


def _backup(name: object) -> Json:
    """The backup a page names (its archive's file name); ValueError if there is none."""
    found = [b for b in backups() if b["file"] == name] if isinstance(name, str) else []
    if not found:
        raise ValueError("No such backup: %s" % name)
    return found[0]


def restore(name: object) -> Job:
    """Unpack a backup where its files were, as a job. Once that worked the backup goes: it is what is
    installed now, and removing the plugin again makes a new one."""
    b = _backup(name)
    _check_idle()
    archive = os.path.join(_rooted(BACKUP_DIR), b["file"])
    titles = b.get("titles")
    label = ", ".join(map(str, titles)) if isinstance(titles, list) and titles else str(b.get("label") or b["file"])
    job = Job("plugins", {"action": "restore", "backup": b["file"]})
    job.result = {"action": "restore", "backup": b["file"]}
    job.add("Restoring %s from %s" % (label, b["file"]))

    def ended(run: _Run, retval: int | None) -> None:
        global _restart_needed
        if retval:
            job.end("error", "Restoring %s failed (exit %s)" % (label, retval))
            return
        _restart_needed = True
        try:
            _delete_backup(b)
        except OSError as e:  # the plugin is back all the same
            log("plugins: can't delete the backup %s: %s" % (b["file"], e))
        note = (" opkg no longer lists the package %s: it is back as files only." % b["package"]) if b.get("package") else ""
        job.end("done", "Restored %s. Restart the TV interface to load it.%s" % (label, note))

    cmd = "(echo @restore 0; tar xzf %s -C %s && sync) </dev/null 2>&1" % (shlex.quote(archive), shlex.quote(ROOT))
    return _start(job, cmd, 1, lambda step, n: "Unpacking %s" % b["file"], ended)


def _delete_backup(b: Json) -> None:
    base = os.path.join(_rooted(BACKUP_DIR), b["file"][:-len(".tar.gz")])
    for path in _archive_paths(base):
        if os.path.exists(path):
            os.remove(path)
    log("plugins: deleted backup %s" % b["file"])


def delete_backup(name: object) -> Json:
    b = _backup(name)
    _check_idle()
    _delete_backup(b)
    return {"deleted": b["file"], "backups": backups()}


def restart() -> Json:
    """Restart the GUI (Enigma2's own way, as its menu does), so the TV's menus follow."""
    _check_idle()
    from Screens.Standby import TryQuitMainloop
    session = controller().session

    def go() -> None:
        log("plugins: restarting the GUI")
        session.open(TryQuitMainloop, 3)
    # half a second later: this answer leaves first (the restart drops the connection)
    global _restart_timer
    timer = _restart_timer = eTimer()  # kept: a timer nothing holds is destroyed and never fires
    timer.callback.append(go)
    timer.start(RESTART_DELAY_MS, True)
    # the page waits for GET status to give another gui_started
    return {"restarting": True, "gui_started": core.STARTED}


RESTART_DELAY_MS = 500
_restart_timer: object = None
