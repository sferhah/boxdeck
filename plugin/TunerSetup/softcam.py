"""Choose the softcam: the program that decrypts channels with the card in the receiver's reader.

openATV's own arrangement: /etc/init.d/softcam is a link to one of the start scripts
/etc/init.d/softcam.<name> (softcam.None does nothing), and the receiver starts that one at boot.
Switching stops the running softcam, points the link to the new script and starts it, so the
choice also holds after a restart. It runs in the background as a job (log on the setup page).

Start scripts differ: most start their program in the background and end within 1-2 s; some
(UltraCam's) run it in the foreground, so the script never ends while the softcam runs. After
WAIT_MS the switch therefore stops waiting: done if the link points to the new softcam, the script
left running (killing it would kill the softcam)."""
import os
import re

from enigma import eConsoleAppContainer, eTimer

from .core import Job, Json, controller, log

INIT_DIR = "/etc/init.d"
LINK = "softcam"
PREFIX = "softcam."
NONE = "None"  # softcam.None: no softcam
WAIT_MS = 8000  # the slowest usual script (oscam-emu: stop, 1 s, start) takes about 2 s
OUTPUT = "/tmp/tunersetup-softcam-%d.log"  # per job: a script still running can't touch the next one's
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


def command(name: str, output: str) -> str:
    """Stop the running softcam, point the link to the new one, start it.

    The scripts write to the file output, not to our pipe: a softcam program inherits the script's
    output, and Enigma2 only reports the command finished once that pipe closes, which a running
    softcam never does. The file is printed (and removed) once the scripts have ended."""
    link = os.path.join(INIT_DIR, LINK)
    scripts = "sh %s stop; ln -sfn %s%s %s && sh %s start" % (link, PREFIX, name, link, link)
    return "(%s) >%s 2>&1 </dev/null; rc=$?; cat %s; rm -f %s; exit $rc" % (scripts, output, output, output)


def _lines(data: bytes) -> list[str]:
    return [t for t in (line.decode("utf-8", "replace").strip() for line in data.split(b"\n")) if t]


class _Switch(object):
    """One switch in progress: runs command() and turns its output into the job's log."""

    def __init__(self, job: Job, name: str) -> None:
        self.job = job
        self.name = name
        self.output = OUTPUT % job.id
        self.buf = b""
        self.container = eConsoleAppContainer()
        self.container.dataAvail.append(self._data)
        self.container.appClosed.append(self._closed)
        self.timer = eTimer()
        self.timer.callback.append(self._waited)

    def start(self) -> None:
        self.timer.start(WAIT_MS, True)
        self.container.execute(command(self.name, self.output))

    def _data(self, data: bytes | str) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        self.buf += data
        *lines, rest = self.buf.split(b"\n")
        self.buf = rest
        for text in _lines(b"\n".join(lines)):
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

    def _waited(self) -> None:
        """The script still runs after WAIT_MS: stop waiting, without killing anything. Enigma2's
        kill() hits the whole process group, softcam included; dropping the container kills too,
        so it is kept."""
        global _active
        try:
            self.container.dataAvail.remove(self._data)
            self.container.appClosed.remove(self._closed)
        except ValueError:
            pass
        _abandoned.append(self.container)
        del _abandoned[:-5]
        _active = None
        try:
            with open(self.output, "rb") as f:
                for text in _lines(f.read()):
                    self.job.add(text)
        except OSError:
            pass
        now = current()
        log("softcam: start script of %s still running after %d s, left running" % (self.name, WAIT_MS // 1000))
        if now == self.name:
            self.job.end("done", "Softcam: %s (its start script keeps running: the softcam runs inside it)" % self.name)
        else:
            self.job.end("error", "The softcam could not be changed: still %s (the stop script of %s did not end)" % (now, now))


_active: _Switch | None = None  # keeps the running switch (and its container) alive
_abandoned: list[object] = []  # containers of scripts still running after WAIT_MS, kept so nothing kills them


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
