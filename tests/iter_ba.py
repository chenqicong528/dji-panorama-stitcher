"""Round-3 bundle adjustment variants: k2 distortion, IRLS weights, priors, feature density."""
from __future__ import annotations

import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import coo_matrix
from scipy.spatial.transform import Rotation as Rot

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.pano.align import _rodrigues_batch, _unproject_with_f, candidate_pairs, detect_features, match_pair
from app.pano.camera import FrameCamera, rotation_world_to_cam
from app.pano.metadata import read_frame_meta

CACHE = Path("C:/WorkBuddyShared/cache/aeropano_iter_cache")
CACHE.mkdir(parents=True, exist_ok=True)


def ba_solve(R0, matches, f0, cx, cy, use_k2=False, robust_irls=True, prior_sig=(2.5, 2.5, 4.0),
             focal_sig=0.03, k_sig=0.1, k2_sig=0.06, prior_w=2.0, rounds=3, inlier_px=8.0, loss_scale_px=4.0):
    n = len(R0)
    extra = 3 if use_k2 else 2
    npar = 3 * n + extra
    sig = np.radians(np.asarray(prior_sig, dtype=np.float64))

    ii = np.concatenate([np.full(len(m[2]), m[0], np.int32) for m in matches])
    jj = np.concatenate([np.full(len(m[2]), m[1], np.int32) for m in matches])
    Pi = np.concatenate([m[2] for m in matches]).astype(np.float64)
    Pj = np.concatenate([m[3] for m in matches]).astype(np.float64)

    def unpack(x):
        om = x[:3 * n].reshape(n, 3)
        fs = x[3 * n]; k1 = x[3 * n + 1]
        k2 = x[3 * n + 2] if use_k2 else 0.0
        return om, fs, k1, k2

    def rays_err(x, ii_, jj_, Pi_, Pj_):
        om, fs, k1, k2 = unpack(x)
        Rs = _rodrigues_batch(om) @ R0
        f = f0 * (1.0 + fs)
        wi = np.einsum("mji,mj->mi", Rs[ii_], _unproject_with_f(Pi_, f, cx, cy, k1, k2))
        wj = np.einsum("mji,mj->mi", Rs[jj_], _unproject_with_f(Pj_, f, cx, cy, k1, k2))
        return (wi - wj) * f

    w_rob = np.ones(len(ii))

    def residuals(x, ii_, jj_, Pi_, Pj_, rw_):
        om = x[:3 * n].reshape(n, 3)
        prior = (om / sig).ravel() * prior_w
        if use_k2:
            intr = np.array([x[3 * n] / focal_sig, x[3 * n + 1] / k_sig, x[3 * n + 2] / k2_sig]) * prior_w
        else:
            intr = np.array([x[3 * n] / focal_sig, x[3 * n + 1] / k_sig]) * prior_w
        mres = (rays_err(x, ii_, jj_, Pi_, Pj_) * rw_[:, None]).ravel()
        return np.concatenate([mres, prior, intr])

    def sparsity(ii_, jj_):
        cm = np.concatenate([3 * ii_[:, None] + np.arange(3), 3 * jj_[:, None] + np.arange(3),
                             np.broadcast_to(3 * n + np.arange(extra), (len(ii_), extra))], axis=1)
        cols_m = np.repeat(cm[:, None, :], 3, axis=1).reshape(-1)
        rows_m = np.broadcast_to((3 * np.arange(len(ii_)))[:, None, None] + np.arange(3)[None, :, None], (len(ii_), 3, cm.shape[1])).reshape(-1)
        pidx = np.arange(npar)
        return coo_matrix((np.ones(len(rows_m) + len(pidx), np.int8),
                           (np.concatenate([rows_m, 3 * len(ii_) + pidx]), np.concatenate([cols_m, pidx]))),
                          shape=(3 * len(ii_) + npar, npar)).tocsr()

    lb = np.full(npar, -np.inf); ub = np.full(npar, np.inf)
    lb[3 * n], ub[3 * n] = -0.15, 0.15
    lb[3 * n + 1], ub[3 * n + 1] = -0.5, 0.5
    if use_k2:
        lb[3 * n + 2], ub[3 * n + 2] = -0.35, 0.35

    x = np.zeros(npar)
    err0 = np.linalg.norm(rays_err(x, ii, jj, Pi, Pj), axis=1)
    rms0 = float(np.sqrt(np.mean(err0 ** 2)))
    med0 = float(np.median(err0))

    t0 = time.time()
    removed = 0
    for rnd in range(rounds):
        sp = sparsity(ii, jj)
        sol = least_squares(residuals, x, jac_sparsity=sp, bounds=(lb, ub), method="trf", loss="linear",
                            x_scale="jac", max_nfev=45, ftol=1e-6, xtol=1e-6,
                            args=(ii, jj, Pi, Pj, w_rob))
        x = sol.x
        e = np.linalg.norm(rays_err(x, ii, jj, Pi, Pj), axis=1)
        keep = e < inlier_px
        if keep.all() and rnd > 0 and not robust_irls:
            break
        if (~keep).sum() > 0:
            removed += int((~keep).sum())
            ii, jj, Pi, Pj, w_rob = ii[keep], jj[keep], Pi[keep], Pj[keep], w_rob[keep]
            e = e[keep]
        if robust_irls and len(e) > 0:
            w_rob = 1.0 / np.sqrt(np.maximum(1.0, e / loss_scale_px))

    e_all = np.linalg.norm(rays_err(x, ii, jj, Pi, Pj), axis=1)
    dt = time.time() - t0
    rms_all_kept = float(np.sqrt(np.mean(e_all ** 2)))
    med_all_kept = float(np.median(e_all))
    # also compute residual on ALL original correspondences (inliers only with e_orig < 15px) for apples-to-apples
    orig_idx = np.arange(len(R0))
    e_orig = np.linalg.norm(rays_err(x, np.concatenate([np.full(len(m[2]), m[0], np.int32) for m in matches]),
                                      np.concatenate([np.full(len(m[2]), m[1], np.int32) for m in matches]),
                                      np.concatenate([m[2] for m in matches]), np.concatenate([m[3] for m in matches])), axis=1)
    inl_all = e_orig < 10.0
    rms_in10 = float(np.sqrt(np.mean(e_orig[inl_all] ** 2))) if inl_all.any() else 999.0
    med_in10 = float(np.median(e_orig[inl_all])) if inl_all.any() else 999.0

    corr = _rodrigues_batch(x[:3 * n].reshape(n, 3))
    return {
        "R": corr @ R0, "fscale": float(x[3 * n]), "k1": float(x[3 * n + 1]),
        "k2": float(x[3 * n + 2]) if use_k2 else 0.0,
        "rms_before": round(rms0, 3), "median_before": round(med0, 3),
        "rms_after_kept": round(rms_all_kept, 3), "median_after_kept": round(med_all_kept, 3),
        "rms_in10": round(rms_in10, 3), "median_in10": round(med_in10, 3),
        "n_kept": int(len(ii)), "ba_s": round(dt, 2),
    }


