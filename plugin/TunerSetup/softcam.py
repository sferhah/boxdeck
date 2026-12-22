"""Choose the softcam: the program that decrypts channels with the card in the receiver's reader.

openATV's own arrangement: /etc/init.d/softcam is a link to one of the start scripts
/etc/init.d/softcam.<name> (softcam.None does nothing), and the receiver starts that one at boot.
Switching stops the running softcam, points the link to the new script and starts it, so the
choice also holds after a restart. It runs in the background as a job: the setup page shows its
steps (stop, link, start), the scripts' output, and can abort it.

Start scripts differ: most start their program in the background and end within 1-2 s; some
(UltraCam's) run it in the foreground, so the script never ends while the softcam runs. After
WAIT_MS the switch therefore stops waiting: done if the link points to the new softcam. Nothing is
ever killed (that could leave no softcam running): abort means going back to the previous one."""
import os
import re
import time

from enigma import eConsoleAppContainer, eTimer

from .core import Job, Json, controller, log

INIT_DIR = "/etc/init.d"
TMP_DIR = "/tmp"
LINK = "softcam"
PREFIX = "softcam."
NONE = "None"  # softcam.None: no softcam
WAIT_MS = 8000  # the slowest usual script (oscam-emu: stop, 1 s, start) takes about 2 s
TICK_MS = 300  # how often the scripts' output is read while they run
STEPS = ("stop", "link", "start")  # the markers command() prints, "@stop" etc.
ABORTED = 130  # exit code of a switch stopped at a checkpoint after an abort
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


def _label(name: str) -> str:
    return "no softcam" if name == NONE else name


def command(name: str, output: str, abort_flag: str | None = None) -> str:
    """Stop the running softcam, point the link to the new one, start it; "@stop", "@link" and
    "@start" mark each step in the output. With abort_flag, the switch ends (exit ABORTED) at the
    next checkpoint once that file exists; a start already under way is never interrupted.

    Everything is written to the file output, not to our pipe: a softcam program inherits the
    script's output, and Enigma2 only reports the command finished once that pipe closes, which a
    running softcam never does. The plugin reads the file while the scripts run."""
    link = os.path.join(INIT_DIR, LINK)
    check = " [ -e %s ] && exit %d;" % (abort_flag, ABORTED) if abort_flag else ""
    steps = ("echo @stop; %s sh %s stop;%s echo @link; ln -sfn %s%s %s || exit 1;%s echo @start; sh %s start"
             % (_end_start_scripts(link), link, check, PREFIX, name, link, check, link))
    return "(%s) >%s 2>&1 </dev/null" % (steps, output)


def _end_start_scripts(link: str) -> str:
    """Shell that ends the start scripts of earlier switches still running ("sh LINK start": a
    script whose softcam runs in its foreground, left running after WAIT_MS). Only the script's
    shell is ended, not the softcam it started. Otherwise, once stop kills that softcam, the script
    goes on with its next lines: UltraCam-OScam's then starts oscam-emu next to the new softcam."""
    return ('for p in $(pidof sh); do case "$(tr \'\\0\' \' \' </proc/$p/cmdline 2>/dev/null)" in '
            '"sh %s start ") kill -9 $p;; esac; done;' % link)


def _remove(path: str | None) -> None:
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


