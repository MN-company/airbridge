// Phone-side bridge logic, independent from the DOM and from Web Bluetooth:
// it owns a protocol session, answers prompts through the chosen AI service, and talks to
// a "link" object that knows how to write packets.

import { PROVIDERS, shortList, streamGenerate } from "./providers.js";

export const APP_VERSION = "2.1.0";
export const CAPS = ["images", "web_search", "thinking", "cancel", "partial_delta"];
const PARTIAL_MIN_CHARS = 24;
const PARTIAL_MAX_WAIT_MS = 150;
const TICK_MS = 100;

function randomBytes(length) {
  const out = new Uint8Array(length);
  crypto.getRandomValues(out);
  return out;
}

function hex(bytes) {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export class BridgeController {
  /**
   * @param protocol  loaded protocol core (see protocol.js)
   * @param storage   {get(key), set(key, value)} persistent string store
   * @param ui        callbacks: onState, onLog, onNeedCode
   * @param settings  () => ({provider, apiKey, model, baseUrl, models, maxPacket})
   */
  constructor({ protocol, storage, ui = {}, settings, fetchImpl, deviceName = "iPhone" }) {
    this.protocol = protocol;
    this.storage = storage;
    this.ui = ui;
    this.settings = settings;
    this.fetchImpl = fetchImpl;
    this.deviceName = deviceName;
    this.session = null;
    this.link = null;
    this.timer = null;
    this.pumping = false;
    this.jobs = new Map();
    this.state = "idle";
    this.peerCaps = [];
  }

  get deviceId() {
    let id = this.storage.get("deviceId");
    if (!id) {
      id = `web-${hex(randomBytes(8))}`;
      this.storage.set("deviceId", id);
    }
    return id;
  }

  get keys() {
    try {
      return JSON.parse(this.storage.get("keys") || "{}");
    } catch (_) {
      return {};
    }
  }

  _saveKey(peerId, key) {
    const keys = this.keys;
    if (key) keys[peerId] = key;
    else delete keys[peerId];
    this.storage.set("keys", JSON.stringify(keys));
  }

  forgetAllKeys() {
    this.storage.set("keys", "{}");
  }

  _setState(state, detail = {}) {
    this.state = state;
    this.ui.onState?.(state, detail);
  }

  _log(text) {
    this.ui.onLog?.(text);
  }

  /** The Bluetooth link is up. `link.write(bytes)` must return a promise. */
  onLinkUp(link) {
    this.onLinkDown(true);
    const { maxPacket, model } = this.settings();
    this.link = link;
    this.session = this.protocol.createSession({
      gattRole: "central",
      role: "bridge",
      app: "web",
      appVersion: APP_VERSION,
      caps: CAPS,
      deviceId: this.deviceId,
      deviceName: this.deviceName,
      maxPacket: maxPacket || 180,
      handshakePacket: 20,
      keys: this.keys,
      extra: { defaultModel: model || "" },
    });
    this.session.linkUp(randomBytes(16));
    this._setState("handshake");
    this.timer = setInterval(() => this._tick(), TICK_MS);
    this._pump();
  }

  onLinkDown(silent = false) {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    for (const job of this.jobs.values()) job.abort.abort();
    this.jobs.clear();
    if (this.session) this.session.close();
    this.session = null;
    this.link = null;
    this.peerCaps = [];
    if (!silent) this._setState("disconnected");
  }

  onPacket(bytes) {
    if (!this.session) return;
    this.session.receive(bytes);
    this._drain();
  }

  submitCode(code) {
    if (!this.session) return;
    try {
      this.session.submitCode(String(code).trim());
      this._setState("handshake");
      this._pump();
    } catch (error) {
      this._log(`Codice non inviato: ${error.message}`);
    }
  }

  _tick() {
    if (!this.session) return;
    this.session.tick();
    this._drain();
  }

  _drain() {
    for (let event = this.session?.pollEvent(); event; event = this.session?.pollEvent()) {
      if (event.kind === "message") this._onMessage(event.message, event.image);
      else this._onEvent(event);
    }
    this._pump();
  }

  async _pump() {
    if (this.pumping) return;
    this.pumping = true;
    try {
      while (this.session && this.link) {
        const packet = this.session.pollPacket();
        if (!packet) break;
        try {
          await this.link.write(packet);
        } catch (error) {
          // The protocol core resends what the peer reports missing.
          this._log(`Scrittura Bluetooth fallita: ${error.message}`);
          break;
        }
      }
    } finally {
      this.pumping = false;
    }
  }

  _onEvent(event) {
    switch (event.event) {
      case "need_code":
        this._setState("need_code", { reason: event.reason, peer: event.peer });
        this.ui.onNeedCode?.(event.reason, event.peer);
        break;
      case "paired":
        this._saveKey(event.peerId, event.key);
        this._log(`Abbinato con ${event.peer?.deviceName || event.peerId}`);
        break;
      case "forget_key":
        this._saveKey(event.peerId, null);
        break;
      case "ready":
        this.peerCaps = event.peer?.caps || [];
        this.sendInfo();
        this._setState("ready", { peer: event.peer, protocol: event.protocol, maxPacket: event.maxPacket });
        this._log(`Collegato a ${event.peer?.deviceName || "computer"} (protocollo ${event.protocol})`);
        break;
      case "auth_failed":
        this._setState("auth_failed", { reason: event.reason });
        this._log(`Abbinamento rifiutato: ${event.reason}`);
        break;
      case "message_lost":
      case "send_failed":
      case "bad_message":
        this._log(`Avviso collegamento: ${event.event}`);
        break;
      default:
        break;
    }
  }

  _send(message) {
    if (!this.session) return;
    try {
      this.session.sendJson(message);
    } catch (error) {
      this._log(`Invio fallito: ${error.message}`);
    }
    this._pump();
  }

  /** Tell the computer which service and models are available here. */
  sendInfo() {
    if (!this.session || !this.peerCaps.includes("bridge_info")) return;
    const { provider, model, models } = this.settings();
    this._send({
      type: "bridge_info",
      messageId: "bridge-info",
      provider: PROVIDERS[provider]?.name || "",
      defaultModel: model || "",
      models: shortList(models || [], model),
    });
  }

  _onMessage(message, image) {
    const id = String(message.messageId || "");
    switch (message.type) {
      case "prompt":
        this._runPrompt(id, message, image);
        break;
      case "cancel": {
        const target = String(message.targetMessageId || id);
        const job = this.jobs.get(target);
        if (job) {
          job.abort.abort();
          this._send({ type: "status", messageId: target, state: "canceled" });
        } else {
          this._send({ type: "status", messageId: target, state: "not-running" });
        }
        break;
      }
      case "ping":
        this._send({ type: "pong", messageId: id, clientTsMs: message.clientTsMs ?? null, serverTsMs: Date.now() });
        break;
      default:
        this._send({ type: "error", messageId: id || "unknown", error: `Unsupported request type: ${message.type}` });
    }
  }

  async _runPrompt(id, request, image) {
    if (!String(request.prompt || "").trim()) {
      this._send({ type: "error", messageId: id, error: "Prompt is empty" });
      return;
    }
    const settings = this.settings();
    const chosenModel = String(request.model || "").trim() || settings.model;
    const abort = new AbortController();
    this.jobs.set(id, { abort });
    this._log(`Richiesta ${id.slice(0, 8)}${image ? " con immagine" : ""} → ${chosenModel || "?"}`);
    this._send({ type: "status", messageId: id, state: "processing" });

    const pending = { answer: "", thought: "" };
    const seq = { answer: 0, thought: 0 };
    let lastFlush = Date.now();
    const flush = (force) => {
      for (const channel of ["thought", "answer"]) {
        const text = pending[channel];
        if (!text) continue;
        if (!force && text.length < PARTIAL_MIN_CHARS && Date.now() - lastFlush < PARTIAL_MAX_WAIT_MS) continue;
        pending[channel] = "";
        this._send({ type: "partial", messageId: id, channel, seq: seq[channel]++, delta: text });
        lastFlush = Date.now();
      }
    };

    try {
      const result = await streamGenerate({
        settings,
        model: chosenModel,
        info: (settings.models || []).find((m) => m.id === chosenModel),
        request,
        imageBytes: image,
        signal: abort.signal,
        fetchImpl: this.fetchImpl,
        onDelta: (channel, text) => {
          if (channel === "thought" && !request.includeThoughts) return;
          pending[channel] += text;
          flush(false);
        },
      });
      flush(true);
      let text = result.text;
      if (result.sources.length && !/https?:\/\//.test(text)) {
        text += "\n\nFonti:\n" + result.sources.slice(0, 6).map((s) => `- [${s.title}](${s.uri})`).join("\n");
      }
      const reply = { type: "result", messageId: id, text };
      if (request.includeThoughts && result.thought.trim()) reply.thought = result.thought;
      this._send(reply);
      this._log(`Risposta ${id.slice(0, 8)} inviata (${text.length} caratteri)`);
    } catch (error) {
      if (abort.signal.aborted) {
        this._log(`Richiesta ${id.slice(0, 8)} annullata`);
      } else {
        this._send({ type: "error", messageId: id, error: String(error.message || error) });
        this._log(`Errore ${id.slice(0, 8)}: ${error.message || error}`);
      }
    } finally {
      this.jobs.delete(id);
    }
  }
}
