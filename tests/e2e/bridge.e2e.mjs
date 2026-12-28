// End-to-end test of the iPhone bridge: the real page in Chromium on one
// side, the real desktop client on the other, joined by a fake Bluetooth
// link that can lose packets. AI services are mocked. Run: node tests/e2e/bridge.e2e.mjs
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { createInterface } from "node:readline";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");
const shots = process.env.E2E_SHOTS || "";
const MIME = { ".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm" };

const server = createServer(async (req, res) => {
  const name = req.url.split("?")[0].replace(/\/$/, "/index.html");
  try {
    const body = await readFile(path.join(root, "docs", name));
    res.writeHead(200, { "Content-Type": MIME[path.extname(name)] || "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const base = `http://127.0.0.1:${server.address().port}`;

// ── Desktop peer ───────────────────────────────────────────────────────
const peer = spawn("python3", [path.join(here, "desktop_peer.py")], { stdio: ["pipe", "pipe", "inherit"] });
const desktopEvents = [];
const waiters = [];
let page;
const link = { toPage: 0, toDesktop: 0, dropToPage: () => false, dropToDesktop: () => false, dropped: 0, up: true };

function toPeer(obj) {
  peer.stdin.write(JSON.stringify(obj) + "\n");
}

createInterface({ input: peer.stdout }).on("line", (line) => {
  const msg = JSON.parse(line);
  if (msg.op === "notify") {
    link.toPage += 1;
    if (!link.up || link.dropToPage(link.toPage, msg.hex)) {
      link.dropped += 1;
      return;
    }
    page?.evaluate((hex) => window.__bleNotify(hex), msg.hex).catch(() => {});
    return;
  }
  desktopEvents.push(msg);
  for (const w of [...waiters]) w();
});

function waitDesktop(predicate, what, timeout = 15000) {
  return new Promise((resolve, reject) => {
    let seen = 0;
    const timer = setTimeout(() => {
      waiters.splice(waiters.indexOf(check), 1);
      reject(new Error(`timeout waiting for desktop: ${what}`));
    }, timeout);
    function check() {
      for (; seen < desktopEvents.length; seen++) {
        if (predicate(desktopEvents[seen])) {
          clearTimeout(timer);
          waiters.splice(waiters.indexOf(check), 1);
          resolve(desktopEvents[seen]);
          return;
        }
      }
    }
    waiters.push(check);
    check();
  });
}
const ev = (type, extra = () => true) => (m) => m.op === "event" && m.event.type === type && extra(m.event);
const incoming = (id, type) => ev("incoming", (e) => e.message.messageId === id && e.message.type === type);

// ── Browser with a fake Web Bluetooth and fake AI services ────────────────
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 });
const calls = [];
let aiMode = "ok";
await context.route("https://generativelanguage.googleapis.com/**", async (route) => {
  const request = route.request();
  const url = new URL(request.url());
  assert.equal(url.searchParams.get("key"), null, "the API key must not travel in the URL");
  assert.equal(request.headers()["x-goog-api-key"], "TEST-KEY");
  if (request.method() === "GET") {
    return route.fulfill({
      json: {
        models: [
          { name: "models/gemini-test-flash", supportedGenerationMethods: ["generateContent"] },
          { name: "models/gemini-test-pro", supportedGenerationMethods: ["generateContent"] },
          { name: "models/embedding-x", supportedGenerationMethods: ["embedContent"] },
        ],
      },
    });
  }
  const body = request.postDataJSON();
  calls.push({ url: url.pathname, body });
  if (aiMode === "error") {
    return route.fulfill({ status: 429, json: { error: { message: "Quota exceeded" } } });
  }
  if (aiMode === "slow") await new Promise((r) => setTimeout(r, 4000));
  const chunk = (parts) => `data: ${JSON.stringify({ candidates: [{ content: { parts } }] })}\n\n`;
  const answer = "La risposta è **quarantadue**. ".repeat(30);
  const pieces = answer.match(/.{1,40}/gs);
  const sse = chunk([{ text: "Sto ragionando…", thought: true }]) + pieces.map((p) => chunk([{ text: p }])).join("");
  return route.fulfill({ status: 200, contentType: "text/event-stream", body: sse });
});

const DEEPSEEK = "~deepseek/deepseek-flash-latest";
await context.route("https://openrouter.ai/**", async (route) => {
  const request = route.request();
  const url = new URL(request.url());
  const auth = request.headers()["authorization"];
  assert.ok(!request.url().includes("OR-KEY"), "the API key must not travel in the URL");
  if (url.pathname === "/api/v1/key") {
    return auth === "Bearer OR-KEY" ? route.fulfill({ json: { data: {} } }) : route.fulfill({ status: 401, json: { error: { message: "User not found" } } });
  }
  if (url.pathname === "/api/v1/models") {
    const model = (id, input, reasoning) => ({ id, architecture: { input_modalities: input, output_modalities: ["text"] }, reasoning });
    return route.fulfill({ json: { data: [
      model("vendor/text-only", ["text"]),
      model("google/gemini-x", ["text", "image"], { mandatory: true }),
      model(DEEPSEEK, ["text", "image"], { mandatory: false, supported_efforts: ["max", "high", "low", "none"] }),
      model(`${DEEPSEEK}:tee`, ["text"]),
      { id: "vendor/painter", architecture: { input_modalities: ["text"], output_modalities: ["image"] } },
    ] } });
  }
  assert.equal(url.pathname, "/api/v1/chat/completions");
  assert.equal(auth, "Bearer OR-KEY");
  calls.push({ url: url.pathname, body: request.postDataJSON() });
  const chunk = (delta) => `data: ${JSON.stringify({ choices: [{ delta }] })}\n\n`;
  const body = aiMode === "midstream"
    ? chunk({ content: "Inizio" }) + `data: ${JSON.stringify({ error: { code: 502, message: "Provider disconnected" } })}\n\n`
    : ": OPENROUTER PROCESSING\n\n" + chunk({ reasoning: "Ci penso. " }) + chunk({ content: "Ciao " }) + chunk({ content: "da DeepSeek" }) +
      chunk({ annotations: [{ type: "url_citation", url_citation: { url: "https://example.com/a", title: "Esempio" } }] }) + "data: [DONE]\n\n";
  return route.fulfill({ status: 200, contentType: "text/event-stream", body });
});
await context.route("https://ai.example.test/**", async (route) => {
  if (route.request().method() === "GET") return route.fulfill({ json: { data: [{ id: "local-model" }] } });
  calls.push({ url: route.request().url(), body: route.request().postDataJSON() });
  return route.fulfill({ status: 200, contentType: "text/event-stream", body: `data: ${JSON.stringify({ choices: [{ delta: { content: "Locale" } }] })}\n\n` });
});

await context.exposeFunction("__bleWrite", (hex) => {
  link.toDesktop += 1;
  if (!link.up || link.dropToDesktop(link.toDesktop, hex)) {
    link.dropped += 1;
    return;
  }
  toPeer({ op: "write", hex });
});
await context.addInitScript(() => {
  const toHex = (v) => Array.from(new Uint8Array(v.buffer || v, v.byteOffset || 0, v.byteLength), (b) => b.toString(16).padStart(2, "0")).join("");
  let notifyListeners = [];
  const disconnectListeners = [];
  const gatt = {
    connected: false,
    async connect() {
      gatt.connected = true;
      notifyListeners = [];
      return {
        async getPrimaryService() {
          return {
            async getCharacteristic(uuid) {
              return {
                uuid,
                addEventListener: (type, fn) => type === "characteristicvaluechanged" && notifyListeners.push(fn),
                async startNotifications() {},
                async writeValueWithoutResponse(v) { await window.__bleWrite(toHex(v)); },
                async writeValueWithResponse(v) { await window.__bleWrite(toHex(v)); },
              };
            },
          };
        },
      };
    },
    disconnect() {
      gatt.connected = false;
      disconnectListeners.forEach((fn) => fn());
    },
  };
  const device = { name: "AirBridge", gatt, addEventListener: (type, fn) => type === "gattserverdisconnected" && disconnectListeners.push(fn) };
  window.__bleRequests = [];
  Object.defineProperty(navigator, "bluetooth", {
    configurable: true,
    value: { requestDevice: async (options) => { window.__bleRequests.push(options); return device; } },
  });
  window.__bleNotify = (hex) => {
    if (!gatt.connected) return;
    const bytes = Uint8Array.from(hex.match(/../g) || [], (h) => parseInt(h, 16));
    const event = { target: { value: new DataView(bytes.buffer) } };
    notifyListeners.forEach((fn) => fn(event));
  };
  window.__bleDrop = () => gatt.disconnect();
});

const pageErrors = [];
async function openPage() {
  page = await context.newPage();
  page.on("pageerror", (e) => pageErrors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && pageErrors.push(m.text()));
  await page.goto(`${base}/bridge/`);
  await page.waitForFunction(() => document.getElementById("connect") && !document.getElementById("connect").disabled);
}
const stateOf = () => page.locator("#state").getAttribute("data-state");
const waitState = (s) => page.waitForFunction((want) => document.getElementById("state").dataset.state === want, s, { timeout: 15000 });
const shot = async (name) => shots && page.screenshot({ path: path.join(shots, name), fullPage: true });

let failed = null;
try {
  await waitDesktop((m) => m.op === "advertising", "advertising");

  // 1. First run: key, models, pairing with the 6-digit code.
  await openPage();
  await shot("bridge-1-idle.png");
  // OpenRouter with DeepSeek is the default, before any key is typed.
  assert.equal(await page.inputValue("#provider"), "openrouter");
  await page.waitForFunction((id) => document.getElementById("model").value === id && /Manca la chiave/.test(document.getElementById("provider-note").textContent), DEEPSEEK);
  assert.deepEqual(await page.locator("#model option").allTextContents(), [DEEPSEEK, "google/gemini-x", "vendor/text-only", `${DEEPSEEK}:tee`].sort((a, b) => (b === DEEPSEEK) - (a === DEEPSEEK) || a.localeCompare(b)));
  await page.fill("#api-key", "WRONG");
  await page.click("#save");
  await page.waitForFunction(() => /401.*User not found/.test(document.getElementById("provider-note").textContent));
  await page.fill("#api-key", "OR-KEY");
  await page.click("#save");
  await page.waitForFunction(() => /Tutto pronto/.test(document.getElementById("provider-note").textContent));

  // First the Google service, used by the transport checks below.
  await page.selectOption("#provider", "google");
  assert.equal(await page.inputValue("#api-key"), "", "each service has its own key");
  await page.fill("#api-key", "TEST-KEY");
  await page.click("#save");
  await page.waitForFunction(() => document.getElementById("model").value === "gemini-test-flash");
  assert.deepEqual(await page.locator("#model option").allTextContents(), ["gemini-test-flash", "gemini-test-pro"]);

  await page.click("#connect");
  const pairing = await waitDesktop(ev("pairing_code"), "pairing code");
  assert.match(pairing.event.code, /^\d{6}$/);
  await waitState("need_code");
  await shot("bridge-2-code.png");
  assert.deepEqual(await page.evaluate(() => window.__bleRequests[0].filters[0].services), ["8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c11"]);

  // A wrong code is refused and nothing becomes ready.
  const wrong = pairing.event.code === "000000" ? "111111" : "000000";
  await page.fill("#code", wrong);
  await page.click("#code-form button");
  await waitDesktop(ev("status", (e) => /sbagliato/.test(e.text)), "wrong code notice");
  await page.waitForFunction(() => /sbagliato/i.test(document.getElementById("pairing-text").textContent));
  assert.equal(desktopEvents.some(ev("connected")), false);

  await page.fill("#code", pairing.event.code);
  await page.click("#code-form button");
  const connected = await waitDesktop(ev("connected"), "connected");
  assert.equal(connected.event.bridge, "iphone");
  assert.equal(connected.event.protocol, 2);
  assert.equal(connected.event.default_model, "gemini-test-flash");
  assert.ok(connected.event.caps.includes("images") && !connected.event.caps.includes("containers"));
  await waitDesktop(ev("paired"), "paired");
  await waitState("ready");
  assert.equal(connected.event.encrypted, true);
  assert.match(await page.locator("#state-detail").textContent(), /messaggi cifrati/);
  await shot("bridge-3-ready.png");

  // 2. Prompt with a screenshot over a lossy link, streamed answer back.
  link.dropToPage = (n) => n % 9 === 0;
  link.dropToDesktop = (n) => n % 7 === 0;
  toPeer({ op: "prompt", tag: "image", prompt: "Cosa vedi?", image: true, thinking: true, web: true,
           context: [{ source: "manuale.pdf", page: 3, text: "Il valore è quarantadue." }],
           memory: [{ role: "user", text: "ciao" }, { role: "assistant", text: "ciao a te" }] });
  const req1 = await waitDesktop((m) => m.op === "request" && m.tag === "image", "request id");
  const result1 = await waitDesktop(incoming(req1.id, "result"), "result over lossy link", 40000);
  assert.equal(result1.event.message.text, "La risposta è **quarantadue**. ".repeat(30));
  assert.equal(result1.event.message.thought, "Sto ragionando…");
  const partials = desktopEvents.filter(incoming(req1.id, "partial")).map((m) => m.event.message);
  const answerPartials = partials.filter((p) => p.channel === "answer");
  assert.ok(answerPartials.length >= 3, "the answer should stream in several steps");
  for (let i = 1; i < answerPartials.length; i++) {
    assert.ok(answerPartials[i].text.startsWith(answerPartials[i - 1].text), "streamed text must only grow");
  }
  assert.ok(result1.event.message.text.startsWith(answerPartials.at(-1).text));
  assert.ok(link.dropped > 5, `the link should have lost packets (lost ${link.dropped})`);
  const call = calls.at(-1);
  assert.equal(call.url, "/v1beta/models/gemini-test-flash:streamGenerateContent");
  const parts = call.body.contents[0].parts;
  assert.match(parts[0].text, /QUESTION:\nCosa vedi\?/);
  assert.match(parts[0].text, /\[DOC 1\] manuale\.pdf - page 3/);
  assert.match(parts[0].text, /- ASSISTANT: ciao a te/);
  assert.ok(parts[1].inlineData.data.length > 1000 && /^image\//.test(parts[1].inlineData.mimeType));
  assert.deepEqual(call.body.tools, [{ google_search: {} }]);
  assert.equal(call.body.generationConfig.thinkingConfig.includeThoughts, true);
  link.dropToPage = link.dropToDesktop = () => false;

  // 3. Model override from the desktop, Gemini error reported back.
  aiMode = "error";
  toPeer({ op: "prompt", tag: "err", prompt: "Altro", model: "gemini-test-pro" });
  const req2 = await waitDesktop((m) => m.op === "request" && m.tag === "err", "request id");
  const error2 = await waitDesktop(incoming(req2.id, "error"), "error");
  assert.match(error2.event.message.error, /429.*Quota exceeded/);
  assert.equal(calls.at(-1).url, "/v1beta/models/gemini-test-pro:streamGenerateContent");

  // 4. Cancel a running request.
  aiMode = "slow";
  toPeer({ op: "prompt", tag: "slow", prompt: "Lenta" });
  const req3 = await waitDesktop((m) => m.op === "request" && m.tag === "slow", "request id");
  await waitDesktop(incoming(req3.id, "status"), "processing status");
  toPeer({ op: "cancel", id: req3.id });
  await waitDesktop(ev("incoming", (e) => e.message.messageId === req3.id && e.message.state === "canceled"), "canceled");
  aiMode = "ok";

  // 5. Containers are not offered by this bridge: refused on the desktop.
  toPeer({ op: "containers" });
  await waitDesktop(ev("error", (e) => /non supporta/.test(e.text)), "containers refused");

  // 6. Page reload: reconnects with the stored key, no code.
  const before = desktopEvents.length;
  await page.close();
  await openPage();
  assert.equal(await page.inputValue("#api-key"), "TEST-KEY");
  await page.click("#connect");
  await waitState("ready");
  const again = await waitDesktop((m) => desktopEvents.indexOf(m) >= before && ev("connected")(m), "reconnected");
  assert.equal(again.event.protocol, 2);
  assert.equal(desktopEvents.slice(before).some(ev("pairing_code")), false, "no code on reconnect");
  toPeer({ op: "prompt", tag: "after", prompt: "Ancora" });
  const req4 = await waitDesktop((m) => m.op === "request" && m.tag === "after", "request id");
  await waitDesktop(incoming(req4.id, "result"), "result after reconnect");

  // 6b. Switch to OpenRouter while linked: the desktop learns the new models.
  const ask = async (tag, extra) => {
    toPeer({ op: "prompt", tag, prompt: "Novità?", ...extra });
    return (await waitDesktop((m) => m.op === "request" && m.tag === tag, "request id")).id;
  };
  await page.selectOption("#provider", "openrouter");
  assert.equal(await page.inputValue("#api-key"), "OR-KEY");
  const info = await waitDesktop(ev("incoming", (e) => e.message.type === "bridge_info" && e.message.provider === "OpenRouter" && e.message.models.length === 1), "bridge info");
  assert.deepEqual(info.event.message.models, [DEEPSEEK]);
  assert.ok(!JSON.stringify(desktopEvents).includes("OR-KEY"), "the key must never reach the computer");
  await shot("bridge-4-openrouter.png");

  const or1 = await ask("or1", { image: true, thinking: true, web: true });
  const orResult = (await waitDesktop(incoming(or1, "result"), "openrouter result")).event.message;
  assert.equal(orResult.text, "Ciao da DeepSeek\n\nFonti:\n- [Esempio](https://example.com/a)");
  assert.equal(orResult.thought.trim(), "Ci penso.");
  const sent = calls.at(-1).body;
  assert.equal(sent.model, DEEPSEEK);
  assert.match(sent.messages[0].content[1].image_url.url, /^data:image\/[a-z]+;base64,.{1000}/);
  assert.deepEqual(sent.tools, [{ type: "openrouter:web_search", parameters: { engine: "auto", max_results: 5, max_total_results: 15 } }]);
  assert.notEqual(sent.reasoning.effort, "none");
  assert.equal(sent.reasoning.exclude, false);

  const or2 = await ask("or2", { model: "google/gemini-x", web: true });
  await waitDesktop(incoming(or2, "result"), "google model through openrouter");
  assert.equal(calls.at(-1).body.tools[0].parameters.engine, "native", "Google models search on Google");
  assert.deepEqual(calls.at(-1).body.reasoning, { exclude: true }, "mandatory reasoning is not switched off");

  const or3 = await ask("or3", {});
  await waitDesktop(incoming(or3, "result"), "plain result");
  assert.deepEqual(calls.at(-1).body.reasoning, { effort: "none" });
  assert.equal(calls.at(-1).body.tools, undefined);

  const or4 = await ask("or4", { model: "vendor/text-only", image: true });
  assert.match((await waitDesktop(incoming(or4, "error"), "image refused")).event.message.error, /non legge le immagini/);
  aiMode = "midstream";
  const or5 = await ask("or5", {});
  assert.match((await waitDesktop(incoming(or5, "error"), "midstream error")).event.message.error, /Provider disconnected/);
  aiMode = "ok";

  // 6c. Any OpenAI-compatible service; plain http is refused.
  await page.selectOption("#provider", "custom");
  await page.fill("#base-url", "http://ai.example.test/v1");
  await page.click("#save");
  await page.waitForFunction(() => /https/.test(document.getElementById("provider-note").textContent));
  await page.fill("#base-url", "https://ai.example.test/v1/");
  await page.click("#save");
  await page.waitForFunction(() => document.getElementById("model").value === "local-model");
  const c1 = await ask("c1", {});
  assert.equal((await waitDesktop(incoming(c1, "result"), "custom result")).event.message.text, "Locale");
  assert.equal(calls.at(-1).url, "https://ai.example.test/v1/chat/completions");
  const c2 = await ask("c2", { web: true });
  assert.match((await waitDesktop(incoming(c2, "error"), "no web search")).event.message.error, /ricerca web/);

  // 7. Bluetooth drop: the page reconnects on its own.
  const mark = desktopEvents.length;
  await page.evaluate(() => window.__bleDrop());
  await waitState("disconnected");
  await waitDesktop((m) => desktopEvents.indexOf(m) >= mark && ev("connected")(m), "auto reconnect", 20000);
  await waitState("ready");

  // 8. A stranger without the key or the code gets nothing.
  await page.evaluate(() => localStorage.setItem("airbridge.keys", JSON.stringify({ "desktop-e2e": `s1:${"00".repeat(32)}` })));
  const mark2 = desktopEvents.length;
  await page.reload();
  await page.waitForFunction(() => !document.getElementById("connect").disabled);
  await page.click("#connect");
  await waitState("need_code");
  await waitDesktop((m) => desktopEvents.indexOf(m) >= mark2 && ev("pairing_code")(m), "new pairing code");
  toPeer({ op: "prompt", tag: "stranger", prompt: "segreto" });
  await waitDesktop((m) => desktopEvents.indexOf(m) >= mark2 && ev("error", (e) => /Non collegato/.test(e.text))(m), "prompt refused while unpaired");
  const leaked = await page.evaluate(() => document.getElementById("log").textContent.includes("Richiesta"));
  assert.equal(leaked, false);

  assert.deepEqual(pageErrors.filter((e) => !/401|429/.test(e)), []);
  console.log(`OK bridge e2e - packets desktop->page ${link.toPage}, page->desktop ${link.toDesktop}, lost on purpose ${link.dropped}`);
} catch (error) {
  failed = error;
  console.error("FAILED:", error.message);
  console.error("last desktop events:", JSON.stringify(desktopEvents.filter((m) => m.op === "event").slice(-8), null, 1));
  console.error("page state:", await stateOf().catch(() => "?"), "| page errors:", pageErrors);
} finally {
  toPeer({ op: "quit" });
  await browser.close();
  server.close();
  setTimeout(() => peer.kill(), 500);
}
process.exitCode = failed ? 1 : 0;
