"""Round-1 iterative benchmark: exposure & colour equalisation candidates.

Compares candidates on identical warped probe + full-resolution stream render for:
  * real Desktop sets: overlap EV / chroma residuals, sky blockiness, time, memory
  * synthetic set with ground truth: PSNR, SSIM, alignment shift
"""
from __future__ import annotations

import gc
import json
import math
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.pano.align import refine_poses
from app.pano.blend import (accumulate_probe_maps, build_smooth_gain_maps,
                            exif_log_exposure, fill_panorama_holes, fit_scalar_gains)
from app.pano.camera import FrameCamera
from app.pano.color import linear_to_srgb, linear_to_srgb_inplace, srgb_to_linear
from app.pano.geometry import full_canvas, warp_tiles_to_linear
from app.pano.metadata import load_frame, read_frame_meta
from tests.quality_metrics import (accumulate_rgb_probe, overlap_consistency,
                                   sky_blockiness)

CACHE_DIR = Path("C:/WorkBuddyShared/cache/aeropano_iter_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
DESKTOP = Path(r"C:\Users\Administrator\Desktop\PANORAMA")


def peak_working_set_mb() -> float:
    import ctypes
    import ctypes.wintypes as wt

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    psapi = ctypes.windll.psapi
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wt.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PMC), wt.DWORD]
    c = PMC()
    c.cb = ctypes.sizeof(PMC)
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize / 1048576.0


def load_real_set(folder_name: str):
    d = DESKTOP / folder_name
    files = sorted([os.path.join(str(d), f) for f in os.listdir(d) if f.lower().endswith(".jpg")])
    metas = [m for m in (read_frame_meta(f) for f in files) if m.has_gimbal]
    cams = [FrameCamera.from_meta(m) for m in metas]
    cache_p = CACHE_DIR / f"{folder_name}_poses.npz"
    if cache_p.exists():
        z = np.load(cache_p)
        cams = [c.clone(R=z["R"][i], focal=float(z["focal"][i]), k1=float(z["k1"][i]), k2=float(z["k2"][i]) if "k2" in z.files else 0.0) for i, c in enumerate(cams)]
        return metas, cams, {"refined": True, "cached": True}
    t0 = time.time()
    cams, info = refine_poses(cams)
    info["seconds"] = round(time.time() - t0, 2)
    np.savez(cache_p, R=np.stack([c.R for c in cams]), focal=np.array([c.focal for c in cams]),
             k1=np.array([c.k1 for c in cams]), k2=np.array([c.k2 for c in cams]))
    return metas, cams, info


# ---------------------------------------------------------------------------
# Gain candidate helpers
# ---------------------------------------------------------------------------

def fit_alpha_lum(rgb_wmean, wsum, cov, logE, prior_strength=1.5):
    n = rgb_wmean.shape[0]
    lum = 0.2126 * rgb_wmean[..., 0] + 0.7152 * rgb_wmean[..., 1] + 0.0722 * rgb_wmean[..., 2]
    masks = (wsum > 0.02) & (cov > 0.5)
    lums = np.zeros_like(lum)
    for i in range(n):
        m = masks[i]
        lums[i][m] = np.log(np.maximum(lum[i][m] / np.maximum(wsum[i][m], 1e-6), 1.0))
    rng = np.random.default_rng(0)
    rows, rhs = [], []
    for i in range(n):
        for j in range(i + 1, n):
            ov = masks[i] & masks[j]
            if int(ov.sum()) < 25:
                continue
            ii, jj = np.where(ov)
            if len(ii) > 500:
                k = rng.choice(len(ii), 500, replace=False)
                ii, jj = ii[k], jj[k]
            diff = lums[j][ii, jj] - lums[i][ii, jj]
            keep = np.abs(diff) < 2.5
            ii, jj, diff = ii[keep], jj[keep], diff[keep]
            if len(ii) < 15:
                continue
            E = np.zeros((len(ii), n)); E[:, i] = 1.0; E[:, j] = -1.0
            rows.append(E); rhs.append(diff)
    A = np.vstack(rows); b = np.concatenate(rhs)
    mA = len(b)
    P = np.eye(n) / prior_strength
    Af = np.vstack([A, P, np.ones((1, n)) * 10.0])
    bf = np.concatenate([b, np.asarray(logE, dtype=float) / prior_strength, [0.0]])
    x = np.zeros(n)
    for _ in range(5):
        W = np.ones(len(bf))
        r = A @ x - b
        sc = max(0.06, float(np.median(np.abs(r - np.median(r))) * 1.4826))
        u = np.abs(r) / (2.0 * sc)
        W[:mA] = np.where(u <= 1.0, 1.0, 1.0 / np.maximum(u, 1e-6))
        WA = Af * W[:, None]
        x = np.linalg.solve(WA.T @ WA + np.eye(n) * 1e-9, WA.T @ (bf * W))
    return np.clip(x, -2.0, 2.0)


