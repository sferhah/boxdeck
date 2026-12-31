"""Stand-ins for the receiver, so the plugin's code runs on a PC under unittest.

Import this module before anything from BoxDeck. It installs fake `enigma`, `Components.*`
and `twisted.*` modules (only what the plugin touches), puts plugin/ on sys.path, and offers
FakeBox: a temporary /etc/enigma2 with real-format files (bouquets.tv, favourites lists,
lamedb5) that the real Controller reads, plus a fake EPG cache."""
import os
import shutil
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugin"))


def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


# ---------------------------------------------------------------- enigma


class FakeEPG(object):
    """eEPGCache stand-in. events: [(ref, begin, duration, title, short, ext)] for the range query;
    nownext: {(ref, 0 or 1): (begin, duration, title)} for the now/next query."""

    def __init__(self):
        self.events = []
        self.nownext = {}

    def importEvents(self, ref, events):
        self.events = [e for e in self.events if e[0] != ref] + [(ref,) + tuple(e[:5]) for e in events]

    def lookupEvent(self, query):
        fmt, wanted = query[0], query[1:]
        if fmt == "RBDTSE":  # (ref, 0, -1, -1): every event of these services
            refs = set(w[0] for w in wanted)
            return [e for e in self.events if e[0] in refs]
        if fmt == "RBDT":  # (ref, which, -1): now (0) or next (1)
            out = []
            for ref, which, _ in wanted:
                e = self.nownext.get((ref, which))
                if e:
                    out.append((ref,) + tuple(e))
            return out
        raise AssertionError("unexpected EPG query format %r" % fmt)


EPG = FakeEPG()


class _Timer(object):
    def __init__(self):
        self.callback = []

    def start(self, *a):
        pass

    def stop(self):
        pass


class _DB(object):
    @staticmethod
    def getInstance():
        return _DB()

    def saveServicelist(self):
        pass

    def reloadBouquets(self):
        pass


class FakeContainer(object):
    """eConsoleAppContainer stand-in: records the command instead of running it. A test plays the
    program's part: output() for what it prints, closed() when it ends."""
    last = None  # the latest container, for the test to drive

    def __init__(self):
        self.dataAvail, self.appClosed = [], []
        self.command, self.killed = None, False
        FakeContainer.last = self

    def execute(self, command):
        self.command = command

    def kill(self):
        self.killed = True

    def output(self, data):
        for cb in list(self.dataAvail):
            cb(data)

    def closed(self, retval):
        for cb in list(self.appClosed):
            cb(retval)


class FakeFrontend(object):
    def __init__(self):
        self.closed = False

    def closeFrontend(self, force=False):
        self.closed = True
        return 0

    def reopenFrontend(self):
        self.closed = False


class FakeResourceManager(object):
    """eDVBResourceManager stand-in: hands out a raw channel per tuner, unless busy."""
    busy = False
    frontend = FakeFrontend()

    @classmethod
    def getInstance(cls):
        return cls()

    def allocateRawChannel(self, slot):
        if FakeResourceManager.busy:
            return None
        return types.SimpleNamespace(getFrontend=lambda: FakeResourceManager.frontend)


class FakeActionMap(object):
    """eActionMap stand-in: records the key presses (remote name, key code, flag)."""
    pressed = []

    @classmethod
    def getInstance(cls):
        return cls()

    def keyPressed(self, rcu, code, flag):
        FakeActionMap.pressed.append((rcu, code, flag))


_module("enigma", eActionMap=FakeActionMap, eComponentScan=object, eConsoleAppContainer=FakeContainer, eDVBDB=_DB,
        eDVBResourceManager=FakeResourceManager, eTimer=_Timer, eServiceReference=lambda ref="": ref, eServiceCenter=None,
        eEPGCache=types.SimpleNamespace(getInstance=lambda: EPG), getDesktop=lambda n: None,
        iServiceInformation=types.SimpleNamespace(sVideoWidth=5),
        iFrontendInformation=types.SimpleNamespace(signalQuality=1, signalQualitydB=2, signalPower=3, lockState=4))
