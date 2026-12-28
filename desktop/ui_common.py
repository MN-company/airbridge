"""Colours, fonts and labels shared by the windows."""
from __future__ import annotations

import platform

IS_MACOS = platform.system() == "Darwin"
IS_WINDOWS = platform.system() == "Windows"
UI_FONT = "Avenir" if IS_MACOS else "Segoe UI" if IS_WINDOWS else "DejaVu Sans"
UI_MONO = "Menlo" if IS_MACOS else "Consolas" if IS_WINDOWS else "DejaVu Sans Mono"
MOD = "Cmd" if IS_MACOS else "Ctrl"

UI_BG = "#161617"
UI_PANEL = "#1f1f21"
UI_LINE = "#2f2f32"
UI_TEXT = "#ececee"
UI_MUTED = "#9a9aa0"
UI_ACCENT = "#2f6fd0"
UI_ACCENT_HOVER = "#3b7de0"
UI_OK = "#61d394"
UI_WARN = "#ffcc66"
UI_ERR = "#ff6b7a"

PHONE_MODEL = "Scelto sul telefono"
