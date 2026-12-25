"""Benchmark GPU-accelerated default engine vs CPU on real & ground-truth sets.

Each configuration runs in an isolated subprocess to measure clean wall/pipeline
times, peak process RAM and peak GPU VRAM footprint (CuPy memory pool high-water mark).

Usage:
  python tests/bench_gpu_color.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/gpu_bench_out")
SYN = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp")


def run_one(payload: dict) -> dict:
    import cv2
    import numpy as np
    from PIL import Image
    from app.pano.pipeline import StitchOptions, stitch
    from tests.final_regression import peak_working_set_mb
    from tests.quality_metrics import sky_blockiness
    from tests.ghost_metrics import horizon_sharpness

    opts = StitchOptions(**payload["opts"])
    t0 = time.time()
    res = stitch(payload["files"], payload["out"], opts)
    wall = round(time.time() - t0, 2)

    vram_used_mb = 0.0
    if payload["opts"].get("use_gpu", True):
        try:
            from app.pano.gpu import get_gpu
            g = get_gpu()
            if g is not None:
                pool = g.cp.get_default_memory_pool()
                vram_used_mb = round(pool.total_bytes() / (1024 * 1024), 1)
        except Exception:
            pass

    img = np.asarray(Image.open(payload["out"]).convert("RGB"))
    H, W = img.shape[:2]
    sky = sky_blockiness(img)
    sharp = horizon_sharpness(img)
    al = res.get("alignment") or {}
    out = {
        "group": payload["group"], "folder": payload.get("folder"), "tag": payload["tag"],
        "opts": payload["opts"], "blend": res["blend"], "seam_kind": res.get("seam_kind"),
        "width": W, "height": H, "pipe_s": res["seconds"], "wall_s": wall,
        "ram_peak_mb": peak_working_set_mb(), "gpu_pool_mb": vram_used_mb,
        "rms_before": al.get("rms_before_px"), "rms_after": al.get("rms_after_px"), "med_after": al.get("median_after_px"),
        "sky_med": sky["sky_blk_med"], "sky_p95": sky["sky_blk_p95"],
        **sharp,
    }

    if payload.get("gt"):
        from tests.check_stitch import compare_with_ground_truth
        m, _ = compare_with_ground_truth(payload["out"], payload["gt"], res["initial_yaw"],
                                         res["full_w"], res["full_h"], res["left"], res["top"])
        out.update(m)

    crop_dir = OUT_DIR / "crops"
    crop_dir.mkdir(parents=True, exist_ok=True)
    if payload.get("folder") == "100_0640" and payload["opts"].get("width") is None:
        # Geographic screenshot box x_ref=4550..5750, y=1600..2600 relative to lon_left=27.16 deg
        yref = 27.16
        shift = (yref - res["initial_yaw"]) * (W / 360.0)
        x0 = int(round(4550 + shift)) % W
        if x0 + 1200 <= W:
            cp_ = img[1600:2600, x0:x0 + 1200]
        else:
            cp_ = np.concatenate([img[1600:2600, x0:], img[1600:2600, :x0 + 1200 - W]], axis=1)
        Image.fromarray(cp_).save(crop_dir / f"color_patch_{payload['tag']}.png")
        c_trk = img[1850:2450, 850:1750]
        Image.fromarray(c_trk).save(crop_dir / f"track_{payload['tag']}.png")
    if payload.get("folder") == "100_0639" and payload["opts"].get("width") is None:
        x0, y0 = int(round(1400 * W / 6144)), int(round(1340 * H / 3072))
        cw, ch = int(round(1200 * W / 6144)), int(round(450 * H / 3072))
        c_gh = img[y0:y0 + ch, x0:x0 + cw]
        Image.fromarray(c_gh).save(crop_dir / f"ghost_{payload['tag']}.jpg", quality=96)
        g_ = cv2.cvtColor(c_gh, cv2.COLOR_RGB2GRAY).astype(np.float32)
        out["ghost_crop_lapVar"] = round(float(cv2.Laplacian(g_, cv2.CV_32F, ksize=3).var()), 1)

    Path(payload["out"] + ".json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def spawn(payload: dict) -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    code = (
        "import sys, json; sys.path.insert(0, r'" + str(ROOT) + "');"
        "from tests.bench_gpu_color import run_one;"
        "print('BJ:' + json.dumps(run_one(json.loads(sys.argv[1]))))"
    )
    pr = subprocess.run([sys.executable, "-c", code, json.dumps(payload)], capture_output=True, text=True, cwd=str(ROOT))
    if pr.returncode != 0:
        raise RuntimeError(f"worker failed {payload['tag']}:\n{pr.stderr[-3000:]}")
    for line in pr.stdout.splitlines():
        if line.startswith("BJ:"):
            return json.loads(line[3:])
    raise RuntimeError("missing worker JSON: " + pr.stdout[-500:])


def real_files(folder: str) -> list[str]:
    return sorted(str(p) for p in (Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder).glob("*.JPG"))


def main() -> None:
    doc_p = ROOT / "docs" / "gpu_color_bench_results.json"
    results = json.loads(doc_p.read_text(encoding="utf-8")) if doc_p.exists() else []
    done_keys = {(r["group"], r["tag"]) for r in results}

    def do(group, folder, tag, opts, files, gt=None):
        if (group, tag) in done_keys:
            print(f"SKIP already done: {group} {tag}", flush=True)
            return
        out_jpg = str(OUT_DIR / f"{folder}_{tag}.jpg")
        payload = {"group": group, "folder": folder, "tag": tag, "opts": opts, "files": files, "out": out_jpg}
        if gt:
            payload["gt"] = gt
        r = spawn(payload)
        results.append(r)
        doc_p.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[{group} {folder}] {tag}: {r['width']}x{r['height']} t={r['pipe_s']}s (wall {r['wall_s']}s) "
              f"RAM={r['ram_peak_mb']:.0f}MiB VRAMpool={r['gpu_pool_mb']}MiB rms={r['rms_before']}->{r['rms_after']} "
              f"sky={r['sky_med']}/{r['sky_p95']} horLap={r['horizon_lapVar']} ghLap={r.get('ghost_crop_lapVar')} "
              f"PSNR={r.get('psnr_db')} SSIM={r.get('ssim')}", flush=True)

    # 1. Real sets on GPU default
    for folder in ("100_0640", "100_0639", "100_0630", "100_0641"):
        do("real_gpu", folder, "gpu_default", {}, real_files(folder))

    # 2. CPU same-code baseline on 100_0640 6K (verifies CPU fallback too)
    do("real_cpu_same_code", "100_0640", "cpu_default_same_code", {"use_gpu": False}, real_files("100_0640"))
    do("real_cpu_same_code", "100_0639", "cpu_100_0639_same_code", {"use_gpu": False}, real_files("100_0639"))

    # 3. Synthetic ground-truth non-parallax regression on GPU default
    for label, sdir in [("room25_exp", SYN / "room25_exp"), ("sky25_exp", SYN / "sky25_exp")]:
        files = sorted(str(p) for p in sdir.glob("PANO_*.JPG"))
        gt = str(sdir / "_ground_truth.jpg")
        do("syn_gpu", label, "gpu_2048", {"width": 2048}, files, gt=gt)
        do("syn_gpu", label, "gpu_auto_6144", {}, files, gt=gt)

    print("GPU COLOR BENCH DONE", flush=True)


if __name__ == "__main__":
    main()
