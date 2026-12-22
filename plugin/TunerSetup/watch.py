"""Watch live channels in the browser: channel lists from the favourites lists, now/next from
the EPG cache, and a relay for the receiver's hardware-transcoded stream (port 8001), so the
page's player can read it from the same origin as the page."""
import time

from enigma import eEPGCache, eServiceReference
from twisted.internet import protocol, reactor

from .core import fix_mojibake, get_controller, log

STREAM_PORT = 8001
# Encoder presets (H.264 + AAC, which browsers play). Values as the Enigma2 stream server expects.
QUALITIES = {
    "hd": {"label": "HD 720p", "bitrate": 2500000, "width": 1280, "height": 720},
    "sd": {"label": "SD 576p", "bitrate": 1200000, "width": 1024, "height": 576},
    "low": {"label": "Low 360p", "bitrate": 600000, "width": 640, "height": 360},
}
ZAP_WAIT = 0.5  # seconds to let the tuner lock after switching channel before streaming
PREBUFFER = 96 * 1024  # bytes of encoder output that prove there is a picture
NO_PICTURE_TIMEOUT = 8.0  # seconds without that much output before giving up


def _epg_lookup(refs, which):
    """{ref: (begin, duration, title)} for 'now' (0) or 'next' (1)."""
    if not refs:
        return {}
    epg = eEPGCache.getInstance()
    query = ["RBDT"] + [(r, which, -1) for r in refs]
    out = {}
    try:
        for row in epg.lookupEvent(query) or []:
            if row and row[0] and row[3]:
                out[row[0]] = (row[1], row[2], fix_mojibake(row[3]))
    except Exception as e:
        log("EPG lookup: %s" % e)
    return out


def bouquets():
    """Favourites lists with at least one channel that is in the channel list."""
    ctl = get_controller()
    services = ctl._load_services()
    out = []
    for name in ctl._bouquet_files():
        if not name.endswith(".tv"):
            continue
        title, _, entries = ctl._parse_bouquet(name)
        keys = [ctl._classify(ref) for _, ref, _ in entries]
        available = sum(1 for kind, key in keys if kind == "dvb" and key in services)
        if available:
            out.append({"file": name, "name": title.replace("::", "").strip(" |:") or name, "channels": available})
    return {"bouquets": out}


def channels(bouquet):
    ctl = get_controller()
    if bouquet not in ctl._bouquet_files():
        raise ValueError("Unknown favourites list: %s" % bouquet)
    services = ctl._load_services()
    _, _, entries = ctl._parse_bouquet(bouquet)
    items = []
    for _, ref, desc in entries:
        kind, key = ctl._classify(ref)
        if kind == "marker":
            items.append({"type": "section", "name": desc or ref.split(":")[-1]})
        elif kind == "dvb":
            name = services.get(key) or desc or ref
            items.append({"type": "channel", "ref": ref, "name": name, "available": key in services,
                          "sat": ctl._sat_of(key)})
    refs = [i["ref"] for i in items if i.get("available")]
    now, nxt = _epg_lookup(refs, 0), _epg_lookup(refs, 1)
    for i in items:
        if i.get("ref") in now:
            b, d, t = now[i["ref"]]
            i["now"] = {"begin": b, "duration": d, "title": t}
        if i.get("ref") in nxt:
            b, d, t = nxt[i["ref"]]
            i["next"] = {"begin": b, "duration": d, "title": t}
    return {"bouquet": bouquet, "items": items, "time": int(time.time())}


def epg(ref):
    ctl = get_controller()
    now, nxt = _epg_lookup([ref], 0), _epg_lookup([ref], 1)
    fmt = lambda e: {"begin": e[0], "duration": e[1], "title": e[2]} if e else None
    kind, key = ctl._classify(ref)
    name = ctl._load_services().get(key) if kind == "dvb" else None
    return {"ref": ref, "name": name, "now": fmt(now.get(ref)), "next": fmt(nxt.get(ref)), "time": int(time.time())}


# ---------------------------------------------------------------- stream relay


