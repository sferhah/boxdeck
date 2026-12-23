"""The Images screen: the receiver's systems (multiboot), restarting into another one, removing one,
installing one. slots.py does the work, the slow part of it in a process of its own that this module
follows as a job; the lists that take time (sizes, images to download) are read in threads."""
from __future__ import annotations
import json
import os
import re
import secrets
import shlex
import threading
import time
import urllib.request
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit

from enigma import eConsoleAppContainer, eTimer

from . import core, slots
from .core import Busy, Job, Json, PLUGIN_DIR, controller, log
from .slots import Failed

# Where image makers list their images for a receiver, by the name they give it: {title: {file: facts}}
SOURCES = [("openATV", "https://images.mynonpublic.com/openatv/json/%s"),
           ("OpenPLi", "https://downloads.openpli.org/json/%s")]
CATALOG_AGE = 3600.0  # seconds a list is kept
PIECE = 8 * slots.MB  # the largest piece of an upload
PAGE_FILE = "boxdeck-image-page.json"  # the web page of images the user chose
MODELS_FILE = "boxdeck-models.json"  # the names images gave this receiver: kept when an image is removed

_sizes: Json = {"busy": False, "of": {}, "wanted": True}
_catalog: Json = {"busy": False, "at": 0.0, "images": [], "error": None}
_page: Json = {"busy": False, "at": 0.0, "url": None, "images": [], "hidden": 0, "error": None}
_upload: Json = {"token": None, "size": 0, "done": 0}


def _in_thread(work: Callable[[], None]) -> None:
    """The TV interface must not wait for the network or the storage."""
    threading.Thread(target=work, name="boxdeck-images", daemon=True).start()


