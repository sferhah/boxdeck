"""Makes BoxDeck TV's page in the Microsoft Store: python tools/make_store_listing.py EXPORT.csv

EXPORT.csv comes from Partner Center ("Export listings"). Makes dist/store-listing/, to give back with "Import folder":
the same file, with the texts of packaging/microsoft-store/listing.json, and the screenshots of the real app (built first:
`flutter build windows` in app/). --only-texts keeps the screenshots that are there.

The app watches a server made here (tools/testserver.py) with made-up channels and drawn pictures, never a receiver, and
only its own window is photographed. Windows only; its window opens for some seconds."""
import csv
import ctypes
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

import make_icons
import testserver

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app", "build", "windows", "x64", "runner", "Release", "BoxDeckTv.exe")
TEXTS = os.path.join(ROOT, "packaging", "microsoft-store", "listing.json")
OUT = os.path.join(ROOT, "dist", "store-listing")
PORT, SIZE = 8099, (2560, 1440)
LEFT, ENTER, ESCAPE = 0x25, 0x0D, 0x1B

_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720" style="display:block">'
SCENES = {
    "mountains": """<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#24406e"/><stop offset=".55" stop-color="#e08a5b"/>
<stop offset="1" stop-color="#f6d29a"/></linearGradient></defs><rect width="1280" height="720" fill="url(#s)"/><circle cx="860" cy="372" r="62" fill="#fff0c9"/>
<path d="M0 470 L190 310 L330 430 L520 250 L730 455 L900 350 L1090 450 L1280 330 V720 H0Z" fill="#5b4a6b"/>
<path d="M0 560 L240 440 L470 550 L700 465 L960 565 L1280 455 V720 H0Z" fill="#37334f"/><path d="M0 640 Q320 560 640 625 T1280 600 V720 H0Z" fill="#1d2136"/>""",
    "reef": """<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#4fc3d9"/><stop offset=".5" stop-color="#1679a8"/>
<stop offset="1" stop-color="#0b3a63"/></linearGradient></defs><rect width="1280" height="720" fill="url(#s)"/>
<path d="M300 0 L180 720 H420Z M620 0 L600 720 H820Z M900 0 L1010 720 H1190Z" fill="#fff" opacity=".07"/>
<g fill="#ffb347"><path d="M700 300 q70 -55 140 0 q-70 55 -140 0 l-45 -32 v64z"/><path d="M880 400 q50 -40 100 0 q-50 40 -100 0 l-32 -23 v46z"/></g>
<g fill="#ffe066"><path d="M980 240 q42 -33 84 0 q-42 33 -84 0 l-27 -19 v38z"/><path d="M1080 330 q35 -28 70 0 q-35 28 -70 0 l-23 -16 v32z"/></g>
<path d="M0 640 Q160 540 330 620 T700 600 T1040 610 T1280 560 V720 H0Z" fill="#123a4f"/>
<g stroke-linecap="round" fill="none" stroke-width="22"><path d="M720 640 V520 M720 580 L680 535 M720 570 L765 520" stroke="#e4577a"/>
<path d="M1130 620 V490 M1130 560 L1085 510 M1130 545 L1175 500" stroke="#f2885f"/><path d="M930 640 V560 M930 600 L900 570" stroke="#b06ad1"/></g>""",
    "city": """<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1a1f3d"/><stop offset="1" stop-color="#6b4a86"/></linearGradient>
<pattern id="w" width="26" height="34" patternUnits="userSpaceOnUse"><rect x="7" y="9" width="11" height="15" fill="#ffd98a" opacity=".85"/></pattern></defs>
<rect width="1280" height="720" fill="url(#s)"/><circle cx="1010" cy="150" r="52" fill="#f4efdc"/>
<path id="b" d="M0 720 V430 H120 V340 H230 V480 H330 V250 H450 V420 H560 V300 H690 V470 H790 V220 H900 V390 H1020 V310 H1140 V450 H1280 V720Z" fill="#20254a"/>
<path d="M0 720 V430 H120 V340 H230 V480 H330 V250 H450 V420 H560 V300 H690 V470 H790 V220 H900 V390 H1020 V310 H1140 V450 H1280 V720Z" fill="url(#w)"/>
<rect y="650" width="1280" height="70" fill="#141832"/>""",
}
# list, its channels: name, picture, colour of the logo, what is on and what is next
DEMO = [("home", "Home", [("One HD", "mountains", "#c2453d", "Mountains of the World", "The Evening Show"), ("Two HD", "city", "#2f6fd0", "Streets at Night", "Quiz Time"),
                          ("Planet HD", "reef", "#178a72", "Life in the Reef", "Deserts"), ("City TV", "city", "#7a4fc0", "Markets and Squares", "Local News"),
                          ("Morning News", "city", "#a8323e", "World Report", "The Weather"), ("History One", "mountains", "#8a6a2b", "The Silk Road", "Castles"),
                          ("Kids Club", "reef", "#d9822b", "The Little Robot", "Story Time"), ("Festival TV", "city", "#b03a86", "Concert of the Week", "Backstage"),
                          ("Cooking Plus", "mountains", "#4d8a2e", "Bread at Home", "Soups")]),
        ("nature", "Nature", [("Planet Two", "reef", "#178a72", "The Open Sea", "Rivers"), ("Summit", "mountains", "#38618c", "First on the Ridge", "Glaciers"),
                              ("Wild Coast", "reef", "#2b7f9e", "Seals and Seabirds", "Lighthouses"), ("Garden TV", "mountains", "#4d8a2e", "Spring Planting", "Old Roses")]),
        ("news", "News", [("Channel 24", "city", "#a8323e", "Business Hour", "Headlines"), ("World Now", "city", "#2f6fd0", "Correspondents", "The Weather"),
                          ("Regional", "mountains", "#7a4fc0", "In the Valleys", "Markets")]),
        ("music", "Music", [("Stage", "city", "#b03a86", "Piano Night", "Jazz Club"), ("Classics", "mountains", "#8a6a2b", "Symphony Hall", "Quartets"),
                            ("Dance One", "city", "#c2453d", "Saturday Mix", "Remixes")])]


