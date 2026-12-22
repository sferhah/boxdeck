"""Detect selected ports of one tuner through the API and print the evidence.
  python tools/detect_ports.py TUNER PORTS     e.g.  python tools/detect_ports.py 0 AD"""
import json
import sys
import time
import urllib.request

BASE = "http://192.168.52.184/tunersetup/api/"


def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


tuner, ports = int(sys.argv[1]), list(sys.argv[2].upper())
call("detect", {"tuners": [tuner], "ports": ports})
while True:
    job = call("job")["job"]
    if job["state"] != "running":
        break
    time.sleep(3)
print("state:", job["state"])
for port, f in job["result"]["tuners"][str(tuner)]["ports"].items():
    if not f:
        print(port, "nothing found")
        continue
    print("%s -> %s %s | locked %d%s from %s | network %s announces %s" % (
        port, f.get("orbital"), f.get("name"), f["freq"], f["pol"], f.get("probe_sat"),
        f.get("network"), f.get("nit_orbital")))
    for c in f.get("candidates", []):
        print("     candidate %4d %-45s %d/%d (confirmed %d)" % (c["orbital"], c["name"][:45], c["hits"], c["tried"], c["confirmed"]))
