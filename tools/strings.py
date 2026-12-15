#!/usr/bin/env python3
"""Collects the English texts of the web UI into switch_overview/static/languages/en.json.

Run it after changing texts; other languages are files next to en.json with the same keys.
{} in a key stands for a value (a number, a name) that is filled in at run time."""
from __future__ import annotations

import ast
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "switch_overview"
OUT = ROOT / "static" / "languages" / "en.json"
# a string after one of these is a name or a selector, not a text
NOT_TEXT = re.compile(r"(?:\b(?:class|type|id|href|for|list|rel|role|d|name|method|autocomplete|autocapitalize|inputmode|"
                      r"enterkeyhint|viewBox|popover|draggable|target|src|accept|pattern|fill|stroke|transform|points|"
                      r"text-anchor|dateStyle|timeStyle|weekday|hour|minute|day|month|year|credentials|cache)\"?\s*:|"
                      r"(?:\$|querySelector|querySelectorAll|closest|matches|createElement|createElementNS|addEventListener|"
                      r"removeEventListener|getElementById|getItem|setItem|removeItem|getAttribute|removeAttribute|"
                      r"matchMedia|startsWith|endsWith|includes|split|join|replace|test|api|svg|el)\(|"
                      r"\.(?:className|cssText|font|fillStyle|strokeStyle|textAlign|textBaseline)\s*=|[=!]==?)\s*$")
PLURAL = re.compile(r"""\?\s*(["'])(\w{0,3})\1\s*:\s*(["'])(\w{0,3})\3\s*$""")


def literals(source: str):
    """-> (text with {} for ${...}, the code just before it) of every string literal of a script."""
    i, n, found = 0, len(source), []

    def template(i: int, before: str) -> int:
        parts, plain = [""], []
        while i < n and source[i] != "`":
            if source[i] == "\\":
                parts = [p + unescape(source[i:i + 2]) for p in parts]
                i += 2
            elif source.startswith("${", i):
                end = code(i + 2, "}")
                plural = PLURAL.search(source[i + 2:end - 1])
                forms = [plural[2], plural[4]] if plural else ["{}"]
                parts = [p + f for p in parts for f in forms][:8]
                i = end
            else:
                parts = [p + source[i] for p in parts]
                i += 1
        found.extend((p, before) for p in parts + plain)
        return i + 1

    def code(i: int, until: str) -> int:
        depth, last = 0, ""
        while i < n:
            c = source[i]
            if c == until and depth == 0 and until:
                return i + 1
            if source.startswith("//", i):
                i = source.find("\n", i) % (n + 1)
            elif source.startswith("/*", i):
                i = source.find("*/", i) + 2
            elif c in "\"'":
                j, text = i + 1, ""
                while source[j] != c:
                    if source[j] == "\\":
                        text += unescape(source[j:j + 2])
                        j += 2
                    else:
                        text += source[j]
                        j += 1
                found.append((text, source[max(0, i - 40):i]))
                i, last = j + 1, '"'
            elif c == "`":
                i, last = template(i + 1, source[max(0, i - 40):i]), '"'
            elif c == "/" and (last in "(,=:[!&|?{};+-*<>%~^" or last == "" or re.search(r"\breturn\s*$", source[max(0, i - 8):i])):
                j, in_set = i + 1, False
                while source[j] != "/" or in_set:
                    if source[j] == "\\":
                        j += 1
                    elif source[j] == "[":
                        in_set = True
                    elif source[j] == "]":
                        in_set = False
                    j += 1
                i, last = j + 1, '"'
            else:
                depth += c in "{(["
                depth -= c in "})]"
                if not c.isspace():
                    last = c
                i += 1
        return i

    code(0, "")
    return found


def unescape(pair: str) -> str:
    return {"\\n": "\n", "\\t": " "}.get(pair, pair[1])


# code that looks like words: class lists, SVG and PDF commands, font lists, header names
CODE = {"check off", "chip t", "Content-Type", "currentColor", "es are", "fact bad", "hint bad", "hint warn", "hit on",
        "how u", "near chosen", "problem acked", "pulse {}", "row bad", "sside sub", "sv-SE", "swname off", "tables split", "tagchip on",
        "tile disabled", "tile offline{}", "use strict", "userSpaceOnUse", "u{1F512}", "u{1F513}", "viewBox", "wire flow",
        "port {} {} {} {} {} {} {} {}", "#logout, #refresh, #language, .topbar .brand", "site|{}", "switch|{}"}


