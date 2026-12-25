"""Cross-platform PyInstaller onedir builder + portable archive creator.

Builds native packages on whichever OS runs this script (PyInstaller does not cross-
compile, so run on each target OS or use .github/workflows/build-release.yml):
  Windows  -> AeroPano-<ver>-windows-x64.zip
  macOS    -> AeroPano-<ver>-macos-arm64.tar.gz (or -macos-x86_64.tar.gz)
  Linux    -> AeroPano-<ver>-linux-x64.tar.gz
Also builds clean source archives (zip + tar.gz) and SHA256SUMS.txt.

Usage:
  python packaging/build_package.py --version 1.0.0
  python packaging/build_package.py --version 1.0.0 --skip-pyinstaller
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def platform_tag() -> str:
    m = platform.machine().lower()
    if sys.platform.startswith("win"):
        return "windows-x64"
    if sys.platform == "darwin":
        return "macos-arm64" if m in ("arm64", "aarch64") else "macos-x86_64"
    return "linux-arm64" if m in ("arm64", "aarch64") else "linux-x64"


def make_quickstart(version: str, tag: str) -> str:
    lines = [
        f"AeroPano · 大疆 720 全景拼接工坊 v{version}（{tag} 便携包）",
        "",
        "一、启动方法",
    ]
    if tag.startswith("windows"):
        lines += [
            "  双击 AeroPano.exe（或 启动AeroPano.bat），稍等几秒浏览器会自动打开 http://127.0.0.1:8765/",
            "  黑色命令行窗口请保持打开（拼接过程中不要关，停止服务按 Ctrl+C 或直接关窗口）。",
        ]
    elif tag.startswith("macos"):
        lines += [
            "  方式 1：右键点击 AeroPano 选「打开」（首次绕过 macOS 未签名提示）。",
            "  方式 2：终端进入本文件夹后执行：",
            "     chmod +x AeroPano start.sh",
            "     ./start.sh",
            "  若提示“已损坏/无法打开”（quarantine 属性）：执行 xattr -dr com.apple.quarantine . 后重试。",
        ]
    else:
        lines += [
            "  终端进入本文件夹后执行：",
            "     chmod +x AeroPano start.sh",
            "     ./start.sh",
            "  启动后浏览器会自动打开 http://127.0.0.1:8765/ 。",
        ]
    lines += [
        "",
        "二、使用三步",
        "  1. 大疆无人机拍完「球形 720° 全景」后，取出 SD 卡找到 DCIM/PANORAMA/001_xxxx/ 文件夹（里面是带 DJI_ 或 PANO_ 前缀的原始 JPG，每张都带 XMP 云台角度）。",
        "  2. 在网页「拼接全景」页填入该文件夹路径点「读取路径」（或直接拖入窗口），保持默认参数点击「开始合并全景」。",
        "  3. 完成后自动进入 720° 球幕查看器：按住拖动环视、滚轮缩放、双击回正，支持小行星视角、保存 3840px 当前视角图。",
        "",
        "三、数据与说明",
        "  - 成片与作品库默认保存在程序旁边的 data/ 文件夹里，便携移动整个文件夹时数据会一起带走。",
        "  - 本便携包默认使用 CPU 计算（全功能可用）。如需 NVIDIA CUDA GPU 加速，请使用源码运行方式安装对应 CuPy CUDA 包（见 README 教程）。",
        "  - 注意：因为 PyInstaller 不能跨系统编译，本包只能在对应操作系统上运行（Windows 包只能在 Windows 跑，macOS 包只能在 Mac 跑）。",
    ]
    return "\n".join(lines) + "\n"


def make_source_guide(version: str) -> str:
    return f"""AeroPano · 大疆 720 全景拼接工坊 v{version} 跨平台源码包

所有系统（Windows / macOS / Linux）通用。需要 Python 3.10+（推荐 3.11 / 3.12）。

Windows:
  1) 解压本包
  2) python -m venv .venv
  3) .venv\\Scripts\\python -m pip install -r requirements.txt
  4) 双击 start.bat（或运行 .venv\\Scripts\\python run.py）