# ---------------------------------------------------------------- PNG

def read_png(path):
    """(width, height, bytes a pixel, lines)."""
    with open(path, "rb") as f:
        data = f.read()
    at, packed, head = 8, b"", None
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", data[at + 8:at + 8 + size])
        elif kind == b"IDAT":
            packed += data[at + 8:at + 8 + size]
        at += size + 12
    width, height, bits, colours, _, _, interlaced = head
    assert bits == 8 and colours in (2, 6) and not interlaced
    step, raw, lines, before = {2: 3, 6: 4}[colours], zlib.decompress(packed), [], None
    long = width * step
    for y in range(height):
        how, line = raw[y * (long + 1)], bytearray(raw[y * (long + 1) + 1:(y + 1) * (long + 1)])
        up = before or bytearray(long)
        for i in range(long) if how else ():
            a, b, c = (line[i - step], up[i], up[i - step]) if i >= step else (0, up[i], 0)
            if how == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                guess = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else:
                guess = {1: a, 2: b, 3: (a + b) // 2}[how]
            line[i] = (line[i] + guess) & 255
        lines.append(line)
        before = line
    return width, height, step, lines


def write_png(path, width, height, rgb):
    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\0" + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(raw, 6)) + part(b"IEND", b""))


# ---------------------------------------------------------------- the server: testserver's, with better pictures

def blocks(path):
    """A picture as H.264 blocks given as they are (see testserver._drawn)."""
    width, height, step, lines = read_png(path)
    out = []
    for top in range(0, height, 16):
        rows = [[(l[i], l[i + 1], l[i + 2]) for i in range(0, width * step, step)] for l in lines[top:top + 16]]
        for left in range(0, width, 16):
            pixels = [row[left:left + 16] for row in rows]
            y = bytes(round(16 + .1826 * r + .6142 * g + .062 * b) for row in pixels for r, g, b in row)
            few = [row[::2] for row in pixels[::2]]
            cb = bytes(round(128 - .1006 * r - .3386 * g + .4392 * b) for row in few for r, g, b in row)
            cr = bytes(round(128 + .4392 * r - .3989 * g - .0403 * b) for row in few for r, g, b in row)
            out.append(y + cb + cr)
    return b"\x0D\0".join(out) + b"\x80"


def serve(folder):
    ts = testserver
    ts.WIDTH, ts.HEIGHT, ts.AHEAD = 80, 45, 12  # sent faster, it starts sooner
    ts._SETUP = (ts._nal(0x67, bytes([66, 0xC0, 40]) + ts._bytes(ts._ue(0) + ts._ue(4) + ts._ue(2) + ts._ue(1) + "0" + ts._ue(79) + ts._ue(44) + "11001"))
                 + ts._nal(0x68, ts._bytes(ts._ue(0) + ts._ue(0) + "00" + ts._ue(0) * 3 + "000" + ts._ue(0) * 3 + "1001")))
    head = ts._bytes(ts._ue(0) + ts._ue(7) + ts._ue(0) + "0" * 8 + ts._ue(0) + "00" + ts._ue(0) + ts._ue(1) + ts._ue(25))
    drawings = [(_HEAD + drawing + "</svg>", 1280, 720, os.path.join(folder, name + ".png")) for name, drawing in SCENES.items()]
    rows = [row for _, _, rows in DEMO for row in rows]
    for number, (name, _, colour, _, _) in enumerate(rows, 1):
        drawings.append(('<div style="width:128px;height:128px;border-radius:26px;background:%s;display:flex;align-items:center;justify-content:center;'
                         'font:700 60px \'Segoe UI\',sans-serif;color:#fff">%s</div>' % (colour, "".join(w[0] for w in name.split()[:2])), 128, 128,
                         os.path.join(folder, "logo%d.png" % number)))
    with ThreadPoolExecutor(5) as several:
        list(several.map(lambda d: make_icons.render(*d), drawings))
    units = {name: ts._nal(0x65, head + blocks(os.path.join(folder, name + ".png"))) for name in SCENES}
    # The app starts with the last channel, if it knows it: new ones each time, so that it always starts in the same way
    shown, logos, about = {}, {}, {}
    ts.LISTS, number = {}, 0
    for ident, title, rows in DEMO:
        found = []
        for name, scene, _, now, after in rows:
            number += 1
            found.append(ts.Channel(number, "demo%d-%d" % (time.time(), number), name))
            shown[number], about[name] = units[scene], (now, after)
            with open(os.path.join(folder, "logo%d.png" % number), "rb") as f:
                logos[number] = f.read()
        ts.LISTS[ident] = (title, found)
    ts.CHANNELS = {c.ref: c for _, channels in ts.LISTS.values() for c in channels}
    ts._drawn, ts.logo = lambda n, second: shown[n], logos.__getitem__

    def programme(channel, after=0):
        begin = (int(time.time()) // 3600 + after) * 3600
        return {"begin": begin, "duration": 3600, "title": about[channel.name][after]}
    ts.programme = programme
    server = ts.TestServer(("127.0.0.1", PORT), quiet=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------- the app's window

user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
for f, result, given in ((user.FindWindowExW, wintypes.HWND, [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]),
                         (user.GetDC, wintypes.HDC, [wintypes.HWND]), (user.ReleaseDC, ctypes.c_int, [wintypes.HWND, wintypes.HDC]),
                         (user.PrintWindow, wintypes.BOOL, [wintypes.HWND, wintypes.HDC, wintypes.UINT]),
                         (user.PostMessageW, wintypes.BOOL, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
                         (user.SetWindowPos, wintypes.BOOL, [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]),
                         (user.GetClientRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]),
                         (user.GetWindowThreadProcessId, wintypes.DWORD, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]),
                         (gdi.CreateCompatibleDC, wintypes.HDC, [wintypes.HDC]), (gdi.CreateCompatibleBitmap, wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int]),
                         (gdi.SelectObject, wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]), (gdi.DeleteObject, wintypes.BOOL, [wintypes.HGDIOBJ]),
                         (gdi.DeleteDC, wintypes.BOOL, [wintypes.HDC]),
                         (gdi.GetDIBits, ctypes.c_int, [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT])):
    f.restype, f.argtypes = result, given


