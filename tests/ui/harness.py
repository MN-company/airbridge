"""Run the desktop app under a virtual display with a scripted fake phone.

Usage (needs Tk and an X display, e.g. `xvfb-run -a -s "-screen 0 1440x900x24"`):
    python tests/ui/harness.py <scenario> [screenshot.png]
The app runs against a temporary copy of the desktop folder, so real
settings and chats are never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class FakeClient:
    """Stands in for BleChatClient: records calls, lets scenarios inject events."""

    instances: list["FakeClient"] = []

    def __init__(self, sink) -> None:
        self.sink = sink
        self.calls: list[tuple] = []
        FakeClient.instances.append(self)

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name in ("send_prompt", "request_container_list", "send_container", "cancel_request"):
                return f"req-{len(self.calls)}"
            return None

        return method


def prepare(settings: dict | None) -> Path:
    work = Path(tempfile.mkdtemp(prefix="airbridge-ui-"))
    desk = work / "desktop"
    shutil.copytree(ROOT / "desktop", desk, ignore=shutil.ignore_patterns("__pycache__", ".venv*", "settings.json", "chat_*.json"))
    if settings is not None:
        (desk / "settings.json").write_text(json.dumps(settings))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(work)
    sys.path.insert(0, str(desk))
    return desk


def grab(app, path: str) -> None:
    from PIL import ImageGrab

    app.root.update_idletasks()
    app.root.update()
    ImageGrab.grab().save(path)


def run(scenario, settings: dict | None = None, geometry: str = "560x720+40+40"):
    desk = prepare(settings)
    import ble_client

    ble_client.BleChatClient = FakeClient
    import app as app_module

    app_module.BleChatClient = FakeClient
    application = app_module.DesktopChatApp()
    application.root.geometry(geometry)
    result: dict = {"desk": desk, "data": desk.parent / ".airbridge", "client": FakeClient.instances[-1], "error": None}

    def step():
        try:
            scenario(application, result)
        except Exception as exc:  # surface failures to the caller
            import traceback

            traceback.print_exc()
            result["error"] = exc
        finally:
            application.root.after(50, application.root.quit)

    application.root.after(2500, step)
    application.root.mainloop()
    return result