macOS / Linux:
  1) 解压本包
  2) 终端执行 bash setup.sh （自动建 .venv、装依赖并启动）
     也可手动：python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && ./start.sh

详细说明、GPU 加速、命令行批量拼接、Docker 与本机自行打包教程见包内 README.md。
"""


def run_pyinstaller() -> None:
    build_dir = ROOT / "build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
    dist_app = ROOT / "dist" / "AeroPano"
    if dist_app.exists():
        shutil.rmtree(dist_app, ignore_errors=True)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(build_dir),
        str(ROOT / "packaging" / "aeropano.spec"),
    ]
    print("Running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def add_to_zip(zf: zipfile.ZipFile, src: Path, arc_base: Path) -> None:
    arc = src.relative_to(arc_base).as_posix()
    if src.is_file():
        info = zipfile.ZipInfo.from_file(str(src), arcname=arc)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (stat.S_IMODE(src.stat().st_mode) | stat.S_IFREG) << 16
        with open(src, "rb") as f:
            zf.writestr(info, f.read(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    else:
        for child in sorted(src.iterdir()):
            add_to_zip(zf, child, arc_base)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def build_portable_archive(version: str, out_dir: Path) -> list[Path]:
    dist_root = ROOT / "dist"
    bundle = dist_root / "AeroPano"
    if not bundle.exists():
        raise FileNotFoundError(f"Bundle not found: {bundle}")

    tag = platform_tag()
    exe_name = "AeroPano.exe" if tag.startswith("windows") else "AeroPano"
    exe_path = bundle / exe_name
    if not exe_path.exists():
        raise FileNotFoundError(f"Executable missing in bundle: {exe_path}")

    if tag.startswith("windows"):
        (bundle / "启动AeroPano.bat").write_text(
            '@echo off\r\ncd /d "%~dp0"\r\n"%~dp0AeroPano.exe" %*\r\n', encoding="utf-8"
        )
    else:
        sh = bundle / "start.sh"
        sh.write_text('#!/usr/bin/env bash\ncd "$(dirname "$0")"\nexec ./AeroPano "$@"\n', encoding="utf-8")
        os.chmod(sh, 0o755)
        os.chmod(exe_path, 0o755)
        if tag.startswith("macos"):
            cmd = bundle / "start.command"
            cmd.write_text('#!/bin/bash\ncd "$(dirname "$0")"\nexec ./start.sh "$@"\n', encoding="utf-8")
            os.chmod(cmd, 0o755)

    (bundle / "快速开始.txt").write_text(make_quickstart(version, tag), encoding="utf-8-sig")

    out_dir.mkdir(parents=True, exist_ok=True)
    archives: list[Path] = []
    if tag.startswith("windows"):
        zpath = out_dir / f"AeroPano-{version}-{tag}.zip"
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            add_to_zip(zf, bundle, dist_root)
        archives.append(zpath)
    else:
        tpath = out_dir / f"AeroPano-{version}-{tag}.tar.gz"
        with tarfile.open(tpath, "w:gz", compresslevel=6) as tf:
            tf.add(str(bundle), arcname="AeroPano")
        archives.append(tpath)
    return archives


SOURCE_DIRS = ("app", "packaging", ".github")
SOURCE_FILES = (
    "run.py", "cli.py", "start.bat", "start.sh", "start.command", "setup.sh",
    "requirements.txt", "README.md", "LICENSE", "Dockerfile", ".dockerignore", ".gitignore",
)


def build_source_archives(version: str, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    top = f"AeroPano-{version}"
    files: list[Path] = []
    for rel in SOURCE_FILES:
        p = ROOT / rel
        if p.exists():
            files.append(p)
    for dname in SOURCE_DIRS:
        d = ROOT / dname
        if d.exists():
            for p in sorted(d.rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
                    files.append(p)
    for extra_dir in (ROOT / "docs" / "screenshots",):
        if extra_dir.exists():
            for p in sorted(extra_dir.glob("*.png")):
                files.append(p)
    for drel in ("docs/BENCHMARKS.md", "docs/INSTALL_AND_PACKAGING.md", "docs/effect_cc0_metrics.json"):
        dp = ROOT / drel
        if dp.exists():
            files.append(dp)
    for jp in sorted((ROOT / "docs").glob("effect_*.jpg")) if (ROOT / "docs").exists() else []:
        files.append(jp)
    for tdir in ("tests", "scripts"):
        d = ROOT / tdir
        if d.exists():
            for p in sorted(d.rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".cjs"):
                    files.append(p)

    zpath = out_dir / f"AeroPano-{version}-source.zip"
    tpath = out_dir / f"AeroPano-{version}-source.tar.gz"
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for f in files:
            arc = f"{top}/{f.relative_to(ROOT).as_posix()}"
            info = zipfile.ZipInfo.from_file(str(f), arcname=arc)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IMODE(f.stat().st_mode) | stat.S_IFREG) << 16
            zf.writestr(info, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    with tarfile.open(tpath, "w:gz", compresslevel=6) as tf:
        for f in files:
            arc = f"{top}/{f.relative_to(ROOT).as_posix()}"
            tf.add(str(f), arcname=arc, recursive=False)
    return [zpath, tpath]


def write_release_notes(version: str, out_dir: Path, archives: list[Path]) -> None:
    txt = [
        f"# AeroPano v{version} · 大疆 720 全景拼接与球幕查看器",
        "",
        "## 下载哪个包？（请先看系统）",
        "- `AeroPano-" + version + "-windows-x64.zip`：Windows 10/11 64 位免安装版，解压后双击 `AeroPano.exe`（或 `启动AeroPano.bat`）即可使用。",
        "- `AeroPano-" + version + "-macos-arm64.tar.gz`：苹果芯片 Mac（M1/M2/M3/M4 等）原生包。",
        "- `AeroPano-" + version + "-macos-x86_64.tar.gz`：Intel 芯片 Mac 原生包。",
        "- `AeroPano-" + version + "-linux-x64.tar.gz`：Linux x86_64 原生包。",
        "- `AeroPano-" + version + "-source.zip` / `.tar.gz`：跨平台源码包（所有系统通用，也可用于开启 NVIDIA CUDA GPU 加速）。",
        "",
        "## 提示",
        "- 便携包开箱即用 CPU 全功能拼接与 720° 拖动环视；macOS 首次打开若提示未签名，请右键选「打开」或按包内 `快速开始.txt` 执行一行命令。",
        "- 校验下载文件完整性请对照 `SHA256SUMS.txt`。详细图文教程见仓库 README 与 `docs/BENCHMARKS.md`。",
        "",
        f"共 {len(archives)} 个下载文件，SHA-256 校验值见 `SHA256SUMS.txt`。",
    ]
    (out_dir / "RELEASE_NOTES.md").write_text("\n".join(txt) + "\n", encoding="utf-8")


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from app.config import VERSION

    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=VERSION)
    ap.add_argument("--out-dir", default=str(ROOT / "release"))
    ap.add_argument("--skip-pyinstaller", action="store_true")
    ap.add_argument("--source-only", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir).resolve()
    if not args.skip_pyinstaller and not args.source_only:
        run_pyinstaller()

    archives = []
    if not args.source_only:
        archives.extend(build_portable_archive(args.version, out_dir))
    archives.extend(build_source_archives(args.version, out_dir))

    sums_path = out_dir / "SHA256SUMS.txt"
    sums_lines = []
    for p in sorted(list(out_dir.glob("AeroPano-*.zip")) + list(out_dir.glob("AeroPano-*.tar.gz"))):
        sums_lines.append(f"{sha256_file(p)}  {p.name}")
    sums_path.write_text("\n".join(sums_lines) + "\n", encoding="utf-8")
    write_release_notes(args.version, out_dir, [p for p in sorted(out_dir.glob("AeroPano-*"))])

    print("\nPackaging complete:")
    for p in archives:
        print(f"  {p.name} ({p.stat().st_size / 1048576:.2f} MiB) sha256={sha256_file(p)[:16]}...")
    print(f"  SHA256SUMS.txt and RELEASE_NOTES.md written to {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
