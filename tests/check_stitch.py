"""Stitch a synthetic set and compare the result against the known ground truth.

Usage:
  python tests/check_stitch.py tests/_data/room25_exact --width 2048 --no-refine --blend linear
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.pano.pipeline import StitchOptions, stitch  # noqa: E402


def compare_with_ground_truth(pano_path: str, source_path: str, initial_yaw_deg: float,
                              full_w: int, full_h: int, left: int, top: int,
                              max_lat_deg: float = 42.0):
    out = np.asarray(Image.open(pano_path).convert("RGB"))
    H, W = out.shape[:2]
    src = np.asarray(Image.open(source_path).convert("RGB"))
    Hs, Ws = src.shape[:2]

    # Build reference: the ground-truth equirect mapped into the same output canvas.
    xs = (np.arange(W, dtype=np.float64) + 0.5) / W
    ys = (np.arange(H, dtype=np.float64) + 0.5) / H
    X, Y = np.meshgrid(xs, ys)
    if abs(full_w - W) < 1 and abs(full_h - H) < 1:
        lon = math.radians(initial_yaw_deg) + X * 2.0 * math.pi  # lon_left + x * 2pi (wraps)
        lat = math.pi / 2.0 - Y * math.pi
    else:
        # partial: reconstruct full-mosaic coordinates from GPano crop metadata
        ppd_x = full_w / (2.0 * math.pi)
        ppd_y = full_h / math.pi
        full_u = (left + X * W) / ppd_x  # lon + pi
        full_v = (top + Y * H) / ppd_y  # pi/2 - lat
        lon = full_u - math.pi
        lat = math.pi / 2.0 - full_v
    map_x = ((lon + math.pi) / (2.0 * math.pi) * Ws - 0.5).astype(np.float32)
    map_y = ((math.pi / 2.0 - lat) / math.pi * Hs - 0.5).astype(np.float32)
    ref = cv2.remap(src, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    valid = np.ones((H, W), dtype=bool)
    # outside the source sphere (partial outputs) -> invalid
    valid &= (map_y >= 0) & (map_y <= Hs - 1)
    # exclude the never-photographed zenith above max_lat_deg (filled by diffusion)
    valid &= (np.degrees(lat) <= max_lat_deg)
    valid &= (out.max(axis=2) > 4)  # ignore intentional unfilled black holes in partials

    diff = out.astype(np.float32) - ref.astype(np.float32)
    mse = float((diff[valid] ** 2).mean())
    psnr = 10.0 * math.log10(255.0 ** 2 / max(mse, 1e-9))
    mae = float(np.abs(diff[valid]).mean())

    # global alignment check via phase correlation on a horizon band (textured area)
    lat_band = valid & (np.abs(np.degrees(lat)) < 30)
    rows = np.where(lat_band.any(axis=1))[0]
    if len(rows):
        r0, r1 = rows.min(), rows.max() + 1
        a = cv2.cvtColor(out[r0:r1], cv2.COLOR_RGB2GRAY).astype(np.float32)
        b = cv2.cvtColor(ref[r0:r1], cv2.COLOR_RGB2GRAY).astype(np.float32)
        (dx, dy), response = cv2.phaseCorrelate(a, b)
    else:
        (dx, dy), response = (0.0, 0.0), 0.0

    # colour sanity per channel
    # SSIM over valid pixels (luminance)
    ga = cv2.cvtColor(out, cv2.COLOR_RGB2GRAY).astype(np.float64)
    gb = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY).astype(np.float64)
    mu1 = cv2.GaussianBlur(ga, (11, 11), 1.5); mu2 = cv2.GaussianBlur(gb, (11, 11), 1.5)
    s11 = cv2.GaussianBlur(ga*ga, (11,11), 1.5) - mu1*mu1
    s22 = cv2.GaussianBlur(gb*gb, (11,11), 1.5) - mu2*mu2
    s12 = cv2.GaussianBlur(ga*gb, (11,11), 1.5) - mu1*mu2
    smap = ((2*mu1*mu2 + 58.5225)*(2*s12 + 210.8269)) / ((mu1*mu1 + mu2*mu2 + 58.5225)*(s11 + s22 + 210.8269))
    ssim_val = float(np.mean(smap[valid])) if valid.any() else 0.0
    mean_out = out[valid].mean(axis=0)
    mean_ref = ref[valid].mean(axis=0)
    return {
        "psnr_db": round(psnr, 2), "ssim": round(ssim_val, 4), "mae": round(mae, 2), "mse": round(mse, 2),
        "shift_dx": round(float(dx), 2), "shift_dy": round(float(dy), 2),
        "shift_response": round(float(response), 3),
        "mean_out_rgb": [round(float(v), 1) for v in mean_out],
        "mean_ref_rgb": [round(float(v), 1) for v in mean_ref],
        "valid_fraction": round(float(valid.mean()), 3),
    }, ref


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("set_dir")
    ap.add_argument("--width", type=int, default=2048)
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-refine", action="store_true")
    ap.add_argument("--blend", choices=["seam", "smooth", "multiband", "linear"], default="seam")
    ap.add_argument("--exposure", choices=["auto", "none"], default="none")
    ap.add_argument("--no-seam", action="store_true")
    ap.add_argument("--no-fill", action="store_true")
    ap.add_argument("--preview", action="store_true")
    args = ap.parse_args()

    files = sorted(glob.glob(args.set_dir.rstrip("/\\") + "/PANO_*.JPG")) + sorted(
        glob.glob(args.set_dir.rstrip("/\\") + "/PANO_*.jpg"))
    files = sorted(set(files))
    out = args.out or str(Path(args.set_dir) / f"_out_{args.width}_{args.blend}.jpg")
    opts = StitchOptions(width=args.width, refine=not args.no_refine, blend=args.blend,
                         exposure=args.exposure, seam=not args.no_seam, fill_sky=not args.no_fill)
    logs = []
    t0 = time.time()
    res = stitch(files, out, opts, progress_cb=lambda s, m, f: logs.append((s, m, f)))
    dt = time.time() - t0
    print(f"stitched in {dt:.1f}s -> {res['width']}x{res['height']} kind={res['kind']} frames={res['frames']}")
    for key in ("coverage_pct", "hole_pct", "filled", "gains", "alignment", "initial_yaw", "seconds"):
        print(f"  {key}: {res[key]}")

    src = str(Path(args.set_dir) / "_ground_truth.jpg")
    if Path(src).exists():
        metrics, ref = compare_with_ground_truth(out, src, res["initial_yaw"], res["full_w"], res["full_h"],
                                                  res["left"], res["top"])
        print("metrics:", json.dumps(metrics))
        if args.preview:
            o = Image.open(out).convert("RGB")
            r = Image.fromarray(ref).convert("RGB")
            w = 1024
            o2 = o.resize((w, int(w * o.height / o.width)))
            r2 = r.resize((w, int(w * r.height / r.width)))
            combo = Image.new("RGB", (w, o2.height * 2 + 8), (20, 20, 20))
            combo.paste(r2, (0, 0))
            combo.paste(o2, (0, o2.height + 8))
            pv = str(Path(out).with_suffix(".compare.jpg"))
            combo.save(pv, quality=88)
            print("comparison preview:", pv)


if __name__ == "__main__":
    main()
