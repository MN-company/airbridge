"""The desktop interface with a scripted fake phone, on Linux, macOS and Windows.

Covers: move of the old data, pairing, chat, quick replies (screenshot,
clipboard, retry, follow-up, cancel, timeout), settings, hidden window.

Run: xvfb-run -a -s "-screen 0 1440x900x24" python tests/ui/desktop_ui_check.py
Set UI_SHOTS=<folder> to save screenshots.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402

SHOTS = os.environ.get("UI_SHOTS", "")
CAPS = ["images", "web_search", "thinking", "cancel", "partial_delta"]


def shot(app, name):
    if SHOTS:
        harness.grab(app, os.path.join(SHOTS, name))


def pump(app, seconds=0.6):
    end = time.time() + seconds
    while time.time() < end:
        app.root.update()
        time.sleep(0.02)


def wait(app, condition, what, seconds=8):
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, f"timeout: {what}"
        pump(app, 0.05)


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


def picture():
    from PIL import Image, ImageDraw

    path = os.path.join(tempfile.mkdtemp(), "shot.png")
    image = Image.new("RGB", (400, 200), "white")
    ImageDraw.Draw(image).ellipse((40, 20, 300, 180), outline="black", width=6)
    image.save(path)
    return path


def scenario(app, res):
    c = res["client"]

    def prompts():
        return [call for call in c.calls if call[0] == "send_prompt"]

    def answer(kind, text, request_id=None):
        key = "error" if kind == "error" else "text"
        c.sink({"type": "incoming", "message": {"type": kind, "messageId": request_id or f"req-{len(c.calls)}", key: text}})
        pump(app, 0.4)

    # ── start: old settings are found and converted ──
    assert [call[0] for call in c.calls][:4] == ["configure", "start", "set_auto_reconnect", "set_mode"]
    assert c.calls[0][2]["known_addresses"] == ["AA:BB:CC:DD:EE:FF"]
    saved = lambda: json.loads((res["data"] / "settings.json").read_text())  # noqa: E731
    assert saved()["settings_version"] == 3 and saved()["quick_corner"] == "bottom_right"
    assert (res["desk"] / "settings.json").exists(), "the original stays"
    assert app.system_instructions_var.get() == "Rispondi breve"

    # ── not connected ──
    c.sink({"type": "hosted_link", "state": "listening"})
    app.events.put({"type": "hotkey_overlay"})
    pump(app)
    assert app.quick.visible and "non collegato" in app.quick.short.lower()
    app.quick.hide()
    shot(app, "1-in-attesa.png")

    # ── pairing ──
    c.sink({"type": "pairing_code", "code": "428913", "peer": "iPhone di prova"})
    pump(app)
    assert app._pairing_dialog is not None
    shot(app, "2-codice.png")
    c.sink({"type": "paired", "peer_id": "web-1", "key": "ab" * 32, "name": "iPhone di prova"})
    c.sink({"type": "pairing_closed"})
    c.sink({"type": "connected", "device": "iPhone di prova", "address": "", "max_packet_size": 180, "bridge": "iphone", "protocol": 2, "encrypted": True, "caps": CAPS, "default_model": ""})
    c.sink({"type": "incoming", "message": {"type": "bridge_info", "messageId": "bridge-info", "provider": "OpenRouter", "defaultModel": "~deepseek/deepseek-flash-latest", "models": ["~deepseek/deepseek-flash-latest", "~openai/gpt-luna-latest"]}})
    pump(app)
    assert app._pairing_dialog is None and saved()["paired_bridges"]["web-1"]["name"] == "iPhone di prova"
    assert app._model_options == ["Scelto sul telefono", "~deepseek/deepseek-flash-latest", "~openai/gpt-luna-latest"]
    assert app._status_label.cget("text") == "deepseek-flash-latest", app._status_label.cget("text")
    shot(app, "3-vuota.png")

    # ── Android: the phone shows the code, it is typed here ──
    c.sink({"type": "pairing_code_needed", "peer": "Pixel 9", "problem": "Codice sbagliato, riprova."})
    pump(app)
    entry = next(w for w in app._pairing_dialog.winfo_children() if w.winfo_class() == "Frame" and hasattr(w, "insert"))
    entry.insert(0, "428 913")
    pump(app)
    shot(app, "2b-codice-android.png")
    entry._entry.focus_force()
    pump(app)
    entry._entry.event_generate("<Return>")
    pump(app)
    assert ("submit_pairing_code", ("428913",), {}) in c.calls, c.calls[-3:]
    c.sink({"type": "pairing_closed"})
    pump(app)
    assert app._pairing_dialog is None

    # ── chat ──
    app.prompt_entry.insert("1.0", "Come funziona il Bluetooth LE?")
    app.on_send()
    pump(app)
    assert app.send_btn.cget("text") == "■"
    answer("partial", "Il **Bluetooth LE**")
    answer("result", "Il **Bluetooth LE** manda pacchetti piccoli:\n\n- si collega\n- scambia `dati`\n\n```\nservizio -> caratteristica\n```")
    text = app.chat_log.get("1.0", "end")
    assert "• si collega\n• scambia dati" in text and app.send_btn.cget("text") == "↑", text
    assert "Sistema" not in text, "nothing about the program in the conversation"
    app.selected_pdf_paths = ["/tmp/appunti.pdf"]
    app._set_web_search_enabled(True)
    pump(app)
    shot(app, "4-chat.png")
    app.on_clear_pdfs()
    app._set_web_search_enabled(False)

    # ── quick reply: screenshot ──
    app.root.withdraw()
    app._capture_area_screenshot_path = picture
    chat = app.active_session_id
    app.events.put({"type": "hotkey_overlay"})
    before = len(prompts())
    wait(app, lambda: len(prompts()) > before, "screenshot sent")
    call = prompts()[-1]
    assert call[2]["image_path"] and "Answer what is shown" in call[1][0]
    assert app.quick.short == "• • •" and app.hotkeys._context, "Esc works only while visible"
    answer("partial", "B) Par")
    answer("result", "B) Parigi\n\nÈ la capitale della Francia.\nSicurezza: 98")
    assert app.quick.short == "B) Parigi" and not app.quick.details_open
    assert app.root.state() == "withdrawn", "the main window must not appear"
    shot(app, "5-risposta.png")
    app.events.put({"type": "quick_details"})
    pump(app)
    assert app.quick.details_open
    shot(app, "6-dettagli.png")

    # ── follow-up and retry ──
    app.events.put({"type": "quick_ask"})
    pump(app)
    assert app.quick.asking
    shot(app, "7-domanda.png")
    app.quick._close_ask("E quella del Belgio?")
    wait(app, lambda: "Belgio" in prompts()[-1][1][0], "follow-up sent")
    assert any("Parigi" in str(turn) for turn in prompts()[-1][2]["memory_turns"])
    answer("result", "Bruxelles")
    before = len(prompts())
    app.events.put({"type": "quick_retry"})
    wait(app, lambda: len(prompts()) > before, "retry sent")
    assert prompts()[-1][2]["image_path"]
    app.events.put({"type": "quick_close"})
    pump(app)
    assert c.calls[-1][0] == "cancel_request" and not app.quick.visible and not app.hotkeys._context

    # ── clipboard, hide while waiting, error, cancelled screenshot ──
    app.root.clipboard_clear()
    app.root.clipboard_append("Quanto fa 6 per 7?")
    before = len(prompts())
    app.events.put({"type": "hotkey_clipboard"})
    wait(app, lambda: len(prompts()) > before, "clipboard sent")
    assert "Quanto fa 6 per 7?" in prompts()[-1][1][0] and prompts()[-1][2]["image_path"] is None
    app.events.put({"type": "hotkey_toggle_overlay"})
    pump(app)
    answer("result", "42")
    assert not app.quick.visible, "hidden by the user: stays hidden"
    app.events.put({"type": "hotkey_toggle_overlay"})
    pump(app)
    assert app.quick.visible and app.quick.short == "42"
    app.events.put({"type": "hotkey_clipboard"})
    before = len(prompts())
    wait(app, lambda: len(prompts()) > before, "clipboard sent again")
    answer("error", "Credito esaurito")
    assert app.quick.short == "Credito esaurito"
    app.quick.hide()
    app._capture_area_screenshot_path = lambda: None
    app.events.put({"type": "hotkey_overlay"})
    pump(app)
    assert not app.quick.visible, "giving up on the area shows nothing"

    # ── text read from the screen travels instead of the picture ──
    import screen_text

    screen_text.read_text = lambda path: screen_text.ScreenText("Quale pianeta è il più grande? A) Marte B) Giove")
    app._capture_area_screenshot_path = picture
    before = len(prompts())
    app.events.put({"type": "hotkey_overlay"})
    wait(app, lambda: len(prompts()) > before, "text sent")
    assert prompts()[-1][2]["image_path"] is None and "B) Giove" in prompts()[-1][1][0]
    request_id = f"req-{len(c.calls)}"
    app._quick["touched"] -= 100
    pump(app)
    assert "Nessuna risposta" in app.quick.short
    answer("result", "tardi", request_id)
    assert "tardi" not in app.chat_log.get("1.0", "end"), "a late quick answer must not enter the open chat"
    app.quick.hide()

    # ── history: quick replies in their own chat, the open one untouched ──
    assert app.active_session_id == chat
    titles = {s["title"]: s["id"] for s in app.sessions_store.list_sessions()}
    quick = [m["text"] for m in app.sessions_store.get_messages(titles["Risposte rapide"])]
    assert "42" in quick and "Bruxelles" in quick, quick

    # ── settings ──
    app.on_open_settings()
    pump(app, 1)
    dialog = app._settings_dialog
    page = [w for w in walk(dialog) if w.__class__.__name__ == "CTkScrollableFrame"][0]
    for index, place in enumerate((0, 0.33, 0.66, 1)):
        page._parent_canvas.yview_moveto(place)
        pump(app, 0.4)
        shot(app, f"8-impostazioni-{index}.png")
    app._choices["mode"][0].set("iPhone")
    app._choices["corner"][0].set("Alto destra")
    app._hotkey_vars["hotkey_overlay"].set("ctrl+shift+y")
    app._close_settings_dialog()
    pump(app)
    assert ("set_mode", ("iphone",), {}) in c.calls and saved()["connection_mode"] == "iphone"
    assert saved()["quick_corner"] == "top_right" and saved()["hotkey_shot_ask"] == "Ctrl+Shift+Y"

    # ── Android-only library is refused on iPhone, side panel, keyboard ──
    calls = len(c.calls)
    app._on_sync_remote_containers()
    app._on_upload_container()
    assert len(c.calls) == calls and app._library_note_var.get()
    app._show_window(app._library_window)
    pump(app)
    shot(app, "9-documenti.png")
    app._library_window.withdraw()
    app._toggle_sidebar()
    pump(app)
    shot(app, "10-elenco-chat.png")
    app._on_escape()
    menu = app._build_menu()
    assert menu.index("end") > 8 and app._tray_items()

    c.sink({"type": "disconnected"})
    pump(app)
    assert app.status_var.get() == "In attesa del telefono", app.status_var.get()
    errors = [line for line in app._activity if "Errore interno" in line]
    assert not errors, errors
    app.on_window_close()
    pump(app, 0.3)
    if sys.platform != "linux":  # the virtual display has no window manager to minimise to
        assert app.root.state() in ("withdrawn", "iconic")


old = {
    "overlay_width": 500, "overlay_corner": "bottom_right", "default_model": "phone-default", "auto_check_updates": False,
    "last_connected_address": "AA:BB:CC:DD:EE:FF", "system_instructions": "Rispondi breve", "permissions_onboarding_done": True,
}
result = harness.run(scenario, settings=old)
print("FAILED" if result["error"] else "OK desktop ui", flush=True)
os._exit(1 if result["error"] else 0)
