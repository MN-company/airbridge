#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="AirBridge"
BUNDLE_ID="com.mncompany.airbridge"
OS_NAME="$(uname -s)"
PYTHON="${PYTHON:-python3}"
APP_VERSION="$(
"$PYTHON" - <<'PY'
import pathlib
import re
text = pathlib.Path("desktop/app.py").read_text(encoding="utf-8")
match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
print(match.group(1) if match else "0.1.0")
PY
)"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "python3 non trovato"
  exit 1
fi

"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -r "$ROOT_DIR/desktop/requirements.txt" pyinstaller

cd "$ROOT_DIR"
rm -rf build "$ROOT_DIR/dist/$APP_NAME" "$ROOT_DIR/dist/$APP_NAME.app"

PYI_ARGS=(
  --noconfirm
  --clean
  --windowed
  --name "$APP_NAME"
  --paths desktop
  --collect-submodules bleak
  --collect-submodules pystray
  --collect-all wasmtime
  --collect-data customtkinter
  --add-data "desktop/airbridge_protocol.wasm:."
)
if [ "$OS_NAME" = "Darwin" ]; then
  PYI_ARGS+=(
    --osx-bundle-identifier "$BUNDLE_ID" --add-data "desktop/macos_quick_ask.sh:."
    --hidden-import Vision --collect-submodules bless --collect-data tkinterdnd2
  )
elif [[ "$OS_NAME" == MINGW* || "$OS_NAME" == MSYS* ]]; then
  PYI_ARGS+=(--collect-all winrt --collect-data tkinterdnd2)
elif [ "$OS_NAME" = "Linux" ]; then
  PYI_ARGS+=(--collect-submodules bless --collect-submodules Xlib
    --hidden-import pynput.keyboard._xorg --hidden-import pynput.mouse._xorg)  # chosen at run time
  # PyInstaller skips this library: its name does not start with "lib".
  WASMTIME_LIB="$("$PYTHON" -c 'import pathlib, wasmtime; print(next(pathlib.Path(wasmtime.__file__).parent.glob("linux-*/*.so")))')"
  PYI_ARGS+=(--add-binary "$WASMTIME_LIB:wasmtime/$(basename "$(dirname "$WASMTIME_LIB")")")
fi
PYI_ARGS+=(desktop/app.py)
"$PYTHON" -m PyInstaller "${PYI_ARGS[@]}"

if [ "$OS_NAME" = "Darwin" ] && [ -d "$ROOT_DIR/dist/$APP_NAME.app" ]; then
  echo "Build macOS pronta: $ROOT_DIR/dist/$APP_NAME.app"
  INFO_PLIST="$ROOT_DIR/dist/$APP_NAME.app/Contents/Info.plist"
  if [ -f "$INFO_PLIST" ]; then
    /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $APP_VERSION" "$INFO_PLIST" >/dev/null 2>&1 \
      || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $APP_VERSION" "$INFO_PLIST"
    /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $APP_VERSION" "$INFO_PLIST" >/dev/null 2>&1 \
      || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $APP_VERSION" "$INFO_PLIST"
    /usr/libexec/PlistBuddy -c "Add :NSBluetoothAlwaysUsageDescription string 'AirBridge uses Bluetooth to talk to your phone, which runs the AI requests.'" "$INFO_PLIST" >/dev/null 2>&1 || true
  fi
  # Info.plist changed after PyInstaller signed: sign again (ad hoc, no paid
  # account), or macOS sees a damaged app and forgets the permissions.
  codesign --force --deep --sign - "$ROOT_DIR/dist/$APP_NAME.app"
  codesign --verify --deep --strict "$ROOT_DIR/dist/$APP_NAME.app"
  DMG="$ROOT_DIR/dist/$APP_NAME-macos-$(uname -m).dmg"
  mkdir -p "$ROOT_DIR/dist/dmg-root"
  rm -rf "$ROOT_DIR/dist/dmg-root/$APP_NAME.app" "$ROOT_DIR/dist/dmg-root/Applications"
  cp -R "$ROOT_DIR/dist/$APP_NAME.app" "$ROOT_DIR/dist/dmg-root/"
  ln -s /Applications "$ROOT_DIR/dist/dmg-root/Applications"
  hdiutil create \
    -volname "$APP_NAME" \
    -srcfolder "$ROOT_DIR/dist/dmg-root" \
    -ov \
    -format UDZO \
    "$DMG"
  echo "DMG pronta: $DMG"
elif [ "$OS_NAME" = "Linux" ] && [ -d "$ROOT_DIR/dist/$APP_NAME" ]; then
  echo "Build Linux pronta: $ROOT_DIR/dist/$APP_NAME"
  tar -C "$ROOT_DIR/dist" -czf "$ROOT_DIR/dist/$APP_NAME-linux.tar.gz" "$APP_NAME"
  echo "Tarball pronta: $ROOT_DIR/dist/$APP_NAME-linux.tar.gz"
elif command -v powershell >/dev/null 2>&1 && [ -d "$ROOT_DIR/dist/$APP_NAME" ]; then
  powershell -Command "Compress-Archive -Force -Path 'dist/$APP_NAME/*' -DestinationPath 'dist/$APP_NAME-windows.zip'"
  echo "Zip pronta: $ROOT_DIR/dist/$APP_NAME-windows.zip"
elif [ -d "$ROOT_DIR/dist/$APP_NAME" ]; then
  echo "Build desktop pronta: $ROOT_DIR/dist/$APP_NAME"
else
  echo "Build completata, ma output non trovato in dist/"
  exit 1
fi
