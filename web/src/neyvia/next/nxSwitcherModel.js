// The one switcher (Ctrl K): what it shows before a word is typed, and one ranked list for what is typed. Pure: every
// answer comes from what the shell already holds in memory, so it opens and answers in the same frame.

import { fold } from "./nxCommandModel.js";

// ---- before typing: the last chats ------------------------------------------------------------------------------

/** The chats you had open, newest first, then the latest replies. The one on screen is left out, so row one is the way back. */
export function lastChats(chats, opened = [], onScreen = "", limit = 10) {
  const byId = new Map(chats.map(chat => [chat.id, chat]));
  const seen = new Set([onScreen]);
  const take = chat => chat && !chat.archived && !seen.has(chat.id) && seen.add(chat.id);
  const recent = opened.map(id => byId.get(id)).filter(take);
  const rest = [...chats].sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || ""))).filter(take);
  return [...recent, ...rest].slice(0, limit);
}

/** What the end of a chat's line says: the two states worth a look, else nothing (the caller shows the time). */
export function chatState(chat) {
  if (chat.status === "waiting_approval" || chat.status === "waiting_input") return "Needs you";
  return chat.status === "working" ? "Working" : "";
}

// ---- before typing: the apps --------------------------------------------------------------------------------------

/** What a first day needs. Everything else is behind "All apps", or a few letters away. */
export const FIRST_APPS = ["browser", "files", "notes", "image-studio", "pdf"];
const DAY = 86400000;
/** How much an app is used: every opening counts, and half as much after two weeks without it. */
export const useWeight = (entry, now = Date.now()) => (entry ? (entry.n || 0) * 0.5 ** (Math.max(0, now - (entry.at || 0)) / (14 * DAY)) : 0);

/** The apps used most, filled up with what a first day needs. `used` = { [app id]: { n, at } }. */
export function mostUsedApps(apps, used = {}, { now = Date.now(), most = 5 } = {}) {
  const byId = new Map(apps.map(app => [app.id, app]));
  const worn = apps.map(app => ({ app, weight: useWeight(used[app.id], now) })).filter(row => row.weight > 0).sort((a, b) => b.weight - a.weight).map(row => row.app);
  return [...new Set([...worn, ...FIRST_APPS.map(id => byId.get(id)).filter(Boolean)])].slice(0, most);
}

// ---- typing ---------------------------------------------------------------------------------------------------------

const wordsOf = (() => {
  const known = new Map();
  return text => {
    const key = String(text || "");
    let words = known.get(key);
    if (!words) { if (known.size > 6000) known.clear(); words = fold(key).split(" ").filter(Boolean); known.set(key, words); }
    return words;
  };
})();

/** Letters to change, drop, add or swap to get from `a` to `b`; stops counting past `most`. */
function edits(a, b, most) {
  if (Math.abs(a.length - b.length) > most) return most + 1;
  let before = null, row = Array.from({ length: b.length + 1 }, (_, index) => index);
  for (let i = 1; i <= a.length; i += 1) {
    const next = [i];
    for (let j = 1; j <= b.length; j += 1) {
      next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) next[j] = Math.min(next[j], before[j - 2] + 1);
    }
    if (Math.min(...next) > most) return most + 1;
    before = row; row = next;
  }
  return row[b.length];
}

const inOrder = (said, word) => { let at = 0; for (const letter of word) if (letter === said[at]) at += 1; return at === said.length; };

/** How surely one typed word means one word of a name: the word, its start, a part of it, or either with a slip. */
function wordMatch(said, word) {
  if (said === word) return 1;
  if (word.startsWith(said)) return 0.8 + 0.18 * (said.length / word.length);
  if (said.length >= 3 && word.includes(said)) return 0.55;
  // "img", "trmnl": the letters a hurried hand keeps, in order.
  if (said.length >= 3 && said[0] === word[0] && said.length * 2 >= word.length && inOrder(said, word)) return 0.5;
  if (said.length < 4 || word.length < 4) return 0;
  const most = said.length >= 7 ? 2 : 1;
  const whole = edits(said, word, most);
  if (whole <= most) return 0.72 - 0.1 * whole;
  // Half a word with a slip in it: compare with as many letters of the word.
  const start = word.length > said.length ? edits(said, word.slice(0, said.length), 1) : 2;
  return start <= 1 ? 0.5 : 0;
}

