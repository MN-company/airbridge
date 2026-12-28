"""The small answer in a corner of the screen.

Rules it follows, because its whole point is not to distract:
- it never takes the keyboard from the program in use;
- while waiting it shows three dots, nothing else;
- it shows the first line of the answer; the rest only on request;
- it goes away by itself, or with Esc.
"""
from __future__ import annotations

import ctypes
import platform
import re
import subprocess
import tempfile
import tkinter as tk
from pathlib import Path
from typing import Any, Callable

SIZES = {"small": (300, 13), "medium": (380, 15), "large": (480, 18)}
CORNERS = ("bottom_left", "bottom_right", "top_left", "top_right")
WAITING = "• • •"
MAX_HEIGHT = 420
SHORT_LIMIT = 220
BUSY = 22  # spread of the greys behind the answer: text and pictures are well above, plain colours below
WINDOW_TITLE = "airbridge-quick"
_LABEL = re.compile(r"^(risposta|answer|short answer|risposta breve)\s*[:\-–]\s*", re.IGNORECASE)


def split_answer(text: str) -> tuple[str, str]:
    """(first line, everything else), without markdown decoration."""
    lines = [plain(line) for line in text.strip().splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    if not lines:
        return "", ""
    first = _LABEL.sub("", lines[0]).strip()
    rest = lines[1:]
    if not first or (lines[0].rstrip(":").lower() in ("risposta", "answer") and rest):
        while rest and not rest[0]:
            rest.pop(0)
        if not rest:
            return lines[0], ""
        first, rest = rest[0], rest[1:]
    details = "\n".join(rest).strip()
    if len(first) > SHORT_LIMIT:
        cut = first.rfind(" ", 0, SHORT_LIMIT)
        cut = cut if cut > 0 else SHORT_LIMIT
        details = "…" + first[cut:].rstrip() + ("\n\n" + details if details else "")
        first = first[:cut] + "…"
    return first, details


def plain(line: str) -> str:
    line = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", line.strip())
    line = re.sub(r"^#{1,6}\s+", "", line)
    return line.replace("**", "").replace("`", "").strip()


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    """Usable rectangle (no taskbar, Dock or menu bar) of the screen with the pointer."""
    system = platform.system()
    try:
        if system == "Windows":
            from ctypes import wintypes

            class Info(ctypes.Structure):
                _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

            user32 = ctypes.WinDLL("user32")
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(Info)]
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            info = Info(size=ctypes.sizeof(Info))
            if user32.GetMonitorInfoW(user32.MonitorFromPoint(point, 2), ctypes.byref(info)):
                r = info.work
                return r.left, r.top, r.right, r.bottom
        if system == "Darwin":
            from AppKit import NSEvent, NSScreen

            screens = NSScreen.screens()
            mouse = NSEvent.mouseLocation()
            main_height = screens[0].frame().size.height
            for screen in screens:
                f = screen.frame()
                if f.origin.x <= mouse.x <= f.origin.x + f.size.width and f.origin.y <= mouse.y <= f.origin.y + f.size.height:
                    v = screen.visibleFrame()
                    top = main_height - (v.origin.y + v.size.height)  # AppKit counts from the bottom
                    return int(v.origin.x), int(top), int(v.origin.x + v.size.width), int(top + v.size.height)
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def corner_position(area: tuple[int, int, int, int], corner: str, width: int, height: int, margin: int = 14) -> tuple[int, int]:
    left, top, right, bottom = area
    x = left + margin if "left" in corner else right - width - margin
    y = top + margin if "top" in corner else bottom - height - margin
    return max(left, x), max(top, y)


