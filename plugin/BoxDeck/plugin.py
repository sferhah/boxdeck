from __future__ import annotations
import re
from collections.abc import Callable
from typing import Any

from enigma import eTimer

from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Pixmap import Pixmap
from Components.Sources.StaticText import StaticText
from Plugins.Plugin import PluginDescriptor
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen

from . import qr
from .core import VERSION, Busy, Session, controller, get_controller, log, tuner_letter
from .i18n import _, tr


def _ip() -> str:
    try:
        from Components.Network import iNetwork
        for adapter in ("eth0", "wlan0"):
            ip = iNetwork.getAdapterAttribute(adapter, "ip")
            if ip and any(ip):
                return ".".join(str(x) for x in ip)
    except Exception:
        pass
    return "<%s>" % _("receiver IP")


def page_url() -> str:
    """The page's address on the plugin's own port, the main one (it works without OpenWebif);
    OpenWebif's port 80 when the plugin's own port could not be opened."""
    from . import web
    if web.OWN_PORT["listening"]:
        return "http://%s:%d/" % (_ip(), web.OWN_PORT["port"])
    return "http://%s/%s/" % (_ip(), web.MOUNT.decode())


def url_line() -> str:
    """The TV screen's address line; it says so when the plugin's own port could not be opened."""
    from . import web
    own = web.OWN_PORT
    if own["listening"]:
        return _("Web page and API: %s") % page_url()
    return _("Web page: %s  (%s)") % (page_url(), tr(own["error"] or "") or _("port %d is not open") % own["port"])


QR_FILE = "/tmp/boxdeck-qr.png"


_SKIN = """
    <screen name="BoxDeckScreen" position="center,center" size="1100,620" title="BoxDeck">
        <widget name="info" position="20,15" size="770,480" font="Regular;24" valign="top" />
        <widget name="url" position="20,515" size="1060,40" font="Regular;24" halign="center" valign="center" />
        <widget name="qr" position="800,15" size="280,280" alphatest="off" />
        <widget name="qr_hint" position="800,300" size="280,60" font="Regular;20" halign="center" valign="top" />
        <widget source="key_red" render="Label" position="20,570" size="250,40" backgroundColor="#9f1313" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
        <widget source="key_green" render="Label" position="290,570" size="250,40" backgroundColor="#1f771f" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
        <widget source="key_yellow" render="Label" position="560,570" size="250,40" backgroundColor="#a08000" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
        <widget source="key_blue" render="Label" position="830,570" size="250,40" backgroundColor="#18188b" foregroundColor="#ffffff" font="Regular;22" halign="center" valign="center" />
    </screen>"""


def _scaled_skin() -> str:
    """The skin above is for a 1280 wide desktop; scale numbers for HD/FHD/UHD skins."""
    try:
        from enigma import getDesktop
        f = float(getDesktop(0).size().width()) / 1280.0
    except Exception:
        f = 1.0
    if abs(f - 1.0) < 0.05:
        return _SKIN

    def scale(m: re.Match[str]) -> str:
        return "%s=\"%s\"" % (m.group(1), ",".join(v if not v.isdigit() else str(int(round(int(v) * f))) for v in m.group(2).split(",")))
    s = re.sub(r'(position|size)="([^"]+)"', scale, _SKIN)
    return re.sub(r'font="Regular;(\d+)"', lambda m: 'font="Regular;%d"' % round(int(m.group(1)) * f), s)


