"""DJI XMP / EXIF metadata, GPano XMP generation and image loading helpers.

DJI panorama frames carry the exact gimbal orientation in their XMP packet
(``drone-dji:GimbalYawDegree`` / ``GimbalPitchDegree`` / ``GimbalRollDegree``).
Together with the EXIF focal length this gives a very good initial pose for
every frame; feature-based bundle adjustment refines it afterwards.
"""
from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

_FULLFRAME_DIAG = math.hypot(36.0, 24.0)  # 43.2666 mm
_XMP_ATTR_RE = re.compile(r'([\w-]+):(\w+)="([^"]*)"')

# 35 mm equivalent focal length of the wide camera for models that sometimes
# omit FocalLengthIn35mmFilm from EXIF.
_MODEL_FOCAL35 = {
    "FC220": 28.0,   # Mavic Pro
    "FC2204": 24.0,  # Mavic 2 Pro (Hasselblad)
    "FC3170": 24.0,  # Mavic Air
    "FC6310": 24.0,  # Phantom 4 Pro
    "FC7303": 24.0,  # Mini 2
    "FC8482": 24.0,  # Air 3 wide
    "FC8282": 24.0,  # Mavic 3 Enterprise
    "FC3582": 24.0,  # Mini 4 Pro
    "FC3411": 22.0,  # Air 2S
    "FC3682": 24.0,  # DJI Mavic 3 Pro / wide camera 24mm equivalent
}

STITCH_EXTS = {".jpg", ".jpeg"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


# ---------------------------------------------------------------------------
# Raw metadata readers
# ---------------------------------------------------------------------------

def read_xmp_attrs(path: str | Path, max_bytes: int = 768 * 1024) -> dict[str, str]:
    """Return XMP attributes as ``{"namespace:Name": value}``.

    DJI writes XMP near the start of the file; reading only the first
    ``max_bytes`` avoids scanning multi-megabyte JPEGs.
    """
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes)
    except OSError:
        return {}
    start = data.find(b"<x:xmpmeta")
    end = data.find(b"</x:xmpmeta>")
    if start < 0 or end < 0 or end <= start:
        return {}
    text = data[start:end].decode("utf-8", "replace")
    return {f"{ns}:{k}": v for ns, k, v in _XMP_ATTR_RE.findall(text)}


def _ratio(v) -> float | None:
    try:
        if hasattr(v, "numerator") and hasattr(v, "denominator"):
            return float(v.numerator) / float(v.denominator) if v.denominator else None
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _to_float(v) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def read_exif_info(path: str | Path) -> dict:
    """Extract the EXIF fields needed for camera intrinsics and output EXIF."""
    info: dict = {
        "focal_mm": None, "focal35": None, "fpx": None, "fpx_unit": None,
        "make": None, "model": None, "datetime": None,
        "exposure_time": None, "fnumber": None, "iso": None,
        "gps": None,
    }
    try:
        with Image.open(path) as im:
            exif = im.getexif() or {}
            sub = {}
            try:
                sub = exif.get_ifd(0x8769) or {}
            except Exception:
                sub = {}
            info["make"] = exif.get(271)
            info["model"] = exif.get(272)
            info["datetime"] = exif.get(36867) or exif.get(306) or sub.get(36867)
            info["focal_mm"] = _ratio(sub.get(0x920A))
            info["focal35"] = _ratio(sub.get(0xA405))
            info["fpx"] = _ratio(sub.get(0xA20E))
            info["fpx_unit"] = sub.get(0xA210)
            info["exposure_time"] = _ratio(sub.get(0x829A))
            info["fnumber"] = _ratio(sub.get(0x829D))
            info["iso"] = _ratio(sub.get(0x8827))
            try:
                gps = exif.get_ifd(0x8825) or {}
                if gps:
                    info["gps"] = gps
            except Exception:
                pass
    except Exception:
        pass
    return info


def _gps_decimal(gps: dict, key_lat: int, key_ref: int, key_lon: int, key_lon_ref: int):
    """Convert a PIL GPS IFD dict to decimal (lat, lon) degrees, or None."""
    try:
        lat_dms = gps.get(key_lat)
        lon_dms = gps.get(key_lon)
        if not lat_dms or not lon_dms:
            return None
        lat = sum(_ratio(v) / (60.0 ** i) for i, v in enumerate(lat_dms))
        lon = sum(_ratio(v) / (60.0 ** i) for i, v in enumerate(lon_dms))
        if str(gps.get(key_ref, "N")).upper().startswith("S"):
            lat = -lat
        if str(gps.get(key_lon_ref, "E")).upper().startswith("W"):
            lon = -lon
        if not (math.isfinite(lat) and math.isfinite(lon)):
            return None
        return lat, lon
    except Exception:
        return None


