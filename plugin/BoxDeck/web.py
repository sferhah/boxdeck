"""HTTP side of BoxDeck, at the top of the plugin's own port 8099 (the main address; it works without
OpenWebif): the web page at /, a JSON API under /api/, /watch, /remote..., and the IPTV apps' Xtream
addresses (player_api.php, get.php, xmltv.php, live/) and the logos (picon/).
In OpenWebif (port 80), /boxdeck/X redirects to port 8099's /X, or serves the plugin there if that
port isn't open (OpenWebif gives plugins a folder of their own)."""
import json
import os
import traceback
from typing import Any

from twisted.web import resource, server

from .core import Busy, Controller, Json, PLUGIN_DIR, get_controller, log

WEB_DIR = os.path.join(PLUGIN_DIR, "web")
PAGE = os.path.join(WEB_DIR, "index.html")
WATCH_PAGE = os.path.join(WEB_DIR, "watch.html")
ICON_DIR = os.path.join(WEB_DIR, "icons")
FALLBACK_PORT = 8099
MOUNT = b"boxdeck"  # the plugin's folder in OpenWebif (port 80): /boxdeck/
# The plugin's own port, as register() left it: shown on the page and the TV screen when it failed
OWN_PORT: Json = {"port": FALLBACK_PORT, "listening": False, "error": None}
Request = Any  # a twisted.web request (Twisted has no type information on this PC)


