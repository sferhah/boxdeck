"""The favourites lists, for the page's manager: what they hold, saving a whole set of changes at once, and backups.

The page never gets a web address (an IPTV entry's can hold a login): it names an entry by its list and its place there, and
the line itself is copied here. It also says which version of each list it has read, so a list changed meanwhile, on the TV
say, is never overwritten. Every change is written on the main loop, after a backup of all the lists.
The lists of an IPTV source (sources.py) are written again every day: they can be placed, hidden and copied from, no more."""
from __future__ import annotations
import hashlib
import os
import re
import time
import unicodedata
import zipfile

from enigma import eDVBDB

from . import core, iptv, plugins, sources
from .core import HIDDEN, Busy, Json, ServiceKey, controller, pos_label

KEPT = 30  # backups
TITLE = 64  # flags of an entry
MAX_NAME = 100
# The types of a broadcast channel that the TV shows as TV and as radio; the others are data, or a provider's own
TYPES = {"tv": (1, 17, 22, 25, 31, 32, 134, 195, 211), "radio": (2, 10)}
_FILE = re.compile(r'FROM BOUQUET "([^"/\\]+)"')
_BACKUP = re.compile(r"lists-(\d{8}-\d{6}(?:-\d+)?)\.zip$")
CHANGED = "The favourites lists were changed meanwhile, on the TV or elsewhere: nothing was saved. Discard your changes to read them again."

Entry = list[str]  # its lines in the file: #SERVICE, then #DESCRIPTION if it has one


def _top(kind: str) -> str:
    if kind not in ("tv", "radio"):
        raise ValueError("kind must be tv or radio")
    return "bouquets." + kind


def _path(name: str) -> str:
    return os.path.join(core.E2DIR, name)


def _text(name: str) -> str:
    try:
        with open(_path(name), encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _version(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _write(name: str, text: str) -> None:
    """Whole or not at all."""
    tmp = _path(name + ".tmp")
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
        f.write(text)
    os.replace(tmp, _path(name))


def _shown(text: str) -> str:
    """As JSON can hold it: a byte that isn't UTF-8 shows as a question mark; the file keeps it."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _split(text: str) -> tuple[str, list[str], list[Entry]]:
    """(name, the other lines before the first entry, the entries) of a list."""
    name, head, entries = "", list[str](), list[Entry]()
    for line in text.replace("\r", "").split("\n"):
        if line.startswith("#NAME") and not entries:
            name = line[5:].strip()
        elif line.startswith("#SERVICE"):
            entries.append([line])
        elif line.strip():
            (entries[-1] if entries else head).append(line)
    return name, head, entries


def _join(name: str, head: list[str], entries: list[Entry]) -> str:
    return "\n".join(["#NAME %s" % name, *head, *(line for e in entries for line in e)]) + "\n"


def _ref(entry: Entry) -> str:
    return entry[0][8:].lstrip(": ").strip()


def _description(entry: Entry) -> str:
    return next((line[12:].lstrip(": ").strip() for line in entry[1:] if line.startswith("#DESCRIPTION")), "")


def _registered(top: str) -> list[tuple[str, str]]:
    """[(list file, its line in bouquets.tv)], those whose file exists, each once."""
    out: dict[str, str] = {}
    for line in _text(top).replace("\r", "").split("\n"):
        m = _FILE.search(line)
        if m and line.startswith("#SERVICE") and os.path.exists(_path(m.group(1))):
            out.setdefault(m.group(1), line)
    return list(out.items())


def _flags(line: str) -> int:
    m = re.match(r"#SERVICE:? *\d+:(\d+):", line)
    return int(m.group(1)) if m else 0


def _hide(line: str, hidden: bool) -> str:
    flags = _flags(line) | HIDDEN if hidden else _flags(line) & ~HIDDEN
    return re.sub(r"^(#SERVICE:? *\d+:)\d+:", lambda m: "%s%d:" % (m.group(1), flags), line)


def _ours(name: str) -> bool:
    """Whether it is an IPTV source's."""
    return name.startswith("userbouquet.boxdeck_")


def _clean(name: object) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in str(name or "")).split())[:MAX_NAME]
    if not text:
        raise ValueError("Give a name")
    return text