def smooth_maps_lum(rgb_wmean, wsum, cov, alpha, n_iter=3, sigma_rel=0.05, strength=0.7):
    n, ph, pw, _ = rgb_wmean.shape
    lum = 0.2126 * rgb_wmean[..., 0] + 0.7152 * rgb_wmean[..., 1] + 0.0722 * rgb_wmean[..., 2]
    a = np.asarray(alpha, dtype=np.float32)
    w_box = max(3, int(round(math.sqrt(4.0 * (sigma_rel * pw) ** 2 + 1.0))) | 1)

    def box3(arr):
        for _ in range(3):
            arr = cv2.blur(arr, (w_box, w_box), borderType=cv2.BORDER_REPLICATE)
        return arr

    def bv(arr, wgt):
        return box3(arr * wgt) / np.maximum(box3(wgt), 1e-6)

    maps = []
    for i in range(n):
        m = (wsum[i] > 1e-3) & (cov[i] > 0.4)
        lv = np.zeros((ph, pw), np.float32)
        lv[m] = np.log(np.maximum(lum[i][m] * a[i] / np.maximum(wsum[i][m], 1e-6), 1.0))
        maps.append((lv, wsum[i], m))
    sum_wp = sum(m[1] * m[2] for m in maps)
    ovs = [(m[2] & ((sum_wp - m[1] * m[2]) > 0.04)).astype(np.float32) for m in maps]
    log_g = [np.zeros((ph, pw), np.float32) for _ in range(n)]
    for _ in range(n_iter):
        num = np.zeros((ph, pw), np.float32); den = np.zeros((ph, pw), np.float32)
        for i in range(n):
            lv, wp, m = maps[i]
            wf = wp * m
            num += (lv + log_g[i]) * wf; den += wf
        ref = np.zeros_like(num); ok = den > 1e-4
        ref[ok] = num[ok] / den[ok]
        for i in range(n):
            log_g[i] = np.clip(log_g[i] + strength * bv(ref - (maps[i][0] + log_g[i]), ovs[i]), -0.9, 0.9)
    return [np.exp(log_g[i]).astype(np.float32) * float(a[i]) for i in range(n)]


