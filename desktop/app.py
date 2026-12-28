from __future__ import annotations

import base64
import json
import os
import platform
import queue
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import customtkinter as ctk
import webbrowser
from pathlib import Path
from tkinter import filedialog, simpledialog
from typing import Any
from urllib import request as urlrequest
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
except Exception:
    TkinterDnD = None
    DND_FILES = None


if TkinterDnD is not None:
    class CTkinterDnD(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._dnd_ready = False
            try:
                self.TkdndVersion = TkinterDnD._require(self)
                self._dnd_ready = True
            except Exception:
                self._dnd_ready = False
else:
    class CTkinterDnD(ctk.CTk):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._dnd_ready = False


import system_start
from global_hotkeys import GlobalHotkeys, normalize
from main_window import MainWindow
from quick_flow import CLIPBOARD, DEFAULT_HOTKEYS, QUICK_PROMPT, SHOT, TOGGLE, QuickFlow
from quick_reply import frontmost_app, restore_app
from runtime_dir import adopt_old_data, ensure_runtime_dir
from settings_dialog import SettingsDialog
from settings_store import SettingsStore
from ui_common import PHONE_MODEL, UI_BG, UI_FONT, UI_LINE, UI_MONO, UI_MUTED, UI_OK, UI_PANEL, UI_WARN
from ble_client import BleChatClient
from chat_sessions import ChatSessionsStore
from context_store import ContextStore
from pdf_context import PdfContextEngine

try:
    from PIL import ImageGrab, Image as PILImage, ImageDraw
except Exception:
    ImageGrab = None
    PILImage = None
    ImageDraw = None

try:
    import pystray
except Exception:
    pystray = None

try:
    import objc
except Exception:
    objc = None

try:
    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSApplicationActivationPolicyRegular,
        NSImage,
        NSMenu,
        NSMenuItem,
        NSStatusBar,
        NSVariableStatusItemLength,
    )
except Exception:
    NSApplication = None
    NSApplicationActivationPolicyAccessory = None
    NSApplicationActivationPolicyRegular = None
    NSImage = None
    NSMenu = None
    NSMenuItem = None
    NSStatusBar = None
    NSVariableStatusItemLength = None

try:
    from Foundation import NSObject
except Exception:
    NSObject = None

try:
    from Quartz import CGPreflightScreenCaptureAccess, CGRequestScreenCaptureAccess
except Exception:
    CGPreflightScreenCaptureAccess = None
    CGRequestScreenCaptureAccess = None

try:
    from CoreBluetooth import CBCentralManager
except Exception:
    CBCentralManager = None

try:
    import certifi
except Exception:
    certifi = None

# The Android app 0.2.x only talks to Google and does not send its model list.
ANDROID_MODELS = [
    "gemini-2.5-pro",
    "gemini-2.5-flash",
    "gemini-2.5-pro-preview-03-25",
    "gemini-2.5-flash-preview-04-17",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-2.0-pro-exp",
]

ROLE_LABELS = {
    "System": "Sistema",
    "You": "Tu",
    "Assistant": "Assistente",
    "Phone": "Telefono",
    "Error": "Errore",
    "Phone error": "Errore dal telefono",
}

APP_VERSION = "3.1.0"
GITHUB_REPO = "MN-company/bluetooth-gemini-chat"
SITE_URL = "https://mn-company.github.io/bluetooth-gemini-chat/"
BRIDGE_PAGE_URL = f"{SITE_URL}bridge/"


if objc is not None and NSObject is not None:
    class _MacMenuActionTarget(NSObject):
        def initWithCallback_(self, callback: Any) -> Any:
            self = objc.super(_MacMenuActionTarget, self).init()
            if self is None:
                return None
            self._callback = callback
            return self

        def onAction_(self, _sender: Any) -> None:
            try:
                cb = getattr(self, "_callback", None)
                if cb is not None:
                    cb()
            except Exception:
                pass
else:
    _MacMenuActionTarget = None