def estimate_focal_px(width: int, height: int, focal_mm, focal35, fpx, fpx_unit, model) -> tuple[float, str]:
    """Best-effort pixel focal length and where it came from.

    Priority: 35 mm equivalent -> EXIF focal plane resolution -> model table ->
    a sane 24 mm-equivalent default.  The result is always validated against a
    plausible field of view.
    """
    diag = math.hypot(width, height)

    def plausible(f: float) -> bool:
        if not math.isfinite(f) or f <= 0:
            return False
        hfov = math.degrees(2 * math.atan(width / (2 * f)))
        return 25.0 <= hfov <= 145.0

    if focal35 and focal35 > 1:
        f = focal35 * diag / _FULLFRAME_DIAG
        if plausible(f):
            return f, "exif-35mm"

    if focal_mm and fpx and fpx_unit:
        # EXIF FocalPlaneResolutionUnit: 2=inch, 3=cm, 4=mm, 5=um
        unit_mm = {2: 25.4, 3: 10.0, 4: 1.0, 5: 0.001}.get(int(fpx_unit))
        if unit_mm:
            f = focal_mm * fpx / unit_mm
            if plausible(f):
                return f, "exif-focalplane"

    eq = _MODEL_FOCAL35.get(str(model or "").upper())
    if eq:
        f = eq * diag / _FULLFRAME_DIAG
        if plausible(f):
            return f, "model-preset"

    return 24.0 * diag / _FULLFRAME_DIAG, "default-24mm"


# ---------------------------------------------------------------------------
# Frame metadata
# ---------------------------------------------------------------------------

@dataclass
class FrameMeta:
    path: str
    name: str
    width: int
    height: int
    focal_px: float
    focal_source: str
    focal_mm: float | None = None
    focal35: float | None = None
    model: str | None = None
    make: str | None = None
    yaw: float | None = None
    pitch: float | None = None
    roll: float | None = None
    has_gimbal: bool = False
    lat: float | None = None
    lon: float | None = None
    datetime: str | None = None
    size_bytes: int = 0
    xmp: dict = field(default_factory=dict, repr=False)
    exif: dict = field(default_factory=dict, repr=False)

    @property
    def hfov_deg(self) -> float:
        return math.degrees(2.0 * math.atan(self.width / (2.0 * self.focal_px)))

    @property
    def vfov_deg(self) -> float:
        return math.degrees(2.0 * math.atan(self.height / (2.0 * self.focal_px)))

    def to_public(self) -> dict:
        return {
            "name": self.name, "width": self.width, "height": self.height,
            "focal_px": round(self.focal_px, 2), "focal35": self.focal35,
            "hfov": round(self.hfov_deg, 1), "vfov": round(self.vfov_deg, 1),
            "model": self.model, "has_gimbal": self.has_gimbal,
            "yaw": None if self.yaw is None else round(self.yaw, 2),
            "pitch": None if self.pitch is None else round(self.pitch, 2),
            "roll": None if self.roll is None else round(self.roll, 2),
            "size_mb": round(self.size_bytes / 1048576.0, 2),
        }


def read_frame_meta(path: str | Path) -> FrameMeta:
    path = str(path)
    xmp = read_xmp_attrs(path)
    exif = read_exif_info(path)

    width = height = 0
    try:
        with Image.open(path) as im:
            width, height = im.size
    except Exception:
        pass

    def dji(name: str) -> float | None:
        return _to_float(xmp.get(f"drone-dji:{name}"))

    yaw, pitch, roll = dji("GimbalYawDegree"), dji("GimbalPitchDegree"), dji("GimbalRollDegree")
    has_gimbal = yaw is not None and pitch is not None
    if roll is None:
        roll = 0.0

    model = str(exif.get("model") or xmp.get("tiff:Model") or "").strip("\x00 ")
    make = str(exif.get("make") or xmp.get("tiff:Make") or "").strip("\x00 ")

    focal_px, focal_src = estimate_focal_px(
        width or 4000, height or 3000, exif.get("focal_mm"), exif.get("focal35"),
        exif.get("fpx"), exif.get("fpx_unit"), model,
    )

    lat = lon = None
    if xmp.get("drone-dji:GpsLatitude") and xmp.get("drone-dji:GpsLongitude"):
        lat = _to_float(xmp.get("drone-dji:GpsLatitude"))
        lon = _to_float(xmp.get("drone-dji:GpsLongitude"))
    elif exif.get("gps"):
        g = _gps_decimal(exif["gps"], 2, 1, 4, 3)
        if g:
            lat, lon = g

    try:
        size_bytes = Path(path).stat().st_size
    except OSError:
        size_bytes = 0

    return FrameMeta(
        path=path, name=Path(path).name, width=width, height=height,
        focal_px=focal_px, focal_source=focal_src,
        focal_mm=exif.get("focal_mm"), focal35=exif.get("focal35"),
        model=model, make=make, yaw=yaw, pitch=pitch, roll=roll, has_gimbal=has_gimbal,
        lat=lat, lon=lon, datetime=exif.get("datetime"), size_bytes=size_bytes,
        xmp=xmp, exif=exif,
    )


# ---------------------------------------------------------------------------
# GPano (Google Photo Sphere) metadata
# ---------------------------------------------------------------------------

