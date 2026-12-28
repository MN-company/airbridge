// Page glue: DOM, storage and Web Bluetooth. Logic lives in bridge.js.

import { loadProtocol } from "./protocol.js";
import { BridgeController } from "./bridge.js";
import { DEFAULT_PROVIDER, PROVIDERS, listModels, pickModel } from "./providers.js";

// Desktop-hosted link ("topology B"): the computer is the GATT peripheral.
const SERVICE_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c11";
const TO_DESKTOP_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c12"; // phone writes
const FROM_DESKTOP_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c13"; // phone is notified
const MAX_PACKET = 180;
const ACKED_WRITE_EVERY = 8;
const RECONNECT_DELAYS_MS = [1000, 2000, 4000, 8000];

const $ = (id) => document.getElementById(id);
const storage = {
  get: (key) => localStorage.getItem(`airbridge.${key}`),
  set: (key, value) => localStorage.setItem(`airbridge.${key}`, value),
};

const STATE_TEXT = {
  idle: ["Non collegato", "Avvia AirBridge sul computer in modalità iPhone, poi tocca Collega."],
  connecting: ["Collegamento in corso…", "Cerco il computer via Bluetooth."],
  handshake: ["Collegato, verifica in corso…", "Le due parti si stanno riconoscendo."],
  need_code: ["Serve il codice di abbinamento", "Guarda il codice mostrato sul computer."],
  ready: ["Pronto", "Il computer può inviare richieste."],
  auth_failed: ["Abbinamento rifiutato", "Tocca Collega per riprovare."],
  disconnected: ["Scollegato", "Provo a ricollegarmi da solo finché la pagina resta aperta."],
  error: ["Errore", ""],
};

const logLines = [];
function log(text) {
  const time = new Date().toLocaleTimeString("it-IT");
  logLines.push(`${time}  ${text}`);
  while (logLines.length > 80) logLines.shift();
  $("log").textContent = logLines.join("\n");
  $("log").scrollTop = $("log").scrollHeight;
}

function showState(state, detail = {}) {
  const [title, hint] = STATE_TEXT[state] || [state, ""];
  $("state").dataset.state = state;
  $("state-text").textContent = title;
  let text = detail.text || hint;
  if (state === "ready" && detail.peer) {
    text = `${detail.peer.deviceName || "Computer"} · ${detail.encrypted ? "messaggi cifrati" : "messaggi non cifrati"}`;
  }
  if (state === "auth_failed" && detail.reason === "locked") text = "Troppi codici sbagliati. Aspetta mezzo minuto, poi ricollega.";
  if (state === "auth_failed" && detail.reason === "peer_too_old") text = "Sul computer c'è una versione vecchia di AirBridge: aggiornala e ricollega.";
  $("state-detail").textContent = text;
  $("pairing").hidden = state !== "need_code";
  if (state === "need_code") {
    $("pairing-text").textContent =
      detail.reason === "bad_code"
        ? "Codice sbagliato. Riprova con il codice mostrato sul computer."
        : "Scrivi il codice di 6 cifre mostrato sul computer.";
    $("code").value = "";
    $("code").focus();
  }
  const linked = ["handshake", "need_code", "ready"].includes(state);
  $("disconnect").hidden = !linked && !device;
  $("connect").hidden = linked;
  $("connect").disabled = linked || state === "connecting";
}

let controller = null;
let device = null;
let wantConnected = false;
let reconnectAttempt = 0;
let wakeLock = null;

async function keepAwake() {
  try {
    if (!wakeLock && "wakeLock" in navigator && document.visibilityState === "visible") {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => { wakeLock = null; });
    }
  } catch (_) {
    // Not supported or refused: the on-page note already tells the user.
  }
}

function makeLink(characteristic) {
  let count = 0;
  return {
    async write(bytes) {
      count += 1;
      const withoutResponse = typeof characteristic.writeValueWithoutResponse === "function";
      if (withoutResponse && count % ACKED_WRITE_EVERY !== 0) {
        try {
          await characteristic.writeValueWithoutResponse(bytes);
          return;
        } catch (_) {
          // fall through to an acknowledged write
        }
      }
      if (typeof characteristic.writeValueWithResponse === "function") {
        await characteristic.writeValueWithResponse(bytes);
      } else {
        await characteristic.writeValue(bytes);
      }
    },
  };
}

async function openLink() {
  showState("connecting");
  const server = await device.gatt.connect();
  const service = await server.getPrimaryService(SERVICE_UUID);
  const toDesktop = await service.getCharacteristic(TO_DESKTOP_UUID);
  const fromDesktop = await service.getCharacteristic(FROM_DESKTOP_UUID);
  fromDesktop.addEventListener("characteristicvaluechanged", (event) => {
    const view = event.target.value;
    controller.onPacket(new Uint8Array(view.buffer, view.byteOffset, view.byteLength).slice());
  });
  await fromDesktop.startNotifications();
  reconnectAttempt = 0;
  controller.onLinkUp(makeLink(toDesktop));
  keepAwake();
}

function scheduleReconnect() {
  if (!wantConnected || !device) return;
  const delay = RECONNECT_DELAYS_MS[Math.min(reconnectAttempt, RECONNECT_DELAYS_MS.length - 1)];
  reconnectAttempt += 1;
  setTimeout(async () => {
    if (!wantConnected || !device || device.gatt.connected) return;
    try {
      await openLink();
    } catch (error) {
      log(`Ricollegamento fallito: ${error.message}`);
      showState("disconnected");
      scheduleReconnect();
    }
  }, delay);
}

