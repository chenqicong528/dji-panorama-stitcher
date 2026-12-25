"""Color-compensation ablation on real DJI sets with the final pipeline code.

Part 1 (768px probe, current BA poses): overlap EV / chroma residuals for
  none / EXIF-only / scalar IRLS / smooth P0 / smooth P3 (default).
Part 2 (end-to-end stitch at width=2560 in isolated subprocesses):
  none_smooth / linear_scalar / final_smooth -> sky blockiness, sharpness, time, peak RSS.

Usage:
  python tests/iter_color_ablation.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.pano.align import refine_poses  # noqa: E402
from app.pano.blend import (accumulate_probe_maps, build_smooth_gain_maps,  # noqa: E402
                            exif_log_exposure, fit_scalar_gains)
from app.pano.camera import FrameCamera  # noqa: E402
from app.pano.geometry import full_canvas, warp_tiles_to_linear  # noqa: E402
from app.pano.metadata import read_frame_meta  # noqa: E402
from tests.final_regression import spawn_worker  # noqa: E402
from tests.quality_metrics import accumulate_rgb_probe, overlap_consistency  # noqa: E402


def run_probe_ablation() -> dict:
    cache_dir = Path("C:/WorkBuddyShared/cache/aeropano_iter_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, list[dict]] = {}
    for folder in ("100_0640", "100_0639", "100_0630"):
        d = Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder
        files = sorted(str(p) for p in d.glob("*.JPG"))
        metas = [read_frame_meta(f) for f in files]
        cams0 = [FrameCamera.from_meta(m) for m in metas]
        cams, al_info = refine_poses(cams0)
        rots = [c.R for c in cams]
        pc = full_canvas(768)
        probe_tiles = [warp_tiles_to_linear(metas[i], cams[i], rots[i], pc, power=3.0) for i in range(len(metas))]
        pl = accumulate_probe_maps(probe_tiles, pc.width, pc.height, pc.width, pc.height)
        rgb_w, wsum, cov = accumulate_rgb_probe(probe_tiles, pc.width, pc.height, pc.width, pc.height)
        # rgb_w is sum(lin*w); overlap_consistency expects the weighted MEAN linear RGB
        rgb_wmean = np.where(wsum[..., None] > 1e-6, rgb_w / np.maximum(wsum[..., None], 1e-6), 0.0)
        log_e = exif_log_exposure(metas)
        pdims = (pc.width, pc.height)
        pstats = (pl[0], pl[1], pl[2])

        def scalar_alpha(prior_strength: float):
            return fit_scalar_gains([], 1, 1, exif_log_e=-log_e, prior_strength=prior_strength,
                                    probe_stats=pstats, probe_dims=pdims)

        def gm_for(alpha, prior_strength=1.2, n_iter=4, sigma_rel=0.05, strength=0.85):
            return build_smooth_gain_maps([], 1, 1, alpha, n_iter=n_iter, sigma_rel=sigma_rel,
                                          strength=strength, probe_stats=pstats, probe_dims=pdims)[0]

        cands = [
            ("none_gain1", lambda i: 1.0),
            ("exif_only", lambda i: float(np.exp(-log_e[i]))),
        ]
        a_lin = scalar_alpha(1.2)
        cands.append(("scalar_irls_linear", lambda i, a=a_lin: float(np.exp(a[i]))))
        a_p0 = scalar_alpha(1.5)
        gm_p0 = gm_for(a_p0, prior_strength=1.5, n_iter=3, sigma_rel=0.05, strength=0.7)
        cands.append(("smooth_P0_old", lambda i, gm=gm_p0: gm[i]))
        a_p3 = scalar_alpha(1.2)
        gm_p3 = gm_for(a_p3)
        cands.append(("smooth_P3_final", lambda i, gm=gm_p3: gm[i]))

        results[folder] = []
        for name, fn in cands:
            m = overlap_consistency(rgb_wmean, wsum, cov, fn)
            m["cfg"] = name
            results[folder].append(m)
            print(f"[PROBE {folder}] {name}: evMed={m.get('ev_med_stops')} evP90={m.get('ev_p90_stops')} "
                  f"chrMed={m.get('chroma_med_pct')}% chrP90={m.get('chroma_p90_pct')}%", flush=True)
        (ROOT / "docs" / "final_color_probe_ablation.json").write_text(
            json.dumps({"alignment": {folder: "refine_poses k1+k2 IRLS"}, "sets": results}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        del probe_tiles, pl, rgb_w, wsum, cov
    return results


def run_render_ablation() -> list[dict]:
    out_root = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/final_regression_out")
    out_root.mkdir(parents=True, exist_ok=True)
    configs = [
        ("none_smooth", {"exposure": "none", "blend": "smooth"}),
        ("linear_scalar", {"exposure": "auto", "blend": "linear"}),
        ("final_smooth", {"exposure": "auto", "blend": "smooth"}),
    ]
    results = []
    for folder in ("100_0640", "100_0639", "100_0630"):
        d = Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder
        files = sorted(str(p) for p in d.glob("*.JPG"))
        for cname, kw in configs:
            out_jpg = out_root / f"abl_{folder}_2560_{cname}.jpg"
            opts = {"width": 2560, **kw}
            m = spawn_worker(out_jpg, files, opts, None)
            m["folder"] = folder
            m["cfg"] = cname
            results.append(m)
            print(f"[RENDER {folder} 2560] {cname}: sky={m['sky_med']}/{m['sky_p95']} bldgLap={m['bldg_lapVar']} "
                  f"meanRGB={m['mean_rgb']} t={m['pipe_s']}s peak={m['peak_mb']}MB", flush=True)
            (ROOT / "docs" / "final_color_render_ablation.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("all", "probe"):
        run_probe_ablation()
    if which in ("all", "render"):
        run_render_ablation()
    print("ABLATION DONE", which, flush=True)
