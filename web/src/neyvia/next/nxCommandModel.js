// Plain-English commands in the launcher (Ctrl Space), typed or dictated: "connect OpenCode Go", "open connections",
// "renew my opencode go key", "sign out of claude", "dictation settings". Deterministic: a verb, then a target among
// the connections, the launcher's own screens/apps/chats and the settings index. Pure, so the reading is checkable;
// what runs is decided by the launcher, always through a path a click already uses.

import { searchLauncher } from "./nxLauncherModel.js";
import { keys } from "./nxMachine.js";
import { SETTINGS_BY_ID, searchSettings } from "./nxSettingsIndex.js";
import { checkCommand } from "./nxCommandContracts.js";

// Every connection card (neyvia_connections SPECS + the keys and local cards), with the names people say and the
// names speech engines write for them (`heard`: "connect open Google" is how dictation hears "connect OpenCode Go"). A heard
// spelling counts fully only after a connection verb; alone ("open google") it is offered, never run by dictation.
export const CONNECTION_TARGETS = [
  { id: "opencode-go", card: "opencode", keys: "opencode-go", label: "OpenCode Go",
    names: ["opencode go", "open code go", "opencode go key", "go key", "deepseek", "deep seek"],
    heard: ["open go", "open google", "open code google", "opencode google", "open coat go", "open code goal", "opencode goal", "open cold go"] },
  { id: "opencode", card: "opencode", keys: null, label: "OpenCode", names: ["opencode", "open code"], heard: ["open coat", "open cod", "open codes"] },
  { id: "claude-code", card: "claude-code", keys: null, label: "Claude Code",
    names: ["claude code", "claude", "claude plan", "anthropic plan"], heard: ["cloud code", "clod code", "claud code", "clawed code"] },
  { id: "codex", card: "codex", keys: null, label: "Codex", names: ["codex", "chatgpt", "chat gpt", "chatgpt plan", "openai plan"], heard: ["code x", "codecs"] },
  { id: "kimi-code", card: "kimi-code", keys: null, label: "Kimi Code", names: ["kimi code", "kimi", "moonshot"], heard: ["kimmy", "kimmy code"] },
  { id: "gptme", card: "gptme", keys: null, label: "gptme", names: ["gptme", "gpt me"], heard: ["g p t me"] },
  { id: "hermes", card: "hermes", keys: null, label: "Hermes", names: ["hermes", "hermes agent"] },
  { id: "openclaw", card: "openclaw", keys: null, label: "OpenClaw", names: ["openclaw", "open claw"] },
  { id: "grok-build", card: "grok-build", keys: null, label: "Grok Build", names: ["grok build", "grok"] },
  { id: "cursor", card: "cursor", keys: null, label: "Cursor Agent", names: ["cursor", "cursor agent"] },
  { id: "prime-agent", card: "prime-agent", keys: null, label: "Prime Agent", names: ["prime agent"] },
  { id: "pi", card: "pi", keys: null, label: "Pi", names: ["pi", "pi agent"] },
  { id: "deepseek-harness", card: "deepseek-harness", keys: null, label: "DeepSeek Harness", names: ["deepseek harness"] },
  { id: "antigravity", card: "antigravity", keys: null, label: "Antigravity (Gemini subscription)", names: ["antigravity", "gemini", "gemini plan", "gemini subscription", "google"] },
  { id: "rook", card: "rook", keys: null, label: "Rook", names: ["rook"] },
  { id: "wallbreaker", card: "wallbreaker", keys: null, label: "Wallbreaker", names: ["wallbreaker"] },
  { id: "github", card: "github", keys: null, label: "GitHub", names: ["github", "git hub"] },
  { id: "api-keys", card: "api-keys", keys: true, label: "API keys", names: ["api keys", "api key", "keys", "pay as you go keys"] },
  // One per provider: its own row in Connections, with its key field open.
  ...[["openai", "OpenAI", ["openai", "open ai"]], ["anthropic", "Anthropic", ["anthropic", "claude key", "claude api"]], ["openrouter", "OpenRouter", ["openrouter", "open router"]],
    ["minimax", "MiniMax", ["minimax", "mini max"]], ["kimi-code", "Kimi", ["kimi key", "moonshot key"]], ["deepseek", "DeepSeek", ["deepseek", "deep seek"]],
    ["gemini", "Gemini", ["gemini", "gemini key", "google ai studio"]], ["xai", "Grok", ["xai", "x ai", "grok"]], ["mistral", "Mistral", ["mistral"]], ["groq", "Groq", ["groq"]],
    ["zai", "Z.ai (GLM)", ["z ai", "zai", "glm"]], ["qwen", "Qwen", ["qwen"]], ["meta", "Meta (Muse)", ["meta", "muse"]], ["mimo", "Xiaomi MiMo", ["mimo", "xiaomi", "xiaomi mimo"]],
    ["together", "Together AI", ["together ai"]], ["fireworks", "Fireworks", ["fireworks", "fireworks ai"]], ["cerebras", "Cerebras", ["cerebras"]],
  ].map(([id, label, names]) => ({ id: `key-${id}`, card: `key-${id}`, keys: id, label, names })),
  { id: "local-models", card: "local-models", keys: null, label: "Local models", names: ["local models", "local model", "ollama", "lm studio", "local"], heard: ["o llama"] },
];
export const COMMAND_VERBS = ["connect", "renew", "key", "test", "signout", "open", "setting", "show"];

