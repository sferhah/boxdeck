"""HTTP side of BoxDeck, at the top of the plugin's own port 8099 (the main address; it works without
OpenWebif): the web page at /, a JSON API under /api/, /watch, /remote..., and the IPTV apps' Xtream
addresses (player_api.php, get.php, xmltv.php, live/) and the logos (picon/).
In OpenWebif (port 80), /boxdeck/X redirects to port 8099's /X, or serves the plugin there if that
port isn't open (OpenWebif gives plugins a folder of their own)."""
from __future__ import annotations
import json
import os
import secrets
import traceback
from typing import Any

from twisted.web import resource, server

from . import core, i18n
from .core import VERSION, Busy, Controller, Json, PLUGIN_DIR, box_name, get_controller, log

WEB_DIR = os.path.join(PLUGIN_DIR, "web")
PAGE = os.path.join(WEB_DIR, "index.html")
WATCH_PAGE = os.path.join(WEB_DIR, "watch.html")
ICON_DIR = os.path.join(WEB_DIR, "icons")
FALLBACK_PORT = 8099
MOUNT = b"boxdeck"  # the plugin's folder in OpenWebif (port 80): /boxdeck/
# The plugin's own port, as register() left it: shown on the page and the TV screen when it failed
OWN_PORT: Json = {"port": FALLBACK_PORT, "listening": False, "error": None}
# The HTTPS port (from outside the home network), as register() left it, with the certificate's fingerprint
TLS: Json = {"port": 8443, "listening": False, "error": None, "fingerprint": None}
# For the app, which uses session, login, logout and what is under watch/ (GET session, which answers anyone: never the plugin's own version there). The number goes up when what
# is there changes; something new is a word more in the list. API_VERSION_MIN: the oldest an app may be made for.
API_VERSION = 2
API_VERSION_MIN = 2
CAPABILITIES = ("epg", "iptv", "log", "logos", "transcoding", "users")
Request = Any  # a twisted.web request (Twisted has no type information on this PC)


def _capabilities() -> list[str]:
    from . import watchlog
    return [c for c in CAPABILITIES if c != "transcoding" or not watchlog.cannot_convert()]


_ids: dict[str, str] = {}  # {file: the number in it}


def server_id() -> str | None:
    """A number of this receiver's own, made once: the app knows by it that two addresses lead to the same one. It is
    random, says nothing of the receiver, and opens nothing. None if it can't be kept: another one at each start would mislead."""
    path = os.path.join(core.E2DIR, "boxdeck-id")
    if path not in _ids:
        try:
            with open(path, encoding="ascii", errors="replace") as f:
                kept = f.read().strip()
        except FileNotFoundError:
            kept = ""
        except OSError as e:
            log("the receiver's number can't be read: %s" % e)
            return None
        if len(kept) != 32 or not kept.isalnum():
            kept = secrets.token_hex(16)
            try:
                with open(path + ".tmp", "w", encoding="ascii") as f:
                    f.write(kept)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(path + ".tmp", path)
            except OSError as e:
                log("the receiver's number can't be kept: %s" % e)
                return None
        _ids[path] = kept
    return _ids[path]


