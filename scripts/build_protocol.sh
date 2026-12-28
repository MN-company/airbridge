#!/usr/bin/env bash
# Build the Rust protocol core to WebAssembly and copy it where the desktop
# app and the iPhone bridge page load it from.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/protocol"
rustup target add wasm32-unknown-unknown >/dev/null
cargo build --release --target wasm32-unknown-unknown
WASM="target/wasm32-unknown-unknown/release/airbridge_protocol.wasm"
cp "$WASM" "$ROOT/desktop/airbridge_protocol.wasm"
cp "$WASM" "$ROOT/docs/bridge/airbridge_protocol.wasm"
echo "Protocol core: $(wc -c < "$WASM") bytes -> desktop/ and docs/bridge/"
