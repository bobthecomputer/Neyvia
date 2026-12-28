// Text changed in the file editor and not saved yet, kept for each file while its editor is closed. Here only in this
// window's memory: a file can be large or hold secrets, so it is never copied to the browser's lasting storage. A reload
// hands it on through the tab's own storage, which is emptied as soon as the page is back. The PC gets a copy while the
// person types (file.hold, src/grant_agent/file_drafts.py), so the words outlive a closed window, a crash and an update.
// One entry for each file: { text, base: the text it was changed from, hash: the version on disk it was changed from, eol, bom }.
const HANDOVER = "nx.files.unsaved";
const MOST = 1_000_000; // characters handed over a reload; more than that stays behind the browser's own question

const tab = () => { try { return globalThis.sessionStorage || null; } catch { return null; } };
const drafts = new Map();

export const holdDraft = (path, draft) => {
  const before = drafts.get(path);
  drafts.set(path, draft);
  if (before?.text !== draft.text || before?.hash !== draft.hash) sendSoon(path);
};
export const dropDraft = path => { if (drafts.delete(path)) sendSoon(path, 0); };
export const heldDraft = path => drafts.get(path) || null;
export const anyDrafts = () => drafts.size > 0;
/** Files whose save is still on its way. Kept here, because a screen that slides away is drawn a second time while it goes. */
export const savesUnderWay = new Set();

// The PC's copy. One request at a time for each file, always with the newest words; a file without words is let go there.
const PAUSE = 600; // after the last key
const STEADY = 5000; // while the typing does not stop, and before a send that failed is tried again
const rows = new Map(); // path -> { timer, since: the first words not sent yet, flight, again }
// A keepalive request can overtake an ordinary send. Each page orders its own holds and discards.
const editor = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
let order = 0;
export const draftDelivery = path => ({ path, editor, order: ++order });
let pc = null; // { call(op, args, options), refused(path, message) }

export function connectDrafts(connection) {
  pc = connection;
  for (const path of drafts.keys()) sendSoon(path);
}
function sendSoon(path, wait = PAUSE) {
  if (!pc) return;
  const row = rows.get(path) || { timer: 0, since: 0, flight: null, again: false };
  rows.set(path, row);
  row.since ||= Date.now();
  clearTimeout(row.timer);
  row.timer = setTimeout(() => void send(path), Math.min(wait, Math.max(0, row.since + STEADY - Date.now())));
}
function send(path, leaving = false) {
  const row = rows.get(path);
  if (!row || !pc) return Promise.resolve();
  clearTimeout(row.timer);
  if (row.flight && !leaving) { row.again = true; return row.flight; } // the newest words follow the ones on their way
  row.since = 0;
  const draft = drafts.get(path);
  const { call, refused } = pc;
  const delivery = draftDelivery(path);
  const flight = (draft ? call("file.hold", { ...delivery, text: draft.text, hash: draft.hash, eol: draft.eol, bom: draft.bom }, { leaving })
    : call("file.drop", delivery, { leaving }))
    .then(answer => { if (draft && answer?.held === false && answer.message) refused(path, answer.message); },
      error => {
        if (row.flight !== flight) return;
        if (error?.status >= 400 && error.status < 500) { row.again = false; return; } // a PC that does not know this yet, or a file it may not touch
        if (error?.status === 503 && draft) refused(path, error.message);
        if (drafts.get(path) === draft) sendSoon(path, STEADY);
      })
    .finally(() => {
      if (row.flight !== flight) return;
      row.flight = null;
      if (row.again) { row.again = false; void send(path); }
    });
  row.flight = flight;
  return flight;
}
/** Send what waits now: the editor closes, or the window goes out of sight and may not come back. */
export function flushDrafts(only = "", leaving = false) {
  for (const [path, row] of rows) if (row.since && (!only || path === only)) void send(path, leaving);
}
/** Before a save: nothing for this file waits or is on its way, so an older copy cannot arrive after it. */
export async function settleDraft(path) {
  const row = rows.get(path);
  if (!row) return;
  clearTimeout(row.timer);
  row.since = 0; row.again = false;
  await row.flight;
}
/** The save is over: what is still not saved goes to the PC again. */
export const keepOn = path => { if (drafts.has(path)) sendSoon(path); };
/** The words the PC kept for a file, before its editor opens. Words in this window are newer and stay. */
export function takeKept(path, kept) {
  if (typeof kept?.text !== "string" || drafts.has(path)) return;
  drafts.set(path, { text: kept.text, hash: kept.hash, eol: kept.eol, bom: kept.bom });
}

/** How the editor starts on this file: with the words kept for it, or as it is on disk. */
export function startFrom(file) {
  const held = heldDraft(file.path);
  const disk = { text: file.text, base: file.text, hash: file.hash, changedSince: false };
  if (!held) return disk;
  if (held.text === file.text) { dropDraft(file.path); return disk; } // the same words are on disk already
  // Words from the PC come without the text they were changed from: the file as it is now stands in, their version stays.
  return { text: held.text, base: held.base ?? file.text, hash: held.hash, changedSince: held.hash !== file.hash };
}

/** The page is going away: hand the kept text to the page that comes back in this tab. */
export function packDrafts() {
  try {
    if (!drafts.size) { tab()?.removeItem(HANDOVER); return; }
    const packed = JSON.stringify([...drafts]);
    if (packed.length <= MOST) tab()?.setItem(HANDOVER, packed);
  } catch { /* no room: the browser has asked already */ }
}
export function unpackDrafts() {
  try {
    const packed = tab()?.getItem(HANDOVER);
    if (!packed) return;
    tab().removeItem(HANDOVER);
    for (const [path, draft] of JSON.parse(packed)) if (typeof draft?.text === "string" && !drafts.has(path)) drafts.set(path, draft);
  } catch { /* nothing was handed over */ }
}

if (typeof window !== "undefined" && window.addEventListener) {
  unpackDrafts();
  window.addEventListener("pagehide", () => { packDrafts(); flushDrafts("", true); });
  window.addEventListener("blur", () => flushDrafts());
  globalThis.document?.addEventListener?.("visibilitychange", () => { if (document.visibilityState === "hidden") flushDrafts("", true); });
  window.addEventListener("pageshow", () => { try { tab()?.removeItem(HANDOVER); } catch { /* fine */ } });
  window.addEventListener("beforeunload", event => { if (anyDrafts()) { event.preventDefault(); event.returnValue = ""; } });
}