def _json(request: Request, code: int, obj: object) -> bytes:
    if code >= 400 and isinstance(obj, dict) and isinstance(obj.get("error"), str):
        obj = dict(obj, error=i18n.answer(request, obj["error"]))
    request.setResponseCode(code)
    request.setHeader(b"Content-Type", b"application/json; charset=utf-8")
    request.setHeader(b"Cache-Control", b"no-store")
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Api(resource.Resource):
    isLeaf = True

    def render(self, request: Request) -> bytes:
        from . import auth
        ctl = get_controller()
        path = "/".join(p.decode("utf-8", "replace") for p in request.postpath if p)
        method = request.method.decode()
        body: Json = {}
        if method == "POST":
            # Only this page's own calls: another site's page can't send JSON without the browser
            # asking first (CORS), and its Origin shows (CSRF)
            ctype = request.getHeader(b"content-type") or b""
            if not (ctype if isinstance(ctype, bytes) else ctype.encode()).lower().startswith(b"application/json"):
                return _json(request, 415, {"error": "Send JSON (Content-Type: application/json)"})
            if not auth.same_origin(request):
                return _json(request, 403, {"error": "Refused: the request comes from another site's page"})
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
        except auth.Refused as e:
            return _json(request, e.code, {"error": str(e)})
        except (ValueError, KeyError, TypeError) as e:
            return _json(request, 400, {"error": str(e)})
        except Exception as e:
            log("API error on %s %s: %s" % (method, path, traceback.format_exc()))
            return _json(request, 500, {"error": "%s: %s" % (type(e).__name__, e)})

    @staticmethod
    def security(request: Request) -> Json:
        """The Security screen: auth's facts, the HTTPS port, and the box's own address on the home
        network (where a router port forward must point; the browser may know it by another name)."""
        from . import acme, auth, sshkeys
        return dict(auth.status(request), ssh_keys=sshkeys.keys(), tls=dict(TLS), certificate=dict(acme.STATE), own_port=dict(OWN_PORT),
                    box_address=str(getattr(request.getHost(), "host", "") or ""))

    def dispatch(self, ctl: Controller, method: str, path: str, body: Json, request: Request = None) -> object:
        """The JSON answer for one API call; body: the POST body, or the query of a GET."""
        route = (method, path)
        if route[1] in ("login", "logout", "logout/all", "session", "security", "security/certificate", "security/password",
                        "security/keys", "security/images"):
            from . import auth, viewers
            if route == ("POST", "login") and str(body.get("username") or "root") != "root":  # one who only watches
                return viewers.login(request, str(body["username"]), str(body.get("password") or ""))
            if viewers.is_viewer(request) and route in (("GET", "session"), ("POST", "logout")):
                if method == "POST":
                    return viewers.logout(request)
                return dict(viewers.session(request), id=server_id(), api_version=API_VERSION, api_version_min=API_VERSION_MIN,
                            capabilities=[c for c in _capabilities() if c != "log"])  # root's only
            if route == ("POST", "login"):  # {"password": ...}: root's; gives the login cookie
                return auth.login(request, str(body.get("password") or ""))
            if route == ("GET", "session"):  # for the login page: already logged in, or no need?
                return {"logged_in": auth.logged_in(request), "login_needed": auth.login_needed(request), "id": server_id(),
                        "api_version": API_VERSION, "api_version_min": API_VERSION_MIN, "capabilities": _capabilities()}
            if route == ("POST", "logout"):
                return auth.logout(request)
            if route == ("POST", "logout/all"):  # every browser logged in
                return auth.logout(request, everywhere=True)
            if route == ("GET", "security"):
                return self.security(request)
            if route == ("POST", "security"):  # {"lan_login": bool, "password": "..." to turn it on}, {"outside": "viewers", "all" or "none"}
                if "outside" in body:
                    if body["outside"] not in auth.OUTSIDE:
                        raise ValueError("outside must be one of: " + ", ".join(auth.OUTSIDE))
                    auth.save_settings(outside=body["outside"])
                    log("auth: allowed from outside the home network: %s" % body["outside"])
                if "lan_login" in body:
                    want = bool(body["lan_login"])
                    if want and not auth.logged_in(request):  # log in at once: this browser keeps working
                        auth.login(request, str(body.get("password") or ""))
                    auth.save_settings(lan_login=want)
                    log("auth: password inside the home network %s" % ("on" if want else "off"))
                return self.security(request)
            if route == ("POST", "security/password"):  # {"current", "new"}: the box's root password
                return auth.change_password(request, str(body.get("current") or ""), str(body.get("new") or ""))
            if route == ("GET", "security/images"):  # the receiver's other systems, and their SSH keys
                from . import sshkeys
                return {"images": sshkeys.images()}
            if route == ("POST", "security/keys"):
                # {"add": public key}, {"remove": fingerprint} (with "images": true, on the other systems
                # too) or {"install": fingerprint} (a key of this system, on the others); and "password"
                from . import sshkeys
                results: list[Json] = []
                if body.get("add"):
                    sshkeys.parse(str(body["add"]))  # a mistake in the key shows before the password's
                auth.confirm(request, str(body.get("password") or ""))
                if body.get("install"):
                    results = sshkeys.install(str(body["install"]))
                elif body.get("add"):
                    sshkeys.add(str(body["add"]))
                    if body.get("images") is True:
                        results = sshkeys.install(sshkeys.fingerprint_of(str(body["add"])))
                else:
                    sshkeys.remove(str(body.get("remove") or ""))
                    if body.get("images") is True:
                        results = sshkeys.remove_elsewhere(str(body["remove"]))
                return dict(self.security(request), images=results)
            if route == ("POST", "security/certificate"):  # {"name", "check": "port" or "duckdns", "token"}; name "" to stop
                from . import acme
                if body.get("images") is True:  # copy it to the receiver's other systems; and "password"
                    from . import certs
                    auth.confirm(request, str(body.get("password") or ""))
                    return dict(self.security(request), images=certs.install())
                if not body.get("name"):
                    acme.forget()
                elif not TLS["listening"]:
                    raise Busy("The HTTPS port is not open")
                else:  # "test": true: a rehearsal, nothing kept
                    acme.request(str(body["name"]), str(body.get("check") or "port"), str(body.get("token") or ""),
                                 bool(body.get("test")))
                return self.security(request)
        if route == ("POST", "power"):  # {"do": "restart" (the whole receiver), "standby" or "wake"}
            from . import images
            return images.power(body.get("do"))
        if route[1].startswith("images"):
            from . import auth, images
            if route == ("GET", "images"):  # the receiver's systems, and what can be done with each
                return images.summary()
            if route == ("GET", "images/catalog"):  # images to download for this receiver
                return images.catalog()
            if route == ("GET", "images/page"):  # the images on the web page chosen
                return images.page()
            if route == ("POST", "images/page"):  # {"url"}: choose it; no password: it only lists
                return images.page(str(body.get("url") or ""))
            if method == "POST":  # each with "password"
                images.check(path, body)  # a mistake shows before the password's
                auth.confirm(request, str(body.get("password") or ""))
                if path == "images/start":  # {"id", "back": bool}: restart into it
                    return images.start(str(body.get("id")), body.get("back") is not False)
                if path == "images/keep":  # {"id"}: the running one no longer goes back to the one before
                    return images.keep(str(body.get("id")))
                if path == "images/upload":  # {"size"}: then POST /upload?token=...&at=... with the pieces
                    return images.open_upload(int(body["size"]))
                if path == "images/remove":  # {"id", "confirm": its name}
                    return {"job": images.remove(body).to_dict()}
                if path == "images/install":  # {"id", "confirm", "url" or "upload": token, "keys", "boxdeck", "root_password", "certificate"}
                    return {"job": images.install(body).to_dict()}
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
        if route[1].startswith("sources"):
            from . import sources
            if route == ("GET", "sources"):  # never their address or login: only the server's name
                return sources.summary()
            if route == ("POST", "sources/read"):  # {"kind": "m3u", "url"} or {"kind": "xtream", "url", "username", "password"}, {"kind": "stalker", "url", "mac"}, {"from": {"portal", "mac"}}, {"from": {"login"}}, or {"id"}
                return sources.start_reading(body)
            if route == ("GET", "sources/read"):  # ?token=: the categories, once read
                return sources.reading(body.get("token"))
            if route == ("POST", "sources"):  # {"token", "name", "groups": [...]}: keep it, write its lists
                return sources.save(body)
            if route == ("POST", "sources/refresh"):  # {"id"}
                return sources.refresh(body.get("id"))
            if route == ("POST", "sources/download"):  # {"file", "as": "list" or "m3u", "password"}: its addresses can hold a login
                from . import auth
                auth.confirm(request, str(body.get("password") or ""))
                return sources.download(body.get("file"), body.get("as"))
            if route == ("POST", "sources/delete"):  # {"id"}: with its lists
                return sources.delete(body.get("id"))
        if route == ("GET", "usage"):  # processor, memory, disk..., and the streams being sent
            from . import usage
            return usage.summary()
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
            if route == ("GET", "plugins/available"):  # what the image's package lists offer
                from . import feed
                return feed.available()
            if route == ("POST", "plugins/upload"):  # {"size", "password"}: then POST /upload?token=...&at=... with the pieces
                from . import auth, feed
                auth.confirm(request, str(body.get("password") or ""))  # a package's own scripts run as root
                return feed.open_upload(int(body["size"]))
            if route == ("POST", "plugins/install"):  # {"package": "enigma2-plugin-..."} or {"upload": token}, as a job
                from . import feed
                if body.get("upload"):
                    return {"job": feed.install_file(body["upload"]).to_dict()}
                return {"job": feed.install(body.get("package")).to_dict()}
            if route == ("POST", "plugins/remove"):  # {"ids": ["Extensions/Name", ...]}: back up, remove, as a job
                return {"job": plugins.remove(body.get("ids")).to_dict()}
            if route == ("POST", "plugins/restore"):  # {"backup": "Name-20261222-101500.tar.gz"}, as a job
                return {"job": plugins.restore(body.get("backup")).to_dict()}
            if route == ("POST", "plugins/backup/delete"):  # {"backup": ...}
                return plugins.delete_backup(body.get("backup"))
            if route == ("POST", "restart"):  # the GUI, so the TV's menus follow
                return plugins.restart()
        if route == ("GET", "status"):
            from .signallog import in_standby
            return dict(ctl.status(), standby=in_standby(), own_port=dict(OWN_PORT), box=box_name(), version=VERSION)
        if route == ("GET", "tuners"):
            return {"tuners": ctl.tuners()}
        if route == ("GET", "satellites"):
            return {"satellites": ctl.satellites()}
        if route == ("GET", "job"):
            return {"job": ctl.job.to_dict() if ctl.job else None}
        if route == ("GET", "bouquets"):
            from . import watch
            return watch.bouquets()
        if route == ("GET", "watch/lists"):  # the same for the app, in words any server can use (docs/PROTOCOL.md)
            from . import viewers
            return viewers.lists(viewers.profile_of(request))
        if route == ("GET", "watch/channels"):
            from . import viewers, watch
            viewer = viewers.profile_of(request)
            name = body["list"] if "list" in body else body["bouquet"]  # the app's word, the Watch page's
            return viewers.channels(viewer, name) if viewer else watch.channels(name)
        if route == ("GET", "watch/epg"):
            from . import watch
            return watch.epg(body["ref"])
        if path == "settings":  # {"zap": "smart", "always" or "never"}
            from . import auth
            if method == "POST":
                if body.get("zap") not in auth.ZAP:
                    raise ValueError("zap must be one of: " + ", ".join(auth.ZAP))
                auth.save_settings(zap=body["zap"])
            return {"zap": auth.settings()["zap"]}
        if route == ("GET", "watch/log"):  # for the Watch page's log
            from . import watchlog
            return watchlog.report()
        if route == ("GET", "watch/qualities"):
            from . import viewers
            return viewers.qualities(viewers.profile_of(request))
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
        if route[1].split("/")[0] == "lists":  # the favourites lists (lists.py)
            from . import lists
            kind = str(body.get("kind") or "tv")
            if route == ("GET", "lists"):  # ?kind=radio
                return lists.summary(kind)
            if route == ("GET", "lists/plugins"):  # which a plugin writes
                from . import plugins
                return plugins.lists_written()
            if route == ("GET", "lists/channels"):  # ?kind=radio: all of the receiver's, to add some
                return lists.channels(kind)
            if route == ("GET", "lists/open"):  # ?file=userbouquet.x.tv
                return lists.contents(str(body.get("file") or ""))
            if route == ("POST", "lists/save"):  # {"kind", "version", "versions", "lists", "deleted"}: see lists.save()
                return lists.save(kind, body)
            if route == ("GET", "lists/backups"):
                return {"backups": lists.backups()}
            if route == ("GET", "lists/backup"):  # ?id=20261229-203000
                return lists.backup_contents(str(body.get("id") or ""))
            if route == ("POST", "lists/restore"):  # {"id", "file": one list only}
                return lists.restore(str(body.get("id") or ""), str(body.get("file") or ""))
        raise KeyError("No such endpoint: %s /api/%s" % (method, path))


