"""Desktop UI check with a scripted fake phone: iPhone pairing flow, status
bar, attachment chips, tabbed settings and migration of 0.2.x settings.

Run: xvfb-run -a -s "-screen 0 1440x900x24" python tests/ui/desktop_ui_check.py
Set UI_SHOTS=<folder> to save screenshots.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402

S = os.environ.get("UI_SHOTS", "")


def shot(app, name):
    if S:
        harness.grab(app, os.path.join(S, name))


def pump(app, n=25):
    for _ in range(n): app.root.update(); time.sleep(0.04)
def sc(app, res):
    c=res["client"]
    names=[x[0] for x in c.calls]
    assert names[:4]==["configure","start","set_auto_reconnect","set_mode"], names
    assert c.calls[3][1]==("auto",), c.calls[3]
    cfg=c.calls[0][2]
    assert cfg["known_addresses"]==["AA:BB:CC:DD:EE:FF"], cfg
    assert cfg["device_id"].startswith("desktop-")
    c.sink({"type":"hosted_link","state":"listening"}); pump(app)
    shot(app, "ui-1-waiting.png")
    c.sink({"type":"pairing_code","code":"428913","peer":"iPhone di prova"}); pump(app)
    shot(app, "ui-2-code.png")
    c.sink({"type":"paired","peer_id":"web-1","key":"ab"*32,"name":"iPhone di prova"})
    c.sink({"type":"pairing_closed"})
    c.sink({"type":"connected","device":"iPhone di prova","address":"","max_packet_size":180,"bridge":"iphone","protocol":2,"caps":["images","web_search","thinking","cancel","partial_delta"],"default_model":"gemini-2.5-flash"})
    c.sink({"type":"incoming","message":{"type":"bridge_info","messageId":"bridge-info","provider":"OpenRouter","defaultModel":"~deepseek/deepseek-flash-latest","models":["~deepseek/deepseek-flash-latest","~openai/gpt-luna-latest"]}})
    c.sink({"type":"link_quality","rtt_ms":84}); pump(app)
    assert app._pairing_dialog is None
    app.selected_image_path="/tmp/schermata.png"; app.selected_pdf_paths=["/tmp/appunti.pdf"]; app._refresh_context_preview()
    app._append_log("You","Cosa c'è in questa immagine?"); app._append_log("Assistant","Un **diagramma** del protocollo.")
    pump(app)
    assert app.model_combo.cget("values")==["Scelto sul telefono","~deepseek/deepseek-flash-latest","~openai/gpt-luna-latest"]
    assert app.model_var.get()=="Scelto sul telefono" and "OpenRouter" in app.bridge_var.get()
    shot(app, "ui-3-connected.png")
    saved=json.loads((res["desk"]/"settings.json").read_text())
    assert saved["paired_bridges"]["web-1"]["name"]=="iPhone di prova" and saved["settings_version"]==2
    assert saved["overlay_width"]==500 and saved["last_connected_address"]=="AA:BB:CC:DD:EE:FF", "old values kept"
    app.on_open_settings(); pump(app,30)
    for i,t in enumerate(["Connessione","Modello","Documenti","Risposta rapida","Scorciatoie","Generale"]):
        app._settings_tabs.set(t); pump(app,15); shot(app, f"ui-4-settings-{i}.png")
    n=len(c.calls); app._on_sync_remote_containers(); app._on_upload_container()
    assert not any(x[0] in ("request_container_list","send_container") for x in c.calls[n:]), "containers must be blocked on iPhone"
    # change mode in settings and save
    app._settings_tabs.set("Connessione"); pump(app)
    def walk(w):
        yield w
        for ch in w.winfo_children(): yield from walk(ch)
    seg=[w for w in walk(app._settings_dialog) if w.__class__.__name__=="CTkSegmentedButton" and "Android" in w.cget("values")][0]
    seg._variable.set("iPhone")
    [b for b in walk(app._settings_dialog) if b.__class__.__name__=="CTkButton" and b.cget("text")=="Salva"][0].invoke(); pump(app)
    assert c.calls[-1][0]=="set_mode" and c.calls[-1][1]==("iphone",), c.calls[-3:]
    assert json.loads((res["desk"]/"settings.json").read_text())["connection_mode"]=="iphone"
    c.sink({"type":"disconnected"}); pump(app)
    assert app.status_var.get()=="In attesa del telefono", app.status_var.get()
old={"overlay_width":500,"default_model":"phone-default","last_connected_address":"AA:BB:CC:DD:EE:FF","auto_check_updates":False,"system_instructions":"Rispondi breve"}
r=harness.run(sc, settings=old)
print("FAILED" if r["error"] else "OK desktop ui")
sys.exit(1 if r["error"] else 0)
