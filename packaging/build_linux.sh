#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
cd "$ROOT_DIR"

PY_BIN="${PY_BIN:-./venv/bin/python3}"
if [[ ! -x "$PY_BIN" ]]; then
    PY_BIN="python3"
fi

echo "Installing build dependencies..."
"$PY_BIN" -m pip install --quiet -r requirements.txt pyinstaller

echo "Building standalone Linux bundle..."
"$PY_BIN" -m PyInstaller packaging/pokodler.spec --clean --noconfirm

echo "Build complete: dist/PokoDler/PokoDler"