class Stream(resource.Resource):
    """/stream?ref=SERVICE_REF&q=fhd|hd|sd|low|raw : relays the channel's stream (MPEG-TS),
    transcoded, or as broadcast with q=raw. Whether the TV is switched to it: watch.py, POST /api/settings."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        """bytes for an error, or NOT_DONE_YET: the relay writes the stream as it comes."""
        ref = (request.args.get(b"ref") or [b""])[0].decode("utf-8", "replace")
        quality = (request.args.get(b"q") or [b"hd"])[0].decode("ascii", "replace")
        return start_stream(request, ref, quality)


class Upload(resource.Resource):
    """/upload?token=...&at=N: a piece of a file, an image or a plugin; the token comes from POST
    /api/images/upload or /api/plugins/upload, which ask for the root password. Refused from other sites' pages: they
    can't send this content type without asking first (CORS)."""
    isLeaf = True

    def render_POST(self, request: Request) -> bytes:
        from . import auth, feed, images
        ctype = request.getHeader(b"content-type") or b""
        if (ctype if isinstance(ctype, bytes) else ctype.encode()) != b"application/octet-stream" or not auth.same_origin(request):
            return _json(request, 403, {"error": "Refused"})
        args = {k: v[0].decode("latin-1") for k, v in request.args.items() if v}
        try:
            file = next((x for x in (images.incoming, feed.incoming) if x.owns(args.get(b"token"))), None)
            if file is None:
                raise ValueError("This upload has ended: start again")
            return _json(request, 200, {"received": file.add(int(args.get(b"at", "-1")), request.content.read())})
        except (ValueError, OSError) as e:
            return _json(request, 400, {"error": str(e)})


