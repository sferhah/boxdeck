"""Watch live channels in the browser: channel lists from the favourites lists, now/next from
the EPG cache, and a relay for the receiver's hardware-transcoded stream (port 8001), so the
page's player can read it from the same origin as the page."""
from __future__ import annotations
import os
import re
import socket
import time
from collections.abc import Container
from typing import Any, TypedDict
from urllib.parse import quote

from enigma import eEPGCache, eServiceCenter, eServiceReference
from Components.config import config
from twisted.internet import protocol, reactor

from . import auth, core, i18n, iptv, watchlog
from .core import Json, Later, controller, fix_mojibake, log, pos_label

STREAM_PORT = 8001
EpgEvent = tuple[int, int, str]  # (begin, duration in seconds, title)
Request = Any  # a twisted.web request (Twisted has no type information on this PC)


class Preset(TypedDict):
    label: str
    bitrate: int
    width: int
    height: int


# Encoder presets (H.264 + AAC, which browsers play). Values as the Enigma2 stream server expects.
QUALITIES: dict[str, Preset] = {
    "fhd": {"label": "FHD 1080p", "bitrate": 6000000, "width": 1920, "height": 1080},
    "hd": {"label": "HD 720p", "bitrate": 2500000, "width": 1280, "height": 720},
    "sd": {"label": "SD 576p", "bitrate": 1200000, "width": 1024, "height": 576},
    "low": {"label": "Low 360p", "bitrate": 600000, "width": 640, "height": 360},
}
ZAP_WAIT = 0.5  # seconds after switching channel before looking whether the tuner has locked
LOCK_STEP, LOCK_STEPS = 0.25, 8  # then how often, and how many times; without a lock, the channel is played again
LEAVE_STEP, LEAVE_STEPS = 0.25, 8  # how often, and how many times, to look whether the previous stream has ended
NO_PICTURE_BESIDE = ("This channel's stream has no picture while the TV is on another channel. "
                     "The setting “Always zap” on BoxDeck's Tuners screen may help.")
HELD = "Someone else is watching a channel on another frequency, and no other tuner is free. This one can play once they stop."
PREBUFFER = 96 * 1024  # bytes of encoder output that prove there is a picture
START_WAIT = 512 * 1024  # bytes in which a picture should begin: a whole one of a 4K channel can be larger than PREBUFFER
LOOK_AGAIN = 1024 * 1024  # bytes after which the log looks again at a stream that began encrypted, or without saying what it holds
SOUND_WAIT = 3.0  # seconds a converted stream may have a picture without the sound it lists. Then it is asked for once more
SOUND_PAUSE = 0.5  # seconds for the encoder to be let go before that
LISTEN = 16 * 1024  # bytes looked at together, for the sound
NO_PICTURE_TIMEOUT = 8.0  # seconds without that much output before giving up


def _epg_lookup(refs: list[str], which: int) -> dict[str, EpgEvent]:
    """{ref: (begin, duration, title)} for 'now' (0) or 'next' (1)."""
    known = iptv.epg_refs(refs)  # what the EPG calls them: IPTV entries can share one
    wanted = list(dict.fromkeys(known.values()))
    if not wanted:
        return {}
    epg = eEPGCache.getInstance()
    query: list[Any] = ["RBDT"] + [(r, which, -1) for r in wanted]
    out: dict[str, EpgEvent] = {}
    try:
        for row in epg.lookupEvent(query) or []:
            if row and row[0] and row[3]:
                out[row[0]] = (row[1], row[2], fix_mojibake(row[3]))
    except Exception as e:
        log("EPG lookup: %s" % e)
    return {r: out[k] for r, k in known.items() if k in out}


