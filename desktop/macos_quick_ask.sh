#!/bin/zsh
# Hand a quick request to the running AirBridge app.
#   macos_quick_ask.sh [text]              ask in the chat (also from stdin or the clipboard)
#   macos_quick_ask.sh --shot-ask [prompt] | --clip-ask [prompt] | --toggle | --hide-overlay
# Uses only tools that every Mac has: Python may not be installed.
set -euo pipefail

INBOX="$HOME/.airbridge/quick_inbox.jsonl"
mkdir -p "$HOME/.airbridge"

put() { # type, field, text
  printf '{"type":"%s","%s_b64":"%s"}\n' "$1" "$2" "$(printf '%s' "$3" | /usr/bin/base64 | tr -d '\n')" >> "$INBOX"
}

case "${1:-}" in
  --shot-ask|--overlay) shift; put quick_overlay prompt "$*" ;;
  --clip-ask|--clipboard-overlay) shift; put quick_clipboard prompt "$*" ;;
  --toggle) put toggle_visibility text "" ;;
  --hide-overlay) put hide_overlay text "" ;;
  *)
    if [ "$#" -gt 0 ]; then TEXT="$*"; elif [ ! -t 0 ]; then TEXT="$(cat)"; else TEXT="$(pbpaste)"; fi
    TEXT="${TEXT//$'\r'/}"
    if [ -n "${TEXT//[[:space:]]/}" ]; then put quick_send text "$TEXT"; fi
    ;;
esac
