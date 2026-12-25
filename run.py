"""Launch the AeroPano local web app and open it in the default browser.

Usage:
  python run.py [--port 8765] [--host 127.0.0.1] [--no-browser] [--data DIR]
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _free_port(host: str, start: int, tries: int = 30) -> int:
    # On Windows SO_REUSEADDR lets a second process bind an already-listening port,
    # so probe with SO_EXCLUSIVEADDRUSE instead to detect real port conflicts.
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return start


def main() -> None:
    ap = argparse.ArgumentParser(description="AeroPano 720 全景工坊")
    ap.add_argument("--port", type=int, default=int(os.environ.get("AEROPANO_PORT", "8765")))
    ap.add_argument("--host", default=os.environ.get("AEROPANO_HOST", "127.0.0.1"))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--data", default=None, help="data directory (default: ./data)")
    args = ap.parse_args()

    if args.data:
        os.environ["AEROPANO_DATA"] = os.path.abspath(args.data)
        os.environ["AEROPANO_PORT"] = str(args.port)
    port = _free_port(args.host, args.port) if args.port else _free_port(args.host, 8765)
    os.environ["AEROPANO_PORT"] = str(port)
    os.environ["AEROPANO_HOST"] = args.host

    import uvicorn
    from app import server

    url = f"http://{args.host}:{port}/"
    print("=" * 62)
    print("  AeroPano · 720 全景工坊")
    print(f"  本地服务已启动：{url}")
    print("  按 Ctrl+C 停止服务")
    print("=" * 62)

    if not args.no_browser:
        def _open():
            time.sleep(1.0)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run(server.app, host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
