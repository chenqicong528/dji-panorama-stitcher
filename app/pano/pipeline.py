"""End-to-end DJI 720 panorama stitching pipeline."""
from __future__ import annotations

import gc
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .align import refine_poses
from .blend import (Cancelled, build_smooth_gain_maps, exif_log_exposure,
                    fill_panorama_holes, fit_scalar_gains, render_multiband_gc,
                    render_seam, render_smooth)
from .camera import FrameCamera
from .geometry import Canvas, coverage_weight, full_canvas, warp_tiles_to_linear
from .gpu import get_gpu
from .metadata import (IMAGE_EXTS, FrameMeta, build_gpano_xmp, build_output_exif,
                       read_frame_meta, read_gpano_from_xmp, read_xmp_attrs,
                       save_jpeg_with_meta)

APP_SOFTWARE = "AeroPano 720 Studio"
AUTO_SPHERE_WIDTH = 6144
WIDTH_CHOICES = (4096, 6144, 8192, 12288, 16384)


class StitchError(Exception):
    def __init__(self, message: str, code: str = "stitch_error"):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class StitchOptions:
    width: int | None = None          # final output width; None -> automatic
    refine: bool = True
    exposure: str = "auto"            # "auto" (smooth gain maps) | "none"
    blend: str = "seam"               # "seam" (default, anti-ghost) | "multiband" | "smooth" | "linear"
    seam: bool = False                # legacy compat field; blend="seam" is the string mode selector
    use_gpu: bool = True              # use CUDA GPU (CuPy) when available, else CPU fallback
    seam_twoband: bool = True         # blend="seam" two-band (narrow detail + wide base) default
    seam_width: int = 1536            # seam ownership canvas width
    seam_feather_sigma: float | None = None  # None -> 3.0 px scaled from 6144 output width
    seam_method: str = "contrast"     # "contrast" (flare/haze-avoiding local contrast ownership) | "dp_color" | "dt_voronoi"
    seam_label_smooth_px: int = 5
    contrast_smooth_px: float = 14.0  # spatial coherence sigma of contrast scores (full-res px at 6K)
    contrast_ang_mix: float = 0.2     # gentle optical-center weight mix in contrast score
    fill_sky: bool = True
    quality: int = 95
    weight_power: float = 3.0
    max_levels: int = 6
    gain_prior_strength: float = 1.2     # EXIF prior sigma in log units (P3 measured best)
    gm_n_iter: int = 4                   # smooth spatial gain map iterations
    gm_sigma_rel: float = 0.03           # gain map smoothing sigma (fraction of probe width, Tight1)
    gm_strength: float = 0.9             # gain map update damping
    gm_max_clip: float = 1.2             # max spatial log-gain offset magnitude


# ---------------------------------------------------------------------------
# Inspection (used by the UI before stitching / for importing panoramas)
# ---------------------------------------------------------------------------

