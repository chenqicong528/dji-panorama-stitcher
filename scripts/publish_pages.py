"""Publish the static GitHub Pages demo in site/ to the gh-pages branch.

Usage:
  python scripts/publish_pages.py                    # normal git push (works for most users)
  python scripts/publish_pages.py --via-api          # push via GitHub Git Data API (bypasses git https block)
  python scripts/publish_pages.py --via-api --enable # also create/enable GitHub Pages for this branch via REST
"""
from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, check=check)


def git_text(*args: str) -> str:
    r = run(["git", *args])
    return r.stdout.decode("utf-8", "replace").strip()


def gh_api(repo: str, method: str, endpoint: str, payload=None, gh_bin: str = "gh"):
    cmd = [gh_bin, "api", "-X", method, f"repos/{repo}/{endpoint.lstrip('/')}"]
    data = None
    if payload is not None:
        cmd += ["--input", "-"]
        data = json.dumps(payload).encode("utf-8")
    r = subprocess.run(cmd, input=data, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh api {method} {endpoint} failed: {r.stderr.decode('utf-8', 'replace')}")
    out = r.stdout.decode("utf-8").strip()
    return json.loads(out) if out else {}


def find_gh() -> str:
    exe = shutil.which("gh")
    if exe:
        return exe
    cand = Path("C:/WorkBuddyShared/tools/gh/2.108.0/bin/gh.exe")
    if cand.exists():
        return str(cand)
    raise RuntimeError("未找到 gh CLI，请先安装 GitHub CLI 或在 PATH 中提供 gh")


def collect_files(src: Path) -> list[tuple[str, Path]]:
    items = []
    for p in sorted(src.rglob("*")):
        if p.is_file():
            items.append((p.relative_to(src).as_posix(), p))
    return items


def push_via_git(src: Path, branch: str) -> None:
    import os
    import tempfile

    proc = subprocess.run(["git", "rev-parse", "--verify", f"refs/remotes/origin/{branch}"], cwd=str(ROOT), capture_output=True, text=True)
    parent = proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
    fd, idx_path = tempfile.mkstemp(prefix="ghpages_idx_", suffix=".idx")
    os.close(fd)
    os.unlink(idx_path)
    env = dict(os.environ, GIT_INDEX_FILE=idx_path)
    try:
        subprocess.run(["git", "read-tree", "--empty"], cwd=str(ROOT), env=env, check=True)
        cacheinfo = []
        for rel, absp in collect_files(src):
            r = subprocess.run(["git", "hash-object", "-w", f"--path={rel}", "--", str(absp)], cwd=str(ROOT), capture_output=True, check=True)
            cacheinfo.append(f"100644 {r.stdout.decode().strip()}\t{rel}\n".encode("utf-8"))
        subprocess.run(["git", "update-index", "--index-info"], cwd=str(ROOT), env=env, input=b"".join(cacheinfo), check=True)
        tree_sha = subprocess.run(["git", "write-tree"], cwd=str(ROOT), env=env, capture_output=True, check=True).stdout.decode().strip()
        cmd = ["git", "commit-tree", tree_sha, "-m", f"Deploy site/ to GitHub Pages ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})"]
        if parent:
            if subprocess.run(["git", "cat-file", "-e", parent], cwd=str(ROOT), capture_output=True).returncode != 0:
                subprocess.run(["git", "fetch", "origin", f"refs/heads/{branch}"], cwd=str(ROOT), check=True)
            cmd += ["-p", parent]
        commit_sha = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, check=True).stdout.decode().strip()
        subprocess.run(["git", "update-ref", f"refs/heads/{branch}", commit_sha], cwd=str(ROOT), check=True)
        subprocess.run(["git", "push", "origin", branch], cwd=str(ROOT), check=True)
        print(f"Pushed branch {branch} ({commit_sha[:8]}) via git push")
    finally:
        if os.path.exists(idx_path):
            os.unlink(idx_path)


