"""Users who only watch: the app's logins with an IPTV profile's name and password (xtream.py), chosen by
the user on 2026-12-25. They have nothing to do with the box's own accounts, nor with SSH.

A viewer's login is a cookie of its own, kept in a file of its own, so it can never be taken for root's
(auth.py). It opens what MAY lists and nothing else, even inside the home network, where BoxDeck may ask
no password: an app logged in as somebody stays that person. From outside it goes over HTTPS only, like
root's. It lasts as long as it is used: a year after the last time (the user's request, 2026-12-26: old people
shouldn't have to type a password again). It ends when the profile is deleted or gets another name or password.

As for IPTV apps, the profile's lists are what the viewer is shown, not a lock on the other channels."""
from __future__ import annotations
import hashlib
import json
import secrets
import time
from typing import Any

from . import auth, xtream
from .core import Json, log

SESSIONS = "/etc/enigma2/boxdeck-viewers.json"
COOKIE = b"boxdeck_viewer"
UNUSED_DAYS = 365  # a login ends after that long without being used
MAY = {b"lists", b"channels", b"epg", b"qualities"}  # under api/watch/, to read
Request = Any


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _tag(profile: xtream.Profile) -> str:
    """A login ends when this changes."""
    return _digest("%s\n%s" % (profile["username"], profile["password"]))


def _load() -> dict[str, Json]:
    try:
        with open(SESSIONS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    now, tags = time.time(), {_tag(p) for p in xtream.profiles()}
    return {k: v for k, v in data.items() if v.get("expires", 0) > now and v.get("tag") in tags} if isinstance(data, dict) else {}


def _token(request: Request) -> str | None:
    value = request.getCookie(COOKIE) if request else None
    return value.decode("ascii", "replace") if value else None


def is_viewer(request: Request) -> bool:
    """Whether a viewer asks, their login still good or not. Root's login, if there too, comes first."""
    return _token(request) is not None and not auth.logged_in(request)


def profile_of(request: Request) -> xtream.Profile | None:
    """The viewer's profile; None if nobody is logged in as one, or not any more."""
    if not is_viewer(request):
        return None
    sessions = _load()
    login = sessions.get(_digest(_token(request) or ""))
    if login is None:
        return None
    until = int(time.time() + UNUSED_DAYS * 86400)
    if until - login["expires"] > 86400:  # used: it lasts longer (written once a day at most)
        login["expires"] = until
        try:
            auth._write_json(SESSIONS, sessions)
        except OSError as e:
            log("viewers: a login could not be renewed: %s" % e)  # still good today
    return next((p for p in xtream.profiles() if _tag(p) == login["tag"]), None)


def who(request: Request) -> str:
    """Who watches, for the Receiver usage screen: a user's name, an IPTV app's, else the device's address."""
    profile = profile_of(request)
    if profile is not None:
        return profile["username"]
    if request.prepath[:1] == [b"live"] and len(request.postpath) == 3:  # /live/USERNAME/PASSWORD/STREAM_ID.ts
        return str(request.postpath[0].decode("utf-8", "replace"))
    return auth.client_ip(request)


def may(path: bytes, request: Request) -> bool:
    """What a viewer may use: path is the first part of the address, as for web.guard()."""
    if path == b"api":
        return request.method == b"GET" and len(request.postpath) == 2 and request.postpath[0] == b"watch" and request.postpath[1] in MAY
    return path in (b"stream", b"iptv")


def _set_cookie(request: Request, token: str | None) -> None:
    request.addCookie(COOKIE, token or "", path=b"/", max_age=str(UNUSED_DAYS * 86400 if token else 0),
                      httpOnly=True, secure=True if request.isSecure() else None, sameSite=b"strict")


def login(request: Request, username: str, password: str) -> Json:
    found: list[xtream.Profile] = []

    def right() -> bool:
        profile = xtream.authenticate(username, password)
        if profile is not None:
            found.append(profile)
        return profile is not None
    ip = auth.client_ip(request)
    auth.attempt(ip, right, "Wrong username or password")
    token, now, sessions = secrets.token_urlsafe(32), time.time(), _load()
    sessions[_digest(token)] = {"tag": _tag(found[0]), "expires": int(now + UNUSED_DAYS * 86400)}
    auth._write_json(SESSIONS, sessions)
    _set_cookie(request, token)
    log("viewers: %s logged in from %s" % (found[0]["username"], ip))
    return {"logged_in": True, "user": found[0]["username"]}


def logout(request: Request) -> Json:
    gone = _digest(_token(request) or "")
    auth._write_json(SESSIONS, {k: v for k, v in _load().items() if k != gone})
    _set_cookie(request, None)
    return {"logged_in": False}


def session(request: Request) -> Json:
    profile = profile_of(request)
    return {"logged_in": profile is not None, "login_needed": True, "user": profile["username"] if profile else None}


# ---------------------------------------------------------------- what they are shown


def lists(profile: xtream.Profile | None) -> Json:
    """The app's channel lists; None: all of them."""
    from . import watch
    known = {b["file"]: {"id": b["file"], **{k: b[k] for k in ("name", "channels", "icon", "numbers")}} for b in watch.bouquets(hidden=profile is not None)["bouquets"]}
    return {"lists": [known[f] for f in (profile["bouquets"] if profile else known) if f in known]}


def channels(profile: xtream.Profile, file: str) -> Json:
    from . import watch
    if file not in profile["bouquets"]:
        raise ValueError("Unknown favourites list: %s" % file)
    return watch.channels(file, profile["qualities"])


def qualities(profile: xtream.Profile | None) -> Json:
    """original: whether the broadcast may be asked for as it is ("raw"), which isn't in the list."""
    from . import watch
    of = profile["qualities"] if profile else ["raw", *watch.QUALITIES]
    return {"qualities": [dict(v, id=k) for k, v in watch.QUALITIES.items() if k in of], "original": "raw" in of}