def _json(request: Request, code: int, obj: object) -> bytes:
    request.setResponseCode(code)
    request.setHeader(b"Content-Type", b"application/json; charset=utf-8")
    request.setHeader(b"Cache-Control", b"no-store")
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Api(resource.Resource):
    isLeaf = True

    def render(self, request: Request) -> bytes:
        ctl = get_controller()
        path = "/".join(p.decode("utf-8", "replace") for p in request.postpath if p)
        method = request.method.decode()
        body: Json = {}
        if method == "POST":
            raw = request.content.read() if request.content else b""
            if raw.strip():
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except ValueError:
                    return _json(request, 400, {"error": "Body is not valid JSON"})
                if not isinstance(parsed, dict):
                    return _json(request, 400, {"error": "Body must be a JSON object"})
                body = parsed
        if ctl is None:
            return _json(request, 503, {"error": "Plugin not started yet"})
        try:
            query = {k.decode("utf-8", "replace"): v[0].decode("utf-8", "replace") for k, v in request.args.items() if v}
            if method == "GET":
                body = query
            return _json(request, 200, self.dispatch(ctl, method, path, body, request))
        except Busy as e:
            return _json(request, 409, {"error": str(e)})
        except (ValueError, KeyError, TypeError) as e:
            return _json(request, 400, {"error": str(e)})
        except Exception as e:
            log("API error on %s %s: %s" % (method, path, traceback.format_exc()))
            return _json(request, 500, {"error": "%s: %s" % (type(e).__name__, e)})

    def dispatch(self, ctl: Controller, method: str, path: str, body: Json, request: Request = None) -> object:
        """The JSON answer for one API call; body: the POST body, or the query of a GET."""
        route = (method, path)
        if route[1].startswith("signal"):
            if ctl.signal is None:
                raise Busy("The signal log has not started")
            if route == ("GET", "signal"):  # ?hours=48
                return ctl.signal.summary(min(24 * 14, max(1.0, float(body.get("hours") or 48))))
            if route == ("POST", "signal/probe"):  # measure now (with the TV on, live TV stops a few seconds)
                ctl.signal.start_probe(manual=True)
                return {"probing": True}
        if route == ("POST", "remote"):  # {"key": "ok", "long": false}: a key of the remote page
            from . import remote
            return remote.press(body.get("key"), body.get("long", False))
        if route[1].startswith("profiles"):
            from . import xtream
            if route == ("GET", "profiles"):
                return xtream.summary(_app_base(request))
            if route == ("POST", "profiles"):  # {original, username, password, bouquets, qualities}
                return {"profiles": xtream.save_profile(body)}
            if route == ("POST", "profiles/delete"):  # {"username": ...}
                return {"profiles": xtream.delete_profile(body.get("username"))}
            if route == ("GET", "profiles/password"):  # a new random one, for the page's form
                return {"password": xtream.new_password()}
        if route == ("GET", "softcam"):
            from . import softcam
            return softcam.summary()
        if route == ("POST", "softcam"):  # {"name": "oscam-emu"}: switch, as a job
            from . import softcam
            return {"job": softcam.switch(body.get("name")).to_dict()}
        if route == ("POST", "softcam/stop"):  # kill every softcam program running; the choice stays
            from . import softcam
            return softcam.stop_all()
        if route[1].startswith("plugins") or route == ("POST", "restart"):
            from . import plugins
            if route == ("GET", "plugins"):
                return plugins.summary()
            if route == ("POST", "plugins/remove"):  # {"ids": ["Extensions/Name", ...]}: back up, remove, as a job
                return {"job": plugins.remove(body.get("ids")).to_dict()}
            if route == ("POST", "plugins/restore"):  # {"backup": "Name-20261222-101500.tar.gz"}, as a job
                return {"job": plugins.restore(body.get("backup")).to_dict()}
            if route == ("POST", "plugins/backup/delete"):  # {"backup": ...}
                return plugins.delete_backup(body.get("backup"))
            if route == ("POST", "restart"):  # the GUI, so the TV's menus follow
                return plugins.restart()
        if route == ("GET", "status"):
            return dict(ctl.status(), own_port=dict(OWN_PORT))
        if route == ("GET", "tuners"):
            return {"tuners": ctl.tuners()}
        if route == ("GET", "satellites"):
            return {"satellites": ctl.satellites()}
        if route == ("GET", "job"):
            return {"job": ctl.job.to_dict() if ctl.job else None}
        if route == ("GET", "bouquets"):
            from . import watch
            return watch.bouquets()
        if route == ("GET", "channels"):
            from . import watch
            return watch.channels(body["bouquet"])
        if route == ("GET", "epg"):
            from . import watch
            return watch.epg(body["ref"])
        if route == ("GET", "qualities"):
            from . import watch
            return {"qualities": [dict(v, id=k) for k, v in watch.QUALITIES.items()]}
        if route == ("POST", "detect"):
            return {"job": ctl.start_detect(body.get("tuners"), apply=body.get("apply", False),
                                            ports=body.get("ports")).to_dict()}
        if route == ("GET", "detect"):
            return {"proposal": ctl.last_detect}
        if route == ("POST", "apply"):
            return ctl.apply(body.get("tuners"))
        if route == ("POST", "scan"):
            return {"job": ctl.start_scan(body.get("tuner"), body.get("positions"), body.get("network", True),
                                          body.get("clear", False), body.get("onlyfree", False)).to_dict()}
        if route == ("POST", "cancel"):
            return {"cancelled": ctl.cancel()}
        if route == ("GET", "favourites"):
            return ctl.favourites()
        if route == ("POST", "favourites/clean"):
            files = body.get("files") or ([body["file"]] if body.get("file") else [])
            if not files:
                raise ValueError("Give files: [...]")
            return ctl.clean_favourites(files)
        raise KeyError("No such endpoint: %s /api/%s" % (method, path))


