"""Writes app/lib/ui/privacy_code.dart: the QR code of the app's privacy page, for televisions.

  python tools/make_privacy_code.py

Made with the plugin's own encoder (qr.py), so the app needs no package for a code that never changes.
tests/test_qr.py checks that the file is the code of the address in app/lib/ui/privacy.dart."""
from __future__ import annotations
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugin"))
from BoxDeck import qr  # noqa: E402

UI = os.path.join(ROOT, "app", "lib", "ui")
CODE = os.path.join(UI, "privacy_code.dart")


def page() -> str:
    with open(os.path.join(UI, "privacy.dart"), encoding="utf-8") as f:
        found = re.search(r"const privacyPage = '([^']+)'", f.read())
    assert found, "no privacyPage in privacy.dart"
    return found.group(1)


def source() -> str:
    rows = ["  '%s'," % "".join("#" if dark else "." for dark in row) for row in qr.encode(page())]
    return "\n".join(["// Written by tools/make_privacy_code.py: don't edit it here.", "",
                      "/// The QR code of the privacy page: # is dark.", "const privacyCode = [", *rows, "];", ""])


if __name__ == "__main__":
    with open(CODE, "w", encoding="utf-8", newline="\n") as out:
        out.write(source())
    print("Written:", CODE)
