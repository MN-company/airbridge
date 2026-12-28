"""The main window: the conversation and one line to write in.

Everything else is one click away: chats in a side panel, the rest in a menu.
"""
from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from ui_common import (
    IS_MACOS, PHONE_MODEL, UI_ACCENT, UI_ACCENT_HOVER, UI_BG, UI_ERR, UI_FONT, UI_LINE, UI_MONO, UI_MUTED, UI_OK,
    UI_PANEL, UI_TEXT, UI_WARN,
)


class MainWindow:
    """Mixed into the application class."""

    def _build_ui(self) -> None:
        self.root.configure(fg_color=UI_BG)
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(1, weight=1)
        self.model_var = tk.StringVar(value=PHONE_MODEL)
        self.status_var = tk.StringVar(value="Non collegato")
        self.bridge_var = tk.StringVar(value="")
        self.link_var = tk.StringVar(value="")
        self.activity_var = tk.StringVar(value="")
        self.phone_hint_var = tk.StringVar(value="")
        self.on_top_var = tk.BooleanVar(value=False)

        # Top line: chats, title, state of the phone, menu
        top = ctk.CTkFrame(self.root, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 4))
        top.columnconfigure(1, weight=1)
        self._icon_button(top, "☰", self._toggle_sidebar).grid(row=0, column=0)
        self._title_label = ctk.CTkLabel(top, text="", font=(UI_FONT, 13), text_color=UI_MUTED, anchor="w")
        self._title_label.grid(row=0, column=1, sticky="ew", padx=8)
        self._status_dot = ctk.CTkLabel(top, text="●", text_color=UI_MUTED, font=(UI_FONT, 11), width=14)
        self._status_dot.grid(row=0, column=2, padx=(0, 4))
        self._status_label = ctk.CTkLabel(top, text="", font=(UI_FONT, 12), text_color=UI_MUTED)
        self._status_label.grid(row=0, column=3, padx=(0, 6))
        self._menu_button = self._icon_button(top, "⋯", self._open_menu)
        self._menu_button.grid(row=0, column=4)
        for var in (self.status_var, self.model_var, self.activity_var):
            var.trace_add("write", lambda *_: self._refresh_status_line())

        self._build_sidebar()

        area = ctk.CTkFrame(self.root, fg_color="transparent")
        area.grid(row=1, column=1, sticky="nsew", padx=14, pady=(0, 12))
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        self.chat_log = ctk.CTkTextbox(
            area, wrap=tk.WORD, state="disabled", fg_color="transparent", text_color=UI_TEXT, font=(UI_FONT, 14)
        )
        self.chat_log.grid(row=0, column=0, sticky="nsew")
        self._configure_chat_tags()
        self._empty_label = ctk.CTkLabel(area, text="", font=(UI_FONT, 13), text_color=UI_MUTED, justify=tk.CENTER, wraplength=360)

        self.context_preview_var = tk.StringVar(value="")
        self.chips_frame = ctk.CTkFrame(area, fg_color="transparent", height=1)

        composer = ctk.CTkFrame(area, fg_color=UI_PANEL, corner_radius=16, border_width=1, border_color=UI_LINE)
        composer.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        composer.columnconfigure(1, weight=1)
        self._attach_button = self._icon_button(composer, "+", self._open_attach_menu)
        self._attach_button.grid(row=0, column=0, sticky="s", padx=(6, 0), pady=6)
        self.prompt_entry = ctk.CTkTextbox(
            composer, height=36, wrap=tk.WORD, fg_color="transparent", text_color=UI_TEXT, font=(UI_FONT, 14),
            activate_scrollbars=False,
        )
        self.prompt_entry.grid(row=0, column=1, sticky="ew", padx=4, pady=6)
        self.prompt_entry.bind("<Return>", self._on_prompt_return)
        self.prompt_entry.bind("<KeyRelease>", self._adjust_input_height)
        self.send_btn = ctk.CTkButton(
            composer, text="↑", width=34, height=34, corner_radius=17, font=(UI_FONT, 16, "bold"), fg_color=UI_ACCENT,
            hover_color=UI_ACCENT_HOVER, text_color="white", command=self.on_send,
        )
        self.send_btn.grid(row=0, column=2, sticky="s", padx=(0, 7), pady=7)

        self._build_library_window()
        self._build_android_window()
        self._bind_keyboard_shortcuts()

    def _build_sidebar(self) -> None:
        self.sidebar_frame = ctk.CTkFrame(self.root, width=230, fg_color=UI_PANEL, corner_radius=12)
        self.sidebar_frame.grid_propagate(False)
        self.sidebar_frame.pack_propagate(False)
        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(
            self.sidebar_frame, textvariable=self.search_var, height=30, font=(UI_FONT, 12), fg_color=UI_BG, border_width=0
        )
        self.search_entry.pack(fill=tk.X, padx=10, pady=10)
        self.search_entry.bind("<KeyRelease>", lambda _e: self._refresh_sessions_list(self.active_session_id))
        self.chats_list = self._listbox(self.sidebar_frame)
        self.chats_list.pack(fill=tk.BOTH, expand=True, padx=8)
        self.chats_list.bind("<<ListboxSelect>>", self._on_session_selected)
        row = ctk.CTkFrame(self.sidebar_frame, fg_color="transparent")
        row.pack(fill=tk.X, padx=8, pady=8)
        self._ghost_button(row, "Nuova", self.on_new_chat, width=62).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 4))
        self._ghost_button(row, "Rinomina", self.on_rename_chat, width=70).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 4))
        self._ghost_button(row, "Elimina", self.on_delete_chat, width=62).pack(side=tk.LEFT, expand=True, fill=tk.X)

    def _toggle_sidebar(self) -> None:
        if self.sidebar_frame.winfo_manager():
            self.sidebar_frame.grid_remove()
        else:
            self.sidebar_frame.grid(row=1, column=0, sticky="ns", padx=(12, 0), pady=(0, 12))

    # ── Menus ─────────────────────────────────────────────────────────────

    def _build_menu(self) -> tk.Menu:
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label="Nuova chat", command=self.on_new_chat)
        menu.add_command(label="Svuota questa chat", command=self.on_clear_memory)
        menu.add_separator()
        models = tk.Menu(menu, tearoff=False)
        for model in self._model_options:
            models.add_radiobutton(label=model, value=model, variable=self.model_var, command=lambda m=model: self._set_active_model(m))
        menu.add_cascade(label="Modello", menu=models)
        menu.add_checkbutton(
            label="Ricerca web", variable=self.web_search_enabled,
            command=lambda: self._set_web_search_enabled(self.web_search_enabled.get()),
        )
        menu.add_checkbutton(
            label="Ragionamento", variable=self.thinking_enabled,
            command=lambda: self._set_thinking_enabled(self.thinking_enabled.get()),
        )
        menu.add_separator()
        menu.add_command(label="Documenti…", command=lambda: self._show_window(self._library_window))
        if self._connection_mode != "iphone":
            menu.add_command(label="Telefono Android…", command=lambda: self._show_window(self._android_window))
        if self.connected:
            menu.add_command(label="Scollega il telefono", command=self.on_disconnect)
        menu.add_separator()
        menu.add_checkbutton(
            label="Sempre in primo piano", variable=self.on_top_var,
            command=lambda: self.root.attributes("-topmost", self.on_top_var.get()),
        )
        menu.add_command(label="Impostazioni…", command=self.on_open_settings)
        menu.add_command(label="Esci", command=self.on_close)
        return menu

    def _popup(self, menu: tk.Menu, button: Any, above: bool = False) -> None:
        y = button.winfo_rooty() - (menu.winfo_reqheight() if above else -button.winfo_height())
        try:
            menu.tk_popup(button.winfo_rootx(), max(0, y))
        finally:
            menu.grab_release()

    def _open_menu(self) -> None:
        self._popup(self._build_menu(), self._menu_button)

    def _open_attach_menu(self) -> None:
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label="Schermata", command=self.on_quick_screenshot)
        menu.add_command(label="Immagine…", command=self.on_attach_image)
        menu.add_command(label="PDF…", command=self.on_add_pdf)
        menu.add_command(label="Incolla e invia gli appunti", command=self.on_clipboard_send)
        self._popup(menu, self._attach_button, above=True)

    # ── Secondary windows ─────────────────────────────────────────────────

    def _side_window(self, title: str) -> tk.Toplevel:
        window = tk.Toplevel(self.root, bg=UI_BG)
        window.withdraw()
        window.title(title)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", window.withdraw)
        window.bind("<Escape>", lambda _e: window.withdraw())
        return window

    def _show_window(self, window: tk.Toplevel) -> None:
        window.deiconify()
        window.lift()
        window.focus_force()

    def _build_library_window(self) -> None:
        window = self._library_window = self._side_window("Documenti")
        self._heading(window, "PDF sempre allegati", "Usati in ogni domanda della chat.")
        self._pinned_list = self._listbox(window, height=4)
        self._pinned_list.pack(fill=tk.X, padx=16)
        self._button_row(window, [("Aggiungi…", self._on_add_pinned_pdf), ("Rimuovi", self._on_remove_pinned_pdf)])
        self._refresh_pinned_list()

        self._heading(window, "Librerie", "Raccolte di PDF conservate sul telefono. Solo con l'app Android.")
        self.container_list = self._listbox(window, height=4)
        self.container_list.pack(fill=tk.X, padx=16)
        self.container_list.bind("<<ListboxSelect>>", self._on_container_list_click)
        self.container_list.bind("<Double-Button-1>", self._on_activate_container)
        self._kb_active_label = ctk.CTkLabel(window, text="", font=(UI_FONT, 11), text_color=UI_MUTED)
        self._kb_active_label.pack(anchor=tk.W, padx=16)
        self._button_row(window, [("Nuova…", self._on_create_container), ("Aggiungi PDF…", self._on_add_pdf_to_container),
                                  ("Elimina", self._on_delete_container)], last=False)
        self._button_row(window, [("Usa / non usare", self._on_activate_container), ("Invia al telefono", self._on_upload_container),
                                  ("Prendi dal telefono", self._on_sync_remote_containers)])
        self._library_note_var = tk.StringVar(value="")
        ctk.CTkLabel(
            window, textvariable=self._library_note_var, font=(UI_FONT, 11), text_color=UI_MUTED, wraplength=440, justify=tk.LEFT
        ).pack(anchor=tk.W, padx=16, pady=(0, 12))
        self._refresh_container_list()

    def _build_android_window(self) -> None:
        window = self._android_window = self._side_window("Telefono Android")
        self._heading(window, "Telefoni trovati", "Un telefono già usato si collega da solo.")
        self.devices_list = self._listbox(window, height=4)
        self.devices_list.pack(fill=tk.X, padx=16)
        for sequence in ("<Return>", "<KP_Enter>", "<Double-Button-1>"):
            self.devices_list.bind(sequence, self._on_devices_list_activate)
        ctk.CTkLabel(
            window, textvariable=self.phone_hint_var, font=(UI_FONT, 11), text_color=UI_MUTED, wraplength=380, justify=tk.LEFT
        ).pack(anchor=tk.W, padx=16, pady=(6, 0))
        self._button_row(window, [("Cerca", self.on_scan), ("Collega", self.on_connect), ("Scollega", self.on_disconnect)])

    def _heading(self, parent: Any, title: str, note: str = "") -> None:
        ctk.CTkLabel(parent, text=title, font=(UI_FONT, 14, "bold"), text_color=UI_TEXT).pack(anchor=tk.W, padx=16, pady=(14, 0))
        if note:
            ctk.CTkLabel(
                parent, text=note, font=(UI_FONT, 11), text_color=UI_MUTED, wraplength=460, justify=tk.LEFT
            ).pack(anchor=tk.W, padx=16, pady=(0, 4))

    def _button_row(self, parent: Any, entries: list[tuple[str, Any]], last: bool = True) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill=tk.X, padx=16, pady=(6, 14 if last else 0))
        for label, command in entries:
            self._ghost_button(row, label, command, width=126).pack(side=tk.LEFT, padx=(0, 6))

    def _listbox(self, parent: Any, height: int = 10) -> tk.Listbox:
        return tk.Listbox(
            parent, height=height, width=48 if height < 10 else 20, bg=UI_PANEL, fg=UI_TEXT, selectbackground=UI_ACCENT,
            selectforeground="white", activestyle=tk.NONE, borderwidth=0, highlightthickness=0, font=(UI_FONT, 12),
            exportselection=False,
        )

    def _icon_button(self, parent: Any, text: str, command: Any) -> ctk.CTkButton:
        return ctk.CTkButton(
            parent, text=text, command=command, width=34, height=34, corner_radius=17, fg_color="transparent",
            hover_color=UI_LINE, text_color=UI_TEXT, font=(UI_FONT, 18),
        )

    def _ghost_button(self, parent: Any, text: str, command: Any, width: int = 90, height: int = 30) -> ctk.CTkButton:
        return ctk.CTkButton(
            parent, text=text, command=command, width=width, height=height, fg_color="transparent", border_width=1,
            border_color=UI_LINE, hover_color=UI_LINE, text_color=UI_TEXT, font=(UI_FONT, 12),
        )

    # ── State ─────────────────────────────────────────────────────────────

    def _set_status_dot(self, state: str) -> None:
        self._status_dot.configure(text_color={"ok": UI_OK, "wait": UI_WARN, "error": UI_ERR}.get(state, UI_MUTED))

    def _refresh_status_line(self) -> None:
        """What is happening now, otherwise which model answers, otherwise the phone state."""
        text = self.activity_var.get()
        if not text and self.connected:
            model = self.model_var.get()
            text = (self._phone_default_model if model == PHONE_MODEL else model).split("/")[-1] or "Collegato"
        self._status_label.configure(text=(text or self.status_var.get())[:60])

    def _refresh_empty_hint(self) -> None:
        if self.chat_log._textbox.index("end-1c") != "1.0":
            self._empty_label.place_forget()
            return
        if self.connected:
            text = f"Scrivi qui sotto, oppure premi {self._hotkey_names['hotkey_overlay']} per chiedere di qualcosa sullo schermo."
        else:
            text = self.phone_hint_var.get() or "Collega il telefono per iniziare."
        self._empty_label.configure(text=text)
        self._empty_label.place(relx=0.5, rely=0.42, anchor="center")

    def _refresh_title(self) -> None:
        for session in self.sessions_store.list_sessions():
            if session["id"] == self.active_session_id:
                self._title_label.configure(text=str(session["title"])[:60])

    def _refresh_stop_button(self) -> None:
        busy = self._latest_pending_request_for_session(self.active_session_id) is not None
        self.send_btn.configure(text="■" if busy else "↑", command=self.on_stop_active_request if busy else self.on_send)

    def _bind_keyboard_shortcuts(self) -> None:
        command = "Command" if IS_MACOS else "Control"
        for key, action in (
            ("n", self.on_new_chat), ("k", self._focus_search), ("f", self._focus_search), ("comma", self.on_open_settings),
        ):
            self.root.bind(f"<{command}-{key}>", lambda _e, run=action: (run(), "break")[1])
        self.root.bind("<Escape>", self._on_escape)

    def _focus_search(self) -> None:
        if not self.sidebar_frame.winfo_manager():
            self._toggle_sidebar()
        self.search_entry.focus_set()

    def _on_escape(self, _event: Any = None) -> str:
        if self.quick.visible:
            self.on_quick_close()
        elif self.sidebar_frame.winfo_manager():
            self._toggle_sidebar()
            self.prompt_entry.focus_set()
        return "break"

    def _adjust_input_height(self, _event: Any = None) -> None:
        lines = self.prompt_entry._textbox.count("1.0", "end-1c", "displaylines")
        count = (lines[0] if isinstance(lines, tuple) else lines) or 0
        self.prompt_entry.configure(height=min(180, 36 + 20 * max(0, int(count))))

    def _configure_chat_tags(self) -> None:
        box = self.chat_log._textbox

        def font(family: str, size: int, *style: str) -> tuple:
            return self.chat_log._apply_font_scaling((family, size, *style))  # same units as the body text

        role = font(UI_FONT, 11, "bold")
        for name, colour, text_colour, background in (
            ("you", "#8ab4ff", UI_TEXT, UI_PANEL),
            ("assistant", UI_MUTED, UI_TEXT, UI_BG),
            ("thought", UI_MUTED, UI_MUTED, UI_BG),
            ("phone", UI_MUTED, UI_MUTED, UI_BG),
            ("system", UI_MUTED, UI_MUTED, UI_BG),
            ("error", UI_ERR, UI_ERR, UI_BG),
        ):
            box.tag_configure(f"role_{name}", foreground=colour, font=role, spacing1=14, spacing3=2, lmargin1=8, lmargin2=8)
            box.tag_configure(
                f"msg_{name}", foreground=text_colour, background=background, lmargin1=8, lmargin2=8, rmargin=8, spacing2=2
            )
        for level, size in (("md_h1", 18), ("md_h2", 16), ("md_h3", 15)):
            box.tag_configure(level, font=font(UI_FONT, size, "bold"), spacing1=8)
        box.tag_configure("md_bold", font=font(UI_FONT, 14, "bold"))
        box.tag_configure("md_inline_code", font=font(UI_MONO, 13), background=UI_PANEL, foreground="#a6c8ff")
        box.tag_configure("md_code_block", font=font(UI_MONO, 13), background=UI_PANEL, foreground=UI_TEXT)
        box.tag_configure("md_link", foreground="#8ab4ff", underline=True)