def bouquets(hidden: bool = False) -> Json:
    """Favourites lists with at least one channel to watch: in the channel list, or IPTV. hidden: those the TV doesn't show
    too. numbers: the first and the last of its channels' numbers, so a number typed is found without reading every list;
    None when each list has its own."""
    ctl = controller()
    services = ctl._load_services()
    out = []
    unseen = set() if hidden else ctl.hidden_lists()
    numbered = {} if ctl.numbered_apart() else ctl.channel_numbers()
    for name in ctl._bouquet_files():
        if not name.endswith(".tv") or name in unseen:
            continue
        title, _, entries = ctl._parse_bouquet(name)
        kinds = [(i, ref, *ctl._classify(ref)) for i, ref, _ in entries]
        web = [i for i, ref, kind, _ in kinds if kind == "iptv" and iptv.id_of(ref)]
        aired = [(i, ctl._source_of(key)) for i, _, _, key in kinds if key is not None and key in services]
        lines = web + [i for i, _ in aired]
        if lines:
            mine = numbered.get(name, {})
            numbers = [mine[i] for i in lines if i in mine]
            sources = [s for _, s in aired]
            out.append({"file": name, "name": title.replace("::", "").strip(" |:") or name, "channels": len(lines), "iptv": len(web),
                        "icon": max(("satellite", "cable", "antenna"), key=sources.count) if sources else "web",  # most of them
                        "numbers": [min(numbers), max(numbers)] if numbers else None})
    return {"bouquets": out}


def _logo(ref: str, name: str, files: Container[str]) -> str | None:
    """Its address here, as for its stream."""
    from . import export
    found = export._picon(ref, name, files)
    return "picon/" + quote(found) if found else None


def offered(qualities: list[str] | None = None) -> list[str]:
    """Those of these qualities (None: of all) to choose from: without those the receiver itself says it can't give. If none
    would be left (a profile's only one), they stay: the stream then says why it fails. Links that ask for one still work."""
    of = ["raw", *QUALITIES] if qualities is None else qualities
    if watchlog.cannot_convert():
        return [q for q in of if q == "raw"] or of
    return [q for q in of if q != "fhd"] or of if watchlog.no_1080p() else of


def channels(bouquet: str, qualities: list[str] | None = None) -> Json:
    """qualities: those a user may choose from, None for all. An app only shows and opens what is said here (docs/PROTOCOL.md):
    it doesn't look at the reference to know where a channel comes from."""
    from . import export
    ctl = controller()
    if bouquet not in ctl._bouquet_files():
        raise ValueError("Unknown favourites list: %s" % bouquet)
    services = ctl._load_services()
    _, _, entries = ctl._parse_bouquet(bouquet)
    numbers = ctl.channel_numbers().get(bouquet, {})
    logos = export._picon_files()
    of = offered(qualities)
    items: list[Json] = []
    for i, ref, desc in entries:
        kind, key = ctl._classify(ref)
        if kind == "marker":
            items.append({"type": "section", "name": desc or ref.split(":")[-1]})
        elif key is not None:  # dvb
            ref, own = ctl.own_name(ref, desc)
            name = own or services.get(key) or desc or ref
            sat = ctl._sat_of(key)
            items.append({"type": "channel", "ref": ref, "name": name, "available": key in services,
                          "sat": sat, "number": numbers.get(i),
                          "logo": _logo(ref, name, logos)})
            if key in services:
                items[-1].update(icon=ctl._source_of(key), badge=None if sat is None else pos_label(sat), qualities=of,
                                 stream="stream?ref=" + quote(ref, safe=""), kind="ts")
        elif kind == "iptv" and iptv.id_of(ref):  # never its address: it can hold a login
            name = iptv.name_of(ref, desc)
            items.append({"type": "channel", "ref": iptv.PREFIX + iptv.id_of(ref), "name": name,
                          "available": True, "sat": None, "number": numbers.get(i),
                          "icon": "web", "badge": "IPTV", "qualities": [],
                          "stream": "iptv/" + iptv.id_of(ref), "kind": None,  # known only once its server is asked
                          "logo": _logo(ref, name, logos)})  # found here: the page doesn't know its real ref
    refs = [i["ref"] for i in items if i.get("available")]
    now, nxt = _epg_lookup(refs, 0), _epg_lookup(refs, 1)
    for item in items:
        if item.get("ref") in now:
            item["now"] = _event(now[item["ref"]])
        if item.get("ref") in nxt:
            item["next"] = _event(nxt[item["ref"]])
    return {"bouquet": bouquet, "items": items, "time": int(time.time())}


def _event(e: EpgEvent | None) -> Json | None:
    return {"begin": e[0], "duration": e[1], "title": e[2]} if e else None


