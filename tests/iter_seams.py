"""Measure seam finders (GraphCut float32 per OpenStitching, DP, Voronoi) for multiband mode."""
from __future__ import annotations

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

from app.pano.blend import (build_smooth_gain_maps, exif_log_exposure, fill_panorama_holes,
                            fit_scalar_gains)
from app.pano.camera import FrameCamera
from app.pano.color import linear_to_srgb, linear_to_srgb_inplace
from app.pano.geometry import full_canvas, warp_tiles_to_linear
from app.pano.metadata import read_frame_meta
from tests.quality_metrics import sky_blockiness
from tests.check_stitch import compare_with_ground_truth


def find_seams_gc_or_dp(srgb_w, masks, corners, kind="GC"):
    """Run OpenCV seam finder following OpenStitching (float32 images)."""
    imgs_f = [np.ascontiguousarray(im, dtype=np.float32) for im in srgb_w]
    t0 = time.time()
    if kind == "GC":
        sf = cv2.detail.GraphCutSeamFinder("COST_COLOR_GRAD")
    elif kind == "DP":
        sf = cv2.detail.DpSeamFinder("COLOR_GRAD")
    else:
        sf = cv2.detail.VoronoiSeamFinder()
    out = sf.find(imgs_f, corners, masks)
    dt = time.time() - t0
    res = []
    for m in out:
        arr = m.get() if hasattr(m, "get") else np.asarray(m)
        res.append(arr > 0)
    return res, dt


def seam_owner_low(warp_tiles_srgb, canvas, low_w=1280, finder="GC"):
    """Warp tiles as (x0,x1,y0,y1, srgb_u8, valid) on low canvas -> owner label map."""
    H, W = canvas.height, canvas.width
    scale = low_w / float(W)
    lw = low_w
    lh = max(16, int(round(H * scale)))
    imgs, masks, corners, fids = [], [], [], []
    # build full-res masks & srgb then downsample per piece bbox in low-res
    for i, tiles in enumerate(warp_tiles_srgb):
        for (x0, x1, y0, y1, srgb_u8, valid) in tiles:
            xa = max(0, int(math.floor(x0 * scale)))
            xb = min(lw, int(math.ceil(x1 * scale)))
            ya = max(0, int(math.floor(y0 * scale)))
            yb = min(lh, int(math.ceil(y1 * scale)))
            if xb - xa < 16 or yb - ya < 16:
                continue
            si = cv2.resize(srgb_u8, (xb - xa, yb - ya), interpolation=cv2.INTER_AREA)
            sm = cv2.resize(valid.astype(np.float32), (xb - xa, yb - ya), interpolation=cv2.INTER_AREA) > 0.5
            sm_u8 = cv2.erode(sm.astype(np.uint8), np.ones((3, 3), np.uint8))
            if sm_u8.sum() < 100:
                continue
            imgs.append(si); masks.append(sm_u8 * 255); corners.append((xa, ya)); fids.append(i)
    try:
        sm_out, dt = find_seams_gc_or_dp(imgs, masks, corners, finder)
    except Exception as exc:
        if finder == "GC":
            sm_out, dt = find_seams_gc_or_dp(imgs, masks, corners, "DP")
            dt_label = dt
        else:
            raise
    else:
        dt_label = dt
    owner = np.full((lh, lw), -1, np.int16)
    for fid, c, m in zip(fids, corners, sm_out):
        arr = m if isinstance(m, np.ndarray) else np.asarray(m)
        xa, ya = c
        xb, yb = xa + arr.shape[1], ya + arr.shape[0]
        owner[ya:yb, xa:xb][arr] = fid
    # fill unassigned pixels using simple Voronoi assignment from max tile weight at low res
    if (owner < 0).any():
        best_w = np.full((lh, lw), -1.0, np.float32)
        best_i = np.full((lh, lw), -1, np.int16)
        for i, tiles in enumerate(warp_tiles_srgb):
            cov_f = np.zeros((H, W), np.float32)
            for (x0, x1, y0, y1, srgb_u8, valid) in tiles:
                cov_f[y0:y1, x0:x1] = np.maximum(cov_f[y0:y1, x0:x1], valid.astype(np.float32))
            wl = cv2.resize(cov_f, (lw, lh), interpolation=cv2.INTER_AREA)
            b = wl > best_w
            best_w[b] = wl[b]; best_i[b] = i
        m = owner < 0
        owner[m] = best_i[m]
        owner[owner < 0] = 0
    return owner, (lw, lh), dt_label


def weights_from_owner(owner_low, canvas, n_frames, sigma_px=2.5):
    H, W = canvas.height, canvas.width
    w_list = []
    for i in range(n_frames):
        m_low = (owner_low == i).astype(np.float32)
        m_full = cv2.resize(m_low, (W, H), interpolation=cv2.INTER_LINEAR)
        w = cv2.GaussianBlur(m_full, (0, 0), sigmaX=sigma_px, sigmaY=sigma_px)
        w_list.append(w.astype(np.float32))
    return w_list