def start_stream(request: Request, ref: str, quality: str) -> object:
    """Relays a channel, switching the TV to it if needed (the Watch page, IPTV apps). bytes for an
    error, or NOT_DONE_YET: the relay writes the stream as it comes."""
    from . import watch, watchlog
    ctl = get_controller()
    if ctl is None:
        return _text(request, 503, "Plugin not started yet")
    if quality not in watch.QUALITIES and quality != "raw":
        quality = "hd"
    kind, _ = ctl._classify(ref) if ref else ("other", None)
    if kind != "dvb":
        return _text(request, 400, "Give ref= with a satellite channel reference")
    if ctl.busy():
        return _text(request, 409, "A %s is running on the receiver: watching is not possible until it ends" % ctl.current_job().kind)
    request.setHeader(b"Content-Type", b"video/mp2t")
    request.setHeader(b"Cache-Control", b"no-store")
    relay = watch.Relay(request, ref, quality)
    if not core.only_stream(request, relay):
        relay.replaced()
        return server.NOT_DONE_YET
    try:
        relay.start()
    except Exception as e:  # else the browser gets a bare "Internal Server Error", and the reason is lost
        watchlog.step("failed: %s" % watchlog.why(e))
        relay.fail(502, "The receiver could not stream this channel (no signal or tuner busy).")
    return server.NOT_DONE_YET


