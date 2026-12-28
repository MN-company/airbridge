"""Settings on a single page. Closing the window saves."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog
from typing import Any

import customtkinter as ctk

import system_start
from global_hotkeys import normalize
from quick_flow import CLIPBOARD, CONTEXT_HOTKEYS, DEFAULT_HOTKEYS, QUICK_PROMPT, SHOT, TOGGLE
from ui_common import IS_MACOS, UI_ACCENT, UI_BG, UI_FONT, UI_LINE, UI_MONO, UI_MUTED, UI_PANEL, UI_TEXT

CONNECTION_MODES = {"auto": "Automatico", "iphone": "iPhone", "android": "Android"}
CORNERS = {"bottom_left": "Basso sinistra", "bottom_right": "Basso destra", "top_left": "Alto sinistra", "top_right": "Alto destra"}
SIZES = {"small": "Piccola", "medium": "Media", "large": "Grande"}
STYLES = {False: "Solo testo", True: "Riquadro"}
DURATIONS = {10: "10 s", 20: "20 s", 40: "40 s", 0: "Resta"}
SENDING = {"auto": "Testo se basta", "image": "Sempre l'immagine"}
LEVELS = {"auto": "Decide il modello", "light": "Leggero", "medium": "Medio", "high": "Profondo"}


class SettingsDialog:
    """Mixed into the application class."""

    def on_open_settings(self) -> None:
        if self._settings_dialog is not None:
            self._settings_dialog.lift()
            self._settings_dialog.focus_force()
            return
        self._show_main_window()
        dialog = self._settings_dialog = ctk.CTkToplevel(self.root, fg_color=UI_BG)
        dialog.title("Impostazioni")
        dialog.geometry("560x680")
        dialog.minsize(520, 420)
        dialog.transient(self.root)
        dialog.protocol("WM_DELETE_WINDOW", self._close_settings_dialog)
        dialog.bind("<Escape>", lambda _e: self._close_settings_dialog())
        page = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        page.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self._choices: dict[str, tuple[tk.StringVar, dict[Any, str]]] = {}

        self._heading(page, "Telefono")
        self._choice(page, "Tipo", "mode", CONNECTION_MODES, self._connection_mode, segmented=True)
        self._iphone_help(page)
        self._paired_frame = ctk.CTkFrame(page, fg_color="transparent")
        self._paired_frame.pack(fill=tk.X, padx=16)
        self._render_paired()

        self._heading(page, "Risposta rapida")
        self._choice(page, "Posizione", "corner", CORNERS, self.quick.corner)
        self._choice(page, "Dimensione", "size", SIZES, self.quick.size, segmented=True)
        self._choice(page, "Aspetto", "style", STYLES, self.quick.boxed, segmented=True)
        self._choice(page, "Sparisce dopo", "seconds", DURATIONS, self.quick.seconds, segmented=True)
        self._choice(page, "Invia", "send", SENDING, self._quick_send, segmented=True)
        self._quick_prompt_box = self._text_area(page, "Istruzione (vuota = quella predefinita)", "" if self._quick_prompt == QUICK_PROMPT else self._quick_prompt)

        self._heading(page, "Scorciatoie", "Funzionano da qualunque programma.")
        self._hotkey_vars = {
            name: self._field(page, label, self._hotkey_names[name])
            for name, label in ((SHOT, "Schermata"), (CLIPBOARD, "Appunti"), (TOGGLE, "Mostra / nascondi"))
        }
        keys = CONTEXT_HOTKEYS
        self._note(
            page,
            f"Mentre la risposta è visibile: Esc chiude, {keys['quick_details']} spiega, "
            f"{keys['quick_retry']} riprova inviando l'immagine, {keys['quick_ask']} continua con una domanda.",
        )

        self._heading(page, "Intelligenza artificiale")
        self._choice(page, "Modello", "model", {m: m for m in self._model_options}, self.model_var.get())
        self._choice(page, "Ragionamento", "level", LEVELS, self._thinking_level)
        self._switch(page, "Mostra il ragionamento nella chat", self.show_thoughts_var)
        self._instructions_box = self._text_area(page, "Istruzioni fisse per la chat", self.system_instructions_var.get())

        self._heading(page, "Programma")
        self._flags = {
            "start_hidden": tk.BooleanVar(value=self._start_hidden),
            "close_to_background_on_close": tk.BooleanVar(value=self._close_to_background_on_close),
            "menu_bar_mode_enabled": tk.BooleanVar(value=self._menu_bar_mode_enabled),
            "hide_dock_icon_enabled": tk.BooleanVar(value=self._hide_dock_icon_enabled),
            "auto_check_updates": tk.BooleanVar(value=self._auto_check_updates),
        }
        if system_start.packaged():
            self._flags["open_at_login"] = tk.BooleanVar(value=system_start.opens_at_login())
            self._switch(page, "Apri all'accensione del computer", self._flags["open_at_login"])
        self._switch(page, "Avvia senza aprire la finestra", self._flags["start_hidden"])
        self._switch(page, "La X nasconde la finestra, il programma resta attivo", self._flags["close_to_background_on_close"])
        self._switch(page, "Icona nella barra dei menu" if IS_MACOS else "Icona vicino all'orologio", self._flags["menu_bar_mode_enabled"])
        if IS_MACOS:
            self._switch(page, "Nascondi l'icona dal Dock", self._flags["hide_dock_icon_enabled"])
        self._switch(page, "Controlla gli aggiornamenti", self._flags["auto_check_updates"])
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill=tk.X, padx=16, pady=8)
        self._ghost_button(row, "Aggiorna ora", lambda: self.on_check_updates(background=False), width=110).pack(side=tk.LEFT, padx=(0, 6))
        if IS_MACOS:
            self._ghost_button(row, "Permessi del Mac", lambda: self._show_permissions_onboarding(), width=130).pack(side=tk.LEFT)

        self._heading(page, "Attività", f"AirBridge {self.version}. Qui trovi anche i tempi delle risposte rapide.")
        log = ctk.CTkTextbox(page, height=130, font=(UI_MONO, 11), fg_color=UI_PANEL, text_color=UI_MUTED, wrap=tk.WORD)
        log.pack(fill=tk.X, padx=16, pady=(0, 14))
        log.insert("1.0", "\n".join(self._activity) or "Ancora niente.")
        log.see(tk.END)
        log.configure(state="disabled")
        dialog.after(120, dialog.lift)

    # ── Pieces ────────────────────────────────────────────────────────────

    def _row(self, parent: Any, label: str) -> ctk.CTkFrame:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill=tk.X, padx=16, pady=4)
        ctk.CTkLabel(row, text=label, width=140, anchor="w", font=(UI_FONT, 13), text_color=UI_TEXT).pack(side=tk.LEFT)
        return row

    def _choice(self, parent: Any, label: str, name: str, options: dict[Any, str], value: Any, segmented: bool = False) -> None:
        var = tk.StringVar(value=options.get(value, next(iter(options.values()))))
        self._choices[name] = (var, options)
        row = self._row(parent, label)
        if segmented:
            ctk.CTkSegmentedButton(
                row, values=list(options.values()), variable=var, font=(UI_FONT, 12), selected_color=UI_ACCENT, fg_color=UI_PANEL,
                unselected_color=UI_PANEL,
            ).pack(side=tk.LEFT)
        else:
            ctk.CTkOptionMenu(
                row, values=list(options.values()), variable=var, font=(UI_FONT, 12), fg_color=UI_PANEL, button_color=UI_PANEL,
                button_hover_color=UI_LINE, width=230,
            ).pack(side=tk.LEFT)

    def _chosen(self, name: str) -> Any:
        var, options = self._choices[name]
        return next(key for key, label in options.items() if label == var.get())

    def _field(self, parent: Any, label: str, value: str) -> tk.StringVar:
        var = tk.StringVar(value=value)
        ctk.CTkEntry(self._row(parent, label), textvariable=var, width=230, fg_color=UI_PANEL, border_width=0, font=(UI_FONT, 12)).pack(side=tk.LEFT)
        return var

    def _switch(self, parent: Any, label: str, var: tk.BooleanVar) -> None:
        ctk.CTkSwitch(parent, text=label, variable=var, font=(UI_FONT, 13), text_color=UI_TEXT, progress_color=UI_ACCENT).pack(anchor=tk.W, padx=16, pady=4)

    def _note(self, parent: Any, text: str) -> None:
        ctk.CTkLabel(parent, text=text, font=(UI_FONT, 11), text_color=UI_MUTED, wraplength=490, justify=tk.LEFT).pack(anchor=tk.W, padx=16, pady=(2, 4))

    def _text_area(self, parent: Any, label: str, value: str) -> ctk.CTkTextbox:
        self._note(parent, label)
        box = ctk.CTkTextbox(parent, height=64, font=(UI_FONT, 12), fg_color=UI_PANEL, text_color=UI_TEXT, wrap=tk.WORD)
        box.pack(fill=tk.X, padx=16, pady=(0, 4))
        box.insert("1.0", value)
        return box

    def _iphone_help(self, parent: Any) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill=tk.X, padx=16, pady=6)
        qr = self._bridge_qr_image(104)
        if qr is not None:
            ctk.CTkLabel(row, text="", image=qr).pack(side=tk.LEFT, padx=(0, 12))
        side = ctk.CTkFrame(row, fg_color="transparent")
        side.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ctk.CTkLabel(
            side, text="iPhone: apri questo indirizzo in Bluefy, incolla la\nchiave API, tocca Collega e scrivi il codice.",
            font=(UI_FONT, 12), text_color=UI_TEXT, justify=tk.LEFT,
        ).pack(anchor=tk.W)
        url = ctk.CTkEntry(side, font=(UI_MONO, 11), fg_color=UI_PANEL, border_width=0)
        url.insert(0, self.bridge_page_url)
        url.configure(state="readonly")
        url.pack(fill=tk.X, pady=4)
        ctk.CTkLabel(
            side, text="La chiave resta sul telefono. Con l'iPhone i messaggi\nsono cifrati da un capo all'altro.", font=(UI_FONT, 11),
            text_color=UI_MUTED, justify=tk.LEFT,
        ).pack(anchor=tk.W)

    def _render_paired(self) -> None:
        frame = self._paired_frame
        for child in frame.winfo_children():
            child.destroy()

        def add(label: str, forget: Any) -> None:
            row = ctk.CTkFrame(frame, fg_color="transparent")
            row.pack(fill=tk.X, pady=2)
            ctk.CTkLabel(row, text=label, font=(UI_FONT, 12), text_color=UI_TEXT).pack(side=tk.LEFT)
            self._ghost_button(row, "Dimentica", lambda: (forget(), self._render_paired()), width=84, height=26).pack(side=tk.RIGHT)

        for peer_id, info in list(self._paired_bridges.items()):
            add(f"iPhone · {info.get('name', 'iPhone')}", lambda p=peer_id: self._forget_paired(p))
        for address in list(self._known_addresses):
            add(f"Android · {address}", lambda a=address: self._forget_address(a))

    def _forget_paired(self, peer_id: str) -> None:
        self._paired_bridges.pop(peer_id, None)
        self.client.forget_bridge(peer_id)
        self._update_settings({"paired_bridges": self._paired_bridges})

    def _forget_address(self, address: str) -> None:
        self._known_addresses = [a for a in self._known_addresses if a != address]
        patch: dict[str, Any] = {"known_addresses": self._known_addresses}
        if self._last_connected_address == address:
            self._last_connected_address = None
            patch["last_connected_address"] = ""
        self._update_settings(patch)
        self.client.forget_address(address)

    # ── Save ──────────────────────────────────────────────────────────────

    def _close_settings_dialog(self) -> None:
        dialog, self._settings_dialog = self._settings_dialog, None
        if dialog is None:
            return
        try:
            self._apply_settings()
        finally:
            dialog.destroy()

    def _apply_settings(self) -> None:
        at_login = self._flags.pop("open_at_login", None)
        if at_login is not None and at_login.get() != system_start.opens_at_login():
            try:
                system_start.set_open_at_login(at_login.get())
            except OSError as exc:
                self._append_log("Error", f"Apertura all'accensione non impostata: {exc}")
        self._quick_send = self._chosen("send")
        self._quick_prompt = self._quick_prompt_box.get("1.0", tk.END).strip() or QUICK_PROMPT
        self._thinking_level = self._chosen("level")
        self.system_instructions_var.set(self._instructions_box.get("1.0", tk.END).strip())
        self.quick.configure(self._chosen("corner"), self._chosen("size"), self._chosen("style"), self._chosen("seconds"))
        wanted = {name: normalize(var.get(), DEFAULT_HOTKEYS[name]) for name, var in self._hotkey_vars.items()}
        if len(set(wanted.values()) | set(CONTEXT_HOTKEYS.values())) == len(wanted) + len(CONTEXT_HOTKEYS):
            self._hotkey_names = wanted
        else:
            self._append_log("Error", "Due scorciatoie uguali: ho tenuto quelle di prima.")
        for name, var in self._flags.items():
            setattr(self, f"_{name}", bool(var.get()))
        mode = self._chosen("mode")
        if mode != self._connection_mode:
            self._connection_mode = mode
            self.client.set_mode(mode)
            if not self.connected:
                self._show_idle_status()
        self._update_settings(self._current_settings())
        self._set_active_model(self._chosen("model"))
        self._apply_hotkeys()
        if not self._menu_bar_mode_enabled:
            self._stop_menu_bar_icon()
        self._apply_macos_activation_policy()
        self._refresh_context_preview()
        self._refresh_empty_hint()

    def _current_settings(self) -> dict[str, Any]:
        return {
            "connection_mode": self._connection_mode,
            "system_instructions": self.system_instructions_var.get(),
            "pinned_pdf_paths": self.pinned_pdf_paths,
            "quick_corner": self.quick.corner,
            "quick_size": self.quick.size,
            "quick_boxed": self.quick.boxed,
            "quick_seconds": self.quick.seconds,
            "quick_send": self._quick_send,
            "quick_prompt": "" if self._quick_prompt == QUICK_PROMPT else self._quick_prompt,
            "hotkey_shot_ask": self._hotkey_names[SHOT],
            "hotkey_clipboard": self._hotkey_names[CLIPBOARD],
            "hotkey_toggle_overlay": self._hotkey_names[TOGGLE],
            "start_hidden": self._start_hidden,
            "auto_check_updates": self._auto_check_updates,
            "close_to_background_on_close": self._close_to_background_on_close,
            "menu_bar_mode_enabled": self._menu_bar_mode_enabled,
            "hide_dock_icon_enabled": self._hide_dock_icon_enabled,
            "default_model": self._default_model,
            "web_search_enabled": self.web_search_enabled.get(),
            "thinking_enabled": self.thinking_enabled.get(),
            "thinking_level": self._thinking_level,
            "show_thoughts": self.show_thoughts_var.get(),
        }

    # ── Always attached PDFs (documents window) ───────────────────────────

    def _refresh_pinned_list(self) -> None:
        self._pinned_list.delete(0, tk.END)
        for path in self.pinned_pdf_paths:
            self._pinned_list.insert(tk.END, path.replace("\\", "/").split("/")[-1])

    def _on_add_pinned_pdf(self) -> None:
        for path in filedialog.askopenfilenames(parent=self._library_window, title="Scegli i PDF", filetypes=[("PDF", "*.pdf")]):
            if path not in self.pinned_pdf_paths:
                self.pinned_pdf_paths.append(path)
        self._pinned_changed()

    def _on_remove_pinned_pdf(self) -> None:
        for index in reversed(self._pinned_list.curselection()):
            del self.pinned_pdf_paths[index]
        self._pinned_changed()

    def _pinned_changed(self) -> None:
        self._update_settings({"pinned_pdf_paths": self.pinned_pdf_paths})
        self._refresh_pinned_list()
        self._refresh_context_preview()