def _models(found: list[str]) -> list[str]:
    """The names installed images give this receiver, with those of images no longer there."""
    path = os.path.join(core.E2DIR, MODELS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            known = {m for m in json.load(f) if isinstance(m, str) and re.match(r"^[\w.-]+$", m)}
    except (OSError, ValueError, TypeError):
        known = set()
    both = known | set(found)
    if both != known:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(sorted(both), f)
        except OSError as e:
            log("images: %s" % e)
    return sorted(both)


def summary() -> Json:
    """{"supported", "why" (not), "slots": [...], "free", "total", "sizes_busy"}"""
    try:
        s = slots.summary()
    except (Failed, OSError) as e:
        return {"supported": False, "why": str(e), "slots": []}
    s["models"] = _models(s["models"])
    if _sizes["wanted"] and not _sizes["busy"] and not controller().busy():
        _sizes.update(busy=True, wanted=False)
        _in_thread(_read_sizes)
    for slot in s["slots"]:
        slot["size"] = _sizes["of"].get(slot["id"]) if slot["state"] in ("system", "unfinished") else None
    return dict(s, supported=True, why=None, sizes_busy=_sizes["busy"])


def _read_sizes() -> None:
    try:
        _sizes["of"] = slots.sizes()
    except Exception as e:
        log("images: sizes: %s" % e)
    finally:
        _sizes["busy"] = False


# ---------------------------------------------------------------- images to download

def catalog() -> Json:
    """{"busy", "images": [{"title", "name", "url", "size", "date"}], "error"}; asked again until not busy."""
    if not _catalog["busy"] and time.time() - _catalog["at"] > CATALOG_AGE:
        try:
            models = _models(slots.summary()["models"])
        except (Failed, OSError) as e:
            return {"busy": False, "images": [], "error": str(e)}
        _catalog.update(busy=True, error=None)
        _in_thread(lambda: _read_catalog(models))
    return {k: _catalog[k] for k in ("busy", "images", "error")}


def _fetch(url: str) -> object:
    ask = urllib.request.Request(url, headers={"User-Agent": "BoxDeck"})
    with urllib.request.urlopen(ask, timeout=15) as answer:
        return json.loads(answer.read(8 * slots.MB).decode("utf-8", "replace"))


def _read_catalog(models: list[str]) -> None:
    found: list[Json] = []
    failed: list[str] = []
    try:
        for maker, address in SOURCES:
            for model in models:
                try:
                    found += listed(maker, _fetch(address % model))
                except Exception as e:  # no network, or an answer in another form
                    log("images: %s for %s: %s" % (maker, model, e))
                    if maker not in failed:
                        failed.append(maker)
        _catalog.update(images=found, error="No answer from %s" % " and ".join(failed) if failed else None,
                        at=0.0 if failed else time.time())
    finally:
        _catalog["busy"] = False


def listed(maker: str, answer: object) -> list[Json]:
    """The newest image of each version in a maker's list: the newest version first, and last those the
    maker no longer updates (EOL, end of life)."""
    versions: list[Json] = []
    for title, files in answer.items() if isinstance(answer, dict) else []:
        images = []
        for f in files.values() if isinstance(files, dict) else []:
            url, size = str(f.get("link") or ""), int(f.get("size") or 0)
            name = str(f.get("name") or os.path.basename(url))
            date = built(name) or time.strftime("%Y-%m-%d", time.localtime(int(f.get("date") or 0)))  # else: put online
            if url.startswith("https://") and url.endswith(".zip"):
                title = str(title)
                images.append({"title": title if maker.lower() in title.lower() else "%s %s" % (maker, title),
                               "name": name, "url": url, "size": size, "date": date})
        if images:
            versions.append(max(images, key=lambda i: (i["date"], i["name"])))
    versions.sort(key=lambda i: str(i["date"]), reverse=True)
    return sorted(versions, key=lambda i: re.search(r"\bEOL\b", i["title"]) is not None)


def built(name: str) -> str | None:
    """The day in an image's file name, as "2026-12-23"."""
    found = re.search(r"(?<!\d)(20\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)", name)
    return "-".join(found.groups()) if found else None


# ---------------------------------------------------------------- images on a web page

class _Links(HTMLParser):
    def __init__(self) -> None:
        HTMLParser.__init__(self)
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.found += [v for k, v in attrs if tag == "a" and k == "href" and v]


def _page_file() -> str:
    return os.path.join(core.E2DIR, PAGE_FILE)


def page(url: object = None) -> Json:
    """{"url", "busy", "images": [{"maker", "name", "url", "date", "backup"}], "hidden", "error"} of the
    web page chosen; url: choose this one. Asked again until not busy."""
    if url is None:
        if _page["url"] is None:
            try:
                with open(_page_file(), encoding="utf-8") as f:
                    _page["url"] = str(json.load(f)["url"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if _page["url"] and not _page["busy"] and time.time() - _page["at"] > CATALOG_AGE:
            _begin_page(_page["url"])
    else:
        if not isinstance(url, str) or not re.match(r"^https?://[^\s/]+\S*$", url.strip(), re.I):
            raise ValueError("Give the page's address: https://...")
        if _page["busy"]:
            raise Busy("Another page is being read: try again shortly")
        _begin_page(url.strip())
    return {k: _page[k] for k in ("url", "busy", "images", "hidden", "error")}


def _begin_page(url: str) -> None:
    try:
        models = _models(slots.summary()["models"])
    except (Failed, OSError) as e:
        raise ValueError(str(e)) from None
    _page.update(busy=True, error=None, at=time.time(), url=url, images=[], hidden=0)
    _in_thread(lambda: _read_page(url, models))


def _get_page(url: str) -> tuple[str, str]:
    """(its address after any redirection, its HTML)"""
    ask = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; BoxDeck)"})
    with urllib.request.urlopen(ask, timeout=20) as answer:
        return str(answer.geturl()), answer.read(8 * slots.MB).decode("utf-8", "replace")


def _read_page(url: str, models: list[str]) -> None:
    try:
        address, text = _get_page(url)
        images, hidden = on_page(address, text, models)
        _page.update(images=images, hidden=hidden, error=None if images else "No image file (.zip) on that page")
        if images:  # remembered for next time
            with open(_page_file(), "w", encoding="utf-8") as f:
                json.dump({"url": url}, f)
    except Exception as e:
        log("images: page: %s" % e)
        _page.update(error="The page could not be read: %s" % (getattr(e, "reason", None) or e))
    finally:
        _page["busy"] = False


def on_page(address: str, text: str, models: list[str]) -> tuple[list[Json], int]:
    """The image files a page links to, and how many more name no model of this receiver (none are left
    out if that is all of them: the check before installing decides). By maker (the file's folder), in
    the page's order; in each the clean images first, the newest first."""
    links = _Links()
    links.feed(text)
    found: dict[str, Json] = {}
    for href in links.found:
        url = quote(urljoin(address, href.strip()), safe="%/:=&?~+!$,;'@()*[]")
        parts = urlsplit(url)
        path = unquote(parts.path).split("/")
        if parts.scheme not in ("http", "https") or not path[-1].lower().endswith(".zip"):
            continue
        found.setdefault(url, {"maker": path[-2] if len(path) > 2 else parts.netloc, "name": path[-1], "url": url,
                               "date": built(path[-1]), "backup": "backup" in path[-1].lower()})
    every = list(found.values())
    ours = [i for i in every if any(m in i["name"].lower() for m in models)] or every
    makers = list(dict.fromkeys(i["maker"] for i in ours))
    ours.sort(key=lambda i: str(i["date"] or ""), reverse=True)
    ours.sort(key=lambda i: (makers.index(i["maker"]), i["backup"]))
    return ours, len(every) - len(ours)


# ---------------------------------------------------------------- an image file from the browser

def open_upload(size: int) -> Json:
    if controller().busy():
        raise Busy("A %s is running: wait for it to end" % controller().current_job().kind)
    if size < 1:
        raise ValueError("The file is empty")
    slots.clean_work()
    try:
        slots.room_for(size)
    except Failed as e:
        raise ValueError(str(e)) from None
    os.makedirs(slots.WORK, mode=0o700, exist_ok=True)
    with open(_uploaded(), "wb"):
        pass
    _upload.update(token=secrets.token_urlsafe(18), size=size, done=0)
    return {"token": _upload["token"], "piece": PIECE // 2}


def _uploaded() -> str:
    return os.path.join(slots.WORK, "upload.zip")


def add_piece(token: str, at: int, data: bytes) -> int:
    """The next piece of the file; gives how much is there. A piece sent again is taken once."""
    if not _upload["token"] or not secrets.compare_digest(token.encode(), str(_upload["token"]).encode()):
        raise ValueError("This upload has ended: start again")
    if at + len(data) == _upload["done"] and data:
        return int(_upload["done"])
    if at != _upload["done"] or len(data) > PIECE or at + len(data) > _upload["size"]:
        raise ValueError("A piece of the file is missing: start again")
    if at == 0 and not data.startswith(b"PK"):
        raise ValueError("This isn't an image file (.zip)")
    with open(_uploaded(), "ab") as f:
        f.write(data)
    _upload["done"] += len(data)
    return int(_upload["done"])


# ---------------------------------------------------------------- the changes

def check(path: str, body: Json) -> None:
    """ValueError for a mistake that can be told without the password."""
    if path == "images/upload":
        return
    found = slots.summary() if path in ("images/start", "images/remove", "images/install") else {"slots": []}
    slot = next((s for s in found["slots"] if s["id"] == body.get("id")), None)
    if slot is None:
        raise ValueError("No such system: reload the page")
    if path == "images/start":
        return
    if slot["locked"]:
        raise ValueError("Not touched: %s" % slot["locked"])
    if path == "images/remove" and slot["state"] == "empty":
        raise ValueError("There is no system there")
    if slot["state"] == "system" and str(body.get("confirm") or "").strip().lower() != str(slot["name"]).lower():
        raise ValueError("To confirm, type the name of the system that will be deleted: %s" % slot["name"])
    if path == "images/install":
        _source(body)


def _source(body: Json) -> str:
    """The address, or the uploaded file's path."""
    if body.get("upload"):
        if body["upload"] != _upload["token"] or _upload["done"] != _upload["size"]:
            raise ValueError("The file has not arrived whole: start again")
        return _uploaded()
    url = str(body.get("url") or "").strip()
    if not re.match(r"^https?://[^\s/]+/\S+$", url, re.I):
        raise ValueError("Give the image's address: https://...")
    return url


def start(folder: str, back: bool) -> Json:
    """Restart the receiver into another system, Enigma2's own way (as its menu does)."""
    ctl = controller()
    ctl._check_free()
    try:
        name = slots.prepare_start(folder, back)
    except Failed as e:
        raise ValueError(str(e)) from None
    _reboot(name)
    return {"restarting": True, "name": name}


def power(what: object) -> Json:
    """"restart" the receiver (into the image set to start next), or put it in "standby", or "wake" it."""
    ctl = controller()
    from Screens import Standby
    if what == "restart":
        ctl._check_free()
        _reboot("the next image")
        return {"restarting": True}
    if what == "standby":
        if Standby.inStandby is None:
            ctl.session.open(Standby.Standby)
    elif what == "wake":
        if Standby.inStandby is not None:
            Standby.inStandby.Power()  # what the remote's power key does there
    else:
        raise ValueError('Give {"do": "restart", "standby" or "wake"}')
    return {"standby": Standby.inStandby is not None}


def _reboot(name: str) -> None:
    ctl = controller()
    from Screens.Standby import TryQuitMainloop

    def go() -> None:
        log("images: restarting into %s" % name)
        ctl.session.open(TryQuitMainloop, REBOOT)
    global _timer
    timer = _timer = eTimer()  # half a second later: this answer leaves first. Kept, or it never fires
    timer.callback.append(go)
    timer.start(500, True)


REBOOT = 2  # TryQuitMainloop's: the whole receiver (3 is the TV interface)
_timer: object = None


class _Run(object):
    """slots.py's process, followed as a job."""

    def __init__(self, job: Job, order: Json) -> None:
        self.job, self.order = job, order
        self.buf = b""
        self.outcome: tuple[str, str] | None = None
        self.committed = False
        self.container = eConsoleAppContainer()
        self.container.dataAvail.append(self._data)
        self.container.appClosed.append(self._closed)

    def start(self) -> None:
        self.container.execute("PYTHONPATH=%s nice -n 10 python3 -m BoxDeck.slots %s </dev/null 2>&1"
                               % (shlex.quote(os.path.dirname(PLUGIN_DIR)), shlex.quote(json.dumps(self.order))))

    def _data(self, data: bytes) -> None:
        self.buf += data
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            text = line.decode("utf-8", "replace").strip()
            kind, _, rest = text.partition(" ")
            if kind == "@progress":
                self.job.progress = float(rest)
            elif kind in ("@step", "@log"):
                self.job.add(rest)
            elif kind == "@committed":
                self.committed = True
                self.job.result = {"abortable": False}
            elif kind in ("@done", "@error", "@cancelled"):
                self.outcome = kind[1:], rest
            elif text:
                self.job.add(text)

    def _closed(self, retval: int | None) -> None:
        global _active
        self._data(b"\n")
        _active = None
        _sizes["wanted"] = True
        _upload.update(token=None, size=0, done=0)
        kind, text = self.outcome or ("error", "The work stopped before its end (exit %s): look at the log" % retval)
        self.job.result = {"abortable": False}
        if kind == "cancelled":
            self.job.end("cancelled", "Cancelled: nothing was changed")
        else:
            self.job.end("done" if kind == "done" else "error", text)


_active: _Run | None = None  # keeps the running process (and its container) alive


def _begin(params: Json, order: Json, first: str) -> Job:
    global _active
    ctl = controller()
    if ctl.busy():
        raise Busy("A %s is running: wait for it to end" % ctl.current_job().kind)
    flag = os.path.join(slots.WORK, "cancel")
    if os.path.exists(flag):
        os.unlink(flag)
    job = ctl.job = Job("images", params)
    job.result = {"abortable": True}
    job.add(first)
    _active = _Run(job, dict(order, flag=flag))
    _active.start()
    return job


def remove(body: Json) -> Job:
    folder = str(body["id"])
    return _begin({"action": "remove", "id": folder}, {"do": "remove", "folder": folder}, "Removing a system")


def install(body: Json) -> Job:
    folder = str(body["id"])
    models = _models(slots.summary()["models"])
    return _begin({"action": "install", "id": folder},
                  {"do": "install", "folder": folder, "source": _source(body), "models": models,
                   "keys": body.get("keys") is True, "boxdeck": body.get("boxdeck") is True,
                   "root_password": body.get("root_password") is True}, "Installing a system")


def abort() -> bool:
    """Ask the process to stop; it does unless it already began to change something."""
    if _active is None or _active.committed:
        return False
    os.makedirs(slots.WORK, mode=0o700, exist_ok=True)
    with open(os.path.join(slots.WORK, "cancel"), "w"):
        pass
    return True
