#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="$ROOT_DIR/desktop/.venv"

if [ ! -d "$VENV_DIR" ]; then
  "$ROOT_DIR/scripts/setup_desktop.sh"
fi

source "$VENV_DIR/bin/activate"
# Environments created before 2.0 miss the new components: install them once.
if ! python -c "import bless, wasmtime, qrcode" >/dev/null 2>&1; then
  pip install -r "$ROOT_DIR/desktop/requirements.txt"
fi
cd "$ROOT_DIR/desktop"
python app.py