def _hostname(request: Request) -> str:
    """The receiver's address as the client used it, without the port."""
    host = request.getRequestHostname() if request else "127.0.0.1"
    return host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)


def _client_port(request: Request) -> int:
    """The port the client used: the Host header's, which a router port forward keeps (outside port
    443 to the box's 8443, say), else the box's own."""
    host = request.getHeader(b"host")
    if host:
        host = host.decode("latin-1", "replace") if isinstance(host, bytes) else str(host)
        tail = host.rsplit("]", 1)[-1]  # after an [IPv6] address
        if ":" not in tail:
            return 443 if request.isSecure() else 80
        try:
            return int(tail.rsplit(":", 1)[1])
        except ValueError:
            pass
    return int(request.getHost().port)


def _base(request: Request) -> str:
    """http(s)://<receiver address as the client used it>[:port]: links (streams, logos, guide) come
    back the same way: the plugin's own port, its HTTPS port, or OpenWebif's port 80."""
    secure = bool(request.isSecure())
    port = _client_port(request)
    default = 443 if secure else 80
    return ("https://" if secure else "http://") + _hostname(request) + ("" if port == default else ":%d" % port)


def _app_base(request: Request) -> str:
    """The server address the page tells people to enter in IPTV apps: the plugin's own port, the
    only one that has the IPTV addresses, wherever the page was opened; over HTTPS (from outside),
    the address in use."""
    if request.isSecure():
        return _base(request)
    return "http://%s:%d" % (_hostname(request), OWN_PORT["port"])