/** 0 when `query` does not name this; above 1 when it is the start of the name itself. `extra` words count for less. */
export function nameMatch(query, name, extra = []) {
  const said = wordsOf(query), words = wordsOf(name);
  if (!said.length || !words.length) return 0;
  const whole = words.join(" "), typed = said.join(" ");
  if (whole === typed) return 1.3;
  if (whole.startsWith(typed)) return 1.1 + 0.1 * (typed.length / whole.length);
  const tight = typed.replaceAll(" ", "");
  if (tight.length >= 3 && whole.replaceAll(" ", "").startsWith(tight)) return 1.05;
  if (said.length === 1 && words.length > 1 && typed.length >= 2 && typed.length <= 4 && words.map(word => word[0]).join("").startsWith(typed)) return 0.75;
  let total = 0, named = 0;
  for (const part of said) {
    let best = 0;
    for (let index = 0; index < words.length && best < 1; index += 1) best = Math.max(best, wordMatch(part, words[index]) - (index ? 0.02 : 0));
    if (best) named += 1;
    if (best < 0.6) for (const line of extra) for (const word of wordsOf(line)) best = Math.max(best, 0.62 * wordMatch(part, word));
    if (!best) return 0;
    total += best;
  }
  return total / said.length + 0.08 * (named / words.length) - (named ? 0 : 0.12);
}

const VERB = /^(?:open|show(?: me)?|go to|switch to|jump to|find|search(?: for)?|launch|start)\s+(?=\S)/i;
/** "open my notes" -> "notes": the verb says nothing the list does not already do. */
export const plainQuery = query => { const rest = String(query || "").trim().replace(VERB, "").replace(/^(?:the|my)\s+(?=\S)/i, ""); return rest || String(query || "").trim(); };

/** A setting answers to its name, its other name ("dictation" is Speech to text) and the everyday words for it ("notifs", "microphone"), as surely as to its name. */
function settingMatch(typed, { name, called = "", words }) {
  const score = nameMatch(typed, name, words);
  const said = fold(typed);
  if (score >= 1.3 || called && fold(called) === said) return 1.42;
  let sure = 0;
  for (const word of words) {
    const known = fold(word);
    if (known === said || known === `${said}s` || `${known}s` === said) return 1.34;
    if (said.length >= 4 && known.startsWith(said)) sure = Math.max(sure, 1.2 + 0.1 * (said.length / known.length));
  }
  return Math.max(score, sure);
}

const KIND_BONUS = { App: 0.14, Screen: 0.08, Chat: 0.04, Setting: 0, Project: 0, Action: 0.02, Connection: 0 };

/**
 * One list, best first, for what was typed. `sources`: chats, apps ({id, name, description, suite}), actions (the shell's
 * screens and commands; one with `setting` is that setting, so the setting's row stands for it), projects, settings (settingsForSwitcher()), opened (chat ids, newest first), used (app use).
 * Rows: { key, kind, title, sub, payload, chat?, app?, icon?, destructive? }. Signing out is always last.
 */
