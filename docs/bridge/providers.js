// The AI services the phone can use. Everything above this file is
// provider-independent; to add a service, add an entry here.

import * as google from "./google.js";
import * as openai from "./openai.js";

export const DEFAULT_PROVIDER = "openrouter";

export const PROVIDERS = {
  openrouter: {
    name: "OpenRouter",
    keyUrl: "https://openrouter.ai/keys",
    defaultModel: "~deepseek/deepseek-flash-latest",
    needsKey: true,
    publicModels: true,
    note: "Una sola chiave per DeepSeek, Claude, GPT, Gemini, Llama e altri. La ricerca web ha un piccolo costo in più per ogni ricerca.",
  },
  google: {
    name: "Google AI",
    keyUrl: "https://aistudio.google.com/apikey",
    defaultModel: "",
    needsKey: true,
    note: "Modelli Gemini con ricerca su Google.",
  },
  custom: {
    name: "Altro servizio",
    keyUrl: "",
    defaultModel: "",
    needsKey: false,
    note: "Qualsiasi servizio compatibile con le API di OpenAI che accetti richieste da una pagina web. Senza ricerca web.",
  },
};

function connection(settings) {
  if (settings.provider === "openrouter") {
    return { name: "OpenRouter", baseUrl: "https://openrouter.ai/api/v1", openrouter: true };
  }
  const baseUrl = openai.normalizeBaseUrl(settings.baseUrl);
  return { name: new URL(baseUrl).hostname, baseUrl, openrouter: false };
}

/** @param settings {provider, apiKey, model, baseUrl} */
export async function streamGenerate({ settings, model, ...rest }) {
  const provider = PROVIDERS[settings.provider];
  if (!provider) throw new Error("Nessun servizio di IA scelto sul telefono.");
  if (provider.needsKey && !settings.apiKey) {
    throw new Error(`Chiave ${provider.name} mancante: inseriscila nella pagina sul telefono.`);
  }
  if (!model) throw new Error("Nessun modello selezionato sul telefono.");
  const args = { ...rest, apiKey: settings.apiKey, model };
  const result =
    settings.provider === "google"
      ? await google.streamGenerate(args)
      : await openai.streamGenerate({ ...args, ...connection(settings) });
  if (!result.text.trim()) throw new Error(`${provider.name} non ha restituito testo.`);
  return result;
}

/** Resolves with [{id, image?, reasoning?, featured?}]. */
export async function listModels({ settings, ...rest }) {
  const args = { ...rest, apiKey: settings.apiKey };
  if (settings.provider === "google") return google.listModels(args);
  return openai.listModels({ ...args, ...connection(settings) });
}

export function pickModel(provider, models, saved) {
  const ids = models.map((m) => m.id);
  if (saved && ids.includes(saved)) return saved;
  const wanted = PROVIDERS[provider].defaultModel;
  if (wanted && ids.includes(wanted)) return wanted;
  return ids.find((id) => /flash/.test(id)) || ids[0] || "";
}

/** Short list for the computer's menu: a full catalogue would not be usable. */
export function shortList(models, selected) {
  const featured = models.filter((m) => m.featured);
  const ids = (featured.length ? featured : models).slice(0, 40).map((m) => m.id);
  if (selected && !ids.includes(selected)) ids.unshift(selected);
  return ids;
}
