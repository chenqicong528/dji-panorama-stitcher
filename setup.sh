#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
PY_BOOT="python3"
if ! command -v "$PY_BOOT" >/dev/null 2>&1; then
  PY_BOOT="python"
fi
if [ ! -x ".venv/bin/python" ]; then
  echo "Creating virtual environment .venv ..."
  "$PY_BOOT" -m venv .venv
fi
PY=".venv/bin/python"
"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r requirements.txt
if [ "${1:-}" = "--gpu-linux" ]; then
  shift
  "$PY" -m pip install cupy-cuda12x
fi
chmod +x start.sh start.command 2>/dev/null || true
exec "$PY" run.py "$@"
