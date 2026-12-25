"""Count HTML / CSS / JS comments with the same string/template/regex-aware lexer.

Usage:
  python scripts/count_web_comments.py [static_dir] [--baseline dir]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from strip_web_comments import REGEX_KEYWORDS, REGEX_OPS, _can_start_regex  # noqa: E402


def count_js_comments(src: str) -> tuple[int, int]:
    n = len(src)
    line_cnt = 0
    block_cnt = 0

    def seg(i: int, stop_on_brace: bool) -> tuple[str, int]:
        nonlocal line_cnt, block_cnt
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
                line_cnt += 1
                j = src.find("\n", i + 2)
                i = n if j == -1 else j
                continue
            if c == "/" and i + 1 < n and src[i + 1] == "*":
                block_cnt += 1
                j = src.find("*/", i + 2)
                if j == -1:
                    raise ValueError("unterminated block comment")
                i = j + 2
                out.append(" ")
                prev = "SPACE"
                continue
            if c in ("'", '"'):
                q = c
                j = i + 1
                while j < n:
                    ch = src[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == q:
                        j += 1
                        break
                    j += 1
                out.append(src[i:j])
                i = j
                prev = "STR"
                continue
            if c == "`":
                j = i + 1
                parts: list[str] = ["`"]
                while j < n:
                    ch = src[j]
                    if ch == "\\":
                        parts.append(src[j:j + 2])
                        j += 2
                        continue
                    if ch == "`":
                        parts.append("`")
                        j += 1
                        break
                    if ch == "$" and j + 1 < n and src[j + 1] == "{":
                        inner, j = seg(j + 2, True)
                        parts.append("${")
                        parts.append(inner)
                        continue
                    parts.append(ch)
                    j += 1
                out.append("".join(parts))
                i = j
                prev = "TPL"
                continue
            if c == "{":
                depth += 1
                prev = "{"
                out.append(c)
                i += 1
                continue
            if c == "}":
                if depth == 0 and stop_on_brace:
                    out.append("}")
                    return "".join(out), i + 1
                depth = max(0, depth - 1)
                prev = "}"
                out.append(c)
                i += 1
                continue
            if c == "/" and _can_start_regex(prev):
                j = i + 1
                in_cls = False
                closed = False
                while j < n:
                    ch = src[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "[":
                        in_cls = True
                    elif ch == "]":
                        in_cls = False
                    elif ch == "/" and not in_cls:
                        j += 1
                        while j < n and src[j].isalpha():
                            j += 1
                        closed = True
                        break
                    elif ch == "\n":
                        break
                    j += 1
                if closed:
                    out.append(src[i:j])
                    i = j
                    prev = "RE"
                    continue
            m = re.match(r"[A-Za-z_$][A-Za-z0-9_$]*", src[i:])
            if m:
                tok = m.group(0)
                out.append(tok)
                i += len(tok)
                prev = tok if tok in REGEX_KEYWORDS else "ID"
                continue
            m = re.match(
                r"===|!==|>>>|<<=|>>=|==|!=|=>|&&|\|\||\+\+|--|\+=|-=|\*=|/=|<<|>>|<=|>=|[+\-*/%&|^~<>!?:=.,;()\[\]{}]",
                src[i:],
            )
            tok = m.group(0) if m else c
            out.append(tok)
            i += len(tok)
            prev = tok
        if stop_on_brace:
            raise ValueError("unterminated ${ template expression")
        return "".join(out), i

    seg(0, False)
    return line_cnt, block_cnt


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("static_dir", nargs="?", default="app/static")
    ap.add_argument("--baseline", default=None, help="Directory with pre-strip files for before/after counts")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    root = Path(args.static_dir)
    bak = Path(args.baseline) if args.baseline else None
    rows = []
    tot_now = tot_orig = tot_bytes = 0
    for p in sorted(root.rglob("*")):
        if p.suffix not in (".html", ".css", ".js"):
            continue
        cur = p.read_text(encoding="utf-8")
        rel = p.relative_to(root).as_posix()

        def measure(text: str) -> tuple[int, int, int]:
            if p.suffix == ".html":
                html_c = len(re.findall(r"<!--.*?-->", text, re.S))
                return html_c, 0, 0
            if p.suffix == ".css":
                css_c = len(re.findall(r"/\*.*?\*/", text, re.S))
                return 0, css_c, 0
            lc, bc = count_js_comments(text)
            return lc, bc, 0

        c_html, c_css, _ = measure(cur)
        row = {
            "file": rel,
            "lines": cur.count("\n") + 1,
            "bytes": len(cur.encode("utf-8")),
            "now_html_comments": c_html,
            "now_css_or_block_comments": c_css,
            "now_line_comments": 0,
        }
        if p.suffix == ".js":
            lc_now, bc_now = count_js_comments(cur)
            row["now_line_comments"] = lc_now
            row["now_css_or_block_comments"] = bc_now
        if bak and (bak / rel).exists():
            orig = (bak / rel).read_text(encoding="utf-8")
            o_html, o_css, _ = measure(orig)
            row["orig_html_comments"] = o_html
            row["orig_css_or_block_comments"] = o_css
            row["orig_line_comments"] = 0
            if p.suffix == ".js":
                lc_o, bc_o = count_js_comments(orig)
                row["orig_line_comments"] = lc_o
                row["orig_css_or_block_comments"] = bc_o
            row["orig_bytes"] = len(orig.encode("utf-8"))
            row["removed_bytes"] = row["orig_bytes"] - row["bytes"]
            row["orig_total_comments"] = (
                row["orig_html_comments"] + row["orig_css_or_block_comments"] + row["orig_line_comments"]
            )
            tot_orig += row["orig_total_comments"]
            tot_bytes += row["removed_bytes"]
        row["now_total_comments"] = (
            row["now_html_comments"] + row["now_css_or_block_comments"] + row["now_line_comments"]
        )
        tot_now += row["now_total_comments"]
        rows.append(row)
        print(f"{rel}: comments {row.get('orig_total_comments', '?')} -> {row['now_total_comments']}, "
              f"removed_bytes={row.get('removed_bytes', 0)}")

    summary = {
        "total_files": len(rows),
        "total_orig_comments": tot_orig if bak else None,
        "total_now_comments": tot_now,
        "total_removed_bytes": tot_bytes if bak else None,
        "files": rows,
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "files"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
