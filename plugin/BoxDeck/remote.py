"""The remote control page's side on the receiver: key presses through Enigma2's own input
(eActionMap, as the real remote's keys arrive), and a screenshot of the TV with grab."""
from __future__ import annotations
import os
import re
from collections.abc import Callable

from enigma import eActionMap, eConsoleAppContainer

from .core import log

# The name Enigma2 knows most boxes' remote by, if /proc/bus/input/devices doesn't tell (remote_name)
RCU = "dreambox advanced remote control (native)"
INPUT_DEVICES = "/proc/bus/input/devices"
FLAG_MAKE, FLAG_BREAK, FLAG_LONG = 0, 1, 3

# The page's keys and their Linux input key codes (linux/input-event-codes.h)
KEYS: dict[str, int] = {
    "power": 116, "mute": 113,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "menu": 139, "exit": 174, "info": 358, "epg": 365, "help": 138,
    "up": 103, "down": 108, "left": 105, "right": 106, "ok": 352,
    "volup": 115, "voldown": 114, "chup": 402, "chdown": 403, "prev": 412, "next": 407,
    "red": 398, "green": 399, "yellow": 400, "blue": 401,
    "text": 388, "audio": 392, "subtitle": 370, "tv": 377, "radio": 385,
    "rewind": 168, "play": 207, "pause": 119, "stop": 128, "forward": 208,
}


def remote_name() -> str:
    """This box's remote, as its drivers name it: keymap.xml binds the keys per remote, so the presses
    must come from it. Some boxes list two; the "advanced" one is the one in use."""
    try:
        with open(INPUT_DEVICES, encoding="utf-8", errors="replace") as f:
            names = [n for n in re.findall(r'^N: Name="(.*)"', f.read(), re.M) if "remote control" in n]
    except OSError:
        names = []
    return next((n for n in names if "advanced" in n), names[0] if names else RCU)


def press(key: object, long: object = False) -> dict[str, object]:
    """Presses one key of the page's remote; long: held (the key's second function)."""
    if not isinstance(key, str) or key not in KEYS:
        raise ValueError("Unknown key: %r" % (key,))
    code = KEYS[key]
    amap, rcu = eActionMap.getInstance(), remote_name()
    amap.keyPressed(rcu, code, FLAG_MAKE)
    if long:
        amap.keyPressed(rcu, code, FLAG_LONG)
    amap.keyPressed(rcu, code, FLAG_BREAK)
    return {"pressed": key, "long": bool(long)}


# ---------------------------------------------------------------- screenshot

class Screenshot(object):
    """One grab at a time; callers asking while it runs get the same picture."""

    def __init__(self, options: str, path: str, kind: bytes) -> None:
        self.options, self.path, self.kind = options, path, kind
        self.waiting: list[Callable[[bytes | None], None]] = []
        self.container: object = None

    def take(self, done: Callable[[bytes | None], None]) -> None:
        """done(the picture's bytes), or done(None) if grab failed."""
        self.waiting.append(done)
        if self.container is not None:
            return
        try:
            os.remove(self.path)
        except OSError:
            pass
        container = eConsoleAppContainer()
        container.appClosed.append(self._closed)
        self.container = container
        if container.execute("grab -q %s %s" % (self.options, self.path)):  # non-zero: could not start
            self._closed(-1)

    def _closed(self, retval: int) -> None:
        self.container = None
        data: bytes | None = None
        try:
            with open(self.path, "rb") as f:
                data = f.read() or None
        except OSError:
            pass
        if data is None:
            log("remote: grab failed (%s)" % retval)
        waiting, self.waiting = self.waiting, []
        for done in waiting:
            try:
                done(data)
            except Exception as e:  # one browser gone must not stop the others
                log("remote: screenshot not delivered: %s" % e)


# What /screen?part= can ask for. Reading the TV's picture is the slow part (about 1.6 s with the menus, 1.2 s
# without), whatever its size; the menus alone take 0.6 s, so the page asks for them apart, see-through (PNG),
# and lays them over the picture. "sharp" is the menus at their full size, for small texts: 0.9 s. Each has its
# own grab: they can run side by side.
SHOTS: dict[str, Screenshot] = {
    "": Screenshot("-j 70 -r 640", "/tmp/boxdeck-screen.jpg", b"image/jpeg"),
    "video": Screenshot("-v -j 70 -r 640", "/tmp/boxdeck-video.jpg", b"image/jpeg"),
    "menus": Screenshot("-o -p -r 960", "/tmp/boxdeck-menus.png", b"image/png"),
    "sharp": Screenshot("-o -p", "/tmp/boxdeck-sharp.png", b"image/png"),
}
