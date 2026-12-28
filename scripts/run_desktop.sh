#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="$ROOT_DIR/desktop/.venv"

if [ ! -d "$VENV_DIR" ]; then
  "$ROOT_DIR/scripts/setup_desktop.sh"
fi

source "$VENV_DIR/bin/activate"
# After an update the list of components may have changed: install what is new.
STAMP="$VENV_DIR/.requirements"
if ! cmp -s "$ROOT_DIR/desktop/requirements.txt" "$STAMP"; then
  pip install -q -r "$ROOT_DIR/desktop/requirements.txt"
  cp "$ROOT_DIR/desktop/requirements.txt" "$STAMP"
fi
cd "$ROOT_DIR/desktop"
python app.py