def is_equirect_candidate(path: str) -> tuple[bool, dict | None]:
    """True when a single image already is a 2:1 equirect panorama (or has GPano)."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
    except Exception:
        return False, None
    xmp = read_xmp_attrs(path)
    gpano = read_gpano_from_xmp(xmp)
    if gpano:
        return True, gpano
    ratio = w / float(h) if h else 0
    if 1.93 <= ratio <= 2.07 and w >= 1024:
        return True, None
    return False, None


def inspect_paths(paths: list[str]) -> dict:
    """Summarise a selection of files: what kind of panorama is it, frame info."""
    files = [str(p) for p in paths if os.path.isfile(str(p))]
    files = [p for p in files if Path(p).suffix.lower() in IMAGE_EXTS]
    result: dict = {
        "ok": False, "kind": "unknown", "file_count": len(files), "usable_count": 0,
        "frames": [], "skipped": [], "notes": [], "suggested_width": AUTO_SPHERE_WIDTH,
        "equirect": None,
    }
    if not files:
        result["notes"].append("没有找到可用的图片文件")
        return result

    # single already-stitched 720 pano?
    if len(files) == 1:
        ok, gpano = is_equirect_candidate(files[0])
        if ok:
            meta = read_frame_meta(files[0])
            result.update({
                "ok": True, "kind": "equirect", "usable_count": 1,
                "frames": [meta.to_public()],
                "equirect": gpano or {"full_w": meta.width, "full_h": meta.height,
                                       "crop_w": meta.width, "crop_h": meta.height,
                                       "left": 0, "top": 0, "heading": 0},
            })
            result["notes"].append("检测到已合成的 2:1 全景图，可直接在球幕查看器中打开")
            return result

    metas: list[FrameMeta] = []
    for p in files:
        ext = Path(p).suffix.lower()
        if ext not in (".jpg", ".jpeg"):
            result["skipped"].append({"name": Path(p).name, "reason": "不支持的格式（拼接需要 JPG 原始帧）"})
            continue
        m = read_frame_meta(p)
        metas.append(m)

    usable = [m for m in metas if m.has_gimbal and m.width > 0]
    skipped = [m for m in metas if not (m.has_gimbal and m.width > 0)]
    result["usable_count"] = len(usable)
    result["frames"] = [m.to_public() for m in usable]
    for m in skipped[:20]:
        result["skipped"].append({"name": m.name, "reason": "缺少 drone-dji 云台姿态（不是大疆全景原始帧）"})

    if len(usable) >= 2:
        result["ok"] = True
        result["kind"] = "dji_frames"
        pitches = [m.pitch for m in usable if m.pitch is not None]
        yaws = [m.yaw for m in usable if m.yaw is not None]
        if pitches and yaws:
            z = sum(1 for p in pitches if p <= -75)
            result["notes"].append(
                f"检测到 {len(usable)} 张大疆全景原始帧（云台俯仰 {min(pitches):.0f}° ~ {max(pitches):.0f}°）"
                + ("，含正下方补地帧" if z else "")
            )
        if skipped:
            result["notes"].append(f"已忽略 {len(skipped)} 个不含云台姿态的文件")
        models = sorted({m.model for m in usable if m.model})
        if models:
            result["notes"].append("相机：" + " / ".join(models))
    elif len(files) == 1:
        result["notes"].append("这张图片不是 2:1 等距柱状全景图，也缺少云台姿态信息")
    else:
        result["notes"].append("未检测到 drone-dji 云台姿态信息。请使用大疆全景模式拍摄的原始 JPG（SD 卡 PANORAMA 文件夹）")
    return result


# ---------------------------------------------------------------------------
# Canvas planning (full sphere vs partial crop)
# ---------------------------------------------------------------------------

def _wrap_near(a: float, ref: float) -> float:
    return ref + ((a - ref + math.pi) % (2.0 * math.pi)) - math.pi


def _circular_arc(cols: np.ndarray, width: int) -> tuple[float, float]:
    """Covered arc in pixel units (float, unwrapped) from covered column indices."""
    idx = np.unique(np.asarray(cols, dtype=np.int64))
    if len(idx) == 0:
        return 0.0, 0.0
    if len(idx) >= width - 1:
        return 0.0, float(width)
    # largest gap between consecutive covered columns on the circle
    gaps = np.diff(idx)
    wrap = idx[0] + width - idx[-1]
    if len(gaps) and gaps.max() > wrap:
        gi = int(np.argmax(gaps))
        start = idx[gi + 1]
        end = idx[gi] + width
    else:
        start = idx[0]
        end = idx[-1]
    return float(start), float(end)


def _plan_canvas(cams: list[FrameCamera], rotations: list[np.ndarray], options: StitchOptions,
                 emit) -> dict:
    """Decide between a full 360 sphere and a cropped partial panorama."""
    # anchor: frame closest to the horizon -> seam and default heading follow it
    anchor_i = min(range(len(cams)), key=lambda i: (abs(cams[i].pitch), i))
    fwd = rotations[anchor_i][2]
    anchor_lon = math.atan2(float(fwd[0]), float(fwd[2]))
    anchor_lon = _wrap_near(anchor_lon, math.radians(cams[anchor_i].yaw))

    probe = full_canvas(720, lon_left=anchor_lon)  # seam x=0 passes through the anchor frame
    cov = coverage_weight(cams, rotations, probe, options.weight_power) > 1e-6
    col_any = cov.any(axis=0)
    row_any = cov.any(axis=1)
    lon_frac = float(col_any.mean())
    row_frac = float(row_any.mean())
    covered_frac = float(cov.mean())

    # Azimuthal coverage measured in the equatorial band (lat -18..+18 deg).
    # Plain "any column has data" is misleading in two ways: a nadir frame
    # touches every longitude at the pole, and the corners of steeply pitched
    # frames poke thin slivers into otherwise empty azimuths.  The equatorial
    # band avoids both (a 4:3 frame pitched -52 deg does not reach +-18 deg).
    if not row_any.any():
        raise StitchError("无法在球面上定位任何一帧，请检查云台姿态或焦距数据是否有效", "no_coverage")
    ys_any = np.where(row_any)[0]
    eq0 = int(probe.height * (90.0 - 18.0) / 180.0)
    eq1 = int(probe.height * (90.0 + 18.0) / 180.0)
    col_ok = cov[eq0:eq1].sum(axis=0) >= 2
    az_frac = float(col_ok.mean())

    is_sphere = az_frac > 0.88 and row_frac > 0.42
    emit("plan", f"覆盖分析：经度方向有效覆盖 {az_frac * 100:.0f}%，纬度方向 {row_frac * 100:.0f}% → "
                 f"{'360° 球面全景' if is_sphere else '局部全景（自动裁切）'}", 0.36)

    if is_sphere:
        width = int(options.width) if options.width else AUTO_SPHERE_WIDTH
        width = max(1024, min(16384, width)) // 2 * 2
        canvas = full_canvas(width, lon_left=anchor_lon)
        return {
            "kind": "sphere", "canvas": canvas, "full_w": width, "full_h": width // 2,
            "left": 0, "top": 0, "initial_yaw": math.degrees(anchor_lon),
            "pose_heading": (math.degrees(anchor_lon) + 180.0) % 360.0,
            "coverage_pct": covered_frac * 100.0, "lon_frac": lon_frac, "row_frac": row_frac,
            "anchor_index": anchor_i,
        }

    # ---- partial panorama: crop to the covered bounding box -----------------
    Hp, Wp = probe.height, probe.width
    ys = np.where(row_any)[0]
    lat_hi = math.pi / 2 - (ys.min() / float(Hp)) * math.pi
    lat_lo = math.pi / 2 - ((ys.max() + 1) / float(Hp)) * math.pi
    # Longitude range from the equatorial band (ignores pole / corner slivers).
    xs = np.where(col_ok)[0]
    if len(xs) == 0:
        xs = np.where(col_any)[0]
    c0, c1 = _circular_arc(xs, Wp)
    margin = math.radians(0.6)
    lat_hi = min(math.pi / 2, lat_hi + margin)
    lat_lo = max(-math.pi / 2, lat_lo - margin)
    lon_span = min(2.0 * math.pi, (c1 - c0) / float(Wp) * 2.0 * math.pi + 2.0 * margin)
    # probe x = 0 is anchor_lon (seam through anchor), so column c maps to anchor_lon + c/Wp*2pi
    lon_left = anchor_lon + c0 / float(Wp) * 2.0 * math.pi - margin
    lat_span = lat_hi - lat_lo

    arc_deg = math.degrees(lon_span)
    if options.width:
        width = int(options.width)
    else:
        width = int(round(AUTO_SPHERE_WIDTH * lon_span / (2.0 * math.pi)))
    width = max(1200, min(16384, width)) // 2 * 2
    ppd = width / arc_deg
    height = max(400, int(round(math.degrees(lat_span) * ppd)))
    canvas = Canvas(width, height, lon_left, lon_span, lat_hi, lat_span)

    full_w = int(round(360.0 * ppd))
    full_h = int(round(180.0 * ppd))
    left = int(round(((math.degrees(lon_left) + 180.0) % 360.0) * ppd)) % full_w
    top = int(round((90.0 - math.degrees(lat_hi)) * ppd))
    top = max(0, min(full_h - height, top))
    center_lon = lon_left + lon_span / 2.0
    return {
        "kind": "partial", "canvas": canvas, "full_w": full_w, "full_h": full_h,
        "left": left, "top": top, "initial_yaw": math.degrees(_wrap_near(center_lon, 0.0)),
        "pose_heading": 0.0,  # crop offsets are encoded against full-mosaic lon 0
        "coverage_pct": covered_frac * 100.0, "lon_frac": lon_frac, "row_frac": row_frac,
        "anchor_index": anchor_i, "arc_lon_deg": arc_deg, "arc_lat_deg": math.degrees(lat_span),
    }


# ---------------------------------------------------------------------------
# Thumbnails
# ---------------------------------------------------------------------------

def make_thumbnail(path: str, out_path: str, width: int = 640, quality: int = 86) -> bool:
    try:
        from PIL import Image
        out_path = str(out_path)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with Image.open(path) as im:
            im.draft("RGB", (width, max(1, int(width * im.height / im.width))))
            im = im.convert("RGB")
            t = im.copy()
            t.thumbnail((width, 100000), Image.LANCZOS)
            t.save(out_path, "JPEG", quality=quality)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def stitch(paths: list[str], output_path: str, options: StitchOptions | None = None,
           progress_cb=None, cancel_cb=None, thumb_path: str | None = None,
           preview_path: str | None = None) -> dict:
    """Stitch DJI panorama frames into a 2:1 equirectangular JPEG.

    ``progress_cb(stage, message, fraction)`` is called along the way;
    ``cancel_cb()`` returning True aborts with ``blend.Cancelled``.
    Returns a result dict (written to ``output_path``).
    """
    options = options or StitchOptions()
    t_start = time.time()

    def emit(stage: str, message: str, frac: float | None = None):
        if progress_cb:
            try:
                progress_cb(stage, message, frac)
            except Exception:
                pass

    def check_cancel():
        if cancel_cb and cancel_cb():
            raise Cancelled()

    paths = [str(p) for p in paths]
    if not paths:
        raise StitchError("没有输入照片", "no_input")

    # 1. metadata ------------------------------------------------------------
    emit("meta", "读取 XMP 云台姿态与 EXIF 焦距…", 0.01)
    metas: list[FrameMeta] = []
    for p in paths:
        if Path(p).suffix.lower() not in (".jpg", ".jpeg"):
            continue
        m = read_frame_meta(p)
        if m.has_gimbal and m.width > 0:
            metas.append(m)
    if not metas:
        raise StitchError(
            "这些照片不包含大疆云台姿态信息（drone-dji:GimbalYawDegree / GimbalPitchDegree）。"
            "请使用大疆全景模式拍摄的原始 JPG；已合成的 720 全景图可直接在“球幕查看”中打开。",
            "no_gimbal")
    if len(metas) < 2:
        raise StitchError("至少需要 2 张带云台姿态的全景原始帧才能拼接", "too_few_frames")

    cams = [FrameCamera.from_meta(m) for m in metas]
    rotations = [c.R.copy() for c in cams]
    skipped = len(paths) - len(metas)
    emit("meta", f"读取完成：{len(metas)} 帧可用" + (f"，忽略 {skipped} 个无效文件" if skipped else ""), 0.03)
    check_cancel()

    # 2. pose refinement -----------------------------------------------------
    align_info: dict = {"refined": False, "reason": "disabled"}
    if options.refine and len(cams) >= 3:
        def refine_progress(stage, msg, frac):
            emit("refine", msg, 0.05 + 0.30 * (frac if frac is not None else 0.0))

        cams, align_info = refine_poses(cams, progress_cb=refine_progress, cancel_cb=cancel_cb)
        rotations = [c.R.copy() for c in cams]
    else:
        emit("refine", "跳过特征精修，直接使用云台姿态" if len(cams) >= 3 else "帧数较少，直接使用云台姿态", 0.30)
    check_cancel()
    gc.collect()

    # 3. canvas planning -----------------------------------------------------
    plan = _plan_canvas(cams, rotations, options, emit)
    canvas: Canvas = plan["canvas"]
    W, H = canvas.width, canvas.height
    check_cancel()

    # 4. exposure / color equalisation on small probe, then streaming render ---
    from .blend import accumulate_probe_maps, render_smooth_from_warper

    probe_w = min(768, W)
    probe_canvas = canvas.at_width(probe_w)
    pw_p, ph_p = probe_canvas.width, probe_canvas.height
    emit("exposure", "在缩略探针上拟合线性光曝光与平滑增益场…", 0.40)
    gpu = get_gpu() if getattr(options, "use_gpu", True) else None
    if gpu is not None:
        try:
            emit("exposure", f"CUDA GPU 加速已启用（{gpu.name}）：GPU 探针投影与色彩拟合…", 0.38)
            p_lum, p_w, p_c = gpu.probe_accumulate(metas, cams, rotations, pw_p, ph_p,
                                                   canvas.lon_left, canvas.lon_span,
                                                   canvas.lat_top, canvas.lat_span, options.weight_power)
        except Exception as _gex:
            emit("exposure", f"GPU 探针执行异常（{_gex}），自动切换 CPU 继续计算…", 0.39)
            gpu = None
            p_lum = p_w = p_c = None
    if gpu is None:
        probe_tiles = []
        for i, m in enumerate(metas):
            check_cancel()
            probe_tiles.append(warp_tiles_to_linear(m, cams[i], rotations[i], probe_canvas,
                                                    power=options.weight_power))
        p_lum, p_w, p_c = accumulate_probe_maps(probe_tiles, pw_p, ph_p, pw_p, ph_p)
        del probe_tiles
    gc.collect()
    check_cancel()

    scalar_alpha = None
    gains_report = []
    gain_maps = None
    if options.exposure == "auto":
        log_e = exif_log_exposure(metas)
        alpha = fit_scalar_gains([], W, H, exif_log_e=-log_e, prior_strength=options.gain_prior_strength,
                                 probe_stats=(p_lum, p_w, p_c), probe_dims=(pw_p, ph_p))
        scalar_alpha = alpha
        gains_report = [round(math.exp(float(a)), 3) for a in alpha]
        if options.blend != "linear":
            gain_maps, _ = build_smooth_gain_maps([], W, H, alpha, n_iter=options.gm_n_iter,
                                                 sigma_rel=options.gm_sigma_rel, strength=options.gm_strength,
                                                 probe_stats=(p_lum, p_w, p_c), probe_dims=(pw_p, ph_p),
                                                 max_clip=options.gm_max_clip)
        del alpha
    del p_lum, p_w, p_c
    gc.collect()
    check_cancel()

    # 5. streaming spherical projection + blend -------------------------------
    def frame_warp(i):
        m = metas[i]
        return warp_tiles_to_linear(m, cams[i], rotations[i], canvas, power=options.weight_power)

    def render_progress(done, total):
        emit("render", f"球面投影与色彩融合 {done}/{total} · {metas[done - 1].name}",
             0.44 + 0.40 * (done / max(1, n_frames_render)))

    n_frames_render = len(metas)
    seam_kind = None
    if options.blend == "seam":
        from .blend import compute_seam_ownership, render_seam_from_warper
        dev_txt = "GPU 加速" if gpu is not None else "CPU"
        emit("render", f"智能接缝去重影融合（{dev_txt} · {W}×{H}）…", 0.44)
        warp_fn = gpu.warp_tiles if gpu is not None else None
        owner_full, seam_kind = compute_seam_ownership(
            metas, cams, rotations, canvas,
            scalar_alpha=scalar_alpha if options.exposure == "auto" else None,
            gain_maps=gain_maps, seam_width=options.seam_width,
            seam_method=options.seam_method, label_smooth_px=options.seam_label_smooth_px,
            contrast_smooth_px=options.contrast_smooth_px, contrast_ang_mix=options.contrast_ang_mix,
            warp_fn=warp_fn, cancel_cb=cancel_cb,
        )
        emit("render", f"接缝归属完成（{seam_kind}），正在{dev_txt}渲染融合…", 0.52)
        _gpu_render_ok = False
        if gpu is not None:
            try:
                if getattr(options, "seam_twoband", False):
                    srgb, cov = gpu.render_twoband(
                        metas, cams, rotations, canvas, owner_full,
                        gain_maps=gain_maps, scalar_alpha=scalar_alpha if options.exposure == "auto" else None,
                        detail_sigma=options.seam_feather_sigma,
                    )
                else:
                    srgb, cov = gpu.render_seam(
                        metas, cams, rotations, canvas, owner_full,
                        gain_maps=gain_maps, scalar_alpha=scalar_alpha if options.exposure == "auto" else None,
                        feather_sigma=options.seam_feather_sigma,
                    )
                _gpu_render_ok = True
            except Exception as _gex:
                emit("render", f"GPU 融合异常（{_gex}），自动切换 CPU 继续完成…", 0.56)
                gpu = None
        if not _gpu_render_ok:
            srgb, cov = render_seam_from_warper(
                lambda i: warp_tiles_to_linear(metas[i], cams[i], rotations[i], canvas, power=options.weight_power),
                owner_full, W, H, n_frames_render,
                scalar_alpha=scalar_alpha if options.exposure == "auto" else None,
                gain_maps=gain_maps,
                feather_sigma=options.seam_feather_sigma if options.seam_feather_sigma is not None else 3.0 * (W / 6144.0),
                cancel_cb=cancel_cb, progress_cb=lambda d, t: render_progress(d, t),
            )
    elif options.blend == "multiband":
        emit("render", f"图割接缝多频段融合（{W}×{H}）…", 0.44)
        srgb, cov, seam_kind = render_multiband_gc(
            metas, cams, rotations, canvas,
            scalar_alpha=scalar_alpha if options.exposure == "auto" else None,
            gain_maps=gain_maps, max_levels=max(5, options.max_levels),
            cancel_cb=cancel_cb, progress_cb=lambda d, t, *a: render_progress(d, t))
    else:
        mode_txt = "平滑色彩融合" if options.blend != "linear" else "平滑加权融合（仅曝光增益）"
        emit("render", f"{mode_txt}（{W}×{H}）…", 0.44)
        srgb, cov = render_smooth_from_warper(frame_warp, W, H, n_frames_render,
                                             scalar_alpha=scalar_alpha if options.blend == "linear" else None,
                                             gain_maps=gain_maps, cancel_cb=cancel_cb,
                                             progress_cb=render_progress)
    del scalar_alpha, gain_maps
    gc.collect()
    check_cancel()

    # 6. hole filling --------------------------------------------------------
    hole_pct = float((cov < 0.5).mean() * 100.0)
    filled = False
    if options.fill_sky and plan["kind"] == "sphere" and hole_pct > 1e-4:
        emit("fill", f"补全天顶/空洞（占球面 {hole_pct:.1f}%）…", 0.86)
        _jfn = None
        if gpu is not None:
            from .blend import _jacobi_solve as _cpu_jacobi
            def _safe_jacobi(s_, b_, m_, it_):
                try:
                    return gpu.jacobi_solve(s_, b_, m_, it_)
                except Exception:
                    return _cpu_jacobi(s_, b_, m_, it_)
            _jfn = _safe_jacobi
        srgb = fill_panorama_holes(srgb, cov, jacobi_fn=_jfn)
        filled = True
    del cov
    gc.collect()
    check_cancel()

    # 7. save ----------------------------------------------------------------
    emit("save", "写出 2:1 全景 JPEG 与 GPano 元数据…", 0.92)
    equirect = np.clip(np.round(srgb), 0.0, 255.0).astype(np.uint8)
    del srgb
    xmp = build_gpano_xmp(
        W, H, full_w=plan["full_w"], full_h=plan["full_h"], left=plan["left"], top=plan["top"],
        software=APP_SOFTWARE, initial_heading=float(plan["initial_yaw"] % 360.0),
        pose_heading=plan["pose_heading"],
    )
    exif = build_output_exif([m.path for m in metas])
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    save_jpeg_with_meta(output_path, equirect, xmp=xmp, exif=exif, quality=options.quality)
    del equirect
    gc.collect()

    if thumb_path:
        make_thumbnail(output_path, thumb_path, width=640, quality=86)
    if preview_path:
        make_thumbnail(output_path, preview_path, width=2048, quality=88)

    elapsed = time.time() - t_start
    emit("done", f"完成：{W}×{H}，用时 {elapsed:.1f}s", 1.0)

    return {
        "output": os.path.abspath(output_path),
        "width": W, "height": H,
        "full_w": plan["full_w"], "full_h": plan["full_h"],
        "left": plan["left"], "top": plan["top"],
        "kind": plan["kind"],
        "initial_yaw": round(plan["initial_yaw"], 2),
        "pose_heading": round(plan["pose_heading"], 2),
        "frames": len(metas), "skipped": skipped,
        "seconds": round(elapsed, 2),
        "coverage_pct": round(plan["coverage_pct"], 1),
        "hole_pct": round(hole_pct, 2), "filled": filled,
        "gains": gains_report,
        "alignment": align_info,
        "exposure": options.exposure, "blend": options.blend, "refine": options.refine,
        "seam_kind": seam_kind,
        "size_bytes": os.path.getsize(output_path),
        "camera_model": next((m.model for m in metas if m.model), ""),
        "xmp": {"projection": "equirectangular", "full_w": plan["full_w"], "full_h": plan["full_h"],
                "crop_w": W, "crop_h": H, "left": plan["left"], "top": plan["top"]},
    }