class Window:
    def __init__(self, pid):
        self.top = self.view = None
        for _ in range(60):
            top = None
            while top := user.FindWindowExW(None, top, "FLUTTER_RUNNER_WIN32_WINDOW", None):
                owner = wintypes.DWORD()
                user.GetWindowThreadProcessId(top, ctypes.byref(owner))
                if owner.value == pid:
                    self.top, self.view = top, user.FindWindowExW(top, None, "FLUTTERVIEW", None)
            if self.view:
                break
            time.sleep(.25)
        assert self.view, "the app's window didn't open"
        time.sleep(3)
        user.SetWindowPos(self.top, None, 0, 0, SIZE[0], SIZE[1], 0x14)  # no change of order, nor of what is active
        time.sleep(1)

    def key(self, code):
        scan = user.MapVirtualKeyW(code, 0) << 16 | (1 << 24 if code == LEFT else 0)
        user.PostMessageW(self.view, 0x100, code, scan | 1)
        user.PostMessageW(self.view, 0x101, code, scan | 0xC0000001)
        time.sleep(.3)

    def type(self, text):
        for c in text:
            self.key(ord(c.upper()))

    def click(self, x, y):
        """In parts of the window's width and height."""
        r = wintypes.RECT()
        user.GetClientRect(self.view, ctypes.byref(r))
        at = int(y * r.bottom) << 16 | int(x * r.right)
        for message, buttons in ((0x200, 0), (0x201, 1), (0x202, 0)):
            user.PostMessageW(self.view, message, buttons, at)
            time.sleep(.1)
        time.sleep(.5)

    def shoot(self, path):
        r = wintypes.RECT()
        user.GetClientRect(self.view, ctypes.byref(r))
        width, height = r.right, r.bottom
        screen = user.GetDC(None)
        memory = gdi.CreateCompatibleDC(screen)
        bitmap = gdi.CreateCompatibleBitmap(screen, width, height)
        before = gdi.SelectObject(memory, bitmap)
        assert user.PrintWindow(self.view, memory, 3), "PrintWindow"  # what it draws itself, wherever it is
        gdi.SelectObject(memory, before)
        info = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0), 1100)
        pixels = ctypes.create_string_buffer(width * height * 4)
        assert gdi.GetDIBits(memory, bitmap, 0, height, pixels, info, 0) == height
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memory)
        user.ReleaseDC(None, screen)
        rgb = bytearray(width * height * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = pixels.raw[2::4], pixels.raw[1::4], pixels.raw[0::4]
        write_png(path, width, height, bytes(rgb))
        print(os.path.relpath(path, ROOT), "%dx%d" % (width, height), os.path.getsize(path) // 1024, "KB", flush=True)


def screenshots():
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)  # else sizes and pictures are half the real ones
    with tempfile.TemporaryDirectory() as folder:
        server = serve(folder)
        app = subprocess.Popen([APP, "--server=127.0.0.1", "--muted"])
        try:
            window = Window(app.pid)
            shots(window)
        finally:
            app.kill()
            app.wait()
            server.shutdown()
            server.server_close()


def shots(window):
    def shoot(n):
        window.shoot(os.path.join(OUT, "screenshot%d.png" % n))
    def play(number, seconds):
        window.type(number)
        window.key(ENTER)
        time.sleep(seconds)
    play("1", 7)
    shoot(1)
    window.key(ESCAPE)
    play("2", 10)  # until its name is gone
    shoot(2)
    play("3", 3)  # what is on shows for 4 seconds
    shoot(4)
    window.key(LEFT)
    time.sleep(1)
    window.click(.21, .068)  # the search
    window.type("tv")
    time.sleep(1)
    shoot(3)

# ---------------------------------------------------------------- the file

LIMITS = {"short": 270, "description": 10000, "features": 200, "search": 40, "captions": 200, "new": 1500}


def fill(export):
    with open(TEXTS, encoding="utf-8") as f:
        texts = json.load(f)
    with open(export, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    pictures = sorted(n for n in os.listdir(OUT) if n.endswith(".png"))
    for language in [n for n in texts if n not in rows[0]]:  # new since the export: a column more, which the Store takes
        for row in rows:
            row.append(language if row is rows[0] else "BoxDeck TV" if row[0] == "Title" else "")
    languages = rows[0][4:]
    assert set(languages) == set(texts), "not the same languages: %s" % (set(languages) ^ set(texts))
    fields = {"Description": "description", "ShortDescription": "short", "Feature": "features", "SearchTerm": "search", "DesktopScreenshotCaption": "captions", "ReleaseNotes": "new"}
    for language, text in texts.items():
        assert len(text["captions"]) == len(pictures), (language, "a caption for each picture")
        assert len(text["search"]) <= 7 and len({w for s in text["search"] for w in s.split()}) <= 21, (language, "too many search words")
        for kind, most in LIMITS.items():
            for one in [text[kind]] if isinstance(text[kind], str) else text[kind]:
                assert 0 < len(one) <= most, (language, kind, len(one), one)
    for row in rows[1:]:
        name, number = re.fullmatch(r"(.*?)(\d*)", row[0]).groups()
        for i, language in enumerate(languages, 4):
            if name == "DesktopScreenshot" and int(number) <= len(pictures):
                row[i] = os.path.basename(OUT) + "/" + pictures[int(number) - 1]
            elif row[0] == "CopyrightTrademarkInformation":
                row[i] = "MIT licence"
            elif name in fields:
                value = texts[language][fields[name]]
                row[i] = value if isinstance(value, str) else value[int(number) - 1] if int(number) <= len(value) else ""
    for old in os.listdir(OUT):
        if old.endswith(".csv"):
            os.remove(os.path.join(OUT, old))  # only one may be there
    with open(os.path.join(OUT, "listing.csv"), "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    print("%d languages, %d pictures: give %s to Import folder" % (len(languages), len(pictures), OUT))


def main():
    given = [a for a in sys.argv[1:] if not a.startswith("--")]
    os.makedirs(OUT, exist_ok=True)
    if "--only-texts" not in sys.argv:
        screenshots()
    if given:
        fill(given[0])


if __name__ == "__main__":
    main()