async function connect() {
  try {
    device = await navigator.bluetooth.requestDevice({ filters: [{ services: [SERVICE_UUID] }] });
  } catch (error) {
    if (error.name !== "NotFoundError") log(`Selezione annullata: ${error.message}`);
    return;
  }
  wantConnected = true;
  device.addEventListener("gattserverdisconnected", () => {
    controller.onLinkDown();
    log("Collegamento Bluetooth perso");
    scheduleReconnect();
  });
  try {
    await openLink();
  } catch (error) {
    log(`Collegamento fallito: ${error.message}`);
    showState("error", { text: error.message });
    scheduleReconnect();
  }
}

function disconnect() {
  wantConnected = false;
  try {
    device?.gatt?.disconnect();
  } catch (_) {
    // already gone
  }
  controller.onLinkDown(true);
  device = null;
  showState("idle");
}

// 2.0 stored one Gemini key: keep it under its provider.
function migrateStorage() {
  const oldKey = storage.get("apiKey");
  if (oldKey !== null) {
    if (oldKey && !storage.get("apiKey.google")) storage.set("apiKey.google", oldKey);
    if (storage.get("model") && !storage.get("model.google")) storage.set("model.google", storage.get("model"));
    localStorage.removeItem("airbridge.apiKey");
    localStorage.removeItem("airbridge.model");
  }
}

let models = [];
let loadId = 0;

function currentSettings() {
  const saved = storage.get("provider");
  const provider = PROVIDERS[saved] ? saved : DEFAULT_PROVIDER;
  return {
    provider,
    apiKey: (storage.get(`apiKey.${provider}`) || "").trim(),
    model: storage.get(`model.${provider}`) || PROVIDERS[provider].defaultModel,
    baseUrl: storage.get("baseUrl") || "",
    models,
    maxPacket: MAX_PACKET,
  };
}

function fillModels(selected) {
  const select = $("model");
  const option = (id) => new Option(id, id, false, id === selected);
  const group = (label, items) => {
    const node = document.createElement("optgroup");
    node.label = label;
    node.append(...items.map((m) => option(m.id)));
    return node;
  };
  const featured = models.filter((m) => m.featured);
  if (featured.length) {
    select.replaceChildren(group("Sempre l'ultima versione", featured), group("Tutti", models.filter((m) => !m.featured)));
  } else if (models.length) {
    select.replaceChildren(...models.map((m) => option(m.id)));
  } else {
    select.replaceChildren(new Option(selected || "Salva per caricare i modelli", selected || ""));
  }
}

function showProvider() {
  const settings = currentSettings();
  const provider = PROVIDERS[settings.provider];
  $("provider").value = settings.provider;
  $("provider-info").textContent = provider.note;
  $("api-key").value = settings.apiKey;
  $("base-url").value = settings.baseUrl;
  $("base-url-row").hidden = settings.provider !== "custom";
  $("key-link").hidden = !provider.keyUrl;
  if (provider.keyUrl) $("key-link").href = provider.keyUrl;
  models = [];
  fillModels(settings.model);
}

async function refreshModels() {
  const id = ++loadId;
  const settings = currentSettings();
  const provider = PROVIDERS[settings.provider];
  const note = $("provider-note");
  if (provider.needsKey && !settings.apiKey && !provider.publicModels) {
    note.textContent = "Inserisci la chiave per caricare i modelli.";
    return;
  }
  note.textContent = "Carico i modelli…";
  try {
    const loaded = await listModels({ settings });
    if (id !== loadId) return; // the user switched service meanwhile
    models = loaded;
    const chosen = pickModel(settings.provider, models, storage.get(`model.${settings.provider}`));
    fillModels(chosen);
    storage.set(`model.${settings.provider}`, chosen);
    note.textContent = !models.length
      ? "Nessun modello disponibile per questa chiave."
      : provider.needsKey && !settings.apiKey
        ? "Manca la chiave: incollala e tocca Salva."
        : `Tutto pronto: ${models.length} modelli disponibili.`;
    controller?.sendInfo();
  } catch (error) {
    if (id === loadId) note.textContent = `Modelli non caricati: ${error.message}`;
  }
}

function saveProvider() {
  const { provider } = currentSettings();
  storage.set(`apiKey.${provider}`, $("api-key").value.trim());
  if (provider === "custom") storage.set("baseUrl", $("base-url").value.trim());
  refreshModels();
}

async function main() {
  if (!navigator.bluetooth) {
    $("unsupported").hidden = false;
    $("connect").disabled = true;
  }
  migrateStorage();
  $("provider").replaceChildren(...Object.entries(PROVIDERS).map(([id, p]) => new Option(p.name, id)));
  showProvider();

  const protocol = await loadProtocol(new URL("./airbridge_protocol.wasm", import.meta.url));
  controller = new BridgeController({
    protocol,
    storage,
    deviceName: /iPhone|iPad/.test(navigator.userAgent) ? "iPhone" : "Browser",
    settings: currentSettings,
    ui: { onState: showState, onLog: log },
  });

  $("connect").addEventListener("click", connect);
  $("disconnect").addEventListener("click", disconnect);
  $("save").addEventListener("click", saveProvider);
  $("provider").addEventListener("change", () => {
    storage.set("provider", $("provider").value);
    showProvider();
    refreshModels();
    controller.sendInfo();
  });
  $("model").addEventListener("change", () => {
    storage.set(`model.${currentSettings().provider}`, $("model").value);
    controller.sendInfo();
  });
  $("code-form").addEventListener("submit", (event) => {
    event.preventDefault();
    controller.submitCode($("code").value);
  });
  $("forget").addEventListener("click", () => {
    controller.forgetAllKeys();
    log("Computer abbinati dimenticati: al prossimo collegamento servirà il codice.");
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && wantConnected) keepAwake();
  });
  refreshModels();
}

main().catch((error) => {
  showState("error", { text: error.message });
  log(`Avvio fallito: ${error.message}`);
});
