"""Round-2 parameter sweep with ground-truth PSNR/SSIM + real sky smoothness metrics."""
from __future__ import annotations

import gc
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.pano.pipeline import StitchOptions, stitch
from tests.check_stitch import compare_with_ground_truth
from tests.quality_metrics import sky_blockiness
import numpy as np
from PIL import Image

CONFIGS = [
    ("P0_current_1.5_3_05_07", dict(gain_prior_strength=1.5, gm_n_iter=3, gm_sigma_rel=0.05, gm_strength=0.7, blend="smooth")),
    ("P1_wide_1.5_4_08_08", dict(gain_prior_strength=1.5, gm_n_iter=4, gm_sigma_rel=0.08, gm_strength=0.8, blend="smooth")),
    ("P2_mid_1.2_4_065_08", dict(gain_prior_strength=1.2, gm_n_iter=4, gm_sigma_rel=0.065, gm_strength=0.8, blend="smooth")),
    ("P3_tight_1.2_4_05_085", dict(gain_prior_strength=1.2, gm_n_iter=4, gm_sigma_rel=0.05, gm_strength=0.85, blend="smooth")),
    ("P4_scalar_only_linear", dict(gain_prior_strength=1.5, blend="linear")),
    ("P5_gentle_1.2_4_09_065", dict(gain_prior_strength=1.2, gm_n_iter=4, gm_sigma_rel=0.09, gm_strength=0.65, blend="smooth")),
]


def run_syn():
    import subprocess
    from tests.make_synthetic import make_set
    syn_root = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp")
    syn_root.mkdir(parents=True, exist_ok=True)
    sets = [
        ("room25_exp", str(syn_root / "room25_exp"), "room", "C:/WorkBuddyShared/data/pano-samples/equirect_threejs.jpg", dict(frame_width=1200, pose_jitter=0.5, exposure_jitter=0.15, seed=21, mode="sphere")),
        ("sky25_exp", str(syn_root / "sky25_exp"), "sky", "C:/WorkBuddyShared/data/pano-samples/sky_polyhaven.jpg", dict(frame_width=1200, pose_jitter=0.4, exposure_jitter=0.12, seed=22, mode="sphere")),
    ]
    # ensure ground truth marker is the clean equirect without exposure jitter: make_set writes ground truth
    for tag, out_dir, short, src, kw in sets:
        if not Path(out_dir, "_manifest.json").exists():
            make_set(src, out_dir, **kw)
            # regenerate ground truth from clean source (make_set already saves _ground_truth.jpg)

    all_res = {}
    out_dir = syn_root / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    for tag, set_dir, short, src, kw in sets:
        files = sorted(str(p) for p in Path(set_dir).glob("PANO_*.JPG"))
        all_res[short] = []
        for name, kw_opts in CONFIGS:
            o = Path(out_dir, f"{short}_{name}.jpg")
            t0 = time.time()
            res = stitch(files, str(o), StitchOptions(width=2048, refine=True, exposure="auto", **kw_opts))
            m, _ = compare_with_ground_truth(str(o), str(Path(set_dir) / "_ground_truth.jpg"), res["initial_yaw"], res["full_w"], res["full_h"], res["left"], res["top"])
            m.update({"cfg": name, "wall_s": round(time.time() - t0, 2), "pipe_s": res["seconds"], "rms_after": res["alignment"].get("rms_after_px")})
            all_res[short].append(m)
            print(f"[SYN {short}] {name}: PSNR={m['psnr_db']} SSIM={m['ssim']} MAE={m['mae']} shift=({m['shift_dx']},{m['shift_dy']}) rms={m['rms_after']} t={res['seconds']}s", flush=True)
            gc.collect()
    return all_res