const FILLERS = ["hey neyvia", "ok neyvia", "okay neyvia", "neyvia", "please", "can you", "could you", "would you", "will you", "i want to",
  "i d like to", "i would like to", "i need to", "let me", "let s", "lets", "go ahead and", "just", "quickly", "now"];
const VERBS = [
  ["signout", ["sign out of", "sign out from", "sign out", "log out of", "log out from", "log out", "logout", "disconnect", "forget"]],
  ["key", ["paste api key for", "paste the key for", "paste key for", "paste api key", "paste key", "paste", "enter key for", "enter key",
    "add api key for", "add key for", "add key", "save key for", "set key for", "new key for"]],
  ["renew", ["renew", "refresh", "replace", "update key for", "update", "fix", "reconnect"]],
  ["connect", ["connect to", "connect", "sign in to", "sign in with", "sign in", "signin", "log in to", "log in with", "log in", "login to", "login",
    "link", "set up", "setup", "hook up", "add"]],
  ["test", ["test", "check", "try", "verify"]],
  ["open", ["open up", "open", "show me", "show", "go to", "goto", "take me to", "bring up", "display", "view", "launch", "switch to", "jump to", "find", "search for", "search"]],
  ["setting", ["change", "turn on", "turn off", "switch on", "switch off", "enable", "disable", "set"]],
];
const DROP = new Set(["the", "my", "a", "an", "to", "for", "me", "of", "with", "please", "page", "screen", "app", "tab", "window"]);
const SUFFIX_KEY = /\s+(?:api\s+)?keys?$/;
const SUFFIX_CONNECTION = /\s+(?:connection|connections|account|accounts|sign\s*in|login|log\s*in|plan|subscription)$/;
const SETTINGS_WORD = /(?:^|\s)settings?(?:\s|$)/;
const CHAT_WORD = /\s+(?:chat|chats|conversation|session)$/;
const CONNECTIONS_PAGE = /^(?:connections?|all connections|accounts? and keys|keys and accounts|sign ins?|providers|harnesses|api keys page)$/;

export const fold = text => String(text || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, " ").trim();
const startsWithPhrase = (text, phrase) => text === phrase || text.startsWith(`${phrase} `);
const tidy = text => text.split(" ").filter(word => word && !DROP.has(word)).join(" ");

function stripFillers(text) {
  let rest = text;
  for (let changed = true; changed;) {
    changed = false;
    for (const filler of FILLERS) if (startsWithPhrase(rest, filler)) { rest = rest.slice(filler.length).trim(); changed = true; }
  }
  return rest.replace(/\s+(?:please|for me|now)$/, "").trim();
}

