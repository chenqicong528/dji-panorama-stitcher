"""Verify all web assets in app/static contain zero comments and valid JS syntax."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from count_web_comments import count_js_comments  # noqa: E402
from strip_web_comments import strip_css_comments, strip_html_comments, strip_js_comments  # noqa: E402


def main() -> int:
    roots = [ROOT / "app" / "static", ROOT / "site"]
    bad = 0
    paths = []
    for base in roots:
        if base.exists():
            paths.extend(sorted(base.rglob("*")))
    for p in paths:
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext not in (".html", ".htm", ".svg", ".css", ".js"):
            continue
        s = p.read_text(encoding="utf-8")
        if ext in (".html", ".htm", ".svg"):
            if "<!--" in s or strip_html_comments(s) != s:
                print(f"FAIL comment found in {p.name}")
                bad += 1
        elif ext == ".css":
            if "/*" in s or strip_css_comments(s) != s:
                print(f"FAIL CSS comment found in {p.name}")
                bad += 1
        elif ext == ".js":
            lc, bc = count_js_comments(s)
            if lc or bc or strip_js_comments(s) != s:
                print(f"FAIL JS comment ({lc} line, {bc} block) in {p.name}")
                bad += 1
            pr = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
            if pr.returncode != 0:
                print(f"FAIL node --check {p.name}: {pr.stderr}")
                bad += 1
    if bad:
        print(f"Web comment / syntax check FAILED ({bad} issues)")
        return 1
    print("Web comment / syntax check PASSED: 0 comments in HTML/CSS/JS/SVG, all JS syntax OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
