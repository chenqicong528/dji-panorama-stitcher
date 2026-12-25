from pathlib import Path
import importlib.util
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).resolve().parent
static_dir = root / "app" / "static"

hidden = []
for pkg in ("uvicorn", "fastapi", "multipart", "python_multipart", "PIL", "anyio"):
    if importlib.util.find_spec(pkg) is not None:
        hidden.extend(collect_submodules(pkg))
hidden += [
    "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto", "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto", "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan.on", "multipart", "python_multipart",
]
hidden = sorted(set(hidden))

excludes = [
    "cupy", "torch", "torchvision", "tensorflow", "matplotlib",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "wx", "tkinter",
    "IPython", "jupyter", "jupyter_client", "pytest", "kivy", "pygame",
    "win32com", "win32api", "win32con", "mypy",
]

a = Analysis(
    [str(root / "packaging" / "entry_point.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(static_dir), "app/static")],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AeroPano",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="AeroPano",
)
