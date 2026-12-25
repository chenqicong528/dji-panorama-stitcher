"""Final end-to-end regression & blend-mode benchmark (isolated subprocess per run).

Usage:
  shpy tests/final_regression.py run
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def peak_working_set_mb() -> float:
    """Peak working set of the current Windows process in MiB (stdlib ctypes)."""
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            *[(name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize",
                "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                "PagefileUsage", "PeakPagefileUsage",
            )],
        ]

    counters = PMC()
    counters.cb = ctypes.sizeof(PMC)
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    ok = psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    if not ok:
        return 0.0
    return round(counters.PeakWorkingSetSize / (1024.0 * 1024.0), 1)


def sharpness_metrics(img_u8: np.ndarray) -> dict:
    H, W = img_u8.shape[:2]
    # Building facade crop identical to tests/iter_seams.py (fractional coords on 3072x1536: x 800..1800, y 850..1250)
    b_crop = img_u8[int(0.55 * H):int(0.81 * H), int(0.26 * W):int(0.59 * W)]
    # Horizon band (lat -15..+15 deg) excluding saturated sky highlights
    h_band = img_u8[int((90 - 15) / 180 * H):int((90 + 15) / 180 * H)]
    g_b = cv2.cvtColor(b_crop, cv2.COLOR_RGB2GRAY).astype(np.float32)
    g_h = cv2.cvtColor(h_band, cv2.COLOR_RGB2GRAY).astype(np.float32)
    lap_b = cv2.Laplacian(g_b, cv2.CV_32F, ksize=3)
    lap_h = cv2.Laplacian(g_h, cv2.CV_32F, ksize=3)
    mask_h = h_band.max(axis=2) < 245
    return {
        "bldg_lapVar": round(float(lap_b.var()), 1),
        "horizon_lapVar": round(float(lap_h[mask_h].var()), 1),
        "mean_rgb": [round(float(v), 1) for v in img_u8.reshape(-1, 3).mean(axis=0)],
    }


def run_worker(out_jpg: str, files: list[str], opts_kwargs: dict, ground_truth: str | None) -> dict:
    from app.pano.pipeline import StitchOptions, stitch
    from tests.check_stitch import compare_with_ground_truth
    from tests.quality_metrics import sky_blockiness

    opts = StitchOptions(**opts_kwargs)
    t0 = time.time()
    res = stitch(files, out_jpg, opts)
    wall_s = round(time.time() - t0, 2)
    img = np.asarray(Image.open(out_jpg).convert("RGB"))
    sky = sky_blockiness(img)
    al = res.get("alignment") or {}
    out = {
        "width": res["width"], "height": res["height"], "kind": res["kind"],
        "blend": res["blend"], "exposure": res["exposure"],
        "pipe_s": res["seconds"], "wall_s": wall_s, "peak_mb": peak_working_set_mb(),
        "rms_before": al.get("rms_before_px"), "rms_after": al.get("rms_after_px"),
        "med_after": al.get("median_after_px"),
        "k1": al.get("k1"), "k2": al.get("k2"),
        "seam_kind": res.get("seam_kind"),
        "gains_minmax": ([round(min(res["gains"]), 3), round(max(res["gains"]), 3)] if res.get("gains") else None),
        "sky_med": sky["sky_blk_med"], "sky_p95": sky["sky_blk_p95"],
        **sharpness_metrics(img),
    }
    if ground_truth and Path(ground_truth).exists():
        gt_m, _ = compare_with_ground_truth(
            out_jpg, ground_truth, res["initial_yaw"],
            res["full_w"], res["full_h"], res["left"], res["top"],
        )
        out.update(gt_m)
    Path(out_jpg + ".json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def spawn_worker(out_jpg: Path, files: list[str], opts_kwargs: dict, ground_truth: str | None) -> dict:
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"out": str(out_jpg), "files": files, "opts": opts_kwargs, "gt": ground_truth})
    code = (
        "import sys, json; sys.path.insert(0, r'" + str(ROOT) + "');"
        "from tests.final_regression import run_worker;"
        "p = json.loads(sys.argv[1]);"
        "r = run_worker(p['out'], p['files'], p['opts'], p['gt']);"
        "print('WORKER_JSON:' + json.dumps(r))"
    )
    proc = subprocess.run([sys.executable, "-c", code, payload], capture_output=True, text=True, cwd=str(ROOT))
    if proc.returncode != 0:
        raise RuntimeError(f"worker failed ({out_jpg}):\n{proc.stderr[-2000:]}")
    for line in proc.stdout.splitlines():
        if line.startswith("WORKER_JSON:"):
            return json.loads(line[len("WORKER_JSON:"):])
    raise RuntimeError("worker output missing JSON: " + proc.stdout[-500:])


def run_all() -> None:
    cache_root = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp")
    out_root = cache_root / "final_regression_out"
    out_root.mkdir(parents=True, exist_ok=True)

    syn_sets = [
        ("room25_jit0.5_exp0.15", cache_root / "room25_exp"),
        ("sky25_jit0.4_exp0.12", cache_root / "sky25_exp"),
        ("room25_jit1.2_exp0.05", cache_root / "room25_ba"),
    ]
    syn_configs = [
        ("no_comp_smooth", {"width": 2048, "exposure": "none", "blend": "smooth"}),
        ("P0_prev_smooth", {"width": 2048, "exposure": "auto", "blend": "smooth",
                            "gain_prior_strength": 1.5, "gm_n_iter": 3, "gm_sigma_rel": 0.05, "gm_strength": 0.7}),
        ("final_default_2048", {"width": 2048}),
        ("final_default_auto", {}),
    ]
    syn_results: dict[str, list[dict]] = {}
    for label, sdir in syn_sets:
        files = sorted(str(p) for p in sdir.glob("PANO_*.JPG"))
        gt = str(sdir / "_ground_truth.jpg")
        syn_results[label] = []
        for cname, opts in syn_configs:
            out_jpg = out_root / f"syn_{label}_{cname}.jpg"
            t0 = time.time()
            m = spawn_worker(out_jpg, files, opts, gt)
            m["set"] = label
            m["cfg"] = cname
            syn_results[label].append(m)
            print(f"[SYN {label}] {cname}: {m['width']}x{m['height']} PSNR={m.get('psnr_db')} SSIM={m.get('ssim')} "
                  f"MAE={m.get('mae')} shift=({m['shift_dx']},{m['shift_dy']}) rms={m['rms_before']}->{m['rms_after']} "
                  f"skyP95={m['sky_p95']} t={m['pipe_s']}s peak={m['peak_mb']}MB", flush=True)
    (ROOT / "docs" / "final_synthetic_regression.json").write_text(
        json.dumps(syn_results, ensure_ascii=False, indent=1), encoding="utf-8")

    real_dir = Path(r"C:\Users\Administrator\Desktop\PANORAMA\100_0640")
    real_files = sorted(str(p) for p in real_dir.glob("*.JPG"))
    real_results = []
    for blend in ("smooth", "multiband", "linear"):
        out_jpg = out_root / f"real_100_0640_4096_{blend}.jpg"
        m = spawn_worker(out_jpg, real_files, {"width": 4096, "blend": blend, "exposure": "auto"}, None)
        m["folder"] = "100_0640"
        m["blend"] = blend
        real_results.append(m)
        print(f"[REAL 100_0640 4096] {blend}: seam={m['seam_kind']} rms={m['rms_after']} med={m['med_after']} "
              f"sky={m['sky_med']}/{m['sky_p95']} bldgLap={m['bldg_lapVar']} horLap={m['horizon_lapVar']} "
              f"meanRGB={m['mean_rgb']} t={m['pipe_s']}s (wall {m['wall_s']}s) peak={m['peak_mb']}MB", flush=True)
    (ROOT / "docs" / "final_real_modes_4096.json").write_text(
        json.dumps(real_results, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ALL DONE", flush=True)


def refill_missing_peaks() -> None:
    """Re-run only rows whose peak RSS was recorded before the counter fix."""
    doc_p = ROOT / "docs" / "final_synthetic_regression.json"
    data = json.loads(doc_p.read_text(encoding="utf-8"))
    cache_root = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp")
    set_dirs = {
        "room25_jit0.5_exp0.15": cache_root / "room25_exp",
        "sky25_jit0.4_exp0.12": cache_root / "sky25_exp",
        "room25_jit1.2_exp0.05": cache_root / "room25_ba",
    }
    out_root = cache_root / "final_regression_out"
    opts_map = {
        "no_comp_smooth": {"width": 2048, "exposure": "none", "blend": "smooth"},
        "P0_prev_smooth": {"width": 2048, "exposure": "auto", "blend": "smooth",
                           "gain_prior_strength": 1.5, "gm_n_iter": 3, "gm_sigma_rel": 0.05, "gm_strength": 0.7},
        "final_default_2048": {"width": 2048},
        "final_default_auto": {},
    }
    changed = 0
    for label, rows in data.items():
        sdir = set_dirs[label]
        files = sorted(str(p) for p in sdir.glob("PANO_*.JPG"))
        gt = str(sdir / "_ground_truth.jpg")
        for idx, row in enumerate(rows):
            if row.get("peak_mb"):
                continue
            out_jpg = out_root / f"syn_{label}_{row['cfg']}.jpg"
            m = spawn_worker(out_jpg, files, opts_map[row["cfg"]], gt)
            m["set"] = label
            m["cfg"] = row["cfg"]
            rows[idx] = m
            changed += 1
            print(f"[REFILL {label}] {row['cfg']}: peak={m['peak_mb']}MB t={m['pipe_s']}s", flush=True)
    if changed:
        doc_p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Refilled {changed} rows")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "refill-peak":
        refill_missing_peaks()
    else:
        run_all()