def get_matches_and_cams(tag, folder_path, frame_filter=None):
    z = CACHE / f"ba_cache_{tag}.npz"
    metas = [read_frame_meta(f) for f in folder_path]
    cams = [FrameCamera.from_meta(m) for m in metas]
    if z.exists():
        d = np.load(z, allow_pickle=True)
        matches = []
        M = int(d["n_pairs"])
        for k in range(M):
            i = int(d[f"i_{k}"]); j = int(d[f"j_{k}"])
            matches.append((i, j, d[f"pi_{k}"], d[f"pj_{k}"]))
        return metas, cams, matches

    pairs = candidate_pairs(cams, max_partners=4 if len(cams) <= 24 else 3)
    with ThreadPoolExecutor(4) as ex:
        feats = list(ex.map(lambda c: detect_features(c.path, work_size=1300, nfeatures=5000), cams))
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda p: (p[0], p[1], match_pair(feats[p[0]], feats[p[1]], cams[p[0]], cams[p[0]].R, cams[p[1]], cams[p[1]].R, max_matches=160)), pairs))
    matches = [(i, j, r[0], r[1]) for (i, j, r) in res if r is not None]
    save_d = {f"i_{k}": m[0] for k, m in enumerate(matches)}
    for k, (i, j, pi, pj) in enumerate(matches):
        save_d[f"i_{k}"] = np.array(i)
        save_d[f"j_{k}"] = np.array(j)
        save_d[f"pi_{k}"] = pi
        save_d[f"pj_{k}"] = pj
    save_d["n_pairs"] = np.array(len(matches))
    np.savez(z, **save_d)
    return metas, cams, matches


