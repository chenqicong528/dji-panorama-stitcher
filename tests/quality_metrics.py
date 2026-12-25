"""Reusable quantitative quality metrics for panorama stitching iterations.

Provides:
  * SSIM (Gaussian window, standard 11x11 sigma 1.5) on luminance
  * overlap exposure & colour consistency after gain compensation (in EV stops)
  * sky blockiness (neighbor 16x16 block mean jumps, sRGB levels)
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from app.pano.geometry import LTile


def ssim_gray(a: np.ndarray, b: np.ndarray, max_val: float = 255.0) -> float:
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    mu1 = cv2.GaussianBlur(a, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(b, (11, 11), 1.5)
    s11 = cv2.GaussianBlur(a * a, (11, 11), 1.5) - mu1 * mu1
    s22 = cv2.GaussianBlur(b * b, (11, 11), 1.5) - mu2 * mu2
    s12 = cv2.GaussianBlur(a * b, (11, 11), 1.5) - mu1 * mu2
    c1 = (0.01 * max_val) ** 2
    c2 = (0.03 * max_val) ** 2
    m = ((2 * mu1 * mu2 + c1) * (2 * s12 + c2)) / ((mu1 * mu1 + mu2 * mu2 + c1) * (s11 + s22 + c2))
    return float(m.mean())


def accumulate_rgb_probe(tiles_list: list[list[LTile]], canvas_w: int, canvas_h: int, pw: int, ph: int):
    """Accumulate weighted mean linear RGB (n,ph,pw,3), weight (n,ph,pw), cov (n,ph,pw)."""
    n = len(tiles_list)
    rgb_all = np.zeros((n, ph, pw, 3), np.float32)
    w_all = np.zeros((n, ph, pw), np.float32)
    c_all = np.zeros((n, ph, pw), np.float32)
    for i, tiles in enumerate(tiles_list):
        rgb = np.zeros((ph, pw, 3), np.float32)
        wsum = np.zeros((ph, pw), np.float32)
        cov = np.zeros((ph, pw), np.float32)
        for t in tiles:
            dx0 = max(0, int(round(t.x0 * pw / canvas_w)))
            dx1 = min(pw, int(round(t.x1 * pw / canvas_w)))
            dy0 = max(0, int(round(t.y0 * ph / canvas_h)))
            dy1 = min(ph, int(round(t.y1 * ph / canvas_h)))
            if dx1 <= dx0 or dy1 <= dy0:
                continue
            sx0 = max(0, int(round(dx0 * canvas_w / pw)) - t.x0)
            sx1 = min(t.x1 - t.x0, int(round(dx1 * canvas_w / pw)) - t.x0)
            sy0 = max(0, int(round(dy0 * canvas_h / ph)) - t.y0)
            sy1 = min(t.y1 - t.y0, int(round(dy1 * canvas_h / ph)) - t.y0)
            if sx1 <= sx0 or sy1 <= sy0:
                continue
            tw, th = dx1 - dx0, dy1 - dy0
            wt = t.weight[sy0:sy1, sx0:sx1].astype(np.float32)
            w_s = cv2.resize(wt, (tw, th), interpolation=cv2.INTER_AREA)
            rgb_s = cv2.resize(t.lin[sy0:sy1, sx0:sx1] * wt[..., None], (tw, th), interpolation=cv2.INTER_AREA)
            c_s = cv2.resize(t.valid[sy0:sy1, sx0:sx1].astype(np.float32), (tw, th), interpolation=cv2.INTER_AREA)
            rgb[dy0:dy1, dx0:dx1] += rgb_s
            wsum[dy0:dy1, dx0:dx1] += w_s
            cov[dy0:dy1, dx0:dx1] = np.maximum(cov[dy0:dy1, dx0:dx1], c_s)
        rgb_all[i] = rgb
        w_all[i] = wsum
        c_all[i] = cov
    return rgb_all, w_all, c_all


def overlap_consistency(rgb_wmean: np.ndarray, wsum: np.ndarray, cov: np.ndarray,
                        gain_per_pixel_fn, label: str = "") -> dict:
    """Measure pairwise overlap differences after applying gains.

    gain_per_pixel_fn(i, mask_i) -> (3,) scalar/RGB factor or (ph,pw) / (ph,pw,3) array for frame i.
    Returns median / P90 luminance difference in EV stops (log2 ratio) and chroma ratio difference %.
    """
    n = rgb_wmean.shape[0]
    lum = 0.2126 * rgb_wmean[..., 0] + 0.7152 * rgb_wmean[..., 1] + 0.0722 * rgb_wmean[..., 2]
    ev_diffs = []
    chroma_diffs = []
    rng = np.random.default_rng(123)

    def mul_into(rc, g, ii, jj):
        if np.ndim(g) == 0:
            return rc * float(g)
        ga = np.asarray(g)
        if ga.ndim == 2:
            return rc * ga[ii, jj, None]
        if ga.ndim == 3:
            return rc * ga[ii, jj, :]
        raise ValueError("unsupported gain array shape")

    for i in range(n):
        for j in range(i + 1, n):
            ov = (wsum[i] > 0.02) & (wsum[j] > 0.02) & (cov[i] > 0.5) & (cov[j] > 0.5)
            if int(ov.sum()) < 20:
                continue
            ii, jj = np.where(ov)
            if len(ii) > 350:
                k = rng.choice(len(ii), 350, replace=False)
                ii, jj = ii[k], jj[k]
            ri = mul_into(rgb_wmean[i, ii, jj].copy(), gain_per_pixel_fn(i), ii, jj)
            rj = mul_into(rgb_wmean[j, ii, jj].copy(), gain_per_pixel_fn(j), ii, jj)
            li = 0.2126 * ri[:, 0] + 0.7152 * ri[:, 1] + 0.0722 * ri[:, 2]
            lj = 0.2126 * rj[:, 0] + 0.7152 * rj[:, 1] + 0.0722 * rj[:, 2]
            good = (li > 1.0) & (lj > 1.0)
            if good.sum() < 15:
                continue
            li, lj, ri, rj = li[good], lj[good], ri[good], rj[good]
            ev = np.abs(np.log(li / lj)) / math.log(2.0)
            ev_diffs.append(ev)
            cr1 = np.abs(np.log(np.maximum(ri[:, 0], 1.0) / np.maximum(ri[:, 1], 1.0)) -
                         np.log(np.maximum(rj[:, 0], 1.0) / np.maximum(rj[:, 1], 1.0)))
            cb1 = np.abs(np.log(np.maximum(ri[:, 2], 1.0) / np.maximum(ri[:, 1], 1.0)) -
                         np.log(np.maximum(rj[:, 2], 1.0) / np.maximum(rj[:, 1], 1.0)))
            chroma_diffs.append((cr1 + cb1) * 0.5)

    if not ev_diffs:
        return {"ev_med_stops": None}
    ev_all = np.concatenate(ev_diffs)
    ch_all = np.concatenate(chroma_diffs)
    return {
        "ev_med_stops": round(float(np.median(ev_all)), 4),
        "ev_p90_stops": round(float(np.percentile(ev_all, 90)), 4),
        "chroma_med_pct": round(float((math.exp(float(np.median(ch_all))) - 1.0) * 100.0), 2),
        "chroma_p90_pct": round(float((math.exp(float(np.percentile(ch_all, 90))) - 1.0) * 100.0), 2),
    }


def sky_blockiness(img_u8: np.ndarray) -> dict:
    """Measure 16x16 neighbor block mean jumps in the sky band (lat 28..72 deg)."""
    H, W = img_u8.shape[:2]
    r0 = int((90.0 - 72.0) / 180.0 * H)
    r1 = int((90.0 - 28.0) / 180.0 * H)
    band = img_u8[r0:r1].astype(np.float32)
    lum = 0.2126 * band[..., 0] + 0.7152 * band[..., 1] + 0.0722 * band[..., 2]
    # trim rows to multiple of 16
    h16 = (lum.shape[0] // 16) * 16
    w16 = (lum.shape[1] // 16) * 16
    b = lum[:h16, :w16].reshape(h16 // 16, 16, w16 // 16, 16).mean(axis=(1, 3))
    # exclude very bright sun-glare blocks (mean > 245)
    dx = np.abs(b[:, 1:] - b[:, :-1])
    dx_ok = (b[:, 1:] <= 245) & (b[:, :-1] <= 245)
    dv = np.abs(b[1:, :] - b[:-1, :])
    dv_ok = (b[1:, :] <= 245) & (b[:-1, :] <= 245)
    jumps = np.concatenate([dx[dx_ok], dv[dv_ok]])
    return {
        "sky_blk_med": round(float(np.median(jumps)), 3),
        "sky_blk_p95": round(float(np.percentile(jumps, 95)), 3),
    }