/** "connect to my opencode go" -> { verb: "connect", rest: "opencode go" }; no verb -> { verb: "", rest }. */
export function readVerb(query) {
  const text = stripFillers(fold(query));
  for (const [verb, phrases] of VERBS) {
    const phrase = phrases.find(entry => startsWithPhrase(text, entry));
    if (phrase) return { verb, rest: tidy(text.slice(phrase.length).trim()), text };
  }
  return { verb: "", rest: tidy(text), text };
}

function distance(a, b) {
  const row = Array.from({ length: b.length + 1 }, (_, index) => index);
  for (let i = 1; i <= a.length; i++) {
    let previous = row[0];
    row[0] = i;
    for (let j = 1; j <= b.length; j++) {
      const kept = row[j];
      row[j] = Math.min(row[j] + 1, row[j - 1] + 1, previous + (a[i - 1] === b[j - 1] ? 0 : 1));
      previous = kept;
    }
  }
  return row[b.length];
}

/** How surely `text` names one of `names` (0..1): exact, the same letters without spaces, a typed prefix, a near spelling. */
export function nameScore(text, names) {
  const said = fold(text);
  if (!said) return 0;
  const tight = said.replace(/ /g, "");
  let best = 0;
  for (const name of names) {
    const whole = name.replace(/ /g, "");
    let value = 0;
    if (said === name) value = 1;
    else if (tight === whole) value = 0.98;
    else if (tight.length >= 3 && whole.startsWith(tight)) value = 0.7 + 0.25 * (tight.length / whole.length);
    else if (Math.min(tight.length, whole.length) >= 4) {
      const near = 1 - distance(tight, whole) / Math.max(tight.length, whole.length);
      if (near >= 0.8) value = 0.9 * near;
    }
    best = Math.max(best, value);
  }
  return Math.round(best * 1000) / 1000;
}

const TITLES = {
  connect: label => `Connect ${label}`, renew: label => `Renew ${label}`, key: label => `Paste the ${label} key`,
  test: label => `Test ${label}`, signout: label => `Sign out of ${label}`, show: label => `${label}: connection`,
};
function connectionSubtitle(target, verb, card) {
  const state = card ? { connected: "Connected", configured: "Not tested yet", "needs-signin": "Not connected", "not-installed": "Not installed", broken: "Not working", checking: "Checking", installing: "Installing" }[card.state] || "" : "";
  const prefix = state ? `${state} · ` : "";
  if (typeof target.keys === "string" && !["signout", "test", "show"].includes(verb)) return `${prefix}Opens the ${target.label} key field right here; Neyvia checks the key before it saves it`;
  if (target.keys === true && verb !== "signout") return `${prefix}Opens the API keys here`;
  if (verb === "signout") return `${prefix}Shows the card here and asks before anything is signed out`;
  if (verb === "test") return `${prefix}Runs the card's test here: one tiny chat on your plan`;
  if (verb === "show") return `${prefix}Shows this connection here, with its next step`;
  return `${prefix}Shows the card here and starts its next step${card?.fix?.label ? `: ${card.fix.label}` : ""}`;
}