# ---------------------------------------------------------------- reading


class _Known(object):
    """What the receiver knows of the channels, read once for an answer."""

    def __init__(self) -> None:
        self.ctl = controller()
        self.names = self.ctl._load_services()
        self.configured = self.ctl._configured_positions()

    def missing(self, key: ServiceKey | None) -> str:
        """"dead" (on a satellite received here, no longer broadcast), "elsewhere" (on another one), "" otherwise."""
        return "" if key is None or key in self.names else self.ctl._missing_kind(key, self.configured)


def _details() -> dict[ServiceKey, tuple[int, str]]:
    """{channel: (its type, its provider)}, from the channel list on disk (read after _load_services(), which has Enigma2 write it)."""
    out: dict[ServiceKey, tuple[int, str]] = {}

    def add(head: str, more: str) -> None:
        f = head.split(":")
        m = re.search(r"(?:^|,)p:([^,]*)", more)
        try:
            out[(int(f[0], 16), int(f[2], 16), int(f[3], 16), int(f[1], 16))] = (int(f[4]), m.group(1) if m else "")
        except (IndexError, ValueError):
            pass
    if os.path.exists(_path("lamedb5")):
        for line in core._read_lines(_path("lamedb5")):
            if line.startswith("s:"):
                head, _, more = line[2:].partition(",")
                add(head, more.rpartition('"')[2])
        return out
    try:
        lines = core._read_lines(_path("lamedb"))
        at = lines.index("services") + 1
    except (OSError, ValueError):
        return out
    while at + 2 < len(lines) and lines[at] != "end":
        add(lines[at], lines[at + 2])
        at += 3
    return out


def _id(key: ServiceKey) -> str:
    return "%X:%X:%X:%X" % key


def channels(kind: str) -> Json:
    """Every channel the receiver's scans found, for the page's search. id: as in contents(). in: the lists that have it, by their
    place in "lists"."""
    top, known, details = _top(kind), _Known(), _details()
    files, where = [name for name, _ in _registered(top)], dict[ServiceKey, list[int]]()
    for i, name in enumerate(files):
        for key in {known.ctl._classify(_ref(e))[1] for e in _split(_text(name))[2]}:
            if key is not None:
                where.setdefault(key, []).append(i)
    out: list[Json] = []
    for key, name in known.names.items():
        service, provider = details.get(key, (0, ""))
        if service in TYPES[kind]:
            sat = known.ctl._sat_of(key)
            out.append({"id": _id(key), "name": _shown(name) or _id(key), "satellite": None if sat is None else pos_label(sat),
                        "provider": _shown(provider), "in": where.get(key, [])})
    return {"lists": files, "channels": out}


def summary(kind: str) -> Json:
    """The lists in their order. version: of the order; the page sends it back with its changes."""
    top, known = _top(kind), _Known()
    out: list[Json] = []
    for name, line in _registered(top):
        title, _, entries = _split(_text(name))
        found = [known.ctl._classify(_ref(e)) for e in entries]
        out.append({"file": name, "name": _shown(title) or name, "hidden": bool(_flags(line) & HIDDEN), "source": _ours(name),
                    "channels": sum(k in ("dvb", "iptv") for k, _ in found), "dead": sum(known.missing(key) == "dead" for _, key in found)})
    return {"kind": kind, "version": _version(_text(top)), "lists": out}


