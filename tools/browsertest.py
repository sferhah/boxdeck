"""Drive headless Edge through the DevTools protocol to test the Watch page for real.

  python tools/browsertest.py [URL] [seconds] [screenshot.png] [javascript run at 10 s]

Prints console messages, failed requests and, every few seconds, the video element's state
(currentTime advancing = frames are being decoded). Saves a screenshot at the end."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

import websocket

URL = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.52.184/tunersetup/watch"
SECONDS = float(sys.argv[2]) if len(sys.argv) > 2 else 20
SHOT = sys.argv[3] if len(sys.argv) > 3 else None
ACTION = sys.argv[4] if len(sys.argv) > 4 else None  # JavaScript run once, ACTION_AT seconds after loading
ACTION_AT = 10
PORT = 9333

edge = next(p for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")) if os.path.exists(p))
profile = tempfile.mkdtemp(prefix="edge-test-")
proc = subprocess.Popen([edge, "--headless=new", "--remote-debugging-port=%d" % PORT, "--user-data-dir=" + profile,
                         # BT_AUTOPLAY=strict: the browser's usual rule (sound only after a click)
                         "--autoplay-policy=" + ("document-user-activation-required" if os.environ.get("BT_AUTOPLAY") == "strict"
                                                 else "no-user-gesture-required"),
                         "--mute-audio", "--window-size=" + os.environ.get("BT_SIZE", "1280,800"),
                         "--no-first-run", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(50):
        try:
            targets = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json" % PORT, timeout=2))
            page = next(t for t in targets if t["type"] == "page")
            break
        except Exception:
            time.sleep(0.3)
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=5, suppress_origin=True)
    msg_id = [0]

    def send(method, **params):
        msg_id[0] += 1
        ws.send(json.dumps({"id": msg_id[0], "method": method, "params": params}))
        return msg_id[0]

    def call(method, **params):
        i = send(method, **params)
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == i:
                return m.get("result", {})
            handle(m)

    t0 = time.time()

    def handle(m):
        meth = m.get("method", "")
        p = m.get("params", {})
        if meth == "Runtime.consoleAPICalled":
            text = " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))
            print("%5.1fs console.%s: %s" % (time.time() - t0, p.get("type"), text[:300]))
        elif meth == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            print("%5.1fs EXCEPTION: %s" % (time.time() - t0, (d.get("exception", {}).get("description") or d.get("text", ""))[:400]))
        elif meth == "Network.responseReceived":
            r = p["response"]
            print("%5.1fs HTTP %s %s" % (time.time() - t0, r["status"], r["url"].replace("http://192.168.52.184", "")[:120]))
        elif meth == "Network.loadingFailed":
            print("%5.1fs FAILED %s %s" % (time.time() - t0, p.get("errorText"), p.get("canceled")))

    for d in ("Runtime.enable", "Network.enable", "Page.enable"):
        call(d)
    call("Page.navigate", url=URL)
    js = ("(() => { const v = document.querySelector('video'); const o = document.getElementById('overlay');"
          " return JSON.stringify({t: v && +v.currentTime.toFixed(1), ready: v && v.readyState, paused: v && v.paused,"
          " w: v && v.videoWidth, h: v && v.videoHeight, overlay: o && o.style.display !== 'none' ? o.textContent : '',"
          " muted: v && v.muted, lists: document.querySelectorAll('.bq').length, rows: document.querySelectorAll('.ch').length}); })()")
    next_poll = time.time() + 2
    acted = False
    # BT_SHOTS=20,45: also screenshots at these seconds (SHOT with -20, -45 added to its name)
    shots_at = [float(x) for x in os.environ.get("BT_SHOTS", "").split(",") if x.strip()] if SHOT else []
    ws.settimeout(0.5)
    while time.time() - t0 < SECONDS:
        try:
            handle(json.loads(ws.recv()))
        except websocket.WebSocketTimeoutException:
            pass
        if ACTION and not acted and time.time() - t0 >= ACTION_AT:
            acted = True
            ws.settimeout(5)
            r = call("Runtime.evaluate", expression=ACTION, returnByValue=True)
            ws.settimeout(0.5)
            print("%5.1fs ACTION -> %s" % (time.time() - t0, r.get("result", {}).get("value")))
        if shots_at and time.time() - t0 >= shots_at[0]:
            at = shots_at.pop(0)
            ws.settimeout(10)
            name = "%s-%d%s" % (os.path.splitext(SHOT)[0], at, os.path.splitext(SHOT)[1])
            open(name, "wb").write(base64.b64decode(call("Page.captureScreenshot", format="png")["data"]))
            ws.settimeout(0.5)
            print("%5.1fs screenshot: %s" % (time.time() - t0, name))
        if time.time() >= next_poll:
            next_poll = time.time() + 3
            ws.settimeout(5)
            r = call("Runtime.evaluate", expression=js, returnByValue=True)
            ws.settimeout(0.5)
            print("%5.1fs state %s" % (time.time() - t0, r.get("result", {}).get("value")))
    if SHOT:
        ws.settimeout(10)
        data = call("Page.captureScreenshot", format="png")["data"]
        open(SHOT, "wb").write(base64.b64decode(data))
        print("screenshot:", SHOT)
    ws.close()
finally:
    proc.terminate()
