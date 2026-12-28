// Adapter for OpenRouter and for any other service that speaks the OpenAI
// "chat completions" API. The key goes straight from the phone to the
// service, in the Authorization header.

import { buildContextualPrompt, bytesToBase64, describeError, makeCollector, readEvents } from "./common.js";

const EFFORT_ORDER = ["minimal", "low", "medium", "high", "xhigh", "max"];

/** Accepts https anywhere, plain http only on this same device. */
export function normalizeBaseUrl(value) {
  let url;
  try {
    url = new URL(String(value || "").trim());
  } catch (_) {
    throw new Error("Indirizzo del servizio non valido.");
  }
  const local = ["localhost", "127.0.0.1"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local)) {
    throw new Error("L'indirizzo del servizio deve iniziare con https://");
  }
  return (url.origin + url.pathname).replace(/\/+$/, "");
}

function effortFor(budget, supported) {
  const wanted = budget <= 2048 ? "low" : budget <= 8192 ? "medium" : "high";
  if (!Array.isArray(supported)) return wanted;
  const usable = EFFORT_ORDER.filter((e) => supported.includes(e));
  if (!usable.length) return null;
  const distance = (e) => Math.abs(EFFORT_ORDER.indexOf(e) - EFFORT_ORDER.indexOf(wanted));
  return usable.reduce((best, e) => (distance(e) < distance(best) ? e : best));
}

/** OpenRouter's unified `reasoning` object, or null to leave the model's default. */
export function buildReasoning(request, info) {
  const abilities = info?.reasoning;
  const budget = Number.isInteger(request.thinkingBudget) ? request.thinkingBudget : -1;
  if (!request.thinkingEnabled || budget === 0) {
    return abilities && !abilities.mandatory ? { effort: "none" } : { exclude: true };
  }
  const exclude = !request.includeThoughts;
  if (budget < 0) return { enabled: true, exclude };
  if (abilities?.supports_max_tokens) return { max_tokens: Math.max(1024, budget), exclude };
  const effort = effortFor(budget, abilities?.supported_efforts);
  return effort ? { effort, exclude } : { enabled: true, exclude };
}

export function buildRequestBody({ openrouter, model, request, imageBase64, info, today }) {
  const content = [{ type: "text", text: buildContextualPrompt(request, today) }];
  if (imageBase64 && request.imageMimeType) {
    content.push({ type: "image_url", image_url: { url: `data:${request.imageMimeType};base64,${imageBase64}` } });
  }
  const body = {
    model,
    stream: true,
    messages: [{ role: "user", content: content.length === 1 ? content[0].text : content }],
  };
  if (!openrouter) return body;
  body.reasoning = buildReasoning(request, info);
  if (request.enableWebSearch) {
    // Google's own models search on Google; the others use OpenRouter's engine.
    const engine = /^~?google\//.test(model) ? "native" : "auto";
    body.tools = [{ type: "openrouter:web_search", parameters: { engine, max_results: 5, max_total_results: 15 } }];
  }
  return body;
}

export function parseStreamChunk(payload) {
  const delta = payload?.choices?.[0]?.delta || {};
  return {
    answer: typeof delta.content === "string" ? delta.content : "",
    thought: String(delta.reasoning || delta.reasoning_content || ""),
    sources: (delta.annotations || [])
      .filter((a) => a?.type === "url_citation" && /^https?:\/\//.test(a.url_citation?.url || ""))
      .map((a) => ({ uri: a.url_citation.url, title: a.url_citation.title || a.url_citation.url })),
  };
}

export async function streamGenerate({ name, baseUrl, openrouter, apiKey, model, info, request, imageBytes, onDelta, signal, fetchImpl = fetch }) {
  if (request.enableWebSearch && !openrouter) {
    throw new Error("Questo servizio non offre la ricerca web: spegnila oppure usa OpenRouter.");
  }
  if (imageBytes && info?.image === false) {
    throw new Error(`Il modello ${model} non legge le immagini: scegline un altro.`);
  }
  const body = buildRequestBody({ openrouter, model, request, info, imageBase64: imageBytes ? bytesToBase64(imageBytes) : null });
  const headers = { "Content-Type": "application/json" };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  const response = await fetchImpl(`${baseUrl}/chat/completions`, { method: "POST", headers, body: JSON.stringify(body), signal });
  if (!response.ok) throw new Error(await describeError(name, response));
  const collector = makeCollector(onDelta);
  await readEvents(response, (payload) => {
    if (payload.error) throw new Error(`${name}: ${payload.error.message || "risposta interrotta"}`);
    collector.add(parseStreamChunk(payload));
  });
  return collector.result;
}

export async function listModels({ name, baseUrl, openrouter, apiKey, fetchImpl = fetch, signal }) {
  const headers = apiKey ? { Authorization: `Bearer ${apiKey}` } : {};
  if (openrouter && apiKey) {
    // The model list is public, so check the key separately.
    const check = await fetchImpl(`${baseUrl}/key`, { headers, signal });
    if (!check.ok) throw new Error(await describeError(name, check));
  }
  const response = await fetchImpl(`${baseUrl}/models`, { headers, signal });
  if (!response.ok) throw new Error(await describeError(name, response));
  const body = await response.json();
  return (body.data || [])
    .filter((m) => m?.id && (!m.architecture?.output_modalities || m.architecture.output_modalities.includes("text")))
    .map((m) => ({
      id: String(m.id),
      image: m.architecture?.input_modalities ? m.architecture.input_modalities.includes("image") : undefined,
      reasoning: m.reasoning || null,
      // "~vendor/family-latest" always points to the newest model of a family.
      featured: /^~[^:]+$/.test(m.id),
    }))
    .sort((x, y) => x.id.localeCompare(y.id));
}
