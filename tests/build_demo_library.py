"""Rebuild the bundled demo library from synthetic test sets.

Requires the frame sets created by ``tests/make_synthetic.py``:
  tests/_data/sky33, tests/_data/room25_jitter, tests/_data/sky180
plus the CC0 equirect sample (downloaded from Poly Haven).

The data directory is wiped first.  Run only when you want to regenerate demos.
"""
from __future__ import annotations

import glob
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import (DATA_DIR, LIBRARY_FILE, OUTPUTS_DIR, PREVIEWS_DIR, THUMBS_DIR,  # noqa: E402
                        UPLOADS_DIR, ensure_dirs)
from app.library import Library  # noqa: E402
from app.pano.pipeline import StitchOptions, stitch  # noqa: E402

SKY_SOURCE = Path("C:/WorkBuddyShared/data/pano-samples/sky_polyhaven.jpg")


def main() -> int:
    ensure_dirs()
    for d in (OUTPUTS_DIR, THUMBS_DIR, PREVIEWS_DIR, UPLOADS_DIR):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)
    if LIBRARY_FILE.exists():
        LIBRARY_FILE.unlink()
    lib = Library()

    def run(folder: str, out_name: str, opts: StitchOptions, title: str) -> None:
        files = sorted(glob.glob(str(ROOT / "tests" / "_data" / folder / "PANO_*.JPG")))
        if not files:
            raise SystemExit(f"missing synthetic frames: tests/_data/{folder}")
        out = OUTPUTS_DIR / out_name
        res = stitch(files, str(out), opts)
        item = lib.add_stitched(res, {"title": title, "source_name": folder})
        print(f"added {item['id']} | {title} | {res['width']}x{res['height']} | {res['seconds']}s")

    run("sky33", "demo_sky33.jpg", StitchOptions(width=6144), "示例 · 天空球面全景（33 帧拼接）")
    run("room25_jitter", "demo_room25.jpg", StitchOptions(width=6144), "示例 · 室内球面全景（25 帧拼接）")
    run("sky180", "demo_partial180.jpg", StitchOptions(width=3000), "示例 · 局部 180° 全景（22 帧裁切）")
    if SKY_SOURCE.exists():
        item = lib.import_image(SKY_SOURCE, original_name=SKY_SOURCE.name, title="示例 · 晴空 720 全景（CC0）")
        print(f"imported {item['id']} | {item['title']} | {item['width']}x{item['height']}")
    else:
        print("skip sky sample (not found):", SKY_SOURCE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
