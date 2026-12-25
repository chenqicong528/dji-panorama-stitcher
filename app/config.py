"""Paths and constants shared by the server modules."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "AeroPano"
APP_TITLE = "AeroPano · 720 全景工坊"
VERSION = "1.0.0"

if getattr(sys, "frozen", False):
    _BASE = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    STATIC_DIR = _BASE / "app" / "static"
    _APP_DIR = Path(sys.executable).resolve().parent
    ROOT = _APP_DIR
    _DEFAULT_DATA_DIR = _APP_DIR / "data"
else:
    ROOT = Path(__file__).resolve().parent.parent
    STATIC_DIR = Path(__file__).resolve().parent / "static"
    _APP_DIR = ROOT
    _DEFAULT_DATA_DIR = ROOT / "data"

DATA_DIR = Path(os.environ.get("AEROPANO_DATA", str(_DEFAULT_DATA_DIR))).resolve()
UPLOADS_DIR = DATA_DIR / "uploads"
OUTPUTS_DIR = DATA_DIR / "outputs"
THUMBS_DIR = DATA_DIR / "thumbs"
PREVIEWS_DIR = DATA_DIR / "previews"
LIBRARY_FILE = DATA_DIR / "library.json"

HOST = os.environ.get("AEROPANO_HOST", "127.0.0.1")
PORT = int(os.environ.get("AEROPANO_PORT", "8765"))

MAX_UPLOAD_FILES = 400
MAX_UPLOAD_MB = 1500
AUTO_WIDTH = 6144
WIDTH_CHOICES = [4096, 6144, 8192, 12288, 16384]


def ensure_dirs() -> None:
    for d in (DATA_DIR, UPLOADS_DIR, OUTPUTS_DIR, THUMBS_DIR, PREVIEWS_DIR):
        d.mkdir(parents=True, exist_ok=True)
