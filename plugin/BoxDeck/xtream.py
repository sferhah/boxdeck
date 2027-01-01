"""IPTV profiles, served the way IPTV apps' "Xtream Codes" login expects.

A profile is a username and password, the favourites lists it gets and the stream qualities. In
the app: server http://<receiver>, the username, the password. The app then calls, at the top of
OpenWebif's port (see web.register):

  player_api.php?username=U&password=P[&action=...]   account, categories, channels, short EPG
  get.php?username=U&password=P                       the same as an M3U, for apps without the login
  xmltv.php?username=U&password=P                     the guide (XMLTV) for the profile's lists
  live/U/P/<stream id>.ts                             a channel, through the plugin's relay (an IPTV entry: iptv.py)

Profiles are for tidy lists, not for restricting what someone watches: the password only picks
the profile (it travels in every stream link), so it must never be the receiver's root password.

Each channel and each favourites list gets a number the first time it is seen, kept in the same
file, so the app's favourites survive changes to the lists. A stream id is that number * 10 plus
the quality (raw 1, hd 2, sd 3, low 4, fhd 5), a category id is the list's number * 10 plus the quality."""
from __future__ import annotations
import base64
import hmac
import json
import os
import re
import secrets
import time
from collections.abc import Container
from typing import TypedDict

from .core import Json, controller, log
from . import export, iptv

PROFILES = "/etc/enigma2/boxdeck-profiles.json"
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")  # goes into URL paths as is
PASSWORD = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
QUALITY_CODE = {"raw": 1, "hd": 2, "sd": 3, "low": 4, "fhd": 5}  # in the apps' links: never change one
QUALITY_LABEL = {"raw": "Original", "fhd": "FHD", "hd": "HD", "sd": "SD", "low": "Low"}
SHORT_EPG = 4  # events, when the app doesn't say


class Profile(TypedDict):
    username: str
    password: str
    bouquets: list[str]  # favourites list files
    qualities: list[str]  # names from export.QUALITIES, in that order


class Store(TypedDict):
    profiles: list[Profile]
    ids: dict[str, int]  # "ch:<channel id>" or "cat:<list file>" -> its number


class Entry(TypedDict):
    """One channel in one category, as the app sees it."""
    stream_id: int
    category_id: int
    category: str
    ref: str
    name: str
    channel_id: str  # the guide's channel id (export._channel_id)


# ---------------------------------------------------------------- the profiles file


def _load() -> Store:
    """The saved profiles; a missing or broken file counts as none."""
    try:
        with open(PROFILES) as f:
            s = json.load(f)
    except (IOError, OSError, ValueError):
        s = {}
    if not isinstance(s, dict):
        s = {}
    profiles: list[Profile] = []
    for p in s.get("profiles") or []:
        if (isinstance(p, dict) and isinstance(p.get("username"), str) and isinstance(p.get("password"), str)
                and isinstance(p.get("bouquets"), list) and isinstance(p.get("qualities"), list)):
            profiles.append({"username": p["username"], "password": p["password"],
                             "bouquets": [b for b in p["bouquets"] if isinstance(b, str)],
                             "qualities": [q for q in p["qualities"] if q in export.QUALITIES] or ["raw"]})
    ids = s.get("ids")
    numbers = {str(k): v for k, v in ids.items() if isinstance(v, int)} if isinstance(ids, dict) else {}
    return {"profiles": profiles, "ids": numbers}


def _save(store: Store) -> None:
    tmp = PROFILES + ".tmp"
    with open(tmp, "w") as f:
        json.dump(store, f, indent=1)
    os.replace(tmp, PROFILES)


def profiles() -> list[Profile]:
    return _load()["profiles"]


def new_password() -> str:
    """12 random characters, all fine in a URL."""
    return secrets.token_urlsafe(9)


def save_profile(data: object) -> list[Profile]:
    """Adds a profile, or changes one: data is what the page sends, {original: the username it had
    (absent or null for a new one), username, password, bouquets, qualities}. ValueError with the
    reason if anything is wrong; nothing is saved then. Returns every profile."""
    if not isinstance(data, dict):
        raise ValueError("Give the profile as a JSON object")
    username, password, original = data.get("username"), data.get("password"), data.get("original")
    if not isinstance(username, str) or not NAME.match(username):
        raise ValueError("The username must be 1 to 32 letters, digits, dots, dashes or underscores")
    if not isinstance(password, str) or not PASSWORD.match(password):
        raise ValueError("The password must be 1 to 64 letters, digits, dots, dashes or underscores")
    bouquets = data.get("bouquets")
    if not isinstance(bouquets, list) or not all(isinstance(b, str) for b in bouquets):
        raise ValueError("bouquets must be a list of favourites list files")
    if not bouquets:
        raise ValueError("Choose at least one favourites list")
    known = set(f for f in controller()._bouquet_files() if f.endswith(".tv"))
    unknown = [b for b in bouquets if b not in known]
    if unknown:
        raise ValueError("Unknown favourites list: %s" % ", ".join(unknown))
    qualities = export._check_qualities(data.get("qualities"))
    store = _load()
    names = [p["username"] for p in store["profiles"]]
    if original is not None and original not in names:
        raise ValueError("No profile %s (removed meanwhile?)" % original)
    if username.lower() in (n.lower() for n in names if n != original):  # apps may not tell case apart
        raise ValueError("There is already a profile %s" % username)
    profile: Profile = {"username": username, "password": password, "bouquets": bouquets, "qualities": qualities}
    if original is None:
        store["profiles"].append(profile)
    else:
        store["profiles"][names.index(original)] = profile
    _save(store)
    log("xtream: profile %s %s" % (username, "added" if original is None else "saved"))
    return store["profiles"]


