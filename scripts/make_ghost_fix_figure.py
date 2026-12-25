"""Generate labeled 1:1 + pixel-zoom before/after figure for the ghosting fix.

Reads docs/antighost_final_results.json and the 1:1 native crops written by
tests/final_antighost_verify.py.

Usage:
  python scripts/make_ghost_fix_figure.py
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
CROPS = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/antighost_final/crops")


def font(size: int):
    for p in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def banner(title: str, sub: str, badge: str, color: tuple, w: int) -> Image.Image:
    im = Image.new("RGB", (w, 92), (20, 24, 32))
    d = ImageDraw.Draw(im)
    d.text((18, 10), title, font=font(25), fill=(245, 247, 250))
    d.text((18, 50), sub, font=font(18), fill=(182, 194, 212))
    f = font(18)
    bb = d.textbbox((0, 0), badge, font=f)
    bw = bb[2] - bb[0] + 26
    d.rounded_rectangle((w - bw - 16, 16, w - 16, 16 + 40), radius=20, fill=color)
    d.text((w - bw - 3, 23), badge, font=f, fill=(255, 255, 255))
    return im


def main() -> None:
    data = json.loads((ROOT / "docs" / "antighost_final_results.json").read_text(encoding="utf-8"))
    rows = {r["tag"]: r for r in data if r["group"] == "real_auto" and r["folder"] == "100_0639"}
    a = rows["smooth_auto"]
    b = rows["seam_default_auto"]

    ca = Image.open(CROPS / "100_0639_1to1_smooth_auto.jpg").convert("RGB")
    cb = Image.open(CROPS / "100_0639_1to1_seam_default_auto.jpg").convert("RGB")
    w = max(ca.width, cb.width)
    lap_gain = (b["ghost_crop_lapVar"] / a["ghost_crop_lapVar"] - 1.0) * 100.0
    hor_gain = (b["horizon_lapVar"] / a["horizon_lapVar"] - 1.0) * 100.0

    p1_head = banner(
        f"修复前：旧默认 smooth 多帧平滑平均（同一素材 100_0639 · {a['width']}×{a['height']}）",
        f"重影裁剪区 Laplacian 方差 {a['ghost_crop_lapVar']} ｜ 全图地平线锐度 {a['horizon_lapVar']} ｜ 天空跳变 P95 {a['sky_p95']}",
        "多帧叠影重影", (178, 52, 52), w)
    p2_head = banner(
        "修复后：新默认 seam 智能接缝去重影（DP 最优接缝 + 单帧归属窄羽化）",
        f"重影裁剪区锐度 {b['ghost_crop_lapVar']}（+{lap_gain:.1f}%）｜ 地平线锐度 {b['horizon_lapVar']}（+{hor_gain:.1f}%）｜ 天空跳变 P95 {b['sky_p95']}（无色块）",
        "单帧清晰无叠影", (34, 139, 84), w)

    # Pixel-level 3x nearest zoom on a shared sub-window (right-half towers & smoke region)
    zx0, zy0, zw, zh = int(ca.width * 0.03), int(ca.height * 0.42), 285, 150
    za = ca.crop((zx0, zy0, zx0 + zw, zy0 + zh)).resize((zw * 2, zh * 2), Image.NEAREST)
    zb = cb.crop((zx0, zy0, zx0 + zw, zy0 + zh)).resize((zw * 2, zh * 2), Image.NEAREST)
    zw_tot = za.width * 2 + 24

    parts: list[Image.Image] = [p1_head, ca, p2_head, cb]
    h1 = sum(p.height for p in parts) + 10 * 3
    zoom_head = banner("像素级放大对照（同一局部区域 2× NEAREST 放大，无插值柔化）",
                       f"左：smooth 平均叠影 ｜ 右：seam 单帧接缝（非接缝区 100% 来自单帧）",
                       f"裁剪区锐度 +{lap_gain:.1f}%", (34, 90, 160), max(w, zw_tot))
    zoom_row = Image.new("RGB", (w, za.height + 10), (15, 18, 24))
    zoom_row.paste(za, (0, 5))
    zoom_row.paste(zb, (w - zb.width, 5))

    final_h = h1 + 12 + zoom_head.height + zoom_row.height
    canvas = Image.new("RGB", (max(w, zoom_head.width), final_h), (10, 12, 16))
    y = 0
    for p in (p1_head, ca, p2_head, cb):
        canvas.paste(p, (0, y))
        y += p.height + 10
    y += 2
    canvas.paste(zoom_head, (0, y))
    y += zoom_head.height
    canvas.paste(zoom_row, (0, y))
    out = ROOT / "docs" / "ghost_fix_before_after_100_0639.jpg"
    canvas.save(out, "JPEG", quality=94, subsampling=0)
    print(f"Saved {out} ({canvas.width}x{canvas.height}), ghost crop LapVar gain=+{lap_gain:.1f}%, horizon LapVar gain=+{hor_gain:.1f}%")


if __name__ == "__main__":
    main()