class _Switch(object):
    """One run of command(): reads its output as it comes, shows the step and progress in the job.
    rollback: the run that goes back to the previous softcam after an abort."""

    def __init__(self, job: Job, name: str, rollback: bool = False) -> None:
        self.job = job
        self.name = name
        self.rollback = rollback
        base = os.path.join(TMP_DIR, "tunersetup-softcam-%d" % job.id)
        self.output = base + ("-back.log" if rollback else ".log")
        self.flag = None if rollback else base + ".abort"
        self.aborting = False
        self.step = "stop"
        self.stopping = NONE  # the softcam being stopped
        self.began = self.step_began = 0.0
        self.read_pos = 0
        self.buf = b""
        self.container = eConsoleAppContainer()
        self.container.appClosed.append(self._closed)
        self.timer = eTimer()
        self.timer.callback.append(self._tick)

    def start(self) -> None:
        _remove(self.output)
        _remove(self.flag)
        self.stopping = current()
        self.began = self.step_began = time.time()
        self.timer.start(TICK_MS, False)
        self.container.execute(command(self.name, self.output, self.flag))
        self._show()

    # ------------------------------------------------------------ while it runs

    def _tick(self) -> None:
        self._read()
        if time.time() - self.began >= WAIT_MS / 1000.0:
            self._waited()
        else:
            self._show()

    def _read(self, final: bool = False) -> None:
        """New output since the last read: step markers move the step, other lines go to the log."""
        try:
            with open(self.output, "rb") as f:
                f.seek(self.read_pos)
                data = f.read()
        except OSError:
            return
        self.read_pos += len(data)
        self.buf += data + (b"\n" if final else b"")
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            text = line.decode("utf-8", "replace").strip()
            if text.startswith("@") and text[1:] in STEPS:
                self.step, self.step_began = text[1:], time.time()
            elif text:
                self.job.add(text)

    def _show(self) -> None:
        """The step and progress, for the page: stop 0-40 %, link 40-50 %, start 50-95 % (the
        start has no end to wait for, so it advances with the time left before WAIT_MS)."""
        job = self.job
        if self.step == "start":
            left = max(0.5, WAIT_MS / 1000.0 - (self.step_began - self.began))
            progress = 50 + 45 * min(1.0, (time.time() - self.step_began) / left)
        else:
            progress = {"stop": 5, "link": 40}[self.step]
        job.progress = progress
        text = {"stop": "Stopping %s" % _label(self.stopping),
                "link": "Pointing the softcam link to %s" % _label(self.name),
                "start": "Starting %s" % _label(self.name)}[self.step]
        if self.rollback:
            text = "Aborted, going back: " + text[0].lower() + text[1:]
        elif self.aborting:
            text += " (abort asked: going back to %s once this step ends)" % _label(job.params["from"])
        job.message = text
        job.result = {"step": self.step, "rollback": self.rollback,
                      "abortable": not self.rollback and not self.aborting}

    # ------------------------------------------------------------ the end

    def _closed(self, retval: int | None) -> None:
        self.timer.stop()
        self._read(final=True)
        _remove(self.output)
        _remove(self.flag)
        if self.job.state != "running":
            return
        if self.aborting:
            self._go_back()
            return
        self._end(finished=True, retval=retval)

    def _waited(self) -> None:
        """The script still runs after WAIT_MS: stop waiting, without killing anything. Enigma2's
        kill() hits the whole process group, softcam included; dropping the container kills too,
        so it is kept."""
        self.timer.stop()
        try:
            self.container.appClosed.remove(self._closed)
        except ValueError:
            pass
        _abandoned.append(self.container)
        del _abandoned[:-5]
        self._read(final=True)
        _remove(self.flag)
        log("softcam: start script of %s still running after %d s, left running" % (self.name, WAIT_MS // 1000))
        if self.aborting:
            self._go_back()
            return
        self._end(finished=False, retval=None)

    def _end(self, finished: bool, retval: int | None) -> None:
        global _active
        _active = None
        job, now = self.job, current()
        job.result = {"step": self.step, "rollback": self.rollback, "abortable": False}
        job.progress = 100.0
        still = "" if finished else " (its start script keeps running: the softcam runs inside it)"
        if self.rollback:
            if now == self.name and not retval:
                job.end("cancelled", "Aborted: back to %s%s" % (_label(self.name), still))
            else:
                job.end("error", "Aborted, but going back to %s failed: the softcam is now %s" % (_label(self.name), _label(now)))
        elif now != self.name:
            job.end("error", "The softcam could not be changed: still %s" % _label(now)
                    + ("" if finished else " (the stop script of %s did not end)" % _label(now)))
        elif retval:
            job.end("error", "%s did not start (its start script ended with %s)" % (self.name, retval))
        else:
            job.end("done", "Softcam: %s%s" % (_label(self.name), still))

    def _go_back(self) -> None:
        global _active
        self.job.add("Going back to %s" % _label(self.job.params["from"]))
        _active = _Switch(self.job, self.job.params["from"], rollback=True)
        _active.start()

    def abort(self) -> bool:
        if self.rollback or self.aborting or self.flag is None:
            return False
        self.aborting = True
        with open(self.flag, "w"):
            pass
        self.job.add("Abort asked during the %s step" % self.step)
        self._show()
        return True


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


def abort() -> bool:
    """Abort the running switch: it ends at its next checkpoint (a start under way is let finish),
    then the previous softcam is started again. False if there is nothing to abort."""
    return _active is not None and _active.abort()