def render_mb_seams(tiles_cache, canvas, w_list, gains_gm, max_levels=6):
    H, W = canvas.height, canvas.width
    shapes = []
    h, w = H, W
    for _ in range(max_levels):
        shapes.append((h, w))
        if h < 4 or w < 4:
            break
        h = max(1, (h + 1) // 2); w = max(1, (w + 1) // 2)
    L = len(shapes)
    acc_lap = [np.zeros((sh, sw, 3), np.float32) for (sh, sw) in shapes]
    acc_w = [np.zeros((sh, sw), np.float32) for (sh, sw) in shapes]
    sub = np.zeros((H, W, 3), np.float32)
    cov = np.zeros((H, W), np.float32)
    for i, tiles in enumerate(tiles_cache):
        sub.fill(0.0)
        for t in tiles:
            sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
            lin = linear_to_srgb(t.lin * gains_gm[i] if False else t.lin)
            sub[sl] = lin
            cov[sl] = np.maximum(cov[sl], t.valid.astype(np.float32))
        prev_i = sub
        prev_w = w_list[i]
        for l in range(L):
            if l < L - 1:
                sh2, sw2 = shapes[l + 1]
                nxt_i = cv2.pyrDown(prev_i, dstsize=(sw2, sh2))
                nxt_w = cv2.pyrDown(prev_w, dstsize=(sw2, sh2))
                up = cv2.pyrUp(nxt_i, dstsize=(shapes[l][1], shapes[l][0]))
                lap = prev_i - up
            else:
                lap = prev_i
                nxt_i = None
            acc_lap[l] += lap * prev_w[..., None]
            acc_w[l] += prev_w
            if nxt_i is None:
                break
            prev_i, prev_w = nxt_i, nxt_w
    for l in range(L):
        acc_lap[l] /= np.maximum(acc_w[l], 1e-5)[..., None]
    res = acc_lap[-1]
    for l in reversed(range(L - 1)):
        res = cv2.pyrUp(res, dstsize=(shapes[l][1], shapes[l][0])) + acc_lap[l]
    res[cov < 0.5] = 0.0
    return res, cov


if __name__ == "__main__":
    out_res = []
    for folder in ["100_0640"]:
        d = Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder
        files = sorted(str(p) for p in d.glob("*.JPG"))
        metas = [read_frame_meta(f) for f in files]
        cams = [FrameCamera.from_meta(m) for m in metas]
        from app.pano.align import refine_poses
        cache_p = Path("C:/WorkBuddyShared/cache/aeropano_iter_cache") / f"{folder}_poses.npz"
        z = np.load(cache_p)
        # note: cached poses from before k2 may have k2=0; run refine fresh quickly via pipeline? Use refine directly
        cams, info = refine_poses(cams)
        rots = [c.R for c in cams]
        width = 3072
        canvas = full_canvas(width)
        tc = [warp_tiles_to_linear(m, cams[i], rots[i], canvas, power=3.0) for i, m in enumerate(metas)]
        alpha = fit_scalar_gains(tc, width, width // 2, exif_log_e=-exif_log_exposure(metas), prior_strength=1.2)
        gm, pdims = build_smooth_gain_maps(tc, width, width // 2, alpha, n_iter=4, sigma_rel=0.05, strength=0.85)
        # apply gm to linear tiles once for seam finding & blending
        for i in range(len(tc)):
            for t in tc[i]:
                from tests.iter_rounds import slice_probe_gain
                gt = slice_probe_gain(gm[i], width, width // 2, t)
                t.lin *= gt[..., None] if gt.ndim == 2 else gt
        low_tc = []
        for i, tiles in enumerate(tc):
            low_tc.append([(t.x0, t.x1, t.y0, t.y1, np.clip(np.rint(linear_to_srgb(t.lin)), 0, 255).astype(np.uint8), t.valid) for t in tiles])
        for finder in ["GC", "DP", "VORONOI"]:
            owner, (lw, lh), t_seam = seam_owner_low(low_tc, canvas, 1280, finder)
            for sig in [2.0, 5.0]:
                w_list = weights_from_owner(owner, canvas, len(tc), sigma_px=sig)
                t0 = time.time()
                res, cov = render_mb_seams(tc, canvas, w_list, None)
                srgb_filled = fill_panorama_holes(res, cov)
                u8 = np.clip(np.rint(srgb_filled), 0, 255).astype(np.uint8)
                dt = time.time() - t0
                sky = sky_blockiness(u8)
                p = ROOT / "tests" / f"_seam_{finder}_s{int(sig)}.jpg"
                Image.fromarray(u8).save(p, quality=93)
                sm = Image.fromarray(u8); sm.thumbnail((1200, 600), Image.LANCZOS)
                sm.save(str(p).replace(".jpg", "_small.jpg"), quality=90)
                # save a crop of buildings at center-left (x 800..1800, y 800..1300)
                Image.fromarray(u8[850:1250, 800:1800]).save(str(p).replace(".jpg", "_bldg.png"))
                print(f"{finder} sig={sig}: seam_s={t_seam:.2f}s render_s={dt:.2f}s sky={sky}", flush=True)
    print("done")