class Stream(resource.Resource):
    """/stream?ref=SERVICE_REF&q=hd|sd|low|raw : switches the receiver to the channel and
    relays its stream (MPEG-TS), transcoded, or as broadcast with q=raw."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        """bytes for an error, or NOT_DONE_YET: the relay writes the stream as it comes."""
        ref = (request.args.get(b"ref") or [b""])[0].decode("utf-8", "replace")
        quality = (request.args.get(b"q") or [b"hd"])[0].decode("ascii", "replace")
        return start_stream(request, ref, quality)


def start_stream(request: Request, ref: str, quality: str) -> object:
    """Switches the receiver to the channel and relays it (the Watch page, IPTV apps). bytes for an
    error, or NOT_DONE_YET: the relay writes the stream as it comes."""
    from . import watch
    ctl = get_controller()
    if ctl is None:
        request.setResponseCode(503)
        return b"Plugin not started yet"
    if quality not in watch.QUALITIES and quality != "raw":
        quality = "hd"
    kind, _ = ctl._classify(ref) if ref else ("other", None)
    if kind != "dvb":
        request.setResponseCode(400)
        return b"Give ref= with a satellite channel reference"
    if ctl.busy():
        request.setResponseCode(409)
        return ("A %s is running on the receiver: watching is not possible until it ends" % ctl.current_job().kind).encode("utf-8")
    request.setHeader(b"Content-Type", b"video/mp2t")
    request.setHeader(b"Cache-Control", b"no-store")
    watch.Relay(request, ref, quality).start()
    return server.NOT_DONE_YET


def _hostname(request: Request) -> str:
    """The receiver's address as the client used it, without the port."""
    host = request.getRequestHostname() if request else "127.0.0.1"
    return host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)


def _base(request: Request) -> str:
    """http://<receiver address as the client used it>[:port]: links (streams, logos, guide) come back
    the same way, on OpenWebif's port 80 or on the plugin's own port, which works without OpenWebif."""
    port = int(request.getHost().port) if request else 80
    return "http://" + _hostname(request) + ("" if port == 80 else ":%d" % port)


def _app_base(request: Request) -> str:
    """The server address the page tells people to enter in IPTV apps: the plugin's own port, the
    only one that has the IPTV addresses, wherever the page was opened."""
    return "http://%s:%d" % (_hostname(request), OWN_PORT["port"])


def _args(request: Request) -> dict[str, str]:
    """The query (or a form POST, which some apps send), first value of each."""
    return {k.decode("utf-8", "replace"): v[0].decode("utf-8", "replace") for k, v in request.args.items() if v}


def _text(request: Request, code: int, text: str) -> bytes:
    request.setResponseCode(code)
    request.setHeader(b"Content-Type", b"text/plain; charset=utf-8")
    return text.encode("utf-8")


class Xtream(resource.Resource):
    """The addresses IPTV apps' "Xtream Codes" login uses, at the top of the server (see xtream.py):
    player_api.php, get.php and xmltv.php, each with username= and password=."""
    isLeaf = True

    def __init__(self, kind: str) -> None:
        resource.Resource.__init__(self)
        self.kind = kind  # "api", "m3u" or "xmltv"

    def render(self, request: Request) -> bytes:  # GET, or POST with a form for some apps
        from . import export, xtream
        if get_controller() is None:
            return _json(request, 503, {"error": "Plugin not started yet"}) if self.kind == "api" else _text(request, 503, "Plugin not started yet")
        args = _args(request)
        profile = xtream.authenticate(args.get("username", ""), args.get("password", ""))
        try:
            if self.kind == "api":
                if profile is None:  # what the apps expect for a wrong login
                    return _json(request, 200, {"user_info": {"auth": 0}})
                return _json(request, 200, xtream.api(profile, args.get("action", ""), args, _hostname(request),
                                                      request.getHost().port, _base(request)))
            if profile is None:
                return _text(request, 401, "Wrong username or password")
            if self.kind == "m3u":
                text, ctype = xtream.m3u(profile, _base(request)), b"audio/x-mpegurl; charset=utf-8"
            else:
                text, ctype = export.xmltv(_base(request), profile["bouquets"]), b"application/xml; charset=utf-8"
        except KeyError as e:
            return _json(request, 400, {"error": str(e)})
        except Exception:
            log("xtream error on %s: %s" % (self.kind, traceback.format_exc()))
            return _text(request, 500, "Failed, see the plugin log")
        request.setHeader(b"Content-Type", ctype)
        request.setHeader(b"Cache-Control", b"no-store")
        return text.encode("utf-8")


