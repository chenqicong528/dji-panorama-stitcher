"""FastAPI server for AeroPano (local web app)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import (APP_NAME, APP_TITLE, AUTO_WIDTH, DATA_DIR, MAX_UPLOAD_FILES, MAX_UPLOAD_MB,
                     OUTPUTS_DIR, PREVIEWS_DIR, STATIC_DIR, THUMBS_DIR, UPLOADS_DIR, VERSION,
                     WIDTH_CHOICES, ensure_dirs)
from .jobs import JobManager
from .library import Library
from .pano.metadata import IMAGE_EXTS, STITCH_EXTS, read_frame_meta
from .pano.pipeline import AUTO_SPHERE_WIDTH, inspect_paths, is_equirect_candidate

ensure_dirs()
library = Library()
jobs = JobManager(max_workers=1)

_sources: dict[str, dict] = {}
_sources_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Source helpers
# ---------------------------------------------------------------------------

def _natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def _images_in(dirpath: Path, recursive: bool = False) -> list[Path]:
    try:
        it = dirpath.rglob("*") if recursive else dirpath.iterdir()
        files = [p for p in it if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    except OSError:
        return []
    return sorted(files, key=lambda p: _natural_key(p.name))


def _pick_set_in_dir(dirpath: Path) -> tuple[list[Path], list[str]]:
    """Pick the panorama frames inside one folder (preferring DJI gimbal JPGs)."""
    notes: list[str] = []
    files = _images_in(dirpath)
    if not files:
        return [], notes
    jpgs = [p for p in files if p.suffix.lower() in STITCH_EXTS]
    # single already-stitched pano
    if len(files) == 1:
        return files, notes
    if len(jpgs) >= 2:
        with_gimbal: list[Path] = []
        for p in jpgs[:MAX_UPLOAD_FILES + 1]:
            try:
                m = read_frame_meta(p)
                if m.has_gimbal and m.width > 0:
                    with_gimbal.append(p)
            except Exception:
                continue
        if len(with_gimbal) >= 2:
            others = len(files) - len(with_gimbal)
            if others > 0:
                notes.append(f"已自动筛选出 {len(with_gimbal)} 张带云台姿态的全景原始帧" + (f"，忽略 {others} 个其他文件" if others > 0 else ""))
            return with_gimbal[:MAX_UPLOAD_FILES], notes
        return jpgs[:MAX_UPLOAD_FILES], notes
    return files[:MAX_UPLOAD_FILES], notes


def _collect_local(path_str: str) -> tuple[list[str], list[str], str]:
    """Resolve a user supplied file/folder path into a list of image paths."""
    raw = (path_str or "").strip().strip('"').strip("'")
    if not raw:
        raise HTTPException(status_code=400, detail="请输入文件夹或文件路径")
    if raw.startswith("file://"):
        from urllib.parse import unquote, urlparse
        u = urlparse(raw)
        raw = unquote(u.path)
        if re.match(r"^/[A-Za-z]:", raw):
            raw = raw[1:]
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.exists():
        raise HTTPException(status_code=400, detail=f"路径不存在：{p}")
    notes: list[str] = []
    if p.is_file():
        if p.suffix.lower() not in IMAGE_EXTS:
            raise HTTPException(status_code=400, detail="请选择图片文件或包含全景照片的文件夹")
        return [str(p)], notes, str(p.parent)

    files, n = _pick_set_in_dir(p)
    notes.extend(n)
    if files:
        return [str(f) for f in files], notes, str(p)

    # look one level deeper for panorama set folders (e.g. SD card PANORAMA/001_0174)
    subdirs = sorted([d for d in p.iterdir() if d.is_dir()], key=lambda d: _natural_key(d.name))
    candidates = []
    for d in subdirs:
        imgs = _images_in(d)
        if imgs:
            candidates.append((d, imgs))
    if not candidates:
        raise HTTPException(status_code=400, detail="该文件夹里没有找到图片文件")
    # prefer sub folders named PANO* or containing gimbal metadata
    chosen = None
    for d, imgs in candidates:
        sel, n2 = _pick_set_in_dir(d)
        is_dji = any(x.suffix.lower() in STITCH_EXTS and x.name.upper().startswith("PANO") for x in imgs)
        if is_dji or (sel and len(sel) >= 2 and len(sel) == len(imgs)):
            # verify gimbal on first jpg
            ok = False
            for x in sel[:3]:
                if x.suffix.lower() in STITCH_EXTS:
                    try:
                        if read_frame_meta(x).has_gimbal:
                            ok = True
                            break
                    except Exception:
                        pass
            if ok or is_dji:
                chosen = (d, sel, n2)
                break
    if chosen is None:
        # fallback: the sub folder with the most images
        d, imgs = max(candidates, key=lambda c: len(c[1]))
        sel, n2 = _pick_set_in_dir(d)
        chosen = (d, sel, n2)
    d, sel, n2 = chosen
    notes.extend(n2)
    if len(candidates) > 1:
        notes.append(f"“{p.name}” 下发现 {len(candidates)} 个子文件夹，已选择 “{d.name}”（含 {len(sel)} 张照片）")
    return [str(f) for f in sel], notes, str(d)


def _make_source_thumbs(sid: str, paths: list[str], inspect: dict) -> None:
    """Small previews so the UI can show the selected frames."""
    from .pano.pipeline import make_thumbnail
    tdir = UPLOADS_DIR / "_thumbs"
    try:
        tdir.mkdir(parents=True, exist_ok=True)
        by_name = {os.path.basename(p): p for p in paths}
        if inspect.get("kind") == "equirect" and len(paths) == 1:
            out = tdir / f"{sid}_full.jpg"
            if make_thumbnail(paths[0], str(out), 1920, 88):
                inspect["preview_url"] = f"/media/uploads/_thumbs/{sid}_full.jpg"
            return
        for idx, fr in enumerate(inspect.get("frames", [])[:80]):
            src = by_name.get(fr.get("name", ""))
            if not src:
                continue
            out = tdir / f"{sid}_{idx:03d}.jpg"
            if make_thumbnail(src, str(out), 180, 82):
                fr["thumb_url"] = f"/media/uploads/_thumbs/{sid}_{idx:03d}.jpg"
    except Exception:
        pass


def _register_source(kind: str, paths: list[str], directory: str, inspect: dict, notes: list[str]) -> dict:
    sid = uuid.uuid4().hex[:10]
    _make_source_thumbs(sid, paths, inspect)
    src = {
        "id": sid, "kind": kind, "paths": paths, "dir": directory,
        "inspect": inspect, "notes": notes, "created": time.time(),
        "source_name": Path(directory).name if directory else "",
    }
    with _sources_lock:
        _sources[sid] = src
        if len(_sources) > 40:
            for k in sorted(_sources.keys(), key=lambda k: _sources[k]["created"])[:-30]:
                _sources.pop(k, None)
    return src


def _public_source(src: dict) -> dict:
    return {"source_id": src["id"], "source_name": src["source_name"], "dir": src["dir"],
            "inspect": src["inspect"], "notes": src["notes"], "file_count": len(src["paths"])}


def _safe_name(name: str) -> str:
    name = Path(name or "image.jpg").name
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name or "image.jpg"


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------

class LocalSourceIn(BaseModel):
    path: str


class JobIn(BaseModel):
    source_id: str
    options: dict[str, Any] = {}
    title: str | None = None


class ImportLocalIn(BaseModel):
    path: str
    title: str | None = None


class TitleIn(BaseModel):
    title: str


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title=APP_TITLE, version=VERSION)


def _gpu_info() -> dict:
    try:
        from .pano.gpu import get_gpu
        g = get_gpu()
        return {"available": g is not None, "name": g.name if g is not None else ""}
    except Exception:
        return {"available": False, "name": ""}


@app.get("/api/meta")
def api_meta():
    return {
        "name": APP_NAME, "title": APP_TITLE, "version": VERSION,
        "width_choices": WIDTH_CHOICES, "auto_width": AUTO_SPHERE_WIDTH,
        "max_upload_files": MAX_UPLOAD_FILES, "max_upload_mb": MAX_UPLOAD_MB,
        "platform": sys.platform,
        "gpu": _gpu_info(),
    }


@app.post("/api/source/local")
def api_source_local(body: LocalSourceIn):
    files, notes, folder = _collect_local(body.path)
    info = inspect_paths(files)
    info["notes"] = notes + info.get("notes", [])
    src = _register_source("local", files, folder, info, notes)
    out = _public_source(src)
    out["local_path"] = files[0] if info.get("kind") == "equirect" else folder
    return out


@app.post("/api/source/upload")
async def api_source_upload(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="没有收到文件")
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(status_code=400, detail=f"一次最多上传 {MAX_UPLOAD_FILES} 个文件")
    sid = uuid.uuid4().hex[:10]
    dest_dir = UPLOADS_DIR / sid
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    total = 0
    limit = MAX_UPLOAD_MB * 1024 * 1024
    # sort by natural filename so PANO_0001..PANOx order is preserved
    incoming = []
    for i, f in enumerate(files):
        incoming.append((_natural_key(f.filename or f"file_{i:03d}.jpg"), i, f))
    incoming.sort(key=lambda x: (x[0], x[1]))
    try:
        for idx, (_, _, f) in enumerate(incoming):
            base = _safe_name(f.filename or f"image_{idx:03d}.jpg")
            if Path(base).suffix.lower() not in IMAGE_EXTS:
                # keep going but skip obviously non-image files (e.g. .DS_Store, text)
                continue
            dest = dest_dir / base
            if dest.exists():
                dest = dest_dir / f"{idx:04d}_{base}"
            with open(dest, "wb") as out:
                while True:
                    chunk = await f.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise HTTPException(status_code=413, detail=f"上传内容超过 {MAX_UPLOAD_MB} MB 限制")
                    out.write(chunk)
            saved.append(dest)
    except HTTPException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    if not saved:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="上传的文件里没有可用的图片")

    paths = [str(p) for p in saved]
    info = inspect_paths(paths)
    # Apply the same "prefer gimbal frames" filter used for folders
    if info.get("kind") == "dji_frames" and info.get("usable_count", 0) >= 2:
        usable_names = {f["name"] for f in info["frames"]}
        kept = [str(p) for p in saved if p.name in usable_names]
        if kept:
            skipped = len(saved) - len(kept)
            paths = kept
            if skipped:
                info["notes"].append(f"已自动筛选出 {len(kept)} 张带云台姿态的全景原始帧，忽略 {skipped} 个其他文件")
                info["skipped"] = [s for s in info.get("skipped", [])][:20]
    src = _register_source("upload", paths, saved[0].parent.name if saved else sid, info, [])
    src["source_name"] = _safe_name(incoming[0][2].filename or "上传素材")
    out = _public_source(src)
    out["local_path"] = ""
    return out


@app.post("/api/jobs")
def api_create_job(body: JobIn):
    with _sources_lock:
        src = _sources.get(body.source_id)
    if not src:
        raise HTTPException(status_code=404, detail="素材已失效，请重新选择照片")
    info = src["inspect"]
    if info.get("kind") == "equirect":
        raise HTTPException(status_code=409, detail="这是一张已合成的 2:1 全景图，无需拼接，可直接导入作品库查看")
    if info.get("kind") != "dji_frames" or info.get("usable_count", 0) < 2:
        raise HTTPException(status_code=400, detail="素材不完整：至少需要 2 张带大疆云台姿态的全景原始帧")

    opts_in = body.options or {}
    width = opts_in.get("width")
    try:
        width = int(width) if width not in (None, "", 0, "auto") else None
    except (TypeError, ValueError):
        width = None
    if width is not None:
        width = max(1024, min(16384, width))
    options = {
        "width": width,
        "refine": bool(opts_in.get("refine", True)),
        "exposure": opts_in.get("exposure", "auto") if opts_in.get("exposure") in ("auto", "none") else "auto",
        "blend": opts_in.get("blend", "seam") if opts_in.get("blend") in ("seam", "smooth", "multiband", "linear") else "seam",
        "use_gpu": bool(opts_in.get("use_gpu", True)),
        "seam": bool(opts_in.get("seam", False)),
        "fill_sky": bool(opts_in.get("fill_sky", True)),
        "quality": int(opts_in.get("quality", 95) or 95),
    }
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_id = f"pano_{stamp}_{uuid.uuid4().hex[:4]}"
    output_path = str(OUTPUTS_DIR / f"{out_id}.jpg")
    thumb_path = ""
    preview_path = ""
    meta = {"title": (body.title or "").strip(), "source_name": src.get("source_name", "")}

    def on_done(result: dict, meta_: dict):
        return library.add_stitched(result, meta_)

    job = jobs.submit_stitch(src["paths"], output_path, options, thumb_path, preview_path,
                             meta=meta, on_done=on_done)
    return job.public()


@app.get("/api/jobs/active")
def api_job_active():
    j = jobs.active()
    return {"job": j.public() if j else None}


@app.get("/api/jobs/{job_id}")
def api_job_get(job_id: str):
    j = jobs.get(job_id)
    if not j:
        raise HTTPException(status_code=404, detail="任务不存在")
    return j.public()


@app.post("/api/jobs/{job_id}/cancel")
def api_job_cancel(job_id: str):
    ok = jobs.cancel(job_id)
    j = jobs.get(job_id)
    return {"ok": ok, "job": j.public() if j else None}


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------

@app.get("/api/library")
def api_library():
    return {"items": library.list()}


@app.get("/api/library/{item_id}")
def api_library_get(item_id: str):
    it = library.get(item_id)
    if not it:
        raise HTTPException(status_code=404, detail="作品不存在")
    return it


@app.post("/api/library/import")
async def api_library_import(file: UploadFile = File(...), title: str | None = Form(None)):
    name = _safe_name(file.filename or "pano.jpg")
    if Path(name).suffix.lower() not in IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="请选择 JPG / PNG / WebP 全景图片")
    sid = uuid.uuid4().hex[:10]
    dest_dir = UPLOADS_DIR / ("import_" + sid)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    total = 0
    limit = MAX_UPLOAD_MB * 1024 * 1024
    with open(dest, "wb") as out:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                shutil.rmtree(dest_dir, ignore_errors=True)
                raise HTTPException(status_code=413, detail=f"图片超过 {MAX_UPLOAD_MB} MB 限制")
            out.write(chunk)
    try:
        item = library.import_image(dest, original_name=name, title=title)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法读取这张图片：{exc}")
    finally:
        shutil.rmtree(dest_dir, ignore_errors=True)
    return item


@app.post("/api/library/import-local")
def api_library_import_local(body: ImportLocalIn):
    raw = (body.path or "").strip().strip('"').strip("'")
    if not raw:
        raise HTTPException(status_code=400, detail="请输入图片路径")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.is_file():
        raise HTTPException(status_code=400, detail=f"文件不存在：{p}")
    if p.suffix.lower() not in IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="请选择图片文件")
    try:
        return library.import_image(p, original_name=p.name, title=body.title)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法读取这张图片：{exc}")


@app.patch("/api/library/{item_id}")
def api_library_rename(item_id: str, body: TitleIn):
    it = library.update_title(item_id, body.title)
    if not it:
        raise HTTPException(status_code=404, detail="作品不存在")
    return it


@app.delete("/api/library/{item_id}")
def api_library_delete(item_id: str):
    if not library.delete(item_id):
        raise HTTPException(status_code=404, detail="作品不存在")
    return {"ok": True}


@app.post("/api/library/{item_id}/reveal")
def api_library_reveal(item_id: str):
    raw = library.get_raw(item_id)
    if not raw:
        raise HTTPException(status_code=404, detail="作品不存在")
    p = DATA_DIR / raw["file"]
    try:
        if sys.platform.startswith("win"):
            if p.exists():
                subprocess.Popen(["explorer", "/select,", str(p)])
            else:
                os.startfile(str(DATA_DIR / "outputs"))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent)])
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"无法打开文件夹：{exc}")


# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------

app.mount("/media", StaticFiles(directory=str(DATA_DIR)), name="media")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
def favicon():
    p = STATIC_DIR / "favicon.svg"
    if p.exists():
        return FileResponse(str(p), media_type="image/svg+xml")
    raise HTTPException(status_code=404)


@app.exception_handler(HTTPException)
async def http_exc_handler(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail, "detail": exc.detail})