class BoxDeckScreen(Screen):
    skin = _scaled_skin()

    def __init__(self, session: Session) -> None:
        Screen.__init__(self, session)
        self.setTitle("BoxDeck %s" % VERSION)
        get_controller(session)
        self.ctl = controller()
        self["info"] = Label("")
        self["url"] = Label(url_line())
        self["qr"] = Pixmap()
        self["qr_hint"] = Label(_("Scan to open the page on a phone or tablet"))
        self.onLayoutFinish.append(self.show_qr)
        self["key_red"] = StaticText(_("Close / Cancel job"))
        self["key_green"] = StaticText(_("Detect dishes"))
        self["key_yellow"] = StaticText(_("Apply detected"))
        self["key_blue"] = StaticText(_("Scan satellites"))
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

    def show_qr(self) -> None:
        """The page's address as a QR code, drawn at the widget's size (no scaling, sharp edges)."""
        try:
            size = self["qr"].instance.size()
            with open(QR_FILE, "wb") as f:
                f.write(qr.png(qr.encode(page_url()), min(size.width(), size.height())))
            self["qr"].instance.setPixmapFromFile(QR_FILE)
        except Exception as e:  # the screen works without it
            log("QR code not shown: %s" % e)
            self["qr_hint"].setText("")

    def refresh(self) -> None:
        lines = []
        for t in self.ctl.tuners():
            if not t.get("dvbs"):
                continue
            mode = tr(self.ctl.mode_label(t.get("configMode"), t.get("diseqcMode")))
            if t.get("configMode") == "simple":
                ports = ", ".join("%s=%s" % (k, v["label"]) for k, v in sorted(t["ports"].items()) if v) or _("no satellites")
                lines.append("%s: %s  (%s)" % (tr(t["name"]), ports, mode))
            else:
                lines.append("%s: %s" % (tr(t["name"]), mode))
        job = self.ctl.job
        if job:
            lines += ["", "%s (%d%%)" % (_("Last job: %s - %s") % (tr(job.kind), tr(job.state)), job.progress), tr(job.message)]
            if job.kind == "detect" and self.ctl.last_detect and job.state == "done":
                lines.append(_("Detected setup (yellow to apply):"))
                for slot, p in sorted(self.ctl.last_detect.items()):
                    lines.append("  " + tr("Tuner %s: %s" % (tuner_letter(int(slot)), p.get("summary"))))
            lines += job.log[-6:]
        self["info"].setText("\n".join(lines))

    def _run(self, fn: Callable[[], object]) -> None:
        try:
            fn()
        except (Busy, ValueError) as e:
            self.session.open(MessageBox, tr(str(e)), MessageBox.TYPE_ERROR, timeout=8)
        self.refresh()

    def red(self) -> None:
        if self.ctl.busy():
            self.ctl.cancel()
            self.refresh()
        else:
            self.close()

    def detect(self) -> None:
        self._run(lambda: self.ctl.start_detect())

    def apply(self) -> None:
        def done() -> None:
            r = self.ctl.apply()
            self.session.open(MessageBox, _("Tuner setup applied.") + "\n" + "\n".join(
                tr("Tuner %s: %s" % (tuner_letter(int(s)), q["summary"])) for s, q in sorted(r["tuners"].items())),
                MessageBox.TYPE_INFO, timeout=10)
        self._run(done)

    def scan(self) -> None:
        self._run(lambda: self.ctl.start_scan())


def main(session: Session, **kwargs: Any) -> None:
    session.open(BoxDeckScreen)


def sessionstart(reason: int, session: Session = None, **kwargs: Any) -> None:
    if reason == 0 and session is not None:
        get_controller(session)
        try:
            from .web import register
            register()
        except Exception as e:
            log("web registration failed: %s" % e)
        try:
            from .signallog import SignalLog
            SignalLog(controller())
        except Exception as e:
            log("signal log not started: %s" % e)
        try:
            from . import sources
            sources.start()
        except Exception as e:
            log("IPTV sources not started: %s" % e)


def Plugins(**kwargs: Any) -> list[Any]:
    import os
    icon = "plugin.png" if os.path.exists(os.path.join(os.path.dirname(__file__), "plugin.png")) else None
    menu: dict[str, Any] = dict(name="BoxDeck", description=_("Tuners, channels, IPTV, softcam, plugins, watch and remote"),
                where=PluginDescriptor.WHERE_PLUGINMENU, fnc=main)
    if icon:
        menu["icon"] = icon
    return [
        PluginDescriptor(where=PluginDescriptor.WHERE_SESSIONSTART, fnc=sessionstart),
        PluginDescriptor(**menu),
    ]
