"""Exposure / color equalisation in linear light, smooth blending and hole filling.

Design notes (tuned on real DJI Sphere sets, FC3682 / Mavic class):
  * DJI pano frames can vary by 1-2 stops between directions because the camera
    uses auto exposure towards/away from the sun.
  * DJI JPEGs already correct most lens vignetting in-camera, so residual
    brightness differences are both per-frame exposure offsets AND smooth
    spatial gradients (sky halo, residual shading).  A single scalar gain per
    frame leaves patches; narrow multiband masks leave rectangular seams in sky.
  * Therefore we:
      1. fit robust per-frame log gains in linear light (with an EXIF shutter*ISO
         prior), then refine a *smooth* spatial gain field per frame by iterative
         Gaussian filtering of log-luminance residuals (detail is never blurred);
      2. apply the gains in linear light, convert to sRGB with the precise 8193-entry
         LUT (banding-free), and blend with "seam" mode (default): DpSeamFinder COLOR
         places seams in minimum-difference regions (OpenStitching default, ~4.6s on
         1536 canvas and cuts strong edges on only ~4.6% of seam pixels -- much faster
         and cleaner than OpenCV GraphCut on spherical multi-ring overlaps), and
         pixels outside a narrow seam feather band come from ONE single frame so
         parallax / moving-object ghosting cannot be averaged into translucent copies;
      3. "multiband" (Laplacian pyramid on seam ownership), "smooth" (pure multi-frame
         angular weights -- ghost-prone) and "linear" (fast scalar-weight blend) remain
         selectable for special cases.
"""
from __future__ import annotations

import math
import os

import cv2
import numpy as np

from .color import linear_to_srgb
from .common import Cancelled
from .geometry import LTile

__all__ = [
    "Cancelled", "exif_log_exposure", "fit_scalar_gains", "build_smooth_gain_maps",
    "render_smooth", "render_seam", "render_seam_from_warper", "compute_seam_ownership",
    "render_multiband_gc", "fill_holes",
    "fill_panorama_holes", "accumulate_probe_maps", "render_smooth_from_warper",
]


def exif_log_exposure(metas) -> np.ndarray:
    """Natural log of relative exposure ``shutter * ISO / f-number^2`` (mean-removed)."""
    vals = []
    for m in metas:
        e = m.exif or {}
        et = e.get("exposure_time") or 0.0
        iso = e.get("iso") or 100.0
        fn = e.get("fnumber") or 2.8
        if et <= 0:
            vals.append(0.0)
        else:
            vals.append(math.log(max(1e-9, et * iso / (fn * fn))))
    arr = np.array(vals, dtype=np.float64)
    arr -= arr.mean()
    return arr


# ---------------------------------------------------------------------------
# Scalar log-gain fitting (IRLS with EXIF prior)
# ---------------------------------------------------------------------------

def accumulate_probe_maps(tiles_list, canvas_w: int, canvas_h: int, pw: int, ph: int):
    """Accumulate luminance / weight / coverage on probe grid (small arrays only)."""
    n = len(tiles_list)
    lum_all = np.zeros((n, ph, pw), np.float32)
    w_all = np.zeros((n, ph, pw), np.float32)
    c_all = np.zeros((n, ph, pw), np.float32)
    for i, tiles in enumerate(tiles_list):
        lum = np.zeros((ph, pw), np.float32)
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
            w_tile = t.weight[sy0:sy1, sx0:sx1]
            l_tile = (0.2126 * t.lin[sy0:sy1, sx0:sx1, 0] + 0.7152 * t.lin[sy0:sy1, sx0:sx1, 1] + 0.0722 * t.lin[sy0:sy1, sx0:sx1, 2]) * w_tile
            # accumulate weighted luminance and weight so lum/wsum == weighted mean luminance
            lum[dy0:dy1, dx0:dx1] += cv2.resize(l_tile.astype(np.float32), (tw, th), interpolation=cv2.INTER_AREA)
            wsum[dy0:dy1, dx0:dx1] += cv2.resize(w_tile.astype(np.float32), (tw, th), interpolation=cv2.INTER_AREA)
            cov[dy0:dy1, dx0:dx1] = np.maximum(cov[dy0:dy1, dx0:dx1],
                                               cv2.resize(t.valid[sy0:sy1, sx0:sx1].astype(np.float32), (tw, th), interpolation=cv2.INTER_AREA))
        lum_all[i] = lum; w_all[i] = wsum; c_all[i] = cov
    return lum_all, w_all, c_all


