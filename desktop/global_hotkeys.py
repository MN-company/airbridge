"""System-wide shortcuts, with the same behaviour on macOS and Windows.

Each system's own registration is used (Carbon, RegisterHotKey): the pressed
keys reach only AirBridge, not the program in front. Linux falls back to
pynput, which can listen but not hold the keys back.

`set_base` shortcuts are always on; `set_context` ones exist only while a
quick reply is on screen, so they are never taken from other programs.
"""
from __future__ import annotations

import ctypes
import platform
import queue
import threading
from typing import Callable

ORDER = ["Cmd", "Ctrl", "Option", "Shift"]
ALIASES = {
    "cmd": "Cmd", "command": "Cmd", "⌘": "Cmd", "win": "Cmd", "ctrl": "Ctrl", "control": "Ctrl", "^": "Ctrl",
    "option": "Option", "opt": "Option", "alt": "Option", "⌥": "Option", "shift": "Shift", "⇧": "Shift",
}
NAMED_KEYS = {
    "return": "Return", "enter": "Return", "space": "Space", "spacebar": "Space", "tab": "Tab",
    "esc": "Escape", "escape": "Escape",
}
MAC_FLAGS = {"Cmd": 0x0100, "Shift": 0x0200, "Option": 0x0800, "Ctrl": 0x1000}
MAC_KEYS = {
    "A": 0x00, "S": 0x01, "D": 0x02, "F": 0x03, "H": 0x04, "G": 0x05, "Z": 0x06, "X": 0x07, "C": 0x08,
    "V": 0x09, "B": 0x0B, "Q": 0x0C, "W": 0x0D, "E": 0x0E, "R": 0x0F, "Y": 0x10, "T": 0x11, "1": 0x12,
    "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "=": 0x18, "9": 0x19, "7": 0x1A, "-": 0x1B,
    "8": 0x1C, "0": 0x1D, "]": 0x1E, "O": 0x1F, "U": 0x20, "[": 0x21, "I": 0x22, "P": 0x23, "Return": 0x24,
    "L": 0x25, "J": 0x26, "'": 0x27, "K": 0x28, ";": 0x29, "\\": 0x2A, ",": 0x2B, "/": 0x2C, "N": 0x2D,
    "M": 0x2E, ".": 0x2F, "Tab": 0x30, "Space": 0x31, "Escape": 0x35,
}
WIN_FLAGS = {"Option": 0x1, "Ctrl": 0x2, "Shift": 0x4, "Cmd": 0x8}
WIN_KEYS = {
    "Return": 0x0D, "Tab": 0x09, "Escape": 0x1B, "Space": 0x20, ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD,
    ".": 0xBE, "/": 0xBF, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}


def normalize(raw: object, fallback: str = "") -> str:
    """'cmd + shift + g' -> 'Cmd+Shift+G'; `fallback` if it is not a shortcut."""
    parts = [part.strip() for part in str(raw or "").split("+") if part.strip()]
    if len(parts) < 2:
        return fallback
    modifiers = {ALIASES.get(part.lower()) for part in parts[:-1]}
    key = NAMED_KEYS.get(parts[-1].lower(), parts[-1].upper())
    if None in modifiers or key not in MAC_KEYS or modifiers == {"Shift"}:
        return fallback
    return "+".join([m for m in ORDER if m in modifiers] + [key])


def split(hotkey: str) -> tuple[list[str], str]:
    *modifiers, key = hotkey.split("+")
    return modifiers, key