if __name__ == "__main__":
    configs = [
        ("G0_current_k1_lin", dict(use_k2=False, robust_irls=False, rounds=2)),
        ("G1_k1k2_lin", dict(use_k2=True, robust_irls=False, rounds=2)),
        ("G2_k1_irls", dict(use_k2=False, robust_irls=True, rounds=3)),
        ("G3_k1k2_irls", dict(use_k2=True, robust_irls=True, rounds=3)),
        ("G4_k1k2_irls_looseprior", dict(use_k2=True, robust_irls=True, rounds=3, prior_sig=(3.0, 3.0, 5.0))),
        ("G5_k1k2_irls_focal02", dict(use_k2=True, robust_irls=True, rounds=3, focal_sig=0.02)),
    ]

    sets = []
    for folder in ["100_0640", "100_0639", "100_0630"]:
        d = Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder
        files = sorted(str(p) for p in d.glob("*.JPG"))
        sets.append((folder, files, None))

    # synthetic jitter set with known true poses
    from tests.make_synthetic import make_set
    syn_dir = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/room25_ba")
    if not (syn_dir / "_manifest.json").exists():
        make_set("C:/WorkBuddyShared/data/pano-samples/equirect_threejs.jpg", str(syn_dir),
                 frame_width=1200, pose_jitter=1.2, exposure_jitter=0.05, seed=31)
    sfiles = sorted(str(p) for p in syn_dir.glob("PANO_*.JPG"))
    sets.append(("syn_jit1.2", sfiles, json.loads((syn_dir / "_manifest.json").read_text())["frames"]))

    results = []
    for name, files, syn_frames in sets:
        metas, cams, matches = get_matches_and_cams(name, files)
        R0 = np.stack([c.R for c in cams])
        f0, cx, cy = cams[0].focal, cams[0].cx, cams[0].cy
        R_true = None
        if syn_frames is not None:
            R_true = np.stack([rotation_world_to_cam(f["yaw"] + f["jitter_deg"][0], f["pitch"] + f["jitter_deg"][1], f["roll"] + f["jitter_deg"][2]) for f in syn_frames])

        for cname, kw in configs:
            r = ba_solve(R0, matches, f0, cx, cy, **kw)
            extra = {}
            if R_true is not None:
                errs = [math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(r["R"][k].T @ R_true[k]) - 1) / 2)))) for k in range(len(R0))]
                base_err = [math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(R0[k].T @ R_true[k]) - 1) / 2)))) for k in range(len(R0))]
                extra = {"pose_err_before_deg": round(float(np.mean(base_err)), 3), "pose_err_after_deg": round(float(np.mean(errs)), 3), "pose_err_max_deg": round(float(np.max(errs)), 3)}
            rec = {"set": name, "cfg": cname, **{k: v for k, v in r.items() if k != "R"}, **extra}
            results.append(rec)
            print(f"{name:12s} {cname:28s} rms {r['rms_before']:.1f}->{r['rms_in10']:.2f} med_in10={r['median_in10']:.2f} k1={r['k1']:.3f} k2={r['k2']:.4f} fs={r['fscale']*100:.2f}% ba={r['ba_s']}s {extra}", flush=True)
    out_p = ROOT / "docs" / "round3_ba_results.json"
    out_p.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print("saved", out_p)
