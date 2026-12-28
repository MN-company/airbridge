#!/usr/bin/env bash
# Build the Rust protocol core for the Android app (arm64, arm, x86_64) and,
# with "host" as argument, only for this computer: the Kotlin tests load that.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/protocol/jni"

if [ "${1:-}" = host ]; then
  cargo build --release --locked
  exit
fi

SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/Android/Sdk}}"
[ -d "$SDK" ] || SDK="$HOME/Library/Android/sdk"
NDK="${ANDROID_NDK_LATEST_HOME:-${ANDROID_NDK_HOME:-$(ls -d "$SDK"/ndk/* 2>/dev/null | sort -V | tail -1)}}"
[ -d "$NDK" ] || { echo "Manca l'NDK di Android: sdkmanager \"ndk;27.2.12479018\"" >&2; exit 1; }
BIN="$(ls -d "$NDK"/toolchains/llvm/prebuilt/*/bin | head -1)"
OUT="$ROOT/android/GeminiBluetoothBridge/app/src/main/jniLibs"
API=26 # minSdk

build() { # rust target, clang prefix, Android folder
  rustup target add "$1" >/dev/null 2>&1
  local name="${1//-/_}"
  # 16 KB pages: needed by recent phones.
  env "CARGO_TARGET_$(echo "$name" | tr '[:lower:]' '[:upper:]')_LINKER=$BIN/$2$API-clang" \
    RUSTFLAGS="-C link-arg=-Wl,-z,max-page-size=16384" \
    cargo build --release --locked --target "$1"
  mkdir -p "$OUT/$3"
  cp "target/$1/release/libairbridge.so" "$OUT/$3/"
}

build aarch64-linux-android aarch64-linux-android arm64-v8a
build armv7-linux-androideabi armv7a-linux-androideabi armeabi-v7a
build x86_64-linux-android x86_64-linux-android x86_64
ls -l "$OUT"/*/