def is_text(s: str) -> bool:
    s = s.strip()
    if s == "we":                     # a label of its own on the status page
        return True
    if s in CODE or s.startswith(("data:", "M{}", "q {}", "system-ui", "trailer ", "xref ", "{} 0 obj")):
        return False
    words = s.replace("{}", " ")
    if len(re.findall(r"[A-Za-z]", words)) < 2 or s.startswith(("/", "#/", ".", "[", "http", "(", "--", "@", "&", "?", "<<", "%", "!")):
        return False
    if re.search(r"^[a-z0-9_.:\-\[\]=\"#>*{}()/%,]+$", s) or re.search(r"\b(translate|rotate|scale)\(|px\b|^application/|^image/|^text/", s):
        return False
    if re.fullmatch(r"([a-z][a-z0-9\-]*)( [a-z0-9\-{}]+)*", s) and re.search(r"-|\bbtn\b|\bcard\b|\bnum\b|\bmuted\b|\bpad\b|\blight\b", s):
        return False                      # a list of CSS classes
    return not re.search(r"^[MmLlHhVvCcZz][0-9 .\-]|^\d+ \d+|=\"|;$|^\w+\(|\{\}px|^\{\}[ ,x]\{\}$", s)


class Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.found += [v for k, v in attrs if k in ("title", "placeholder", "aria-label") and v]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.skip:
            self.found.append(data)


def server_messages():
    """The messages of HTTPException(...) calls: shown by the UI as they are."""
    for path in sorted(ROOT.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "HTTPException" and len(node.args) > 1:
                arg = node.args[1]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    yield arg.value
                elif isinstance(arg, ast.JoinedStr):
                    yield "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in arg.values)


def shown(node) -> list[str]:
    """Every form a text expression can take; {} stands for a value."""
    if isinstance(node, ast.Constant):
        return [str(node.value)]
    if isinstance(node, ast.JoinedStr):
        forms = [""]
        for part in node.values:
            value = getattr(part, "value", None)
            choices = shown(part) if isinstance(part, ast.Constant) else \
                [c for side in (value.body, value.orelse) for c in shown(side)] if isinstance(value, ast.IfExp) else ["{}"]
            forms = [f + c for f in forms for c in choices][:8]
        return forms
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in shown(node.left) for b in shown(node.right)][:8]
    if isinstance(node, ast.IfExp):
        return shown(node.body) + shown(node.orelse)
    return ["{}"]


def advice_texts():
    """Titles, texts and notes of the spanning tree and IGMP advice, and the server warnings. Line by line: the
    page shows (and translates) each line by itself."""
    for name in ("stpadvice.py", "igmp.py", "status.py"):
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
            found = []
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "NOTE":
                found = shown(node.value)
            elif isinstance(node, ast.Call) and name != "status.py" and getattr(node.func, "id", "") == "add" and len(node.args) > 2:
                found = shown(node.args[1]) + shown(node.args[2])
            elif isinstance(node, ast.Call) and name == "status.py" and getattr(node.func, "attr", "") == "append" \
                    and node.args and isinstance(node.args[0], ast.Tuple) and len(node.args[0].elts) == 2:
                found = shown(node.args[0].elts[1])
            elif isinstance(node, ast.Return) and name == "status.py" and isinstance(node.value, ast.List):
                found = [t for e in node.value.elts if isinstance(e, ast.Tuple) and len(e.elts) == 2 for t in shown(e.elts[1])]
            for text in found:
                yield from (line for line in text.split("\n") if re.search(r"[A-Za-z]{2}", line.replace("{}", "")))


def collect() -> list[str]:
    texts: set[str] = set()
    for path in sorted((ROOT / "static").glob("*.js")):
        if path.name == "i18n.js":
            continue
        texts.update(t for t, before in literals(path.read_text(encoding="utf-8")) if not NOT_TEXT.search(before) and is_text(t))
    for path in sorted((ROOT / "static").glob("*.html")):
        page = Page()
        page.feed(path.read_text(encoding="utf-8"))
        texts.update(t for t in page.found if is_text(t))
    texts.update(t for t in server_messages() if is_text(t))
    texts.update(advice_texts())
    return sorted({" ".join(t.split()) for t in texts}, key=lambda t: (t.casefold(), t))


if __name__ == "__main__":
    keys = collect()
    if "--print" in sys.argv:
        print("\n".join(keys))
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({k: k for k in keys}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(keys)} texts", file=sys.stderr)