def epg(ref: str) -> Json:
    ctl = controller()
    now, nxt = _epg_lookup([ref], 0), _epg_lookup([ref], 1)
    _, key = ctl._classify(ref)
    found = iptv.find(ref)
    name = found[1] if found else ctl._load_services().get(key) if key is not None else None
    return {"ref": ref, "name": name, "now": _event(now.get(ref)), "next": _event(nxt.get(ref)), "time": int(time.time())}


# ---------------------------------------------------------------- stream relay


class _Upstream(protocol.Protocol):
    """Reads the stream server's response and writes the body to the browser request."""

    def __init__(self, relay: "Relay") -> None:
        self.relay = relay
        self.head = b""
        self.started = False

    def connectionMade(self) -> None:
        self.transport.write(b"GET " + self.relay.path + b" HTTP/1.0\r\nHost: 127.0.0.1\r\nUser-Agent: BoxDeck\r\n\r\n")
        self.relay.upstream = self.transport
        self.relay.request.registerProducer(self.transport, True)

    def dataReceived(self, data: bytes) -> None:
        if self.relay.upstream is not self.transport:  # given up for another try
            return
        if not self.started:
            self.head += data
            parts = re.split(rb"\r?\n\r?\n", self.head, maxsplit=1)  # the softcam's relay ends its lines with \n alone
            if len(parts) < 2:
                if len(self.head) > 8192:
                    self.transport.loseConnection()
                return
            head, data = parts
            self.head = b""
            status = head.splitlines()[0] if head else b""
            if b" 200" not in status:
                watchlog.step("the stream server answered %s" % status.decode("latin-1"))
                self.relay.refused(status)
                self.transport.loseConnection()
                return
            self.started = True
        if data and not self.relay.closed:
            self.relay.feed(data)

    def connectionLost(self, reason: Any) -> None:
        if self.relay.upstream is self.transport:
            self.relay.upstream_lost()


class _Factory(protocol.ClientFactory):
    def __init__(self, relay: "Relay") -> None:
        self.relay = relay

    def buildProtocol(self, addr: Any) -> _Upstream:
        return _Upstream(self.relay)

    def clientConnectionFailed(self, connector: Any, reason: Any) -> None:
        self.relay.fail(502, "Could not reach the receiver's stream server")


_open: set["Relay"] = set()  # the streams being relayed

GONE_SECONDS = 60
TCP_USER_TIMEOUT = getattr(socket, "TCP_USER_TIMEOUT", 18)  # Linux's


def _notice_gone(request: Request) -> None:
    """Have the system end the connection of a viewer who takes nothing for a minute: one whose VPN or
    network went away says nothing, and the stream would hold the tuner for a quarter of an hour."""
    try:
        request.transport.socket.setsockopt(socket.IPPROTO_TCP, TCP_USER_TIMEOUT, GONE_SECONDS * 1000)
    except Exception as e:
        log("watch: a lost viewer will be noticed late: %s" % e)


def _tuned(nav: Any, ref: str) -> bool:
    """Whether the box really receives the channel. It can be the one "playing" without a tuner: asked
    for while another stream still held the only one, it stays without a signal until played again."""
    from enigma import iFrontendInformation
    cur = nav.getCurrentlyPlayingServiceOrGroup()
    if cur is None or _ten(cur.toString()) != _ten(ref):
        return False
    service = nav.getCurrentService()
    info = service and service.frontendInfo()
    return bool(info and info.getFrontendInfo(iFrontendInformation.lockState))


def _tv_shows(nav: Any, ref: str) -> bool:
    """Whether the TV is on the channel and has its picture: its decoder knows the size of one, which it doesn't on a channel
    that stays encrypted (compared with the screen on 2026-12-27)."""
    try:
        from enigma import iServiceInformation
        if not _tuned(nav, ref):
            return False
        info = nav.getCurrentService().info()
        return bool(info and info.getInfo(iServiceInformation.sVideoWidth) > 0)
    except Exception as e:
        log("watch: can't tell whether the TV shows the channel: %s" % e)
        return False


