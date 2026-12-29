"""The TV screen's language: the receiver's own (Enigma2's setting), with the same texts as the web
pages (lang/*.json, see tools/i18n.py). The pages translate themselves (web/i18n.js)."""
from __future__ import annotations
import json
import os
import re
from typing import Any

from .core import PLUGIN_DIR, log

LANG_DIR = os.path.join(PLUGIN_DIR, "lang")
AFTER = {"cs": "de"}  # in the menu, right after that one (the user's choice): by its letters alone, Č would come after Z
_texts: dict[str, dict[str, str]] = {}  # per language, once read


def language() -> str:
    """The receiver's language, as "fr"."""
    try:
        from Components.Language import language as setting
        return re.split("[_-]", str(setting.getLanguage() or "en"))[0].lower()
    except Exception:
        return "en"


def read(lang: str) -> dict[str, Any]:
    """A language's file: {"name": "Français", "page": {...}, "box": {...}}; {} if it can't be read."""
    try:
        with open(os.path.join(LANG_DIR, lang + ".json"), encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, dict) and all(isinstance(data.get(part), dict) for part in ("page", "box")):
            return data
        log("language %s not read: no page and box texts" % lang)
    except (OSError, ValueError) as e:
        log("language %s not read: %s" % (lang, e))
    return {}


def codes() -> list[str]:
    return sorted(f[:-5] for f in os.listdir(LANG_DIR) if f.endswith(".json")) if os.path.isdir(LANG_DIR) else []


def names() -> dict[str, str]:
    """The languages the pages' menu offers, by their own name. A file without a name isn't finished: left out."""
    found = {lang: str(read(lang).get("name") or "").strip() for lang in codes()}
    return dict(sorted(((k, v) for k, v in found.items() if v),
                       key=lambda x: ((found.get(AFTER.get(x[0], "")) or x[1]).casefold(), x[0] in AFTER)))


def texts(lang: str) -> dict[str, str]:
    if lang not in _texts:
        _texts[lang] = read(lang).get("box", {}) if lang in codes() else {}
    return _texts[lang]


def _(text: str) -> str:
    """A text of the TV screen, or of the box, in the receiver's language. With %s in it: use
    _("Tuner %s") % x."""
    known = texts(language())
    n = iter(range(99))
    key = re.sub(r"\s+", " ", re.sub(r"%[sd]", lambda m: "{%d}" % next(n), text)).strip()
    found = known.get(key)
    if not found:
        return text
    kinds = re.findall(r"%[sd]", text)
    if [int(x) for x in re.findall(r"\{(\d+)\}", found)] != list(range(len(kinds))):
        return text if kinds else found  # the values are in another order: % can't follow
    return re.sub(r"\{(\d+)\}", lambda m: kinds[int(m.group(1))], found.replace("%", "%%") if kinds else found)


def tr(message: str, depth: int = 0, lang: str = "") -> str:
    """A message of the box (a job's progress, an error) in a language (the receiver's if none is given), recognised by its
    wording; as it is if it isn't known. The same as tr() in web/i18n.js."""
    lang = lang or language()
    known = texts(lang)
    body = message.strip()
    if not known or not body or depth > 3:
        return message
    found = known.get(re.sub(r"\s+", " ", body))
    if found:
        return message.replace(body, found)
    for key in sorted((k for k in known if "{0}" in k and known[k]), key=lambda k: -len(re.sub(r"\{\d+\}", "", k))):
        m = re.match("(.*?)".join(re.escape(p) for p in re.split(r"\{\d+\}", key)) + r"\Z", body, re.S | re.I)
        if m:
            values = [tr(v, depth + 1, lang) for v in m.groups()]
            return message.replace(body, re.sub(r"\{(\d+)\}", lambda x: values[int(x.group(1))], known[key]))
    if depth and ", " in body:
        return message.replace(body, ", ".join(tr(v, depth + 1, lang) for v in body.split(", ")))
    return message


def wanted(request: Any) -> list[str]:
    """The languages a request asks for (Accept-Language), the preferred one first, as "fr"."""
    header = request.getHeader(b"accept-language") or b""
    found = []
    for i, part in enumerate((header.decode("latin-1") if isinstance(header, bytes) else str(header)).split(",")[:20]):
        tag, _, weight = part.partition(";")
        try:
            much = float(weight.strip().removeprefix("q=") or 1)
        except ValueError:
            much = 0.0
        if much > 0:
            found.append((-much, i, re.split("[_-]", tag.strip())[0].lower()))
    return [lang for _, _, lang in sorted(found)]


def answer(request: Any, message: str) -> str:
    """An error in the first of the request's languages that has it, for the app (docs/PROTOCOL.md). BoxDeck's own pages
    ask for English: they translate it themselves, into the language chosen there."""
    known = codes()
    for lang in wanted(request):
        if lang == "en":
            break
        found = tr(message, lang=lang) if lang in known else message
        if found != message:
            return found
    return message