def _args(request: Request) -> dict[str, str]:
    """The query (or a form POST, which some apps send), first value of each."""
    return {k.decode("utf-8", "replace"): v[0].decode("utf-8", "replace") for k, v in request.args.items() if v}


def _text(request: Request, code: int, text: str) -> bytes:
    request.setResponseCode(code)
    request.setHeader(b"Content-Type", b"text/plain; charset=utf-8")
    return (i18n.answer(request, text) if code >= 400 else text).encode("utf-8")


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
                                                      _client_port(request), _base(request)))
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
        if parts[2].startswith("s"):  # a piece of an IPTV entry's stream, as its playlist names it
            return start_iptv(request, parts[2])
        found = xtream.stream_of(parts[2].split(".")[0])
        if found is None:
            return _text(request, 404, "No such stream: %s" % parts[2])
        if found[0].startswith("iptv:"):
            name = parts[2].split(".")[0] + ".m3u8"
            return start_iptv(request, found[0][5:], hls_address="" if parts[2] == name else "/live/%s/%s/%s" % (parts[0], parts[1], name))
        return start_stream(request, found[0], found[1])


def start_iptv(request: Request, name: str, only_kind: bool = False, hls_address: str = "") -> object:
    """An IPTV entry's stream, or a part of it, as it comes from its server (iptv.py)."""
    from . import iptv
    code = iptv.serve(request, name, only_kind, hls_address) if get_controller() else 503
    return _text(request, code, "No such stream" if code == 404 else "Too many streams at once") if code else server.NOT_DONE_YET


class Iptv(resource.Resource):
    """/iptv/<id>.m3u8 or .ts: an IPTV entry of the favourites lists; with ?kind=1, only what it is: {"kind": "hls",
    "ts" (MPEG-TS) or "file" (what a browser may play by itself)}. /iptv/s<token>...: what its playlists name."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        name = "/".join(p.decode("utf-8", "replace") for p in request.postpath)
        return start_iptv(request, name, only_kind=b"kind" in request.args)


class Stalker(resource.Resource):
    """/stalker/<source>/<channel>: what the favourites lists hold for a Stalker portal's channel, for the receiver's own
    player alone: sends it to a link asked for at that moment (stalker.py)."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        import threading
        from . import auth
        if auth.client_ip(request) != "127.0.0.1":
            return _text(request, 403, "Refused")
        name = "/".join(p.decode("utf-8", "replace") for p in request.postpath)
        gone: list[bool] = []
        request.notifyFinish().addErrback(lambda _: gone.append(True))

        def done(url: str, why: str) -> None:
            if gone:  # the player left
                return
            request.setHeader(b"Cache-Control", b"no-store")
            if url:
                request.setResponseCode(302)
                request.setHeader(b"Location", url.encode("utf-8"))
            else:
                request.write(_text(request, 502, why))
            request.finish()

        def work() -> None:
            from twisted.internet import reactor
            from . import iptv, stalker
            url = why = ""
            try:
                url = stalker.open_link(name)
            except iptv.Refused as e:
                why = str(e)
            except Exception as e:
                log("stalker: %s" % type(e).__name__)  # its message could hold the address
            reactor.callFromThread(done, url, why)
        threading.Thread(target=work, name="boxdeck-stalker", daemon=True).start()
        return server.NOT_DONE_YET


class TvPicture(resource.Resource):
    """/screen: a JPEG of what the TV shows (picture and menus). For the remote page, ?part=video is the
    picture alone and ?part=menus the menus alone (a see-through PNG), which come much sooner; ?part=sharp
    is the menus at their full size."""
    isLeaf = True

    def render_GET(self, request: Request) -> object:
        from . import remote
        part = request.args.get(b"part", [b""])[0].decode("utf-8", "replace")
        shot = remote.SHOTS.get(part) or remote.SHOTS[""]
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
                request.setHeader(b"Content-Type", shot.kind)
                request.setHeader(b"Cache-Control", b"no-store")
                request.write(data)
            request.finish()
        shot.take(done)
        return server.NOT_DONE_YET


