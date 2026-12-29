"""Makes BoxDeck TV's texts, icon and banner for Google Play: python tools/make_play_listing.py

In dist/google-play/: icon.png (512x512), banner.png (1024x500) and tv-banner.png (1280x720, for televisions),
which must have no transparency, and a text file for each field and language of packaging/google-play/listing.json, to paste in the Play Console ("Store listings").
The screenshots are taken in the Android emulator: app/README.md says how. Windows only."""
import json
import os
import tempfile

import make_icons
import make_store_listing as store

TEXTS = os.path.join(store.ROOT, "packaging", "google-play", "listing.json")
OUT = os.path.join(store.ROOT, "dist", "google-play")
LIMITS = {"title": 30, "short": 80, "full": 4000}


def banner(path: str, wide: int, high: int) -> None:
    (top, bottom), _ = make_icons.GLYPHS["watch"]
    icon = make_icons.svg("watch", rounded=False).replace("<svg ", '<svg width="250" height="250" ', 1).replace('fill="url(#bg)"', 'fill="none"')
    html = ('<div style="display:flex;align-items:center;justify-content:center;gap:26px;width:%dpx;height:%dpx;'
            'background:radial-gradient(circle at 50%% 40%%,#1b2a48,%s 75%%)">%s<div style="font-family:\'Segoe UI\',sans-serif;color:#fff">'
            '<div style="font-weight:700;font-size:92px;letter-spacing:-2px;line-height:1.1;white-space:nowrap">BoxDeck TV</div>'
            '<div style="font-size:33px;color:#aab6c8;white-space:nowrap">Your own TV server, on your screen</div></div></div>' % (wide, high, bottom, icon))
    with tempfile.TemporaryDirectory() as folder:
        drawn = os.path.join(folder, "banner.png")
        make_icons.render(html, wide, high, drawn)
        width, height, step, lines = store.read_png(drawn)
    store.write_png(path, width, height, b"".join(bytes(v for i in range(0, width * step, step) for v in line[i:i + 3]) for line in lines))


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    make_icons.render(make_icons.svg("watch", rounded=False).replace("<svg ", '<svg width="512" height="512" ', 1), 512, 512, os.path.join(OUT, "icon.png"))
    banner(os.path.join(OUT, "banner.png"), 1024, 500)
    banner(os.path.join(OUT, "tv-banner.png"), 1280, 720)
    with open(TEXTS, encoding="utf-8") as f:
        texts = json.load(f)
    for language, fields in texts.items():
        assert set(fields) == set(LIMITS), (language, "not the fields expected")
        for field, text in fields.items():
            assert 0 < len(text) <= LIMITS[field], (language, field, len(text))
            with open(os.path.join(OUT, "%s-%s.txt" % (language, field)), "w", encoding="utf-8") as f:
                f.write(text)
            print(language, field, "%d of %d characters" % (len(text), LIMITS[field]))
    for name in ("icon.png", "banner.png", "tv-banner.png"):
        print(name, make_icons.png_size(os.path.join(OUT, name)), os.path.getsize(os.path.join(OUT, name)) // 1024, "KB")


if __name__ == "__main__":
    main()