def look_behind(rect: tuple[int, int, int, int]) -> tuple[bool, bool] | None:
    """(dark, busy) for that part of the screen, to keep the answer readable."""
    try:
        from PIL import Image, ImageGrab, ImageStat

        left, top, right, bottom = rect
        if platform.system() == "Darwin":
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "corner.png"
                subprocess.run(
                    ["screencapture", "-x", f"-R{left},{top},{right - left},{bottom - top}", str(target)],
                    check=True, capture_output=True, timeout=4,
                )
                with Image.open(target) as image:
                    grey = image.convert("L")
        else:
            grey = ImageGrab.grab(bbox=rect, all_screens=platform.system() == "Windows").convert("L")
        stat = ImageStat.Stat(grey)
        return stat.mean[0] < 128, stat.stddev[0] > BUSY
    except Exception:
        return None


def frontmost_app() -> Any:
    """Remember who has the keyboard, to give it back with `restore_app`."""
    try:
        if platform.system() == "Windows":
            return ctypes.WinDLL("user32").GetForegroundWindow()
        if platform.system() == "Darwin":
            from AppKit import NSWorkspace

            return NSWorkspace.sharedWorkspace().frontmostApplication()
    except Exception:
        pass
    return None


def restore_app(app: Any) -> None:
    if not app:
        return
    try:
        if platform.system() == "Windows":
            ctypes.WinDLL("user32").SetForegroundWindow(app)
        elif platform.system() == "Darwin":
            app.activateWithOptions_(2)
    except Exception:
        pass