class Picon(resource.Resource):
    """/picon/NAME.png: a channel logo from the receiver's picon folders, on the plugin's own port (on
    port 80 OpenWebif serves the same address). Only names the folders list are served."""
    isLeaf = True

    def render_GET(self, request: Request) -> bytes:
        from . import export
        name = "/".join(p.decode("utf-8", "replace") for p in request.postpath)
        folder = export._picon_files().get(name)
        if folder is None:
            return _text(request, 404, "No such logo")
        try:
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
        except OSError:  # its disk was taken out
            return _text(request, 404, "No such logo")
        request.setHeader(b"Content-Type", b"image/png")
        request.setHeader(b"Cache-Control", b"max-age=86400")
        return data


def top_level() -> dict[bytes, Any]:
    """What goes at the top of the plugin's own port besides the page: the IPTV apps' addresses
    (not on OpenWebif's port 80: IPTV apps use port 8099 only)."""
    return {b"player_api.php": Xtream("api"), b"get.php": Xtream("m3u"), b"xmltv.php": Xtream("xmltv"),
            b"live": Live(), b"stalker": Stalker()}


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


class Lang(resource.Resource):
    """/lang/fr: a language's texts, and /lang/list: the names of those there are, as scripts for web/i18n.js.
    Only files of the lang folder."""
    isLeaf = True

    def render_GET(self, request: Request) -> bytes:
        name = "/".join(p.decode("utf-8", "replace") for p in request.postpath)
        if name != "list" and name not in i18n.codes():
            return _text(request, 404, "No such language")
        request.setHeader(b"Content-Type", b"application/javascript; charset=utf-8")
        request.setHeader(b"Cache-Control", b"no-store")
        if name == "list":
            return b"LANG_NAMES = " + json.dumps(i18n.names()).encode()
        data = i18n.read(name)
        # the letters as they are: escaped, Russian and Arabic would be three times as long
        return b"TEXTS = " + json.dumps({part: data.get(part, {}) for part in ("page", "box")}, ensure_ascii=False).encode("utf-8")


class Root(resource.Resource):
    def __init__(self) -> None:
        resource.Resource.__init__(self)
        self.putChild(b"api", Api())
        self.putChild(b"stream", Stream())
        self.putChild(b"iptv", Iptv())
        self.putChild(b"upload", Upload())
        self.putChild(b"watch", StaticFile(WATCH_PAGE))
        self.putChild(b"remote", StaticFile(os.path.join(WEB_DIR, "remote.html")))
        self.putChild(b"screen", TvPicture())
        self.putChild(b"mpegts.js", StaticFile(os.path.join(WEB_DIR, "vendor", "mpegts.js"), cache=True))
        self.putChild(b"hls.js", StaticFile(os.path.join(WEB_DIR, "vendor", "hls.js"), cache=True))
        self.putChild(b"icons", Icons())
        self.putChild(b"i18n.js", StaticFile(os.path.join(WEB_DIR, "i18n.js")))
        self.putChild(b"lang", Lang())
        self.putChild(b"login", StaticFile(os.path.join(WEB_DIR, "login.html")))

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


# Who may use what (auth.py has the rule): these check their own login (an IPTV profile's) or show
# nothing private, so they stay open (stalker answers the receiver itself alone), unless nobody may come in from outside;
# everything else is the page and its API.
OPEN_PATHS = {b"player_api.php", b"get.php", b"xmltv.php", b"live", b"picon", b"icons", b"i18n.js", b"lang", b"stalker"}
PAGES = {b"", b"index.html", b"watch", b"remote"}  # sent to the login page; the rest answers 401


def guard(path: bytes, request: Request, prefix: str) -> Any:
    """The resource that answers instead, when this client may not use path (the first part of
    the address; the rest is in request.postpath), or None. prefix: where the plugin is mounted."""
    from . import auth, viewers
    who = auth.allowed(auth.client_ip(request))
    if who == "none":
        return Refusal("closed", path, prefix)
    if path in OPEN_PATHS:
        return None
    if who == "viewers" and (path in PAGES or path == b"login"):  # root's pages, and where root logs in
        return Refusal("viewers", path, prefix)
    why = auth.refusal(request)
    login_page = path == b"login" or (path == b"api" and request.postpath[:1] in ([b"login"], [b"session"]))
    if why != "https" and viewers.is_viewer(request):  # only what they may, even where no password is asked
        good = login_page or (path == b"api" and request.postpath == [b"logout"])
        return None if good or (viewers.may(path, request) and viewers.profile_of(request)) else Refusal("login", path, prefix)
    if why is None or (why == "login" and login_page):
        return None
    return Refusal(why, path, prefix)