_module("Screens")
_module("Screens.Standby", inStandby=None)  # a test sets a standby screen (with onClose) to mean "in standby"
_module("Components")
_module("Components.config", config=types.SimpleNamespace(), configfile=types.SimpleNamespace(save=lambda: None))
_module("Components.NimManager", nimmanager=types.SimpleNamespace(getSatListForNim=lambda slot: [], nim_slots=[]))
# what plugin.py's TV screen imports, so its helpers can be tested
_module("Components.ActionMap", ActionMap=object)
_module("Components.Label", Label=object)
_module("Components.Pixmap", Pixmap=object)
_module("Components.Sources")
_module("Components.Sources.StaticText", StaticText=object)
_module("Screens.MessageBox", MessageBox=object)
_module("Screens.Screen", Screen=object)
_module("Plugins")
_module("Plugins.Plugin", PluginDescriptor=object)

# ---------------------------------------------------------------- twisted


class _Resource(object):
    isLeaf = False

    def __init__(self):
        self.children = {}

    def putChild(self, path, child):
        self.children[path] = child

    def getChild(self, path, request):
        return self.children.get(path)

    def getChildWithDefault(self, path, request):  # as twisted's: the children first
        return self.children[path] if path in self.children else self.getChild(path, request)

    def render(self, request):  # as twisted's: render_GET, render_POST...
        return getattr(self, "render_" + request.method.decode())(request)


class FakeCertificate(object):
    """twisted.internet.ssl.PrivateCertificate stand-in: keeps the PEM it was given."""

    def __init__(self, pem):
        self.pem = pem

    @classmethod
    def loadPEM(cls, pem):
        return cls(pem)

    def options(self):
        return FakeOptions(self.pem)


class FakeOptions(object):
    """The TLS options made from a certificate; its context records the callback acme.py sets."""

    def __init__(self, pem):
        self.pem = pem
        self.picker = None

    def getContext(self):
        return self

    def set_tlsext_servername_callback(self, callback):
        self.picker = callback


_module("twisted")
_ssl = _module("twisted.internet.ssl", PrivateCertificate=FakeCertificate)
_module("twisted.internet", protocol=types.SimpleNamespace(Protocol=object, ClientFactory=object), ssl=_ssl,
        reactor=types.SimpleNamespace(callFromThread=lambda f, *a: f(*a), connectTCP=lambda *a, **k: None,
                                      listenTCP=lambda *a, **k: None, listenSSL=lambda *a, **k: None))
_module("twisted.web", resource=types.SimpleNamespace(Resource=_Resource, NoResource=_Resource),
        server=types.SimpleNamespace(NOT_DONE_YET=1, Site=lambda root: root))

from BoxDeck import acme, auth, core, export, plugins, signallog, softcam, xtream  # noqa: E402  (needs the fakes above)

ROOT_PASSWORD = "box-root-pw"  # root's password in FakeBox's /etc/shadow
_HASHES = {}


class FakeNav(object):
    RecordTimer = types.SimpleNamespace(isRecording=lambda: False)


class FakeSession(object):
    nav = FakeNav()
    opened = []  # (screen, args) of every session.open

    def open(self, screen, *args):
        self.opened.append((screen, args))


FAKE_SESSION = FakeSession()

# ---------------------------------------------------------------- a fake receiver


def ref(sid, tsid=0x440, onid=1, ns=0xC00000, stype=0x19):
    """A DVB service reference as in a favourites list, e.g. 1:0:19:245A:440:1:C00000:0:0:0:"""
    return "1:0:%X:%X:%X:%X:%X:0:0:0:" % (stype, sid, tsid, onid, ns)


