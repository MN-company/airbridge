"""Screenshot or clipboard -> question to the phone -> small answer.

One request at a time: a new one replaces the previous. Reading the text is
done in a thread, everything else on the interface thread.
"""
from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any

import screen_text
from quick_reply import SIZES, QuickReply, corner_position, look_behind, work_area
from ui_common import MOD, PHONE_MODEL

QUICK_PROMPT = (
    "Answer what is shown here. First line: only the answer, as short as possible; for a multiple-choice "
    "question, the right option with its letter. Then an empty line, then at most four short lines: why, the "
    "clue it rests on, and how sure you are (0-100). If there is no question, the first line is the key point. "
    "Use the language of the content. Plain text, no headings."
)
FOLLOW_UP_PROMPT = "First line: only the answer, as short as possible. Then an empty line, then the explanation in a few short lines."
SESSION_TITLE = "Risposte rapide"
STALL_SECONDS, HARD_SECONDS = 45.0, 300.0
SHOT, CLIPBOARD, TOGGLE = "hotkey_overlay", "hotkey_clipboard", "hotkey_toggle_overlay"
DEFAULT_HOTKEYS = {SHOT: f"{MOD}+Shift+G", CLIPBOARD: f"{MOD}+Shift+V", TOGGLE: f"{MOD}+Shift+H"}
# Taken from the system only while an answer is on screen.
CONTEXT_HOTKEYS = {
    "quick_close": "Escape",
    "quick_details": f"{MOD}+Shift+J",
    "quick_retry": f"{MOD}+Shift+K",
    "quick_ask": f"{MOD}+Shift+L",
}


