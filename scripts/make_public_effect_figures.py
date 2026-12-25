"""Build public CC0 / synthetic effect comparison figures (zero private photos).

Outputs into docs/:
  effect_color_cc0.jpg       (exposure jitter: no compensation vs default seam vs exact ground-truth ref)
  effect_deghost_cc0.jpg     (parallax: smooth average vs default seam vs exact ground-truth ref)
  effect_cc0_metrics.json    (measured metrics used in the banners)

Usage:
  python scripts/make_public_effect_figures.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def font(sz: int):
    p = Path("C:/Windows/Fonts/msyh.ttc")
    return ImageFont.truetype(str(p), sz) if p.exists() else ImageFont.load_default()


def lap_var(pil_im: Image.Image) -> float:
    g = np.asarray(pil_im.convert("L"), np.float32)
    return round(float(cv2.Laplacian(g, cv2.CV_32F, ksize=3).var()), 1)


def make_banner(w: int, title: str, sub: str, badge: str, col: tuple, bh: int = 100) -> Image.Image:
    im = Image.new("RGB", (w, bh), (20, 25, 34))
    d = ImageDraw.Draw(im)
    d.text((18, 12), title, font=font(25), fill=(245, 247, 250))
    d.text((18, 56), sub, font=font(18), fill=(180, 193, 212))
    f = font(18)
    bb = d.textbbox((0, 0), badge, font=f)
    bw = bb[2] - bb[0] + 26
    d.rounded_rectangle((w - bw - 16, 14, w - 16, 56), radius=20, fill=col)
    d.text((w - bw - 3, 22), badge, font=f, fill=(255, 255, 255))
    return im


def stack_figure(panels: list[Image.Image], badges, out_p: Path) -> None:
    w = panels[0][1].width
    bh = 100
    h = len(panels) * (bh + panels[0][1].height + 10) + 10
    canvas = Image.new("RGB", (w, h), (10, 14, 20))
    y = 0
    for title, img, sub, col, badge in panels:
        canvas.paste(make_banner(w, title, sub, badge, col, bh), (0, y))
        canvas.paste(img, (0, y + bh))
        y += bh + img.height + 10
    canvas.save(out_p, "JPEG", quality=92, subsampling=0)
    print("Saved", out_p, canvas.size)


def crop_box(arr: np.ndarray, x0: int, y0: int, w: int, h: int) -> Image.Image:
    H, W = arr.shape[:2]
    return Image.fromarray(arr[max(0, y0):min(H, y0 + h), max(0, x0):min(W, x0 + w)])


def main() -> None:
    from app.pano.pipeline import StitchOptions, stitch
    from tests.check_stitch import compare_with_ground_truth

    out_dir = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/public_cc0_figs")
    out_dir.mkdir(parents=True, exist_ok=True)
    docs = ROOT / "docs"
    metrics = {}

    sky_set = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/sky25_exp")
    if not (sky_set / "_manifest.json").exists():
        from tests.make_synthetic import make_set
        make_set("C:/WorkBuddyShared/data/pano-samples/sky_polyhaven.jpg", str(sky_set),
                 frame_width=1200, pose_jitter=0.4, exposure_jitter=0.12, seed=22)
    sky_files = sorted(str(p) for p in sky_set.glob("PANO_*.JPG"))
    sky_gt = str(sky_set / "_ground_truth.jpg")

    r_none = stitch(sky_files, str(out_dir / "sky_none.jpg"), StitchOptions(width=3072, blend="seam", exposure="none"))
    r_def = stitch(sky_files, str(out_dir / "sky_seam.jpg"), StitchOptions(width=3072))

    m_none, ref_n = compare_with_ground_truth(
        str(out_dir / "sky_none.jpg"), sky_gt, r_none["initial_yaw"], r_none["full_w"], r_none["full_h"], r_none["left"], r_none["top"])
    m_def, ref_d = compare_with_ground_truth(
        str(out_dir / "sky_seam.jpg"), sky_gt, r_def["initial_yaw"], r_def["full_w"], r_def["full_h"], r_def["left"], r_def["top"])
    m_sm_sky, _ = compare_with_ground_truth(
        str(out_dir / "sky_seam.jpg"), sky_gt, r_def["initial_yaw"], r_def["full_w"], r_def["full_h"], r_def["left"], r_def["top"])
    metrics["sky_color"] = {"no_compensation": m_none, "default_seam": m_def}

    w = 1200
    # exact crop on output and on its own mapped reference ref array (same canvas coords)
    x0 = int(0.20 * w)
    xo = int(0.20 * r_def["width"])
    yo = int((90 - 32) / 180 * r_def["height"])
    wo, ho = int(r_def["width"] * (w / r_def["width"])), 520
    im_none = np.asarray(Image.open(out_dir / "sky_none.jpg").convert("RGB"))
    im_def = np.asarray(Image.open(out_dir / "sky_seam.jpg").convert("RGB"))
    b_none = crop_box(im_none, xo, yo, wo, ho)
    b_def = crop_box(im_def, xo, yo, wo, ho)
    b_ref = crop_box(ref_d, xo, yo, wo, ho)
    # compute metrics strictly on this crop too
    diff_none = np.abs(im_none[yo:yo + b_none.height, xo:xo + b_none.width].astype(np.float32) - ref_d[yo:yo + b_none.height, xo:xo + b_none.width].astype(np.float32))
    diff_def = np.abs(im_def[yo:yo + b_def.height, xo:xo + b_def.width].astype(np.float32) - ref_d[yo:yo + b_def.height, xo:xo + b_def.width].astype(np.float32))
    mae_none_c = round(float(diff_none.mean()), 2)
    mae_def_c = round(float(diff_def.mean()), 2)

    stack_figure([
        (f"不做曝光补偿（exposure=none）：PSNR {m_none['psnr_db']} dB · 全图 MAE {m_none['mae']}",
         b_none, "CC0 晴空 25 帧姿态/曝光抖动合成 · 与真值逐像素对齐的同位置裁切（3072 宽）",
         (178, 52, 52), "明显明暗色块"),
        (f"默认接缝双频段融合：PSNR {m_def['psnr_db']} dB（+{m_def['psnr_db'] - m_none['psnr_db']:.2f}）· MAE {m_def['mae']}",
         b_def, f"本裁剪区 MAE：不补偿 {mae_none_c} → 默认引擎 {mae_def_c}（像素平均误差下降 {(1 - mae_def_c / mae_none_c) * 100:.1f}%）",
         (34, 139, 84), "色块消除"),
        ("地面真值参考（原始 CC0 等距柱状图，同像素坐标映射）",
         b_ref, "Poly Haven CC0 全景 · 无任何私人照片",
         (45, 95, 170), "参考真值"),
    ], None, docs / "effect_color_cc0.jpg")

    from tests.parallax_bench import make_parallax_set
    par_dir = Path("C:/WorkBuddyShared/cache/parallax_bench/r60_drift0.30")
    if not (par_dir / "_manifest.json").exists():
        make_parallax_set(str(par_dir), drift_m=0.30, R1=60.0, seed=42)
    par_files = sorted(str(p) for p in par_dir.glob("PANO_*.JPG"))
    r_sm = stitch(par_files, str(out_dir / "par_smooth.jpg"), StitchOptions(width=4096, blend="smooth"))
    r_se = stitch(par_files, str(out_dir / "par_seam.jpg"), StitchOptions(width=4096, blend="seam"))
    m_psm, _ = compare_with_ground_truth(
        str(out_dir / "par_smooth.jpg"), str(par_dir / "_ground_truth.jpg"), r_sm["initial_yaw"], r_sm["full_w"], r_sm["full_h"], r_sm["left"], r_sm["top"])
    m_pse, ref_se = compare_with_ground_truth(
        str(out_dir / "par_seam.jpg"), str(par_dir / "_ground_truth.jpg"), r_se["initial_yaw"], r_se["full_w"], r_se["full_h"], r_se["left"], r_se["top"])

    im_psm = np.asarray(Image.open(out_dir / "par_smooth.jpg").convert("RGB"))
    im_pse = np.asarray(Image.open(out_dir / "par_seam.jpg").convert("RGB"))
    px0 = int(0.22 * im_pse.shape[1])
    py0 = int((90 - 12) / 180 * im_pse.shape[0])
    pw = 1200
    ph = 480
    pc_sm = crop_box(im_psm, px0, py0, pw, ph)
    pc_se = crop_box(im_pse, px0, py0, pw, ph)
    pc_gt = crop_box(ref_se, px0, py0, pw, ph)
    metrics["parallax_deghost"] = {"smooth_lapVar": lap_var(pc_sm), "seam_lapVar": lap_var(pc_se), "gt_lapVar": lap_var(pc_gt),
                                   "smooth_full_psnr": m_psm["psnr_db"], "seam_full_psnr": m_pse["psnr_db"]}
    (docs / "effect_cc0_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")

    ls_sm = metrics["parallax_deghost"]["smooth_lapVar"]
    ls_se = metrics["parallax_deghost"]["seam_lapVar"]
    stack_figure([
        ("旧多帧平滑平均（blend=smooth）：多帧错位重叠抹成拖影",
         pc_sm, f"近楼重叠区窗格模糊双影 · 该裁剪区锐度（Laplacian 方差）{ls_sm:.0f} · 4096 宽 1:1",
         (178, 52, 52), "半透明重影"),
        ("当前默认智能接缝（blend=seam）：对比度去雾归属 + 双频段",
         pc_se, f"窗格恢复实心清晰单帧 · 该裁剪区锐度 {ls_se:.0f}（较 smooth 提升 {(ls_se / ls_sm - 1) * 100:.0f}%）",
         (34, 139, 84), "单帧清晰无重影"),
        ("地面真值参考（无机身位置漂移 · 与输出同像素坐标映射）",
         pc_gt, "近楼为纯代码合成建筑、天空为 CC0 素材 · 零私人照片",
         (45, 95, 170), "参考真值"),
    ], None, docs / "effect_deghost_cc0.jpg")
    print("CC0 metrics saved:", metrics)


if __name__ == "__main__":
    main()