class QuickReply:
    def __init__(self, root: tk.Misc, on_visible: Callable[[bool], None]) -> None:
        self.root = root
        self.on_visible = on_visible
        self.corner, self.size, self.boxed, self.seconds = "bottom_left", "medium", False, 20
        self.dark_background = True
        self.busy_background = False
        self.details_open = False
        self.short, self.details = "", ""
        self._final = False
        self._muted = False  # hidden by the user: keep the text, draw nothing
        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._item = 0
        self._timer: str | None = None
        self._ask: tk.Toplevel | None = None
        self._shown = False
        # On macOS mapping a window activates the program, whatever its style.
        # So there it is created once, at start, and then only made (in)visible.
        self._keep = platform.system() == "Darwin"
        if self._keep:
            self._create()
            self._conceal()
            self._window.deiconify()

    # ── State ─────────────────────────────────────────────────────────────

    @property
    def visible(self) -> bool:
        return self._shown

    @property
    def _box(self) -> bool:
        """Bare text cannot be read over other text."""
        return self.boxed or self.busy_background

    def configure(self, corner: str, size: str, boxed: bool, seconds: int) -> None:
        self.corner = corner if corner in CORNERS else "bottom_left"
        self.size = size if size in SIZES else "medium"
        self.boxed, self.seconds = bool(boxed), max(0, int(seconds))
        self.restyle()

    def restyle(self) -> None:
        if self.visible:
            self._remove()
            self._render()

    def waiting(self) -> None:
        self.short, self.details, self.details_open, self._final = WAITING, "", False, False
        self._muted = False
        self._render()

    def update(self, text: str) -> None:
        """More of the answer arrived."""
        short, details = split_answer(text)
        if short and (short, details) != (self.short, self.details):
            changed = short != self.short or self.details_open
            self.short, self.details, self._final = short, details, False
            if changed:
                self._render()

    def finish(self, text: str) -> None:
        self.short, self.details = split_answer(text)
        self._final = True
        self._render()

    def notice(self, text: str, seconds: int = 4) -> None:
        self.short, self.details, self.details_open, self._final = text, "", False, True
        self._muted = False
        self._render(seconds)

    def toggle_details(self) -> None:
        if not self.short or self.short == WAITING:
            return
        self.details_open = not self.details_open
        self._render()

    def hide(self) -> None:
        self._cancel_timer()
        was_visible = self.visible
        self._remove()
        if was_visible:
            self.on_visible(False)

    def mute(self) -> None:
        self._muted = True
        self.hide()

    def show_again(self) -> bool:
        if not self.short:
            return False
        self._muted = False
        self._render()
        return True

    # ── Drawing ───────────────────────────────────────────────────────────

    def _colours(self) -> tuple[str, str]:
        """(text, background). The background is invisible in text-only style."""
        if self._box:
            return ("#f2f2f2", "#1b1b1d") if self.dark_background else ("#1b1b1d", "#f7f7f7")
        return ("#f5f5f5", "#010101") if self.dark_background else ("#161616", "#fefefe")

    def _render(self, seconds: int | None = None) -> None:
        if self._muted:
            return
        appeared = not self._shown
        if self._window is None:
            self._create()
        elif appeared:
            self._apply_style()
        window, canvas = self._window, self._canvas
        assert window is not None and canvas is not None
        width, font_size = SIZES[self.size]
        width = int(width * self._scale())
        colour, background = self._colours()
        pad = 12 if self._box else 2
        text = self.short
        if self.details:
            text = f"{self.short}\n\n{self.details}" if self.details_open else f"{self.short}  +"
        shown = background if self._box or not self._see_through else self._see_through
        for widget in (window, canvas):
            widget.configure(bg=shown)
        canvas.itemconfigure(self._item, text=text, fill=colour, width=width, font=(self._font, font_size))
        canvas.coords(self._item, pad, pad)
        left, top, right, bottom = canvas.bbox(self._item) or (0, 0, width, 20)
        full = bottom - top + pad * 2
        box_width, box_height = right - left + pad * 2, min(full, MAX_HEIGHT)
        canvas.configure(scrollregion=(0, 0, box_width, full), width=box_width, height=box_height)
        area = work_area(self.root)
        x, y = corner_position(area, self.corner, box_width, box_height)
        window.geometry(f"{box_width}x{box_height}{x:+d}{y:+d}")
        if appeared:
            self._shown = True
            if not self._keep:
                window.deiconify()
            self._float()
            self.on_visible(True)
        self._cancel_timer()
        wait = self.seconds if seconds is None else seconds
        if self._final and wait and not self.details_open:
            self._timer = self.root.after(wait * 1000, self.hide)

    def _scale(self) -> float:
        """Windows measures windows in real pixels: follow the display zoom."""
        return max(1.0, self.root.winfo_fpixels("1i") / 96) if platform.system() == "Windows" else 1.0

    def _create(self) -> None:
        system = platform.system()
        self._font = {"Darwin": "Helvetica Neue", "Windows": "Segoe UI"}.get(system, "DejaVu Sans")
        self._see_through = ""
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.title(WINDOW_TITLE)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        if system == "Darwin":
            try:  # a tooltip-like window: clicks and appearance never activate the app
                window.tk.call("::tk::unsupported::MacWindowStyle", "style", window._w, "help", "noActivates")
            except tk.TclError:
                pass
        canvas = tk.Canvas(window, borderwidth=0, highlightthickness=0, cursor="arrow")
        canvas.pack(fill=tk.BOTH, expand=True)
        self._item = canvas.create_text(0, 0, anchor="nw", justify=tk.LEFT)
        canvas.bind("<Button-1>", lambda _e: self.toggle_details())
        canvas.bind("<Button-2>", lambda _e: self.hide())
        canvas.bind("<Button-3>", lambda _e: self.hide())
        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        canvas.bind("<Button-4>", lambda _e: canvas.yview_scroll(-1, "units"))
        canvas.bind("<Button-5>", lambda _e: canvas.yview_scroll(1, "units"))
        canvas.configure(yscrollincrement=20)
        if system == "Windows":
            window.update_idletasks()
            user32 = ctypes.WinDLL("user32")
            user32.GetAncestor.restype = ctypes.c_void_p
            handle = ctypes.c_void_p(user32.GetAncestor(ctypes.c_void_p(window.winfo_id()), 2))
            style = user32.GetWindowLongW(handle, -20)
            # No activation, no taskbar button, no Alt+Tab entry.
            user32.SetWindowLongW(handle, -20, style | 0x08000000 | 0x00000080)
        self._window, self._canvas = window, canvas
        self._apply_style()

    def _apply_style(self) -> None:
        """See-through background, or a box."""
        self._see_through = ""
        assert self._window is not None
        try:
            if platform.system() == "Darwin":
                self._window.attributes("-transparent", not self._box)
                self._see_through = "" if self._box else "systemTransparent"
            elif platform.system() == "Windows" and not self._box:
                self._see_through = self._colours()[1]
                self._window.attributes("-transparentcolor", self._see_through)
        except tk.TclError:
            pass

    def _float(self) -> None:
        """Keep it above the other windows, full-screen ones included."""
        assert self._window is not None
        if platform.system() != "Darwin":
            self._window.attributes("-topmost", True)
            return
        self._window.attributes("-alpha", 1.0)
        self._window.update_idletasks()
        native = self._native()
        if native is not None:
            native.setLevel_(25)
            native.setCollectionBehavior_(1 | 256)  # every space, also over full screen
            native.setCanHide_(False)  # stays when the main window is hidden
            native.setIgnoresMouseEvents_(False)
            native.orderFrontRegardless()

    def _native(self) -> Any:
        """The NSWindow behind the answer (macOS)."""
        try:
            from AppKit import NSApplication

            for window in NSApplication.sharedApplication().windows():
                if str(window.title()) == WINDOW_TITLE:
                    return window
        except Exception:
            pass
        return None

    def _conceal(self) -> None:
        assert self._window is not None
        self._window.attributes("-alpha", 0.0)
        native = self._native()
        if native is not None:
            native.setIgnoresMouseEvents_(True)

    def _remove(self) -> None:
        self._shown = False
        if self._window is None:
            return
        if self._keep:
            self._conceal()
            return
        window, self._window, self._canvas = self._window, None, None
        window.destroy()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self.root.after_cancel(self._timer)
            self._timer = None

    # ── Follow-up question ────────────────────────────────────────────────

    def ask(self, on_question: Callable[[str], None]) -> None:
        """One-line box for a follow-up. The only part that takes the keyboard, on request."""
        if self._ask is not None:
            self._ask.lift()
            return
        self._cancel_timer()
        previous = frontmost_app()
        width, font_size = SIZES[self.size]
        width = int(width * self._scale())
        colour, background = ("#f2f2f2", "#1b1b1d") if self.dark_background else ("#1b1b1d", "#f7f7f7")
        window = tk.Toplevel(self.root, bg=background)
        window.withdraw()
        window.title("AirBridge")
        window.overrideredirect(platform.system() != "Darwin")  # on macOS a bare window cannot get the keyboard
        window.attributes("-topmost", True)
        entry = tk.Entry(
            window, font=("Helvetica Neue" if platform.system() == "Darwin" else "Segoe UI", font_size), bg=background, fg=colour,
            insertbackground=colour, borderwidth=0, highlightthickness=0,
        )
        entry.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)
        self._ask = window

        def close(question: str = "") -> str:
            if self._ask is None:
                return "break"
            self._ask = None
            window.destroy()
            restore_app(previous)
            if question.strip():
                on_question(question.strip())
            elif self._final and self.visible:
                self._render()
            return "break"

        self._close_ask = close
        entry.bind("<Return>", lambda _e: close(entry.get()))
        entry.bind("<Escape>", lambda _e: close())
        window.protocol("WM_DELETE_WINDOW", close)
        window.update_idletasks()
        height = window.winfo_reqheight()
        x, y = corner_position(work_area(self.root), self.corner, width, height)
        if self._window is not None:  # next to the answer, not over it
            offset = self._window.winfo_height() + 10
            y = y + offset if "top" in self.corner else y - offset
        window.geometry(f"{width}x{height}{x:+d}{y:+d}")
        window.deiconify()
        window.lift()
        if platform.system() == "Darwin":
            try:
                from AppKit import NSApplication

                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass
        window.focus_force()
        entry.focus_set()

    def close_ask(self) -> None:
        if self._ask is not None:
            self._close_ask()

    @property
    def asking(self) -> bool:
        return self._ask is not None