def smooth_maps_rgb(rgb_wmean, wsum, cov, alpha3, n_iter=3, sigma_rel=0.06, strength=0.7):
    n, ph, pw, _ = rgb_wmean.shape
    a3 = alpha3 if np.ndim(alpha3) == 2 else np.repeat(np.asarray(alpha3, dtype=np.float32)[:, None], 3, axis=1)
    w_box = max(3, int(round(math.sqrt(4.0 * (sigma_rel * pw) ** 2 + 1.0))) | 1)

    def box3(arr):
        for _ in range(3):
            arr = cv2.blur(arr, (w_box, w_box), borderType=cv2.BORDER_REPLICATE)
        return arr

    def bv(arr, wgt):
        return box3(arr * wgt[..., None]) / np.maximum(box3(wgt)[..., None], 1e-6)

    maps = []
    for i in range(n):
        m = (wsum[i] > 1e-3) & (cov[i] > 0.4)
        lv = np.zeros((ph, pw, 3), np.float32)
        lv[m] = np.log(np.maximum(rgb_wmean[i][m] * a3[i][None, :] / np.maximum(wsum[i][m][:, None], 1e-6), 1.0))
        maps.append((lv, wsum[i], m))
    sum_wp = sum(m[1] * m[2] for m in maps)
    ovs = [(m[2] & ((sum_wp - m[1] * m[2]) > 0.04)).astype(np.float32) for m in maps]
    log_g = [np.zeros((ph, pw, 3), np.float32) for _ in range(n)]
    for _ in range(n_iter):
        num = np.zeros((ph, pw, 3), np.float32); den = np.zeros((ph, pw), np.float32)
        for i in range(n):
            lv, wp, m = maps[i]
            wf = wp * m
            num += (lv + log_g[i]) * wf[..., None]; den += wf
        ref = np.zeros_like(num); ok = den > 1e-4
        ref[ok] = num[ok] / den[ok][:, None]
        for i in range(n):
            log_g[i] = np.clip(log_g[i] + strength * bv(ref - (maps[i][0] + log_g[i]), ovs[i]), -1.0, 1.0)
    return [np.exp(log_g[i]).astype(np.float32) * a3[i][None, None, :] for i in range(n)]


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

def render_from_fn(metas, cams, canvas, gain_fn, fill=True):
    """Render full stream with gain_fn(i, tile) returning multiplicative factor for tile lin."""
    from app.pano.geometry import warp_tiles_to_linear

    W, H = canvas.width, canvas.height
    acc = np.zeros((H, W, 3), np.float32)
    accw = np.zeros((H, W), np.float32)
    cov = np.zeros((H, W), np.float32)
    for i, m in enumerate(metas):
        tiles = warp_tiles_to_linear(m, cams[i], cams[i].R, canvas, power=3.0)
        for t in tiles:
            sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
            f = gain_fn(i, t)
            lin = t.lin * (f[..., None] if np.ndim(f) == 2 else f) if np.ndim(f) > 0 else t.lin * f
            img = linear_to_srgb_inplace(lin)
            wt = t.weight
            acc[sl] += img * wt[..., None]
            accw[sl] += wt
            cov[sl] = np.maximum(cov[sl], t.valid.astype(np.float32))
        del tiles
    out = np.zeros_like(acc)
    ok = (accw > 1e-6) & (cov > 0)
    out[ok] = acc[ok] / accw[ok, None]
    del acc
    if fill:
        out = fill_panorama_holes(out, cov)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8), out


def slice_probe_gain(gmap, W, H, t):
    ph, pw = gmap.shape[:2]
    ux0 = (t.x0 + 0.5) * pw / W - 0.5
    uy0 = (t.y0 + 0.5) * ph / H - 0.5
    ux1 = (t.x1 - 0.5) * pw / W - 0.5
    uy1 = (t.y1 - 0.5) * ph / H - 0.5
    pad = 2
    px0, px1 = max(0, int(math.floor(ux0)) - pad), min(pw, int(math.ceil(ux1)) + pad)
    py0, py1 = max(0, int(math.floor(uy0)) - pad), min(ph, int(math.ceil(uy1)) + pad)
    return cv2.resize(gmap[py0:py1, px0:px1], (t.x1 - t.x0, t.y1 - t.y0), interpolation=cv2.INTER_LINEAR)


def make_gain_fn(gm, probe_dims, canvas_dims):
    pw, ph = probe_dims
    cw, ch = canvas_dims
    cache_w = {}
    # precompute full-res gain per frame lazily inside loop and discard after? render_from_fn loops frames in order -> closure tracks current i
    cur = {"i": -1, "full": None}

    def fn(i, t):
        if cur["i"] != i:
            cur["full"] = cv2.resize(gm[i], (cw, ch), interpolation=cv2.INTER_LINEAR)
            cur["i"] = i
        return cur["full"][t.y0:t.y1, t.x0:t.x1]

    return fn


