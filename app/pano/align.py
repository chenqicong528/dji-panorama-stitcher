"""Pose refinement: SIFT correspondences + rotation-only bundle adjustment.

The DJI gimbal angles in XMP are close but not perfect (typically 1-3 degrees
off, plus a systematic roll).  We detect SIFT features on overlapping frames
(selected using the metadata poses), match them, reject gross outliers with
RANSAC, and then solve a robust bundle adjustment for a small rotation
correction per frame plus a shared focal scale and radial distortion k1.  The
metadata pose acts as a weak prior, which keeps featureless sky frames in place.
"""
from __future__ import annotations

import math
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from .camera import FrameCamera, rotation_angle_deg, unproject_pixels

try:  # scipy is optional: without it the stitcher still works from gimbal poses alone
    from scipy.optimize import least_squares
    from scipy.sparse import coo_matrix
    _HAVE_SCIPY = True
except Exception:  # pragma: no cover
    _HAVE_SCIPY = False


# ---------------------------------------------------------------------------
# Feature detection / matching
# ---------------------------------------------------------------------------

@dataclass
class Features:
    pts: np.ndarray     # (N, 2) full-resolution pixel coordinates
    desc: np.ndarray    # (N, 128) SIFT descriptors


def detect_features(path: str, work_size: int = 1300, nfeatures: int = 5000) -> Features:
    """SIFT keypoints in original-resolution pixel coordinates + descriptors."""
    with Image.open(path) as im:
        im = im.convert("L")
        w, h = im.size
        scale = min(1.0, float(work_size) / max(w, h))
        if scale < 0.999:
            im = im.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.BILINEAR)
        gray = np.asarray(im)
    try:
        gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    except Exception:
        pass
    sift = cv2.SIFT_create(nfeatures=nfeatures, contrastThreshold=0.02)
    kps, desc = sift.detectAndCompute(gray, None)
    if desc is None or not kps:
        return Features(np.zeros((0, 2), np.float32), np.zeros((0, 128), np.float32))
    pts = (np.array([k.pt for k in kps], np.float32).reshape(-1, 2) + 0.5) / scale - 0.5
    return Features(pts, np.asarray(desc, dtype=np.float32))


def candidate_pairs(cams: list[FrameCamera], margin_deg: float = 10.0, max_axis_deg: float = 70.0,
                    max_partners: int = 3) -> list[tuple[int, int]]:
    """Choose a sparse, connected graph of overlapping frame pairs.

    All pairs whose optical axes are close enough are ranked by axis angle;
    each frame keeps at most ``max_partners`` partners, and the graph is made
    connected afterwards so bundle adjustment constrains every frame.
    """
    fwd = np.stack([c.forward_world for c in cams])
    radius = np.array([c.half_diag_angle for c in cams])
    n = len(cams)
    cand = []
    for i in range(n):
        for j in range(i + 1, n):
            c = float(np.clip(fwd[i] @ fwd[j], -1.0, 1.0))
            ang = math.acos(c)
            if ang > math.radians(max_axis_deg):
                continue
            if ang < radius[i] + radius[j] - math.radians(margin_deg):
                cand.append((ang, i, j))
    cand.sort()

    deg = [0] * n
    selected: list[tuple[int, int]] = []
    for ang, i, j in cand:
        if deg[i] < max_partners and deg[j] < max_partners:
            selected.append((i, j))
            deg[i] += 1
            deg[j] += 1

    # ensure connectivity: add the shortest edges between components
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i, j in selected:
        parent[find(i)] = find(j)
    sel_set = set(selected)
    for ang, i, j in cand:
        if (i, j) in sel_set:
            continue
        if find(i) != find(j):
            selected.append((i, j))
            sel_set.add((i, j))
            parent[find(i)] = find(j)
    return sorted(selected)


