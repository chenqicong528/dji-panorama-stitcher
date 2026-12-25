"""Rotation-only camera model with DJI gimbal angle convention.

Conventions (shared with the whole engine and the WebGL viewer):
  * World frame: x = east, y = up, z = north.
  * Camera frame (OpenCV): x = right, y = down, z = forward (optical axis).
  * Yaw is a compass heading (0 = north, +90 = east), pitch is positive up.
  * ``R`` maps world rays to camera rays: ``ray_cam = R @ ray_world``.
    Its rows are the camera right / down / forward axes in world coordinates.
  * DJI gimbal angles are applied as yaw -> roll (about the level viewing
    direction) -> pitch (about the rolled right axis); positive roll tips the
    right side of the image down.  This matches DJI Air 3 / Mavic 3 metadata.
  * Equirectangular convention: ``lon = atan2(x, z)`` (0 = north, +east),
    ``lat = asin(y)``; image column x maps to lon, row y maps to lat.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


def _level_axes(yaw_rad: float):
    """Right, down and forward unit vectors of a level camera with heading yaw."""
    s, c = math.sin(yaw_rad), math.cos(yaw_rad)
    right = np.array([c, 0.0, -s], dtype=np.float64)
    down = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    forward = np.array([s, 0.0, c], dtype=np.float64)
    return right, down, forward


def rotation_world_to_cam(yaw_deg: float, pitch_deg: float, roll_deg: float = 0.0) -> np.ndarray:
    """Build ``R`` (world -> camera) from DJI gimbal yaw / pitch / roll in degrees."""
    yaw, pitch, roll = (math.radians(a) for a in (yaw_deg, pitch_deg, roll_deg))
    r0, d0, f0 = _level_axes(yaw)
    right = math.cos(roll) * r0 + math.sin(roll) * d0
    down_rolled = -math.sin(roll) * r0 + math.cos(roll) * d0
    forward = math.cos(pitch) * f0 - math.sin(pitch) * down_rolled
    down = math.sin(pitch) * f0 + math.cos(pitch) * down_rolled
    return np.stack([right, down, forward], axis=0)


def rodrigues(w: np.ndarray) -> np.ndarray:
    """Rotation matrix exp([w]x) for a rotation vector (radians)."""
    w = np.asarray(w, dtype=np.float64)
    theta = float(np.linalg.norm(w))
    if theta < 1e-12:
        return np.eye(3) + np.array([[0.0, -w[2], w[1]], [w[2], 0.0, -w[0]], [-w[1], w[0], 0.0]])
    k = w / theta
    K = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    return np.eye(3) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def rotation_angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    """Geometric angle between two rotation matrices in degrees."""
    tr = float(np.trace(a.T @ b))
    return math.degrees(math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0))))


def lonlat_to_dir(lon, lat):
    """World direction(s) from longitude / latitude (radians)."""
    cl = np.cos(lat)
    return np.stack([cl * np.sin(lon), np.sin(lat), cl * np.cos(lon)], axis=-1)


def dir_to_lonlat(d):
    """Longitude / latitude (radians) from world direction(s)."""
    d = np.asarray(d)
    lon = np.arctan2(d[..., 0], d[..., 2])
    lat = np.arcsin(np.clip(d[..., 1], -1.0, 1.0))
    return lon, lat


@dataclass
class FrameCamera:
    width: int
    height: int
    focal: float
    cx: float
    cy: float
    R: np.ndarray
    k1: float = 0.0
    k2: float = 0.0
    path: str = ""
    name: str = ""
    yaw: float = 0.0
    pitch: float = 0.0
    roll: float = 0.0

    @classmethod
    def from_meta(cls, meta) -> "FrameCamera":
        w, h = meta.width, meta.height
        f = float(meta.focal_px)
        R = rotation_world_to_cam(meta.yaw or 0.0, meta.pitch or 0.0, meta.roll or 0.0)
        return cls(
            width=w, height=h, focal=f, cx=(w - 1) / 2.0, cy=(h - 1) / 2.0, R=R,
            k1=0.0, k2=0.0, path=meta.path, name=meta.name,
            yaw=float(meta.yaw or 0.0), pitch=float(meta.pitch or 0.0), roll=float(meta.roll or 0.0),
        )

    @property
    def forward_world(self) -> np.ndarray:
        return self.R[2]

    @property
    def half_diag_angle(self) -> float:
        """Angle between the optical axis and the image corners (radians)."""
        return math.atan(math.hypot(self.width / 2.0, self.height / 2.0) / self.focal)

    @property
    def fov_deg(self) -> tuple[float, float]:
        return (
            math.degrees(2.0 * math.atan(self.width / 2.0 / self.focal)),
            math.degrees(2.0 * math.atan(self.height / 2.0 / self.focal)),
        )

    def scaled(self, s: float) -> "FrameCamera":
        """Camera intrinsics for a source image resized by factor ``s``."""
        return FrameCamera(
            width=max(1, int(round(self.width * s))), height=max(1, int(round(self.height * s))),
            focal=self.focal * s, cx=(self.cx + 0.5) * s - 0.5, cy=(self.cy + 0.5) * s - 0.5,
            R=self.R, k1=self.k1, k2=self.k2, path=self.path, name=self.name,
            yaw=self.yaw, pitch=self.pitch, roll=self.roll,
        )

    def clone(self, **kw) -> "FrameCamera":
        d = dict(width=self.width, height=self.height, focal=self.focal, cx=self.cx, cy=self.cy,
                 R=self.R.copy(), k1=self.k1, k2=self.k2, path=self.path, name=self.name,
                 yaw=self.yaw, pitch=self.pitch, roll=self.roll)
        d.update(kw)
        return FrameCamera(**d)


def unproject_pixels(pts: np.ndarray, cam: FrameCamera) -> np.ndarray:
    """Pixel coordinates (N, 2) -> unit rays (N, 3) in the camera frame.

    Inverts the radial distortion model used by the forward projection
    (``u = cx + f * xn * (1 + k1 r^2 + k2 r^4)``) with a few fixed-point steps.
    """
    pts = np.asarray(pts, dtype=np.float64)
    xd = (pts[:, 0] - cam.cx) / cam.focal
    yd = (pts[:, 1] - cam.cy) / cam.focal
    x, y = xd.copy(), yd.copy()
    if cam.k1 or cam.k2:
        for _ in range(8):
            r2 = x * x + y * y
            s = 1.0 + cam.k1 * r2 + cam.k2 * r2 * r2
            x, y = xd / s, yd / s
    rays = np.stack([x, y, np.ones_like(x)], axis=1)
    return rays / np.linalg.norm(rays, axis=1, keepdims=True)


def project_dirs(d_cam: np.ndarray, cam: FrameCamera):
    """Camera-frame direction vectors (..., 3) -> pixel coordinates (u, v) and mask.

    Applies the forward lens distortion so the result matches the source image.
    """
    z = d_cam[..., 2]
    front = z > 1e-6
    zs = np.where(front, z, 1.0)
    xn = d_cam[..., 0] / zs
    yn = d_cam[..., 1] / zs
    if cam.k1 or cam.k2:
        r2 = np.minimum(xn * xn + yn * yn, 4.0)
        radial = 1.0 + cam.k1 * r2 + cam.k2 * r2 * r2
        xn = xn * radial
        yn = yn * radial
    u = cam.cx + cam.focal * xn
    v = cam.cy + cam.focal * yn
    valid = front & (u >= 0.0) & (u <= cam.width - 1.0) & (v >= 0.0) & (v <= cam.height - 1.0)
    return u, v, valid
