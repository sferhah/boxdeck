"""HTTP side of TunerSetup: a JSON API under /tunersetup/api/ and the web page at /tunersetup/.
Mounted into OpenWebif when possible, otherwise served on its own port."""
import json
import os
import traceback
from typing import Any

from twisted.web import resource, server

from .core import Busy, Controller, Json, PLUGIN_DIR, get_controller, log

WEB_DIR = os.path.join(PLUGIN_DIR, "web")
PAGE = os.path.join(WEB_DIR, "index.html")
WATCH_PAGE = os.path.join(WEB_DIR, "watch.html")
FALLBACK_PORT = 8099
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
        if route == ("GET", "export"):
            from . import export
            return export.summary(_base(request))
        if route == ("POST", "export"):  # the page's Save: the ticked lists
            from . import export
            return export.save_settings(body.get("bouquets"))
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
            return ctl.status()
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
    """/tunersetup/stream?ref=SERVICE_REF&q=hd|sd|low|raw : switches the receiver to the channel and
    relays its stream (MPEG-TS), transcoded, or as broadcast with q=raw."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        """bytes for an error, or NOT_DONE_YET: the relay writes the stream as it comes."""
        from . import watch
        ctl = get_controller()
        if ctl is None:
            request.setResponseCode(503)
            return b"Plugin not started yet"
        ref = (request.args.get(b"ref") or [b""])[0].decode("utf-8", "replace")
        quality = (request.args.get(b"q") or [b"hd"])[0].decode("ascii", "replace")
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


def _base(request: Request) -> str:
    """http://<receiver address as the client used it>, on OpenWebif's port (logos are served there)."""
    host = request.getRequestHostname() if request else "127.0.0.1"
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return "http://" + host


class Export(resource.Resource):
    """/tunersetup/playlist.m3u and /tunersetup/epg.xml, built on each request from the query:
    q=FLAGS (playlist only; raw=1 hd=2 sd=4 low=8, added: 9 = raw + low)  download=1
    bouquets=a.tv,b.tv overrides the lists. Without bouquets: the lists saved on the setup page.
    Without q: raw."""
    isLeaf = True

    def __init__(self, kind: str) -> None:
        resource.Resource.__init__(self)
        self.kind = kind

    def render_GET(self, request: Request) -> bytes:
        from . import export

        def arg(k: bytes) -> str:
            return str((request.args.get(k) or [b""])[0].decode("utf-8", "replace"))
        bouquets = [b for b in arg(b"bouquets").split(",") if b] or None
        qualities: list[str] | None
        try:
            base = _base(request)
            if self.kind == "m3u":
                q = arg(b"q")
                if q in export.QUALITIES:
                    qualities = [q]  # q=raw, as links made before the flags still use
                else:
                    qualities = export.qualities_from_flags(q) if q else None  # q=9: raw + low
                text, _ = export.playlist(base[len("http://"):], base, bouquets, qualities)
                ctype, fname = b"audio/x-mpegurl; charset=utf-8", b"receiver.m3u"
            else:
                text = export.xmltv(base, bouquets)
                ctype, fname = b"application/xml; charset=utf-8", b"receiver-epg.xml"
        except ValueError as e:
            request.setResponseCode(400)
            request.setHeader(b"Content-Type", b"text/plain; charset=utf-8")
            return str(e).encode("utf-8")
        except Exception:
            log("export error: %s" % traceback.format_exc())
            request.setResponseCode(500)
            return b"Export failed, see the plugin log"
        request.setHeader(b"Content-Type", ctype)
        request.setHeader(b"Cache-Control", b"no-store")
        if arg(b"download"):
            request.setHeader(b"Content-Disposition", b'attachment; filename="' + fname + b'"')
        return text.encode("utf-8")


class StaticFile(resource.Resource):
    isLeaf = True
    TYPES = {".html": b"text/html; charset=utf-8", ".js": b"application/javascript; charset=utf-8",
             ".css": b"text/css; charset=utf-8", ".txt": b"text/plain; charset=utf-8"}

    def __init__(self, path: str, cache: bool = False) -> None:
        resource.Resource.__init__(self)
        self.path = path
        self.cache = cache

    def render_GET(self, request: Request) -> bytes:
        request.setHeader(b"Content-Type", self.TYPES.get(os.path.splitext(self.path)[1], b"application/octet-stream"))
        request.setHeader(b"Cache-Control", b"max-age=86400" if self.cache else b"no-store")
        with open(self.path, "rb") as f:
            return f.read()


class Root(resource.Resource):
    def __init__(self) -> None:
        resource.Resource.__init__(self)
        self.putChild(b"api", Api())
        self.putChild(b"stream", Stream())
        self.putChild(b"playlist.m3u", Export("m3u"))
        self.putChild(b"epg.xml", Export("xmltv"))
        self.putChild(b"watch", StaticFile(WATCH_PAGE))
        self.putChild(b"mpegts.js", StaticFile(os.path.join(WEB_DIR, "vendor", "mpegts.js"), cache=True))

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


def register() -> bool:
    root = Root()
    mounted = False
    try:
        from Plugins.Extensions.WebInterface.WebChilds.Toplevel import addExternalChild
        mounted = bool(addExternalChild(("tunersetup", root, "Tuner Setup", "1", True)))
        log("registered with OpenWebif: %s" % mounted)
    except Exception as e:
        log("OpenWebif hook not available: %s" % e)
    # Own port as well, so the API works even if OpenWebif is off or loaded before us.
    try:
        from twisted.internet import reactor
        reactor.listenTCP(FALLBACK_PORT, server.Site(_Wrapper(root)))
        log("listening on port %d" % FALLBACK_PORT)
    except Exception as e:
        log("could not listen on %d: %s" % (FALLBACK_PORT, e))
    return mounted


class _Wrapper(resource.Resource):
    """Serves the same tree at / and at /tunersetup/ on the fallback port."""

    def __init__(self, root: Root) -> None:
        resource.Resource.__init__(self)
        self.root = root
        self.putChild(b"tunersetup", root)

    def getChild(self, path: bytes, request: Request) -> Any:
        if path == b"":
            return self
        return resource.Resource.getChild(self, path, request)

    def render_GET(self, request: Request) -> bytes:
        request.redirect(b"/tunersetup/")
        return b""