def contents(name: str) -> Json:
    """A list's entries, in order: their place in it is how the page names them. id: the same for the same channel, so the
    page finds those that are there twice."""
    if name not in controller()._bouquet_files():
        raise ValueError("Unknown favourites list: %s" % name)
    text, known = _text(name), _Known()
    details = _details()
    out: list[Json] = []
    for e in _split(text)[2]:
        ref, desc = _ref(e), _description(e)
        kind, key = known.ctl._classify(ref)
        f = ref.split(":")
        item: Json = {"type": {"dvb": "channel", "iptv": "iptv", "marker": "title", "bouquet": "list"}.get(kind, "other"),
                      "name": _shown(iptv.name_of(ref, desc) if kind == "iptv" else desc or iptv.name_of(ref, "") if len(f) > 11 else desc)}
        if kind == "marker" and not desc and not "".join(f[11:]).strip():
            item["name"] = ""  # an empty line, or a number left out
        elif kind == "bouquet":
            m = _FILE.search(ref)
            item["name"] = _shown(desc or (_split(_text(m.group(1)))[0] if m else "")) or "?"
        elif kind == "iptv":
            item["id"] = hashlib.sha256(":".join(f[:11]).upper().encode("utf-8", "surrogateescape")).hexdigest()[:12]
        if key is not None:
            sat = known.ctl._sat_of(key)
            item["name"] = item["name"] or known.names.get(key) or ":".join(f[:10])
            item.update(satellite=None if sat is None else pos_label(sat), provider=details.get(key, (0, ""))[1], missing=known.missing(key), id=_id(key))
        out.append(item)
    return {"file": name, "version": _version(text), "entries": out}


# ---------------------------------------------------------------- saving


def _named(entry: Entry, name: str) -> Entry:
    """The entry under another name. The TV shows #DESCRIPTION; the name in the reference says that it was given on purpose."""
    f = _ref(entry).split(":")
    if len(f) < 10:
        return entry
    path = f[10] if len(f) > 10 else ""
    line = entry[0]
    if len(f) <= 12 or not path:  # else an address with bare colons in it, which a name after it would spoil
        line = "#SERVICE %s:%s:%s" % (":".join(f[:10]), path, sources._escape(name))
    return [line, "#DESCRIPTION %s" % name, *(x for x in entry[1:] if not x.startswith("#DESCRIPTION"))]


def _numbered(entries: list[Entry]) -> list[Entry]:
    """Enigma2 tells the titles of a list apart by their number: a second one with the same gets another."""
    seen: set[str] = set()
    out = []
    for e in entries:
        f = _ref(e).split(":")
        if len(f) > 9 and f[1].isdigit() and int(f[1]) & TITLE:
            number, n = f[2].upper(), 1
            while f[1] + ":" + number in seen:
                number, n = "%X" % n, n + 1
            seen.add(f[1] + ":" + number)
            if number != f[2].upper():
                e = ["#SERVICE %s" % ":".join([*f[:2], number, *f[3:]]), *e[1:]]
        out.append(e)
    return out


def _new_file(name: str, kind: str, taken: set[str]) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:40] or "list"
    if base.startswith("boxdeck"):
        base = "list_" + base  # else it would pass for an IPTV source's
    n, file = 1, "userbouquet.%s.%s" % (base, kind)
    while file in taken or os.path.exists(_path(file)):
        n += 1
        file = "userbouquet.%s_%d.%s" % (base, n, kind)
    taken.add(file)
    return file


def _not_scanning() -> None:
    if controller().busy():
        raise Busy("Another job is running: try again when it has ended")


