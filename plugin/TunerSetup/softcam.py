"""Choose the softcam: the program that decrypts channels with the card in the receiver's reader.

openATV's own arrangement: /etc/init.d/softcam is a link to one of the start scripts
/etc/init.d/softcam.<name> (softcam.None does nothing), and the receiver starts that one at boot.
Switching stops the running softcam, points the link to the new script and starts it, so the
choice also holds after a restart. It runs in the background as a job (log on the setup page)."""
import os
import re

from enigma import eConsoleAppContainer, eTimer

from .core import Job, Json, controller, log

INIT_DIR = "/etc/init.d"
LINK = "softcam"
PREFIX = "softcam."
NONE = "None"  # softcam.None: no softcam
TIMEOUT_MS = 60000  # a start script that hasn't finished by then is stopped
_NAME = re.compile(r"^[A-Za-z0-9._+-]+$")  # names that are safe in the shell command


def softcams() -> list[str]:
    """The softcams that have a start script, "None" first."""
    try:
        files = os.listdir(INIT_DIR)
    except OSError:
        return []
    names = [f[len(PREFIX):] for f in files
             if f.startswith(PREFIX) and _NAME.match(f[len(PREFIX):]) and os.path.isfile(os.path.join(INIT_DIR, f))]
    return sorted(names, key=lambda n: (n != NONE, n.lower()))


def current() -> str:
    """The softcam the link points to; "None" without a link."""
    try:
        target = os.path.basename(os.readlink(os.path.join(INIT_DIR, LINK)))
    except OSError:  # no link (or a plain file instead of one)
        return NONE
    return target[len(PREFIX):] if target.startswith(PREFIX) else NONE


def summary() -> Json:
    return {"current": current(), "softcams": softcams()}


def command(name: str) -> str:
    """Stop the running softcam, point the link to the new one, start it."""
    link = os.path.join(INIT_DIR, LINK)
    return "sh %s stop; ln -sfn %s%s %s && sh %s start" % (link, PREFIX, name, link, link)


class _Switch(object):
    """One switch in progress: runs command() and turns its output into the job's log."""

    def __init__(self, job: Job, name: str) -> None:
        self.job = job
        self.name = name
        self.buf = b""
        self.container = eConsoleAppContainer()
        self.container.dataAvail.append(self._data)
        self.container.appClosed.append(self._closed)
        self.timer = eTimer()
        self.timer.callback.append(self._timeout)

    def start(self) -> None:
        self.timer.start(TIMEOUT_MS, True)
        self.container.execute(command(self.name))

    def _data(self, data: bytes | str) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        self.buf += data
        *lines, rest = self.buf.split(b"\n")
        self.buf = rest
        for line in lines:
            text = line.decode("utf-8", "replace").strip()
            if text:
                self.job.add(text)

    def _closed(self, retval: int | None) -> None:
        global _active
        self.timer.stop()
        if self.buf.strip():
            self._data(b"\n")
        _active = None
        if self.job.state != "running":
            return
        now = current()
        if now != self.name:
            self.job.end("error", "The softcam could not be changed: still %s" % now)
        elif retval:
            self.job.end("error", "%s did not start (its start script ended with %s)" % (self.name, retval))
        else:
            self.job.end("done", "Softcam: %s" % self.name if self.name != NONE else "Softcam: none")

    def _timeout(self) -> None:
        self.job.end("error", "The start script of %s did not finish within %d s" % (self.name, TIMEOUT_MS // 1000))
        try:
            self.container.kill()
        except Exception as e:
            log("softcam kill: %s" % e)


_active: _Switch | None = None  # keeps the running switch (and its container) alive


def switch(name: object) -> Job:
    """Make name the active softcam. name: as the page sends it (any JSON value); ValueError unless
    it names a start script. Busy while another job, a recording or a browser stream runs (they
    would lose their picture)."""
    global _active
    available = softcams()
    if not isinstance(name, str) or name not in available:
        raise ValueError("Unknown softcam: %s (choose from %s)" % (name, ", ".join(available) or "none installed"))
    ctl = controller()
    ctl._check_free()
    old = current()
    job = ctl.job = Job("softcam", {"from": old, "to": name})
    job.add("Switching softcam: %s -> %s" % (old, name))
    _active = _Switch(job, name)
    _active.start()
    return job
