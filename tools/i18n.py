"""The texts to translate: finds them in the pages and the Python files, and compares them with the
languages in plugin/BoxDeck/lang/.

  python tools/i18n.py              what is missing or no longer used, per language
  python tools/i18n.py --new kab    writes (or completes) lang/kab.json, with "" for each text to fill in
  python tools/i18n.py --export texts.csv kab    every language side by side, for Excel (kab: a new one to add)
  python tools/i18n.py --import texts.csv        brings the sheet back into lang/; nothing is written if it has a mistake
  python tools/i18n.py --app ...    any of these for the app's own texts, in app/lang/ (the tr('...') of app/lib)

"name" is what the pages' menu shows ("Français"): the language is offered once it is filled in.

The English text is the key: a text without a translation shows in English. {0}, {1}... stand for the
values. "page" has the pages' own texts, "box" what the receiver answers (errors, a job's progress),
which the page recognises by its wording, and the TV screen's."""
from __future__ import annotations
import ast
import csv
import glob
import io
import json
import os
import re
import sys
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "plugin", "BoxDeck")
LANG_DIR = os.path.join(PLUGIN, "lang")
APP = os.path.join(ROOT, "app")
PARTS: tuple[str, ...] = ("page", "box")  # of a language's file; the app's has only "texts"
PAGES = ("index.html", "watch.html", "remote.html", "login.html")
ATTRS = ("placeholder", "title", "aria-label", "alt")
RAW = ("script", "style", "code", "pre", "title")  # their content isn't walked (titles are set by the scripts)

# Names, and what stays as it is in every language
SAME = {"BoxDeck", "OK", "EPG", "TV", "M3U", "SNR", "HTTPS", "HTTP", "ssh-ed25519 AAAA… name", "https://…/image.zip", "myhome.example.org"}

# Words the Python files hand over on their own, in or as a message
BOX_WORDS = ["detect", "scan", "softcam", "plugins", "images", "running", "done", "error", "cancelled", "upgrade {0}", "downgrade {0}",
             "replace {0}", "reinstall {0}", "remove {0}", "Softcam: {0}{1}", "kernel", "stop", "link", "start", "None"]

# Python texts nobody reads on the page: for developers (a wrong API call), IPTV apps, commands, the log
NOT_TEXTS = re.compile("|".join((
    r"BoxDeck ACME client$", r"BoxDeck check$", r"Not a private key with", r"(check|zap|outside) must be one of", r"no root line in", r"Wrong user$",
    r"tuner busy$", r"frontend in use$", r"FROM BOUQUET", r"No job$", r"qualities must be", r"Unknown quality", r"Bad (stream|M3U)", r"Extensions$",
    r"(Installing|Upgrading|Downgrading|Reinstalling|Removing|Downloading|Updated)\s?$", r"--noaction", r"PYTHONPATH", r"Give (\{|ref=)", r"Give the (plugins to|profile as)",
    r"\(?echo ", r"for p in", r"rm -rf", r"opkg remove", r"(Package|Version|Description|Status|Depends|Active)$", r"dreambox advanced", r"remote control$",
    r"Unknown (key|action|plugin|softcam)", r"BEGIN SSH2", r"PRIVATE KEY", r"Use /live", r"No such (endpoint|logo|icon|stream|language)", r"Give files",
    r"Failed, see", r"in use$", r"Body (must|is)", r"Send JSON", r"\{0\} has no", r"demux source", r"locked on", r"bouquets must be", r"Refused$",
    r"BoxDeck was removing or", r"worker exited", r"Ports must be among", r"No tuner selected", r"Not a satellite tuner",
    r"Log in first$", r"cut short$", r"another kind inside$", r"(not an|damaged) ar archive$", r"no package name$", r"This system has no trusted", r"exit \{0\}$", r"--force-reinstall",
    r"(Authorization|Cookie)$", r"(Mozilla/5\.0|ImageDescription:|Model:|STB API|Bearer) ?", r"#(NAME|SERVICE|DESCRIPTION) ", r"(Origin|Referer)$",
    r"kind must be", r"Unknown entry", r"Give a name$", r"The lists (sent aren't those|of an IPTV source can't be)")))


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- JavaScript

class Literal:
    """A string of a script: its place, its quote, its text with {0}, {1}... for the ${} parts."""

    def __init__(self, start: int, end: int, quote: str, text: str, tagged: bool) -> None:
        self.start, self.end, self.quote, self.text, self.tagged = start, end, quote, text, tagged


