"""Strip all comments from web page files (HTML / CSS / JS) safely.

JS comment removal uses a real lexer over strings ('..' / ".."), template
literals (including nested ${ ... } expressions) and regular-expression literals,
so URLs like "http://..." and patterns like /[\\/]/ are never mistaken for
comments. Block comments are replaced by a single space to avoid joining tokens;
line comments leave their terminating newline intact so ASI behaviour is unchanged.
Idempotent: running twice yields identical output.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REGEX_KEYWORDS = {
    "return", "typeof", "instanceof", "in", "of", "new", "void", "delete",
    "throw", "case", "do", "else", "yield", "await",
}
REGEX_OPS = {
    "(", "[", "{", ",", ";", ":", "=", "==", "===", "!=", "!==", "!", "?", "&&",
    "||", "+", "-", "*", "%", "&", "|", "^", "~", "<", ">", "=>", "+=", "-=", "*=",
    "/=", "%=", "<<", ">>", ">>>", "&=", "|=", "^=",
}


def _can_start_regex(prev: str | None) -> bool:
    if prev is None:
        return True
    if prev in REGEX_OPS or prev in REGEX_KEYWORDS:
        return True
    return False


def strip_js_comments(src: str) -> str:
    n = len(src)

    def parse_segment(i: int, stop_on_brace: bool) -> tuple[str, int]:
        out: list[str] = []
        depth = 0
        prev: str | None = None
        while i < n:
            c = src[i]
            if c.isspace():
                out.append(c)
                i += 1
                continue
            if c == "/" and i + 1 < n and src[i + 1] == "/":
                j = src.find("\n", i + 2)
                i = n if j == -1 else j  # newline handled by whitespace branch next
                continue
            if c == "/" and i + 1 < n and src[i + 1] == "*":
                j = src.find("*/", i + 2)
                if j == -1:
                    raise ValueError("unterminated block comment")
                out.append(" ")
                # preserve newlines that were inside the comment for readability/ASI safety
                nl_count = src.count("\n", i, j)
                if nl_count:
                    out.append("\n" * min(nl_count, 2))
                i = j + 2
                continue
            if c in ("'", '"'):
                quote = c
                j = i + 1
                while j < n:
                    ch = src[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == quote:
                        j += 1
                        break
                    j += 1
                out.append(src[i:j])
                i = j
                prev = "STR"
                continue
            if c == "`":
                j = i + 1
                tpl_parts: list[str] = ["`"]
                while j < n:
                    ch = src[j]
                    if ch == "\\":
                        tpl_parts.append(src[j:j + 2])
                        j += 2
                        continue
                    if ch == "`":
                        tpl_parts.append("`")
                        j += 1
                        break
                    if ch == "$" and j + 1 < n and src[j + 1] == "{":
                        tpl_parts.append("${")
                        inner, j = parse_segment(j + 2, True)
                        tpl_parts.append(inner)
                        continue
                    tpl_parts.append(ch)
                    j += 1
                out.append("".join(tpl_parts))
                i = j
                prev = "TPL"
                continue
            if c == "{":
                depth += 1
                out.append(c)
                prev = "{"
                i += 1
                continue
            if c == "}":
                if depth == 0 and stop_on_brace:
                    out.append("}")
                    return "".join(out), i + 1
                depth = max(0, depth - 1)
                out.append(c)
                prev = "}"
                i += 1
                continue
            if c == "/":
                if _can_start_regex(prev):
                    j = i + 1
                    in_class = False
                    while j < n:
                        ch = src[j]
                        if ch == "\\":
                            j += 2
                            continue
                        if ch == "\n":
                            break  # not a regex after all; treat as division
                        if ch == "[":
                            in_class = True
                        elif ch == "]":
                            in_class = False
                        elif ch == "/" and not in_class:
                            j += 1
                            while j < n and src[j].isalpha():
                                j += 1
                            break
                        j += 1
                    out.append(src[i:j])
                    i = j
                    prev = "REGEX"
                    continue
                out.append(c)
                prev = "/"
                i += 1
                if i < n and src[i] == "=":
                    out.append("=")
                    i += 1
                continue
            if c.isalpha() or c in "_$":
                j = i + 1
                while j < n and (src[j].isalnum() or src[j] in "_$"):
                    j += 1
                word = src[i:j]
                out.append(word)
                prev = word
                i = j
                continue
            if c.isdigit():
                j = i + 1
                while j < n and (src[j].isalnum() or src[j] in ".xX_"):
                    j += 1
                out.append(src[i:j])
                prev = "NUM"
                i = j
                continue
            two = src[i:i + 2]
            three = src[i:i + 3]
            if three in ("===", "!==", "<<<", ">>>", "**=", "&&=", "||=", "??="):
                out.append(three)
                prev = three
                i += 3
                continue
            if two in ("==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "=>", "<<", ">>", "**"):
                out.append(two)
                prev = two
                i += 2
                continue
            out.append(c)
            prev = c
            i += 1
        return "".join(out), i

    stripped, _ = parse_segment(0, False)
    lines = [ln.rstrip() for ln in stripped.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", out)
    return out


def strip_css_comments(src: str) -> str:
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in ("'", '"'):
            q = c
            j = i + 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == q:
                    j += 1
                    break
                j += 1
            out.append(src[i:j])
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            if j == -1:
                raise ValueError("unterminated CSS comment")
            nl = src.count("\n", i, j)
            if nl:
                out.append("\n" * nl)
            i = j + 2
            continue
        out.append(c)
        i += 1
    s = "".join(out)
    s = "\n".join(ln.rstrip() for ln in s.split("\n"))
    return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", s)


def strip_html_comments(src: str) -> str:
    s = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    s = "\n".join(ln.rstrip() for ln in s.split("\n"))
    return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", s)


def main() -> int:
    ap = argparse.ArgumentParser(description="Strip HTML/CSS/JS comments safely and idempotently.")
    ap.add_argument("static_dir", nargs="?", default=str(Path(__file__).resolve().parent.parent / "app" / "static"),
                    help="Static directory to process in place (default: app/static)")
    args = ap.parse_args()
    root = Path(args.static_dir)
    files = sorted([p for p in root.rglob("*") if p.suffix.lower() in (".html", ".htm", ".css", ".js")])
    for p in files:
        orig = p.read_text(encoding="utf-8")
        ext = p.suffix.lower()
        if ext == ".html":
            clean = strip_html_comments(orig)
        elif ext == ".css":
            clean = strip_css_comments(orig)
        else:
            clean = strip_js_comments(orig)
        p.write_text(clean, encoding="utf-8", newline="\n")
        print(f"{p.relative_to(root)}: {len(orig)} -> {len(clean)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