def _playable(ref: str, leaving: str = "") -> bool | None:
    """Whether a tuner can receive the channel: one is free, or already on the same transponder. leaving: a channel that
    would be left for it, the TV's. Enigma2's own answer, which knows the cables, the switches and linked tuners; None: it can't tell."""
    try:
        service = eServiceReference(ref)
        info = eServiceCenter.getInstance().info(service)
        return bool(info.isPlayable(service, eServiceReference(leaving) if leaving else eServiceReference())) if info else None
    except Exception as e:
        log("watch: can't tell whether a tuner is free: %s" % e)
        return None


def _reachable(ref: str) -> bool:
    """Whether a tuner can receive the channel while the TV keeps its own."""
    return bool(_playable(ref))


# ---- the softcam's stream relay (openATV): it decrypts the channels of this list, which the stream server gives still encrypted

SOFTCAM_LIST = "whitelist_streamrelay"  # in core.E2DIR
SOFTCAM_WAIT = 0.5  # seconds for it to accept a connection; it is on the receiver itself, as a rule


def _ten(ref: str) -> str:
    return ":".join(ref.strip().split(":")[:10]).upper() + ":"


def softcam_relay(ref: str) -> tuple[str, int] | None:
    """Where the channel has to be taken from, if it is on the list and the relay answers; None: the stream server."""
    try:
        with open(os.path.join(core.E2DIR, SOFTCAM_LIST), encoding="utf-8", errors="replace") as f:
            if _ten(ref) not in {_ten(line) for line in f}:
                return None
    except OSError:
        return None
    host, port = "127.0.0.1", 17999
    try:
        where = config.misc.softcam_streamrelay_url.value
        host = ".".join(map(str, where)) if isinstance(where, (list, tuple)) else str(where) or host
        port = int(config.misc.softcam_streamrelay_port.value)
    except (AttributeError, ValueError):
        pass  # an image without these settings
    try:
        socket.create_connection((host, port), SOFTCAM_WAIT).close()
    except OSError as e:
        watchlog.step("the softcam's stream relay doesn't answer (%s): without it" % type(e).__name__)
        return None
    return host, port