def delete_profile(username: object) -> list[Profile]:
    store = _load()
    names = [p["username"] for p in store["profiles"]]
    if username not in names:
        raise ValueError("No profile %s" % username)
    del store["profiles"][names.index(str(username))]
    _save(store)
    log("xtream: profile %s removed" % username)
    return store["profiles"]


def authenticate(username: str, password: str) -> Profile | None:
    """The profile with this username and password; None if there is none. The password is
    compared in constant time, though it is in every link anyway."""
    for p in profiles():
        if p["username"] == username and hmac.compare_digest(p["password"].encode(), password.encode()):
            return p
    return None


# ---------------------------------------------------------------- what a profile holds


def _numbers(keys: list[str]) -> dict[str, int]:
    """The number of each key ("ch:..." or "cat:..."), giving new ones the next free numbers."""
    store = _load()
    ids = store["ids"]
    new = [k for k in dict.fromkeys(keys) if k not in ids]
    if new:
        n = max(ids.values(), default=0)
        for k in new:
            n += 1
            ids[k] = n
        _save(store)
    return {k: ids[k] for k in keys}


def entries(profile: Profile) -> list[Entry]:
    """The profile's channels: each list once per quality (all lists in the first quality, then the
    next), a channel in several lists in each of them with the same stream id."""
    selection = export._selection(profile["bouquets"])
    keys = ["cat:" + f for f, _, _ in selection] + ["ch:" + export._channel_id(r) for _, _, chans in selection for r, _ in chans]
    num = _numbers(keys)
    several = len(profile["qualities"]) > 1
    out: list[Entry] = []
    for q in profile["qualities"]:
        code = QUALITY_CODE[q]
        for f, title, chans in selection:
            category = "%s (%s)" % (title, QUALITY_LABEL[q]) if several else title
            for ref, name in chans:
                cid = export._channel_id(ref)
                out.append({"stream_id": num["ch:" + cid] * 10 + code, "category_id": num["cat:" + f] * 10 + code,
                            "category": category, "ref": ref, "name": export.m3u_text(name), "channel_id": cid})
    return out


def stream_of(stream_id: str) -> tuple[str, str] | None:
    """(service reference, quality) of a stream id from a link; None if it is unknown."""
    if not stream_id.isdigit():
        return None
    n, code = divmod(int(stream_id), 10)
    quality = next((q for q, c in QUALITY_CODE.items() if c == code), None)
    key = next((k for k, v in _load()["ids"].items() if v == n and k.startswith("ch:")), None)
    if quality is None or key is None:
        return None
    ref = key[3:].replace("_", ":")
    return ref if ref.startswith(iptv.PREFIX) else ref + ":", quality


# ---------------------------------------------------------------- the app's calls


def _logo(base: str, ref: str, name: str, files: Container[str]) -> str:
    logo = export._picon(ref, name, files)
    return "%s/picon/%s" % (base, logo) if logo else ""


def _time(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))


def account(profile: Profile, host: str, port: int, secure: bool = False) -> Json:
    """The answer to player_api.php without an action: the login worked. secure: asked over HTTPS
    (the plugin's HTTPS port, from outside the home network)."""
    now = time.time()
    return {"user_info": {"username": profile["username"], "password": profile["password"], "message": "",
                          "auth": 1, "status": "Active", "exp_date": None, "is_trial": "0", "active_cons": "0",
                          "created_at": "0", "max_connections": "1", "allowed_output_formats": ["ts"]},
            "server_info": {"url": host, "port": str(port), "https_port": str(port) if secure else "",
                            "server_protocol": "https" if secure else "http",
                            "rtmp_port": "", "timezone": "UTC", "timestamp_now": int(now), "time_now": _time(now)}}


