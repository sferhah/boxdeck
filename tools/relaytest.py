"""Read the plugin's stream relay like a browser would and report what arrives.
  python tools/relaytest.py REF [seconds] [quality]"""
import http.client
import sys
import time

ref = sys.argv[1]
seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 20
q = sys.argv[3] if len(sys.argv) > 3 else "hd"
t0 = time.time()
conn = http.client.HTTPConnection("192.168.52.184", 80, timeout=30)
conn.request("GET", "/tunersetup/stream?ref=%s&q=%s" % (ref, q))
r = conn.getresponse()
print("HTTP %d after %.1f s, type %s, encoding %s" % (r.status, time.time() - t0, r.getheader("Content-Type"), r.getheader("Transfer-Encoding")))
if r.status != 200:
    print("body:", r.read().decode("utf-8", "replace"))
    sys.exit(1)
total, sync_ok, first = 0, True, None
start = time.time()
while time.time() - start < seconds:
    chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
    if not chunk:
        print("stream ended by the server after %.1f s" % (time.time() - start))
        break
    if first is None:
        first = chunk
        sync_ok = chunk[0] == 0x47
    total += len(chunk)
dur = time.time() - start
print("received %d bytes in %.1f s = %.2f Mbit/s, starts with TS sync byte: %s" % (total, dur, total * 8 / dur / 1e6, sync_ok))
conn.close()
