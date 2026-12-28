// Gemini API client for the phone-side bridge. The API key never leaves
// this device: requests go straight from the phone to Google.

const API_ROOT = "https://generativelanguage.googleapis.com/v1beta";

export function buildContextualPrompt({ prompt, contextBlocks = [], conversationMemory = [], enableWebSearch = false }, today = new Date()) {
  const context = contextBlocks
    .slice(0, 10)
    .filter((b) => b && typeof b.text === "string" && b.text.trim())
    .map((b, i) => `[DOC ${i + 1}] ${String(b.source || "").slice(0, 120)} - page ${b.page ?? 0}\n${b.text.slice(0, 1600)}`)
    .join("\n\n");
  const memory = conversationMemory
    .slice(0, 12)
    .filter((t) => t && (t.role === "user" || t.role === "assistant") && String(t.text || "").trim())
    .map((t) => `- ${t.role.toUpperCase()}: ${String(t.text).trim().slice(0, 1200)}`)
    .join("\n");
  const date = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  let out =
    "You are an assistant in an ongoing conversation inside a custom Bluetooth chat app.\n" +
    "Never mention web UI actions like paperclip, upload buttons, or external chat interfaces.\n" +
    "Use conversation memory and PDF context only when relevant.\n" +
    "If document excerpts are missing or insufficient, clearly say you need more document context.\n" +
    `Current local date is ${date}. If asked about 'today', use this date unless explicitly quoting a source date.\n`;
  if (enableWebSearch) {
    out += "Web search is enabled: use google_search grounding for current facts and include explicit source URLs.\n";
  }
  out += "\n";
  if (memory) out += `CONVERSATION MEMORY:\n${memory}\n\n`;
  out += `QUESTION:\n${String(prompt || "").trim()}`;
  if (context) out += `\n\nPDF CONTEXT:\n${context}`;
  return out;
}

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

export function bytesToBase64(bytes) {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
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

async function describeError(response) {
  let detail = "";
  try {
    const body = await response.json();
    detail = body?.error?.message || "";
  } catch (_) {
    // body was not JSON
  }
  return `Gemini ${response.status}${detail ? `: ${detail}` : ""}`;
}

/**
 * Stream one generation. `onDelta(channel, text)` gets incremental text.
 * Resolves with {text, thought, sources}.
 */
export async function streamGenerate({ apiKey, model, request, imageBytes, onDelta, signal, fetchImpl = fetch }) {
  if (!apiKey) throw new Error("Chiave Gemini mancante: inseriscila nella pagina sul telefono.");
  if (!model) throw new Error("Nessun modello selezionato sul telefono.");
  const body = buildRequestBody(request, imageBytes ? bytesToBase64(imageBytes) : null);
  const response = await fetchImpl(`${API_ROOT}/models/${encodeURIComponent(model)}:streamGenerateContent?alt=sse`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "x-goog-api-key": apiKey },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw new Error(await describeError(response));

  const result = { text: "", thought: "", sources: [] };
  const seen = new Set();
  const consume = (line) => {
    if (!line.startsWith("data:")) return;
    const data = line.slice(5).trim();
    if (!data || data === "[DONE]") return;
    let chunk;
    try {
      chunk = parseStreamChunk(JSON.parse(data));
    } catch (_) {
      return;
    }
    if (chunk.thought) {
      result.thought += chunk.thought;
      onDelta?.("thought", chunk.thought);
    }
    if (chunk.answer) {
      result.text += chunk.answer;
      onDelta?.("answer", chunk.answer);
    }
    for (const source of chunk.sources) {
      if (!seen.has(source.uri)) {
        seen.add(source.uri);
        result.sources.push(source);
      }
    }
  };

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      consume(buffer.slice(0, newline).replace(/\r$/, ""));
      buffer = buffer.slice(newline + 1);
    }
  }
  consume(buffer.trim());
  if (!result.text.trim()) throw new Error("Gemini non ha restituito testo.");
  return result;
}

export async function listModels({ apiKey, fetchImpl = fetch, signal }) {
  const response = await fetchImpl(`${API_ROOT}/models?pageSize=1000`, {
    headers: { "x-goog-api-key": apiKey },
    signal,
  });
  if (!response.ok) throw new Error(await describeError(response));
  const body = await response.json();
  return (body.models || [])
    .filter((m) => (m.supportedGenerationMethods || []).includes("generateContent"))
    .map((m) => String(m.name || "").replace(/^models\//, ""))
    .filter(Boolean)
    .sort();
}
