// Slash pickers: "/theme", "/model", "/font"… open a row of choices above the chat box. Which draft opens which
// picker, and which choices a few typed words keep. Pure (no React, no DOM, no storage) so node --test checks it;
// NxSlashPicker.jsx draws the row and nxSlashPickers.jsx lists the pickers.

/**
 * The picker a draft opens: "/word" on its own, or "/word" + a space + words that narrow the row ("/theme sun").
 * One line only, so a longer message that happens to start with a picker's word stays a message.
 * Returns { picker, query } (query lowercased, "" for none) or null.
 */
export function parsePickerDraft(draft, pickers = []) {
  const found = /^\/([a-z][a-z0-9-]*)(?: ([^\n]*))?$/i.exec(String(draft || ""));
  if (!found) return null;
  const word = found[1].toLowerCase();
  const picker = pickers.find(entry => (entry.words || []).includes(word));
  return picker ? { picker, query: (found[2] || "").trim().toLowerCase() } : null;
}

/** Choices whose label, id (unless `hideId`), note or keys have a word starting with each typed word, in their own order. */
export function filterOptions(options = [], query = "") {
  const words = String(query || "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  if (!words.length) return options;
  return options.filter(option => {
    const own = `${option.label || ""} ${option.hideId ? "" : option.id || ""} ${option.note || ""} ${option.keys || ""}`.toLowerCase().split(/[^a-z0-9]+/);
    return words.every(word => own.some(part => part.startsWith(word)));
  });
}

/** Where the row starts: the choice already picked when it is listed, else the first. */
export function startOption(list = [], current = null) {
  return (list.find(option => option.id === current) || list[0])?.id ?? null;
}

/** One step left or right along the row, wrapping at both ends. */
export function stepOption(list = [], shown = null, step = 1) {
  if (!list.length) return null;
  const index = Math.max(0, list.findIndex(option => option.id === shown));
  return list[(index + step + list.length) % list.length].id;
}

/** Plain words for an effort level ("xhigh" -> "Extra high"). */
export function effortLabel(level) {
  const known = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max", none: "None" };
  const text = String(level || "");
  return known[text] || (text ? text[0].toUpperCase() + text.slice(1) : "");
}

const VENDORS = { "openai-codex": "OpenAI", openai: "OpenAI", "opencode-go": "OpenCode Go", anthropic: "Anthropic", openrouter: "OpenRouter", deepseek: "DeepSeek", google: "Google", xai: "xAI", zai: "Z.ai", "z-ai": "Z.ai", minimax: "MiniMax" };

/** The route a model is reached through, in plain words: "Codex CLI", "Neyvia · OpenCode Go", "Claude Code". */
export function modelRoute(model = {}) {
  const [runtime, provider] = String(model.id || "").split("|");
  const group = String(model.group || "").replace(/^Neyvia Native\b/, "Neyvia");
  if (runtime === "neyvia-agent" && group === "Neyvia" && VENDORS[provider]) return `Neyvia · ${VENDORS[provider]}`;
  return group;
}

/**
 * The /model row's choices. The same model can come through several agents (GPT-6.1 Sol by Neyvia and by Codex), so
 * each choice names its route under it; an agent listed without a model of its own ("Configured default model") is
 * shown by the agent's name. Exact repeats (same route and name) are dropped. Routes stay in the order they came,
 * and every choice can be found by its route ("/model codex", "/model claude").
 */
export function modelChoices(models = []) {
  const seen = new Set();
  const rows = [];
  for (const model of models) {
    if (!model?.id) continue;
    const route = modelRoute(model);
    const ownDefault = /\|provider-selected$/.test(model.id) || /^configured default model$/i.test(model.label || "");
    const label = ownDefault ? (route || model.label || model.id) : (model.label || model.id);
    const note = ownDefault ? "Its own default model" : route || model.description || "";
    const key = `${route}\u0000${label}`.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    // Internal ids ("neyvia-agent|openai-codex|…") would make "/model codex" match every OpenAI route, so only the route and the model's own id are searched.
    rows.push({ id: model.id, label, note, keys: `${route} ${String(model.id).split("|").pop()}`, hideId: true, route });
  }
  const order = [...new Set(rows.map(row => row.route))];
  return rows.sort((a, b) => order.indexOf(a.route) - order.indexOf(b.route)).map(({ route, ...row }) => row);
}