function connectionIntents(verb, rest, text, connections) {
  const said = verb ? rest : text;
  // "open code go" / "open google": the verb word can be part of the name, so an "open" command is also read whole.
  const whole = verb === "open" ? tidy(text) : "";
  const forms = [said, said.replace(SUFFIX_KEY, ""), said.replace(SUFFIX_CONNECTION, ""), whole].filter((form, index, all) => form && all.indexOf(form) === index);
  const asksKey = SUFFIX_KEY.test(said) && !/^api keys?$/.test(said), asksPlan = /\s(?:plan|subscription)$/.test(said);
  const found = [];
  for (const target of CONNECTION_TARGETS) {
    const provider = target.id === `key-${target.keys}`;
    if (provider && asksPlan) continue;  // a plan is signed in to, a key is not
    const explicit = Boolean(verb) && verb !== "open" && verb !== "setting";
    const value = Math.max(...forms.map(form => nameScore(form, target.names)), ...forms.map(form => nameScore(form, target.heard || []) * (explicit ? 1 : 0.88))) - (asksKey && !target.keys ? 0.05 : 0);
    if (value < 0.72) continue;
    // A bare name ("opencode go") shows the card; a trailing "key" asks for the key.
    let wanted = verb === "open" || !verb ? (asksKey ? "key" : "show") : verb === "setting" ? "show" : verb;
    if (target.keys === "opencode-go" && wanted === "show") wanted = "key";
    const card = connections.find(row => row.id === target.card) || null;
    const keys = target.keys && !["signout", "test", ...(provider ? ["show"] : [])].includes(wanted) ? target.keys : null;
    found.push({
      key: `connection:${target.id}:${wanted}`, group: "Connections", rank: Math.min(1, value + (verb && verb !== "open" ? 0.02 : 0) - (verb && verb !== "open" ? 0 : 0.04)),
      title: target.keys === "opencode-go" && wanted === "renew" ? "Renew the OpenCode Go key" : TITLES[wanted](target.label), subtitle: connectionSubtitle(target, wanted, card), place: "here",
      payload: { type: "connection", target: target.id, card: target.card, verb: wanted, keys },
    });
  }
  return found;
}

function launchIntents(verb, rest, sources) {
  if (!rest) return [];
  if (CONNECTIONS_PAGE.test(rest)) {
    return [{ key: "connections", group: "Connections", rank: 1, title: "Connections", subtitle: "Every agent, key and local model, right here: sign in, renew, test", place: "here", payload: { type: "connections" } }];
  }
  const wantsChat = CHAT_WORD.test(rest);
  const term = wantsChat ? rest.replace(CHAT_WORD, "") : rest;
  return searchLauncher(term, sources, 4)
    .filter(result => !result.disabled && (!wantsChat || result.group === "Chats" || result.group === "Projects"))
    .slice(0, 3)
    .map(result => {
      const inPlace = result.payload.type === "action" && result.payload.id === "connections";
      return {
        key: result.payload.type === "chat" ? result.key : `launch:${result.key}`, group: result.group, rank: Math.min(1, result.rank / 100 + 0.04 + (wantsChat ? (result.group === "Chats" ? 0.3 : -0.1) : 0)),
        title: result.title, subtitle: inPlace ? "Right here: sign in, renew, test" : result.subtitle, place: inPlace ? "here" : "screen",
        payload: inPlace ? { type: "connections" } : { type: "launch", result: result.payload, from: result.key },
      };
    });
}