def read_gpano_from_xmp(xmp: dict[str, str]) -> dict | None:
    """Return GPano crop info from XMP attrs, or None when not marked panoramic."""
    try:
        if xmp.get("GPano:ProjectionType", "equirectangular") != "equirectangular":
            return None
        fw = int(float(xmp["GPano:FullPanoWidthPixels"]))
        fh = int(float(xmp["GPano:FullPanoHeightPixels"]))
        cw = int(float(xmp.get("GPano:CroppedAreaImageWidthPixels", fw)))
        ch = int(float(xmp.get("GPano:CroppedAreaImageHeightPixels", fh)))
        left = int(float(xmp.get("GPano:CroppedAreaLeftPixels", 0)))
        top = int(float(xmp.get("GPano:CroppedAreaTopPixels", 0)))
        heading = float(xmp.get("GPano:InitialViewHeadingDegrees", xmp.get("GPano:PoseHeadingDegrees", 0)) or 0)
        if fw <= 0 or fh <= 0 or cw <= 0 or ch <= 0:
            return None
        return {"full_w": fw, "full_h": fh, "crop_w": cw, "crop_h": ch,
                "left": left, "top": top, "heading": heading}
    except (KeyError, TypeError, ValueError):
        return None


def build_gpano_xmp(width: int, height: int, full_w: int | None = None,
                    full_h: int | None = None, left: int = 0, top: int = 0,
                    software: str = "AeroPano 720 Studio",
                    initial_heading: float = 0.0, pose_heading: float | None = None) -> bytes:
    """Build an XMP packet recognised by Google Photos / Facebook / VR viewers."""
    full_w = full_w or width
    full_h = full_h or height
    pose = initial_heading if pose_heading is None else pose_heading
    text = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:GPano="http://ns.google.com/photos/1.0/panorama/"'
        ' GPano:ProjectionType="equirectangular" GPano:UsePanoramaViewer="True"'
        f' GPano:CroppedAreaImageWidthPixels="{width}"'
        f' GPano:CroppedAreaImageHeightPixels="{height}"'
        f' GPano:FullPanoWidthPixels="{full_w}"'
        f' GPano:FullPanoHeightPixels="{full_h}"'
        f' GPano:CroppedAreaLeftPixels="{left}"'
        f' GPano:CroppedAreaTopPixels="{top}"'
        f' GPano:InitialViewHeadingDegrees="{initial_heading:g}"'
        ' GPano:InitialViewPitchDegrees="0" GPano:InitialViewRollDegrees="0"'
        f' GPano:PoseHeadingDegrees="{pose:g}"'
        ' GPano:PosePitchDegrees="0" GPano:PoseRollDegrees="0"'
        f' GPano:StitchingSoftware="{software}"/>'
        '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    )
    return text.encode("utf-8")


def build_output_exif(paths: list[str], first_exif: dict | None = None) -> Image.Exif | None:
    """Copy Make/Model/DateTime/GPS from the first source frame to the panorama."""
    ex = Image.Exif()
    try:
        src_path = paths[0] if paths else None
        if not src_path:
            return None
        with Image.open(src_path) as im:
            src = im.getexif() or {}
        for tag in (271, 272, 306, 36867):
            v = src.get(tag)
            if v is not None:
                ex[tag] = v
        try:
            gps = src.get_ifd(0x8825)
            if gps:
                ex[0x8825] = gps
        except Exception:
            pass
        return ex
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Image loading
# ---------------------------------------------------------------------------

def load_frame(path: str | Path, cam_width: int, target_w: int | None = None,
               mode: str = "RGB") -> tuple[np.ndarray, float]:
    """Load a frame as a numpy array, using JPEG draft decoding when possible.

    ``cam_width`` is the original frame width the camera intrinsics refer to.
    ``target_w`` is the width that would fully cover the output panorama; the
    JPEG decoder may return a smaller power-of-two scale (1/2, 1/4, 1/8) which
    is still at least ``target_w`` where possible.  Returns ``(array, scale)``
    where ``scale = decoded_width / cam_width``.
    """
    im = Image.open(path)
    if target_w is not None and getattr(im, "format", "") == "JPEG":
        try:
            ratio = im.height / float(im.width)
            # draft picks the smallest DCT scale whose decoded size is >= requested
            im.draft(mode, (max(1, int(target_w)), max(1, int(target_w * ratio))))
        except Exception:
            pass
    im = im.convert(mode)
    arr = np.asarray(im)
    scale = arr.shape[1] / float(cam_width)
    return arr, scale


def save_jpeg_with_meta(path: str | Path, image: np.ndarray, xmp: bytes | None = None,
                        exif: Image.Exif | None = None, quality: int = 95) -> None:
    """Save an RGB uint8 numpy image as JPEG with optional XMP and EXIF."""
    im = Image.fromarray(np.ascontiguousarray(image))
    kwargs: dict = {"quality": int(quality), "subsampling": 0, "optimize": False}
    if xmp:
        kwargs["xmp"] = xmp
    if exif is not None:
        try:
            kwargs["exif"] = exif.tobytes()
        except Exception:
            pass
    im.save(path, "JPEG", **kwargs)
