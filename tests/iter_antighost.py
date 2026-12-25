"""Anti-ghosting blend mode benchmark (isolated subprocess per configuration).

Measures on real DJI sets with the end-to-end pipeline:
  * ghosting: overlap textured-region edge contrast retention vs sharpest covering frame
  * sky: 16x16 blockiness median/P95
  * horizon Laplacian variance, alignment RMS, runtime, peak working set (MiB)
  * 1:1 crops of ghost hotspots for visual verification

Usage:
  python tests/iter_antighost.py sweep     # 7 configs on 100_0639 @4096
  python tests/iter_antighost.py final     # winner defaults vs smooth on all 4 real sets
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE_OUT = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/antighost_bench")


def canvas_from_result(res: dict):
    from app.pano.geometry import Canvas, full_canvas
    if res["kind"] == "sphere":
        return full_canvas(res["width"], lon_left=math.radians(res["initial_yaw"]))
    lon_left = (res["left"] / float(res["full_w"])) * 2.0 * math.pi - math.pi
    lon_span = (res["width"] / float(res["full_w"])) * 2.0 * math.pi
    lat_top = math.pi / 2.0 - (res["top"] / float(res["full_h"])) * math.pi
    lat_span = (res["height"] / float(res["full_h"])) * math.pi
    return Canvas(res["width"], res["height"], lon_left, lon_span, lat_top, lat_span)


def run_one(payload: dict) -> dict:
    import app.pano.pipeline as pipeline_mod
    from app.pano.pipeline import StitchOptions, stitch
    from app.pano.metadata import read_frame_meta
    from app.pano.blend import fit_scalar_gains, build_smooth_gain_maps, accumulate_probe_maps
    from app.pano.geometry import warp_tiles_to_linear
    from tests.final_regression import peak_working_set_mb
    from tests.quality_metrics import sky_blockiness
    from tests.ghost_metrics import overlap_gradient_reference, edge_retention_metrics, horizon_sharpness

    out_jpg = payload["out"]
    opts = StitchOptions(**payload["opts"])

    # Capture the exact refined cameras and gain maps produced inside this stitch() run
    captured = {}
    orig_refine = pipeline_mod.refine_poses
    orig_gm = pipeline_mod.build_smooth_gain_maps
    orig_alpha = pipeline_mod.fit_scalar_gains

    def wrap_refine(cams, *a, **kw):
        res = orig_refine(cams, *a, **kw)
        captured["cams"] = res[0]
        return res

    def wrap_gm(*a, **kw):
        res = orig_gm(*a, **kw)
        captured["gm"] = res[0]
        return res

    def wrap_alpha(*a, **kw):
        res = orig_alpha(*a, **kw)
        captured["alpha"] = res
        return res

    pipeline_mod.refine_poses = wrap_refine
    pipeline_mod.build_smooth_gain_maps = wrap_gm
    pipeline_mod.fit_scalar_gains = wrap_alpha
    try:
        t0 = time.time()
        res = stitch(payload["files"], out_jpg, opts)
        wall = time.time() - t0
    finally:
        pipeline_mod.refine_poses = orig_refine
        pipeline_mod.build_smooth_gain_maps = orig_gm
        pipeline_mod.fit_scalar_gains = orig_alpha

    img = np.asarray(Image.open(out_jpg).convert("RGB"))
    sky = sky_blockiness(img)
    sharp = horizon_sharpness(img)

    cams = captured["cams"]
    rots = [c.R for c in cams]
    metas = [read_frame_meta(f) for f in payload["files"]]
    ev_c = canvas_from_result(res)
    alpha = captured.get("alpha") if opts.blend in ("linear", "smooth") else None
    gm = captured.get("gm")
    gmax, ov = overlap_gradient_reference(metas, cams, rots, ev_c, alpha, gm)
    er = edge_retention_metrics(img, gmax, ov)

    al = res.get("alignment") or {}
    out = {
        "tag": payload["tag"], "folder": payload["folder"],
        "blend": opts.blend, "width": res["width"], "height": res["height"],
        "pipe_s": res["seconds"], "wall_s": round(wall, 2), "peak_mb": peak_working_set_mb(),
        "rms_before": al.get("rms_before_px"), "rms_after": al.get("rms_after_px"), "med_after": al.get("median_after_px"),
        "seam_kind": res.get("seam_kind"),
        "sky_med": sky["sky_blk_med"], "sky_p95": sky["sky_blk_p95"],
        **sharp, **er,
    }

    crop_dir = Path(payload.get("crop_dir", str(CACHE_OUT / "crops")))
    crop_dir.mkdir(parents=True, exist_ok=True)
    H, W = img.shape[:2]
    if payload["folder"] == "100_0639":
        boxes = {
            "ghost_A": (1700 / 6144, 1300 / 3072, 2460 / 6144, 1860 / 3072),
            "ghost_B": (1536 / 6144, 1380 / 3072, 2336 / 6144, 1740 / 3072),
        }
        for bname, (fx0, fy0, fx1, fy1) in boxes.items():
            x0, y0, x1, y1 = int(fx0 * W), int(fy0 * H), int(fx1 * W), int(fy1 * H)
            tw, th = (760, 560) if W >= 6144 else (x1 - x0, y1 - y0)
            c = Image.fromarray(img[y0:y1, x0:x1]).resize((tw, th), Image.LANCZOS)
            c.save(crop_dir / f"{payload['folder']}_{bname}_{payload['tag']}.jpg", quality=96)
    (Path(out_jpg).with_suffix(".json")).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def spawn(payload: dict) -> dict:
    CACHE_OUT.mkdir(parents=True, exist_ok=True)
    code = (
        "import sys, json; sys.path.insert(0, r'" + str(ROOT) + "');"
        "from tests.iter_antighost import run_one;"
        "r = run_one(json.loads(sys.argv[1]));"
        "print('RESULT_JSON:' + json.dumps(r))"
    )
    proc = subprocess.run([sys.executable, "-c", code, json.dumps(payload)],
                          capture_output=True, text=True, cwd=str(ROOT))
    if proc.returncode != 0:
        raise RuntimeError(f"worker failed for {payload['tag']}:\n{proc.stderr[-3000:]}")
    for line in proc.stdout.splitlines():
        if line.startswith("RESULT_JSON:"):
            return json.loads(line[len("RESULT_JSON:"):])
    raise RuntimeError("no JSON in worker output: " + proc.stdout[-800:])


def files_of(folder: str) -> list[str]:
    return sorted(str(p) for p in (Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder).glob("*.JPG"))


def print_row(r: dict) -> None:
    print(f"[{r['folder']} {r['width']}] {r['tag']}: loss={r['edge_contrast_loss_pct']}% "
          f"dilSmear={r.get('smear_loss_pct')}% dilRetMed={r.get('edge_ret_dil_med')} horLap={r['horizon_lapVar']} "
          f"sky={r['sky_med']}/{r['sky_p95']} rms={r['rms_after']} t={r['pipe_s']}s peak={r['peak_mb']:.0f}MiB seam={r['seam_kind']}", flush=True)


def run_sweep() -> None:
    files = files_of("100_0639")
    configs = [
        ("smooth_old", {"blend": "smooth"}),
        ("seam_dp1280_sig2.0", {"blend": "seam", "seam_width": 1280, "seam_feather_sigma": 2.0, "seam_method": "dp_color"}),
        ("seam_dp1536_sig2.0", {"blend": "seam", "seam_width": 1536, "seam_feather_sigma": 2.0, "seam_method": "dp_color"}),
        ("seam_dp1536_sig2.5", {"blend": "seam", "seam_width": 1536, "seam_feather_sigma": 2.5, "seam_method": "dp_color"}),
        ("seam_dp1920_sig2.0", {"blend": "seam", "seam_width": 1920, "seam_feather_sigma": 2.0, "seam_method": "dp_color"}),
        ("multiband_dp_fixed", {"blend": "multiband"}),
    ]
    rows = []
    for tag, kw in configs:
        out = str(CACHE_OUT / f"sweep_100_0639_4096_{tag}.jpg")
        r = spawn({"tag": tag, "folder": "100_0639", "files": files, "out": out, "opts": {"width": 4096, **kw}})
        rows.append(r)
        print_row(r)
        (ROOT / "docs" / "antighost_sweep_100_0639.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("SWEEP DONE", flush=True)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "sweep"
    if mode == "sweep":
        run_sweep()
