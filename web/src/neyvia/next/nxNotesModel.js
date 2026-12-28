// Words written in a note that the PC has not confirmed yet, kept on this device until it has. A reload, a page the phone
// drops, a save that was refused: the words are still here when the note is opened again. One entry for each note:
// { body, modified: the version they were written on, sent: words on their way when the page left, at, by: this window }.
const PREFIX = "nx.notes.unsaved.";
const TYPING_MS = 5000; // written to more recently than this by another window: it is being typed there, not left behind
const KEEP_MS = 30 * 24 * 3600 * 1000;

const box = kind => { try { return globalThis[kind] || null; } catch { return null; } };
let me = "";
/** This window, the same after a reload. */
function here() {
  if (me) return me;
  try { me = box("sessionStorage")?.getItem("nx.window") || ""; } catch { me = ""; }
  if (!me) { me = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`; try { box("sessionStorage")?.setItem("nx.window", me); } catch { /* only this page then */ } }
  return me;
}
export const fileKey = path => `file:${String(path || "").replace(/\\/g, "/")}`;
const keyOf = note => (note?.file ? fileKey(note.file) : note?.id ? `page:${note.id}` : "");
function read(key) {
  try { const entry = JSON.parse(box("localStorage")?.getItem(PREFIX + key)); return typeof entry?.body === "string" ? entry : null; } catch { return null; }
}
const forget = key => { try { box("localStorage")?.removeItem(PREFIX + key); } catch { /* nothing was kept */ } };

/** Keep what is written in this note. `sent`: the words of a save still on its way. */
export function holdWords(note, body, sent = null, now = Date.now()) {
  const key = keyOf(note);
  if (!key) return;
  const entry = { body, ...(note.modified ? { modified: note.modified } : {}), ...(sent != null && sent !== body ? { sent } : {}), at: now, by: here() };
  try { box("localStorage")?.setItem(PREFIX + key, JSON.stringify(entry)); } catch { /* no room or private browsing: the open page still has them */ }
}
/** The PC has them: `body` leaves newer words of the same note alone. */
export function dropWords(note, body = null) {
  const key = keyOf(note), entry = key && read(key);
  if (entry && entry.by === here() && (body == null || entry.body === body)) forget(key);
}
/** What was written in this note and never saved, or null. */
export function heldWords(note, now = Date.now()) {
  const key = keyOf(note), entry = key && read(key);
  return entry && (entry.by === here() || now - entry.at > TYPING_MS) ? entry : null;
}
const keys = () => { const store = box("localStorage"), found = []; try { for (let at = 0; at < (store?.length || 0); at += 1) { const key = store.key(at); if (key?.startsWith(PREFIX)) found.push(key.slice(PREFIX.length)); } } catch { /* storage refused */ } return found; };
/** New pages that never became a file: [{ id, body, sent }]. Entries nobody came back for go on the way. */
export function heldPages(now = Date.now()) {
  const pages = [];
  for (const key of keys()) {
    const entry = read(key);
    if (!entry || now - entry.at > KEEP_MS) { forget(key); continue; }
    if (key.startsWith("page:") && entry.body.trim() && (entry.by === here() || now - entry.at > TYPING_MS)) pages.push({ id: key.slice(5), ...entry });
  }
  return pages.sort((a, b) => a.at - b.at);
}
export const dropPage = id => forget(`page:${id}`);
/** The files with words that are not saved, as fileKey()s, for the list. */
export const heldFiles = () => new Set(keys().filter(key => key.startsWith("file:")));

/** Tick the nth box of the page: the nth task in the text that is drawn as one (a task with no words, or one inside a block of code, is drawn as plain text). */
export function tickTask(text, nth) {
  let at = nth, fence = "";
  return String(text).split("\n").map(line => {
    const mark = /^\s*(?:>\s*)*(`{3,}|~{3,})/.exec(line)?.[1];
    if (mark && (!fence || (mark[0] === fence[0] && mark.length >= fence.length))) { fence = fence ? "" : mark; return line; }
    if (fence) return line;
    return line.replace(/^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[)([ xX])(?=\][ \t]+\S)/, (whole, before, tick) => (at-- === 0 ? `${before}${tick === " " ? "x" : " "}` : whole));
  }).join("\n");
}
