"""Small client for the TunerSetup API, used for testing from the PC.

  python tools/apitest.py status
  python tools/apitest.py detect [tuner ...]        (no apply)
  python tools/apitest.py apply                     (apply the last detection)
  python tools/apitest.py scan [orbital ...]
  python tools/apitest.py favourites
"""
import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://192.168.52.184/tunersetup/api/"


def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, **json.load(e)}


def follow():
    last = None
    seen = 0
    while True:
        job = call("job")["job"]
        for line in job["log"][seen:]:
            print(line, flush=True)
        seen = len(job["log"])
        msg = "%5.1f%% %s" % (job["progress"], job["message"])
        if msg != last:
            print("   ..", msg, flush=True)
            last = msg
        if job["state"] != "running":
            return job
        time.sleep(2)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    args = sys.argv[2:]
    if cmd == "status":
        print(json.dumps(call("status"), indent=1, ensure_ascii=False))
    elif cmd == "detect":
        r = call("detect", {"tuners": [int(a) for a in args]} if args else {})
        if "http_error" in r:
            return print(r)
        job = follow()
        print(json.dumps({k: v.get("proposal") for k, v in job["result"]["tuners"].items()}, indent=1, ensure_ascii=False))
    elif cmd == "apply":
        print(json.dumps(call("apply", {}), indent=1, ensure_ascii=False))
    elif cmd == "scan":
        r = call("scan", {"positions": [int(a) for a in args]} if args else {})
        if "http_error" in r:
            return print(r)
        job = follow()
        print(json.dumps([{k: p[k] for k in ("label", "services")} for p in job["result"]["passes"]], ensure_ascii=False))
    elif cmd == "favourites":
        f = call("favourites")
        print("channels in db:", f.get("services_in_db"))
        for b in f.get("bouquets", []):
            print("%-40s playable %4d  dead %4d  other-sat %4d  iptv %4d  %s" % (
                b["name"][:40], b["playable"], b["dead"], b.get("elsewhere", 0), b["iptv"], b["file"]))
    else:
        print(call(cmd, json.loads(args[0]) if args else None))


if __name__ == "__main__":
    main()
