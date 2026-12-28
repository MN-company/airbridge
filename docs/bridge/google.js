// Google AI (Gemini API) adapter. The key goes straight from the phone to
// Google, in a header.

import { buildContextualPrompt, bytesToBase64, describeError, makeCollector, readEvents } from "./common.js";

const API_ROOT = "https://generativelanguage.googleapis.com/v1beta";

export function buildRequestBody(request, imageBase64, today) {
  const parts = [{ text: buildContextualPrompt(request, today) }];
  if (imageBase64 && request.imageMimeType) {
    parts.push({ inlineData: { mimeType: request.imageMimeType, data: imageBase64 } });
  }
  const body = { contents: [{ parts }] };
  if (request.enableWebSearch) body.tools = [{ google_search: {} }];
  if (request.thinkingEnabled) {
    let budget = Number.isInteger(request.thinkingBudget) ? request.thinkingBudget : -1;
    budget = Math.max(-1, Math.min(24576, budget));
    body.generationConfig = {
      thinkingConfig: { thinkingBudget: budget, includeThoughts: Boolean(request.includeThoughts) },
    };
  }
  return body;
}

/** Parse one SSE `data:` payload into answer/thought text and web sources. */
export function parseStreamChunk(payload) {
  const out = { answer: "", thought: "", sources: [] };
  const candidate = payload?.candidates?.[0];
  for (const part of candidate?.content?.parts || []) {
    if (typeof part.text !== "string") continue;
    if (part.thought) out.thought += part.text;
    else out.answer += part.text;
  }
  for (const chunk of candidate?.groundingMetadata?.groundingChunks || []) {
    if (chunk?.web?.uri) out.sources.push({ uri: chunk.web.uri, title: chunk.web.title || chunk.web.uri });
  }
  return out;
}

export async function streamGenerate({ apiKey, model, request, imageBytes, onDelta, signal, fetchImpl = fetch }) {
  const body = buildRequestBody(request, imageBytes ? bytesToBase64(imageBytes) : null);
  const response = await fetchImpl(`${API_ROOT}/models/${encodeURIComponent(model)}:streamGenerateContent?alt=sse`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "x-goog-api-key": apiKey },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw new Error(await describeError("Google", response));
  const collector = makeCollector(onDelta);
  await readEvents(response, (payload) => collector.add(parseStreamChunk(payload)));
  return collector.result;
}

export async function listModels({ apiKey, fetchImpl = fetch, signal }) {
  const response = await fetchImpl(`${API_ROOT}/models?pageSize=1000`, {
    headers: { "x-goog-api-key": apiKey },
    signal,
  });
  if (!response.ok) throw new Error(await describeError("Google", response));
  const body = await response.json();
  return (body.models || [])
    .filter((m) => (m.supportedGenerationMethods || []).includes("generateContent"))
    .map((m) => ({ id: String(m.name || "").replace(/^models\//, "") }))
    .filter((m) => m.id)
    .sort((x, y) => x.id.localeCompare(y.id));
}