def save(kind: str, body: Json) -> Json:
    """All the changes, or none. body:
    version: of the lists' order, as summary() gave it; versions: {file: version} of every list whose entries are named below.
    lists: all of them in their new order, each {"file", "hidden"}, with "name" if renamed and "entries" if they changed;
    a new one has no "file". An entry is [file, place] or [file, place, new name]; a new title is its text; a channel of the
    receiver's, from channels(), is {"channel": its id}, with "name" if renamed.
    deleted: the files of the lists to delete."""
    _not_scanning()
    top = _top(kind)
    before = _text(top)
    if body.get("version") != _version(before):
        raise Busy(CHANGED)
    there = dict(_registered(top))
    wanted, versions = body["lists"], body.get("versions") or {}
    deleted = set(body.get("deleted") or [])
    files = [w["file"] for w in wanted if w.get("file")]
    if sorted([*files, *deleted]) != sorted(there):  # a list neither kept nor deleted: the page and the receiver don't agree
        raise ValueError("The lists sent aren't those of the receiver")
    if any(_ours(f) for f in deleted):
        raise ValueError("The lists of an IPTV source can't be changed here")
    readable = set(controller()._bouquet_files())
    read: dict[str, list[Entry]] = {}
    for name, version in versions.items():
        if name not in readable:
            raise Busy(CHANGED)
        text = _text(name)
        if version != _version(text):
            raise Busy(CHANGED)
        read[name] = _split(text)[2]

    services: dict[str, str] = {}  # {a channel's id: its reference}, read when first needed

    def service(which: str) -> Entry:
        if not services:
            controller()._load_services()
            services.update({_id(key): "1:0:%X:%s:0:0:0:" % (t, _id(key)) for key, (t, _) in _details().items()})
        if which not in services:
            raise ValueError("Unknown entry: %s" % which)
        return ["#SERVICE %s" % services[which]]

    def entry(e: str | list[object] | Json) -> Entry:
        if isinstance(e, dict):
            found = service(str(e.get("channel")))
            return _named(found, _clean(e["name"])) if "name" in e else found
        if isinstance(e, str):
            title = _clean(e)
            return ["#SERVICE 1:64:0:0:0:0:0:0:0:0::%s" % sources._escape(title), "#DESCRIPTION %s" % title]
        name, at = str(e[0]), int(str(e[1]))
        if name not in read or not 0 <= at < len(read[name]):
            raise ValueError("Unknown entry: %s %d" % (name, at))
        return _named(read[name][at], _clean(e[2])) if len(e) > 2 else read[name][at]

    texts: dict[str, str] = {}
    lines: list[str] = []
    taken = set(there)
    for w in wanted:
        name = w.get("file") or ""
        if name and _ours(name) and ("name" in w or "entries" in w):
            raise ValueError("The lists of an IPTV source can't be changed here")
        title, head, entries = _split(_text(name)) if name else ("", [], [])
        if "name" in w or not name:
            title = _clean(w.get("name"))
        if "entries" in w:
            if name and name not in read:  # replaced only by a page that knows what it holds now
                raise Busy(CHANGED)
            entries = _numbered([entry(e) for e in w["entries"]])
        if not name:
            name = _new_file(title, kind, taken)
            there[name] = '#SERVICE 1:7:%d:0:0:0:0:0:0:0:FROM BOUQUET "%s" ORDER BY bouquet' % (2 if kind == "radio" else 1, name)
            texts[name] = _join(title, head, entries)
        elif "name" in w or "entries" in w:
            texts[name] = _join(title, head, entries)
        lines.append(_hide(there[name], bool(w.get("hidden"))))
    backup = _back_up()
    _apply(top, before, lines, texts, deleted)
    return dict(summary(kind), backup=backup)


def _apply(top: str, before: str, lines: list[str], texts: dict[str, str], deleted: set[str]) -> None:
    """The lists first, then their order, then the deletions: stopped anywhere, each list named is there."""
    for name, text in texts.items():
        _write(name, text)
    others = [x for x in before.replace("\r", "").split("\n") if x.strip() and not _named_there(x)]
    if not any(x.startswith("#NAME") for x in others):
        others.insert(0, "#NAME Bouquets (%s)" % top.split(".")[1].upper())
    _write(top, "\n".join([*(x for x in others if not x.startswith("#SERVICE")), *lines, *(x for x in others if x.startswith("#SERVICE"))]) + "\n")
    for name in deleted:
        os.remove(_path(name))
    eDVBDB.getInstance().reloadBouquets()


def _named_there(line: str) -> bool:
    """Whether the line of bouquets.tv is a list's whose file exists: the others stay as they are, at the end."""
    m = _FILE.search(line)
    return bool(m and line.startswith("#SERVICE") and os.path.exists(_path(m.group(1))))


# ---------------------------------------------------------------- backups


def _folder() -> str:
    return os.path.join(core.E2DIR, os.path.basename(core.BACKUP_DIR))


def _is_list(name: str) -> bool:
    return bool(re.match(r"(bouquets|(userbouquet|subbouquet|alternatives)\.[^/\\]+)\.(tv|radio)$", name))


def _back_up() -> str:
    """All the lists as they are, in one file only root can read (an IPTV address can hold a login). Its id."""
    os.makedirs(_folder(), exist_ok=True)
    first = found = time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while os.path.exists(os.path.join(_folder(), "lists-%s.zip" % found)):
        n += 1
        found = "%s-%d" % (first, n)
    path = os.path.join(_folder(), "lists-%s.zip" % found)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(core.E2DIR)):
            if _is_list(name):
                z.write(_path(name), name)
    os.replace(path + ".tmp", path)
    for old in backups()[KEPT:]:
        os.remove(os.path.join(_folder(), "lists-%s.zip" % old["id"]))
    return found


