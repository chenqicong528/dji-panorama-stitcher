"""Panorama library: JSON index + files on disk (outputs / thumbs / previews)."""
from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image

from .config import DATA_DIR, OUTPUTS_DIR, PREVIEWS_DIR, THUMBS_DIR, LIBRARY_FILE
from .pano.metadata import read_gpano_from_xmp, read_xmp_attrs
from .pano.pipeline import make_thumbnail


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Library:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: list[dict] = []
        self._load()

    # -- persistence --------------------------------------------------------
    def _load(self) -> None:
        try:
            if LIBRARY_FILE.exists():
                data = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("items"), list):
                    self._items = data["items"]
                    return
                if isinstance(data, list):
                    self._items = data
        except Exception:
            self._items = []
        self._items = []

    def _save(self) -> None:
        LIBRARY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = LIBRARY_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 1, "items": self._items}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, LIBRARY_FILE)

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _abs(rel: str | None) -> Path | None:
        if not rel:
            return None
        return DATA_DIR / rel

    @staticmethod
    def _present(item: dict) -> dict:
        out = dict(item)
        out["file_url"] = "/media/" + item["file"] if item.get("file") else None
        out["thumb_url"] = "/media/" + item["thumb"] if item.get("thumb") else None
        out["preview_url"] = "/media/" + item["preview"] if item.get("preview") else None
        return out

    def _new_id(self) -> str:
        existing = {it["id"] for it in self._items}
        while True:
            i = uuid.uuid4().hex[:10]
            if i not in existing:
                return i

    # -- public API ---------------------------------------------------------
    def list(self) -> list[dict]:
        with self._lock:
            items = sorted(self._items, key=lambda x: x.get("created_at", ""), reverse=True)
            return [self._present(it) for it in items]

    def get(self, item_id: str) -> dict | None:
        with self._lock:
            for it in self._items:
                if it["id"] == item_id:
                    return self._present(it)
        return None

    def get_raw(self, item_id: str) -> dict | None:
        with self._lock:
            for it in self._items:
                if it["id"] == item_id:
                    return dict(it)
        return None

    def add_stitched(self, result: dict, meta: dict | None = None) -> dict:
        """Register a freshly stitched panorama (files already written)."""
        meta = meta or {}
        with self._lock:
            item_id = self._new_id()
            out_path = Path(result["output"])
            # normalise file locations into DATA_DIR-relative paths
            try:
                rel_file = str(out_path.resolve().relative_to(DATA_DIR.resolve())).replace("\\", "/")
            except ValueError:
                rel_file = f"outputs/{item_id}.jpg"
                shutil.copyfile(out_path, DATA_DIR / rel_file)
            thumb_path = THUMBS_DIR / f"{item_id}.jpg"
            preview_path = PREVIEWS_DIR / f"{item_id}.jpg"
            if not thumb_path.exists():
                make_thumbnail(str(out_path), str(thumb_path), 640, 86)
            if not preview_path.exists():
                make_thumbnail(str(out_path), str(preview_path), 2048, 88)
            created = _now()
            title = (meta.get("title") or "").strip()
            if not title:
                model = result.get("camera_model") or "DJI"
                hhmm = datetime.now().strftime("%m-%d %H:%M")
                title = f"{model} 720 全景 · {hhmm}"
            is_partial = result.get("kind") == "partial"
            item = {
                "id": item_id,
                "title": title,
                "kind": "stitched",
                "blend_mode": result.get("blend", ""),
                "created_at": created,
                "file": rel_file,
                "thumb": f"thumbs/{item_id}.jpg",
                "preview": f"previews/{item_id}.jpg",
                "width": result.get("width"),
                "height": result.get("height"),
                "full_w": result.get("full_w", result.get("width")),
                "full_h": result.get("full_h", result.get("height")),
                "left": result.get("left", 0),
                "top": result.get("top", 0),
                "initial_yaw": result.get("initial_yaw", 0.0),
                "pose_heading": result.get("pose_heading", 0.0),
                "is_partial": is_partial,
                "frames": result.get("frames"),
                "camera_model": result.get("camera_model", ""),
                "size_bytes": result.get("size_bytes", 0),
                "seconds": result.get("seconds"),
                "coverage_pct": result.get("coverage_pct"),
                "alignment": result.get("alignment"),
                "source_name": meta.get("source_name", ""),
                "notes": [],
            }
            if item["alignment"] and not item["alignment"].get("refined"):
                item["notes"].append("未启用/未完成特征精修，使用云台姿态直接拼接")
            if item["is_partial"]:
                item["notes"].append("局部全景：已按有效覆盖范围自动裁切（GPano 裁切区域）")
            self._items.append(item)
            self._save()
            return self._present(item)

    def import_image(self, src_path: str | Path, original_name: str | None = None,
                     title: str | None = None) -> dict:
        """Import an existing equirectangular panorama (e.g. DJI Fly export)."""
        src_path = Path(src_path)
        with Image.open(src_path) as im:
            width, height = im.size
            fmt = (im.format or "").upper()
        with self._lock:
            item_id = self._new_id()
            dest = OUTPUTS_DIR / f"import_{item_id}.jpg"
            if fmt == "JPEG" and src_path.resolve() != dest.resolve():
                shutil.copyfile(src_path, dest)
            else:
                with Image.open(src_path) as im:
                    im.convert("RGB").save(dest, "JPEG", quality=95, subsampling=0)
            thumb_rel = f"thumbs/{item_id}.jpg"
            preview_rel = f"previews/{item_id}.jpg"
            make_thumbnail(str(dest), str(THUMBS_DIR / f"{item_id}.jpg"), 640, 86)
            make_thumbnail(str(dest), str(PREVIEWS_DIR / f"{item_id}.jpg"), 2048, 88)

            xmp = read_xmp_attrs(str(dest))
            gpano = read_gpano_from_xmp(xmp)
            notes = []
            if gpano:
                full_w, full_h = gpano["full_w"], gpano["full_h"]
                left, top = gpano["left"], gpano["top"]
                heading = float(gpano.get("heading", 0.0) or 0.0)
                is_partial = (gpano["crop_w"] != full_w or gpano["crop_h"] != full_h
                              or left != 0 or top != 0)
            else:
                full_w, full_h, left, top, heading, is_partial = width, height, 0, 0, 0.0, False
                ratio = width / float(height) if height else 0
                if not (1.93 <= ratio <= 2.07):
                    notes.append(f"图片比例 {ratio:.3f} 不是标准 2:1，将按 360°×180° 等距柱状图显示")
            created = _now()
            name = original_name or src_path.name
            item = {
                "id": item_id,
                "title": (title or Path(name).stem or "导入的全景").strip()[:80],
                "kind": "imported",
                "created_at": created,
                "file": f"outputs/{dest.name}",
                "thumb": thumb_rel,
                "preview": preview_rel,
                "width": width, "height": height,
                "full_w": full_w, "full_h": full_h, "left": left, "top": top,
                "initial_yaw": heading if gpano else 0.0,
                "pose_heading": heading if gpano else 0.0,
                "is_partial": is_partial,
                "frames": 1, "camera_model": "", "size_bytes": dest.stat().st_size,
                "seconds": None, "coverage_pct": None, "alignment": None,
                "source_name": name, "notes": notes,
            }
            self._items.append(item)
            self._save()
            return self._present(item)

    def update_title(self, item_id: str, title: str) -> dict | None:
        with self._lock:
            for it in self._items:
                if it["id"] == item_id:
                    it["title"] = (title or "").strip()[:80] or it["title"]
                    self._save()
                    return self._present(it)
        return None

    def delete(self, item_id: str) -> bool:
        with self._lock:
            for idx, it in enumerate(self._items):
                if it["id"] != item_id:
                    continue
                self._items.pop(idx)
                for key in ("file", "thumb", "preview"):
                    p = self._abs(it.get(key))
                    if p and p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
                self._save()
                return True
        return False