def push_via_api(src: Path, branch: str, repo: str, gh_bin: str) -> str:
    parent = None
    r = subprocess.run([gh_bin, "api", f"repos/{repo}/git/ref/heads/{branch}"], capture_output=True)
    if r.returncode == 0:
        try:
            parent = json.loads(r.stdout.decode("utf-8"))["object"]["sha"]
        except Exception:
            parent = None
    blobs: dict[str, str] = {}
    for rel, absp in collect_files(src):
        content = absp.read_bytes()
        res = gh_api(repo, "POST", "git/blobs", {
            "content": base64.b64encode(content).decode("ascii"),
            "encoding": "base64",
        }, gh_bin)
        blobs[rel] = res["sha"]
        print(f"  blob {rel} -> {res['sha'][:8]}", flush=True)
    tree_entries = [
        {"path": rel, "mode": "100644", "type": "blob", "sha": sha}
        for rel, sha in sorted(blobs.items())
    ]
    t_res = gh_api(repo, "POST", "git/trees", {"tree": tree_entries}, gh_bin)
    name = git_text("config", "user.name") or "AeroPano Builder"
    email = git_text("config", "user.email") or "noreply@users.noreply.github.com"
    who = {"name": name, "email": email, "date": datetime.now().astimezone().isoformat()}
    payload = {
        "message": f"Deploy site/ to GitHub Pages ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})",
        "tree": t_res["sha"],
        "parents": [parent] if parent else [],
        "author": who,
        "committer": who,
    }
    c_res = gh_api(repo, "POST", "git/commits", payload, gh_bin)
    sha = c_res["sha"]
    if parent:
        try:
            gh_api(repo, "PATCH", f"git/refs/heads/{branch}", {"sha": sha, "force": False}, gh_bin)
        except RuntimeError:
            gh_api(repo, "PATCH", f"git/refs/heads/{branch}", {"sha": sha, "force": True}, gh_bin)
    else:
        gh_api(repo, "POST", "git/refs", {"ref": f"refs/heads/{branch}", "sha": sha}, gh_bin)
    print(f"Updated remote branch {branch} to {sha}")
    return sha


def main() -> int:
    ap = argparse.ArgumentParser(description="Publish site/ directory to GitHub Pages branch")
    ap.add_argument("--source", default="site", help="Static site directory (default: site)")
    ap.add_argument("--branch", default="gh-pages", help="Pages branch (default: gh-pages)")
    ap.add_argument("--repo", default="", help="owner/repo (default: parsed from origin remote)")
    ap.add_argument("--via-api", action="store_true", help="Push via GitHub REST Git Data API using gh CLI auth")
    ap.add_argument("--enable", action="store_true", help="Create/update GitHub Pages source for this branch via REST")
    ap.add_argument("--skip-check", action="store_true", help="Skip scripts/check_web_clean.py")
    args = ap.parse_args()

    src = (ROOT / args.source).resolve()
    if not (src / "index.html").exists():
        raise SystemExit(f"{src} 下没有 index.html")
    if not args.skip_check:
        run([sys.executable, str(ROOT / "scripts" / "check_web_clean.py")])

    remote_url = git_text("remote", "get-url", "origin")
    repo = args.repo
    if not repo:
        if "github.com" in remote_url:
            tail = remote_url.split("github.com", 1)[1].lstrip(":/")
            repo = tail.removesuffix(".git")
        else:
            raise SystemExit("无法从 origin 解析 owner/repo，请用 --repo owner/name 指定")

    if args.via_api:
        gh_bin = find_gh()
        push_via_api(src, args.branch, repo, gh_bin)
        if args.enable:
            cur = subprocess.run([gh_bin, "api", f"repos/{repo}/pages"], capture_output=True)
            body = {"source": {"branch": args.branch, "path": "/"}}
            if cur.returncode == 0:
                gh_api(repo, "PUT", "pages", body, gh_bin)
                print("Updated GitHub Pages source via REST")
            else:
                gh_api(repo, "POST", "pages", body, gh_bin)
                print("Enabled GitHub Pages via REST")
    else:
        push_via_git(src, args.branch)
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