def _unescape(s: str) -> str:
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda m: chr(int(m.group(1)[1:], 16)) if len(m.group(1)) > 1
                  else {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s, flags=re.S)


def literals(src: str, i: int = 0, until: str = "") -> tuple[list[Literal], int]:
    """Every string of a script, those inside ${} too. until: "}" to stop at the end of a ${}."""
    out: list[Literal] = []
    depth = 0
    while i < len(src):
        c = src[i]
        if src.startswith("//", i):
            i = src.find("\n", i) if "\n" in src[i:] else len(src)
        elif src.startswith("/*", i):
            i = src.index("*/", i) + 2
        elif c == "/" and re.search(r"[(,=:!&|?{};\[]\s*$", src[max(0, i - 3):i]):  # a regular expression
            m = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[])+/\w*").match(src, i)
            i = m.end() if m else i + 1
        elif c in "'\"":
            m = re.compile(r"%s((?:\\.|[^\\%s])*)%s" % (c, c, c), re.S).match(src, i)
            assert m, src[i:i + 60]
            out.append(Literal(i, m.end(), c, _unescape(m.group(1)), False))
            i = m.end()
        elif c == "`":
            start, text, n = i, "", 0
            tagged = src[i - 1:i] == "T" and not re.match(r"\w", src[i - 2:i - 1] or " ")
            i += 1
            while src[i] != "`":
                if src.startswith("${", i):
                    inner, i = literals(src, i + 2, "}")
                    out += inner
                    text += "{%d}" % n
                    n += 1
                else:
                    step = 2 if src[i] == "\\" else 1
                    text += _unescape(src[i:i + step])
                    i += step
            i += 1
            out.append(Literal(start, i, "`", text, tagged))
        else:
            if c == "{":
                depth += 1
            elif c == "}":
                if until and depth == 0:
                    return out, i + 1
                depth -= 1
            i += 1
    return out, i


# ---------------------------------------------------------------- HTML

class _Page(HTMLParser):
    """The texts of a page as i18n.js's translatePage() walks them: a data-t element's whole content is one
    text (with its tags), else each piece of text and the attributes people read."""

    def __init__(self, src: str) -> None:
        HTMLParser.__init__(self, convert_charrefs=True)
        self.src, self.texts = src, set[str]()
        self.scripts: list[str] = []
        self._open: list[tuple[str, bool, int]] = []  # tag, data-t, where its content starts
        self._lines = [0]
        for line in src.split("\n"):
            self._lines.append(self._lines[-1] + len(line) + 1)
        self.feed(src)

    def _at(self) -> int:
        line, col = self.getpos()
        return self._lines[line - 1] + col

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        d = dict(attrs)
        if not any(o[1] for o in self._open):
            for a in ATTRS:
                self._add(d.get(a) or "")
        if tag not in ("meta", "link", "input", "br", "hr", "img", "path", "rect", "circle"):
            self._open.append((tag, "data-t" in d, self._at() + len(self.get_starttag_text() or "")))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        pass

    def handle_endtag(self, tag: str) -> None:
        while self._open:
            name, whole, start = self._open.pop()
            if whole:
                self._add(self.src[start:self._at()])
            if name == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._open and self._open[-1][0] == "script":
            self.scripts.append(data)
        elif not any(o[1] or o[0] in RAW for o in self._open):
            self._add(data)

    def _add(self, text: str) -> None:
        text = clean(text)
        if re.search(r"[A-Za-z]{2}", text) and text not in SAME:
            self.texts.add(text)


def page_texts() -> set[str]:
    out: set[str] = set()
    for name in PAGES:
        with open(os.path.join(PLUGIN, "web", name), encoding="utf-8") as f:
            page = _Page(f.read())
        out |= page.texts
        for script in page.scripts:
            out |= {clean(x.text) for x in literals(script)[0] if x.tagged}
    return out


# ---------------------------------------------------------------- Python

def key_of(fmt: str) -> str:
    """A %-format as a key: "%s is busy" -> "{0} is busy"."""
    n = iter(range(99))
    return clean(re.sub(r"%(?:[-0-9.]*[sdrf]|%)", lambda m: "%" if m.group() == "%%" else "{%d}" % next(n), fmt))


