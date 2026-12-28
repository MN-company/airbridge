// Pieces shared by every AI provider: the prompt text, base64 and the
// reader for server-sent events.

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
    out += "Web search is enabled: search the web for current facts and include explicit source URLs.\n";
  }
  out += "\n";
  if (memory) out += `CONVERSATION MEMORY:\n${memory}\n\n`;
  out += `QUESTION:\n${String(prompt || "").trim()}`;
  if (context) out += `\n\nPDF CONTEXT:\n${context}`;
  return out;
}

export function bytesToBase64(bytes) {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

/** Calls `onData(json)` for every `data:` event of a streaming response. */
export async function readEvents(response, onData) {
  const consume = (line) => {
    if (!line.startsWith("data:")) return; // comments such as ": PROCESSING"
    const data = line.slice(5).trim();
    if (!data || data === "[DONE]") return;
    let payload;
    try {
      payload = JSON.parse(data);
    } catch (_) {
      return;
    }
    onData(payload);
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
}

export async function describeError(name, response) {
  let detail = "";
  try {
    const body = await response.json();
    detail = body?.error?.message || (typeof body?.error === "string" ? body.error : "");
  } catch (_) {
    // body was not JSON
  }
  return `${name} ${response.status}${detail ? `: ${detail}` : ""}`;
}

/** Collects answer, reasoning and sources while forwarding increments. */
export function makeCollector(onDelta) {
  const result = { text: "", thought: "", sources: [] };
  const seen = new Set();
  return {
    result,
    add({ answer = "", thought = "", sources = [] }) {
      if (thought) {
        result.thought += thought;
        onDelta?.("thought", thought);
      }
      if (answer) {
        result.text += answer;
        onDelta?.("answer", answer);
      }
      for (const source of sources) {
        if (!seen.has(source.uri)) {
          seen.add(source.uri);
          result.sources.push(source);
        }
      }
    },
  };
}