class GlobalHotkeys:
    """`emit(name)` may be called from any thread."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._base: dict[str, str] = {}
        self._context: dict[str, str] = {}
        system = platform.system()
        self._backend: _Backend = (
            _MacBackend(emit) if system == "Darwin" else _WindowsBackend(emit) if system == "Windows" else _PynputBackend(emit)
        )

    def set_base(self, bindings: dict[str, str]) -> list[str]:
        """Register {event: hotkey}. Returns the hotkeys the system refused."""
        self._base = dict(bindings)
        return self._apply()

    def set_context(self, bindings: dict[str, str]) -> list[str]:
        if bindings == self._context:
            return []
        self._context = dict(bindings)
        return self._apply()

    def _apply(self) -> list[str]:
        return self._backend.apply({**self._context, **self._base})

    def stop(self) -> None:
        self._backend.stop()


class _Backend:
    def __init__(self, emit: Callable[[str], None]) -> None:
        self.emit = emit

    def apply(self, bindings: dict[str, str]) -> list[str]:
        raise NotImplementedError

    def stop(self) -> None:
        self.apply({})


class _EventType(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _MacBackend(_Backend):
    """Carbon hot keys. Must be used from the main thread."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        super().__init__(emit)
        self._refs: dict[tuple[str, str], tuple[int, ctypes.c_void_p]] = {}
        self._names: dict[int, str] = {}
        self._next_id = 1
        self._carbon = None
        try:
            carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
        except OSError:
            return
        carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
        carbon.InstallEventHandler.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_EventType), ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        carbon.GetEventParameter.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
        ]
        carbon.RegisterEventHotKey.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, _HotKeyID, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
        ]
        carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]

        def handler(_call: object, event: object, _data: object) -> int:
            hotkey_id = _HotKeyID()
            status = carbon.GetEventParameter(
                event, 0x2D2D2D2D, 0x686B6964, None, ctypes.sizeof(hotkey_id), None, ctypes.byref(hotkey_id)
            )
            name = self._names.get(int(hotkey_id.id))
            if status == 0 and name:
                self.emit(name)
                return 0
            return -9874  # eventNotHandledErr: let others see it

        self._proc = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(handler)
        self._handler_ref = ctypes.c_void_p()
        kind = _EventType(0x6B657962, 5)  # keyboard class, hot key pressed
        if carbon.InstallEventHandler(
            carbon.GetApplicationEventTarget(), self._proc, 1, ctypes.byref(kind), None, ctypes.byref(self._handler_ref)
        ) == 0:
            self._carbon = carbon

    def apply(self, bindings: dict[str, str]) -> list[str]:
        if self._carbon is None:
            return list(bindings.values())
        wanted = set(bindings.items())
        for item in [item for item in self._refs if item not in wanted]:
            hotkey_id, ref = self._refs.pop(item)
            self._names.pop(hotkey_id, None)
            self._carbon.UnregisterEventHotKey(ref)
        refused = []
        for name, hotkey in bindings.items():
            if (name, hotkey) in self._refs:
                continue
            modifiers, key = split(hotkey)
            ref = ctypes.c_void_p()
            hotkey_id = self._next_id
            self._next_id += 1
            status = self._carbon.RegisterEventHotKey(
                MAC_KEYS[key], sum(MAC_FLAGS[m] for m in modifiers), _HotKeyID(0x41424447, hotkey_id),
                self._carbon.GetApplicationEventTarget(), 0, ctypes.byref(ref),
            )
            if status == 0:
                self._refs[(name, hotkey)] = (hotkey_id, ref)
                self._names[hotkey_id] = name
            else:
                refused.append(hotkey)
        return refused


class _WindowsBackend(_Backend):
    """RegisterHotKey belongs to a thread, so one thread owns all of them."""

    WM_HOTKEY, WM_WAKE, NOREPEAT = 0x0312, 0x8001, 0x4000

    def __init__(self, emit: Callable[[str], None]) -> None:
        super().__init__(emit)
        self._jobs: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._thread_id = 0
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(3)

    def _run(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # creates the message queue
        self._thread_id = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        self._ready.set()
        active: dict[tuple[str, str], int] = {}
        names: dict[int, str] = {}
        next_id = 1
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == self.WM_HOTKEY:
                name = names.get(int(message.wParam))
                if name:
                    self.emit(name)
                continue
            if message.message != self.WM_WAKE:
                continue
            while not self._jobs.empty():
                bindings, answer = self._jobs.get()
                wanted = set(bindings.items())
                for item in [item for item in active if item not in wanted]:
                    hotkey_id = active.pop(item)
                    names.pop(hotkey_id, None)
                    user32.UnregisterHotKey(None, hotkey_id)
                refused = []
                for name, hotkey in bindings.items():
                    if (name, hotkey) in active:
                        continue
                    modifiers, key = split(hotkey)
                    flags = self.NOREPEAT | sum(WIN_FLAGS[m] for m in modifiers)
                    if user32.RegisterHotKey(None, next_id, flags, WIN_KEYS.get(key) or ord(key)):
                        active[(name, hotkey)] = next_id
                        names[next_id] = name
                    else:
                        refused.append(hotkey)
                    next_id += 1
                answer.put(refused)

    def apply(self, bindings: dict[str, str]) -> list[str]:
        answer: queue.Queue = queue.Queue()
        self._jobs.put((dict(bindings), answer))
        ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, self.WM_WAKE, 0, 0)
        try:
            return answer.get(timeout=2)
        except queue.Empty:
            return list(bindings.values())


class _PynputBackend(_Backend):
    def __init__(self, emit: Callable[[str], None]) -> None:
        super().__init__(emit)
        self._listener = None

    def apply(self, bindings: dict[str, str]) -> list[str]:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        if not bindings:
            return []
        names = {"Cmd": "<cmd>", "Ctrl": "<ctrl>", "Option": "<alt>", "Shift": "<shift>"}
        keys = {"Return": "<enter>", "Space": "<space>", "Tab": "<tab>", "Escape": "<esc>"}
        specs = {}
        for name, hotkey in bindings.items():
            modifiers, key = split(hotkey)
            specs["+".join([names[m] for m in modifiers] + [keys.get(key, key.lower())])] = lambda n=name: self.emit(n)
        try:
            from pynput import keyboard

            self._listener = keyboard.GlobalHotKeys(specs)
            self._listener.start()
            return []
        except Exception as exc:
            print("shortcuts not available:", exc)
            self._listener = None
            return list(bindings.values())