def _strings(tree: ast.Module) -> Iterator[str]:
    skip: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Module)) and n.body and isinstance(n.body[0], ast.Expr):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.Call) and ast.unparse(n.func) in ("log", "watchlog.step"):
            skip |= {id(x) for x in ast.walk(n)}
        for a in (getattr(n, "annotation", None), getattr(n, "returns", None)):
            if a is not None:
                skip |= {id(x) for x in ast.walk(a)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip:
            yield n.value


def box_texts() -> set[str]:
    out = set(BOX_WORDS)
    for path in glob.glob(os.path.join(PLUGIN, "*.py")):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        if os.path.basename(path) == "plugin.py":  # the TV screen: what goes through _()
            out |= {key_of(n.args[0].value) for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "_" and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)}
        elif os.path.basename(path) not in ("qr.py", "i18n.py", "watchlog.py"):  # watchlog: the debug panel, in English
            for s in _strings(tree):
                key = key_of(s)
                if (re.search(r"[A-Za-z]{2,} +[A-Za-z{(]|[A-Z][a-z]+ |\} [a-z]{2}|^[A-Z][a-z]{3,}$|^[;,:] ", key) and not NOT_TEXTS.match(key)
                        and not re.search(r"^[<\[/]|^\(\?|\\d|Content-|^#!|^\{\}$", key)):
                    out.add(key)
    return out


# ---------------------------------------------------------------- the languages

def app_texts() -> set[str]:
    out: set[str] = set()
    for path in glob.glob(os.path.join(APP, "lib", "**", "*.dart"), recursive=True):
        with open(path, encoding="utf-8") as f:
            out |= {_unescape(x) for x in re.findall(r"\btr\(\s*'((?:\\.|[^'\\])*)'", f.read())}
    return out


def for_app() -> None:
    global LANG_DIR, PARTS
    LANG_DIR, PARTS = os.path.join(APP, "lang"), ("texts",)


def expected() -> dict[str, set[str]]:
    if PARTS == ("texts",):
        return {"texts": app_texts()}
    return {"page": page_texts(), "box": box_texts()}


def load(lang: str) -> dict[str, Any]:
    path = os.path.join(LANG_DIR, lang + ".json")
    if not os.path.exists(path):
        return {"name": "", **{part: {} for part in PARTS}}
    with open(path, encoding="utf-8-sig") as f:
        data: dict[str, Any] = json.load(f)
    return data


def save(lang: str, data: dict[str, Any]) -> None:
    os.makedirs(LANG_DIR, exist_ok=True)
    with open(os.path.join(LANG_DIR, lang + ".json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"name": data.get("name", ""), **{part: dict(sorted(data[part].items())) for part in PARTS}}, f, ensure_ascii=False, indent=1)
        f.write("\n")


_VALUES = re.compile(r"\{\d+\}|</?(?:a|b|code|span)(?: [^>]*)?>")


def problems(lang: str) -> list[str]:
    """What is wrong in a language's file: texts missing, no longer used, or with other values than the English."""
    data, out = load(lang), []
    for part, keys in expected().items():
        have = data.get(part, {})
        out += ["%s missing: %s" % (part, k) for k in sorted(keys) if not have.get(k)]
        out += ["%s not used: %s" % (part, k) for k in sorted(set(have) - keys)]
        for k in sorted(keys & set(have)):
            if have[k] and set(_VALUES.findall(k)) != set(_VALUES.findall(have[k])):
                out.append("%s: not the same values or tags: %s" % (part, k))
    return out


# ---------------------------------------------------------------- the sheet

def languages() -> list[str]:
    return sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(LANG_DIR, "*.json")))