def match_pair(fi, fj, cam_i: FrameCamera, R_i: np.ndarray, cam_j: FrameCamera, R_j: np.ndarray,
               ratio: float = 0.75, prior_deg: float = 10.0, ransac_px: float = 6.0,
               min_inliers: int = 18, max_matches: int = 120, seed: int = 0):
    """Return (pts_i, pts_j) inlier pixel correspondences or None."""
    if len(fi.desc) < 2 or len(fj.desc) < 2:
        return None
    matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=64))
    knn = matcher.knnMatch(fi.desc, fj.desc, k=2)
    good = [m[0] for m in knn if len(m) == 2 and m[0].distance < ratio * m[1].distance]
    if len(good) < min_inliers:
        return None
    pi = fi.pts[[m.queryIdx for m in good]].astype(np.float64)
    pj = fj.pts[[m.trainIdx for m in good]].astype(np.float64)

    # prior consistency: world rays from both frames must roughly agree
    wi = unproject_pixels(pi, cam_i) @ R_i
    wj = unproject_pixels(pj, cam_j) @ R_j
    dots = np.sum(wi * wj, axis=1)
    keep = dots > math.cos(math.radians(prior_deg))
    pi, pj = pi[keep], pj[keep]
    if len(pi) < min_inliers:
        return None

    # rotation-only frames are related by a homography
    try:
        _, mask = cv2.findHomography(pi.astype(np.float32), pj.astype(np.float32), cv2.RANSAC,
                                     ransac_px, maxIters=4000, confidence=0.999)
    except cv2.error:
        return None
    if mask is None:
        return None
    inl = mask.ravel().astype(bool)
    pi, pj = pi[inl], pj[inl]
    if len(pi) < min_inliers:
        return None
    if len(pi) > max_matches:
        rng = np.random.default_rng(seed)
        sel = rng.choice(len(pi), max_matches, replace=False)
        pi, pj = pi[sel], pj[sel]
    return pi, pj


# ---------------------------------------------------------------------------
# Bundle adjustment
# ---------------------------------------------------------------------------

def _unproject_with_f(pts: np.ndarray, f: float, cx: float, cy: float, k1: float, k2: float) -> np.ndarray:
    xd = (pts[:, 0] - cx) / f
    yd = (pts[:, 1] - cy) / f
    x, y = xd.copy(), yd.copy()
    if k1 or k2:
        for _ in range(8):
            r2 = x * x + y * y
            s = 1.0 + k1 * r2 + k2 * r2 * r2
            x, y = xd / s, yd / s
    rays = np.stack([x, y, np.ones_like(x)], axis=1)
    return rays / np.linalg.norm(rays, axis=1, keepdims=True)


def _rodrigues_batch(w: np.ndarray) -> np.ndarray:
    """Vectorised Rodrigues for (n, 3) rotation vectors -> (n, 3, 3)."""
    theta = np.linalg.norm(w, axis=1)
    n = len(w)
    out = np.empty((n, 3, 3), dtype=np.float64)
    small = theta < 1e-10
    K = np.zeros((n, 3, 3), dtype=np.float64)
    K[:, 0, 1] = -w[:, 2]
    K[:, 0, 2] = w[:, 1]
    K[:, 1, 0] = w[:, 2]
    K[:, 1, 2] = -w[:, 0]
    K[:, 2, 0] = -w[:, 1]
    K[:, 2, 1] = w[:, 0]
    out[:] = np.eye(3)[None] + K
    if (~small).any():
        th = theta[~small]
        k = K[~small] / th[:, None, None]
        s, c = np.sin(th)[:, None, None], np.cos(th)[:, None, None]
        out[~small] = np.eye(3)[None] + s * k + (1.0 - c) * (k @ k)
    return out


