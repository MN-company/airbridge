"""What only a real macOS or Windows can tell: reading text, global shortcuts, focus.

Run it on the system itself: python tests/system/native_check.py
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "desktop"))

import screen_text  # noqa: E402
from global_hotkeys import GlobalHotkeys  # noqa: E402
from quick_flow import CONTEXT_HOTKEYS, DEFAULT_HOTKEYS, SHOT  # noqa: E402
from quick_reply import QuickReply, look_behind, frontmost_app, work_area  # noqa: E402

MAC = platform.system() == "Darwin"
failures: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("OK      " if ok else "FAILED  ") + name, detail, flush=True)
    if not ok:
        failures.append(name)


def pump(root: tk.Tk, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def press_shot() -> None:
    """Ctrl/Cmd+Shift+G as if typed."""
    if MAC:
        import Quartz

        flags = Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 5, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
    else:
        import ctypes

        keys = (0x11, 0x10, 0x47)
        for key in keys:
            ctypes.windll.user32.keybd_event(key, 0, 0, 0)
        for key in reversed(keys):
            ctypes.windll.user32.keybd_event(key, 0, 2, 0)


def who(app: object) -> object:
    return app.processIdentifier() if MAC and app is not None else app


check("reads the text of a picture", screen_text.self_test())

# The part that lets an iPhone connect. Test machines have no Bluetooth: there
# it must load and say so in plain words instead of failing in the middle.
import asyncio  # noqa: E402

import ble_client  # noqa: E402

check("the iPhone mode can be loaded", ble_client.BlessServer is not None)
if not MAC and ble_client.BlessServer is not None:
    async def host() -> str:
        server = ble_client.BlessServer(name="AirBridge")
        try:
            await server.add_new_service(ble_client.HOSTED_SERVICE_UUID)
            await server.add_new_characteristic(
                ble_client.HOSTED_SERVICE_UUID, ble_client.HOSTED_FROM_DESKTOP_UUID,
                ble_client.GATTCharacteristicProperties.notify | ble_client.GATTCharacteristicProperties.read, None, 1,
            )
            await server.start()
            await server.stop()
            return "started"
        except RuntimeError as exc:
            return f"refused clearly: {exc}"

    try:
        print("iPhone mode here:", asyncio.run(host()), flush=True)
    except Exception as exc:
        check("Windows Bluetooth calls", False, repr(exc))

root = tk.Tk()
root.withdraw()
pump(root, 0.5)
fired: list[str] = []
hotkeys = GlobalHotkeys(fired.append)
check("the three shortcuts are accepted", hotkeys.set_base(DEFAULT_HOTKEYS) == [])

visible: list[bool] = []
reply = QuickReply(root, lambda shown: (visible.append(shown), hotkeys.set_context(CONTEXT_HOTKEYS if shown else {})))
pump(root, 0.5)

# Another program in front, as in real use.
other = subprocess.Popen(["open", "-a", "TextEdit"] if MAC else ["notepad.exe"])
pump(root, 4)
before = who(frontmost_app())

press_shot()
pump(root, 1)
if MAC and not fired:
    import ApplicationServices

    trusted = ApplicationServices.AXIsProcessTrusted()
    print("skipped  pressing the shortcut: this machine lets the test type keys:", trusted, flush=True)
    if trusted:
        failures.append("shortcut pressed")
else:
    check("pressing the shortcut from another program", fired == [SHOT], fired)

reply.waiting()
pump(root, 0.5)
reply.finish("B) Parigi\n\nÈ la capitale della Francia.")
pump(root, 1)
after = who(frontmost_app())
check("the answer does not take the focus", before == after, (before, after))
if MAC:
    import Quartz
    from AppKit import NSApplication

    def on_screen() -> bool:
        windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0)
        return any(w.get("kCGWindowOwnerPID") == os.getpid() and w.get("kCGWindowLayer") == 25 and w.get("kCGWindowAlpha", 0) > 0 for w in windows)

    check("the answer is really on screen", on_screen())
    NSApplication.sharedApplication().hide_(None)
    pump(root, 0.5)
    reply.hide()
    pump(root, 0.3)
    check("a closed answer is off screen", not on_screen())
    reply.show_again()
    pump(root, 0.5)
    check("it comes back with the program hidden", on_screen())
    check("still without taking the focus", who(frontmost_app()) == before)
    visible[:] = visible[-1:]
window = reply._window
left, top, right, bottom = work_area(root)
check("the answer is inside the usable screen", left <= window.winfo_rootx() < right and top <= window.winfo_rooty() < bottom,
      (window.winfo_rootx(), window.winfo_rooty(), work_area(root)))
print("behind the answer (dark, busy):", look_behind((left, bottom - 100, left + 200, bottom)), flush=True)
if os.environ.get("UI_SHOTS"):
    target = os.path.join(os.environ["UI_SHOTS"], f"native-{platform.system()}.png")
    if MAC:
        subprocess.run(["screencapture", "-x", target], check=False)
    else:
        from PIL import ImageGrab

        ImageGrab.grab().save(target)
reply.toggle_details()
pump(root, 0.5)
check("details open", reply.details_open)
reply.hide()
pump(root, 0.3)
check("closing releases the extra shortcuts", visible == [True, False] and not hotkeys._context)
hotkeys.stop()
other.kill()
print("FAILED: " + ", ".join(failures) if failures else "OK native", flush=True)
os._exit(1 if failures else 0)