# ---------------------------------------------------------------------------
# OpenCV block gain compensator -> effective linear gain maps on probe
# ---------------------------------------------------------------------------

def cv_blocks_gain_map(metas, cams, rots, probe_canvas, mode="gain_blocks", block_size=64, nr_feeds=2):
    from app.pano.metadata import load_frame
    from app.pano.geometry import frame_span, bbox_rects

    Wp, Hp = probe_canvas.width, probe_canvas.height
    imgs, masks, corners, meta = [], [], [], []
    orig_lin_pieces = []
    for i, m in enumerate(metas):
        fov_h = 2.0 * math.atan(cams[i].width / (2.0 * cams[i].focal))
        tw = max(64, int(math.ceil(Wp * (fov_h / max(1e-6, probe_canvas.lon_span)) * 1.05)))
        img_u8, scale = load_frame(m.path, cams[i].width, target_w=tw)
        cs = cams[i].scaled(scale)
        R32 = np.asarray(rots[i], dtype=np.float32)
        for (x0, x1, y0, y1) in bbox_rects(frame_span(cams[i]), probe_canvas):
            xs = np.arange(x0, x1, dtype=np.float32) + 0.5
            ys = np.arange(y0, y1, dtype=np.float32) + 0.5
            lon = np.float32(probe_canvas.lon_left) + xs[None, :] * np.float32(probe_canvas.lon_span / Wp)
            lat = np.float32(probe_canvas.lat_top) - ys[:, None] * np.float32(probe_canvas.lat_span / Hp)
            cl = np.cos(lat)
            dw = np.stack([cl * np.sin(lon), np.sin(lat) + np.zeros_like(lon), cl * np.cos(lon)], axis=-1).astype(np.float32)
            dc = dw @ R32.T
            z = dc[..., 2]; zs = np.where(z > 1e-6, z, 1.0)
            u = cs.cx + cs.focal * dc[..., 0] / zs; v = cs.cy + cs.focal * dc[..., 1] / zs
            valid = (z > 1e-6) & (u >= 1) & (u <= cs.width - 2) & (v >= 1) & (v <= cs.height - 2)
            if valid.sum() < 64:
                continue
            rgb = cv2.remap(img_u8, np.ascontiguousarray(u, np.float32), np.ascontiguousarray(v, np.float32), cv2.INTER_LINEAR)
            msk = valid.astype(np.uint8) * 255
            imgs.append(rgb); masks.append(msk); corners.append((x0, y0))
            meta.append((i, x0, x1, y0, y1))
            orig_lin_pieces.append(srgb_to_linear(rgb))
        del img_u8

    t0 = time.time()
    work = [im.copy() for im in imgs]
    if mode == "gain_blocks":
        ec = cv2.detail.BlocksGainCompensator(block_size, block_size, nr_feeds)
    elif mode == "channel_blocks":
        ec = cv2.detail.BlocksChannelsCompensator(block_size, block_size, nr_feeds)
    else:
        ec = cv2.detail.ExposureCompensator_createDefault(cv2.detail.ExposureCompensator_GAIN)
    ec.feed(corners, work, masks)
    for i in range(len(work)):
        ec.apply(i, corners[i], work[i], masks[i])
    dt = time.time() - t0

    # effective linear multiplicative factor = lin(compensated sRGB) / max(lin(orig sRGB), eps), averaged per frame on probe
    num = np.zeros((len(metas), Hp, Wp, 3), np.float32)
    den = np.zeros((len(metas), Hp, Wp), np.float32)
    cnt = np.zeros((len(metas), Hp, Wp), np.float32)
    for (i, x0, x1, y0, y1), wc, ol in zip(meta, work, orig_lin_pieces):
        lin_w = srgb_to_linear(wc.astype(np.float32))
        factor = np.clip(lin_w / np.maximum(ol, 1.0), 0.05, 20.0)
        num[i, y0:y1, x0:x1] += factor
        cnt[i, y0:y1, x0:x1] += 1.0
    gm = []
    for i in range(len(metas)):
        g = num[i] / np.maximum(cnt[i][:, :, None], 1.0)
        # fill gaps by normalized blur
        m = (cnt[i] > 0).astype(np.float32)
        k = max(3, int(round(6)) | 1)
        for c in range(3):
            b = cv2.blur(g[..., c] * m, (k, k)) / np.maximum(cv2.blur(m, (k, k)), 1e-4)
            g[..., c] = np.where(m > 0, g[..., c], b)
        g = np.clip(g, 0.05, 20.0)
        gm.append(g.astype(np.float32) if mode != "gain_blocks" and mode != "gain" else g[..., 0].astype(np.float32))
    return gm, (Wp, Hp), dt


