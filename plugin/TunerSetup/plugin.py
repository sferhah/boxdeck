from enigma import eTimer

from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Sources.StaticText import StaticText
from Plugins.Plugin import PluginDescriptor
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen

from .core import Busy, get_controller, log, tuner_letter

VERSION = "1.0"


def _ip():
    try:
        from Components.Network import iNetwork
        for adapter in ("eth0", "wlan0"):
            ip = iNetwork.getAdapterAttribute(adapter, "ip")
            if ip and any(ip):
                return ".".join(str(x) for x in ip)
    except Exception:
        pass
    return "<receiver IP>"


_SKIN = """
    <screen name="TunerSetupScreen" position="center,center" size="1100,620" title="Tuner Setup">
        <widget name="info" position="20,15" size="1060,540" font="Regular;24" valign="top" />
        <widget source="key_red" render="Label" position="20,570" size="250,40" backgroundColor="#9f1313" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
        <widget source="key_green" render="Label" position="290,570" size="250,40" backgroundColor="#1f771f" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
        <widget source="key_yellow" render="Label" position="560,570" size="250,40" backgroundColor="#a08000" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
        <widget source="key_blue" render="Label" position="830,570" size="250,40" backgroundColor="#18188b" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
    </screen>"""


def _scaled_skin():
    """The skin above is for a 1280 wide desktop; scale numbers for HD/FHD/UHD skins."""
    import re
    try:
        from enigma import getDesktop
        f = getDesktop(0).size().width() / 1280.0
    except Exception:
        f = 1.0
    if abs(f - 1.0) < 0.05:
        return _SKIN

    def scale(m):
        return "%s=\"%s\"" % (m.group(1), ",".join(v if not v.isdigit() else str(int(round(int(v) * f))) for v in m.group(2).split(",")))
    s = re.sub(r'(position|size)="([^"]+)"', scale, _SKIN)
    return re.sub(r'font="Regular;(\d+)"', lambda m: 'font="Regular;%d"' % round(int(m.group(1)) * f), s)


class TunerSetupScreen(Screen):
    skin = _scaled_skin()

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle("Tuner Setup %s" % VERSION)
        self.ctl = get_controller(session)
        self["info"] = Label("")
        self["key_red"] = StaticText("Close / Cancel job")
        self["key_green"] = StaticText("Detect dishes")
        self["key_yellow"] = StaticText("Apply detected")
        self["key_blue"] = StaticText("Scan satellites")
        self["actions"] = ActionMap(["ColorActions", "OkCancelActions"], {
            "cancel": self.close,
            "ok": self.refresh,
            "red": self.red,
            "green": self.detect,
            "yellow": self.apply,
            "blue": self.scan,
        }, -1)
        self.timer = eTimer()
        self.timer.callback.append(self.refresh)
        self.onLayoutFinish.append(self.refresh)
        self.timer.start(1000, False)
        self.onClose.append(self.timer.stop)

    def refresh(self):
        lines = ["Web page and API: http://%s/tunersetup/  (or port 8099)" % _ip(), ""]
        for t in self.ctl.tuners():
            if not t.get("dvbs"):
                continue
            mode = self.ctl.mode_label(t.get("configMode"), t.get("diseqcMode"))
            if t.get("configMode") == "simple":
                ports = ", ".join("%s=%s" % (k, v["label"]) for k, v in sorted(t["ports"].items()) if v) or "no satellites"
                lines.append("%s: %s  (%s)" % (t["name"], ports, mode))
            else:
                lines.append("%s: %s" % (t["name"], mode))
        job = self.ctl.job
        if job:
            lines += ["", "Last job: %s - %s (%d%%)" % (job.kind, job.state, job.progress), job.message]
            if job.kind == "detect" and self.ctl.last_detect and job.state == "done":
                lines.append("Detected setup (yellow to apply):")
                for slot, p in sorted(self.ctl.last_detect.items()):
                    lines.append("  Tuner %s: %s" % (tuner_letter(int(slot)), p.get("summary")))
            lines += job.log[-6:]
        self["info"].setText("\n".join(lines))

    def _run(self, fn):
        try:
            fn()
        except (Busy, ValueError) as e:
            self.session.open(MessageBox, str(e), MessageBox.TYPE_ERROR, timeout=8)
        self.refresh()

    def red(self):
        if self.ctl.busy():
            self.ctl.cancel()
            self.refresh()
        else:
            self.close()

    def detect(self):
        self._run(lambda: self.ctl.start_detect())

    def apply(self):
        def done():
            r = self.ctl.apply()
            self.session.open(MessageBox, "Tuner setup applied.\n" + "\n".join(
                "Tuner %s: %s" % (tuner_letter(int(s)), q["summary"]) for s, q in sorted(r["tuners"].items())),
                MessageBox.TYPE_INFO, timeout=10)
        self._run(done)

    def scan(self):
        self._run(lambda: self.ctl.start_scan())


def main(session, **kwargs):
    session.open(TunerSetupScreen)


def sessionstart(reason, session=None, **kwargs):
    if reason == 0 and session is not None:
        get_controller(session)
        try:
            from .web import register
            register()
        except Exception as e:
            log("web registration failed: %s" % e)


def Plugins(**kwargs):
    import os
    icon = "plugin.png" if os.path.exists(os.path.join(os.path.dirname(__file__), "plugin.png")) else None
    menu = dict(name="Tuner Setup", description="Detect dishes, set up tuners, scan, check favourites",
                where=PluginDescriptor.WHERE_PLUGINMENU, fnc=main)
    if icon:
        menu["icon"] = icon
    return [
        PluginDescriptor(where=PluginDescriptor.WHERE_SESSIONSTART, fnc=sessionstart),
        PluginDescriptor(**menu),
    ]