export function findPlaces(query, { chats = [], apps = [], actions = [], projects = [], settings = [], opened = [], used = {} } = {}, { limit = 14, now = Date.now() } = {}) {
  const typed = plainQuery(query);
  if (!fold(typed)) return [];
  const rows = [];
  const add = (kind, key, title, score, rest) => { if (score > 0) rows.push({ kind, key, title, rank: score + (KIND_BONUS[kind] || 0), ...rest }); };
  for (const app of apps) {
    const worn = Math.min(0.1, 0.02 * useWeight(used[app.id], now));
    // An app's other names ("optimization" was Improve's) find it as surely as its name, the way a setting's words do.
    const other = app.words ? settingMatch(typed, { name: app.name, words: app.words.split(" ") }) : 0;
    // "Game Studio" is what the lessons call the games group: it finds the apps in it.
    const group = app.called && fold(typed).length >= 4 && fold(app.called).startsWith(fold(typed)) ? 1.2 : 0;
    const score = Math.max(nameMatch(typed, app.name, [app.description || "", app.id, app.words || ""]), other, group);
    add("App", `app:${app.id}`, app.name, score && score + worn, { sub: app.description || "", app, payload: { type: "app", app: app.id, suite: app.suite } });
  }
  const taken = new Set(apps.map(app => fold(app.name)));
  const inSettings = new Set(settings.map(setting => setting.id));
  for (const action of actions) {
    if (inSettings.has(action.setting)) continue;
    if (action.app && apps.some(app => app.id === action.app) || taken.has(fold(action.title))) continue;
    add(action.kind || "Screen", `action:${action.id}`, action.title, nameMatch(typed, action.title, action.keywords || []), { sub: action.subtitle || "", destructive: action.destructive, payload: { type: "action", id: action.id } });
  }
  const screens = new Set(actions.map(action => fold(action.title)));
  let named = false;
  // "dictation settings" asks for dictation, inside Settings: its own settings come before the Settings screen.
  const about = typed.replace(/\b(?:settings?|preferences|options)\b/gi, " ").replace(/\s+/g, " ").trim(), inside = about && about !== typed;
  for (const setting of settings) {
    if (screens.has(fold(setting.name)) && !actions.some(action => action.setting === setting.id)) continue;
    const found = settingMatch(inside ? about : typed, setting), score = found && inside ? found + 0.2 : found;
    if (score >= 1.2) named = true;
    add("Setting", `setting:${setting.id}`, setting.name, score, { sub: setting.where || "", setting, payload: { type: "setting", id: setting.id } });
  }
  for (const chat of chats) {
    if (chat.archived) continue;
    const score = nameMatch(typed, chat.title || "Untitled chat", [chat.project || ""]);
    if (!score) continue;
    const place = opened.indexOf(chat.id);
    const age = (now - Date.parse(chat.updated_at || 0)) / DAY;
    const fresh = (place >= 0 ? 0.1 * (1 - place / 12) : 0) + (age < 1 ? 0.06 : age < 7 ? 0.03 : 0) + (chatState(chat) ? 0.03 : 0);
    // The words name a setting: a chat that only mentions them comes after it. A chat called exactly that keeps its place.
    add("Chat", `chat:${chat.id}`, chat.title || "Untitled chat", score + fresh - (named && score < 1.3 ? 0.18 : 0), { sub: chat.project || "", chat, payload: { type: "chat", id: chat.id } });
  }
  for (const project of projects) add("Project", `project:${project.path || project.name}`, project.name, nameMatch(typed, project.name, []), { sub: project.path || "", payload: { type: "project", project } });
  const byRank = (a, b) => b.rank - a.rank || a.title.length - b.title.length;
  rows.sort(byRank);
  // Several chats with the same name: the best one keeps its place, the others come after the rest.
  const names = new Set();
  for (const row of rows) if (row.kind === "Chat") { const name = fold(row.title); if (names.has(name)) row.rank -= 0.25; names.add(name); }
  rows.sort(byRank);
  // A weak reading next to a sure one is noise: with a name typed right, the guesses go.
  const best = rows[0]?.rank || 0;
  const near = rows.filter(row => row.rank >= (best > 1 ? best * 0.42 : best * 0.6));
  const leaving = near.filter(row => row.destructive);
  // Chats are many: an app, screen or setting that answers to the same words always gets a line.
  const places = near.filter(row => row.kind !== "Chat" && !row.destructive);
  let room = limit - Math.min(4, places.length);
  const shown = near.filter(row => !row.destructive && (row.kind !== "Chat" || (room -= 1) >= 0));
  return [...shown.slice(0, limit), ...leaving];
}