// Chats, in the order Paul reads them: the ones working now first, then the one with the latest reply.
export function orderChats(rows) {
  return [...rows].sort((a, b) => Number(b.status === "working") - Number(a.status === "working") || String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
}
const CHAT_LIST = /^(?:all |recent |latest |working |running )?(?:chats|conversations|sessions)(?: working| running| now)?$/;
const CHAT_ABOUT = /^(?:chats?|conversations?|sessions?) (?:about |on |for |called |named |with |mentioning )?(.+)$/;
const CHAT_SUFFIX = /^(.+?) (?:chat|chats|conversation|session)$/;
const words = text => fold(text).split(" ").filter(Boolean);

/** "find the chat about dictation lag", "plotter chat": every said word starts a word of the chat's title or project. */
export function chatMatches(term, chats) {
  const said = words(term).filter(word => !["about", "on", "called", "named", "mentioning"].includes(word));
  if (!said.length) return [];
  const found = [];
  for (const chat of orderChats(chats)) {
    const title = words(chat.title), place = words(chat.project);
    const inTitle = said.filter(word => title.some(entry => entry.startsWith(word))).length;
    const anywhere = said.every(word => [...title, ...place].some(entry => entry.startsWith(word)));
    if (anywhere) found.push({ chat, rank: 0.62 + 0.3 * (inTitle / said.length) });
  }
  return found.sort((a, b) => b.rank - a.rank);
}

function chatIntents(verb, rest, chats) {
  if (verb && verb !== "open") return [];
  if (CHAT_LIST.test(rest)) {
    return [{ key: "chats", group: "Chats", rank: 0.96, title: "Chats: working now, then latest replies", subtitle: `Right here; press ${keys("Ctrl K")} again to step through them`, place: "here", payload: { type: "chats" } }];
  }
  const about = CHAT_ABOUT.exec(rest)?.[1] || CHAT_SUFFIX.exec(rest)?.[1] || "";
  if (!about) return [];
  return chatMatches(about, chats).slice(0, 3).map(({ chat, rank }) => ({
    key: `chat:${chat.id}`, group: "Chats", rank, title: chat.title || "Untitled chat",
    subtitle: [chat.status === "working" ? "Working now" : "Chat", chat.project].filter(Boolean).join(" · "), place: "screen",
    payload: { type: "chat", id: chat.id },
  }));
}

function settingIntents(verb, rest, text) {
  const asked = verb === "setting" || SETTINGS_WORD.test(text);
  if (!asked) return [];
  const term = (verb === "setting" ? rest : text).replace(SETTINGS_WORD, " ").replace(/\s+/g, " ").trim();
  if (!term) return [{ key: "launch:action:settings", group: "Settings", rank: 0.95, title: "Settings", subtitle: "Look, voice, accounts, local-only and updates", place: "screen", payload: { type: "launch", result: { type: "action", id: "settings" }, from: "action:settings" } }];
  return searchSettings(term).slice(0, 3).map((entry, index) => ({
    key: `setting:${entry.id}`, group: "Settings", rank: Math.max(0.5, 0.86 - index * 0.06), title: entry.label, subtitle: `Setting · ${entry.where}`, place: "screen",
    payload: { type: "setting", id: entry.id },
  }));
}

/**
 * Read one command. `sources` = the launcher's { suites, actions, projects, chats } plus `connections` (live cards, may be
 * empty). Returns { verb, rest, intents, confident }: intents ranked 0..1, best first; `confident` means the best one is
 * clear enough to run when dictation ends (never a sign-out, which always asks on the card).
 */
export function understandCommand(query, sources = {}) {
  const { connections = [], ...launcher } = sources;
  return checkCommand(query, sources, readCommand(query, connections, launcher));
}
function readCommand(query, connections, launcher) {
  const { verb, rest, text } = readVerb(query);
  if (!text) return { verb, rest, intents: [], confident: false };
  const intents = [];
  const isNewChat = /^new\s/.test(text);
  if (!isNewChat) intents.push(...connectionIntents(verb, rest, text, connections));
  if (verb === "open") intents.push(...launchIntents(verb, rest, launcher));
  intents.push(...chatIntents(verb, rest, launcher.chats || []));
  if (!verb && CONNECTIONS_PAGE.test(rest)) intents.push(...launchIntents("open", rest, launcher));
  intents.push(...settingIntents(verb, rest, text));
  const seen = new Set();
  // One row per thing: a chat found both by the launcher's search and by its words keeps its better reading.
  const ranked = intents
    .filter(intent => intent.rank > 0)
    .sort((a, b) => b.rank - a.rank || (a.place === "here" ? -1 : 0) - (b.place === "here" ? -1 : 0))
    .filter(intent => !seen.has(intent.key) && seen.add(intent.key))
    .slice(0, 5)
    .map(intent => ({ ...intent, rank: Math.round(intent.rank * 1000) / 1000 }));
  const [top, next] = ranked;
  const confident = Boolean(top && top.rank >= 0.9 && (!next || top.rank - next.rank >= 0.08) && top.payload.verb !== "signout");
  return { verb, rest, intents: ranked, confident };
}

export { SETTINGS_BY_ID };
