"""Quantitative ghosting metrics for panorama blending.

Core idea ("edge contrast retention"): when multiple frames are averaged on
misaligned / parallax / moving edges, opposing gradients partially cancel and each
frame's step is diluted by its blend weight -> output gradient magnitude drops well
below the sharpest covering frame's gradient at that location. Single-owner seam
blending keeps edges from one frame, so output gradients stay close to the best
covering frame's gradient.

Also provides seam-edge crossing rate: fraction of seam boundary pixels that fall
on strong image edges (higher = seams cut through buildings/objects).
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from app.pano.color import linear_to_srgb
from app.pano.geometry import Canvas, warp_tiles_to_linear
from tests.quality_metrics import sky_blockiness


def grad_mag_u8(img_u8: np.ndarray) -> np.ndarray:
    g = cv2.cvtColor(img_u8, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) * 0.125
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) * 0.125
    return np.sqrt(gx * gx + gy * gy)


def overlap_gradient_reference(metas, cams, rotations, canvas: Canvas, alpha, gm) -> tuple[np.ndarray, np.ndarray]:
    """Compute max covering-frame gradient and overlap count on `canvas` with given gains."""
    H, W = canvas.height, canvas.width
    gmax = np.zeros((H, W), np.float32)
    cnt = np.zeros((H, W), np.uint8)
    ph, pw = (gm[0].shape if gm is not None else (0, 0))
    for i, m in enumerate(metas):
        tiles = warp_tiles_to_linear(m, cams[i], rotations[i], canvas, power=3.0)
        for t in tiles:
            lin = t.lin
            if gm is not None:
                yy = (np.arange(t.y0, t.y1) + 0.5) * ph / H - 0.5
                xx = (np.arange(t.x0, t.x1) + 0.5) * pw / W - 0.5
                mx = np.tile(xx.astype(np.float32), (len(yy), 1))
                my = np.repeat(yy.astype(np.float32)[:, None], len(xx), axis=1)
                gt = cv2.remap(gm[i], mx, my, cv2.INTER_LINEAR)
                lin = lin * gt[..., None]
            elif alpha is not None:
                lin = lin * np.float32(math.exp(float(alpha[i])))
            srgb = np.clip(np.rint(linear_to_srgb(lin)), 0, 255).astype(np.uint8)
            g = grad_mag_u8(srgb) * t.valid.astype(np.float32)
            sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
            gmax[sl] = np.maximum(gmax[sl], g)
            cnt[sl] += (t.valid > 0.5).astype(np.uint8)
    overlap = cnt >= 2
    return gmax, overlap


def edge_retention_metrics(img_u8: np.ndarray, gmax: np.ndarray, overlap: np.ndarray) -> dict:
    """Measure gradient retention on textured overlap pixels.

    Reports both exact-pixel ratio and a 3x3-neighborhood (±1 px position tolerant)
    ratio. The 3x3-tolerant metric isolates ghost smear (contrast dilution from
    averaging multiple frames) from tiny sub-pixel/parallax position offsets.
    """
    if img_u8.shape[:2] != gmax.shape:
        img_u8 = cv2.resize(img_u8, (gmax.shape[1], gmax.shape[0]), interpolation=cv2.INTER_AREA)
    g_out = grad_mag_u8(img_u8)
    tex = overlap & (gmax > 20.0)
    if int(tex.sum()) < 100:
        return {"edge_ret_med": None, "edge_contrast_loss_pct": None, "smear_loss_pct": None, "overlap_tex_px": int(tex.sum())}
    ratio = np.minimum(g_out[tex] / np.maximum(gmax[tex], 1e-3), 1.25)
    lost_frac = float(np.mean(np.maximum(0.0, 1.0 - ratio)))

    k3 = np.ones((3, 3), np.float32)
    g_out_d = cv2.dilate(g_out, k3)
    g_ref_d = cv2.dilate(gmax, k3)
    tex_d = overlap & (g_ref_d > 20.0)
    r_d = np.minimum(g_out_d[tex_d] / np.maximum(g_ref_d[tex_d], 1e-3), 1.25)
    smear_loss = float(np.mean(np.maximum(0.0, 1.0 - r_d)))

    return {
        "edge_ret_med": round(float(np.median(ratio)), 4),
        "edge_contrast_loss_pct": round(lost_frac * 100.0, 2),
        "smear_loss_pct": round(smear_loss * 100.0, 2),
        "edge_ret_dil_med": round(float(np.median(r_d)), 4),
        "overlap_tex_px": int(tex.sum()),
    }


def horizon_sharpness(img_u8: np.ndarray) -> dict:
    H, W = img_u8.shape[:2]
    band = img_u8[int((90 - 15) / 180 * H):int((90 + 15) / 180 * H)]
    g = cv2.cvtColor(band, cv2.COLOR_RGB2GRAY).astype(np.float32)
    mask = band.max(axis=2) < 245
    lap = cv2.Laplacian(g, cv2.CV_32F, ksize=3)
    return {"horizon_lapVar": round(float(lap[mask].var()), 1)}


def seam_edge_crossing(img_u8: np.ndarray, owner_full: np.ndarray, valid_cov: np.ndarray) -> dict:
    """Fraction of seam-line pixels that sit on strong image gradients (lower = seams avoid objects)."""
    g = grad_mag_u8(img_u8)
    o = owner_full
    edge = np.zeros_like(valid_cov, dtype=bool)
    edge[:, :-1] |= (o[:, :-1] != o[:, 1:]) & (o[:, :-1] >= 0) & (o[:, 1:] >= 0)
    edge[:-1, :] |= (o[:-1, :] != o[1:, :]) & (o[:-1, :] >= 0) & (o[1:, :] >= 0)
    edge &= valid_cov
    if int(edge.sum()) < 10:
        return {"seam_px": int(edge.sum()), "seam_edge_frac_gt20": None, "seam_edge_frac_gt40": None}
    vals = g[edge]
    return {
        "seam_px": int(edge.sum()),
        "seam_edge_frac_gt20": round(float((vals > 20).mean()), 4),
        "seam_edge_frac_gt40": round(float((vals > 40).mean()), 4),
    }
