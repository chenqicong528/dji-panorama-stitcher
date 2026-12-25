"""Ground-truth parallax deghosting benchmark.

Builds a synthetic DJI 25-frame set with physically exact parallax from drone optical
center drift: near buildings on a 20 m shell, real sky at infinity, camera positions
drifting horizontally by N(0, drift_m) between sequential shots. Ground truth is the
clean equirectangular panorama seen from the origin without drift.

Compares blend modes (isolated subprocess per run) with PSNR / SSIM / MAE measured on:
  * full valid area (lat <= 42 deg)
  * building-band overlap area (lat in [-32, +10] deg AND >=2 frames covering) -- the
    exact region where multi-frame averaging produces parallax ghosting.

Usage:
  python tests/parallax_bench.py run
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE_ROOT = Path("C:/WorkBuddyShared/cache/parallax_bench")


def _ray_sphere_latlon(ox, oz, ux, uy, uz, R):
    b = ox * ux + oz * uz
    disc = np.maximum(0.0, b * b - (ox * ox + oz * oz - R * R))
    s = -b + np.sqrt(disc)
    qx = ox + s * ux
    qy = s * uy
    qz = oz + s * uz
    return np.arctan2(qx, qz), np.arcsin(np.clip(qy / R, -1.0, 1.0))


def _sample_equirect(img, lon, lat):
    H, W = img.shape[:2]
    mx = ((lon + math.pi) / (2 * math.pi) * W - 0.5).astype(np.float32)
    my = ((math.pi / 2 - lat) / math.pi * H - 0.5).astype(np.float32)
    return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)


def build_layers(src_sky, ew=4096, seed=123):
    rng = np.random.default_rng(seed)
    eh = ew // 2
    sky_np = np.asarray(Image.open(src_sky).convert("RGB").resize((ew, eh), Image.LANCZOS)).astype(np.float32)
    yy = np.linspace(math.pi / 2, -math.pi / 2, eh)[:, None]
    ground_mask = (yy < math.radians(-35)).astype(np.float32)
    far = sky_np * (1 - ground_mask[..., None]) + np.array([92, 98, 88], np.float32) * ground_mask[..., None]

    im_near = Image.new("RGB", (ew, eh), (0, 0, 0))
    im_mask = Image.new("L", (ew, eh), 0)
    dn, dm = ImageDraw.Draw(im_near), ImageDraw.Draw(im_mask)
    lon = 0.0
    nb = 0
    cols = np.array([[196, 190, 180], [178, 120, 96], [150, 160, 170], [210, 200, 188], [125, 134, 145]])
    while lon < 360.0:
        w_deg = rng.uniform(5.0, 11.0)
        top_lat = rng.uniform(-3.0, 9.0)
        bot_lat = rng.uniform(-38.0, -28.0)
        x0 = int(lon / 360.0 * ew)
        x1 = max(x0 + 4, int((lon + w_deg) / 360.0 * ew))
        y0 = int((90.0 - top_lat) / 180.0 * eh)
        y1 = int((90.0 - bot_lat) / 180.0 * eh)
        base_col = tuple(int(v) for v in cols[rng.integers(0, len(cols))])
        dn.rectangle((x0, y0, x1, y1), fill=base_col)
        dm.rectangle((x0, y0, x1, y1), fill=255)
        bw = max(4, (x1 - x0) // 9)
        bh = max(4, (y1 - y0) // 14)
        for gy in range(y0 + 5, y1 - bh - 2, bh + 4):
            for gx in range(x0 + 4, x1 - bw - 2, bw + 4):
                wc = (40, 48, 58) if rng.random() < 0.75 else (220, 230, 240)
                dn.rectangle((gx, gy, gx + bw - 2, gy + bh - 2), fill=wc)
        nb += 1
        lon += w_deg + rng.uniform(2.0, 5.5)
    near = np.asarray(im_near).astype(np.float32)
    mask = np.asarray(im_mask).astype(np.float32) / 255.0
    gt = far * (1 - mask[..., None]) + near * mask[..., None]
    return gt, far, near, mask, nb


def make_parallax_set(out_dir, frame_width=1200, drift_m=0.30, R1=60.0, pose_jitter=0.4,
                      exposure_jitter=0.12, seed=42) -> dict:
    from app.pano.camera import rotation_world_to_cam

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    gt, far, near, mask, nb = build_layers("C:/WorkBuddyShared/data/pano-samples/sky_polyhaven.jpg")
    rng = np.random.default_rng(seed)
    fw = frame_width
    fh = int(round(fw * 3 / 4))
    f_px = 24.0 * math.hypot(fw, fh) / math.hypot(36.0, 24.0)
    focal_mm = 24.0 * math.hypot(17.3, 13.0) / math.hypot(36.0, 24.0)

    shots = []
    for ring_pitch in (20.0, -17.0, -55.0):
        for k in range(8):
            shots.append((ring_pitch, k * 45.0, 0.0))
    shots.append((-90.0, 0.0, 0.0))

    jit = rng.normal(0.0, pose_jitter, size=(len(shots), 3))
    gains = np.exp(rng.normal(0.0, exposure_jitter, size=len(shots)))
    cx, cy = (fw - 1) / 2.0, (fh - 1) / 2.0
    xs = (np.arange(fw, dtype=np.float32) + 0.5 - cx) / f_px
    ys = (np.arange(fh, dtype=np.float32) + 0.5 - cy) / f_px
    X, Y = np.meshgrid(xs, ys)

    manifest = {"drift_m": drift_m, "R1": R1, "focal_px": f_px, "pose_jitter": pose_jitter,
                "exposure_jitter": exposure_jitter, "buildings": nb, "frames": []}
    for idx, ((pitch, yaw, roll), j, gain) in enumerate(zip(shots, jit, gains)):
        ox = float(rng.normal(0.0, drift_m))
        oz = float(rng.normal(0.0, drift_m))
        R_true = rotation_world_to_cam(yaw + float(j[0]), pitch + float(j[1]), roll + float(j[2]))
        d_cam = np.stack([X, Y, np.ones_like(X)], axis=-1)
        d_cam /= np.linalg.norm(d_cam, axis=-1, keepdims=True)
        u = d_cam @ R_true
        lon_n, lat_n = _ray_sphere_latlon(ox, oz, u[..., 0], u[..., 1], u[..., 2], R1)
        m_near = _sample_equirect(mask, lon_n, lat_n) >= 0.5
        col_near = _sample_equirect(near, lon_n, lat_n)
        col_far = _sample_equirect(far, np.arctan2(u[..., 0], u[..., 2]), np.arcsin(np.clip(u[..., 1], -1, 1)))
        img = np.where(m_near[..., None], col_near, col_far)
        img = np.clip(img * float(gain), 0, 255).astype(np.uint8)

        xmp = (
            '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description rdf:about="" xmlns:drone-dji="http://www.dji.com/drone-dji/1.0/"'
            f' drone-dji:GimbalYawDegree="{yaw:.4f}" drone-dji:GimbalPitchDegree="{pitch:.4f}"'
            f' drone-dji:GimbalRollDegree="{roll:.4f}" tiff:Model="FC8482" tiff:Make="DJI"/>'
            '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
        ).encode("utf-8")
        exif = Image.Exif()
        exif[271] = "DJI"
        exif[272] = "FC8482"
        sub = exif.get_ifd(0x8769)
        sub[0x920A] = float(focal_mm)
        sub[0xA405] = 24.0
        exif[0x8769] = sub
        Image.fromarray(img).save(out / f"PANO_{idx + 1:04d}.JPG", "JPEG", quality=95, subsampling=0, xmp=xmp, exif=exif)
        manifest["frames"].append({"file": f"PANO_{idx + 1:04d}.JPG", "ox": round(ox, 3), "oz": round(oz, 3)})

    Image.fromarray(np.clip(gt, 0, 255).astype(np.uint8)).save(out / "_ground_truth.jpg", "JPEG", quality=95)
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def _psnr_ssim_on_mask(out: np.ndarray, ref: np.ndarray, mask: np.ndarray) -> dict:
    diff = out.astype(np.float32) - ref.astype(np.float32)
    mse = float((diff[mask] ** 2).mean())
    psnr = 10.0 * math.log10(255.0 ** 2 / max(mse, 1e-9))
    ga = cv2.cvtColor(out, cv2.COLOR_RGB2GRAY).astype(np.float64)
    gb = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY).astype(np.float64)
    mu1 = cv2.GaussianBlur(ga, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(gb, (11, 11), 1.5)
    s11 = cv2.GaussianBlur(ga * ga, (11, 11), 1.5) - mu1 * mu1
    s22 = cv2.GaussianBlur(gb * gb, (11, 11), 1.5) - mu2 * mu2
    s12 = cv2.GaussianBlur(ga * gb, (11, 11), 1.5) - mu1 * mu2
    smap = ((2 * mu1 * mu2 + 58.5225) * (2 * s12 + 210.8269)) / ((mu1 * mu1 + mu2 * mu2 + 58.5225) * (s11 + s22 + 210.8269))
    return {
        "psnr_db": round(psnr, 2),
        "ssim": round(float(np.mean(smap[mask])), 4),
        "mae": round(float(np.abs(diff[mask]).mean()), 3),
    }


def run_worker(payload: dict) -> dict:
    from app.pano.pipeline import StitchOptions, stitch
    from app.pano.metadata import read_frame_meta
    from app.pano.camera import FrameCamera
    from app.pano.align import refine_poses
    from app.pano.geometry import full_canvas, Canvas, warp_frame
    from tests.check_stitch import compare_with_ground_truth

    opts = StitchOptions(**payload["opts"])
    t0 = time.time()
    res = stitch(payload["files"], payload["out"], opts)
    dt = time.time() - t0
    m_full, ref = compare_with_ground_truth(
        payload["out"], str(Path(payload["set_dir"]) / "_ground_truth.jpg"),
        res["initial_yaw"], res["full_w"], res["full_h"], res["left"], res["top"],
    )

    out = np.asarray(Image.open(payload["out"]).convert("RGB"))
    H, W = out.shape[:2]
    # reconstruct exact lon/lat grids on output canvas (same formulas as check_stitch)
    xs = (np.arange(W, dtype=np.float64) + 0.5) / W
    ys = (np.arange(H, dtype=np.float64) + 0.5) / H
    X, Y = np.meshgrid(xs, ys)
    if abs(res["full_w"] - W) < 1 and abs(res["full_h"] - H) < 1:
        lon = math.radians(res["initial_yaw"]) + X * 2.0 * math.pi
        lat = math.pi / 2.0 - Y * math.pi
    else:
        ppd_x, ppd_y = res["full_w"] / (2.0 * math.pi), res["full_h"] / math.pi
        lon = (res["left"] + X * W) / ppd_x - math.pi
        lat = math.pi / 2.0 - (res["top"] + Y * H) / ppd_y
    valid = (res_mask := (out.max(axis=2) > 4)) & (np.degrees(lat) <= 42.0)

    metas = [read_frame_meta(f) for f in payload["files"]]
    cams = [FrameCamera.from_meta(m) for m in metas]
    if res["kind"] == "sphere":
        probe = Canvas(1024, 512, math.radians(res["initial_yaw"]), 2.0 * math.pi, math.pi / 2.0, math.pi)
    else:
        lon_l = (res["left"] / float(res["full_w"])) * 2.0 * math.pi - math.pi
        lon_s = (W / float(res["full_w"])) * 2.0 * math.pi
        lat_t = math.pi / 2.0 - (res["top"] / float(res["full_h"])) * math.pi
        lat_s = (H / float(res["full_h"])) * math.pi
        probe = Canvas(1024, max(64, int(round(1024 * H / float(W)))), lon_l, lon_s, lat_t, lat_s)
    cnt = np.zeros((probe.height, probe.width), np.int16)
    for i, m in enumerate(metas):
        ts = warp_frame(m, cams[i], cams[i].R, probe, need_image=False)
        for t in ts:
            cnt[t.y0:t.y1, t.x0:t.x1] += (t.weight > 1e-6).astype(np.int16)
    cnt_full = cv2.resize(cnt, (W, H), interpolation=cv2.INTER_NEAREST)
    overlap = valid & (cnt_full >= 2)

    lat_deg = np.degrees(lat)
    bld_ov = overlap & (lat_deg >= -32.0) & (lat_deg <= 10.0)
    sky_ov = overlap & (lat_deg >= 25.0) & (lat_deg <= 42.0)
    r_bld = _psnr_ssim_on_mask(out, ref, bld_ov)
    r_sky = _psnr_ssim_on_mask(out, ref, sky_ov)
    ga = cv2.cvtColor(out, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gb = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY).astype(np.float32)
    la = cv2.Laplacian(ga, cv2.CV_32F, ksize=3)
    lb = cv2.Laplacian(gb, cv2.CV_32F, ksize=3)
    sharp_keep = 100.0 * float(np.mean(la[bld_ov] ** 2)) / max(float(np.mean(lb[bld_ov] ** 2)), 1e-6)

    # save 1:1 crop around center building band for visual comparison
    x0, x1 = int(0.22 * W), int(0.22 * W) + 900
    y0 = int((90 - 12) / 180 * H)
    y1 = min(H, y0 + 420)
    crop_path = str(Path(payload["out"]).with_suffix(".crop.jpg"))
    Image.fromarray(out[y0:y1, x0:x1]).save(crop_path, quality=96)
    # also reference crop
    Image.fromarray(ref[y0:y1, x0:x1]).save(str(Path(payload["out"]).with_suffix(".refcrop.jpg")), quality=96)

    return {
        "set": payload["set_name"], "tag": payload["tag"], "blend": opts.blend,
        "width": W, "height": H, "pipe_s": res["seconds"], "wall_s": round(dt, 2),
        "rms_after": (res.get("alignment") or {}).get("rms_after_px"), "seam_kind": res.get("seam_kind"),
        "full_psnr_db": m_full["psnr_db"], "full_ssim": m_full["ssim"], "full_mae": m_full["mae"],
        "bld_ov_psnr_db": r_bld["psnr_db"], "bld_ov_ssim": r_bld["ssim"], "bld_ov_mae": r_bld["mae"],
        "bld_sharp_keep_pct": round(sharp_keep, 1),
        "sky_ov_psnr_db": r_sky["psnr_db"], "sky_ov_ssim": r_sky["ssim"],
        "crop_path": crop_path,
    }


def spawn_one(payload: dict) -> dict:
    code = (
        "import sys, json; sys.path.insert(0, r'" + str(ROOT) + "');"
        "from tests.parallax_bench import run_worker;"
        "print('R:' + json.dumps(run_worker(json.loads(sys.argv[1]))))"
    )
    pr = subprocess.run([sys.executable, "-c", code, json.dumps(payload)], capture_output=True, text=True, cwd=str(ROOT))
    if pr.returncode != 0:
        raise RuntimeError(pr.stderr[-3000:])
    for line in pr.stdout.splitlines():
        if line.startswith("R:"):
            return json.loads(line[2:])
    raise RuntimeError("missing worker JSON: " + pr.stdout[-500:])


def main() -> None:
    specs = [
        ("R60_drift0.30m", CACHE_ROOT / "r60_drift0.30", dict(drift_m=0.30, R1=60.0, seed=42)),
        ("R60_drift0.50m", CACHE_ROOT / "r60_drift0.50", dict(drift_m=0.50, R1=60.0, seed=43)),
    ]
    for name, d, kw in specs:
        if not (d / "_manifest.json").exists():
            make_parallax_set(str(d), **kw)

    configs = [
        ("smooth_old", {"blend": "smooth"}),
        ("seam_dt_sig2.0", {"blend": "seam", "seam_method": "dt_voronoi", "seam_width": 1536, "seam_feather_sigma": 2.0}),
        ("seam_dt_sig3.0", {"blend": "seam", "seam_method": "dt_voronoi", "seam_width": 1536, "seam_feather_sigma": 3.0}),
        ("seam_dp_sig2.0", {"blend": "seam", "seam_method": "dp_color", "seam_width": 1536, "seam_feather_sigma": 2.0}),
    ]
    results = []
    out_p = ROOT / "docs" / "parallax_ghost_results.json"
    for name, d, _ in specs:
        files = sorted(str(p) for p in d.glob("PANO_*.JPG"))
        for tag, kw in configs:
            out_jpg = str(CACHE_ROOT / f"out_{name}_{tag}.jpg")
            r = spawn_one({"set_name": name, "set_dir": str(d), "tag": tag, "files": files,
                           "out": out_jpg, "opts": {"width": 4096, "exposure": "auto", **kw}})
            r["tag"] = tag
            results.append(r)
            out_p.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[{name}] {tag:16s}: sharpKeep={r['bld_sharp_keep_pct']}% | bldOV PSNR={r['bld_ov_psnr_db']} SSIM={r['bld_ov_ssim']} MAE={r['bld_ov_mae']} | "
                  f"full PSNR={r['full_psnr_db']} SSIM={r['full_ssim']} | t={r['pipe_s']}s seam={r['seam_kind']}", flush=True)
    print("PARALLAX BENCH DONE", flush=True)


if __name__ == "__main__":
    main()