def run_real():
    from tests.iter_rounds import load_real_set, fit_alpha_lum, fit_alpha_lum_channel
    from app.pano.blend import accumulate_probe_maps, fit_scalar_gains, build_smooth_gain_maps
    from tests.quality_metrics import accumulate_rgb_probe, overlap_consistency, sky_blockiness
    from app.pano.geometry import full_canvas
    from app.pano.pipeline import _plan_canvas

    out_dir = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/out_real")
    out_dir.mkdir(parents=True, exist_ok=True)
    res_out = {}
    for folder in ["100_0640", "100_0639", "100_0630"]:
        metas, cams, info = load_real_set(folder)
        rots = [c.R for c in cams]
        width = 2560
        canvas = full_canvas(width)
        pc = canvas.at_width(768)
        from app.pano.geometry import warp_tiles_to_linear
        probe_tiles = [warp_tiles_to_linear(m, cams[i], rots[i], pc, power=3.0) for i, m in enumerate(metas)]
        pl = accumulate_probe_maps(probe_tiles, pc.width, pc.height, pc.width, pc.height)
        rgb_w, wsum, cov = accumulate_rgb_probe(probe_tiles, pc.width, pc.height, pc.width, pc.height)
        rgb_wmean = np.where(wsum[..., None] > 1e-6, rgb_w / np.maximum(wsum[..., None], 1e-6), 0.0)
        from app.pano.blend import exif_log_exposure
        logE = exif_log_exposure(metas)
        res_out[folder] = []
        for name, kw_opts in CONFIGS:
            if kw_opts["blend"] == "smooth":
                alpha = fit_scalar_gains([], 1, 1, exif_log_e=-logE, prior_strength=kw_opts["gain_prior_strength"], probe_stats=(pl[0], pl[1], pl[2]), probe_dims=(pc.width, pc.height))
                gm, _ = build_smooth_gain_maps([], 1, 1, alpha, n_iter=kw_opts["gm_n_iter"], sigma_rel=kw_opts["gm_sigma_rel"], strength=kw_opts["gm_strength"], probe_stats=(pl[0], pl[1], pl[2]), probe_dims=(pc.width, pc.height))
                ov = overlap_consistency(rgb_wmean, wsum, cov, lambda i, g=gm: g[i])
            else:
                alpha = fit_scalar_gains([], 1, 1, exif_log_e=-logE, prior_strength=kw_opts["gain_prior_strength"], probe_stats=(pl[0], pl[1], pl[2]), probe_dims=(pc.width, pc.height))
                ov = overlap_consistency(rgb_wmean, wsum, cov, lambda i, a=alpha: float(np.exp(a[i])))
            o = out_dir / f"{folder}_{name}.jpg"
            t0 = time.time()
            stitch(files_for(folder), str(o), StitchOptions(width=width, refine=False, exposure="auto", blend=kw_opts["blend"], gain_prior_strength=kw_opts["gain_prior_strength"], gm_n_iter=kw_opts.get("gm_n_iter", 3), gm_sigma_rel=kw_opts.get("gm_sigma_rel", 0.05), gm_strength=kw_opts.get("gm_strength", 0.7)))
            # note: stitch re-fits its own gains with same options -> metrics match output
            img = np.asarray(Image.open(o).convert("RGB"))
            sky = sky_blockiness(img)
            r = {"cfg": name, **ov, **sky}
            res_out[folder].append(r)
            print(f"[REAL {folder}] {name}: evMed={ov['ev_med_stops']} evP90={ov['ev_p90_stops']} chrMed={ov['chroma_med_pct']}% skyP95={sky['sky_blk_p95']}", flush=True)
            gc.collect()
        del probe_tiles, pl
    return res_out


def files_for(folder):
    d = Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder
    return sorted([str(p) for p in d.iterdir() if p.suffix.lower() == ".jpg"])


if __name__ == "__main__":
    part = sys.argv[1] if len(sys.argv) > 1 else "syn"
    out = run_syn() if part == "syn" else run_real()
    p = ROOT / "docs" / f"round2_{part}_results.json"
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print("saved", p)