class Relay(object):
    def __init__(self, request: Request, ref: str, quality: str) -> None:
        self.request = request
        self.ref = ref
        self.quality = quality
        self.began = time.time()
        self.sent = 0  # bytes, to the browser
        watchlog.step("asked for %s, %s" % (ref, quality))
        if quality == "raw":  # as broadcast, for IPTV apps (browsers can't play its sound)
            self.params = ""
        else:
            q = QUALITIES[quality]
            self.params = "?bitrate=%d?width=%d?height=%d?vcodec=h264?aspectratio=2?interlaced=0" % (q["bitrate"], q["width"], q["height"])
        self.path = b""  # what the stream server is asked for
        self.upstream: Any = None  # the connection to the stream server
        self.closed = False
        self.counted = False
        self.waits = 0  # for the previous stream to end
        self.looks = 0  # for the tuner's lock
        self.apart = False  # streaming while the TV stays on another channel
        self.zap = auth.settings()["zap"]  # "smart": the TV is switched only if needed; "always"; "never"
        self.softcam = False  # taken from the softcam's relay
        self.plain = False  # that gave nothing: not from there any more
        self.broken = False  # the receiver's image failed to switch the TV
        self.asked = 0  # times no tuner was free, for "never"
        # Hold the response until real picture data arrives: a channel the receiver can't
        # unlock gives the encoder nothing, and the browser would otherwise wait forever.
        self.flowing = False
        self.prebuf: list[bytes] = []
        self.prebuf_len = 0
        self.next_look = PREBUFFER  # bytes kept when they are looked at
        self.unseen = False  # data came, without a picture in clear
        self.wrong_key = False  # it was said to be in clear, and wasn't a picture
        self.sample: list[bytes] | None = None  # the start of a stream the log looks at again
        self.watchdog: Later | None = None
        self.silent: bytes | None = None  # there is a picture, and its sound is waited for: what came since the last look
        self.sounds: set[int] = set()  # where it should come
        self.sound_timer: Later | None = None
        self.asked_for_sound = False  # a second time
        self.mute: watchlog.Mute | None = None  # sent without its sound, which never came
        request.notifyFinish().addBoth(self._client_gone)
        _notice_gone(request)

    def feed(self, data: bytes) -> None:
        if self.flowing:
            if core.left_unnoticed(self.request):
                self._client_gone(None)
                return
            if self.mute:
                data = self.mute(data)
            self.sent += len(data)
            self.request.write(data)
            if self.sample is not None:
                self.sample.append(data)
                if self.sent >= LOOK_AGAIN:
                    watchlog.step("now: %s" % watchlog.contents(b"".join(self.sample)[-LOOK_AGAIN // 2:], self.ref))
                    self.sample = None
            return
        self.prebuf.append(data)
        self.prebuf_len += len(data)
        if self.silent is not None:
            self._listen(data)
        elif self.prebuf_len >= self.next_look:
            data = b"".join(self.prebuf)
            lacks = watchlog.lacks(data, self.ref)
            if "video" in lacks:  # still encrypted, or the encoder got the sound only: nobody could watch that
                key = "key" in lacks
                if not self.unseen or key and not self.wrong_key:
                    watchlog.step("no picture in it so far: %s%s" % (watchlog.contents(data, self.ref), ", decrypted with the wrong key" if key else ""))
                self.unseen, self.wrong_key = True, self.wrong_key or key
                self.prebuf, self.prebuf_len, self.next_look = [], 0, PREBUFFER
                return
            if "start" in lacks and self.prebuf_len < START_WAIT:
                self.next_look = self.prebuf_len + PREBUFFER
                return
            if "audio" in lacks and self.params:  # a player would wait for it too: nothing is lost by keeping it a little
                self.silent, self.sounds = b"", watchlog.sounds(data)
                if self.watchdog:
                    self.watchdog.cancel()
                self.sound_timer = Later(SOUND_WAIT, self._no_sound)
                return
            self._send("audio" not in lacks)

    def _send(self, sound: bool = True) -> None:
        """What was kept, and from now on all that comes."""
        data = b"".join(self.prebuf)
        holds = watchlog.contents(data, self.ref)
        self._stop_listening()
        self.flowing = True
        if self.watchdog:
            self.watchdog.cancel()
        watchlog.step("sending after %.1f s: %s%s" % (time.time() - self.began, holds, "" if sound else ", but no sound this time either: the picture alone" if self.mute else ", no sound yet"))
        if watchlog.NO_LIST in holds or "encrypted" in holds:
            self.sample = [data]
        if self.mute:
            data = self.mute(data)
        self.sent = len(data)
        self.request.write(data)
        self.prebuf = []

    def _listen(self, data: bytes) -> None:
        """Each piece is looked at once: all of it each time would keep the receiver busy."""
        self.silent = (self.silent or b"") + data
        if len(self.silent) < LISTEN:
            return
        if watchlog.brings(self.silent, self.sounds):
            self._send()
        else:
            self.silent = b""

    def _stop_listening(self) -> None:
        self.silent = None
        if self.sound_timer:
            self.sound_timer.cancel()
            self.sound_timer = None

    def _no_sound(self) -> None:
        """Seen on 2027-01-01 with HSE HD, for two minutes, in all qualities but Original: the encoder listed a sound and sent none."""
        if self.closed or self.flowing or self.silent is None:
            return
        if not self.asked_for_sound:
            self.asked_for_sound = True
            watchlog.step("a picture but no sound in %d s: asking the encoder once more" % SOUND_WAIT)
            self._give_up_connection()
            Later(SOUND_PAUSE, self._connect)
            return
        self.mute = watchlog.Mute()
        self._send(False)

    def _no_picture(self) -> None:
        if not self.flowing and not self.closed:
            if self._without_softcam():
                return
            shown = _tv_shows(controller().session.nav, self.ref)
            watchlog.step("no picture in %d s, %s: %s" % (NO_PICTURE_TIMEOUT, "though the TV shows it" if shown else "and the TV isn't showing it",
                                                        "none in what came" if self.unseen else watchlog.contents(b"".join(self.prebuf), self.ref)))
            if shown:
                self.fail(424, "The TV shows this channel, but its stream has no picture: the receiver probably leaves it encrypted. Trying again can help.")
                return
            if self._always_zap_may_help():
                self.fail(428, NO_PICTURE_BESIDE)
                return
            self.fail(504, "No picture from this channel: it is probably encrypted and the receiver can't unlock it, or the signal is too weak")

    def start(self) -> None:
        ctl = controller()
        if self.closed:
            return
        if ctl.signal is not None and ctl.signal.probing:  # a standby signal reading holds the tuner
            ctl.signal.abort()
            Later(1.5, self.start)
            return
        nav = ctl.session.nav
        tuned = _tuned(nav, self.ref)
        # A browser changing channel can ask for the new one a moment before it leaves the old one,
        # which still holds the tuner: let it end first (another viewer's stream doesn't: go on).
        if not tuned and self.waits < LEAVE_STEPS and any(r.ref != self.ref for r in _open):
            self.waits += 1
            Later(LEAVE_STEP, self.start)
            return
        ctl.active_streams += 1
        self.counted = True
        _open.add(self)
        if tuned:
            self._connect()
        else:
            self._choose()

    def _choose(self) -> None:
        """Beside the TV's channel, or by switching the TV to it."""
        if self.closed:
            return
        nav = controller().session.nav
        cur = nav.getCurrentlyPlayingServiceOrGroup()
        other = cur is None or _ten(cur.toString()) != _ten(self.ref)  # else the TV is on it, without a signal
        if other and self.zap != "always" and _reachable(self.ref):
            watchlog.step("a tuner can receive it: the TV isn't switched")
            self.apart = True
            self._connect()
        elif other and self.zap == "never":
            self.asked += 1
            if self.asked <= LEAVE_STEPS:  # a stream that just ended can hold its tuner a moment more
                Later(LEAVE_STEP, self._choose)
            else:
                self.fail(423, "No stream: live TV (or another viewer) is on another frequency, and BoxDeck is set to “Never zap”.")
        elif self._held(cur.toString() if cur is not None else ""):
            self.fail(429, HELD)
        else:
            self._switch(nav)

    def _held(self, tv: str) -> bool:
        """Whether switching the TV would be for nothing: another viewer's stream keeps the tuner it would need, and the TV would
        lose its picture too. Those of OpenWebif aren't known here."""
        return any(r is not self for r in _open) and _playable(self.ref, tv) is False

    def _switch(self, nav: Any) -> None:
        watchlog.step("switching, was: %s" % watchlog.playing(nav))
        if self._play(nav):
            Later(ZAP_WAIT, self._await_lock)

    def _always_zap_may_help(self) -> bool:
        """For a stream beside the TV's channel. It is only suggested: the TV isn't switched without the person knowing."""
        return self.apart and not self.broken and self.zap != "always"

    def _without_softcam(self, why: str = "") -> bool:
        """For a channel its softcam's relay gave nothing of: once more, from the stream server as the others."""
        if not self.softcam or self.flowing or self.closed:
            return False
        watchlog.step("from the softcam's stream relay: %s. Without it now" % (why or "no picture"))
        self.plain = True
        self._give_up_connection()
        self._connect()
        return True

    def _give_up_connection(self) -> None:
        """Before another one."""
        self.softcam = False
        self._stop_listening()
        if self.watchdog:
            self.watchdog.cancel()
        old, self.upstream = self.upstream, None
        if old is not None:
            self.request.unregisterProducer()
            old.loseConnection()
        self.prebuf, self.prebuf_len, self.next_look = [], 0, PREBUFFER
        self.unseen = self.wrong_key = False

    def _play(self, nav: Any) -> bool:
        """False if the image failed to switch the TV (seen on a Zgemma H17 on 2026-12-26): playService runs its own code and
        that of plugins. The channel is then streamed beside the TV's if a tuner can."""
        try:
            cur = nav.getCurrentlyPlayingServiceOrGroup()
            if cur is not None and _ten(cur.toString()) == _ten(self.ref):
                nav.stopService()  # else playing the same channel again does nothing
            nav.playService(eServiceReference(self.ref))
            return True
        except Exception as e:
            watchlog.step("the receiver's image failed to switch: %s" % watchlog.why(e))
        self.broken = True
        if _reachable(self.ref):
            watchlog.step("a tuner can receive it: beside the TV's channel after all")
            self.apart = True
            self._connect()
        else:
            self.fail(502, "The receiver could not stream this channel (no signal or tuner busy).")
        return False

    def _await_lock(self) -> None:
        """The stream only once the tuner has locked. The stream before may have held it a little too
        long for the first try: played once more then, and streamed in the end whatever it says."""
        if self.closed:
            return
        nav = controller().session.nav
        self.looks += 1
        if _tuned(nav, self.ref) or self.looks > 2 * LOCK_STEPS:
            self._connect()
            return
        if self.looks == LOCK_STEPS:
            watchlog.step("no lock yet, switching again: %s" % watchlog.playing(nav))
            if not self._play(nav):
                return
        Later(LOCK_STEP, self._await_lock)

    def _connect(self) -> None:
        if self.closed:
            return
        watchlog.step("asking the stream server, %s" % watchlog.playing(controller().session.nav))
        self.watchdog = Later(NO_PICTURE_TIMEOUT, self._no_picture)
        host, port = "127.0.0.1", STREAM_PORT
        softcam = None if self.plain else softcam_relay(self.ref)
        self.softcam = softcam is not None
        if softcam:
            watchlog.step("from the softcam's stream relay")
            if self.params:  # the encoder reads it there. Encoded twice: the stream server decodes once, then the reference
                address = quote(quote("http://%s:%d/%s" % (*softcam, _ten(self.ref)), safe="/"), safe="/")
                self.path = ("/%s%s:x%s" % (_ten(self.ref), address, self.params)).encode("utf-8")
            else:
                host, port = softcam
                self.path = ("/" + _ten(self.ref)).encode("utf-8")
        else:
            self.path = ("/" + self.ref + self.params).encode("utf-8")
        reactor.connectTCP(host, port, _Factory(self), timeout=10)

    def fail(self, code: int, msg: str) -> None:
        if self.closed or self._without_softcam(msg):
            return
        if code == 502 and self._always_zap_may_help():
            watchlog.step("beside the TV's channel: %s" % msg)
            code, msg = 428, NO_PICTURE_BESIDE
        watchlog.step("answered %d: %s" % (code, msg))
        try:
            if not self.request.startedWriting:
                self.request.setResponseCode(code)
                self.request.setHeader(b"Content-Type", b"text/plain; charset=utf-8")
                self.request.write(i18n.answer(self.request, msg).encode("utf-8"))
        except Exception:
            pass
        self._finish()

    def refused(self, status: bytes) -> None:
        """By the stream server. openATV answers "409 Conflict" to a transcoded stream when its encoders are taken, and also when
        the receiver has none (seen on a Zgemma H17 on 2026-12-26). The page only sees the code: one for each."""
        if b" 409" not in status or not self.params:
            self.fail(502, "The receiver's stream server refused the channel (%s)" % status.decode("latin-1"))
        elif watchlog.encoders():
            self.fail(503, "The receiver's encoder is busy. Try again in a moment.")
        else:
            self.fail(501, "This receiver doesn't seem able to convert video: choose the quality Original.")

    def upstream_lost(self) -> None:
        if self.flowing and not self.closed:
            watchlog.step("the receiver ended the stream after %d kB" % (self.sent // 1000))
        if not self.flowing:
            self.fail(502, "The receiver's stream ended before any picture")  # or tries again
        else:
            self._finish()

    def _client_gone(self, _: Any) -> None:
        if not self.closed:
            watchlog.step("the browser left after %d kB" % (self.sent // 1000))
        self.closed = True
        self._stop_listening()
        if self.watchdog:
            self.watchdog.cancel()
        if self.upstream is not None:
            self.upstream.loseConnection()
        self._uncount()

    def replaced(self) -> None:
        """The same page asks for something else (core.only_stream())."""
        if not self.closed:
            watchlog.step("ended after %d kB: the same page asks for another" % (self.sent // 1000))
            self._finish()

    def _finish(self) -> None:
        self._stop_listening()
        if self.watchdog:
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

    def _uncount(self) -> None:
        _open.discard(self)
        if self.counted:
            self.counted = False
            ctl = controller()
            ctl.active_streams = max(0, ctl.active_streams - 1)