def fit_scalar_gains(tiles_list: list[list[LTile]], canvas_w: int, canvas_h: int,
                     exif_log_e: np.ndarray | None = None, prior_strength: float = 1.5,
                     probe_stats=None, probe_dims=None) -> np.ndarray:
    """Fit per-frame log gains in linear light from overlap log-luminance."""
    n = len(probe_stats[0]) if probe_stats is not None else len(tiles_list)
    if probe_stats is not None and probe_dims is not None:
        lum, wsum, cov = probe_stats
    else:
        pw = min(1024, max(240, canvas_w // 4))
        ph = max(120, pw // 2)
        lum, wsum, cov = accumulate_probe_maps(tiles_list, canvas_w, canvas_h, pw, ph)
    lums = np.zeros_like(lum)
    masks = (wsum > 0.05) & (cov > 0.5)
    for i in range(n):
        m = masks[i]
        lums[i][m] = np.log(np.maximum(lum[i][m] / np.maximum(wsum[i][m], 1e-6), 1.0))

    rng = np.random.default_rng(0)
    rows, rhs = [], []
    for i in range(n):
        for j in range(i + 1, n):
            ov = masks[i] & masks[j]
            if int(ov.sum()) < 30:
                continue
            ii, jj = np.where(ov)
            if len(ii) > 600:
                k = rng.choice(len(ii), 600, replace=False)
                ii, jj = ii[k], jj[k]
            diff = lums[j][ii, jj] - lums[i][ii, jj]
            keep = np.abs(diff) < 2.5
            ii, jj, diff = ii[keep], jj[keep], diff[keep]
            if len(ii) < 15:
                continue
            E = np.zeros((len(ii), n))
            E[:, i] = 1.0
            E[:, j] = -1.0
            rows.append(E)
            rhs.append(diff)
    prior = np.asarray(exif_log_e, dtype=float) if exif_log_e is not None and len(exif_log_e) == n else np.zeros(n)
    if not rows:
        return np.clip(-prior, -2.0, 2.0)

    A = np.vstack(rows); b = np.concatenate(rhs)
    mA = len(b)
    P = np.eye(n) / max(1e-3, prior_strength)
    Pb = prior / max(1e-3, prior_strength)
    gauge = np.ones((1, n)) * 10.0
    Af = np.vstack([A, P, gauge])
    bf = np.concatenate([b, Pb, [0.0]])
    x = np.zeros(n)
    for _ in range(5):
        Wt = np.ones(len(bf))
        r = A @ x - b
        sc = max(0.06, float(np.median(np.abs(r - np.median(r))) * 1.4826))
        u = np.abs(r) / (2.0 * sc)
        Wt[:mA] = np.where(u <= 1.0, 1.0, 1.0 / np.maximum(u, 1e-6))
        WA = Af * Wt[:, None]
        H_mat = WA.T @ WA + np.eye(Af.shape[1]) * 1e-9
        b_vec = WA.T @ (bf * Wt)
        x = np.linalg.solve(H_mat, b_vec)
    return np.clip(x, -2.0, 2.0)


def build_smooth_gain_maps(tiles_list: list[list[LTile]], canvas_w: int, canvas_h: int,
                           alpha: np.ndarray | None, n_iter: int = 3, sigma_rel: float = 0.05,
                           strength: float = 0.7, probe_w: int = 1024, probe_stats=None, probe_dims=None,
                           max_clip: float = 0.9, batch_blur=None):
    """Compute smooth multiplicative gain maps (probe resolution, linear light).

    Returns ``(gain_maps_list, (pw, ph))`` where each map is a 2D float32 array on
    a ``(ph, pw)`` grid covering the whole canvas, including ``exp(alpha_i)``.
    """
    n = len(probe_stats[0]) if probe_stats is not None else len(tiles_list)
    if probe_stats is not None and probe_dims is not None:
        lum, wsum, cov = probe_stats
        pw, ph = probe_dims
    else:
        pw = int(min(max(128, probe_w), max(128, canvas_w)))
        ph = max(64, int(round(pw * canvas_h / float(canvas_w))))
        lum, wsum, cov = accumulate_probe_maps(tiles_list, canvas_w, canvas_h, pw, ph)
    base = np.exp(np.asarray(alpha, dtype=np.float64)) if alpha is not None else np.ones(n, np.float64)
    base = base.astype(np.float32)
    maps = []
    for i in range(n):
        wp = wsum[i]
        m = (wp > 1e-3) & (cov[i] > 0.4)
        lv = np.zeros((ph, pw), np.float32)
        lv[m] = np.log(np.maximum((lum[i][m] * base[i]) / np.maximum(wp[m], 1e-6), 1.0))
        maps.append((lv, wp, m))

    log_g = [np.zeros((ph, pw), np.float32) for _ in range(n)]
    sigma = max(6.0, sigma_rel * pw)

    w_box = max(3, int(round(math.sqrt(4.0 * sigma * sigma + 1.0))) | 1)

    def _box3(a):
        out = a
        for _ in range(3):
            out = cv2.blur(out, (w_box, w_box), borderType=cv2.BORDER_REPLICATE)
        return out

    def blur_valid(arr, wgt):
        num = _box3(arr * wgt)
        den = _box3(wgt)
        return num / np.maximum(den, 1e-6)

    # Precompute per-frame fixed overlap mask with OTHER frames (never self-only)
    sum_wp = np.zeros((ph, pw), np.float32)
    for lv, wp, m in maps:
        sum_wp += wp * m
    overlaps = []
    for lv, wp, m in maps:
        other_w = sum_wp - wp * m
        overlaps.append((m & (other_w > 0.04)).astype(np.float32))

    ov_stack = np.stack(overlaps, axis=0) if batch_blur is not None else None
    for _ in range(max(0, int(n_iter))):
        num = np.zeros((ph, pw), np.float32)
        den = np.zeros((ph, pw), np.float32)
        for i in range(n):
            lv, wp, m = maps[i]
            w_fixed = wp * m
            num += (lv + log_g[i]) * w_fixed
            den += w_fixed
        ref_log = np.zeros_like(num)
        ok = den > 1e-4
        ref_log[ok] = num[ok] / den[ok]
        if batch_blur is not None:
            diffs = np.zeros((n, ph, pw), np.float32)
            for i in range(n):
                diffs[i] = ref_log - (maps[i][0] + log_g[i])
            num_b = batch_blur(diffs * ov_stack, sigma, 3)
            den_b = batch_blur(ov_stack, sigma, 3)
            corrs = num_b / np.maximum(den_b, 1e-6)
            for i in range(n):
                log_g[i] = np.clip(log_g[i] + strength * corrs[i], -max_clip, max_clip)
        else:
            for i in range(n):
                lv, wp, m = maps[i]
                ov = overlaps[i]
                diff = ref_log - (lv + log_g[i])
                corr = blur_valid(diff, ov)
                lg = log_g[i] + strength * corr
                lg = np.clip(lg, -max_clip, max_clip)
                log_g[i] = lg

    gm = [(np.exp(log_g[i]).astype(np.float32) * float(base[i])) for i in range(n)]
    return gm, (pw, ph)


def _tile_gain_slice(gmap: np.ndarray, cw: int, ch: int, t: LTile) -> np.ndarray:
    """Sample full-canvas-aligned probe gain map onto a tile with exact pixel-center remap.

    Using exact floating source coordinates avoids integer-crop offset errors (up to
    0.5 probe pixel) from resizing a rounded sub-box.
    """
    ph, pw = gmap.shape[:2]
    xs = (np.arange(t.x0, t.x1, dtype=np.float32) + 0.5) * (float(pw) / float(cw)) - 0.5
    ys = (np.arange(t.y0, t.y1, dtype=np.float32) + 0.5) * (float(ph) / float(ch)) - 0.5
    mx = np.broadcast_to(xs[None, :], (t.y1 - t.y0, t.x1 - t.x0)).copy()
    my = np.broadcast_to(ys[:, None], (t.y1 - t.y0, t.x1 - t.x0)).copy()
    return cv2.remap(gmap, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def render_smooth_from_warper(frame_warp_fn, canvas_w: int, canvas_h: int, n_frames: int,
                              scalar_alpha: np.ndarray | None = None, gain_maps=None,
                              cancel_cb=None, progress_cb=None) -> tuple[np.ndarray, np.ndarray]:
    """Stream per-frame linear tiles from ``frame_warp_fn(i)`` and blend immediately.

    Keeping only one frame's tiles in memory at a time cuts peak RAM by ~1 GB and
    overlaps projection with blending.
    """
    from .color import linear_to_srgb_inplace

    H, W = canvas_h, canvas_w
    acc = np.zeros((H, W, 3), np.float32)
    accw = np.zeros((H, W), np.float32)
    cov = np.zeros((H, W), np.float32)
    use_gm = gain_maps is not None
    for i in range(n_frames):
        if cancel_cb and cancel_cb():
            raise Cancelled()
        tiles = frame_warp_fn(i)
        scalar = math.exp(float(scalar_alpha[i])) if scalar_alpha is not None else 1.0
        for t in tiles:
            sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
            w = t.weight
            if use_gm:
                gt = _tile_gain_slice(gain_maps[i], W, H, t)
                t.lin *= gt[..., None]
            elif scalar != 1.0:
                t.lin *= np.float32(scalar)
            img = linear_to_srgb_inplace(t.lin)  # t.lin consumed in place
            img *= w[..., None]
            acc[sl] += img
            accw[sl] += w
            cov[sl] = np.maximum(cov[sl], t.valid)
            del img
        del tiles
        if progress_cb:
            progress_cb(i + 1, n_frames)

    out = np.zeros_like(acc)
    ok = (accw > 1e-6) & (cov > 0)
    out[ok] = acc[ok] / accw[ok, None]
    del acc
    return out, cov


def render_smooth(tiles_list: list[list[LTile]], canvas_w: int, canvas_h: int,
                  scalar_alpha: np.ndarray | None = None, gain_maps=None, probe_dims=None,
                  cancel_cb=None, progress_cb=None) -> tuple[np.ndarray, np.ndarray]:
    """Compatibility wrapper around render_smooth_from_warper (for tests)."""
    return render_smooth_from_warper(lambda i: tiles_list[i], canvas_w, canvas_h, len(tiles_list),
                                     scalar_alpha=scalar_alpha, gain_maps=gain_maps,
                                     cancel_cb=cancel_cb, progress_cb=progress_cb)


def compute_seam_ownership(metas, cams, rotations, canvas, scalar_alpha=None, gain_maps=None,
                           seam_width: int = 1536, seam_method: str = "contrast",
                           label_smooth_px: int = 5, contrast_smooth_px: float = 14.0,
                           contrast_ang_mix: float = 0.2, warp_fn=None,
                           cancel_cb=None) -> tuple[np.ndarray, str]:
    """Compute full-canvas single-owner labels (int32 frame index per pixel).

    Default method ``contrast`` (local-contrast-guided ownership): at each pixel
    prefers the covering frame with highest local luminance contrast (avoiding
    frames degraded by optical veiling glare / flare haze) and strongest angular
    center weight, smoothed spatially into coherent ownership regions so boundaries
    lie at natural haze/contrast edges instead of cutting buildings. Integer labels
    are cleaned with a label median filter (no label averaging) and upscaled with
    INTER_NEAREST. ``dp_color`` / ``dt_voronoi`` alternatives are kept for options.
    """
    from .geometry import warp_tiles_to_linear

    wfn = warp_fn or warp_tiles_to_linear
    H, W = canvas.height, canvas.width
    n = len(metas)
    alpha_v = np.asarray(scalar_alpha, dtype=float) if scalar_alpha is not None else None
    low_canvas = canvas.at_width(max(256, min(int(seam_width), W)))
    lw0, lh0 = low_canvas.width, low_canvas.height
    used_kind = seam_method

    if seam_method == "contrast":
        best_q = np.full((lh0, lw0), -1e9, np.float32)
        owner_low = np.full((lh0, lw0), -1, np.int32)
        sig_low = max(1.0, float(contrast_smooth_px) * (lw0 / float(max(1, W))))
        w_std = max(15, int(round(0.02 * lw0)) | 1)
        kern_shape = (w_std, w_std)
        for i in range(n):
            if cancel_cb and cancel_cb():
                raise Cancelled()
            tiles = wfn(metas[i], cams[i], rotations[i], low_canvas, power=3.0)
            lum_acc = np.zeros((lh0, lw0), np.float32)
            lum2_acc = np.zeros((lh0, lw0), np.float32)
            cnt_acc = np.zeros((lh0, lw0), np.float32)
            w_ang = np.zeros((lh0, lw0), np.float32)
            gm_low = cv2.resize(gain_maps[i], (lw0, lh0), interpolation=cv2.INTER_LINEAR) if gain_maps is not None else None
            a_i = math.exp(float(alpha_v[i])) if alpha_v is not None else 1.0
            for t in tiles:
                sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
                factor = gm_low[sl] if gm_low is not None else np.float32(a_i)
                srgb = linear_to_srgb(t.lin * (factor[..., None] if np.ndim(factor) == 2 else factor))
                gray = (0.2126 * srgb[..., 0] + 0.7152 * srgb[..., 1] + 0.0722 * srgb[..., 2]).astype(np.float32)
                vv = (t.valid > 0.5).astype(np.float32)
                lum_acc[sl] += gray * vv
                lum2_acc[sl] += (gray * gray) * vv
                cnt_acc[sl] += vv
                w_ang[sl] = np.maximum(w_ang[sl], np.where(t.valid > 0.5, t.weight, 0.0).astype(np.float32))
            valid_f = (cnt_acc > 0).astype(np.float32)
            s1 = cv2.boxFilter(lum_acc, -1, kern_shape, normalize=False)
            s2 = cv2.boxFilter(lum2_acc, -1, kern_shape, normalize=False)
            sw = cv2.boxFilter(valid_f, -1, kern_shape, normalize=False)
            lmean = s1 / np.maximum(sw, 1e-4)
            lvar = np.maximum(s2 / np.maximum(sw, 1e-4) - lmean * lmean, 0.0)
            loc_std = np.sqrt(lvar)
            q = np.log(loc_std + 6.0) + float(contrast_ang_mix) * np.log(np.maximum(w_ang, 1e-3))
            vb = cv2.GaussianBlur(valid_f, (0, 0), sigmaX=sig_low, sigmaY=sig_low)
            qb = cv2.GaussianBlur(q * valid_f, (0, 0), sigmaX=sig_low, sigmaY=sig_low) / np.maximum(vb, 1e-4)
            qf = np.where(valid_f > 0.5, qb, -1e9).astype(np.float32)
            better = (valid_f > 0.5) & (qf > best_q)
            best_q[better] = qf[better]
            owner_low[better] = i
            del tiles, gm_low, lum_acc, lum2_acc, cnt_acc, w_ang, q, qb, qf
        del best_q

    elif seam_method == "dt_voronoi":
        best_dt = np.zeros((lh0, lw0), np.float32)
        owner_low = np.full((lh0, lw0), -1, np.int32)
        for i in range(n):
            if cancel_cb and cancel_cb():
                raise Cancelled()
            tiles = wfn(metas[i], cams[i], rotations[i], low_canvas, power=3.0)
            vm_full = np.zeros((lh0, lw0), np.uint8)
            for t in tiles:
                sub = (t.valid > 0.5).astype(np.uint8)
                vs = vm_full[t.y0:t.y1, t.x0:t.x1]
                vm_full[t.y0:t.y1, t.x0:t.x1] = np.maximum(vs, sub)
            dt = cv2.distanceTransform(vm_full, cv2.DIST_L2, 5)
            better = (vm_full > 0) & (dt > best_dt)
            best_dt[better] = dt[better]
            owner_low[better] = i
            del tiles, vm_full, dt
        del best_dt
    else:
        imgs_f, masks_u, corners, fids = [], [], [], []
        best_w = np.zeros((lh0, lw0), np.float32)
        best_i = np.zeros((lh0, lw0), np.int32)
        kern = np.ones((3, 3), np.uint8)

        for i in range(n):
            if cancel_cb and cancel_cb():
                raise Cancelled()
            tiles = wfn(metas[i], cams[i], rotations[i], low_canvas, power=3.0)
            gm_low = cv2.resize(gain_maps[i], (lw0, lh0), interpolation=cv2.INTER_LINEAR) if gain_maps is not None else None
            a_i = math.exp(float(alpha_v[i])) if alpha_v is not None else 1.0
            for t in tiles:
                sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
                factor = gm_low[sl] if gm_low is not None else np.float32(a_i)
                lin_g = t.lin * (factor[..., None] if np.ndim(factor) == 2 else factor)
                srgb = linear_to_srgb(lin_g)
                del lin_g
                vw = np.where(t.valid > 0.5, t.weight, 0.0).astype(np.float32)
                bw_sub = best_w[sl]
                bi_sub = best_i[sl]
                better = vw > bw_sub
                bw_sub[better] = vw[better]
                bi_sub[better] = i
                vm8 = cv2.erode((t.valid > 0.5).astype(np.uint8), kern) * 255
                if int((vm8 > 0).sum()) >= 64 and (t.x1 - t.x0) >= 8 and (t.y1 - t.y0) >= 8:
                    imgs_f.append(np.ascontiguousarray(srgb, dtype=np.float32))
                    masks_u.append(vm8)
                    corners.append((int(t.x0), int(t.y0)))
                    fids.append(i)
                del srgb, vm8
            del tiles, gm_low

        owner_low = np.full((lh0, lw0), -1, np.int32)
        if imgs_f:
            sm_out, kind = _run_seam_finder(imgs_f, masks_u, corners, method=seam_method)
            if sm_out is not None:
                used_kind = kind
                for fid, (xa, ya), msk in zip(fids, corners, sm_out):
                    arr = msk if isinstance(msk, np.ndarray) else np.asarray(msk)
                    xb, yb = min(lw0, xa + arr.shape[1]), min(lh0, ya + arr.shape[0])
                    sub = owner_low[ya:yb, xa:xb]
                    m = arr[:yb - ya, :xb - xa]
                    sub[m] = fid
        del imgs_f, masks_u, corners
        has_cov = best_w > 1e-6
        unk = (owner_low < 0) & has_cov
        owner_low[unk] = best_i[unk]
        owner_low[~has_cov] = -1
        del best_w, best_i

    # Integer-label median cleanup on seam canvas (removes spurs/notches, no label averaging)
    if label_smooth_px and label_smooth_px >= 3:
        from scipy.ndimage import distance_transform_edt
        cov_low = owner_low >= 0
        _, inds = distance_transform_edt(~cov_low, return_indices=True)
        ls = owner_low[inds[0], inds[1]].astype(np.uint8)
        ls_smooth = cv2.medianBlur(ls, int(label_smooth_px)).astype(np.int32)
        owner_low = np.where(cov_low, ls_smooth, -1)
        del ls, ls_smooth

    owner_full = cv2.resize(owner_low.astype(np.int16), (W, H), interpolation=cv2.INTER_NEAREST).astype(np.int32)
    return owner_full, used_kind


def render_seam_from_warper(frame_warp_fn, owner_full: np.ndarray, canvas_w: int, canvas_h: int, n_frames: int,
                            scalar_alpha=None, gain_maps=None, feather_sigma: float = 3.0,
                            cancel_cb=None, progress_cb=None) -> tuple[np.ndarray, np.ndarray]:
    """CPU fallback anti-ghosting blend using smooth edge fade (never hard t.valid cuts)."""
    from .color import linear_to_srgb_inplace

    H, W = canvas_h, canvas_w
    owner_i32 = np.asarray(owner_full, dtype=np.int32)
    sigma = float(feather_sigma)
    rad = int(math.ceil(3.0 * sigma)) + 1 if sigma > 1e-3 else 0
    ksize = 2 * rad + 1 if rad > 0 else 1
    pad = rad + 1

    acc = np.zeros((H, W, 3), np.float32)
    accw = np.zeros((H, W), np.float32)
    cov = np.zeros((H, W), np.float32)
    use_gm = gain_maps is not None

    for i in range(n_frames):
        if cancel_cb and cancel_cb():
            raise Cancelled()
        tiles = frame_warp_fn(i)
        if not tiles:
            continue
        bx0 = min(t.x0 for t in tiles); bx1 = max(t.x1 for t in tiles)
        by0 = min(t.y0 for t in tiles); by1 = max(t.y1 for t in tiles)
        start_x = bx0 - pad; start_y = by0 - pad
        cols_full = (np.arange(start_x, bx1 + pad)) % W
        rows_idx = np.clip(np.arange(start_y, by1 + pad), 0, H - 1)
        ew, eh = len(cols_full), len(rows_idx)

        fade_ctx = np.zeros((eh, ew), np.float32)
        for t in tiles:
            lx0, lx1 = t.x0 - start_x, t.x1 - start_x
            ly0, ly1 = t.y0 - start_y, t.y1 - start_y
            ft = t.fade if t.fade is not None else (np.clip(t.weight * 3.0, 0.0, 1.0) * t.valid).astype(np.float32)
            fade_ctx[ly0:ly1, lx0:lx1] = np.maximum(fade_ctx[ly0:ly1, lx0:lx1], ft)

        m_f = (owner_i32[np.ix_(rows_idx, cols_full)] == i).astype(np.float32) * fade_ctx
        bmap = cv2.GaussianBlur(m_f, (ksize, ksize), sigmaX=sigma, sigmaY=sigma) if sigma > 1e-3 else m_f
        del m_f, fade_ctx

        scalar = math.exp(float(scalar_alpha[i])) if scalar_alpha is not None else 1.0
        for t in tiles:
            sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
            lx0, lx1 = t.x0 - start_x, t.x1 - start_x
            ly0, ly1 = t.y0 - start_y, t.y1 - start_y
            ft = t.fade if t.fade is not None else (np.clip(t.weight * 3.0, 0.0, 1.0) * t.valid).astype(np.float32)
            w_sub = bmap[ly0:ly1, lx0:lx1] * ft
            if use_gm:
                gt = _tile_gain_slice(gain_maps[i], W, H, t)
                t.lin *= (gt[..., None] if gt.ndim == 2 else gt)
            elif scalar != 1.0:
                t.lin *= np.float32(scalar)
            img = linear_to_srgb_inplace(t.lin)
            acc[sl] += img * w_sub[..., None]
            accw[sl] += w_sub
            cov[sl] = np.maximum(cov[sl], t.valid.astype(np.float32))
            del img, w_sub
        del tiles, bmap
        if progress_cb:
            progress_cb(i + 1, n_frames)

    out = np.zeros_like(acc)
    ok = (accw > 1e-6) & (cov > 0)
    out[ok] = acc[ok] / accw[ok, None]
    del acc

    missed = (cov > 0) & (accw <= 1e-6)
    del accw
    if missed.any():
        macc = np.zeros_like(out)
        mw = np.zeros((H, W), np.float32)
        for i in range(n_frames):
            if cancel_cb and cancel_cb():
                raise Cancelled()
            tiles = frame_warp_fn(i)
            scalar = math.exp(float(scalar_alpha[i])) if scalar_alpha is not None else 1.0
            for t in tiles:
                sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
                if not missed[sl].any():
                    continue
                lin_w = t.lin.copy()
                if use_gm:
                    gt = _tile_gain_slice(gain_maps[i], W, H, t)
                    lin_w *= (gt[..., None] if gt.ndim == 2 else gt)
                elif scalar != 1.0:
                    lin_w *= np.float32(scalar)
                w = np.where(missed[sl], t.weight * t.valid, 0.0).astype(np.float32)
                macc[sl] += linear_to_srgb(lin_w) * w[..., None]
                mw[sl] += w
                del lin_w
            del tiles
        mok = missed & (mw > 1e-6)
        out[mok] = macc[mok] / mw[mok, None]
        del macc, mw
    return out, cov


def render_seam(metas, cams, rotations, canvas, scalar_alpha=None, gain_maps=None,
                seam_width: int = 1536, feather_sigma: float | None = None,
                seam_method: str = "contrast", label_smooth_px: int = 5,
                contrast_smooth_px: float = 14.0, contrast_ang_mix: float = 0.2,
                warp_fn=None, cancel_cb=None, progress_cb=None):
    """End-to-end CPU seam-based anti-ghosting renderer (or via warp_fn)."""
    from .geometry import warp_tiles_to_linear

    if feather_sigma is None:
        feather_sigma = 3.0 * (canvas.width / 6144.0)
    owner_full, used_kind = compute_seam_ownership(
        metas, cams, rotations, canvas, scalar_alpha=scalar_alpha, gain_maps=gain_maps,
        seam_width=seam_width, seam_method=seam_method, label_smooth_px=label_smooth_px,
        contrast_smooth_px=contrast_smooth_px, contrast_ang_mix=contrast_ang_mix,
        warp_fn=warp_fn, cancel_cb=cancel_cb,
    )
    srgb, cov = render_seam_from_warper(
        lambda i: (warp_fn or warp_tiles_to_linear)(metas[i], cams[i], rotations[i], canvas, power=3.0),
        owner_full, canvas.width, canvas.height, len(metas),
        scalar_alpha=scalar_alpha, gain_maps=gain_maps, feather_sigma=feather_sigma,
        cancel_cb=cancel_cb, progress_cb=progress_cb,
    )
    return srgb, cov, used_kind


def _run_seam_finder(imgs_f32, masks_u8, corners, method: str = "dp_color"):
    """Run OpenCV seam finder on float32 pieces (OpenStitching convention).

    Default is DP COLOR -- OpenStitching's own default. Measured on 35-frame DJI
    sets: dp_color takes ~3.4s at 1280 / ~4.6s at 1536 and crosses strong object
    edges on only ~4.6-4.9% of seam pixels, whereas GraphCut COST_COLOR_GRAD takes
    >40s at 1280 and cuts strong edges on ~14.4% of seam pixels.
    """
    order = {
        "dp_color": ("dp_color", "dp_colorgrad", "vor"),
        "dp_colorgrad": ("dp_colorgrad", "dp_color", "vor"),
        "gc_color": ("gc_color", "dp_color", "vor"),
        "gc_colorgrad": ("gc_colorgrad", "dp_color", "vor"),
    }.get(method, ("dp_color", "dp_colorgrad", "vor"))
    for kind in order:
        try:
            if kind == "dp_color":
                sf = cv2.detail.DpSeamFinder("COLOR")
            elif kind == "dp_colorgrad":
                sf = cv2.detail.DpSeamFinder("COLOR_GRAD")
            elif kind == "gc_color":
                sf = cv2.detail.GraphCutSeamFinder("COST_COLOR")
            elif kind == "gc_colorgrad":
                sf = cv2.detail.GraphCutSeamFinder("COST_COLOR_GRAD")
            else:
                sf = cv2.detail.SeamFinder_createDefault(cv2.detail.SeamFinder_VORONOI_SEAM)
            out = sf.find(imgs_f32, corners, masks_u8)
            res = []
            for m in out:
                arr = m.get() if hasattr(m, "get") else np.asarray(m)
                res.append(arr > 0)
            return res, kind
        except Exception:
            continue
    return None, "voronoi-fallback"


def _gain_tile_srgb(lin, gm, i, W, H, t):
    from .color import linear_to_srgb
    if gm is not None:
        gt = _tile_gain_slice(gm[i], W, H, t)
        return linear_to_srgb(lin * gt)
    return linear_to_srgb(lin)


def render_multiband_gc(metas, cams, rotations, canvas, scalar_alpha: np.ndarray | None = None,
                        gain_maps=None, max_levels: int = 6, seam_width: int = 1536,
                        weight_sigma_px: float = 4.0, cancel_cb=None, progress_cb=None):
    """GraphCut seam placement + Gaussian Laplacian pyramid blending (sRGB, full canvas).

    Uses corrected seam ownership (tight low-canvas corners, never double-scaled) and
    per-frame weights from blurred ownership restricted to `valid`. Laplacian pyramids
    are built on full-canvas arrays so pyramid grid alignment is exact (Burt-Adelson
    normalization per level, as in OpenCV MultiBandBlender).
    """
    from .geometry import warp_tiles_to_linear

    H, W = canvas.height, canvas.width
    n = len(metas)
    alpha_v = np.asarray(scalar_alpha, dtype=float) if scalar_alpha is not None else None

    owner_full, used_kind = compute_seam_ownership(
        metas, cams, rotations, canvas, scalar_alpha=scalar_alpha, gain_maps=gain_maps,
        seam_width=seam_width, cancel_cb=cancel_cb,
    )

    shapes = []
    h, w = H, W
    for _ in range(max_levels):
        shapes.append((h, w))
        if h < 3 or w < 3:
            break
        h = max(1, (h + 1) // 2)
        w = max(1, (w + 1) // 2)
    L = len(shapes)
    acc_lap = [np.zeros((sh, sw, 3), np.float32) for (sh, sw) in shapes]
    acc_w = [np.zeros((sh, sw), np.float32) for (sh, sw) in shapes]
    sub = np.zeros((H, W, 3), np.float32)
    cov = np.zeros((H, W), np.float32)

    sigma = float(weight_sigma_px) * (W / 6144.0)
    rad = int(math.ceil(3.0 * sigma)) + 1 if sigma > 1e-3 else 0
    ksize = 2 * rad + 1 if rad > 0 else 1
    pad = rad + 1

    for i in range(n):
        if cancel_cb and cancel_cb():
            raise Cancelled()
        tiles = warp_tiles_to_linear(metas[i], cams[i], rotations[i], canvas, power=3.0)
        sub.fill(0.0)
        valid_map = np.zeros((H, W), np.float32)
        a_i = math.exp(float(alpha_v[i])) if alpha_v is not None else 1.0
        for t in tiles:
            sl = (slice(t.y0, t.y1), slice(t.x0, t.x1))
            factor = _tile_gain_slice(gain_maps[i], W, H, t) if gain_maps is not None else np.float32(a_i)
            sub[sl] = _srgb_f32(t.lin * (factor[..., None] if np.ndim(factor) == 2 else factor))
            valid_map[sl] = np.maximum(valid_map[sl], (t.valid > 0.5).astype(np.float32))
            cov[sl] = np.maximum(cov[sl], t.valid.astype(np.float32))
        del tiles

        m = ((owner_full == i) & (valid_map > 0.5)).astype(np.float32)
        # exact 360-deg horizontal wrap and vertical edge padding for full-canvas Gaussian blur
        mp = np.concatenate([m[:, -pad:], m, m[:, :pad]], axis=1)
        mp = np.pad(mp, ((pad, pad), (0, 0)), mode="edge")
        w_full = cv2.GaussianBlur(mp, (ksize, ksize), sigmaX=sigma, sigmaY=sigma)[pad:pad + H, pad:pad + W] if sigma > 1e-3 else m
        w_full *= valid_map
        del mp, m, valid_map

        prev_i = sub
        prev_w = w_full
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
        del w_full
        if progress_cb:
            progress_cb(i + 1, n, f"seam={used_kind}")

    for l in range(L):
        acc_lap[l] /= np.maximum(acc_w[l], 1e-4)[..., None]
    res = acc_lap[-1]
    for l in reversed(range(L - 1)):
        res = cv2.pyrUp(res, dstsize=(shapes[l][1], shapes[l][0])) + acc_lap[l]
    res[cov < 0.5] = 0.0
    return res, cov, used_kind


def _srgb_f32(lin):
    from .color import linear_to_srgb
    return linear_to_srgb(lin)


# ---------------------------------------------------------------------------
# Hole filling: harmonic diffusion (interior/nadir) + sky-gradient zenith fill
# ---------------------------------------------------------------------------

def _wrap_rad(a):
    return (a + math.pi) % (2.0 * math.pi) - math.pi


def _jacobi_solve(filled: np.ndarray, boundary: np.ndarray, mask: np.ndarray, iters: int) -> np.ndarray:
    """Run Jacobi iterations on ``mask`` pixels; ``boundary`` fixed elsewhere."""
    if not mask.any():
        return filled
    out = filled
    for _ in range(iters):
        p = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
        nb = 0.25 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
        out[mask] = nb[mask]
    out[~mask] = boundary[~mask]
    return out


def fill_holes(equirect: np.ndarray, weight: np.ndarray, low_width: int = 192,
               max_iters: int = 600, feather: float = 0.035, guide_sigma: float = 0.055) -> np.ndarray:
    """Coarse-to-fine Laplace diffusion with a smooth guide field (interior/nadir holes)."""
    H, W, C = equirect.shape
    invalid = weight < 1e-10
    if not invalid.any():
        return equirect

    lw = max(8, int(low_width))
    lh = max(4, int(round(lw * H / float(W))))
    den = cv2.resize(weight.astype(np.float32), (lw, lh), interpolation=cv2.INTER_AREA)
    low = np.zeros((lh, lw, C), dtype=np.float32)
    for c in range(C):
        num = cv2.resize((equirect[..., c] * weight).astype(np.float32), (lw, lh), interpolation=cv2.INTER_AREA)
        low[..., c] = num / np.maximum(den, 1e-6)

    hole = den < 1e-4
    valid = ~hole
    if not valid.any():
        return np.zeros_like(equirect)
    if not hole.any():
        return equirect

    # smooth guide field (wrap in longitude)
    def blur_wrap(a: np.ndarray, sigma: float) -> np.ndarray:
        is2d = a.ndim == 2
        aa = a[..., None] if is2d else a
        hh, ww, _ = aa.shape
        px = min(ww - 1, max(1, int(round(sigma * 3))))
        py = max(1, int(round(sigma * 3)))
        p = np.concatenate([aa[:, -px:], aa, aa[:, :px]], axis=1)
        p = np.pad(p, ((py, py), (0, 0), (0, 0)), mode="edge")
        k = max(3, int(round(sigma * 6)) | 1)
        b = cv2.GaussianBlur(np.ascontiguousarray(p, dtype=np.float32), (k, k), sigmaX=sigma, sigmaY=sigma)
        b = b[py:py + hh, px:px + ww]
        if is2d:
            return b if b.ndim == 2 else b[..., 0]
        return b

    vf = valid.astype(np.float32)
    sigma = max(1.0, guide_sigma * lw)
    den_b = blur_wrap(vf, sigma)
    num_b = blur_wrap(low * vf[..., None], sigma)
    guide = num_b / np.maximum(den_b, 1e-6)[..., None]
    guide_ok = den_b > 1e-3
    if guide_ok.any():
        guide[~guide_ok] = guide[guide_ok].mean(axis=0)
    else:
        guide = low.copy()

    # coarse-to-fine pyramid of (guide, boundary, mask)
    levels = []
    h, w = lh, lw
    while True:
        levels.append((h, w))
        if h <= 14 or w <= 28 or len(levels) >= 4:
            break
        h = max(4, h // 2)
        w = max(8, w // 2)
    # coarsest -> finest
    sol = None
    for li, (sh, sw) in enumerate(reversed(levels)):
        g_l = cv2.resize(guide, (sw, sh), interpolation=cv2.INTER_AREA if li == 0 and sh != lh else cv2.INTER_LINEAR)
        if (sh, sw) != (lh, lw):
            b_l = cv2.resize(valid.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
            m_l = b_l < 0.5
            bound = g_l
        else:
            m_l = hole
            bound = guide
        if sol is None:
            sol = g_l.copy()
            sol[m_l] = g_l[valid].mean(axis=0) if valid.any() else 0.0
            sol = _jacobi_solve(sol, bound, m_l, 400)
        else:
            sol = cv2.resize(sol, (sw, sh), interpolation=cv2.INTER_LINEAR)
            sol = _jacobi_solve(sol, bound, m_l, 40)

    alpha = hole.astype(np.float32)
    r = max(1, int(round(feather * lw)))
    for _ in range(r):
        p = np.pad(alpha, 1, mode="edge")
        alpha = 0.25 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
    alpha[hole] = 1.0

    up = np.empty_like(equirect)
    for c in range(C):
        up[..., c] = cv2.resize(sol[..., c], (W, H), interpolation=cv2.INTER_LINEAR)
    alpha_full = np.clip(cv2.resize(alpha, (W, H), interpolation=cv2.INTER_LINEAR), 0.0, 1.0)
    alpha_full[invalid] = 1.0
    a = alpha_full[..., None]
    out = equirect * (1.0 - a)
    out += up * a
    return out


def fill_panorama_holes(srgb: np.ndarray, cov: np.ndarray, jacobi_fn=None) -> np.ndarray:
    """Boundary-exact coarse-to-fine harmonic diffusion for uncovered pixels.

    Uses exact nearest covered full-resolution colours as boundary values on a
    fine (1024 px wide) grid and writes results *strictly* inside uncovered
    pixels, so real image pixels are never overwritten and rings cannot form.
    """
    jfn = jacobi_fn or _jacobi_solve
    H, W, C = srgb.shape
    hole_full = (cov < 0.5)
    if not hole_full.any():
        return srgb
    src = srgb.astype(np.float32)
    out = src.copy()

    lw = min(1024, max(192, W // 6))
    lh = max(8, int(round(lw * H / float(W))))
    cov_s = (cov >= 0.5).astype(np.uint8)
    # downsample coverage; hole cells are those with no coverage
    cell_cov = cv2.resize(cov.astype(np.float32), (lw, lh), interpolation=cv2.INTER_AREA)
    hole_l = cell_cov < 0.5
    if not hole_l.any():
        return srgb

    # exact boundary colours: for each low-res cell, nearest fully covered low-res cell's mean RGB
    valid_l = ~hole_l
    lmean = np.zeros((lh, lw, C), np.float32)
    den = np.maximum(cell_cov, 1e-6)
    for c in range(C):
        num = cv2.resize(src[..., c] * cov.astype(np.float32), (lw, lh), interpolation=cv2.INTER_AREA)
        lmean[..., c] = num / den

    # propagate nearest valid cell colours into hole cells (for initialisation)
    _, labels = cv2.distanceTransformWithLabels((~valid_l).astype(np.uint8), cv2.DIST_L2, 5)
    flat_lab = labels.ravel()
    max_lab = int(labels.max())
    # map label -> mean colour of that valid label (label pixels are valid cells)
    sums = np.zeros((max_lab + 1, C), np.float32)
    cnts = np.zeros(max_lab + 1, np.float32)
    valid_flat = valid_l.ravel()
    lbl_flat = flat_lab[valid_flat]
    for c in range(C):
        np.add.at(sums[:, c], lbl_flat, lmean[..., c].ravel()[valid_flat])
    np.add.at(cnts, lbl_flat, 1.0)
    palette = sums / np.maximum(cnts, 1.0)[:, None]
    bound = palette[np.clip(flat_lab, 0, max_lab)].reshape(lh, lw, C).astype(np.float32)
    # for valid cells keep exact mean colour
    bound[valid_l] = lmean[valid_l]

    # coarse-to-fine solve on mask hole_l with fixed boundary bound
    levels = []
    h, w = lh, lw
    while True:
        levels.append((h, w))
        if h <= 12 or w <= 24 or len(levels) >= 5:
            break
        h = max(4, h // 2); w = max(8, w // 2)
    sol = None
    for sh, sw in reversed(levels):
        m_l = cv2.resize(hole_l.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA) > 0.5
        b_l = cv2.resize(bound, (sw, sh), interpolation=cv2.INTER_LINEAR)
        if sol is None:
            sol = b_l.copy()
            if valid_l.any():
                sol[m_l] = lmean[valid_l].mean(axis=0)
            sol = jfn(sol, b_l, m_l, 400)
        else:
            sol = cv2.resize(sol, (sw, sh), interpolation=cv2.INTER_LINEAR)
            sol = jfn(sol, b_l, m_l, 60)
    sol = cv2.resize(sol, (lw, lh), interpolation=cv2.INTER_LINEAR)
    sol = jfn(sol, bound, hole_l, 120)

    # Final upsample & assign strictly to uncovered full-resolution pixels
    up = np.empty((H, W, C), np.float32)
    for c in range(C):
        up[..., c] = cv2.resize(sol[..., c], (W, H), interpolation=cv2.INTER_LINEAR)
    out[hole_full] = up[hole_full]
    return np.clip(out, 0.0, 255.0)