class Refusal(resource.Resource):
    """The answer to a client that may not use the page or API: "https" (outside, over plain
    HTTP: the password would cross the internet in clear), "login" (root's password needed), or, as chosen
    on the Security screen, "closed" (nobody comes in from outside) or "viewers" (only those who watch)."""
    isLeaf = True

    def __init__(self, why: str, path: bytes, prefix: str) -> None:
        resource.Resource.__init__(self)
        self.why, self.path, self.prefix = why, path, prefix

    def render(self, request: Request) -> bytes:
        import html
        from urllib.parse import quote
        request.setHeader(b"Cache-Control", b"no-store")
        if self.why == "closed":  # to anyone who tries: it doesn't say what answers here
            msg = "Not open from outside the home network"
            return _json(request, 403, {"error": msg}) if self.path == b"api" else _text(request, 403, msg)
        if self.why == "viewers":
            return _text(request, 403, "From outside the home network, only IPTV profiles can log in, with BoxDeck TV or an IPTV app")
        if self.why == "https":
            url = "https://%s:%d/" % (_hostname(request), TLS["port"])
            msg = "From outside the home network, BoxDeck works over HTTPS only: %s" % url
            if self.path == b"api":
                return _json(request, 403, {"error": msg})
            request.setResponseCode(403)
            request.setHeader(b"Content-Type", b"text/html; charset=utf-8")
            return ('<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                    '<title>BoxDeck</title><p style="font:16px system-ui;margin:2em">From outside the home network, '
                    'BoxDeck works over HTTPS only, so that its password never crosses the internet in clear: '
                    '<a href="%s">%s</a></p>' % (html.escape(url), html.escape(url))).encode("utf-8")
        if self.path == b"api":
            return _json(request, 401, {"error": "Log in first", "login": True})
        if self.path in PAGES:
            request.setResponseCode(303)
            next_url = quote(request.uri.decode("utf-8", "replace"), safe="/")
            request.setHeader(b"Location", ("%slogin?next=%s" % (self.prefix, next_url)).encode("utf-8"))
            return b""
        return _text(request, 401, "Log in first")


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
        first = request.postpath[0] if request.postpath else b""
        refused = guard(first, _Rest(request), "/%s/" % MOUNT.decode())
        if refused is not None:
            return refused.render(request)
        target: Any = self.root  # walk the tree the way twisted would have
        while request.postpath and not getattr(target, "isLeaf", False):
            path = request.postpath.pop(0)
            request.prepath.append(path)
            target = target.getChildWithDefault(path, request)
        return target.render(request)


class _Rest(object):
    """A request seen as guard() sees it on the plugin's own port: postpath without its first part."""

    def __init__(self, request: Request) -> None:
        self._request = request
        self.postpath = request.postpath[1:]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._request, name)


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
    listen_tls(root)


def listen_tls(root: "Root") -> None:
    """The HTTPS port, the way in from outside the home network (through a router port forward):
    the same site, with BoxDeck's own certificate, or Let's Encrypt's for the box's internet name
    (acme.py). A failure goes to TLS."""
    from . import acme, auth
    try:
        from twisted.internet import reactor, ssl
        key, cert = auth.tls_files()
        options = ssl.PrivateCertificate.loadPEM(cert + b"\n" + key).options()
        reactor.listenSSL(TLS["port"], server.Site(_Wrapper(root)), options)
        TLS.update(listening=True, error=None, fingerprint=auth.fingerprint(cert))
        log("listening on port %d (HTTPS)" % TLS["port"])
        acme.start(options)
    except Exception as e:
        TLS.update(listening=False, error="HTTPS port %d could not be opened: %s" % (TLS["port"], e))
        log("could not listen on %d (HTTPS): %s" % (TLS["port"], e))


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

    def getChildWithDefault(self, path: bytes, request: Request) -> Any:
        """Every address goes through guard() first (twisted calls this for the first part)."""
        refused = guard(path, request, "/")
        if refused is not None:
            return refused
        return Root.getChildWithDefault(self, path, request)
