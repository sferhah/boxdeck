"""What a plugin package (.ipk) holds: python3 -I ipk.py FILE prints it as one line of JSON.

Run on its own, since a large package takes seconds to go through and the TV interface must not wait.
Nothing is unpacked. An .ipk is an "ar" archive of debian-binary, control.tar.* and data.tar.*."""
from __future__ import annotations
import io
import json
import re
import sys
import tarfile
from typing import Any

MAGIC = b"!<arch>\n"
_FOLDER = re.compile(r"^/usr/lib/enigma2/python/Plugins/((?:Extensions|SystemPlugins)/[^/]+)/.")


def members(data: bytes) -> dict[str, bytes]:
    """{name without what follows ".tar": content} of an ar archive."""
    out: dict[str, bytes] = {}
    at = len(MAGIC)
    if not data.startswith(MAGIC):
        raise ValueError("not an ar archive")
    while at + 60 <= len(data):
        head = data[at:at + 60]
        size = int(head[48:58])
        if head[58:] != b"`\n" or size < 0 or at + 60 + size > len(data):
            raise ValueError("damaged ar archive")
        out[head[:16].decode("ascii").strip().rstrip("/").split(".tar")[0]] = data[at + 60:at + 60 + size]
        at += 60 + size + size % 2
    return out


def _path(name: str) -> str:
    return "/" + re.sub(r"^(\./|/)+", "", name)


def read(path: str) -> dict[str, Any]:
    """{"package", "version", "size" (unpacked), "plugins": their folders, "boot": files the start uses}"""
    with open(path, "rb") as f:
        parts = members(f.read())
    control = None
    with tarfile.open(fileobj=io.BytesIO(parts["control"])) as tar:
        for info in tar:
            if _path(info.name) == "/control":
                found = tar.extractfile(info)
                control = found.read().decode("utf-8", "replace") if found else None
    package = re.search(r"^Package: *([A-Za-z0-9][A-Za-z0-9.+_-]*) *$", control or "", re.M)
    if not package:
        raise ValueError("no package name")
    version = re.search(r"^Version: *(\S+)", control or "", re.M)
    size, folders, boot = 0, set[str](), []
    with tarfile.open(fileobj=io.BytesIO(parts["data"])) as tar:
        for info in tar:
            if info.isdir():
                continue
            name = _path(info.name)
            size += info.size
            plugin = _FOLDER.match(name)
            if plugin:
                folders.add(plugin.group(1))
            if name.startswith("/boot/"):
                boot.append(name)
    return {"package": package.group(1), "version": version.group(1) if version else "", "size": size,
            "plugins": sorted(folders), "boot": boot[:3]}


if __name__ == "__main__":
    try:
        print(json.dumps(read(sys.argv[1])))
    except Exception as e:  # whatever a damaged file causes
        print(json.dumps({"error": "%s: %s" % (type(e).__name__, e)}))
        sys.exit(1)
