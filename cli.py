"""Command-line DJI 720 panorama stitcher (same engine as the web app).

Examples:
  python cli.py "D:/PANO/001_0174" -o out/001_pano.jpg --width 6144
  python cli.py "D:/PANO" -o out/pano.jpg --width 8192 --no-refine --blend linear
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.pano.metadata import IMAGE_EXTS, STITCH_EXTS, read_frame_meta  # noqa: E402
from app.pano.pipeline import StitchError, StitchOptions, inspect_paths, stitch  # noqa: E402


def _images_in(d: Path) -> list[Path]:
    try:
        return sorted([p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS],
                      key=lambda p: p.name)
    except OSError:
        return []


def collect_files(path: Path) -> list[str]:
    if path.is_file():
        return [str(path)]
    imgs = _images_in(path)
    jpgs = [p for p in imgs if p.suffix.lower() in STITCH_EXTS]
    if len(imgs) == 1:
        return [str(imgs[0])]
    if len(jpgs) >= 2:
        gimbal = []
        for p in jpgs:
            try:
                if read_frame_meta(p).has_gimbal:
                    gimbal.append(p)
            except Exception:
                pass
        if len(gimbal) >= 2:
            return [str(p) for p in gimbal]
        return [str(p) for p in jpgs]
    # look one level deeper (SD card PANORAMA/001_0174)
    for sub in sorted([d for d in path.iterdir() if d.is_dir()]):
        sel = collect_files(sub)
        if len(sel) >= 2:
            info = inspect_paths(sel)
            if info.get("kind") == "dji_frames":
                print(f"[i] 在 {sub} 找到 {len(sel)} 张全景原始帧")
                return sel
    return [str(p) for p in imgs]


def main() -> int:
    ap = argparse.ArgumentParser(description="AeroPano CLI · 大疆 720 全景拼接")
    ap.add_argument("input", help="全景原始帧文件夹（或单张/多张图片）")
    ap.add_argument("-o", "--output", required=True, help="输出 2:1 全景 JPEG 路径")
    ap.add_argument("-w", "--width", type=int, default=None, help="输出宽度（默认自动 6144；高度=宽度/2）")
    ap.add_argument("--no-refine", action="store_true", help="跳过 SIFT 姿态精修（更快）")
    ap.add_argument("--exposure", choices=["auto", "none"], default="auto", help="曝光均衡（默认 auto）")
    ap.add_argument("--blend", choices=["seam", "smooth", "multiband", "linear"], default="seam",
                    help="融合方式：seam 智能接缝去重影（默认，无色块不重影）/ multiband 多频段 / smooth 多帧平滑平均（易重影）/ linear 快速加权")
    ap.add_argument("--no-seam", action="store_true", help="关闭接缝归属（纯权重融合）")
    ap.add_argument("--no-fill", action="store_true", help="不补全天顶空洞")
    ap.add_argument("--quality", type=int, default=95, help="JPEG 质量（默认 95）")
    ap.add_argument("--cpu", action="store_true", help="强制使用 CPU 拼接（不使用 CUDA GPU 加速）")
    args = ap.parse_args()

    src = Path(args.input).expanduser()
    if not src.exists():
        print(f"错误：路径不存在：{src}")
        return 2
    files = collect_files(src)
    info = inspect_paths(files)
    print(f"[i] {info['kind']} · 可用帧 {info['usable_count']} · 文件 {info['file_count']}")
    for n in info["notes"]:
        print(f"    · {n}")
    if not info.get("ok"):
        print("错误：没有可拼接的大疆全景原始帧（需要带 drone-dji 云台姿态的 JPG）")
        return 2

    opts = StitchOptions(width=args.width, refine=not args.no_refine, exposure=args.exposure,
                         blend=args.blend, seam=not args.no_seam, fill_sky=not args.no_fill,
                         quality=args.quality, use_gpu=not args.cpu)
    out_path = Path(args.output).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    last_stage = [None]

    def cb(stage: str, msg: str, frac):
        if stage != last_stage[0]:
            last_stage[0] = stage
            print(f"[{time.time() - t0:6.1f}s] {msg}")

    try:
        res = stitch(files, str(out_path), opts, progress_cb=cb)
    except StitchError as exc:
        print(f"错误：{exc.message}")
        return 2
    except KeyboardInterrupt:
        print("\n已取消")
        return 130

    al = res.get("alignment") or {}
    print("-" * 60)
    print(f"输出：{res['output']}")
    print(f"尺寸：{res['width']}×{res['height']}（{res['kind']}）  用时：{res['seconds']:.1f}s  "
          f"大小：{res['size_bytes'] / 1048576:.1f} MB")
    if al.get("refined"):
        print(f"姿态精修：rms {al['rms_before_px']}px → {al['rms_after_px']}px，"
              f"匹配 {al['matches']}，最大修正 {al['max_correction_deg']}°")
    else:
        print(f"姿态精修：未启用（{al.get('reason', '-')}）")
    print(f"覆盖：{res['coverage_pct']}%  天顶空洞：{res['hole_pct']}%  已补全：{res['filled']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