class DesktopChatApp(MainWindow, QuickFlow, SettingsDialog):
    def __init__(self) -> None:
        self.root = CTkinterDnD()
        self.root.title("AirBridge")
        self.root.geometry("560x720")
        self.root.minsize(380, 420)
        self._dnd_enabled = False
        self._dnd_issue_note = ""
        if getattr(self.root, "_dnd_ready", False) and DND_FILES is not None:
            try:
                self.root.drop_target_register(DND_FILES)
                self.root.dnd_bind("<<Drop>>", self._on_file_drop)
                self._dnd_enabled = True
            except Exception as exc:
                self._dnd_issue_note = str(exc)
        else:
            self._dnd_issue_note = "tkinterdnd2/tkdnd not available"

        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.client = BleChatClient(self.events.put)

        self.devices: list[dict[str, str]] = []
        self.connected = False
        self.selected_image_path: str | None = None
        self.selected_pdf_paths: list[str] = []
        self.pdf_context_engine = PdfContextEngine()

        self._runtime_bridge_dir = ensure_runtime_dir()
        adopt_old_data(self._runtime_bridge_dir, Path(__file__).parent)
        sessions_path = str(self._runtime_bridge_dir / "chat_sessions.json")
        self.sessions_store = ChatSessionsStore(sessions_path)
        self.active_session_id = self.sessions_store.active_session_id

        self._pending_request_session: dict[str, str] = {}
        self._pending_request_order: list[str] = []
        self._streaming_preview_by_session: dict[str, str] = {}
        self._streaming_thought_by_session: dict[str, str] = {}
        self._session_ids_in_view: list[str] = []
        self._last_link_state = "unknown"
        self._quick_inbox_path = self._runtime_bridge_dir / "quick_inbox.jsonl"
        self._quick_inbox_offset = 0
        self._md_link_seq = 0
        self._md_link_urls: dict[str, str] = {}
        self._is_macos = platform.system().lower() == "darwin"
        self._is_windows = platform.system().lower().startswith("windows")
        self._toggle_flag_path = self._runtime_bridge_dir / "toggle.flag"
        self._toggle_flag_mtime = 0.0
        self._clipboard_flag_path = self._runtime_bridge_dir / "clipboard.flag"
        self._clipboard_flag_mtime = 0.0

        self._settings_path = self._runtime_bridge_dir / "settings.json"
        self._settings_store = SettingsStore(self._settings_path)
        _saved = self._load_settings()
        self._device_id = str(_saved.get("device_id", ""))
        self._connection_mode = str(_saved.get("connection_mode", "auto"))
        self._known_addresses: list[str] = [str(a) for a in _saved.get("known_addresses", []) if a]
        self._paired_bridges: dict[str, dict[str, str]] = {
            str(k): dict(v) for k, v in _saved.get("paired_bridges", {}).items() if isinstance(v, dict)
        }
        self._bridge_kind = ""
        self._bridge_caps: tuple[str, ...] = ()
        self._hosted_link_listening = False
        self._pairing_dialog: ctk.CTkToplevel | None = None
        self.system_instructions_var = tk.StringVar(value=_saved.get("system_instructions", ""))
        self.pinned_pdf_paths: list[str] = list(_saved.get("pinned_pdf_paths", []))
        self._last_connected_address = str(_saved.get("last_connected_address", "")).strip() or None
        self._auto_connect_on_start = bool(_saved.get("auto_connect_on_start", True))
        self._auto_retry_known_device = bool(_saved.get("auto_retry_known_device", True))
        self._auto_check_updates = bool(_saved.get("auto_check_updates", True))
        self._close_to_background_on_close = bool(_saved.get("close_to_background_on_close", True))
        self._menu_bar_mode_enabled = bool(_saved.get("menu_bar_mode_enabled", self._is_macos or self._is_windows))
        self._hide_dock_icon_enabled = bool(_saved.get("hide_dock_icon_enabled", self._is_macos))
        # Which models exist depends on the phone: the list arrives once it is linked.
        self._default_model = str(_saved.get("default_model", "")).strip()
        if self._default_model in ("", "phone-default"):
            self._default_model = PHONE_MODEL
        self._model_options = [PHONE_MODEL]
        if self._default_model != PHONE_MODEL:
            self._model_options.append(self._default_model)
        self._bridge_provider = ""
        self.web_search_enabled = tk.BooleanVar(value=bool(_saved.get("web_search_enabled", False)))
        self.thinking_enabled = tk.BooleanVar(value=bool(_saved.get("thinking_enabled", False)))
        self._thinking_level = str(_saved.get("thinking_level", "auto"))
        self.show_thoughts_var = tk.BooleanVar(value=bool(_saved.get("show_thoughts", True)))
        self._macos_screenshot_mode = str(_saved.get("macos_screenshot_mode", "selection"))
        self._start_hidden = bool(_saved.get("start_hidden", False))
        self._phone_default_model = ""
        self._activity: list[str] = []
        self.version = APP_VERSION
        self.bridge_page_url = BRIDGE_PAGE_URL
        self.hotkeys = GlobalHotkeys(lambda name: self.events.put({"type": name}))
        self._init_quick_settings(_saved)
        self._tray_icon: Any | None = None
        self._tray_thread: threading.Thread | None = None
        self._mac_status_item: Any | None = None
        self._mac_status_menu: Any | None = None
        self._mac_status_targets: list[Any] = []
        self._settings_dialog: ctk.CTkToplevel | None = None
        self._permissions_dialog: ctk.CTkToplevel | None = None
        self._bluetooth_probe_manager: Any | None = None
        self._macos_policy_applied = False
        if self._is_macos:
            self._menu_bar_available = (
                NSStatusBar is not None
                and NSMenu is not None
                and NSMenuItem is not None
                and NSApplication is not None
                and _MacMenuActionTarget is not None
            )
        else:
            self._menu_bar_available = pystray is not None and PILImage is not None

        self._context_store = ContextStore(self._runtime_bridge_dir)
        self._active_container_id: str | None = None
        self._selected_container_idx: int | None = None
        self._container_transfer_request_id: str | None = None
        self._container_transfer_container_id_by_request: dict[str, str] = {}
        self._remote_containers: list[dict[str, Any]] = []
        self._transfer_dialog: ctk.CTkToplevel | None = None
        self._transfer_progress_var: tk.DoubleVar | None = None
        self._transfer_label_var: tk.StringVar | None = None
        self._transfer_started_time: float = 0.0

        self._configure_theme()
        self._build_ui()
        if not self._dnd_enabled:
            if platform.system().lower() == "linux":
                self._append_log("System", "Trascinamento non disponibile su Linux: usa i pulsanti PDF e Appunti.")
            elif self._dnd_issue_note:
                self._append_log("System", f"Trascinamento non disponibile: {self._dnd_issue_note}")
        self._start_bridge_client()
        self._show_idle_status()
        self._start_menu_bar_icon_if_needed()
        self._apply_macos_activation_policy()
        self._refresh_sessions_list(self.active_session_id)
        self._render_active_chat()
        self._refresh_context_preview()
        self._install_quick_action()
        self._apply_hotkeys()
        if self._start_hidden and (self._paired_bridges or self._known_addresses):
            self.root.after(300, self._hide_to_background)
        self._poll_scheduled = False
        self.root.protocol("WM_DELETE_WINDOW", self.on_window_close)
        if self._is_macos:  # opening the app again while it runs in the background
            self.root.createcommand("::tk::mac::ReopenApplication", self._show_main_window)
        self.root.after(100, self._poll_events)
        self.root.after(1200, self._maybe_auto_connect_on_start)
        self.root.after(1500, self._maybe_show_permissions_onboarding)
        if self._auto_check_updates:
            self.root.after(2200, lambda: self.on_check_updates(background=True))

    def _configure_theme(self) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")


    def _on_devices_list_activate(self, _event: tk.Event[Any] | None = None) -> str:
        self.on_connect()
        return "break"

    def _init_quick_settings(self, saved: dict[str, Any]) -> None:
        self._init_quick_flow()
        self.quick.configure(
            str(saved.get("quick_corner", "bottom_left")), str(saved.get("quick_size", "medium")),
            bool(saved.get("quick_boxed", False)), self._parse_int_setting(saved.get("quick_seconds"), 20, 0, 600),
        )
        self._quick_send = "image" if saved.get("quick_send") == "image" else "auto"
        self._quick_prompt = str(saved.get("quick_prompt") or "").strip() or QUICK_PROMPT
        self._quick_session_id = str(saved.get("quick_session_id") or "")
        self._hotkey_names = {
            SHOT: normalize(saved.get("hotkey_shot_ask"), DEFAULT_HOTKEYS[SHOT]),
            CLIPBOARD: normalize(saved.get("hotkey_clipboard"), DEFAULT_HOTKEYS[CLIPBOARD]),
            TOGGLE: normalize(saved.get("hotkey_toggle_overlay"), DEFAULT_HOTKEYS[TOGGLE]),
        }

    def _apply_hotkeys(self) -> None:
        refused = self.hotkeys.set_base(self._hotkey_names)
        if refused:
            self._append_log("System", f"Scorciatoie già usate da un altro programma: {', '.join(refused)}. Cambiale nelle Impostazioni.")

    def _tray_items(self) -> list[tuple[str, Any]]:
        """(label, event | submenu | None). None is a plain line of text; an empty label a separator."""
        models = [(label, {"type": "tray_model", "model": model}) for label, model in self._tray_model_entries()]
        web, thinking = self.web_search_enabled.get(), self.thinking_enabled.get()
        state = "Collegato" if self.connected else "In attesa del telefono"
        return [
            (state, None),
            ("", None),
            (f"Chiedi dello schermo   {self._hotkey_names[SHOT]}", {"type": SHOT}),
            (f"Chiedi degli appunti   {self._hotkey_names[CLIPBOARD]}", {"type": CLIPBOARD}),
            (f"Mostra / nascondi risposta   {self._hotkey_names[TOGGLE]}", {"type": TOGGLE}),
            ("", None),
            ("Modello", models),
            (("✓ " if web else "") + "Ricerca web", {"type": "tray_set_web_search", "enabled": not web}),
            (("✓ " if thinking else "") + "Ragionamento", {"type": "tray_set_thinking", "enabled": not thinking}),
            ("", None),
            ("Apri / nascondi finestra", {"type": "toggle_visibility"}),
            ("Impostazioni…", {"type": "tray_open_settings"}),
            ("Esci", {"type": "tray_quit"}),
        ]

    def _start_menu_bar_icon_if_needed(self) -> None:
        if not self._menu_bar_mode_enabled or not self._menu_bar_available:
            return
        if self._is_macos:
            self._start_macos_menu_bar_item()
            return
        image = self._create_menu_bar_icon_image()
        if self._tray_icon is not None or image is None:
            return

        def clicked(event: dict[str, Any]) -> Any:
            return lambda _icon, _item: self.events.put(event)  # pystray counts the arguments: no defaults

        def build(items: list[tuple[str, Any]]) -> Any:
            out = []
            for label, action in items:
                if not label:
                    out.append(pystray.Menu.SEPARATOR)
                elif isinstance(action, list):
                    out.append(pystray.MenuItem(label, build(action)))
                elif action is None:
                    out.append(pystray.MenuItem(label, None, enabled=False))
                else:
                    out.append(pystray.MenuItem(label, clicked(action)))
            return pystray.Menu(*out)

        icon = self._tray_icon = pystray.Icon("airbridge", image, "AirBridge", build(self._tray_items()))

        def run_icon() -> None:
            try:
                icon.run()
            except Exception:
                pass

        self._tray_thread = threading.Thread(target=run_icon, daemon=True)
        self._tray_thread.start()

    def _start_macos_menu_bar_item(self) -> None:
        if self._mac_status_item is None:
            self._mac_status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
            button = self._mac_status_item.button()
            image = None
            try:
                image = NSImage.imageWithSystemSymbolName_accessibilityDescription_("circle.dotted", "AirBridge")
            except Exception:
                pass
            if image is not None:
                button.setImage_(image)
            else:
                button.setTitle_("A")
        targets: list[Any] = []

        def build(items: list[tuple[str, Any]]) -> Any:
            menu = NSMenu.alloc().init()
            for label, action in items:
                if not label:
                    menu.addItem_(NSMenuItem.separatorItem())
                    continue
                runs = isinstance(action, dict)
                item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label, "onAction:" if runs else None, "")
                if runs:
                    target = _MacMenuActionTarget.alloc().initWithCallback_(lambda event=action: self.events.put(event))
                    item.setTarget_(target)
                    targets.append(target)
                elif isinstance(action, list):
                    item.setSubmenu_(build(action))
                else:
                    item.setEnabled_(False)
                menu.addItem_(item)
            return menu

        self._mac_status_menu = build(self._tray_items())
        self._mac_status_item.setMenu_(self._mac_status_menu)
        self._mac_status_targets = targets

    def _refresh_menu_bar_icon_menu(self) -> None:
        if not self._menu_bar_mode_enabled:
            return
        try:
            if not self._is_macos:  # macOS swaps the menu in place, without flicker
                self._stop_menu_bar_icon()
            self._start_menu_bar_icon_if_needed()
        except Exception:
            pass

    def _set_model_options(self, models: list[str]) -> None:
        """Offer the models of the linked phone; a choice it does not have waits for its phone."""
        self._model_options = [PHONE_MODEL, *dict.fromkeys(m for m in models if m and m != PHONE_MODEL)]
        self.model_var.set(self._default_model if self._default_model in self._model_options else PHONE_MODEL)
        self._refresh_menu_bar_icon_menu()

    def _set_active_model(self, model: str) -> None:
        chosen = model if model in self._model_options else PHONE_MODEL
        self.model_var.set(chosen)
        self._default_model = chosen
        self._update_settings({"default_model": chosen})
        self._refresh_menu_bar_icon_menu()

    def _show_main_window(self) -> None:
        if self.root.state() in ("withdrawn", "iconic"):
            self.root.deiconify()
        self.root.lift()
        if self._is_macos and NSApplication is not None:
            try:
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass
        self.prompt_entry.focus_set()

    def _toggle_app_visibility(self) -> None:
        if self.root.state() in ("withdrawn", "iconic"):
            self._show_main_window()
        else:
            self._hide_to_background()

    def _hide_to_background(self) -> None:
        # Without a menu bar icon a hidden window could not be reopened.
        if self._menu_bar_mode_enabled and self._menu_bar_available:
            self.root.withdraw()
            if self._is_macos and NSApplication is not None:
                NSApplication.sharedApplication().hide_(None)  # the keyboard goes back to the previous program
        else:
            self.root.iconify()

    def _show_idle_status(self) -> None:
        """What to say when no phone is linked, according to the connection mode."""
        self.bridge_var.set("")
        self.link_var.set("")
        waiting = self._hosted_link_listening and self._connection_mode != "android"
        if waiting:
            self.phone_hint_var.set("Apri la pagina AirBridge in Bluefy sull'iPhone e tocca Collega.")
        elif self._connection_mode == "iphone":
            self.phone_hint_var.set("Il collegamento con l'iPhone non è attivo su questo computer: controlla il Bluetooth.")
        else:
            self.phone_hint_var.set("Apri l'app sul telefono Android, poi Cerca dal menu ⋯ > Telefono Android.")
        self._set_status_dot("wait" if waiting else "off")
        self.status_var.set("In attesa del telefono" if waiting else "Non collegato")
        self._refresh_empty_hint()

    def _on_bridge_info(self, message: dict[str, Any]) -> None:
        self._bridge_provider = str(message.get("provider", ""))[:40]
        self._phone_default_model = str(message.get("defaultModel", ""))[:120]
        models = message.get("models")
        self._set_model_options([str(m)[:120] for m in models[:60]] if isinstance(models, list) else [])
        parts = ["iPhone" if self._bridge_kind == "iphone" else "Telefono", self._bridge_provider, self._phone_default_model]
        self.bridge_var.set(" · ".join(p for p in parts if p))

    def _refresh_capability_state(self) -> None:
        if self.connected:
            self.phone_hint_var.set("Collegato.")

    def _get_thinking_budget(self) -> int | None:
        if not self.thinking_enabled.get():
            return None
        return {"light": 2048, "medium": 8192, "high": 24576}.get(self._thinking_level, -1)

    def _capture_area_screenshot_path(self) -> str | None:
        """Let the user pick an area. None if they gave up."""
        if self._is_macos:
            return self._capture_macos_screenshot_path()
        if ImageGrab is None:
            self._append_log("Error", "Per le schermate manca il componente Pillow.")
            return None
        previous = frontmost_app()
        try:
            full = ImageGrab.grab(all_screens=self._is_windows)
            area = self._select_area_rect()
            if area is None:
                return None
            fd, path = tempfile.mkstemp(prefix="airbridge-shot-", suffix=".png")
            os.close(fd)
            full.crop(area).save(path, format="PNG")
            return path
        except Exception as exc:
            self._append_log("Error", f"Schermata non riuscita: {exc}")
            return None
        finally:
            restore_app(previous)

    def _virtual_screen(self) -> tuple[int, int, int, int]:
        """x, y, width, height of all the monitors together."""
        if self._is_windows:
            import ctypes

            metrics = ctypes.WinDLL("user32").GetSystemMetrics
            return metrics(76), metrics(77), metrics(78), metrics(79)
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _select_area_rect(self) -> tuple[int, int, int, int] | None:
        """Area chosen with the mouse, in pixels of the full picture."""
        left, top, width, height = self._virtual_screen()
        selector = tk.Toplevel(self.root)
        selector.overrideredirect(True)
        selector.attributes("-topmost", True)
        try:
            selector.attributes("-alpha", 0.12)
        except tk.TclError:
            pass
        selector.geometry(f"{width}x{height}{left:+d}{top:+d}")
        canvas = tk.Canvas(selector, bg="black", highlightthickness=0, cursor="crosshair")
        canvas.pack(fill=tk.BOTH, expand=True)
        state: dict[str, Any] = {"start": None, "shape": None, "area": None}

        def press(event: tk.Event[Any]) -> None:
            state["start"] = (event.x, event.y)
            state["shape"] = canvas.create_rectangle(event.x, event.y, event.x, event.y, outline="white", width=2)

        def drag(event: tk.Event[Any]) -> None:
            if state["start"]:
                canvas.coords(state["shape"], *state["start"], event.x, event.y)

        def release(event: tk.Event[Any]) -> None:
            if state["start"]:
                (x1, x2), (y1, y2) = sorted((state["start"][0], event.x)), sorted((state["start"][1], event.y))
                if x2 - x1 >= 8 and y2 - y1 >= 8:
                    state["area"] = (x1, y1, x2, y2)
            selector.destroy()

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", drag)
        canvas.bind("<ButtonRelease-1>", release)
        canvas.bind("<ButtonPress-3>", lambda _e: selector.destroy())
        selector.bind("<Escape>", lambda _e: selector.destroy())
        selector.wait_visibility()
        selector.focus_force()
        selector.grab_set()
        self.root.wait_window(selector)
        return state["area"]

    def _capture_macos_screenshot_path(self) -> str | None:
        fd, path = tempfile.mkstemp(prefix="airbridge-shot-", suffix=".png")
        os.close(fd)
        options = {"fullscreen": ["-x"], "window": ["-i", "-w", "-x"]}.get(self._macos_screenshot_mode, ["-i", "-s", "-x"])
        try:
            Path(path).unlink(missing_ok=True)
            result = subprocess.run(["screencapture", *options, path], check=False, capture_output=True, text=True)
            if Path(path).exists() and Path(path).stat().st_size > 0:
                return path
            if (result.stderr or "").strip():
                self._append_log("System", f"Schermata non riuscita: {result.stderr.strip()}")
        except Exception as exc:
            self._append_log("Error", f"Schermata non riuscita: {exc}")
        if self._has_screen_recording_permission() is False:
            self.quick.notice("Serve il permesso Registrazione schermo", 6)
        return None

    def _refresh_context_preview(self) -> None:
        """Rebuild the chips above the composer. No chips, no row."""
        for child in self.chips_frame.winfo_children():
            child.destroy()
        chips: list[tuple[str, Any]] = []
        if self.selected_image_path:
            chips.append(("Immagine", self.on_clear_image))
        if self.selected_pdf_paths:
            names = [os.path.basename(path) for path in self.selected_pdf_paths]
            chips.append((names[0][:28] if len(names) == 1 else f"{len(names)} PDF", self.on_clear_pdfs))
        if self.pinned_pdf_paths:
            chips.append((f"{len(self.pinned_pdf_paths)} PDF fissi", None))
        if self._active_container_id:
            chips.append((f"Libreria: {self._active_container_name() or 'sul telefono'}", self._deactivate_container))
        if self.web_search_enabled.get():
            chips.append(("Web", lambda: self._set_web_search_enabled(False)))
        if self.thinking_enabled.get():
            chips.append(("Ragionamento", lambda: self._set_thinking_enabled(False)))
        self.context_preview_var.set(", ".join(label for label, _ in chips))
        if not chips:
            self.chips_frame.grid_forget()
            return
        self.chips_frame.grid(row=1, column=0, sticky="w", pady=(6, 0))
        for label, remove in chips:
            chip = ctk.CTkFrame(self.chips_frame, fg_color=UI_PANEL, corner_radius=12)
            chip.pack(side=tk.LEFT, padx=(0, 6))
            ctk.CTkLabel(chip, text=label, font=(UI_FONT, 11), text_color=UI_MUTED).pack(
                side=tk.LEFT, padx=(10, 2 if remove else 10), pady=1
            )
            if remove is not None:
                ctk.CTkButton(
                    chip, text="✕", width=20, height=20, command=remove, fg_color="transparent", hover_color=UI_LINE,
                    text_color=UI_MUTED, font=(UI_FONT, 10),
                ).pack(side=tk.LEFT, padx=(0, 5))

    def on_check_updates(self, background: bool = True) -> None:
        """Ask GitHub in a thread: the interface must not wait for the network."""

        def fetch() -> None:
            event: dict[str, Any] = {"type": "update_info", "background": background}
            try:
                raw = self._open_external_url(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", use_ssl_fallback=True)
                event["release"] = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                event["error"] = str(exc)
            self.events.put(event)

        threading.Thread(target=fetch, daemon=True).start()

    def _on_update_info(self, event: dict[str, Any]) -> None:
        from tkinter import messagebox

        ask = not event["background"]
        release = event.get("release")
        if not isinstance(release, dict):
            if ask:
                messagebox.showinfo("Aggiornamenti", f"Controllo non riuscito: {event.get('error', '')}", parent=self.root)
            return
        tag = str(release.get("tag_name", "")).strip()
        if not self._is_version_newer(tag, APP_VERSION):
            if ask:
                messagebox.showinfo("Aggiornamenti", f"Hai già l'ultima versione pubblicata ({APP_VERSION}).", parent=self.root)
            return
        self._append_log("System", f"Aggiornamento disponibile: {tag} (tu hai {APP_VERSION})")
        if system_start.packaged():
            if ask and messagebox.askyesno(
                "Aggiornamenti", f"È disponibile la {tag}. La installo adesso? AirBridge si chiude e si riapre da solo.", parent=self.root,
            ):
                system_start.start_update(SITE_URL, self._runtime_bridge_dir)
            return
        if ask and messagebox.askyesno("Aggiornamenti", f"È disponibile la {tag}. Apro la pagina per scaricarla?", parent=self.root):
            webbrowser.open(str(release.get("html_url", "")), new=2)

    def _consume_clipboard_flag(self) -> None:
        if not self._clipboard_flag_path.exists():
            return
        try:
            mtime = self._clipboard_flag_path.stat().st_mtime
        except OSError:
            return
        if self._clipboard_flag_mtime and mtime > self._clipboard_flag_mtime:
            self.events.put({"type": CLIPBOARD})
        self._clipboard_flag_mtime = mtime

    def on_close(self) -> None:
        self._close_settings_dialog()
        self._close_quick_flow()
        self.hotkeys.stop()
        self._stop_menu_bar_icon()
        self._update_settings(self._current_settings())
        self.client.stop()
        self.root.destroy()

    def _load_settings(self) -> dict[str, Any]:
        return self._settings_store.load()

    def _start_bridge_client(self) -> None:
        """Hand identity, pairing memory and connection mode to the Bluetooth client."""
        self.client.configure(
            device_id=self._device_id,
            device_name=(platform.node() or "Computer").split(".")[0][:40],
            app_version=APP_VERSION,
            keys={peer: info.get("key", "") for peer, info in self._paired_bridges.items() if info.get("key")},
            known_addresses=self._known_addresses if self._auto_connect_on_start else [],
        )
        self.client.start()
        self.client.set_auto_reconnect(self._auto_retry_known_device)
        self.client.set_mode(self._connection_mode)

    def _parse_int_setting(self, raw: Any, default: int, low: int, high: int) -> int:
        try:
            value = int(raw)
        except Exception:
            value = default
        return max(low, min(high, value))

    def _update_settings(self, patch: dict[str, Any]) -> None:
        self._settings_store.update(patch)

    def _maybe_show_permissions_onboarding(self) -> None:
        if self._is_macos and not self._load_settings().get("permissions_onboarding_done", False):
            self._show_permissions_onboarding()

    def _show_permissions_onboarding(self) -> None:
        """The two macOS permissions AirBridge needs, with their live state."""
        if not self._is_macos:
            return
        if self._permissions_dialog is not None and self._permissions_dialog.winfo_exists():
            self._permissions_dialog.lift()
            return
        dialog = self._permissions_dialog = ctk.CTkToplevel(self.root, fg_color=UI_BG)
        dialog.title("Permessi del Mac")
        dialog.resizable(False, False)
        self._heading(dialog, "Due permessi, una volta sola")
        rows: dict[str, ctk.CTkLabel] = {}

        def ask_bluetooth() -> None:
            if self._bluetooth_authorization_state() == "not_determined":
                self._request_bluetooth_permission()
            else:
                self._open_macos_privacy_pane("Privacy_Bluetooth")

        def ask_screen() -> None:
            if self._request_screen_recording_permission() is not True:
                self._open_macos_privacy_pane("Privacy_ScreenCapture")

        for key, title, note, command in (
            ("bluetooth", "Bluetooth", "Per parlare con il telefono.", ask_bluetooth),
            ("screen", "Registrazione schermo", "Per le schermate. Dopo averlo dato, riavvia AirBridge.", ask_screen),
        ):
            row = ctk.CTkFrame(dialog, fg_color=UI_PANEL, corner_radius=10)
            row.pack(fill=tk.X, padx=16, pady=5)
            side = ctk.CTkFrame(row, fg_color="transparent")
            side.pack(side=tk.LEFT, padx=12, pady=8)
            ctk.CTkLabel(side, text=title, font=(UI_FONT, 13, "bold")).pack(anchor=tk.W)
            ctk.CTkLabel(side, text=note, font=(UI_FONT, 11), text_color=UI_MUTED).pack(anchor=tk.W)
            self._ghost_button(row, "Consenti", command, width=80).pack(side=tk.RIGHT, padx=12)
            rows[key] = ctk.CTkLabel(row, text="", font=(UI_FONT, 12))
            rows[key].pack(side=tk.RIGHT, padx=(20, 0))

        def refresh() -> None:
            if not dialog.winfo_exists():
                return
            for key, given in (
                ("bluetooth", self._bluetooth_authorization_state() == "granted"),
                ("screen", self._has_screen_recording_permission() is True),
            ):
                rows[key].configure(text="Dato" if given else "Manca", text_color=UI_OK if given else UI_WARN)
            dialog.after(1500, refresh)

        def close() -> None:
            self._update_settings({"permissions_onboarding_done": True})
            self._permissions_dialog = None
            dialog.destroy()

        self._ghost_button(dialog, "Fatto", close, width=100).pack(anchor=tk.E, padx=16, pady=(8, 14))
        dialog.protocol("WM_DELETE_WINDOW", close)
        refresh()

    def _install_quick_action(self) -> None:
        """Add "Chiedi ad AirBridge" to the right-click menu of selected text (macOS)."""
        if not self._is_macos:
            return

        def work() -> None:
            try:
                import install_macos_quick_action

                install_macos_quick_action.install()
            except Exception as exc:
                self.events.put({"type": "status", "text": f"Voce del tasto destro non installata: {exc}"})

        threading.Thread(target=work, daemon=True).start()

    def _library_note(self, text: str) -> None:
        self._append_log("System", text)
        self._library_note_var.set(text)

    def _set_web_search_enabled(self, enabled: bool, persist: bool = True) -> None:
        self.web_search_enabled.set(bool(enabled))
        self._refresh_context_preview()
        if persist:
            self._update_settings({"web_search_enabled": self.web_search_enabled.get()})
        if self._menu_bar_mode_enabled:
            self._refresh_menu_bar_icon_menu()

    def _set_thinking_enabled(self, enabled: bool, persist: bool = True) -> None:
        self.thinking_enabled.set(bool(enabled))
        self._refresh_context_preview()
        if persist:
            self._update_settings({"thinking_enabled": self.thinking_enabled.get()})
        if self._menu_bar_mode_enabled:
            self._refresh_menu_bar_icon_menu()

    def _tray_model_entries(self) -> list[tuple[str, str]]:
        selected = self.model_var.get().strip() if hasattr(self, "model_var") else self._default_model
        return [
            (f"{'●' if model == selected else '○'} {model}", model)
            for model in self._model_options
        ]

    def _open_external_url(self, url: str, use_ssl_fallback: bool = False) -> bytes:
        request = urlrequest.Request(url, headers={"User-Agent": f"AirBridge/{APP_VERSION}"})
        contexts: list[ssl.SSLContext | None] = [None]
        if use_ssl_fallback:
            contexts = [self._ssl_context_verified(), self._ssl_context_unverified()]
        for context in contexts:
            try:
                with urlrequest.urlopen(request, timeout=30, context=context) as response:
                    return response.read()
            except Exception:
                if context is not contexts[-1]:
                    continue
                raise
        raise RuntimeError("unreachable")

    def _ssl_context_verified(self) -> ssl.SSLContext | None:
        try:
            if certifi is not None:
                return ssl.create_default_context(cafile=certifi.where())
            return ssl.create_default_context()
        except Exception:
            return None

    def _ssl_context_unverified(self) -> ssl.SSLContext | None:
        try:
            return ssl._create_unverified_context()
        except Exception:
            return None

    def _open_macos_privacy_pane(self, pane_suffix: str) -> None:
        if not self._is_macos:
            return
        targets = [
            f"x-apple.systempreferences:com.apple.preference.security?{pane_suffix}",
            "x-apple.systempreferences:com.apple.preference.security",
            "x-apple.systempreferences:com.apple.settings.PrivacySecurity",
            "/System/Applications/System Settings.app",
        ]
        for target in targets:
            try:
                result = subprocess.run(["open", target], check=False, capture_output=True, text=True)
                if result.returncode == 0:
                    return
            except Exception:
                continue
        self._append_log("Error", "Apri a mano Impostazioni di Sistema > Privacy e sicurezza.")

    def _has_screen_recording_permission(self) -> bool | None:
        if not self._is_macos:
            return True
        if CGPreflightScreenCaptureAccess is None:
            return None
        try:
            return bool(CGPreflightScreenCaptureAccess())
        except Exception:
            return None

    def _request_screen_recording_permission(self) -> bool | None:
        if not self._is_macos:
            return True
        if CGRequestScreenCaptureAccess is None:
            return None
        try:
            return bool(CGRequestScreenCaptureAccess())
        except Exception:
            return None

    def _bluetooth_authorization_state(self) -> str | None:
        if not self._is_macos:
            return "granted"
        if CBCentralManager is None:
            return None
        try:
            auth_value = int(CBCentralManager.authorization())
            if auth_value == 3:
                return "granted"
            if auth_value == 2:
                return "denied"
            if auth_value == 1:
                return "restricted"
            if auth_value == 0:
                return "not_determined"
            return f"unknown({auth_value})"
        except Exception:
            return None

    def _request_bluetooth_permission(self) -> None:
        if not self._is_macos:
            return
        # Instantiate a central manager once to trigger the OS prompt on first run.
        if CBCentralManager is not None and self._bluetooth_probe_manager is None:
            try:
                self._bluetooth_probe_manager = CBCentralManager.alloc().init()
            except Exception:
                self._bluetooth_probe_manager = None
        try:
            self.client.scan_devices()
        except Exception:
            pass

    def _parse_version_tuple(self, value: str) -> tuple[int, ...]:
        clean = value.strip().lower()
        if clean.startswith("v"):
            clean = clean[1:]
        parts: list[int] = []
        for chunk in re.findall(r"\d+", clean):
            try:
                parts.append(int(chunk))
            except Exception:
                parts.append(0)
        return tuple(parts or [0])

    def _is_version_newer(self, candidate: str, current: str) -> bool:
        return self._parse_version_tuple(candidate) > self._parse_version_tuple(current)

    def _track_pending_request(self, request_id: str, session_id: str) -> None:
        self._pending_request_session[request_id] = session_id
        self._pending_request_order = [rid for rid in self._pending_request_order if rid != request_id]
        self._pending_request_order.append(request_id)
        self._refresh_stop_button()

    def _clear_pending_request(self, request_id: str) -> None:
        self._pending_request_session.pop(request_id, None)
        if request_id in self._pending_request_order:
            self._pending_request_order = [rid for rid in self._pending_request_order if rid != request_id]
        self._refresh_stop_button()

    def _latest_pending_request_for_session(self, session_id: str) -> str | None:
        for request_id in reversed(self._pending_request_order):
            if self._pending_request_session.get(request_id) == session_id:
                return request_id
        return None

    def _clear_all_pending_requests(self) -> None:
        for request_id in list(self._pending_request_order):
            self._clear_pending_request(request_id)

    def _maybe_auto_connect_on_start(self) -> None:
        if not self._auto_connect_on_start:
            return
        if self.connected:
            return
        if not self._last_connected_address or self._connection_mode == "iphone":
            return
        self._append_log("System", f"Collegamento automatico al telefono già usato: {self._last_connected_address}")
        self.client.connect(self._last_connected_address)

    def _create_menu_bar_icon_image(self) -> Any | None:
        if PILImage is None or ImageDraw is None:
            return None
        try:
            size = 64
            icon = PILImage.new("RGBA", (size, size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(icon)
            draw.rounded_rectangle((8, 8, size - 8, size - 8), radius=14, fill=(28, 28, 30, 255))
            draw.ellipse((18, 22, 34, 38), fill=(71, 160, 255, 255))
            draw.rectangle((32, 27, 46, 33), fill=(213, 213, 214, 255))
            return icon
        except Exception:
            return None

    def _stop_macos_menu_bar_item(self) -> None:
        item = self._mac_status_item
        self._mac_status_item = None
        self._mac_status_menu = None
        self._mac_status_targets = []
        if item is None:
            return
        try:
            NSStatusBar.systemStatusBar().removeStatusItem_(item)
        except Exception:
            pass

    def _stop_menu_bar_icon(self) -> None:
        if self._is_macos:
            self._stop_macos_menu_bar_item()
            return
        icon = self._tray_icon
        self._tray_icon = None
        if icon is None:
            return
        try:
            icon.stop()
        except Exception:
            pass

    def _apply_macos_activation_policy(self) -> None:
        if not self._is_macos:
            return
        if NSApplication is None:
            if not self._macos_policy_applied:
                self._append_log("System", "Icona nel Dock non modificabile: manca AppKit")
            self._macos_policy_applied = True
            return
        try:
            app = NSApplication.sharedApplication()
            if self._hide_dock_icon_enabled:
                app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
            else:
                app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
            self._macos_policy_applied = True
        except Exception as exc:
            if not self._macos_policy_applied:
                self._append_log("System", f"Icona nel Dock non modificata: {exc}")
            self._macos_policy_applied = True

    def _bridge_qr_image(self, size: int) -> Any | None:
        """QR code of the iPhone bridge page, or None if the optional library is missing."""
        try:
            import qrcode

            qr = qrcode.QRCode(border=2, box_size=6)
            qr.add_data(BRIDGE_PAGE_URL)
            qr.make(fit=True)
            image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            return ctk.CTkImage(light_image=image, dark_image=image, size=(size, size))
        except Exception:
            return None

    # ── Document libraries (Android only) ─────────────────────────────────────

    def _refresh_container_list(self) -> None:
        self.container_list.delete(0, tk.END)
        containers = self._context_store.all()
        for c in containers:
            active_mark = "✓ " if c.id == self._active_container_id else "   "
            label = f"{active_mark}{c.name}  ({c.total_chunks()} parti)"
            self.container_list.insert(tk.END, label)

        # Restore the highlighted selection
        if self._selected_container_idx is not None and self._selected_container_idx < len(containers):
            self.container_list.selection_set(self._selected_container_idx)
            self.container_list.see(self._selected_container_idx)

        # Update the active indicator label
        active = next((c for c in containers if c.id == self._active_container_id), None)
        if active:
            self._kb_active_label.configure(
                text=f"● {active.name} in uso", text_color="#4caf50"
            )
        else:
            remote_active = next(
                (c for c in self._remote_containers if str(c.get("id", "")) == str(self._active_container_id)),
                None,
            )
            if remote_active is not None:
                self._kb_active_label.configure(
                    text=f"● (sul telefono) {remote_active.get('name', 'container')} in uso",
                    text_color="#4caf50",
                )
            else:
                self._kb_active_label.configure(text="", text_color=UI_MUTED)

    def _active_container_name(self) -> str | None:
        if not self._active_container_id:
            return None
        local = self._context_store.get(self._active_container_id)
        if local is not None:
            return local.name
        remote = next(
            (c for c in self._remote_containers if str(c.get("id", "")) == str(self._active_container_id)),
            None,
        )
        if remote is not None:
            name = str(remote.get("name", "")).strip()
            if name:
                return name
        return None

    def _selected_container_id(self) -> str | None:
        """Return the ID of the currently highlighted container (survives refresh)."""
        # Prefer the tracked index (survives _refresh_container_list)
        idx = self._selected_container_idx
        if idx is None:
            sel = self.container_list.curselection()
            if sel:
                idx = sel[0]
        if idx is None:
            return None
        containers = self._context_store.all()
        if idx >= len(containers):
            return None
        return containers[idx].id

    def _on_create_container(self) -> None:
        name = simpledialog.askstring("Nuova libreria", "Nome della libreria:", parent=self.root)
        if not name or not name.strip():
            return
        c = self._context_store.create(name.strip())
        self._library_note(f"Libreria creata: {c.name}")
        self._refresh_container_list()

    def _on_container_list_click(self, _event=None) -> None:
        """User clicked a container row — update the highlighted index."""
        sel = self.container_list.curselection()
        if not sel:
            return
        self._selected_container_idx = sel[0]
        # Don't set active yet — user uses the ✓ toggle via double-click or separate activate button.
        # Just refresh labels so the selection is visible.
        self._refresh_container_list()

    def _on_activate_container(self, _event=None) -> None:
        """Double-click on container row → activate/deactivate it."""
        cid = self._selected_container_id()
        if cid is None:
            return
        if self._active_container_id == cid:
            self._active_container_id = None
            self._library_note("Libreria disattivata.")
        else:
            self._active_container_id = cid
            c = self._context_store.get(cid)
            if c:
                self._library_note(f"Libreria in uso: {c.name}")
        self._refresh_container_list()

    def _on_add_pdf_to_container(self) -> None:
        cid = self._selected_container_id()
        if cid is None:
            self._library_note("Scegli prima una libreria.")
            return
        paths = filedialog.askopenfilenames(
            parent=self.root, title="Aggiungi PDF alla libreria",
            filetypes=[("PDF", "*.pdf"), ("All Files", "*")],
        )
        if not paths:
            return
        for p in paths:
            try:
                n = self._context_store.add_pdf(cid, p)
                self._library_note(f"PDF aggiunto: {Path(p).name} ({n} parti)")
            except ValueError as exc:
                self._library_note(str(exc))
        self._refresh_container_list()

    def _on_delete_container(self) -> None:
        from tkinter import messagebox
        cid = self._selected_container_id()
        if cid is None:
            return
        c = self._context_store.get(cid)
        if not messagebox.askyesno("Elimina libreria", f"Eliminare '{c.name if c else cid}'?", parent=self.root):
            return
        self._context_store.delete(cid)
        if self._active_container_id == cid:
            self._active_container_id = None
        self._refresh_container_list()
        self._library_note("Libreria eliminata.")

    def _on_upload_container(self) -> None:
        if self.connected and "containers" not in self._bridge_caps:
            self._library_note("Questo telefono non gestisce la libreria documenti: usa i PDF allegati alla chat.")
            return
        cid = self._selected_container_id()
        if cid is None:
            self._library_note("Scegli prima una libreria.")
            return
        if not self.connected:
            self._library_note("Telefono non collegato: collegalo prima di inviare la libreria")
            return
        c = self._context_store.get(cid)
        if c is None or c.total_chunks() == 0:
            self._library_note("Libreria vuota: aggiungi prima dei PDF.")
            return
        try:
            container_dict = self._context_store.export_for_transfer(cid)
            payload_bytes = len(str(container_dict).encode("utf-8"))
            size_kb = payload_bytes // 1024
            self._library_note(f"Invio di {c.name} (~{size_kb} KB)…")
            request_id = self.client.send_container(container_dict)
            self._container_transfer_request_id = request_id
            self._container_transfer_container_id_by_request[request_id] = cid
            self._open_transfer_dialog(c.name, size_kb)
        except ValueError as exc:
            self._library_note(str(exc))

    def _on_sync_remote_containers(self) -> None:
        if self.connected and "containers" not in self._bridge_caps:
            self._library_note("Questo telefono non gestisce la libreria documenti: usa i PDF allegati alla chat.")
            return
        if not self.connected:
            self._library_note("Telefono non collegato: collegalo prima di leggere le librerie")
            return
        try:
            self.client.request_container_list()
            self._library_note("Chiedo l'elenco al telefono…")
        except Exception as exc:
            self._library_note(f"Elenco non ricevuto: {exc}")

    def _open_remote_container_picker(self) -> None:
        if not self._remote_containers:
            self._library_note("Nessuna libreria sul telefono.")
            return

        dialog = ctk.CTkToplevel(self.root)
        dialog.title("Librerie sul telefono")
        dialog.geometry("460x340")
        dialog.transient(self.root)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Librerie sul telefono", font=(UI_FONT, 14, "bold")).pack(
            anchor=tk.W, padx=12, pady=(10, 8)
        )
        lb = tk.Listbox(
            dialog,
            bg="#1e1e1e",
            fg="#e0e0e0",
            selectbackground="#1f538d",
            activestyle=tk.NONE,
            borderwidth=1,
            relief=tk.SOLID,
            highlightthickness=0,
        )
        lb.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 10))
        for c in self._remote_containers:
            name = str(c.get("name", "container")).strip() or "container"
            chunks = int(c.get("chunkCount", 0) or 0)
            lb.insert(tk.END, f"{name} ({chunks} parti)")

        if self._active_container_id:
            for idx, c in enumerate(self._remote_containers):
                if str(c.get("id", "")) == self._active_container_id:
                    lb.selection_set(idx)
                    lb.see(idx)
                    break

        def activate_selected() -> None:
            sel = lb.curselection()
            if not sel:
                return
            chosen = self._remote_containers[sel[0]]
            cid = str(chosen.get("id", "")).strip()
            if not cid:
                return
            self._active_container_id = cid
            self._refresh_container_list()
            self._refresh_context_preview()
            self._library_note(
                f"Libreria in uso: {chosen.get('name', '')}",
            )
            dialog.destroy()

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(fill=tk.X, padx=12, pady=(0, 12))
        ctk.CTkButton(btn_row, text="Attiva", command=activate_selected, width=100).pack(side=tk.LEFT)
        ctk.CTkButton(btn_row, text="Chiudi", command=dialog.destroy, width=100, fg_color="transparent", border_width=1).pack(
            side=tk.LEFT, padx=(8, 0)
        )

    # ── Transfer progress dialog ──────────────────────────────────────────────

    def _open_transfer_dialog(self, container_name: str, size_kb: int) -> None:
        import time as _time
        self._transfer_started_time = _time.monotonic()

        d = ctk.CTkToplevel(self.root)
        d.title("Invio al telefono")
        d.geometry("400x180")
        d.resizable(False, False)
        d.grab_set()
        d.attributes("-topmost", True)
        self._transfer_dialog = d

        ctk.CTkLabel(d, text="Invio della libreria", font=(UI_FONT, 14, "bold")).pack(pady=(18, 4))
        ctk.CTkLabel(d, text=container_name, font=(UI_FONT, 12), text_color="#888888").pack()

        self._transfer_progress_var = tk.DoubleVar(value=0.0)
        bar = ctk.CTkProgressBar(d, variable=self._transfer_progress_var, width=340, height=14)
        bar.pack(pady=(14, 6))

        self._transfer_label_var = tk.StringVar(value=f"0%  —  0 / ? pacchetti  (~{size_kb} KB)")
        ctk.CTkLabel(d, textvariable=self._transfer_label_var, font=(UI_FONT, 11), text_color="#aaaaaa").pack()

    def _update_transfer_dialog(self, percent: int, current: int, total: int) -> None:
        import time as _time
        if self._transfer_progress_var is None or self._transfer_label_var is None:
            return
        self._transfer_progress_var.set(percent / 100.0)
        elapsed = _time.monotonic() - self._transfer_started_time
        if current > 0:
            eta_sec = (elapsed / current) * (total - current)
            eta_str = f"  —  ancora {eta_sec:.0f} s" if eta_sec > 1 else ""
        else:
            eta_str = ""
        self._transfer_label_var.set(f"{percent}%  —  {current}/{total} pacchetti{eta_str}")
        if percent >= 100:
            self._transfer_label_var.set("Inviata, aspetto la conferma del telefono…")

    def _close_transfer_dialog(self, success: bool = True) -> None:
        d = self._transfer_dialog
        request_id = self._container_transfer_request_id
        if d is None:
            return
        self._transfer_dialog = None
        self._container_transfer_request_id = None
        try:
            d.grab_release()
            d.destroy()
        except Exception:
            pass
        if success:
            self._library_note("Libreria inviata.")
            # Auto-activate the container that was just uploaded.
            cid = self._container_transfer_container_id_by_request.pop(request_id or "", None) or self._selected_container_id()
            if cid:
                self._active_container_id = cid
                c = self._context_store.get(cid)
                self._library_note(f"Libreria in uso: {c.name if c else cid}")
                self._refresh_container_list()
                self._refresh_context_preview()
        else:
            if request_id:
                self._container_transfer_container_id_by_request.pop(request_id, None)


    def _pairing_window(self, title: str, height: int, on_close: Any) -> ctk.CTkToplevel:
        self._close_pairing_dialog()
        self._show_main_window()
        dialog = ctk.CTkToplevel(self.root)
        self._pairing_dialog = dialog
        dialog.title(title)
        dialog.geometry(f"420x{height}")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        try:
            dialog.attributes("-topmost", True)
        except Exception:
            pass
        dialog.protocol("WM_DELETE_WINDOW", on_close)
        return dialog

    def _show_pairing_dialog(self, code: str, peer: str) -> None:
        """iPhone: the code stands here and is typed on the phone."""
        dialog = self._pairing_window("Abbinamento iPhone", 250, self._close_pairing_dialog)
        ctk.CTkLabel(dialog, text=f"{peer} vuole collegarsi", font=(UI_FONT, 15, "bold")).pack(pady=(20, 4))
        ctk.CTkLabel(
            dialog, text="Scrivi questo codice nella pagina AirBridge sul telefono.",
            font=(UI_FONT, 12), text_color=UI_MUTED,
        ).pack()
        ctk.CTkLabel(dialog, text=" ".join(code), font=(UI_MONO, 40, "bold"), text_color=UI_OK).pack(pady=(14, 10))
        ctk.CTkLabel(
            dialog, text="Se non stai collegando tu un telefono, chiudi questa finestra.",
            font=(UI_FONT, 11), text_color=UI_MUTED,
        ).pack()
        self._ghost_button(dialog, "Chiudi", self._close_pairing_dialog, width=100).pack(pady=(12, 0))

    def _ask_pairing_code(self, peer: str, problem: str) -> None:
        """Android: the phone shows the code and it is typed here."""

        def cancel() -> None:
            self._close_pairing_dialog()
            self.client.cancel_pairing()

        def submit(_: Any = None) -> None:
            code = "".join(ch for ch in entry.get() if ch.isdigit())
            if len(code) != 6:
                note.configure(text="Il codice ha 6 cifre.", text_color=UI_WARN)
                return
            note.configure(text="Controllo il codice...", text_color=UI_MUTED)
            self.client.submit_pairing_code(code)

        dialog = self._pairing_window("Abbinamento Android", 250, cancel)
        ctk.CTkLabel(dialog, text=f"Collegamento a {peer}", font=(UI_FONT, 15, "bold")).pack(pady=(20, 4))
        ctk.CTkLabel(
            dialog, text="Apri AirBridge sul telefono e scrivi qui il codice che mostra.",
            font=(UI_FONT, 12), text_color=UI_MUTED,
        ).pack()
        entry = ctk.CTkEntry(dialog, width=220, height=52, font=(UI_MONO, 28, "bold"), justify=tk.CENTER)
        entry.pack(pady=(14, 6))
        entry.bind("<Return>", submit)
        note = ctk.CTkLabel(dialog, text=problem, font=(UI_FONT, 11), text_color=UI_WARN)
        note.pack()
        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(pady=(8, 0))
        self._ghost_button(buttons, "Annulla", cancel, width=100).pack(side=tk.LEFT, padx=4)
        self._ghost_button(buttons, "Abbina", submit, width=100).pack(side=tk.LEFT, padx=4)
        dialog.after(150, entry.focus_set)

    def _close_pairing_dialog(self) -> None:
        dialog = self._pairing_dialog
        self._pairing_dialog = None
        if dialog is not None:
            try:
                dialog.destroy()
            except Exception:
                pass

    def _on_prompt_return(self, event: tk.Event[tk.Text]) -> str | None:
        # Shift+Enter inserts newline; Enter sends.
        if event.state & 0x0001:
            return None
        self.on_send()
        return "break"

    def _append_log(self, role: str, text: str) -> None:
        clean = str(text).strip()
        if not clean:
            return

        role_key = role.strip().lower()
        if role_key in ("system", "phone"):
            # About the program, not the conversation: see Settings > Activity.
            self._activity = [*self._activity[-199:], f"{time.strftime('%H:%M:%S')}  {clean}"]
            return
        if role_key == "error":
            self._activity = [*self._activity[-199:], f"{time.strftime('%H:%M:%S')}  Errore: {clean}"]
        self._empty_label.place_forget()
        if role_key == "you":
            role_tag, msg_tag = "role_you", "msg_you"
        elif role_key == "assistant":
            role_tag, msg_tag = "role_assistant", "msg_assistant"
        elif role_key == "thought":
            role_tag, msg_tag = "role_thought", "msg_thought"
        elif role_key.startswith("phone"):
            role_tag, msg_tag = "role_phone", "msg_phone"
        elif role_key in {"error", "phone error"}:
            role_tag, msg_tag = "role_error", "msg_error"
        else:
            role_tag, msg_tag = "role_system", "msg_system"

        self.chat_log.configure(state='normal')
        
        if role_key == "thought":
            is_streaming = clean.endswith("▌")
            word_count = len(clean.split())
            btn_text = "Sta ragionando…" if is_streaming else f"Ragionamento ({word_count} parole) ▸"
            
            tag_name = f"thought_block_{self._md_link_seq}"
            btn_tag = f"thought_btn_{self._md_link_seq}"
            self._md_link_seq += 1
            
            self.chat_log.insert(tk.END, f"{btn_text}\n", (role_tag, btn_tag))
            
            # Config block element initially hidden if not streaming
            self.chat_log._textbox.tag_configure(tag_name, elide=not is_streaming)
            self.chat_log.insert(tk.END, f"{clean}\n\n", (msg_tag, tag_name))
            
            # Click bound to button
            def toggle_thought(e, t=tag_name):
                # get direct tag conf from actual text widget
                state = self.chat_log._textbox.tag_cget(t, "elide")
                new_state = False if str(state) == "1" else True
                self.chat_log._textbox.tag_configure(t, elide=new_state)

            self.chat_log._textbox.tag_bind(btn_tag, "<Button-1>", toggle_thought)
            self.chat_log._textbox.tag_bind(btn_tag, "<Enter>", lambda _e: self.chat_log.configure(cursor="hand2"))
            self.chat_log._textbox.tag_bind(btn_tag, "<Leave>", lambda _e: self.chat_log.configure(cursor="xterm"))
        else:
            self.chat_log.insert(tk.END, f"{ROLE_LABELS.get(role, role)}\n", role_tag)
            if role_key == "assistant":
                self._insert_markdown_message(clean, msg_tag)
                self.chat_log.see(tk.END)
            else:
                self.chat_log.insert(tk.END, f"{clean}\n", msg_tag)

        self.chat_log.see(tk.END)
        self.chat_log.configure(state='disabled')

    def _insert_markdown_message(self, text: str, base_tag: str) -> None:
        inline_pattern = re.compile(
            r"(\[([^\]]+)\]\((https?://[^)\s]+)\)|\*\*([^*]+)\*\*|`([^`]+)`)"
        )
        lines = text.splitlines()
        in_code = False
        for raw_line in lines:
            line = raw_line.rstrip("\n")
            stripped = line.strip()

            if stripped.startswith("```"):
                in_code = not in_code
                continue

            if in_code:
                self.chat_log.insert(tk.END, f"{line}\n", (base_tag, "md_code_block"))
                continue

            if stripped.startswith("# "):
                self.chat_log.insert(tk.END, stripped[2:] + "\n", (base_tag, "md_h1"))
                continue
            if stripped.startswith("## "):
                self.chat_log.insert(tk.END, stripped[3:] + "\n", (base_tag, "md_h2"))
                continue
            if stripped.startswith("### "):
                self.chat_log.insert(tk.END, stripped[4:] + "\n", (base_tag, "md_h3"))
                continue

            if stripped.startswith("- ") or stripped.startswith("* "):
                line = "• " + stripped[2:]
            elif re.match(r"^\d+\.\s+", stripped):
                line = stripped
            elif stripped.startswith("> "):
                line = "▎" + stripped[2:]

            cursor = 0
            for match in inline_pattern.finditer(line):
                start, end = match.span()
                if start > cursor:
                    self.chat_log.insert(tk.END, line[cursor:start], base_tag)

                link_label = match.group(2)
                link_url = match.group(3)
                bold_text = match.group(4)
                code_text = match.group(5)

                if link_label and link_url:
                    self._insert_link(link_label, link_url, base_tag)
                elif bold_text:
                    self.chat_log.insert(tk.END, bold_text, (base_tag, "md_bold"))
                elif code_text:
                    self.chat_log.insert(tk.END, code_text, (base_tag, "md_inline_code"))

                cursor = end

            if cursor < len(line):
                self.chat_log.insert(tk.END, line[cursor:], base_tag)
            self.chat_log.insert(tk.END, "\n", base_tag)

        self.chat_log.insert(tk.END, "\n", base_tag)

    def _insert_link(self, label: str, url: str, base_tag: str) -> None:
        tag_name = f"md_link_{self._md_link_seq}"
        self._md_link_seq += 1
        self._md_link_urls[tag_name] = url
        self.chat_log.insert(tk.END, label, (base_tag, "md_link", tag_name))
        self.chat_log._textbox.tag_bind(tag_name, "<Button-1>", lambda _e, t=tag_name: self._open_md_link(t))
        self.chat_log._textbox.tag_bind(tag_name, "<Enter>", lambda _e: self.chat_log.configure(cursor="hand2"))
        self.chat_log._textbox.tag_bind(tag_name, "<Leave>", lambda _e: self.chat_log.configure(cursor="xterm"))

    def _open_md_link(self, tag_name: str) -> None:
        url = self._md_link_urls.get(tag_name)
        if not url:
            return
        try:
            webbrowser.open(url, new=2)
        except Exception:
            self._append_log("System", f"Apri a mano il collegamento: {url}")

    def _clear_chat_widget(self) -> None:
        self.chat_log.configure(state='normal')
        self.chat_log.delete("1.0", tk.END)
        self.chat_log.configure(state='disabled')

    def _render_active_chat(self) -> None:
        self._clear_chat_widget()
        messages = self.sessions_store.get_messages(self.active_session_id)
        for msg in messages:
            role = msg.get("role", "")
            text = msg.get("text", "")
            if role == "user":
                self._append_log("You", text)
            elif role == "assistant":
                self._append_log("Assistant", text)
            elif role == "thought":
                self._append_log("Thought", text)
            elif role == "phone":
                self._append_log("Phone", text)
            elif role == "error":
                self._append_log("Error", text)
            else:
                self._append_log("System", text)

        preview = self._streaming_preview_by_session.get(self.active_session_id, "").strip()
        if preview:
            self._append_log("Assistant", f"{preview}\n▌")
        thought_preview = self._streaming_thought_by_session.get(self.active_session_id, "").strip()
        if thought_preview and self.show_thoughts_var.get():
            self._append_log("Thought", f"{thought_preview}\n▌")
        self._refresh_stop_button()
        self._refresh_title()
        self._refresh_empty_hint()

    def on_scan(self) -> None:
        self.devices_list.delete(0, tk.END)
        self.devices = []
        self._refresh_menu_bar_icon_menu()
        self.client.scan_devices()

    def on_connect(self) -> None:
        selected = self.devices_list.curselection()
        if not selected:
            if self._last_connected_address:
                self._append_log("System", f"Collegamento all'ultimo telefono usato: {self._last_connected_address}")
                self.client.connect(self._last_connected_address)
                return
            self._append_log("System", "Premi Cerca e scegli un telefono dalla lista.")
            return

        idx = selected[0]
        if not (0 <= idx < len(self.devices)):
            return
        device = self.devices[idx]
        self.client.connect(device["address"])

    def on_disconnect(self) -> None:
        self.client.disconnect()

    def _ensure_active_session(self, source: str = "action") -> str:
        current_id = str(getattr(self, "active_session_id", "") or "").strip()
        sessions = self.sessions_store.list_sessions()
        known_ids = {str(s.get("id", "")) for s in sessions}
        if current_id and current_id in known_ids:
            return current_id

        if sessions:
            recovered_id = str(sessions[0]["id"])
            self.active_session_id = recovered_id
            self.sessions_store.set_active_session(recovered_id)
            self._refresh_sessions_list(recovered_id)
            self._render_active_chat()
            self._append_log("System", f"Ripresa la chat più recente ({source})")
            return recovered_id

        session_id = self.sessions_store.create_session("Nuova chat")
        self.active_session_id = session_id
        self._refresh_sessions_list(session_id)
        self._render_active_chat()
        self._append_log("System", f"Auto-created chat for {source}")
        return session_id

    def on_new_chat(self) -> None:
        session_id = self.sessions_store.create_session("Nuova chat")
        self.active_session_id = session_id
        self._refresh_sessions_list(session_id)
        self._render_active_chat()
        self._append_log("System", "Nuova chat creata")

    def on_rename_chat(self) -> None:
        sessions = self.sessions_store.list_sessions()
        current = next((s for s in sessions if s["id"] == self.active_session_id), None)
        default_title = str(current["title"]) if current else "Nuova chat"
        title = simpledialog.askstring("Rinomina chat", "Nuovo titolo:", initialvalue=default_title, parent=self.root)
        if title is None:
            return
        self.sessions_store.rename_session(self.active_session_id, title)
        self._refresh_sessions_list(self.active_session_id)

    def on_delete_chat(self) -> None:
        from tkinter import messagebox
        if not messagebox.askyesno("Elimina chat", "Vuoi davvero eliminare questa conversazione?", parent=self.root):
            return
            
        removed = self.sessions_store.delete_session(self.active_session_id)
        if not removed:
            return
        self.active_session_id = self.sessions_store.active_session_id
        self._refresh_sessions_list(self.active_session_id)
        self._render_active_chat()
        self._append_log("System", "Chat eliminata")

    def _refresh_sessions_list(self, selected_session_id: str | None = None) -> None:
        sessions = self.sessions_store.list_sessions()
        self.chats_list.delete(0, tk.END)
        self._session_ids_in_view = []
        selected_idx: int | None = None
        target = selected_session_id or self.active_session_id
        
        try:
            query = self.search_var.get().lower().strip()
        except AttributeError:
            query = ""
            
        for idx, session in enumerate(sessions):
            title = str(session["title"])
            count = int(session["messageCount"])
            
            if query and query not in title.lower():
                continue
                
            self.chats_list.insert(tk.END, f"{title} ({count})")
            self._session_ids_in_view.append(session["id"])
            if session["id"] == target:
                selected_idx = len(self._session_ids_in_view) - 1
                
        if selected_idx is not None:
            self.chats_list.selection_clear(0, tk.END)
            self.chats_list.selection_set(selected_idx)

    def _on_session_selected(self, _: tk.Event[Any]) -> None:
        selected = self.chats_list.curselection()
        if not selected:
            return
        idx = selected[0]
        if idx < 0 or idx >= len(self._session_ids_in_view):
            return
        session_id = self._session_ids_in_view[idx]
        if session_id == self.active_session_id:
            return
        self.active_session_id = session_id
        self.sessions_store.set_active_session(session_id)
        self._render_active_chat()

    def on_attach_image(self) -> None:
        path = filedialog.askopenfilename(
            title="Scegli un'immagine",
            filetypes=[
                ("Image files", "*.png *.jpg *.jpeg *.webp *.gif *.bmp"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self._set_selected_image(path)

    def _set_selected_image(self, path: str) -> None:
        self.selected_image_path = path
        self._refresh_context_preview()
        self._append_log("System", f"Immagine scelta: {os.path.basename(path)}")

    def on_quick_screenshot(self) -> None:
        path = self._capture_area_screenshot_path()
        if path is None:
            return
        self._set_selected_image(path)

    def _capture_clipboard_image_path(self, log_errors: bool = True) -> str | None:
        if ImageGrab is None:
            if log_errors:
                self._append_log("System", "Per le immagini negli appunti manca Pillow")
            return None

        try:
            image = ImageGrab.grabclipboard()  # type: ignore[union-attr]
            if image is None or not hasattr(image, "save"):
                return None
            fd, path = tempfile.mkstemp(prefix="airbridge-clip-", suffix=".png")
            os.close(fd)
            image.save(path, format="PNG")
            return path
        except Exception as exc:
            if log_errors:
                self._append_log("Error", f"Lettura degli appunti non riuscita: {exc}")
            return None

    def on_clipboard_send(self) -> None:
        text = ""
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            text = ""

        if text:
            self.prompt_entry.delete("1.0", tk.END)
            self.prompt_entry.insert("1.0", text)
            self.on_send()
            return

        path = self._capture_clipboard_image_path()
        if path is None:
            self._append_log("System", "Appunti vuoti o formato non supportato")
            return
        self._set_selected_image(path)
        self.prompt_entry.delete("1.0", tk.END)
        self.prompt_entry.insert("1.0", "Descrivi questo screenshot.")
        self.on_send()

    def _consume_quick_inbox(self) -> None:
        path = self._quick_inbox_path
        if not path.exists():
            self._quick_inbox_offset = 0
            return

        try:
            size = path.stat().st_size
            if size < self._quick_inbox_offset:
                self._quick_inbox_offset = 0
        except OSError:
            return

        try:
            with path.open("r", encoding="utf-8") as handle:
                handle.seek(self._quick_inbox_offset)
                lines = handle.readlines()
                self._quick_inbox_offset = handle.tell()
        except OSError:
            return

        for line in lines:
            raw = line.strip()
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            payload_type = str(payload.get("type", "quick_send")).strip().lower()
            for field in ("text", "prompt"):  # the shell script sends them in base64
                if f"{field}_b64" in payload:
                    payload[field] = base64.b64decode(str(payload[f"{field}_b64"])).decode("utf-8", "replace")
            if payload_type == "quick_send":
                text = str(payload.get("text", "")).strip()
                if not text:
                    continue
                self.events.put({"type": "quick_send", "text": text})
                continue
            if payload_type in {"quick_overlay", "quick_shot_ask", "hotkey_overlay"}:
                prompt = str(payload.get("prompt", "")).strip()
                self.events.put({"type": "quick_overlay", "prompt": prompt})
                continue
            if payload_type in {"quick_clipboard_overlay", "quick_clipboard", "quick_clip_ask"}:
                prompt = str(payload.get("prompt", "")).strip()
                self.events.put({"type": "quick_clipboard_overlay", "prompt": prompt})
                continue
            if payload_type == "hide_overlay":
                self.events.put({"type": "hide_overlay"})
                continue
            if payload_type == "show_window":
                self.events.put({"type": "show_window"})
                continue
            if payload_type == "toggle_visibility":
                self.events.put({"type": "toggle_visibility"})

    def on_clear_image(self) -> None:
        self.selected_image_path = None
        self._refresh_context_preview()

    def on_add_pdf(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Scegli i PDF",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        )
        if not paths:
            return

        added = 0
        for path in paths:
            if path not in self.selected_pdf_paths:
                self.selected_pdf_paths.append(path)
                added += 1

        if added:
            self._append_log("System", f"PDF aggiunti: {added}")
        self._refresh_context_preview()

    def on_clear_pdfs(self) -> None:
        self.selected_pdf_paths = []
        self._refresh_context_preview()
        self._append_log("System", "PDF rimossi")

    def _on_file_drop(self, event) -> None:
        data = getattr(event, 'data', "")
        if not data:
            return
        
        paths = []
        if "{" in data:
            matches = re.findall(r'\{([^}]+)\}', data)
            if matches:
                 paths = matches
            else:
                 paths = data.split()
        else:
            import shlex
            try:
                paths = shlex.split(data)
            except ValueError:
                paths = [data]
                
        added_pdfs = 0
        for path in paths:
            path = path.strip()
            if not os.path.isfile(path):
                continue
            
            ext = path.lower().split('.')[-1]
            if ext == "pdf":
                if path not in self.selected_pdf_paths:
                    self.selected_pdf_paths.append(path)
                    added_pdfs += 1
            elif ext in ["png", "jpg", "jpeg", "webp", "gif", "bmp"]:
                self._set_selected_image(path)
                
        if added_pdfs > 0:
            self._append_log("System", f"PDF aggiunti trascinandoli: {added_pdfs}")
            self._refresh_context_preview()

    def _deactivate_container(self) -> None:
        self._active_container_id = None
        self._refresh_container_list()
        self._refresh_context_preview()

    def on_clear_memory(self) -> None:
        self.sessions_store.clear_messages(self.active_session_id)
        self._render_active_chat()
        self._refresh_sessions_list(self.active_session_id)
        self._append_log("System", "Memoria di questa chat svuotata")

    def on_send(self) -> None:
        prompt = self.prompt_entry.get("1.0", tk.END).strip()
        if not prompt and self.selected_image_path is not None:
            prompt = "Descrivi questa immagine."

        if not prompt:
            return
        if not self.connected:
            self._append_log("Error", "Telefono non collegato")
            return

        session_id = self._ensure_active_session("send")
        memory_turns = self.sessions_store.recent_turns(session_id, max_items=10, max_chars=2600)
        context_blocks = []

        # --- Active container takes priority over per-session PDFs ---
        use_container = self._active_container_id is not None

        if not use_container:
            # Legacy: system instructions + pinned PDFs + session PDFs
            sys_instr = self.system_instructions_var.get().strip()
            if sys_instr:
                context_blocks.append({"type": "text", "text": f"System Instructions:\n{sys_instr}"})

            all_pdf_paths = list(self.pinned_pdf_paths)
            for p in self.selected_pdf_paths:
                if p not in all_pdf_paths:
                    all_pdf_paths.append(p)

            if all_pdf_paths:
                try:
                    blocks = self.pdf_context_engine.build_context(prompt, all_pdf_paths)
                    context_blocks.extend(blocks)
                except ValueError as exc:
                    self._append_log("Error", str(exc))
                    return
        else:
            # Container mode: inject system instructions only; Android does retrieval
            sys_instr = self.system_instructions_var.get().strip()
            if sys_instr:
                context_blocks.append({"type": "text", "text": f"System Instructions:\n{sys_instr}"})

        thinking_budget = self._get_thinking_budget()
        thinking_enabled = self.thinking_enabled.get()
        include_thoughts = thinking_enabled and self.show_thoughts_var.get()
        selected_model = self.model_var.get().strip()
        model_override = selected_model if selected_model and selected_model != PHONE_MODEL else None

        try:
            request_id = self.client.send_prompt(
                prompt,
                model=model_override,
                image_path=self.selected_image_path,
                image_target_bytes=84 * 1024 if self.selected_image_path else None,
                image_max_dimension=960 if self.selected_image_path else None,
                context_blocks=context_blocks or None,
                memory_turns=memory_turns or None,
                enable_web_search=self.web_search_enabled.get(),
                thinking_enabled=thinking_enabled,
                thinking_budget=thinking_budget,
                include_thoughts=include_thoughts,
                active_container_id=self._active_container_id,
                active_container_name=self._active_container_name(),
            )
        except ValueError as exc:
            self._append_log("Error", str(exc))
            from tkinter import messagebox
            messagebox.showerror("Errore di invio", str(exc), parent=self.root)
            return

        self._streaming_preview_by_session.pop(session_id, None)
        self._streaming_thought_by_session.pop(session_id, None)
        self.sessions_store.add_message(session_id, "user", prompt)
        self._refresh_sessions_list(session_id)
        if session_id == self.active_session_id:
            self._render_active_chat()
        self._track_pending_request(request_id, session_id)

        self.prompt_entry.delete("1.0", tk.END)
        self._adjust_input_height()
        self.on_clear_image()

    def on_stop_active_request(self) -> None:
        request_id = self._latest_pending_request_for_session(self.active_session_id)
        if request_id is None:
            self._append_log("System", "Nessuna richiesta attiva da fermare")
            self._refresh_stop_button()
            return
        if not self.connected:
            self._append_log("System", "Telefono non collegato")
            return
        try:
            self.client.cancel_request(request_id)
            self._append_log("System", f"Richiesta di fermare ({request_id})")
        except Exception as exc:
            self._append_log("Error", f"Impossibile fermare: {exc}")

    def _consume_toggle_flag(self) -> None:
        if not self._toggle_flag_path.exists():
            return
        try:
            mtime = self._toggle_flag_path.stat().st_mtime
            if self._toggle_flag_mtime == 0.0:
                self._toggle_flag_mtime = mtime
                return
            if mtime > self._toggle_flag_mtime:
                self._toggle_flag_mtime = mtime
                self.events.put({"type": "toggle_visibility"})
        except OSError:
            pass

    def _poll_events(self) -> None:
        self._poll_scheduled = False
        self._consume_quick_inbox()
        self._consume_toggle_flag()
        self._consume_clipboard_flag()
        self._check_quick_timeout()

        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_event(event)
            except Exception as exc:  # one bad message must not stop the program
                self._append_log("Error", f"Errore interno: {exc}")

        if not self._poll_scheduled:
            self._poll_scheduled = True
            self.root.after(100, self._poll_events)

    def _handle_event(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")

        simple = {
            SHOT: self.on_quick_shot, CLIPBOARD: self.on_quick_clipboard, TOGGLE: self.on_quick_toggle,
            "quick_close": self.on_quick_close, "quick_details": self.quick.toggle_details,
            "quick_retry": self.on_quick_retry, "quick_ask": self.on_quick_ask,
            "hide_overlay": self.quick.mute, "toggle_visibility": self._toggle_app_visibility, "show_window": self._show_main_window,
        }.get(str(event_type))
        if simple is not None:
            simple()
            return

        if event_type == "quick_ready":
            self._on_quick_ready(event)
            return

        if event_type == "update_info":
            self._on_update_info(event)
            return

        if event_type == "tray_open_settings":
            self.on_open_settings()
            return

        if event_type == "tray_model":
            model_name = str(event.get("model", "")).strip()
            if model_name:
                self._set_active_model(model_name)
                self._append_log("System", f"Modello predefinito: {model_name}")
            return

        if event_type == "tray_set_web_search":
            self._set_web_search_enabled(bool(event.get("enabled", False)), persist=True)
            self._append_log("System", f"Ricerca web {'attiva' if self.web_search_enabled.get() else 'spenta'}")
            return

        if event_type == "tray_set_thinking":
            self._set_thinking_enabled(bool(event.get("enabled", False)), persist=True)
            self._append_log("System", f"Ragionamento {'attivo' if self.thinking_enabled.get() else 'spento'}")
            return

        if event_type == "tray_quit":
            self.on_close()
            return

        if event_type == "quick_overlay":
            self.on_quick_shot(str(event.get("prompt", "")))
            return

        if event_type == "quick_clipboard_overlay":
            self.on_quick_clipboard(str(event.get("prompt", "")))
            return

        if event_type == "status":
            status = event.get("text", "")
            self._append_log("System", status)
            return

        if event_type == "error":
            message = event.get("text", "Unknown error")
            self._fail_quick(str(message))
            self._clear_all_pending_requests()
            self._append_log("Error", message)
            return

        if event_type == "scan_result":
            self.devices = event.get("devices", [])
            self.devices_list.delete(0, tk.END)
            selected_idx: int | None = None
            for idx, device in enumerate(self.devices):
                label = f"{device['name']} ({device['address']})"
                self.devices_list.insert(tk.END, label)
                if self._last_connected_address and device.get("address") == self._last_connected_address:
                    selected_idx = idx
            if selected_idx is not None:
                self.devices_list.selection_clear(0, tk.END)
                self.devices_list.selection_set(selected_idx)
            if self.devices:
                self._append_log("System", f"Telefoni trovati: {len(self.devices)}")
            else:
                self._append_log(
                    "System",
                    "Nessun telefono trovato. Tieni aperta l'app sul telefono e premi di nuovo Cerca.",
                )
            self._refresh_menu_bar_icon_menu()
            return

        if event_type == "connected":
            self.connected = True
            self._bridge_kind = str(event.get("bridge", "android"))
            self._bridge_caps = tuple(event.get("caps") or ())
            self._bridge_provider = ""
            if self._bridge_kind == "android":
                self._set_model_options(ANDROID_MODELS)
            address = str(event.get("address", "")).strip()
            if address and self._bridge_kind == "android":
                self._last_connected_address = address
                if address not in self._known_addresses:
                    self._known_addresses.append(address)
                self._update_settings(
                    {"last_connected_address": address, "known_addresses": self._known_addresses}
                )
            device = event.get("device", "device")
            packet = event.get("max_packet_size", "?")
            kind_label = "iPhone" if self._bridge_kind == "iphone" else "Android"
            self.status_var.set(f"Collegato: {device}")
            sealed = "cifrato" if event.get("encrypted") else "non cifrato"
            self.bridge_var.set(f"{kind_label} · {sealed}")
            self.link_var.set("Qualità: in misura...")
            self._set_status_dot("ok")
            self._phone_default_model = str(event.get("default_model", ""))
            self._last_link_state = "healthy"
            self._append_log(
                "System",
                f"Collegato a {device} ({kind_label}, {sealed}, pacchetti da {packet} byte)",
            )
            self._refresh_capability_state()
            self._refresh_empty_hint()
            self._refresh_status_line()
            self._refresh_menu_bar_icon_menu()
            return

        if event_type == "pairing_code":
            self._show_pairing_dialog(str(event.get("code", "")), str(event.get("peer", "iPhone")))
            return

        if event_type == "pairing_code_needed":
            self._ask_pairing_code(str(event.get("peer", "")), str(event.get("problem", "")))
            return

        if event_type == "pairing_closed":
            self._close_pairing_dialog()
            return

        if event_type == "paired":
            peer_id = str(event.get("peer_id", ""))
            if peer_id:
                self._paired_bridges[peer_id] = {
                    "key": str(event.get("key", "")),
                    "name": str(event.get("name", "iPhone")),
                    "bridge": str(event.get("bridge", "iphone")),
                }
                self._update_settings({"paired_bridges": self._paired_bridges})
                self._append_log("System", f"Abbinato con {event.get('name', 'iPhone')}: d'ora in poi si collega da solo.")
            return

        if event_type == "hosted_link":
            self._hosted_link_listening = event.get("state") == "listening"
            if not self.connected:
                self._show_idle_status()
            return

        if event_type == "disconnected":
            self.connected = False
            self._bridge_kind = ""
            self._bridge_caps = ()
            self._show_idle_status()
            self._refresh_capability_state()
            self.activity_var.set("")
            self._fail_quick("Telefono scollegato")
            self._clear_all_pending_requests()
            self._append_log("System", "Scollegato")
            self._refresh_menu_bar_icon_menu()
            return

        if event_type == "link_quality":
            rtt = event.get("rtt_ms")
            if isinstance(rtt, int):
                self.link_var.set(f"Qualità: {rtt} ms")
            return

        if event_type == "link_status":
            state = str(event.get("state", "unknown"))
            if state != self._last_link_state:
                self._last_link_state = state
                text = event.get("text")
                if isinstance(text, str) and text:
                    self._append_log("System", text)
            return

        if event_type == "transfer_progress":
            percent = event.get("percent")
            current = event.get("current_packets")
            total = event.get("total_packets")
            request_id = event.get("request_id", "")
            if isinstance(percent, int) and isinstance(current, int) and isinstance(total, int):
                # Update status bar always
                self.activity_var.set(f"Invio {percent}%" if percent < 100 else "")
                if self._quick is not None and self._quick["id"] == request_id:
                    self._quick["touched"] = time.monotonic()
                # Update dedicated progress dialog if this is a container transfer
                if request_id == self._container_transfer_request_id:
                    self._update_transfer_dialog(percent, current, total)
            return

        if event_type == "sent":
            self.activity_var.set("")
            self._on_quick_sent(str(event.get("request_id", "")))
            return

        if event_type == "incoming":
            message = event.get("message", {})
            message_type = message.get("type")
            if message_type == "bridge_info":
                self._on_bridge_info(message)
                return
            message_id = str(message.get("messageId", "")).strip()
            if self._on_quick_message(message):
                return

            target_session = self._pending_request_session.get(message_id, self.active_session_id)

            if message_type == "container_ack":
                chunk_count = message.get("chunkCount", "?")
                container_id = str(message.get("containerId", "")).strip()
                self._close_transfer_dialog(success=True)
                if container_id:
                    self._active_container_id = container_id
                    self._refresh_container_list()
                    self._refresh_context_preview()
                self._library_note(f"Libreria salvata sul telefono ({chunk_count} parti).")
                return

            if message_type == "container_list":
                raw_containers = message.get("containers", [])
                parsed: list[dict[str, Any]] = []
                if isinstance(raw_containers, list):
                    for item in raw_containers:
                        if not isinstance(item, dict):
                            continue
                        cid = str(item.get("id", "")).strip()
                        name = str(item.get("name", "")).strip()
                        if not cid:
                            continue
                        parsed.append(
                            {
                                "id": cid,
                                "name": name or cid,
                                "chunkCount": int(item.get("chunkCount", 0) or 0),
                            }
                        )
                self._remote_containers = parsed
                self._library_note(f"Librerie sul telefono: {len(parsed)}")
                if parsed:
                    self._open_remote_container_picker()
                return

            if message_type == "status":
                state = str(message.get("state", "processing"))
                if target_session == self.active_session_id:
                    self._append_log("Phone", state)
                else:
                    self._append_log("System", f"[Altra chat] {state}")
                lowered = state.strip().lower()
                if message_id and lowered.startswith("canceled"):
                    self._streaming_preview_by_session.pop(target_session, None)
                    self._streaming_thought_by_session.pop(target_session, None)
                    self._clear_pending_request(message_id)
                    if target_session == self.active_session_id:
                        self._render_active_chat()
                return

            if message_type == "partial":
                partial_text = str(message.get("text", ""))
                if partial_text:
                    channel = str(message.get("channel", "answer")).strip().lower()
                    if channel == "thought":
                        self._streaming_thought_by_session[target_session] = partial_text
                    else:
                        self._streaming_preview_by_session[target_session] = partial_text
                    if target_session == self.active_session_id:
                        self._render_active_chat()
                return

            if message_type == "result":
                response_text = str(message.get("text", ""))
                self._streaming_preview_by_session.pop(target_session, None)
                thought_text = str(message.get("thought", "")).strip()
                self._streaming_thought_by_session.pop(target_session, None)
                self.sessions_store.add_message(target_session, "assistant", response_text)
                if thought_text and self.show_thoughts_var.get():
                    self.sessions_store.add_message(target_session, "thought", thought_text)
                if target_session == self.active_session_id:
                    self._render_active_chat()
                else:
                    self._append_log("System", "Risposta arrivata in un'altra chat")
                if message_id:
                    self._clear_pending_request(message_id)
                self._refresh_sessions_list(self.active_session_id)
                return

            if message_type == "error":
                error_text = str(message.get("error", "Unknown error"))
                self._streaming_preview_by_session.pop(target_session, None)
                self._streaming_thought_by_session.pop(target_session, None)
                self.sessions_store.add_message(target_session, "error", error_text)
                if target_session == self.active_session_id:
                    self._append_log("Phone error", error_text)
                else:
                    self._append_log("System", "Errore dal telefono in un'altra chat")
                if message_id:
                    self._clear_pending_request(message_id)
                self._refresh_sessions_list(self.active_session_id)
                return

            self._append_log("Phone", str(message))
            return

        if event_type == "quick_send":
            text = str(event.get("text", "")).strip()
            if not text:
                return
            self.prompt_entry.delete("1.0", tk.END)
            self.prompt_entry.insert("1.0", text)
            if self.connected:
                self.on_send()
            else:
                self._append_log("System", "Domanda rapida copiata nel riquadro (telefono non collegato)")
            return

    def on_window_close(self) -> None:
        if self._close_to_background_on_close:
            self._hide_to_background()
            return
        self.on_close()

    def run(self) -> None:
        self.root.mainloop()


def _self_test(app: DesktopChatApp, target: str) -> None:
    """Used by the build: what the packaged app can really load on this system."""
    import screen_text
    from airbridge_core import Protocol

    result: dict[str, Any] = {"version": APP_VERSION, "protocol": Protocol() is not None, "window": bool(app.root.winfo_exists())}
    if screen_text.available():
        result["reads_text"] = screen_text.self_test()
    result["hotkeys"] = not app.hotkeys.set_base(app._hotkey_names)
    if app._is_macos:
        result["right_click_script"] = Path(__file__).with_name("macos_quick_ask.sh").exists()
    result["activity"] = app._activity
    Path(target).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    app.on_close()


if __name__ == "__main__":
    _lock = system_start.claim_single_run(ensure_runtime_dir())
    if _lock is None:
        sys.exit(0)  # already open: that copy shows its window
    _app = DesktopChatApp()
    if os.environ.get("AIRBRIDGE_SELF_TEST"):
        _app.root.after(4000, lambda: _self_test(_app, os.environ["AIRBRIDGE_SELF_TEST"]))
    _app.run()
