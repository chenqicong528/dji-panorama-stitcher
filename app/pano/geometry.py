"""Equirectangular geometry: output canvas, per-frame bounding boxes and warp.

All warping is inverse mapping: for every output pixel -> lon/lat on the
sphere -> world ray -> camera ray -> (distorted) pixel -> bilinear sample via
``cv2.remap``.  Only the bounding box of each frame is processed, which keeps
memory and time proportional to the real coverage.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .camera import FrameCamera, lonlat_to_dir

TWO_PI = 2.0 * math.pi


@dataclass
class Canvas:
    """Mapping between output pixels and longitude / latitude (radians).

    Pixel column x (0..width-1) spans ``lon_left .. lon_left + lon_span``;
    row y (0..height-1) spans ``lat_top .. lat_top - lat_span``.
    A full 360x180 equirect is ``lon_left=-pi + offset, lon_span=2pi,
    lat_top=pi/2, lat_span=pi`` with ``height == width // 2``.
    """
    width: int
    height: int
    lon_left: float
    lon_span: float
    lat_top: float
    lat_span: float

    def scaled(self, s: float) -> "Canvas":
        return Canvas(max(1, int(round(self.width * s))), max(1, int(round(self.height * s))),
                      self.lon_left, self.lon_span, self.lat_top, self.lat_span)

    def at_width(self, width: int) -> "Canvas":
        height = max(1, int(round(width * self.height / float(self.width))))
        return Canvas(width, height, self.lon_left, self.lon_span, self.lat_top, self.lat_span)

    @property
    def lat_bottom(self) -> float:
        return self.lat_top - self.lat_span

    @property
    def lon_right(self) -> float:
        return self.lon_left + self.lon_span

    @property
    def is_full_sphere(self) -> bool:
        return (abs(self.lon_span - TWO_PI) < 1e-6 and abs(self.lat_span - math.pi) < 1e-6
                and abs(self.lat_top - math.pi / 2) < 1e-6)


def full_canvas(width: int, lon_left: float = -math.pi) -> Canvas:
    """Full 2:1 equirect canvas; ``lon_left`` shifts where the x=0 seam falls."""
    return Canvas(int(width), int(width) // 2, float(lon_left), TWO_PI, math.pi / 2, math.pi)


# ---------------------------------------------------------------------------
# Frame coverage on the sphere
# ---------------------------------------------------------------------------

@dataclass
class FrameSpan:
    lon_start: float      # absolute unwrapped longitude (radians)
    lon_end: float
    lat_min: float
    lat_max: float
    full_lon: bool


def frame_span(cam: FrameCamera, n_edge: int = 40) -> FrameSpan:
    """Angular bounding box of a frame on the sphere (pinhole border sampling)."""
    w, h = cam.width, cam.height
    ts = np.linspace(0.0, 1.0, n_edge + 1)
    us = np.concatenate([ts * (w - 1), ts * (w - 1), np.zeros_like(ts), np.full_like(ts, w - 1)])
    vs = np.concatenate([np.zeros_like(ts), np.full_like(ts, h - 1), ts * (h - 1), ts * (h - 1)])
    d_cam = np.stack([(us - cam.cx) / cam.focal, (vs - cam.cy) / cam.focal, np.ones_like(us)], axis=1)
    d_cam /= np.linalg.norm(d_cam, axis=1, keepdims=True)
    d_world = d_cam @ cam.R  # R^T @ d_cam for row vectors

    lon = np.arctan2(d_world[:, 0], d_world[:, 2])
    lat = np.arcsin(np.clip(d_world[:, 1], -1.0, 1.0))

    fwd = cam.R[2]
    lon_c = math.atan2(fwd[0], fwd[2])

    # longitude arc: unwrap relative to the optical axis, cut at the largest gap
    dl = (lon - lon_c + math.pi) % TWO_PI - math.pi
    dl_sorted = np.sort(dl)
    gaps = np.diff(dl_sorted)
    wrap_gap = dl_sorted[0] + TWO_PI - dl_sorted[-1]
    if gaps.size and gaps.max() > wrap_gap:
        gi = int(np.argmax(gaps))
        start, end = dl_sorted[gi + 1], dl_sorted[gi] + TWO_PI
        max_gap = float(gaps[gi])
    else:
        start, end = dl_sorted[0], dl_sorted[-1]
        max_gap = float(wrap_gap)

    full_lon = max_gap < math.radians(2.0)
    if full_lon:
        lon_start, lon_end = lon_c - math.pi, lon_c + math.pi
    else:
        lon_start, lon_end = lon_c + start, lon_c + end

    lat_min, lat_max = float(lat.min()), float(lat.max())
    radius = cam.half_diag_angle
    ang_up = math.acos(max(-1.0, min(1.0, float(fwd[1]))))
    contains_pole = False
    if ang_up < radius:
        lat_max = math.pi / 2
        contains_pole = True
    if math.pi - ang_up < radius:
        lat_min = -math.pi / 2
        contains_pole = True
    if contains_pole:
        # a frame that contains a pole covers every longitude there
        full_lon = True

    return FrameSpan(lon_start, lon_end, max(-math.pi / 2, lat_min), min(math.pi / 2, lat_max), full_lon)


def bbox_rects(span: FrameSpan, canvas: Canvas, pad: int = 2) -> list[tuple[int, int, int, int]]:
    """Pixel rectangles ``(x0, x1, y0, y1)`` of the canvas covered by a frame span."""
    lo = max(span.lat_min, canvas.lat_bottom)
    hi = min(span.lat_max, canvas.lat_top)
    if hi <= lo:
        return []
    y0 = int(math.floor((canvas.lat_top - hi) / canvas.lat_span * canvas.height)) - pad
    y1 = int(math.ceil((canvas.lat_top - lo) / canvas.lat_span * canvas.height)) + pad
    y0 = max(0, y0)
    y1 = min(canvas.height, y1)
    if y1 <= y0:
        return []

    arcs: list[tuple[float, float]] = []
    if span.full_lon:
        arcs.append((canvas.lon_left, canvas.lon_right))
    else:
        for k in (-1, 0, 1):
            a = max(span.lon_start + k * TWO_PI, canvas.lon_left)
            b = min(span.lon_end + k * TWO_PI, canvas.lon_right)
            if b - a > 1e-7:
                arcs.append((a, b))

    rects = []
    for a, b in arcs:
        x0 = int(math.floor((a - canvas.lon_left) / canvas.lon_span * canvas.width)) - pad
        x1 = int(math.ceil((b - canvas.lon_left) / canvas.lon_span * canvas.width)) + pad
        x0 = max(0, x0)
        x1 = min(canvas.width, x1)
        if x1 > x0:
            rects.append((x0, x1, y0, y1))
    return rects


# ---------------------------------------------------------------------------
# Warping
# ---------------------------------------------------------------------------

@dataclass
class WarpTile:
    x0: int
    x1: int
    y0: int
    y1: int
    rgb: np.ndarray | None      # float32 (h, w, 3), unweighted samples (0 where invalid)
    weight: np.ndarray          # float32 (h, w), cosine edge weights (0 where invalid)


def _weight_from_uv(u: np.ndarray, v: np.ndarray, cam: FrameCamera, valid: np.ndarray,
                    weight_power: float) -> np.ndarray:
    ru = (u - cam.cx) / (cam.width * 0.5)
    rv = (v - cam.cy) / (cam.height * 0.5)
    r = np.sqrt(ru * ru + rv * rv)
    c = np.maximum(np.cos(np.clip(r, 0.0, 1.0) * (math.pi / 2.0)), 0.0)
    w = (c ** (2.0 * weight_power)).astype(np.float32)
    w = np.maximum(w, 1e-9).astype(np.float32)
    w[~valid] = 0.0
    return w


def warp_frame(img: np.ndarray, cam: FrameCamera, R: np.ndarray, canvas: Canvas,
               weight_power: float = 2.5, need_image: bool = True,
               gain: float = 1.0, span: FrameSpan | None = None) -> list[WarpTile]:
    """Project one frame onto the equirect canvas; returns tiles clipped to the bbox.

    ``img`` must be the frame at the resolution described by ``cam`` (RGB uint8
    or float32).  ``R`` is the world->camera rotation used for this projection.
    """
    span = span or frame_span(cam)
    rects = bbox_rects(span, canvas)
    if not rects:
        return []
    R32 = np.asarray(R, dtype=np.float32)
    lon_step = np.float32(canvas.lon_span / canvas.width)
    lat_step = np.float32(canvas.lat_span / canvas.height)
    lon_left = np.float32(canvas.lon_left)
    lat_top = np.float32(canvas.lat_top)
    tiles: list[WarpTile] = []

    for (x0, x1, y0, y1) in rects:
        xs = np.arange(x0, x1, dtype=np.float32) + np.float32(0.5)
        ys = np.arange(y0, y1, dtype=np.float32) + np.float32(0.5)
        lon = lon_left + xs[None, :] * lon_step
        lat = lat_top - ys[:, None] * lat_step
        cl = np.cos(lat)
        d_world = np.empty((y1 - y0, x1 - x0, 3), dtype=np.float32)
        d_world[..., 0] = cl * np.sin(lon)
        d_world[..., 1] = np.sin(lat) + np.zeros_like(lon)
        d_world[..., 2] = cl * np.cos(lon)

        d_cam = d_world @ R32.T
        z = d_cam[..., 2]
        front = z > 1e-6
        if not front.any():
            continue
        zs = np.where(front, z, np.float32(1.0))
        xn = d_cam[..., 0] / zs
        yn = d_cam[..., 1] / zs
        if cam.k1 or cam.k2:
            r2 = np.minimum(xn * xn + yn * yn, np.float32(4.0))
            radial = np.float32(1.0) + np.float32(cam.k1) * r2 + np.float32(cam.k2) * r2 * r2
            xn = xn * radial
            yn = yn * radial
        u = np.float32(cam.cx) + np.float32(cam.focal) * xn
        v = np.float32(cam.cy) + np.float32(cam.focal) * yn
        valid = (front & (u >= 0.0) & (u <= cam.width - 1.0)
                 & (v >= 0.0) & (v <= cam.height - 1.0))
        if not valid.any():
            continue
        weight = _weight_from_uv(u, v, cam, valid, weight_power)

        rgb = None
        if need_image:
            map_x = np.ascontiguousarray(u, dtype=np.float32)
            map_y = np.ascontiguousarray(v, dtype=np.float32)
            rgb = cv2.remap(img, map_x, map_y, cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_CONSTANT, borderValue=0).astype(np.float32)
            if gain != 1.0:
                rgb *= np.float32(gain)
            rgb[~valid] = 0.0
            # invalid samples must not bleed through interpolation at the frame border
            weight[~valid] = 0.0
        tiles.append(WarpTile(x0, x1, y0, y1, rgb, weight))
    return tiles


def coverage_weight(cams: list[FrameCamera], rotations: list[np.ndarray], canvas: Canvas,
                    weight_power: float = 2.5) -> np.ndarray:
    """Sum of all frame weights on a (usually small) canvas; >0 means covered."""
    acc = np.zeros((canvas.height, canvas.width), dtype=np.float32)
    for cam, R in zip(cams, rotations):
        for t in warp_frame(None, cam, R, canvas, weight_power=weight_power, need_image=False):
            acc[t.y0:t.y1, t.x0:t.x1] += t.weight
    return acc


@dataclass
class LTile:
    """Linear-light warped tile for color-managed blending."""
    x0: int
    x1: int
    y0: int
    y1: int
    lin: np.ndarray        # float32 (h, w, 3), linear light on 0..255 scale
    weight: np.ndarray     # float32 (h, w), smooth angular falloff; 0 only where invalid
    valid: np.ndarray      # bool (h, w), true covered pixels (1px inset from frame border)
    fade: np.ndarray | None = None  # smooth C1 edge fade 0..1 (zero at valid border, no hard step)


def warp_tiles_to_linear(fm, cam: FrameCamera, R: np.ndarray, canvas: Canvas,
                         power: float = 3.0, target_width: int | None = None) -> list[LTile]:
    """Project one frame into linear-light tiles with smooth, non-collapsing weights.

    Weight is ``cos(theta)^(2*power) * taper`` (angle from optical axis) with a
    smoothstep taper over the outer 12% of the frame.  Inside ``valid`` it never
    collapses to 1e-9, so coverage/hole masks never mistake frame edges for holes.
    """
    from .color import srgb_to_linear
    from .metadata import load_frame

    fov_h = 2.0 * math.atan(cam.width / (2.0 * cam.focal))
    span_deg = max(1e-6, math.degrees(canvas.lon_span))
    tw = target_width or max(64, int(math.ceil(canvas.width * (fov_h / math.radians(span_deg)) * 1.05)))
    img, scale = load_frame(fm.path, cam.width, target_w=tw)
    cam_s = cam.scaled(scale)
    span = frame_span(cam)  # angle bounds are resolution-independent
    rects = bbox_rects(span, canvas)
    R32 = np.asarray(R, dtype=np.float32)
    lon_step = np.float32(canvas.lon_span / canvas.width)
    lat_step = np.float32(canvas.lat_span / canvas.height)
    lon_left = np.float32(canvas.lon_left)
    lat_top = np.float32(canvas.lat_top)
    out: list[LTile] = []
    min_dim = min(cam_s.width, cam_s.height)

    for (x0, x1, y0, y1) in rects:
        xs = np.arange(x0, x1, dtype=np.float32) + np.float32(0.5)
        ys = np.arange(y0, y1, dtype=np.float32) + np.float32(0.5)
        lon = lon_left + xs[None, :] * lon_step
        lat = lat_top - ys[:, None] * lat_step
        cl = np.cos(lat)
        d_world = np.empty((y1 - y0, x1 - x0, 3), dtype=np.float32)
        d_world[..., 0] = cl * np.sin(lon)
        d_world[..., 1] = np.sin(lat) + np.zeros_like(lon)
        d_world[..., 2] = cl * np.cos(lon)
        d_cam = d_world @ R32.T

        z = d_cam[..., 2]
        front = z > 1e-6
        zs = np.where(front, z, np.float32(1.0))
        xn_u = d_cam[..., 0] / zs
        yn_u = d_cam[..., 1] / zs
        # angle from optical axis on undistorted rays
        cos_t = np.clip(1.0 / np.sqrt(xn_u * xn_u + yn_u * yn_u + 1.0), 0.0, 1.0).astype(np.float32)

        # forward distortion for pixel sampling
        if cam_s.k1 or cam_s.k2:
            r2 = np.minimum(xn_u * xn_u + yn_u * yn_u, np.float32(4.0))
            radial = np.float32(1.0) + np.float32(cam_s.k1) * r2 + np.float32(cam_s.k2) * r2 * r2
            xn = xn_u * radial
            yn = yn_u * radial
        else:
            xn, yn = xn_u, yn_u
        u = np.float32(cam_s.cx) + np.float32(cam_s.focal) * xn
        v = np.float32(cam_s.cy) + np.float32(cam_s.focal) * yn
        # 1px inset avoids interpolating with border outside image
        valid = front & (u >= 1.0) & (u <= cam_s.width - 2.0) & (v >= 1.0) & (v <= cam_s.height - 2.0)
        if not valid.any():
            continue

        edge_d = np.minimum(np.minimum(u, cam_s.width - 1.0 - u), np.minimum(v, cam_s.height - 1.0 - v))
        t_s = np.clip(edge_d / np.float32(min_dim * 0.12), 0.0, 1.0)
        taper = t_s * t_s * (3.0 - 2.0 * t_s)
        w = (cos_t ** (2.0 * power)) * (0.15 + 0.85 * taper)
        w = np.asarray(w, dtype=np.float32)
        w[~valid] = 0.0
        t_fs = np.clip(edge_d / np.float32(min_dim * 0.08), 0.0, 1.0)
        fade = np.asarray(t_fs * t_fs * (3.0 - 2.0 * t_fs), dtype=np.float32)
        fade[~valid] = 0.0

        rgb = cv2.remap(img, np.ascontiguousarray(u, np.float32), np.ascontiguousarray(v, np.float32),
                        cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        lin = srgb_to_linear(rgb)
        lin[~valid] = 0.0
        out.append(LTile(x0, x1, y0, y1, lin, w, valid, fade=fade))
    del img
    return out