class Live(resource.Resource):
    """/live/USERNAME/PASSWORD/STREAM_ID.ts: a channel of a profile, as Xtream apps build the link."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        from . import xtream
        parts = [p.decode("utf-8", "replace") for p in request.postpath]
        if len(parts) != 3:
            return _text(request, 404, "Use /live/USERNAME/PASSWORD/STREAM_ID.ts")
        if xtream.authenticate(parts[0], parts[1]) is None:
            return _text(request, 401, "Wrong username or password")
        found = xtream.stream_of(parts[2].split(".")[0])
        if found is None:
            return _text(request, 404, "No such stream: %s" % parts[2])
        return start_stream(request, found[0], found[1])


class TvPicture(resource.Resource):
    """/screen: a JPEG of what the TV shows (picture and menus), for the remote page."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        from . import remote
        gone: list[bool] = []
        request.notifyFinish().addErrback(lambda _: gone.append(True))

        def done(data: bytes | None) -> None:
            if gone:  # the browser left
                return
            if data is None:
                request.setResponseCode(500)
                request.setHeader(b"Content-Type", b"text/plain; charset=utf-8")
                request.write(b"The screenshot failed")
            else:
                request.setHeader(b"Content-Type", b"image/jpeg")
                request.setHeader(b"Cache-Control", b"no-store")
                request.write(data)
            request.finish()
        remote.SHOT.take(done)
        return server.NOT_DONE_YET


class Picon(resource.Resource):
    """/picon/NAME.png: a channel logo from the receiver's picon folder, on the plugin's own port (on
    port 80 OpenWebif serves the same address). Only names the folder lists are served."""
    isLeaf = True

    def render_GET(self, request: Request) -> bytes:
        from . import export
        name = "/".join(p.decode("utf-8", "replace") for p in request.postpath)
        if name not in export._picon_files():
            return _text(request, 404, "No such logo")
        request.setHeader(b"Content-Type", b"image/png")
        request.setHeader(b"Cache-Control", b"max-age=86400")
        with open(os.path.join(export.PICON_DIR, name), "rb") as f:
            return f.read()


def top_level() -> dict[bytes, Any]:
    """What goes at the top of the plugin's own port besides the page: the IPTV apps' addresses
    (not on OpenWebif's port 80: IPTV apps use port 8099 only)."""
    return {b"player_api.php": Xtream("api"), b"get.php": Xtream("m3u"), b"xmltv.php": Xtream("xmltv"),
            b"live": Live()}


class StaticFile(resource.Resource):
    isLeaf = True
    TYPES = {".html": b"text/html; charset=utf-8", ".js": b"application/javascript; charset=utf-8",
             ".css": b"text/css; charset=utf-8", ".txt": b"text/plain; charset=utf-8",
             ".svg": b"image/svg+xml", ".png": b"image/png", ".webmanifest": b"application/manifest+json"}

    def __init__(self, path: str, cache: bool = False) -> None:
        resource.Resource.__init__(self)
        self.path = path
        self.cache = cache

    def render_GET(self, request: Request) -> bytes:
        request.setHeader(b"Content-Type", self.TYPES.get(os.path.splitext(self.path)[1], b"application/octet-stream"))
        request.setHeader(b"Cache-Control", b"max-age=86400" if self.cache else b"no-store")
        with open(self.path, "rb") as f:
            return f.read()


class Icons(resource.Resource):
    """/icons/NAME: the pages' icons (browser tab, phone home screen) and web app manifests, made by
    tools/make_icons.py. Only files of the icons folder are served."""
    isLeaf = True

    def render_GET(self, request: Request) -> bytes:
        name = "/".join(p.decode("utf-8", "replace") for p in request.postpath)
        if name not in os.listdir(ICON_DIR):
            return _text(request, 404, "No such icon")
        return StaticFile(os.path.join(ICON_DIR, name), cache=True).render_GET(request)


