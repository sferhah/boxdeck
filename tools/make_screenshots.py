"""Makes the README's screenshots (docs/screenshots/*.png): the plugin's real pages in headless Edge.

  python tools/make_screenshots.py [name...]        needs: python -m pip install --user websocket-client

The pages are served from this PC with made-up data (below), never from a receiver: no real channel
list, address, name or password can end up in a picture. The TV picture is a drawing."""
import base64
import http.server
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import parse_qs, urlparse

import websocket

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "plugin", "BoxDeck", "web")
OUT = os.path.join(ROOT, "docs", "screenshots")
VERSION = re.search(r'^VERSION = "([^"]+)"', open(os.path.join(ROOT, "plugin", "BoxDeck", "core.py"), encoding="utf-8").read(), re.M).group(1)
PORT, DEBUG_PORT = 8790, 9334
NOW = int(time.time())
ADDRESS = "http://192.168.1.20:8099"

PICTURE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">
<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#24406e"/><stop offset=".55" stop-color="#e08a5b"/>
<stop offset="1" stop-color="#f6d29a"/></linearGradient></defs>
<rect width="1280" height="720" fill="url(#s)"/><circle cx="860" cy="372" r="62" fill="#fff0c9"/>
<path d="M0 470 L190 310 L330 430 L520 250 L730 455 L900 350 L1090 450 L1280 330 V720 H0Z" fill="#5b4a6b"/>
<path d="M0 560 L240 440 L470 550 L700 465 L960 565 L1280 455 V720 H0Z" fill="#37334f"/>
<path d="M0 640 Q320 560 640 625 T1280 600 V720 H0Z" fill="#1d2136"/></svg>"""

SATELLITES = {130: "13.0E Hot Bird 13F/13G", 192: "19.2E Astra 1KR/1L/1M/1N"}
CHANNELS = [("News", [("Morning News HD", "World Report", "The Weather"), ("Channel 24", "Business Hour", "Headlines")]),
            ("General", [("One HD", "Mountains of the World", "The Evening Show"), ("Two HD", "Cooking at Home", "Quiz Time"),
                         ("City TV", "Streets and Markets", "Local News")]),
            ("Documentaries", [("Planet HD", "Life in the Reef", "Deserts"), ("History One", "The Silk Road", "Castles")]),
            ("Children", [("Kids Club", "The Little Robot", "Story Time")]), ("Internet", [("Festival TV", "Concert of the Week", "Backstage")])]
LISTS = [("userbouquet.home.tv", "Home", 9), ("userbouquet.news.tv", "News", 14), ("userbouquet.films.tv", "Films and series", 22),
         ("userbouquet.sport.tv", "Sport", 17), ("userbouquet.kids.tv", "Children", 9), ("userbouquet.music.tv", "Music", 12)]


def ref(n):
    return "1:0:19:%X:1:1:820000:0:0:0:" % (0x100 + n)


def programmes(n, now, after):
    begin = NOW - 600 * (n % 5 + 1)
    return {"begin": begin, "duration": 3600, "title": now}, {"begin": begin + 3600, "duration": 3600, "title": after}


def channels():
    items, n = [], 0
    for section, rows in CHANNELS:
        items.append({"type": "section", "name": section})
        for name, now, after in rows:
            first, second = programmes(n, now, after)
            items.append({"type": "channel", "name": name, "ref": "iptv:1" if section == "Internet" else ref(n), "available": True, "sat": 192, "number": n + 1, "now": first, "next": second})
            n += 1
    return items


def signal():
    """A day: steady in standby, a shower that dims both dishes and cuts one for a while, TV in the evening."""
    rnd, samples = random.Random(7), []
    rain = NOW - 9.5 * 3600
    for orbital, port, level, depth in ((130, "A", 78, 50), (192, "B", 84, 95)):
        def quality(t):
            return level - depth * math.exp(-((t - rain) / 2200) ** 2) + rnd.uniform(-1, 1)
        for t in range(NOW - 86400, NOW - 4 * 3600, 600):
            q = round(quality(t))
            lock = q > 15
            samples.append({"t": t, "orbital": orbital, "port": port, "src": "probe", "lock": lock, "ok": lock,
                            "q": q if lock else None, "db": round(q * 0.17, 1) if lock else None})
        on = (NOW - 4 * 3600, NOW - 2 * 3600) if orbital == 192 else (NOW - 2 * 3600, NOW)
        for t in range(on[0], on[1], 60):
            q = round(quality(t) - 5 + 3 * ((t - on[0]) // 2700 % 2))
            samples.append({"t": t, "orbital": orbital, "port": port, "src": "watch", "lock": True, "ok": True, "q": q, "db": round(q * 0.17, 1)})
    sats = [{"orbital": o, "label": SATELLITES[o].split(" ")[0], "name": SATELLITES[o], "port": p, "freq": f, "pol": pol, "channels": c,
             "onid": on, "tsid": ts} for o, p, f, pol, c, on, ts in ((130, "A", 11200, "V", 24, 318, 1200), (192, "B", 11400, "H", 19, 1, 1010))]
    return {"satellites": sats, "samples": sorted(samples, key=lambda s: s["t"]), "now": NOW, "standby": False, "probing": False,
            "blocked": None, "next_probe": NOW + 600}


def found(orbital, tried, services, snr):
    return {"orbital": orbital, "name": SATELLITES[orbital], "network": "", "services": services, "snr": snr,
            "candidates": [{"orbital": orbital, "hits": tried, "tried": tried, "confirmed": tried}]}


JOB = {"id": 1, "kind": "detect", "state": "done", "progress": 100, "message": "Detection finished", "params": {}, "log": [],
       "result": {"tuners": {"0": {"ports": {"A": found(130, 6, ["Morning News HD", "City TV"], 78), "B": found(192, 6, ["One HD", "Planet HD"], 84),
                                             "C": None, "D": None},
                                   "proposal": {"configMode": "simple", "diseqcMode": "diseqc_a_b_c_d", "diseqcA": 130, "diseqcB": 192, "diseqcC": 3601,
                                                "diseqcD": 3601, "summary": "DiSEqC A/B/C/D: A=13.0°E, B=19.2°E"}}}}}


def port(orbital):
    return {"orbital": orbital, "name": SATELLITES[orbital], "label": "%.1f°E" % (orbital / 10)}


def answer(path, query):
    """The API's answer to a GET, or None."""
    bouquets = [{"file": f, "name": n, "channels": c, "iptv": c if n == "Music" else 0} for f, n, c in LISTS]
    if path == "watch/epg":
        items = [i for i in channels() if i.get("ref") == query.get("ref", [""])[0]]
        return {k: items[0][k] for k in ("name", "now", "next")} if items else {}
    return {
        "status": {"busy": False, "streams": 0, "job": JOB, "gui_started": 1, "own_port": {"port": 8099, "listening": True, "error": None},
                   "box": "Your receiver", "version": VERSION, "tuners": [
                       {"slot": 0, "name": "Tuner A", "description": "DVB-S2X", "dvbs": True, "configMode": "simple", "diseqcMode": "diseqc_a_b_c_d",
                        "ports": {"A": port(130), "B": None, "C": None, "D": None}, "satellites": [130]},
                       {"slot": 1, "name": "Tuner B", "description": "DVB-S2X", "dvbs": True, "configMode": "nothing", "satellites": []}]},
        "job": {"job": JOB},
        "satellites": {"satellites": [{"orbital": o, "name": n} for o, n in SATELLITES.items()]},
        "signal": signal(),
        "bouquets": {"bouquets": bouquets},
        "watch/channels": {"items": channels()},
        "session": {"logged_in": False, "login_needed": False, "capabilities": ["epg", "iptv", "log", "logos", "transcoding", "users"]},
        "watch/qualities": {"qualities": [{"id": "fhd", "label": "FHD 1080p"}, {"id": "hd", "label": "HD 720p"}, {"id": "sd", "label": "SD 576p"}, {"id": "low", "label": "Low 360p"}]},
        "profiles": {"server": ADDRESS, "bouquets": bouquets, "qualities": ["raw", "fhd", "hd", "sd", "low"], "profiles": [
            {"username": "livingroom", "password": "example-1", "bouquets": [b[0] for b in LISTS], "qualities": ["raw"]},
            {"username": "tablet", "password": "example-2", "bouquets": ["userbouquet.kids.tv", "userbouquet.films.tv"], "qualities": ["hd", "sd"]},
            {"username": "phone", "password": "example-3", "bouquets": ["userbouquet.news.tv"], "qualities": ["low"]}]},
        "sources": {"lists": [], "portals": [], "logins": [], "sources": [{"id": "0", "name": "My provider", "kind": "xtream", "server": "tv.example.org", "groups": ["News", "Music"], "channels": 84,
                                 "missing": [], "updated": NOW - 7200, "error": None, "busy": False,
                                 "guide": {"channels": 79, "error": None}, "own_guide": False, "guide_busy": False}]},
        "settings": {"zap": "smart"},
        "softcam": {"current": "None", "softcams": ["None"], "running": [], "missing": []},
        "plugins": {"plugins": [], "backups": [], "backup_dir": "", "restart_needed": False},
    }.get(path)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        path, code = url.path.lstrip("/"), 200
        if path.startswith("api/"):
            data = answer(path[4:], parse_qs(url.query))
            code, kind, body = 200 if data is not None else 404, "application/json", json.dumps(data or {"error": "not in the demo"}).encode()
        elif path in ("screen", "picture.svg"):
            kind, body = "image/svg+xml", PICTURE.encode()
        elif path == "lang/list":
            kind, body = "text/javascript", b"LANG_NAMES = {}"
        elif path.startswith("lang/") and re.fullmatch(r"[a-z]+", path[5:]):
            with open(os.path.join(WEB, "..", "lang", path[5:] + ".json"), "rb") as f:
                kind, body = "text/javascript", b"TEXTS = " + f.read()
        else:
            name = {"": "index.html", "watch": "watch.html", "remote": "remote.html", "mpegts.js": "vendor/mpegts.js"}.get(path, path)
            file = os.path.normpath(os.path.join(WEB, name))
            if file.startswith(WEB + os.sep) and os.path.isfile(file):
                with open(file, "rb") as f:
                    body = f.read()
                kind = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".svg": "image/svg+xml", ".png": "image/png"}.get(
                    os.path.splitext(file)[1], "application/octet-stream")
            else:
                code, kind, body = 404, "text/plain", b"not found"
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