class _Upstream(protocol.Protocol):
    """Reads the stream server's response and writes the body to the browser request."""

    def __init__(self, relay):
        self.relay = relay
        self.head = b""
        self.started = False

    def connectionMade(self):
        self.transport.write(b"GET " + self.relay.path + b" HTTP/1.0\r\nHost: 127.0.0.1\r\nUser-Agent: TunerSetup\r\n\r\n")
        self.relay.upstream = self.transport
        self.relay.request.registerProducer(self.transport, True)

    def dataReceived(self, data):
        if not self.started:
            self.head += data
            if b"\r\n\r\n" not in self.head:
                if len(self.head) > 8192:
                    self.transport.loseConnection()
                return
            head, data = self.head.split(b"\r\n\r\n", 1)
            self.head = b""
            status = head.split(b"\r\n", 1)[0]
            if b" 200" not in status:
                log("stream server answered %r" % status)
                self.relay.fail(502, "The receiver's stream server refused the channel (%s)" % status.decode("latin-1"))
                self.transport.loseConnection()
                return
            self.started = True
        if data and not self.relay.closed:
            self.relay.feed(data)

    def connectionLost(self, reason):
        self.relay.upstream_lost()


class _Factory(protocol.ClientFactory):
    def __init__(self, relay):
        self.relay = relay

    def buildProtocol(self, addr):
        return _Upstream(self.relay)

    def clientConnectionFailed(self, connector, reason):
        self.relay.fail(502, "Could not reach the receiver's stream server")


class Relay(object):
    def __init__(self, request, ref, quality):
        self.request = request
        self.ref = ref
        if quality == "raw":  # as broadcast, for IPTV apps (browsers can't play its sound)
            params = ""
        else:
            q = QUALITIES[quality]
            params = "?bitrate=%d?width=%d?height=%d?vcodec=h264?aspectratio=2?interlaced=0" % (q["bitrate"], q["width"], q["height"])
        self.path = ("/" + ref + params).encode("utf-8")
        self.upstream = None
        self.closed = False
        self.counted = False
        # Hold the response until real picture data arrives: a channel the receiver can't
        # unlock gives the encoder nothing, and the browser would otherwise wait forever.
        self.flowing = False
        self.prebuf = []
        self.prebuf_len = 0
        self.watchdog = None
        request.notifyFinish().addBoth(self._client_gone)

    def feed(self, data):
        if self.flowing:
            self.request.write(data)
            return
        self.prebuf.append(data)
        self.prebuf_len += len(data)
        if self.prebuf_len >= PREBUFFER:
            self.flowing = True
            if self.watchdog and self.watchdog.active():
                self.watchdog.cancel()
            self.request.write(b"".join(self.prebuf))
            self.prebuf = []

    def _no_picture(self):
        if not self.flowing and not self.closed:
            log("watch: no picture from %s (%d bytes)" % (self.ref, self.prebuf_len))
            self.fail(504, "No picture from this channel: it is probably encrypted and the receiver can't unlock it, or the signal is too weak")

    def start(self):
        ctl = get_controller()
        ctl.active_streams += 1
        self.counted = True
        cur = ctl.session.nav.getCurrentlyPlayingServiceOrGroup()
        if cur is None or cur.toString() != self.ref:
            log("watch: switching to %s" % self.ref)
            ctl.session.nav.playService(eServiceReference(self.ref))
            reactor.callLater(ZAP_WAIT, self._connect)
        else:
            self._connect()

    def _connect(self):
        if self.closed:
            return
        self.watchdog = reactor.callLater(NO_PICTURE_TIMEOUT, self._no_picture)
        reactor.connectTCP("127.0.0.1", STREAM_PORT, _Factory(self), timeout=10)

    def fail(self, code, msg):
        if self.closed:
            return
        try:
            if not self.request.startedWriting:
                self.request.setResponseCode(code)
                self.request.setHeader(b"Content-Type", b"text/plain; charset=utf-8")
                self.request.write(msg.encode("utf-8"))
        except Exception:
            pass
        self._finish()

    def upstream_lost(self):
        self._finish()

    def _client_gone(self, _):
        self.closed = True
        if self.watchdog and self.watchdog.active():
            self.watchdog.cancel()
        if self.upstream is not None:
            self.upstream.loseConnection()
        self._uncount()

    def _finish(self):
        if self.watchdog and self.watchdog.active():
            self.watchdog.cancel()
        if self.upstream is not None:
            self.upstream.loseConnection()
        if not self.closed:
            self.closed = True
            try:
                self.request.unregisterProducer()
            except Exception:
                pass
            try:
                self.request.finish()
            except Exception:
                pass
        self._uncount()

    def _uncount(self):
        if self.counted:
            self.counted = False
            ctl = get_controller()
            ctl.active_streams = max(0, ctl.active_streams - 1)