def backups() -> list[Json]:
    """The newest first."""
    try:
        names = os.listdir(_folder())
    except OSError:
        return []
    ids = [m.group(1) for m in map(_BACKUP.match, names) if m]
    return [{"id": i, "time": int(time.mktime(time.strptime(i[:15], "%Y%m%d-%H%M%S")))}
            for i in sorted(ids, key=lambda i: (i[:15], int(i[16:] or 1)), reverse=True)]


def _open(which: str) -> dict[str, str]:
    """{file: text} of a backup."""
    if which not in [b["id"] for b in backups()]:
        raise ValueError("This backup is no longer there")
    with zipfile.ZipFile(os.path.join(_folder(), "lists-%s.zip" % which)) as z:
        return {n: z.read(n).decode("utf-8", "surrogateescape") for n in z.namelist() if _is_list(n)}


def _order(text: str) -> list[tuple[str, str]]:
    """[(list file, its line)] of a backup's bouquets.tv."""
    lines = [(m.group(1), line) for line in text.replace("\r", "").split("\n") for m in [_FILE.search(line)] if m and line.startswith("#SERVICE")]
    return list({name: (name, line) for name, line in reversed(lines)}.values())[::-1]


def backup_contents(which: str) -> Json:
    """The backup's lists that aren't the same now. An IPTV source's are left out: they are read from the provider."""
    kept, out = _open(which), list[Json]()
    for top in ("bouquets.tv", "bouquets.radio"):
        now = dict(_registered(top))
        for name, _ in _order(kept.get(top, "")):
            if name not in kept or _ours(name) or (name in now and _text(name) == kept[name]):
                continue
            title, _, entries = _split(kept[name])
            kinds = [controller()._classify(_ref(e))[0] for e in entries]
            out.append({"file": name, "name": _shown(title) or name, "deleted": name not in now,
                        "channels": sum(k in ("dvb", "iptv") for k in kinds)})
    written = plugins.lists_written([x["file"] for x in out])["lists"]
    for x in out:
        x["plugin"] = written.get(x["file"], "")  # it may write the list again after a return
    return {"id": which, "lists": out}


def restore(which: str, only: str = "") -> Json:
    """All the lists as they were, or only one of them. The present ones are backed up first. An IPTV source's lists stay as
    they are now, those of a source removed since don't come back."""
    _not_scanning()
    kept = _open(which)
    if only and (only not in kept or _ours(only) or only.startswith("bouquets.")):
        raise ValueError("This backup is no longer there")
    backup = _back_up()
    for top in ("bouquets.tv", "bouquets.radio"):
        if top not in kept:
            continue
        before, now, then = _text(top), _registered(top), _order(kept[top])
        lines, texts, deleted = [line for _, line in now], dict[str, str](), set[str]()
        if only:
            names, old = [name for name, _ in now], [name for name, _ in then]
            if only not in old:
                continue
            texts[only] = kept[only]
            if only not in names:  # back after the list it followed
                before_it = [names.index(n) for n in old[:old.index(only)] if n in names]
                lines.insert(before_it[-1] + 1 if before_it else 0, dict(then)[only])
        else:
            there = dict(now)
            back = [(n, line) for n, line in then if (n in there if _ours(n) else n in kept)]
            names = [n for n, _ in back]
            lines = [line for _, line in back] + [line for n, line in now if _ours(n) and n not in names]
            texts = {n: kept[n] for n in names if not _ours(n)}
            deleted = {n for n in there if not _ours(n) and n not in names}
        for name, text in list(texts.items()):  # the lists and alternatives they hold
            for inner in _FILE.findall(text):
                if inner in kept and not _ours(inner) and (not only or not os.path.exists(_path(inner))):
                    texts.setdefault(inner, kept[inner])
        _apply(top, before, lines, texts, deleted)
    return {"backup": backup}