class QuickFlow:
    """Mixed into the application class."""

    def _init_quick_flow(self) -> None:
        self.quick = QuickReply(self.root, self._on_quick_visible)
        self._quick: dict[str, Any] | None = None  # the request being answered
        self._quick_last: dict[str, Any] | None = None  # what "retry" and "ask" build on
        self._quick_token = 0
        self._quick_turns = 0
        self._quick_ids: list[str] = []  # recent requests, to recognise their late answers

    def _on_quick_visible(self, visible: bool) -> None:
        self.hotkeys.set_context(CONTEXT_HOTKEYS if visible else {})

    # ── Start ─────────────────────────────────────────────────────────────

    def on_quick_shot(self, instruction: str = "") -> None:
        if not self.connected:
            self.quick.notice("Telefono non collegato")
            return
        self._cancel_quick()
        self.quick.hide()  # it must not end up in the picture
        self.root.update_idletasks()
        path = self._capture_area_screenshot_path()
        if path is None:
            return
        self._start_quick({"instruction": instruction.strip() or self._quick_prompt, "image": path, "label": "Schermata"})

    def on_quick_clipboard(self, instruction: str = "") -> None:
        if not self.connected:
            self.quick.notice("Telefono non collegato")
            return
        self._cancel_quick()
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            text = ""
        path = None if text else self._capture_clipboard_image_path()
        if not text and path is None:
            self.quick.notice("Appunti vuoti")
            return
        self._start_quick(
            {"instruction": instruction.strip() or self._quick_prompt, "image": path, "text": text, "label": "Appunti"}
        )

    def on_quick_retry(self) -> None:
        """Ask again. If only the text was sent, this time send the picture too."""
        last = self._quick_last
        if last is None or not self.connected:
            return
        self._cancel_quick()
        self._start_quick({**last, "with_image": True})

    def on_quick_ask(self) -> None:
        if self._quick_last is None or self._quick is not None:
            return
        self.quick.ask(self._send_follow_up)

    def _send_follow_up(self, question: str) -> None:
        last = self._quick_last
        if last is None or not self.connected:
            self.quick.notice("Telefono non collegato")
            return
        self._start_quick(
            {**last, "instruction": f"{question}\n\n{FOLLOW_UP_PROMPT}", "question": question, "follow_up": True,
             "with_image": bool(last.get("sent_image"))}
        )

    def _start_quick(self, request: dict[str, Any]) -> None:
        previous = self._quick_last
        if previous and previous.get("image") and previous["image"] != request.get("image"):
            Path(previous["image"]).unlink(missing_ok=True)
        self._quick_token += 1
        now = time.monotonic()
        request.update(token=self._quick_token, started=now, touched=now, id="", sent_at=0.0, first_at=0.0, sent_image=False)
        self._quick = self._quick_last = request
        self.quick.waiting()

        read = bool(request.get("image")) and not request.get("with_image") and not request.get("text")
        read = read and self._quick_send == "auto"
        area, corner = work_area(self.root), self.quick.corner
        width = SIZES[self.quick.size][0]
        x, y = corner_position(area, corner, width, 60)

        def prepare() -> None:
            behind = look_behind((x, y, x + width, y + 60))
            found = screen_text.read_text(request["image"]) if read else None
            self.events.put(
                {"type": "quick_ready", "token": request["token"], "behind": behind, "text": found.text if found else ""}
            )

        threading.Thread(target=prepare, daemon=True).start()

    def _on_quick_ready(self, event: dict[str, Any]) -> None:
        request = self._quick
        if request is None or request["token"] != event.get("token"):
            return
        behind = event.get("behind")
        if behind and behind != (self.quick.dark_background, self.quick.busy_background):
            self.quick.dark_background, self.quick.busy_background = behind
            self.quick.restyle()
        if event.get("text"):
            request["text"] = event["text"]
        text = str(request.get("text") or "")
        prompt = request["instruction"]
        if text and not request.get("follow_up"):
            source = "Text read from the screen (it may contain reading mistakes)" if request["image"] else "Text"
            prompt = f"{prompt}\n\n{source}:\n{text[:12000]}"
        image = request["image"] if request.get("image") and (request.get("with_image") or not text) else None
        request["sent_image"] = image is not None
        session = self._quick_session()
        memory = None
        if request.get("follow_up"):
            memory = self.sessions_store.recent_turns(session, max_items=max(2, self._quick_turns), max_chars=6000)
        else:
            self._quick_turns = 0
        model = self.model_var.get().strip()
        thinking = self.thinking_enabled.get()
        request["read_at"] = time.monotonic()
        try:
            request["id"] = self.client.send_prompt(
                prompt,
                model=model if model and model != PHONE_MODEL else None,
                image_path=image,
                image_target_bytes=72 * 1024,
                image_max_dimension=900,
                memory_turns=memory,
                enable_web_search=self.web_search_enabled.get(),
                thinking_enabled=thinking,
                thinking_budget=self._get_thinking_budget(),
                include_thoughts=False,
            )
            self._quick_ids = [*self._quick_ids[-19:], request["id"]]
        except Exception as exc:
            self._quick = None
            self.quick.notice(f"Invio non riuscito: {exc}", 8)

    # ── Answer ────────────────────────────────────────────────────────────

    def _on_quick_message(self, message: dict[str, Any]) -> bool:
        """Handle a message from the phone. False if it belongs to the chat."""
        request = self._quick
        message_id = message.get("messageId")
        if request is None or not request["id"] or message_id != request["id"]:
            return message_id in self._quick_ids  # cancelled or expired: nobody wants it any more
        kind = message.get("type")
        request["touched"] = time.monotonic()
        if kind == "partial":
            if str(message.get("channel", "answer")) != "thought" and str(message.get("text", "")).strip():
                request["first_at"] = request["first_at"] or time.monotonic()
                self.quick.update(str(message["text"]))
        elif kind == "result":
            self._quick = None
            answer = str(message.get("text", "")).strip()
            if answer:
                self.quick.finish(answer)
                self._save_quick(request, answer)
                self._log_quick_times(request)
            else:
                self.quick.notice("Risposta vuota")
        elif kind == "error":
            self._quick = None
            self.quick.notice(str(message.get("error", "Errore")), 8)
            self._append_log("System", f"Risposta rapida: {message.get('error', 'errore')}")
        elif kind == "status" and str(message.get("state", "")).lower().startswith("canceled"):
            self._quick = None
            self.quick.hide()
        return True

    def _on_quick_sent(self, request_id: str) -> None:
        if self._quick is not None and self._quick["id"] == request_id:
            self._quick["sent_at"] = self._quick["touched"] = time.monotonic()

    def _fail_quick(self, text: str) -> None:
        if self._quick is not None:
            self._quick = None
            self.quick.notice(text, 8)

    def _cancel_quick(self) -> None:
        request, self._quick = self._quick, None
        if request is not None and request["id"] and self.connected:
            try:
                self.client.cancel_request(request["id"])
            except Exception:
                pass

    def _check_quick_timeout(self) -> None:
        request = self._quick
        if request is None:
            return
        now = time.monotonic()
        if now - request["touched"] > STALL_SECONDS or now - request["started"] > HARD_SECONDS:
            self._cancel_quick()
            self.quick.notice("Nessuna risposta dal telefono", 8)

    # ── Keys ──────────────────────────────────────────────────────────────

    def on_quick_close(self) -> None:
        """Esc: close, and stop the request if it is still running."""
        if self.quick.asking:
            self.quick.close_ask()
            return
        self._cancel_quick()
        self.quick.hide()

    def on_quick_toggle(self) -> None:
        """Hide without stopping, or bring the last answer back."""
        if self.quick.visible:
            self.quick.mute()
        elif not self.quick.show_again():
            self.quick.notice("Nessuna risposta da mostrare", 2)

    # ── History ───────────────────────────────────────────────────────────

    def _quick_session(self) -> str:
        known = {str(s["id"]) for s in self.sessions_store.list_sessions()}
        if self._quick_session_id not in known:
            active = self.active_session_id
            self._quick_session_id = self.sessions_store.create_session(SESSION_TITLE)
            self.sessions_store.set_active_session(active)
            self._update_settings({"quick_session_id": self._quick_session_id})
        return self._quick_session_id

    def _save_quick(self, request: dict[str, Any], answer: str) -> None:
        session = self._quick_session()
        if request.get("follow_up"):
            question = request["question"]
        else:
            text = str(request.get("text") or "").strip()
            question = f"{request['label']}: {text}" if text else request["label"]
        self.sessions_store.add_message(session, "user", question)
        self.sessions_store.add_message(session, "assistant", answer)
        self.sessions_store.rename_session(session, SESSION_TITLE)
        self._quick_turns += 2
        self._refresh_sessions_list(self.active_session_id)
        if session == self.active_session_id:
            self._render_active_chat()

    def _log_quick_times(self, request: dict[str, Any]) -> None:
        now, start = time.monotonic(), request["started"]
        sent = request["sent_at"] or request["read_at"]
        first = request["first_at"] or now
        what = "immagine" if request["sent_image"] else "testo"
        self._append_log(
            "System",
            f"Risposta rapida ({what}): lettura {request['read_at'] - start:.1f} s, invio Bluetooth "
            f"{sent - request['read_at']:.1f} s, prima parola {first - sent:.1f} s dopo, totale {now - start:.1f} s",
        )

    def _close_quick_flow(self) -> None:
        self.quick.hide()
        if self._quick_last and self._quick_last.get("image"):
            Path(self._quick_last["image"]).unlink(missing_ok=True)