class FakeBox(object):
    """A temporary /etc/enigma2 and picon folder, wired into the plugin, with a fresh Controller.

        box = FakeBox()
        box.channel(ref(0x245A), "FRANCE 2")
        box.favourites("userbouquet.fr.tv", "19,2 E - TNT Fr", [ref(0x245A)])
        ...
        box.close()
    """

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="boxdeck-test-")
        self.picons = os.path.join(self.dir, "picon")
        os.mkdir(self.picons)
        self.services = {}  # ref -> name, written to lamedb5
        self.transponders = []  # lamedb5 "t:" lines
        self.lists = []  # [(file, title, lines)], written to bouquets.tv in this order
        self.init_d = os.path.join(self.dir, "init.d")  # stands in for /etc/init.d
        os.mkdir(self.init_d)
        self.root = os.path.join(self.dir, "root")  # the box's file system, for the softcams' programs
        self.proc = os.path.join(self.dir, "proc")  # stands in for /proc
        os.mkdir(self.root)
        os.mkdir(self.proc)
        self._saved = (core.E2DIR, xtream.PROFILES, export.PICON_DIR, core._controller, softcam.INIT_DIR,
                       softcam.TMP_DIR, softcam.WAIT_MS, softcam.ROOT, softcam.PROC_DIR, softcam._kill)
        softcam.TMP_DIR = self.dir
        softcam.ROOT, softcam.PROC_DIR = self.root, self.proc
        self.killed = []  # (pid, signal) of every kill, in order
        softcam._kill = self.kill
        core.E2DIR = self.dir
        xtream.PROFILES = os.path.join(self.dir, "boxdeck-profiles.json")
        export.PICON_DIR = self.picons
        export._PiconCache.mtime, export._PiconCache.files = None, set()
        softcam.INIT_DIR = self.init_d
        softcam._active = None
        self._saved_signal = (signallog.LOG_FILE, signallog.JOB_FILE)
        signallog.LOG_FILE = os.path.join(self.dir, "signal.jsonl")
        signallog.JOB_FILE = os.path.join(self.dir, "signal-job.json")
        self._saved_plugins = (plugins.ROOT, plugins._active, plugins._restart_needed)
        plugins.ROOT, plugins._active, plugins._restart_needed = self.root, None, False
        self._saved_auth = (auth.SETTINGS, auth.SESSIONS, auth.SHADOW, auth.TLS_KEY, auth.TLS_CERT)
        self._saved_acme = (acme.ACCOUNT_KEY, acme.CERT, dict(acme.STATE), acme.DUCKDNS_TOKEN)
        acme.DUCKDNS_TOKEN = os.path.join(self.dir, "boxdeck-duckdns.token")
        acme.ACCOUNT_KEY = os.path.join(self.dir, "boxdeck-acme.key")
        acme.CERT = os.path.join(self.dir, "boxdeck-acme.pem")
        acme._contexts.clear()
        auth.SETTINGS = os.path.join(self.dir, "boxdeck-settings.json")
        auth.SESSIONS = os.path.join(self.dir, "boxdeck-sessions.json")
        auth.SHADOW = os.path.join(self.dir, "shadow")
        auth.TLS_KEY = os.path.join(self.dir, "boxdeck-tls.key")
        auth.TLS_CERT = os.path.join(self.dir, "boxdeck-tls.crt")
        auth._failures.clear()
        auth._basic_ok.clear()
        self.set_root_password(ROOT_PASSWORD)
        core._controller = core.Controller(FAKE_SESSION)
        EPG.events, EPG.nownext = [], {}
        self._write()

    def set_root_password(self, password, salt="Fz3.kQ9w"):
        """Writes /etc/shadow as the box has it: root's "$6$" hash (and another user's line)."""
        if (password, salt) not in _HASHES:  # ~5000 hashes each: once per run
            _HASHES[(password, salt)] = auth.sha512_crypt(password, salt)
        with open(auth.SHADOW, "w", encoding="utf-8") as f:
            f.write("daemon:*:20000:0:99999:7:::\n")
            f.write("root:%s:20000:0:99999:7:::\n" % _HASHES[(password, salt)])

    def close(self):
        (core.E2DIR, xtream.PROFILES, export.PICON_DIR, core._controller, softcam.INIT_DIR,
         softcam.TMP_DIR, softcam.WAIT_MS, softcam.ROOT, softcam.PROC_DIR, softcam._kill) = self._saved
        plugins.ROOT, plugins._active, plugins._restart_needed = self._saved_plugins
        signallog.LOG_FILE, signallog.JOB_FILE = self._saved_signal
        auth.SETTINGS, auth.SESSIONS, auth.SHADOW, auth.TLS_KEY, auth.TLS_CERT = self._saved_auth
        acme.ACCOUNT_KEY, acme.CERT = self._saved_acme[:2]
        acme.DUCKDNS_TOKEN = self._saved_acme[3]
        acme.STATE.update(self._saved_acme[2])
        acme._contexts.clear()
        shutil.rmtree(self.dir, ignore_errors=True)

    def softcams(self, *names, active=None):
        """Start scripts softcam.<name> in init.d; active: where the softcam link points (None: no link)."""
        for n in names:
            with open(os.path.join(self.init_d, "softcam." + n), "w") as f:
                f.write("#!/bin/sh\n")
        if active is not None:
            self.point_softcam(active)

    def script(self, name, text):
        """A start script softcam.<name> with this text."""
        with open(os.path.join(self.init_d, "softcam." + name), "w", newline="\n") as f:
            f.write(text)

    def file(self, path, content=b"\x7fELF fake binary"):
        """A file of the box (a program by default: it starts like an ELF binary); its real path here."""
        real = os.path.join(self.root, path.lstrip("/"))
        os.makedirs(os.path.dirname(real), exist_ok=True)
        with open(real, "wb") as f:
            f.write(content)
        return os.path.realpath(real)

    def process(self, pid, path=None, deleted=False, cmdline=None):
        """A running process: of the program at path (a /proc/<pid>/exe link), and/or with this
        command line (a list of arguments, as /proc/<pid>/cmdline holds them)."""
        os.makedirs(os.path.join(self.proc, str(pid)))
        if path:
            target = os.path.realpath(os.path.join(self.root, path.lstrip("/"))) + (" (deleted)" if deleted else "")
            os.symlink(target, os.path.join(self.proc, str(pid), "exe"))
        if cmdline:
            with open(os.path.join(self.proc, str(pid), "cmdline"), "wb") as f:
                f.write(b"".join(a.encode() + b"\0" for a in cmdline))

    def kill(self, pid, sig):
        """os.kill stand-in: records the kill and ends the process."""
        self.killed.append((pid, sig))
        d = os.path.join(self.proc, str(pid))
        if not os.path.isdir(d):
            raise ProcessLookupError(pid)
        shutil.rmtree(d)

    def point_softcam(self, name):
        """What the switch command does on the box: (re)point the link."""
        link = os.path.join(self.init_d, "softcam")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink("softcam." + name, link)

    def channel(self, service_ref, name):
        """A channel the receiver has in its channel list (lamedb5)."""
        self.services[service_ref] = name
        self._write()

    def favourites(self, filename, title, refs, markers=()):
        """A favourites list; markers: [(index, text)] inserted before that entry."""
        lines = ["#NAME %s" % title]
        for i, r in enumerate(refs):
            for at, text in markers:
                if at == i:
                    lines += ["#SERVICE 1:64:0:0:0:0:0:0:0:0::%s" % text, "#DESCRIPTION %s" % text]
            lines += ["#SERVICE %s" % r, "#DESCRIPTION %s" % self.services.get(r, "")]
        self.lists.append((filename, title, lines))
        self._write()

    def transponder(self, ns, tsid, onid, freq_khz, sr, pol, orbital, system=0, modulation=1):
        """A transponder as lamedb5 lists it; orbital as lamedb writes it (-70 for 7.0°W)."""
        self.transponders.append("t:%08x:%04x:%04x,s:%d:%d:%d:4:%d:2:0:%d:%d:0:2" % (ns, tsid, onid, freq_khz, sr, pol, orbital, system, modulation))
        self._write()

    def picon(self, service_ref):
        with open(os.path.join(self.picons, "_".join(service_ref.split(":")[:10]).upper() + ".png"), "wb"):
            pass

    def _write(self):
        with open(os.path.join(self.dir, "bouquets.tv"), "w", encoding="utf-8") as f:
            f.write("#NAME Bouquets (TV)\n")
            for filename, _, _ in self.lists:
                f.write('#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "%s" ORDER BY bouquet\n' % filename)
        for filename, _, lines in self.lists:
            with open(os.path.join(self.dir, filename), "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        with open(os.path.join(self.dir, "lamedb5"), "w", encoding="utf-8") as f:
            f.write("eDVB services /5/\n")
            for line in self.transponders:
                f.write(line + "\n")
            for r, name in self.services.items():
                p = r.split(":")
                f.write('s:%s:%s:%s:%s:%s:0,"%s",p:test\n' % (p[3].zfill(4), p[6].zfill(8), p[4].zfill(4), p[5].zfill(4), int(p[2], 16), name))


class Request(object):
    """Enough of twisted's Request for the plugin's resources."""

    def __init__(self, method="GET", args=None, body=b"", postpath=(), host=b"192.168.52.184", port=80, uri=b"/",
                 client="192.168.52.10", secure=False, headers=None, cookies=None):
        self.method = method.encode()
        self.args = {k.encode(): [v.encode()] for k, v in (args or {}).items()}
        self.content = types.SimpleNamespace(read=lambda: body)
        self.postpath = [p.encode() for p in postpath]
        self.code = 200
        self.headers = {}
        self._host = host
        self._port = port
        self.uri = uri
        self.prepath = []
        self.path = uri.split(b"?")[0]
        self.client, self.secure = client, secure
        # what the browser sends: Host with the port unless it's the scheme's default, as browsers do;
        # a POST from the page is JSON
        default = 443 if secure else 80
        self.request_headers = {b"host": host + (b"" if port == default else b":%d" % port)}
        if method == "POST":
            self.request_headers[b"content-type"] = b"application/json"
        self.request_headers.update({k.lower(): v for k, v in (headers or {}).items()})
        self.cookies_in = dict(cookies or {})
        self.cookies_set = []  # (name, value, options) of every addCookie

    def redirect(self, url):
        self.code = 302
        self.headers[b"Location"] = url

    def setResponseCode(self, code):
        self.code = code

    def setHeader(self, k, v):
        self.headers[k] = v

    def getHeader(self, k):
        return self.request_headers.get(k.lower())

    def getRequestHostname(self):
        return self._host

    def getHost(self):  # the box's end of the connection: its address on the home network
        return types.SimpleNamespace(host="192.168.52.184", port=self._port)

    def getClientAddress(self):
        return types.SimpleNamespace(host=self.client)

    def isSecure(self):
        return self.secure

    def getCookie(self, name):
        return self.cookies_in.get(name)

    def addCookie(self, name, value, **options):
        self.cookies_set.append((name, value, options))
        if options.get("max_age") != "0":  # the browser keeps it for its next requests
            self.cookies_in[name] = value.encode() if isinstance(value, str) else value
        else:
            self.cookies_in.pop(name, None)

    # an answer written later (NOT_DONE_YET): write(), finish(); gone() plays the browser leaving
    written = b""
    finished = False
    _errbacks = None

    def notifyFinish(self):
        self._errbacks = []
        return types.SimpleNamespace(addErrback=self._errbacks.append)

    def write(self, data):
        assert not self.finished
        self.written += data

    def registerProducer(self, producer, streaming):
        pass

    def unregisterProducer(self):
        pass

    def finish(self):
        assert not self.finished
        self.finished = True

    def gone(self):
        for cb in self._errbacks or []:
            cb(Exception("connection lost"))
