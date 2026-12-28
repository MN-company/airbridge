#!/usr/bin/env bash
# AirBridge: scarica l'ultima versione, la installa come app e la apre.
# Lo stesso comando serve anche per aggiornare.
#   curl -fsSL https://mn-company.github.io/bluetooth-gemini-chat/install.sh | bash
# Per provarlo con un pacchetto già scaricato: AIRBRIDGE_PACKAGE=file. Senza aprire: AIRBRIDGE_NO_OPEN=1.
set -euo pipefail

REPO="MN-company/bluetooth-gemini-chat"
BUNDLE_ID="com.mncompany.airbridge"

say() { printf '%s\n' "$*"; }
stop() { say "Installazione non riuscita: $*" >&2; exit 1; }

download() { # file
  if [ -n "${AIRBRIDGE_PACKAGE:-}" ]; then
    cp "$AIRBRIDGE_PACKAGE" "$WORK/$1"
  else
    say "Scarico AirBridge…"
    curl -fL --progress-bar -o "$WORK/$1" "https://github.com/$REPO/releases/latest/download/$1" \
      || stop "non trovo $1 tra le versioni pubblicate, oppure manca la rete."
  fi
}

install_mac() {
  local arch=x86_64 apps=/Applications target updating=""
  # Il processore vero, anche se il terminale gira in Rosetta.
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ] && arch=arm64
  [ -w "$apps" ] || { apps="$HOME/Applications"; mkdir -p "$apps"; }
  target="$apps/AirBridge.app"
  download "AirBridge-macos-$arch.dmg"
  hdiutil attach -quiet -nobrowse -readonly -mountpoint "$WORK/dmg" "$WORK/AirBridge-macos-$arch.dmg" || stop "il file scaricato non si apre."
  MOUNTED="$WORK/dmg"
  # Prima la copia completa, poi lo scambio: se si interrompe resta la versione di prima.
  rm -rf "$target.new"
  ditto "$WORK/dmg/AirBridge.app" "$target.new"
  codesign --verify --deep "$target.new" || stop "l'app scaricata è danneggiata."
  pkill -f "/AirBridge.app/Contents/MacOS/AirBridge" 2>/dev/null && sleep 1 || true
  if [ -e "$target" ]; then updating=1; mv "$target" "$WORK/old.app"; fi
  mv "$target.new" "$target"
  if [ -n "$updating" ]; then
    # Per macOS una versione non firmata è un'altra app: il vecchio permesso
    # resterebbe segnato ma senza effetto. Così lo chiede di nuovo.
    tccutil reset ScreenCapture "$BUNDLE_ID" >/dev/null 2>&1 || true
  fi
  say "Installato in $target"
  [ -n "${AIRBRIDGE_NO_OPEN:-}" ] || open "$target"
  say "La trovi in Applicazioni, nel Launchpad e con Spotlight: cerca AirBridge."
  say "Al primo avvio macOS chiede il Bluetooth e, per le schermate, la Registrazione schermo."
}

install_linux() {
  [ "$(uname -m)" = x86_64 ] || stop "su Linux l'app c'è solo per x86_64. Usa lo script nel repository."
  local base="${XDG_DATA_HOME:-$HOME/.local/share}" target
  target="$base/airbridge"
  download AirBridge-linux.tar.gz
  tar -xzf "$WORK/AirBridge-linux.tar.gz" -C "$WORK"
  [ -x "$WORK/AirBridge/AirBridge" ] || stop "il file scaricato non è completo."
  mkdir -p "$base/applications" "$HOME/.local/bin"
  pkill -f "$target/AirBridge" 2>/dev/null && sleep 1 || true
  rm -rf "$target.new"
  cp -R "$WORK/AirBridge" "$target.new"
  if [ -e "$target" ]; then mv "$target" "$WORK/old"; fi
  mv "$target.new" "$target"
  ln -sf "$target/AirBridge" "$HOME/.local/bin/airbridge"
  printf '[Desktop Entry]\nType=Application\nName=AirBridge\nExec="%s"\nTerminal=false\nCategories=Utility;\n' \
    "$target/AirBridge" > "$base/applications/airbridge.desktop"
  say "Installato. Cerca AirBridge tra le applicazioni."
  [ -n "${AIRBRIDGE_NO_OPEN:-}" ] || (setsid "$target/AirBridge" >/dev/null 2>&1 &)
}

cleanup() {
  [ -z "${MOUNTED:-}" ] || hdiutil detach -quiet "$MOUNTED" || true
  rm -rf "$WORK"
}

main() {
  WORK="$(mktemp -d)"
  trap cleanup EXIT
  case "$(uname -s)" in
    Darwin) install_mac ;;
    Linux) install_linux ;;
    *) stop "per Windows usa install.ps1." ;;
  esac
}

main # in fondo: un download interrotto a metà non esegue nulla