# the drawing in place of the video, which needs a receiver
PLAYING = "play(items.find(i => i.name === 'One HD')); setTimeout(() => { stopPlayer(); setOverlay(''); video.poster = 'picture.svg'; }, 1500);"
SHOTS = [  # name, page, width, height, phone, JavaScript run once loaded
    ("tuners", "#tuners", 1280, 1080, False, ""),
    ("signal", "#signal", 1280, 1060, False, ""),
    ("iptv", "#iptv", 1280, 560, False, ""),
    ("watch", "watch", 1280, 720, False, PLAYING),
    ("remote", "remote", 1280, 960, False, ""),
    ("phone", "watch", 390, 780, True, PLAYING),
]


def main():
    wanted = sys.argv[1:]
    os.makedirs(OUT, exist_ok=True)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    edge = next(p for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")) if os.path.exists(p))
    proc = subprocess.Popen([edge, "--headless=new", "--remote-debugging-port=%d" % DEBUG_PORT, "--mute-audio", "--no-first-run",
                             "--user-data-dir=" + tempfile.mkdtemp(prefix="edge-shots-"), "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        page = None
        for _ in range(50):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json" % DEBUG_PORT, timeout=2) as r:
                    page = next(t for t in json.load(r) if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.3)
        assert page, "Edge did not start"
        ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=20, suppress_origin=True)
        count = [0]

        def call(method, **params):
            count[0] += 1
            ws.send(json.dumps({"id": count[0], "method": method, "params": params}))
            while True:
                m = json.loads(ws.recv())
                if m.get("id") == count[0]:
                    assert "error" not in m, m
                    return m["result"]

        call("Emulation.setLocaleOverride", locale="en-GB")
        ahead = (21 - time.gmtime(NOW).tm_hour + 11) % 24 - 11  # the pages' clock: about 21:00, whenever this runs
        call("Emulation.setTimezoneOverride", timezoneId="Etc/GMT%+d" % -ahead)  # (these names have the sign reversed)
        call("Emulation.setScrollbarsHidden", hidden=True)
        call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
        for name, path, width, height, phone, js in SHOTS:
            if wanted and name not in wanted:
                continue
            call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2 if phone else 1.5, mobile=phone)
            call("Page.navigate", url="about:blank")  # else a new #name alone would not reload the page
            call("Page.navigate", url="http://127.0.0.1:%d/%s" % (PORT, path))
            time.sleep(1.2)
            if js:
                r = call("Runtime.evaluate", expression=js)
                assert "exceptionDetails" not in r, r
                time.sleep(2)
            file = os.path.join(OUT, name + ".png")
            with open(file, "wb") as f:
                f.write(base64.b64decode(call("Page.captureScreenshot", format="png")["data"]))
            print("%s (%d KB)" % (os.path.relpath(file, ROOT), os.path.getsize(file) // 1024))
        ws.close()
    finally:
        proc.terminate()
        server.shutdown()


if __name__ == "__main__":
    main()