def run_round1_real(width=3072):
    results = []
    for folder in ["100_0640", "100_0639", "100_0630"]:
        metas, cams, info = load_real_set(folder)
        rots = [c.R for c in cams]
        canvas = full_canvas(width)
        pc = canvas.at_width(768)
        probe_tiles = [warp_tiles_to_linear(m, cams[i], rots[i], pc, power=3.0) for i, m in enumerate(metas)]
        rgb_w, wsum, cov = accumulate_rgb_probe(probe_tiles, pc.width, pc.height, pc.width, pc.height)
        rgb_wmean = np.where(wsum[..., None] > 1e-6, rgb_w / np.maximum(wsum[..., None], 1e-6), 0.0)
        lum_stat = (pc.width, pc.height), (rgb_w, wsum, cov)
        logE = exif_log_exposure(metas)

        # precompute scalar alpha for a few priors
        alpha_15 = fit_alpha_lum(rgb_wmean, wsum, cov, -logE, prior_strength=1.5)
        alpha_08 = fit_alpha_lum(rgb_wmean, wsum, cov, -logE, prior_strength=0.8)

        # fit per channel R, G, B independently:
        a_rgb = np.zeros((len(metas), 3))
        for ch in range(3):
            rc = rgb_wmean[..., ch:ch + 1].copy()
            a_ch = fit_alpha_lum_channel(rgb_wmean[..., ch], wsum, cov, -logE, 1.5)
            a_rgb[:, ch] = a_ch

        gm_a2 = smooth_maps_lum(rgb_wmean, wsum, cov, alpha_15, n_iter=3, sigma_rel=0.05, strength=0.7)
        gm_tight = smooth_maps_lum(rgb_wmean, wsum, cov, alpha_08, n_iter=4, sigma_rel=0.06, strength=0.8)
        gm_wide = smooth_maps_lum(rgb_wmean, wsum, cov, alpha_15, n_iter=4, sigma_rel=0.08, strength=0.8)
        gm_rgb = smooth_maps_rgb(rgb_wmean, wsum, cov, a_rgb, n_iter=3, sigma_rel=0.06, strength=0.7)

        cv_gb, pd_gb, t_gb = cv_blocks_gain_map(metas, cams, rots, pc, "gain_blocks", 64, 2)
        cv_cb, pd_cb, t_cb = cv_blocks_gain_map(metas, cams, rots, pc, "channel_blocks", 64, 2)
        print(f"[{folder}] cv times gain_blocks={t_gb:.2f}s channel_blocks={t_cb:.2f}s")

        cands = [
            ("00_exposure_none", ("scalar", np.zeros(len(metas))), 1.0),
            ("01_exif_only", ("scalar", -logE), 1.0),
            ("02_current_a15_gm3", ("maps", gm_a2), None),
            ("03_tight_prior08_gm4", ("maps", gm_tight), None),
            ("04_wide_sigma08_gm4", ("maps", gm_wide), None),
            ("05_per_channel_rgb", ("maps", gm_rgb), None),
            ("06_cv_gain_blocks64", ("maps", cv_gb), t_gb),
            ("07_cv_channel_blocks64", ("maps", cv_cb), t_cb),
        ]

        for name, spec, cv_t in cands:
            kind, payload = spec
            # overlap consistency evaluated on probe grid
            if kind == "scalar":
                alpha_v = payload
                gain_fn_probe = lambda i, a=alpha_v: float(math.exp(a[i]))
                probe_fn = lambda i, a=alpha_v: math.exp(a[i])
            else:
                probe_fn = lambda i, gm=payload: gm[i]
            ov = overlap_consistency(rgb_wmean, wsum, cov, probe_fn)
            if kind == "scalar":
                sa = payload
                full_gf = lambda i, t, sa=sa: math.exp(sa[i])
            else:
                full_gf = make_gain_fn(payload, (pc.width, pc.height), (width, width // 2))
            t0 = time.time()
            img_u8, _lin_unused = render_from_fn(metas, cams, canvas, full_gf, fill=True)
            dt = time.time() - t0
            sky = sky_blockiness(img_u8)
            mean_rgb = img_u8.reshape(-1, 3).mean(axis=0)
            rec = {
                "folder": folder, "candidate": name,
                **ov, **sky,
                "mean_rgb": [round(float(x), 1) for x in mean_rgb],
                "render_s": round(dt, 2),
                "cv_comp_s": round(cv_t, 2) if cv_t else None,
                "peak_mb": round(peak_working_set_mb()),
            }
            results.append(rec)
            print(f"  {folder} {name}: evMed={rec.get('ev_med_stops')} evP90={rec.get('ev_p90_stops')} chrMed={rec.get('chroma_med_pct')}% chrP90={rec.get('chroma_p90_pct')}% skyP95={sky['sky_blk_p95']} time={dt:.1f}s peak={rec['peak_mb']:.0f}MB")
        del probe_tiles
        gc.collect()
    return results


def fit_alpha_lum_channel(lum1d, wsum, cov, logE, prior_strength):
    n = lum1d.shape[0]
    masks = (wsum > 0.02) & (cov > 0.5)
    lums = np.zeros_like(lum1d)
    for i in range(n):
        m = masks[i]
        lums[i][m] = np.log(np.maximum(lum1d[i][m] / np.maximum(wsum[i][m], 1e-6), 1.0))
    rng = np.random.default_rng(0)
    rows, rhs = [], []
    for i in range(n):
        for j in range(i + 1, n):
            ov = masks[i] & masks[j]
            if int(ov.sum()) < 25:
                continue
            ii, jj = np.where(ov)
            if len(ii) > 500:
                k = rng.choice(len(ii), 500, replace=False)
                ii, jj = ii[k], jj[k]
            diff = lums[j][ii, jj] - lums[i][ii, jj]
            keep = np.abs(diff) < 2.5
            ii, jj, diff = ii[keep], jj[keep], diff[keep]
            if len(ii) < 15:
                continue
            E = np.zeros((len(ii), n)); E[:, i] = 1.0; E[:, j] = -1.0
            rows.append(E); rhs.append(diff)
    A = np.vstack(rows); b = np.concatenate(rhs)
    mA = len(b)
    Af = np.vstack([A, np.eye(n) / prior_strength, np.ones((1, n)) * 10.0])
    bf = np.concatenate([b, np.asarray(logE) / prior_strength, [0.0]])
    x = np.zeros(n)
    for _ in range(5):
        W = np.ones(len(bf))
        r = A @ x - b
        sc = max(0.06, float(np.median(np.abs(r - np.median(r))) * 1.4826))
        u = np.abs(r) / (2.0 * sc)
        W[:mA] = np.where(u <= 1.0, 1.0, 1.0 / np.maximum(u, 1e-6))
        WA = Af * W[:, None]
        x = np.linalg.solve(WA.T @ WA + np.eye(n) * 1e-9, WA.T @ (bf * W))
    return np.clip(x, -2.0, 2.0)


if __name__ == "__main__":
    out = run_round1_real(3072)
    p = ROOT / "docs" / "round1_results.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print("saved", p)
