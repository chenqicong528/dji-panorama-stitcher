"""Final end-to-end verification of the anti-ghosting `seam` engine (isolated subprocesses).

Saves measured metrics to docs/antighost_final_results.json and 1:1 hotspot crops to
a shared cache directory for visual comparison figures.

Usage:
  python tests/final_antighost_verify.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/antighost_final")
SYN_CACHE = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp")


def run_one(payload: dict) -> dict:
    from app.pano.pipeline import StitchOptions, stitch
    from tests.final_regression import peak_working_set_mb
    from tests.quality_metrics import sky_blockiness
    from tests.ghost_metrics import horizon_sharpness, grad_mag_u8
    from tests.check_stitch import compare_with_ground_truth
    import cv2

    opts = StitchOptions(**payload["opts"])
    t0 = time.time()
    res = stitch(payload["files"], payload["out"], opts)
    wall = round(time.time() - t0, 2)
    img = np.asarray(Image.open(payload["out"]).convert("RGB"))
    H, W = img.shape[:2]
    sky = sky_blockiness(img)
    sharp = horizon_sharpness(img)
    al = res.get("alignment") or {}

    out = {
        "tag": payload["tag"], "group": payload["group"], "folder": payload.get("folder"),
        "opts": payload["opts"],
        "blend": res["blend"], "exposure": res["exposure"], "width": W, "height": H, "kind": res["kind"],
        "pipe_s": res["seconds"], "wall_s": wall, "peak_mb": peak_working_set_mb(),
        "rms_before": al.get("rms_before_px"), "rms_after": al.get("rms_after_px"), "med_after": al.get("median_after_px"),
        "k1": al.get("k1"), "k2": al.get("k2"), "seam_kind": res.get("seam_kind"),
        "sky_med": sky["sky_blk_med"], "sky_p95": sky["sky_blk_p95"],
        **sharp,
        "mean_rgb": [round(float(v), 1) for v in img.reshape(-1, 3).mean(axis=0)],
    }

    if payload.get("gt"):
        m, _ = compare_with_ground_truth(payload["out"], payload["gt"], res["initial_yaw"],
                                         res["full_w"], res["full_h"], res["left"], res["top"])
        out.update(m)

    crop_dir = OUT_DIR / "crops"
    crop_dir.mkdir(parents=True, exist_ok=True)
    if payload.get("folder") == "100_0639":
        # Exact 1:1 native crop over the ghost hotspot (no rescaling)
        x0 = int(round(1400 / 6144.0 * W))
        y0 = int(round(1340 / 3072.0 * H))
        cw = int(round(1200 / 6144.0 * W))
        ch = int(round(450 / 3072.0 * H))
        x1, y1 = min(W, x0 + cw), min(H, y0 + ch)
        crop = img[y0:y1, x0:x1]
        g = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32)
        out["ghost_crop_lapVar"] = round(float(cv2.Laplacian(g, cv2.CV_32F, ksize=3).var()), 1)
        Image.fromarray(crop).save(crop_dir / f"100_0639_1to1_{payload['tag']}.jpg", quality=97)

    Path(payload["out"] + ".json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def spawn(payload: dict) -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    code = (
        "import sys, json; sys.path.insert(0, r'" + str(ROOT) + "');"
        "from tests.final_antighost_verify import run_one;"
        "print('VJSON:' + json.dumps(run_one(json.loads(sys.argv[1]))))"
    )
    pr = subprocess.run([sys.executable, "-c", code, json.dumps(payload)], capture_output=True, text=True, cwd=str(ROOT))
    if pr.returncode != 0:
        raise RuntimeError(f"worker {payload['tag']} failed:\n{pr.stderr[-3000:]}")
    for line in pr.stdout.splitlines():
        if line.startswith("VJSON:"):
            return json.loads(line[6:])
    raise RuntimeError("no worker JSON: " + pr.stdout[-800:])


def real_files(folder: str) -> list[str]:
    return sorted(str(p) for p in (Path(r"C:\Users\Administrator\Desktop\PANORAMA") / folder).glob("*.JPG"))


def main() -> None:
    results: list[dict] = []
    doc_p = ROOT / "docs" / "antighost_final_results.json"

    def run_batch(group, folder, tags_opts, files, gt=None):
        for tag, kw in tags_opts:
            out_jpg = str(OUT_DIR / f"{folder}_{tag}.jpg")
            payload = {"group": group, "folder": folder, "tag": tag, "files": files, "out": out_jpg, "opts": kw}
            if gt:
                payload["gt"] = gt
            r = spawn(payload)
            results.append(r)
            doc_p.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[{group} {folder}] {tag}: {W_H(r)} blend={r['blend']} t={r['pipe_s']}s peak={r['peak_mb']:.0f}MiB "
                  f"rms={r['rms_before']}->{r['rms_after']} sky={r['sky_med']}/{r['sky_p95']} horLap={r['horizon_lapVar']} "
                  f"ghostLap={r.get('ghost_crop_lapVar')} PSNR={r.get('psnr_db')} SSIM={r.get('ssim')}", flush=True)

    def W_H(r):
        return f"{r['width']}x{r['height']}"

    # 1. Real 6K auto-width defaults: old smooth vs new seam on 3 sphere sets + 1 partial
    for folder in ("100_0639", "100_0640", "100_0630", "100_0641"):
        run_batch("real_auto", folder,
                  [("smooth_auto", {"blend": "smooth"}), ("seam_default_auto", {})],
                  real_files(folder))

    # 2. 4096 horizontal comparison on 100_0640: smooth vs seam vs fixed multiband
    run_batch("real_4096_modes", "100_0640",
              [("smooth_4096", {"width": 4096, "blend": "smooth"}),
               ("seam_4096", {"width": 4096}),
               ("multiband_fixed_4096", {"width": 4096, "blend": "multiband"})],
              real_files("100_0640"))

    # 3. Synthetic ground-truth non-parallax regression (no degradation check)
    for label, sdir in [("room25_exp", SYN_CACHE / "room25_exp"), ("sky25_exp", SYN_CACHE / "sky25_exp")]:
        files = sorted(str(p) for p in sdir.glob("PANO_*.JPG"))
        gt = str(sdir / "_ground_truth.jpg")
        run_batch("synthetic_gt", label,
                  [("smooth_2048", {"width": 2048, "blend": "smooth"}),
                   ("seam_2048", {"width": 2048}),
                   ("seam_auto_6144", {})],
                  files, gt=gt)

    print("FINAL ANTIGHOST VERIFY DONE", flush=True)


if __name__ == "__main__":
    main()