def _bundle_adjust(R0: np.ndarray, matches: list[tuple[int, int, np.ndarray, np.ndarray]],
                   f0: float, cx: float, cy: float,
                   prior_sigma_deg=(2.5, 2.5, 4.0), prior_weight: float = 2.0,
                   focal_sigma_rel: float = 0.03, k_sigma: float = 0.1, k2_sigma: float = 0.06,
                   robust_irls: bool = True, cancel_cb=None):
    """Rotation + shared focal scale + radial distortion (k1, k2) bundle adjustment.

    Optimises per-frame rotation corrections on top of the gimbal pose prior,
    shared focal scale, and shared k1/k2 radial distortion.  Three rounds of
    Cauchy-like IRLS weights (plus 8 px outlier removal) keep moving objects,
    clouds and parallax mismatches from pulling the solution.
    """
    n = len(R0)
    extra = 3  # focal scale, k1, k2
    n_params = 3 * n + extra
    ii = np.concatenate([np.full(len(m[2]), m[0], dtype=np.int32) for m in matches])
    jj = np.concatenate([np.full(len(m[2]), m[1], dtype=np.int32) for m in matches])
    Pi = np.concatenate([m[2] for m in matches]).astype(np.float64)
    Pj = np.concatenate([m[3] for m in matches]).astype(np.float64)

    sig = np.radians(np.asarray(prior_sigma_deg, dtype=np.float64))
    m = len(ii)
    if m < 20:
        return None

    def match_err(x, ii_, jj_, Pi_, Pj_):
        omega = x[:3 * n].reshape(n, 3)
        fs, k1, k2 = x[3 * n], x[3 * n + 1], x[3 * n + 2]
        Rs = _rodrigues_batch(omega) @ R0
        f = f0 * (1.0 + fs)
        rays_i = _unproject_with_f(Pi_, f, cx, cy, k1, k2)
        rays_j = _unproject_with_f(Pj_, f, cx, cy, k1, k2)
        wi = np.einsum("mji,mj->mi", Rs[ii_], rays_i)
        wj = np.einsum("mji,mj->mi", Rs[jj_], rays_j)
        return (wi - wj) * f

    def residuals(x, ii_, jj_, Pi_, Pj_, rw_):
        omega = x[:3 * n].reshape(n, 3)
        fs, k1, k2 = x[3 * n], x[3 * n + 1], x[3 * n + 2]
        prior = (omega / sig).ravel() * prior_weight
        intr = np.array([fs / focal_sigma_rel, k1 / k_sigma, k2 / k2_sigma]) * prior_weight
        mres = (match_err(x, ii_, jj_, Pi_, Pj_) * rw_[:, None]).ravel()
        return np.concatenate([mres, prior, intr])

    def jac_sparsity(ii_, jj_):
        cols_match = np.concatenate([
            3 * ii_[:, None] + np.arange(3),
            3 * jj_[:, None] + np.arange(3),
            np.broadcast_to(3 * n + np.arange(extra), (len(ii_), extra)),
        ], axis=1)
        cols_m = np.repeat(cols_match[:, None, :], 3, axis=1).reshape(-1)
        rows_m = (3 * np.arange(len(ii_)))[:, None, None] + np.arange(3)[None, :, None]
        rows_m = np.broadcast_to(rows_m, (len(ii_), 3, cols_match.shape[1])).reshape(-1)
        prior_idx = np.arange(n_params)
        rows_p = 3 * len(ii_) + prior_idx
        return coo_matrix((np.ones(len(rows_m) + len(rows_p), dtype=np.int8),
                           (np.concatenate([rows_m, rows_p]), np.concatenate([cols_m, prior_idx]))),
                          shape=(3 * len(ii_) + n_params, n_params))

    x0 = np.zeros(n_params, dtype=np.float64)
    err0 = np.linalg.norm(match_err(x0, ii, jj, Pi, Pj), axis=1)
    rms_before_all = float(np.sqrt(np.mean(err0 ** 2)))
    median_before_all = float(np.median(err0))

    lb = np.full(n_params, -np.inf)
    ub = np.full(n_params, np.inf)
    lb[3 * n], ub[3 * n] = -0.15, 0.15
    lb[3 * n + 1], ub[3 * n + 1] = -0.5, 0.5
    lb[3 * n + 2], ub[3 * n + 2] = -0.35, 0.35

    x = x0.copy()
    w_rob = np.ones(len(ii))
    removed = 0
    n_rounds = 3 if robust_irls else 2

    cb_kw = {}
    try:
        import inspect as _ins
        if "callback" in _ins.signature(least_squares).parameters:
            def solver_cb(inter):
                if cancel_cb and cancel_cb():
                    raise StopIteration()
            cb_kw["callback"] = solver_cb
    except Exception:
        cb_kw = {}

    for rnd in range(n_rounds):
        sp = jac_sparsity(ii, jj)
        try:
            sol = least_squares(residuals, x, jac_sparsity=sp, bounds=(lb, ub), method="trf",
                                loss="linear", x_scale="jac", max_nfev=45,
                                ftol=1e-6, xtol=1e-6, args=(ii, jj, Pi, Pj, w_rob), **cb_kw)
            if sol.status == -2:
                from .common import Cancelled
                raise Cancelled()
        except Exception as exc:
            from .common import Cancelled
            if isinstance(exc, Cancelled):
                raise
            return None
        x = sol.x
        err = np.linalg.norm(match_err(x, ii, jj, Pi, Pj), axis=1)
        keep = err < 8.0
        if (~keep).sum() > 0:
            removed += int((~keep).sum())
            ii, jj, Pi, Pj, w_rob = ii[keep], jj[keep], Pi[keep], Pj[keep], w_rob[keep]
            err = err[keep]
        if robust_irls and len(err):
            w_rob = 1.0 / np.sqrt(np.maximum(1.0, err / 4.0))
        elif len(ii) < 20:
            break

    if len(ii) < 10:
        return None
    e_keep = np.linalg.norm(match_err(x, ii, jj, Pi, Pj), axis=1)
    omega = x[:3 * n].reshape(n, 3)
    return {
        "omega": omega, "fscale": float(x[3 * n]), "k1": float(x[3 * n + 1]), "k2": float(x[3 * n + 2]),
        "rms_before_all": rms_before_all, "median_px_before": median_before_all,
        "rms_after": float(np.sqrt(np.mean(e_keep ** 2))), "median_px_after": float(np.median(e_keep)),
        "n_matches": int(len(ii)), "n_removed": int(removed),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def refine_poses(cams: list[FrameCamera], progress_cb=None, work_size: int = 1300,
                 max_workers: int | None = None, max_partners: int | None = None,
                 max_matches: int = 140, cancel_cb=None) -> tuple[list[FrameCamera], dict]:
    """Refine camera rotations (and shared focal / k1) from feature matches.

    Returns ``(new_cams, info)``.  On any failure the metadata poses are
    returned unchanged and ``info['refined']`` is False.
    """
    info: dict = {"refined": False, "pairs": 0, "matches": 0}
    n = len(cams)
    if n < 2 or not _HAVE_SCIPY:
        info["reason"] = "scipy-unavailable" if not _HAVE_SCIPY else "too-few-frames"
        return cams, info

    def emit(msg: str, frac: float | None = None):
        if progress_cb:
            progress_cb("refine", msg, frac)

    n = len(cams)
    rotations = [np.array(c.R, dtype=np.float64) for c in cams]
    if max_partners is None:
        max_partners = 4 if n <= 24 else 3
    pairs = candidate_pairs(cams, max_partners=max_partners)
    info["pairs"] = len(pairs)
    if not pairs:
        info["reason"] = "no-overlap-pairs"
        return cams, info

    workers = max_workers or max(1, min(4, (os.cpu_count() or 4)))
    emit("提取 SIFT 特征…", 0.05)
    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            feats = list(ex.map(lambda c: detect_features(c.path, work_size=work_size), cams))
    except Exception as exc:
        info["reason"] = f"feature-error: {exc}"
        return cams, info

    emit(f"匹配 {len(pairs)} 组相邻帧的重叠特征…", 0.35)

    def do_pair(pair, seed):
        i, j = pair
        try:
            res = match_pair(feats[i], feats[j], cams[i], rotations[i], cams[j], rotations[j],
                             max_matches=max_matches, seed=seed)
        except Exception:
            res = None
        if res is None:
            return None
        pi, pj = res
        return (i, j, pi, pj)

    matches = []
    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for res in ex.map(lambda p: do_pair(p, 0), pairs):
                if res is not None:
                    matches.append(res)
    except Exception as exc:
        info["reason"] = f"match-error: {exc}"
        return cams, info

    total_matches = int(sum(len(m[2]) for m in matches))
    info["matches"] = total_matches
    if total_matches < 60 or len(matches) < 2:
        info["reason"] = "not-enough-matches"
        emit("重叠特征不足，沿用云台姿态", 0.9)
        return cams, info

    emit(f"光束法平差：{total_matches} 对匹配点…", 0.65)
    R0 = np.stack(rotations)
    try:
        res = _bundle_adjust(R0, matches, cams[0].focal, cams[0].cx, cams[0].cy, cancel_cb=cancel_cb)
    except Exception as exc:
        from .common import Cancelled
        if isinstance(exc, Cancelled):
            raise
        res = None
    if cancel_cb and cancel_cb():
        from .common import Cancelled
        raise Cancelled()
    if res is None:
        info["reason"] = "solver-failed"
        return cams, info

    omega = res["omega"]
    # Sanity checks: never accept a wild solution.
    max_corr_deg = float(np.degrees(np.max(np.linalg.norm(omega, axis=1))))
    if res["rms_after"] > res["rms_before_all"] * 1.02 + 0.05 or max_corr_deg > 12.0:
        info["reason"] = "rejected-implausible-solution"
        info["rms_before_px"] = round(res["rms_before_all"], 2)
        info["rms_after_px"] = round(res["rms_after"], 2)
        return cams, info

    new_cams: list[FrameCamera] = []
    corr_mats = _rodrigues_batch(omega)
    for k, cam in enumerate(cams):
        R_new = corr_mats[k] @ R0[k]
        focal_new = cam.focal * (1.0 + res["fscale"])
        new_cams.append(cam.clone(R=R_new, focal=focal_new, k1=res["k1"], k2=res["k2"]))
        rotations[k] = R_new

    info.update({
        "refined": True,
        "matches": res["n_matches"],
        "removed": res["n_removed"],
        "rms_before_px": round(res["rms_before_all"], 2),
        "rms_after_px": round(res["rms_after"], 2),
        "median_before_px": round(res["median_px_before"], 2),
        "median_after_px": round(res["median_px_after"], 2),
        "focal_change_pct": round(res["fscale"] * 100.0, 2),
        "k1": round(res["k1"], 4),
        "k2": round(res["k2"], 4),
        "max_correction_deg": round(max_corr_deg, 2),
    })
    emit(f"姿态精修完成：残差 {res['rms_before_all']:.1f}px → {res['rms_after']:.1f}px，最大修正 {max_corr_deg:.2f}°", 0.95)
    return new_cams, info
