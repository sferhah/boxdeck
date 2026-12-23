"""Builds the package people install on their receiver: python tools/make_ipk.py  -> dist/*.ipk

An .ipk is an "ar" archive of three files: debian-binary, control.tar.gz (what opkg needs to know)
and data.tar.gz (the files, with their full paths). Built here with Python only, so it works on
Windows too; the same sources give the same bytes. The version is VERSION in plugin/BoxDeck/core.py."""
import gzip
import io
import os
import re
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "plugin", "BoxDeck")
TARGET = "usr/lib/enigma2/python/Plugins/Extensions/BoxDeck"
PACKAGE = "enigma2-plugin-extensions-boxdeck"
MTIME = 1798000000  # fixed: the same sources give the same package

# Needed: what every part uses. Recommended: HTTPS and its certificates, and the Remote's TV picture;
# opkg installs them if the image's feed has them, and BoxDeck works without.
CONTROL = """Package: %(package)s
Version: %(version)s
Description: BoxDeck: a web page to set up and use the receiver (dishes, channels, IPTV, softcam, plugins, watching, remote)
Section: extra
Priority: optional
Maintainer: sferhah <https://github.com/sferhah/boxdeck>
Homepage: https://github.com/sferhah/boxdeck
License: MIT
Architecture: all
Depends: enigma2, python3-core, python3-twisted-web
Recommends: python3-cryptography, python3-pyopenssl, openssl-bin, aio-grab
"""

# Python recompiles a file when its date or size changes. The dates here are fixed, so after an update
# the compiled files of the version before could still be used: they are removed.
POSTINST = """#!/bin/sh
[ -n "$D" ] && exit 0
rm -rf /%s/*.pyc /%s/__pycache__
ip=$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \\([0-9.]*\\).*/\\1/p')
echo "BoxDeck is installed. Restart the TV interface, then open http://${ip:-<the receiver's address>}:8099/"
exit 0
""" % (TARGET, TARGET)

# The settings in /etc/enigma2/boxdeck-* stay: installing again finds them.
POSTRM = """#!/bin/sh
[ -n "$D" ] && exit 0
[ "$1" = remove ] && rm -rf /%s
exit 0
""" % TARGET


def version() -> str:
    with open(os.path.join(SOURCE, "core.py"), encoding="utf-8") as f:
        found = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M)
    if not found:
        raise SystemExit("No VERSION in core.py")
    return found.group(1)


def sources() -> dict[str, bytes]:
    """Every file of the plugin by its path in it, with the licence; text with LF line ends."""
    out = {}
    for folder, dirs, files in os.walk(SOURCE):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, SOURCE).replace(os.sep, "/")] = f.read()
    with open(os.path.join(ROOT, "LICENSE"), "rb") as f:
        out["LICENSE"] = f.read()
    return {k: v if b"\0" in v else v.replace(b"\r\n", b"\n") for k, v in out.items()}


def tar_gz(files: dict[str, tuple[bytes, int]]) -> bytes:
    """A .tar.gz of {path: (content, mode)}, everything root's, with the folders on the way."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        folders: set[str] = set()
        for path in sorted(files):
            parts = path.split("/")[:-1]
            for i in range(len(parts) + 1):
                folder = "./" + "/".join(parts[:i])
                if folder not in folders:
                    folders.add(folder)
                    info = tarfile.TarInfo(folder)
                    info.type, info.mode, info.mtime, info.uname, info.gname = tarfile.DIRTYPE, 0o755, MTIME, "root", "root"
                    tar.addfile(info)
            content, mode = files[path]
            info = tarfile.TarInfo("./" + path)
            info.size, info.mode, info.mtime, info.uname, info.gname = len(content), mode, MTIME, "root", "root"
            tar.addfile(info, io.BytesIO(content))
    return gzip.compress(raw.getvalue(), 9, mtime=MTIME)


def ar(members: list[tuple[str, bytes]]) -> bytes:
    out = b"!<arch>\n"
    for name, data in members:
        out += ("%-16s%-12d%-6d%-6d%-8o%-10d`\n" % (name, MTIME, 0, 0, 0o100644, len(data))).encode("ascii")
        out += data + (b"\n" if len(data) % 2 else b"")
    return out


def build() -> tuple[str, bytes]:
    """(file name, content) of the package."""
    v = version()
    control = {"control": ((CONTROL % {"package": PACKAGE, "version": v}).encode(), 0o644),
               "postinst": (POSTINST.encode(), 0o755), "postrm": (POSTRM.encode(), 0o755)}
    data = {"%s/%s" % (TARGET, path): (content, 0o644) for path, content in sources().items()}
    return "%s_%s_all.ipk" % (PACKAGE, v), ar([("debian-binary", b"2.0\n"), ("control.tar.gz", tar_gz(control)),
                                              ("data.tar.gz", tar_gz(data))])


if __name__ == "__main__":
    name, content = build()
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    with open(os.path.join(dist, name), "wb") as f:
        f.write(content)
    print(os.path.join(dist, name), "%d KB" % (len(content) // 1024))