class Root(resource.Resource):
    def __init__(self) -> None:
        resource.Resource.__init__(self)
        self.putChild(b"api", Api())
        self.putChild(b"stream", Stream())
        self.putChild(b"watch", StaticFile(WATCH_PAGE))
        self.putChild(b"remote", StaticFile(os.path.join(WEB_DIR, "remote.html")))
        self.putChild(b"screen", TvPicture())
        self.putChild(b"mpegts.js", StaticFile(os.path.join(WEB_DIR, "vendor", "mpegts.js"), cache=True))
        self.putChild(b"icons", Icons())

    def getChild(self, path: bytes, request: Request) -> Any:
        if path in (b"", b"index.html"):
            return self
        return resource.NoResource()

    def render_GET(self, request: Request) -> bytes:
        if not request.path.endswith(b"/") and not request.path.endswith(b"index.html"):
            request.redirect(request.path + b"/")
            return b""
        request.setHeader(b"Content-Type", b"text/html; charset=utf-8")
        request.setHeader(b"Cache-Control", b"no-store")
        with open(PAGE, "rb") as f:
            return f.read()


class ToOwnPort(resource.Resource):
    """/boxdeck/ on OpenWebif's port 80: sends browsers to the same address at the top of the plugin's
    own port, the main one (/boxdeck/watch -> :8099/watch; 307: a POST stays a POST). If that port
    isn't open, serves the plugin here."""
    isLeaf = True

    def __init__(self, root: Root) -> None:
        resource.Resource.__init__(self)
        self.root = root

    def render(self, request: Request) -> object:
        if OWN_PORT["listening"]:
            rest = request.uri[len(b"/" + MOUNT):] if request.uri.startswith(b"/" + MOUNT) else request.uri
            if not rest.startswith(b"/"):
                rest = b"/" + rest  # /boxdeck or /boxdeck?x -> / or /?x
            url = "http://%s:%d%s" % (_hostname(request), OWN_PORT["port"], rest.decode("utf-8", "replace"))
            request.setResponseCode(307)
            request.setHeader(b"Location", url.encode("utf-8"))
            request.setHeader(b"Cache-Control", b"no-store")  # back here if the port is lost later
            return b""
        target: Any = self.root  # walk the tree the way twisted would have
        while request.postpath and not getattr(target, "isLeaf", False):
            path = request.postpath.pop(0)
            request.prepath.append(path)
            target = target.getChildWithDefault(path, request)
        return target.render(request)


def register() -> bool:
    root = Root()
    mounted = False
    try:
        from Plugins.Extensions.WebInterface.WebChilds.Toplevel import addExternalChild
        mounted = bool(addExternalChild((MOUNT.decode(), ToOwnPort(root), "BoxDeck", "1", True)))
        log("registered with OpenWebif: %s" % mounted)
    except Exception as e:
        log("OpenWebif hook not available: %s" % e)
    # The plugin's own port, the main one, with everything (IPTV addresses and logos only there).
    listen_own_port(root)
    return mounted


def listen_own_port(root: "Root") -> None:
    """Opens the plugin's own port; a failure (another program has it) goes to OWN_PORT."""
    try:
        from twisted.internet import reactor
        reactor.listenTCP(FALLBACK_PORT, server.Site(_Wrapper(root)))
        OWN_PORT.update(listening=True, error=None)
        log("listening on port %d" % FALLBACK_PORT)
    except Exception as e:
        taken = "in use" in str(e).lower() or getattr(getattr(e, "socketError", None), "errno", None) in (98, 48, 10048)
        OWN_PORT.update(listening=False, error="Port %d is taken by another program" % FALLBACK_PORT if taken
                        else "Port %d could not be opened: %s" % (FALLBACK_PORT, e))
        log("could not listen on %d: %s" % (FALLBACK_PORT, e))


class _Wrapper(Root):
    """The plugin's own port: the page and everything it uses at the top (/, /api/, /watch, /remote...,
    the same resources as /boxdeck/ on port 80), plus the IPTV apps' addresses and /picon/."""

    def __init__(self, root: Root) -> None:
        resource.Resource.__init__(self)
        for path, child in root.children.items():  # shared with port 80's /boxdeck/, not copies
            self.putChild(path, child)
        for path, child in top_level().items():
            self.putChild(path, child)
        self.putChild(b"picon", Picon())