def categories(profile: Profile) -> list[Json]:
    seen: dict[int, str] = {}
    for e in entries(profile):
        seen.setdefault(e["category_id"], e["category"])
    return [{"category_id": str(i), "category_name": name, "parent_id": 0} for i, name in seen.items()]


def streams(profile: Profile, base: str, category: str | None = None) -> list[Json]:
    files = export._picon_files()
    out: list[Json] = []
    for e in entries(profile):
        if category and str(e["category_id"]) != category:
            continue
        out.append({"num": len(out) + 1, "name": e["name"], "stream_type": "live", "stream_id": e["stream_id"],
                    "stream_icon": _logo(base, e["ref"], e["name"], files), "epg_channel_id": e["channel_id"],
                    "added": "0", "category_id": str(e["category_id"]), "category_ids": [e["category_id"]],
                    "custom_sid": "", "tv_archive": 0, "direct_source": "", "tv_archive_duration": 0})
    return out


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def short_epg(stream_id: str, limit: int | None, everything: bool = False) -> Json:
    """get_short_epg (the next few events) or get_simple_data_table (everything=True: all of them,
    with now_playing). Titles and descriptions in base64, as the apps expect."""
    found = stream_of(stream_id)
    if found is None:
        return {"epg_listings": []}
    ref = found[0]
    now = time.time()
    events: list[tuple[int, int, str, str]] = []
    try:
        from enigma import eEPGCache
        known = iptv.epg_refs([ref]).get(ref)
        for row in (eEPGCache.getInstance().lookupEvent(["RBDTSE", (known, 0, -1, -1)]) if known else None) or []:
            _, begin, duration, title, short, ext = (list(row) + [None] * 6)[:6]
            if begin and duration and title and begin + duration > now:
                desc = (export._text(short) + "\n" + export._text(ext)).strip() if ext and ext != short else export._text(short)
                events.append((begin, duration, export._text(title), desc))
    except Exception as e:
        log("xtream EPG lookup: %s" % e)
    if not events:  # some channels only carry now/next
        from .watch import _epg_lookup
        for which in (0, 1):
            for begin, duration, title in _epg_lookup([ref], which).values():
                events.append((begin, duration, export._text(title), ""))
    events.sort()
    if not everything:
        events = events[:limit or SHORT_EPG]
    cid = export._channel_id(ref)
    return {"epg_listings": [
        {"id": str(begin), "epg_id": "", "title": _b64(title), "lang": "", "start": _time(begin),
         "end": _time(begin + duration), "description": _b64(desc), "channel_id": cid,
         "start_timestamp": str(begin), "stop_timestamp": str(begin + duration),
         "now_playing": 1 if begin <= now < begin + duration else 0, "has_archive": 0}
        for begin, duration, title, desc in events]}


def m3u(profile: Profile, base: str) -> str:
    """get.php: the profile as an M3U playlist, with the same stream links the app would build."""
    files = export._picon_files()
    auth = "username=%s&password=%s" % (profile["username"], profile["password"])
    guide = "%s/xmltv.php?%s" % (base, auth)
    writer = export.M3UWriter([("url-tvg", guide), ("x-tvg-url", guide)])
    for e in entries(profile):
        writer.add(e["name"], live_url(base, profile, e["stream_id"]), [
            ("tvg-id", e["channel_id"]), ("tvg-name", e["name"]),
            ("tvg-logo", _logo(base, e["ref"], e["name"], files) or None), ("group-title", e["category"])])
    return writer.text()


def live_url(base: str, profile: Profile, stream_id: int) -> str:
    return "%s/live/%s/%s/%d.ts" % (base, profile["username"], profile["password"], stream_id)


def api(profile: Profile, action: str, args: dict[str, str], host: str, port: int, base: str) -> object:
    """player_api.php: the JSON answer for one action. Films and series: none."""
    if not action:
        return account(profile, host, port, base.startswith("https://"))
    if action == "get_live_categories":
        return categories(profile)
    if action == "get_live_streams":
        return streams(profile, base, args.get("category_id") or None)
    if action in ("get_vod_categories", "get_vod_streams", "get_series_categories", "get_series"):
        return []
    if action in ("get_short_epg", "get_simple_data_table"):
        limit = args.get("limit", "")
        return short_epg(args.get("stream_id", ""), int(limit) if limit.isdigit() else None,
                         everything=action == "get_simple_data_table")
    if action in ("get_vod_info", "get_series_info"):
        return {}
    raise KeyError("Unknown action: %s" % action)


def summary(base: str) -> Json:
    """What the page's IPTV screen needs: the profiles, the lists to choose from, the qualities,
    and the server address to enter in the app."""
    from . import watch
    return {"profiles": profiles(), "bouquets": watch.bouquets(hidden=True)["bouquets"], "qualities": list(export.QUALITIES),
            "server": base}
