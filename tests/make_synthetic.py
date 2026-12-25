"""Generate a synthetic DJI-style spherical panorama frame set from a real
equirectangular photo.

The rendered frames reproduce what a DJI drone's Sphere Panorama mode saves:
  * 3 rings x 8 frames (pitch +20 / -17 / -55 deg) + 1 nadir frame (pitch -90)
  * drone-dji XMP gimbal angles (optionally biased vs. the true pose, so the
    bundle adjustment can be tested)
  * EXIF Model / FocalLengthIn35mmFilm so focal length estimation is exercised.

Usage:
  python tests/make_synthetic.py --source sky.jpg --out tests/_data/set25 \
         --frame-width 1600 --pose-jitter 0.7 --exposure-jitter 0.05
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.pano.camera import rotation_world_to_cam  # noqa: E402
from app.pano.metadata import build_gpano_xmp  # noqa: E402


def render_perspective(equirect: np.ndarray, R_true: np.ndarray, width: int, height: int,
                       focal: float, gain: float = 1.0) -> np.ndarray:
    """Render a perspective view from an equirect image using rotation R_true (world->cam)."""
    src_h, src_w = equirect.shape[:2]
    cx, cy = (width - 1) / 2.0, (height - 1) / 2.0
    xs = (np.arange(width, dtype=np.float32) + 0.5 - cx) / focal
    ys = (np.arange(height, dtype=np.float32) + 0.5 - cy) / focal
    X, Y = np.meshgrid(xs, ys)
    d_cam = np.stack([X, Y, np.ones_like(X)], axis=-1)
    d_cam /= np.linalg.norm(d_cam, axis=-1, keepdims=True)
    R = R_true.astype(np.float32)
    d_world = d_cam @ R  # R^T @ d_cam for row vectors
    lon = np.arctan2(d_world[..., 0], d_world[..., 2])
    lat = np.arcsin(np.clip(d_world[..., 1], -1.0, 1.0))
    map_x = ((lon + math.pi) / (2.0 * math.pi) * src_w - 0.5).astype(np.float32)
    map_y = ((math.pi / 2.0 - lat) / math.pi * src_h - 0.5).astype(np.float32)
    img = cv2.remap(equirect, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    if gain != 1.0:
        img = np.clip(img.astype(np.float32) * gain, 0, 255).astype(np.uint8)
    return img


def make_set(source: str, out_dir: str, frame_width: int = 1600, focal35: float = 24.0,
             pose_jitter: float = 0.0, exposure_jitter: float = 0.0, seed: int = 7,
             mode: str = "sphere") -> dict:
    rng = np.random.default_rng(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    equirect = np.asarray(Image.open(source).convert("RGB"))

    aspect = 4.0 / 3.0
    frame_height = int(round(frame_width / aspect))
    diag_full = math.hypot(36.0, 24.0)
    focal = focal35 * math.hypot(frame_width, frame_height) / diag_full
    sensor_diag = math.hypot(17.3, 13.0)
    focal_mm = focal35 * sensor_diag / diag_full
    model = "FC8482"

    if mode == "sphere":
        shots = []
        for ring_pitch in (20.0, -17.0, -55.0):
            for k in range(8):
                shots.append((ring_pitch, k * 45.0, 0.0))
        shots.append((-90.0, 0.0, 0.0))  # nadir frame
    elif mode == "sphere33":
        # similar to DJI Air 3 sphere: 4 rings x 8 frames + nadir
        shots = []
        for ring_pitch in (25.0, 0.0, -28.0, -58.0):
            for k in range(8):
                shots.append((ring_pitch, k * 45.0, 0.0))
        shots.append((-90.0, 0.0, 0.0))
    elif mode == "pano180":
        shots = []
        for ring_pitch in (12.0, -22.0, -52.0):
            for k in range(7):
                shots.append((ring_pitch, k * 32.0, 0.0))
        shots.append((-90.0, 64.0, 0.0))
    else:
        raise ValueError(mode)

    jitter = np.radians(rng.normal(0.0, pose_jitter, size=(len(shots), 3))) if pose_jitter else np.zeros((len(shots), 3))
    gains = np.exp(rng.normal(0.0, exposure_jitter, size=len(shots))) if exposure_jitter else np.ones(len(shots))

    manifest = {"source": os.path.abspath(source), "width": frame_width, "height": frame_height,
                "focal_px": focal, "focal35": focal35, "model": model, "frames": []}
    for idx, ((pitch, yaw, roll), jit, gain) in enumerate(zip(shots, jitter, gains)):
        # XMP carries the nominal gimbal pose; the pixels are rendered from the true (jittered) pose
        R_meta = rotation_world_to_cam(yaw, pitch, roll)
        R_true = rotation_world_to_cam(yaw + math.degrees(jit[0]), pitch + math.degrees(jit[1]),
                                       roll + math.degrees(jit[2]))
        img = render_perspective(equirect, R_true, frame_width, frame_height, focal, gain=float(gain))
        name = f"PANO_{idx + 1:04d}.JPG"
        path = out / name
        xmp = (
            '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description rdf:about="" xmlns:drone-dji="http://www.dji.com/drone-dji/1.0/"'
            ' xmlns:tiff="http://ns.adobe.com/tiff/1.0/"'
            f' drone-dji:GimbalYawDegree="{yaw:.4f}"'
            f' drone-dji:GimbalPitchDegree="{pitch:.4f}"'
            f' drone-dji:GimbalRollDegree="{roll:.4f}"'
            f' tiff:Model="{model}" tiff:Make="DJI"/>'
            '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
        ).encode("utf-8")
        exif = Image.Exif()
        exif[271] = "DJI"
        exif[272] = model
        sub = exif.get_ifd(0x8769)
        sub[0x920A] = float(focal_mm)
        sub[0xA405] = float(focal35)
        exif[0x8769] = sub
        Image.fromarray(img).save(path, "JPEG", quality=95, subsampling=0, xmp=xmp, exif=exif)
        manifest["frames"].append({"file": name, "yaw": yaw, "pitch": pitch, "roll": roll,
                                   "gain": round(float(gain), 4),
                                   "jitter_deg": [round(float(v), 3) for v in np.degrees(jit)]})

    Image.fromarray(equirect).save(out / "_ground_truth.jpg", "JPEG", quality=92)
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--frame-width", type=int, default=1600)
    ap.add_argument("--focal35", type=float, default=24.0)
    ap.add_argument("--pose-jitter", type=float, default=0.0, help="std-dev in degrees for true pose vs XMP")
    ap.add_argument("--exposure-jitter", type=float, default=0.0, help="std-dev of log exposure gain")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--mode", choices=["sphere", "sphere33", "pano180"], default="sphere")
    args = ap.parse_args()
    m = make_set(args.source, args.out, args.frame_width, args.focal35, args.pose_jitter,
                 args.exposure_jitter, args.seed, args.mode)
    print(f"Wrote {len(m['frames'])} frames to {args.out} ({m['width']}x{m['height']}, focal {m['focal_px']:.1f}px)")


if __name__ == "__main__":
    main()