def separator() -> str:
    """What Excel separates columns with on this computer: a semicolon in French Windows, say."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as k:
            return ";" if winreg.QueryValueEx(k, "sList")[0] == ";" else ","
    except (ImportError, OSError):
        return ","


def export_csv(path: str, new: list[str]) -> int:
    """One row per text: part, English, then a column per language."""
    langs = languages() + [x for x in new if x not in languages()]
    bad = [x for x in langs if not re.fullmatch(r"[a-z]{2,3}", x) or x == "en"]
    if bad:
        raise ValueError("Not a language code (two or three small letters): %s" % ", ".join(bad))
    data = {lang: load(lang) for lang in langs}
    with open(path, "w", encoding="utf-8-sig", newline="") as f:  # the mark at the start tells Excel it is UTF-8
        w = csv.writer(f, delimiter=separator())
        w.writerow(["part", "en"] + langs)
        w.writerow(["name", "English"] + [data[x].get("name", "") for x in langs])
        for part, keys in expected().items():
            w.writerows([part, k] + [data[x][part].get(k, "") for x in langs] for k in sorted(keys))
    return len(langs)


def import_csv(path: str) -> list[str]:
    """Brings a sheet back into lang/, and says what changed. A language or a row that isn't in the sheet stays as it is;
    an empty cell empties the text. ValueError, and nothing written, if anything in it is wrong."""
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError('The file isn\'t UTF-8, so its accents are lost: in Excel, save it as "CSV UTF-8"') from None
    first = text.split("\n", 1)[0]
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t", key=first.count)))
    head = [h.strip().lower() for h in rows[0]] if rows else []
    langs = head[2:]
    while langs and not langs[-1]:
        langs.pop()
    if head[:2] != ["part", "en"] or not langs:
        raise ValueError("The first row must be: part, en, then the languages")
    wrong = ["Not a language code: %r" % x for x in langs if not re.fullmatch(r"[a-z]{2,3}", x) or x == "en"]
    wrong += ["Column %s is there twice" % x for x in sorted(set(langs)) if langs.count(x) > 1]
    want, seen = expected(), set[tuple[str, str]]()
    data, notes = {lang: load(lang) for lang in langs}, []
    count = {lang: {"added": 0, "changed": 0, "emptied": 0} for lang in langs}
    for n, row in enumerate(rows[1:], 2):
        if not any(c.strip() for c in row):
            continue
        part, key = (row + ["", ""])[0].strip().lower(), clean((row + ["", ""])[1])
        if part != "name" and key not in want.get(part, ()):
            notes.append("row %d left out, BoxDeck has no such text (any more): %s" % (n, key or part))
            continue
        if (part, key) in seen:
            wrong.append("Row %d: this text is there twice: %s" % (n, key))
        seen.add((part, key))
        for lang, cell in zip(langs, row[2:] + [""] * len(langs)):
            value = cell.strip(" \t\r\n")  # not the French no-break spaces
            if value and part != "name":
                if set(_VALUES.findall(key)) != set(_VALUES.findall(value)):
                    wrong.append("Row %d, %s: not the same values or tags as the English: %s" % (n, lang, value))
                elif value == key and " " in key and value != data[lang][part].get(key):
                    notes.append("row %d, %s: the same as the English, is that right? %s" % (n, lang, value))
            group, name = (data[lang], "name") if part == "name" else (data[lang][part], key)
            old = group.get(name, "")
            if old != value:
                count[lang]["added" if not old else "changed" if value else "emptied"] += 1
                group[name] = value
    if wrong:
        raise ValueError("\n".join(wrong))
    out = []
    for lang in langs:
        c = count[lang]
        if any(c.values()):
            for part, keys in want.items():
                for k in keys:
                    data[lang][part].setdefault(k, "")
            save(lang, data[lang])
        out.append("%s: %d added, %d changed, %d emptied; %d still to translate" % (
            lang, c["added"], c["changed"], c["emptied"], sum(not data[lang][part].get(k) for part, keys in want.items() for k in keys)))
    return out + notes


def main() -> int:
    if "--app" in sys.argv:
        sys.argv.remove("--app")
        for_app()
    if sys.argv[1:2] in (["--export"], ["--import"]) and len(sys.argv) > 2:
        try:
            if sys.argv[1] == "--export":
                print("%s: %d languages" % (sys.argv[2], export_csv(sys.argv[2], sys.argv[3:])))
            else:
                print("\n".join(import_csv(sys.argv[2])))
        except PermissionError:
            print("Can't open %s: is it still open in Excel?" % sys.argv[2])
            return 1
        except (ValueError, OSError, csv.Error) as e:
            print("Nothing done.\n%s" % e)
            return 1
        return 0
    if sys.argv[1:2] == ["--new"]:
        have, want = load(sys.argv[2]), expected()
        save(sys.argv[2], {"name": have.get("name", ""), **{part: {k: have[part].get(k, "") for k in keys} for part, keys in want.items()}})
        return 0
    sizes = {part: len(keys) for part, keys in expected().items()}
    print("texts:", sizes)
    bad = 0
    for path in sorted(glob.glob(os.path.join(LANG_DIR, "*.json"))):
        lang = os.path.basename(path)[:-5]
        if not load(lang).get("name"):
            print("%s: not in the menu until its \"name\" is filled in" % lang)
        found = problems(lang)
        bad += len(found)
        print("%s: %s" % (lang, "complete" if not found else "%d to look at" % len(found)))
        for line in found:
            print("  " + line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
