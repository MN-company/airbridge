#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="$ROOT_DIR/desktop/.venv"

# The interface needs Tk, which not every Python for macOS includes.
PYTHON=""
for candidate in python3.12 python3.13 python3.11 python3.10 python3; do
  if "$candidate" -c 'import sys, tkinter; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 13))' >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "Serve Python 3.10-3.13 con Tk. Su Mac, con Homebrew:"
  echo "  brew install python@3.12 python-tk@3.12"
  echo "Poi riavvia questo script."
  exit 1
fi

"$PYTHON" -m venv "$VENV_DIR"
source "$VENV_DIR/bin/activate"
pip install --upgrade pip
pip install -r "$ROOT_DIR/desktop/requirements.txt"

echo "Setup completato"
echo "Avvio: $ROOT_DIR/scripts/run_desktop.sh"
