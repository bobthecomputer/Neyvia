// Plain reports (harness build 18 Nov): the come-back brief of unread turn results, read like mail, and the
// "while you were away" notice. The service keeps one plain summary per turn (plain_reports.py); this file only
// reads it, marks chats read when Paul opens them and says what finished while he was away.
import { useSyncExternalStore } from "react";
import { backendBase } from "./nxApi.js";
import { os } from "./nxOsStore.js";
import { cutLine } from "./nxLineWords.js";

const AWAY_MS = 30 * 60 * 1000;
const PRESENT_KEY = "nx.reports.presentAt";
let state = { brief: null, error: "" };
const listeners = new Set();
const set = patch => { state = { ...state, ...patch }; for (const listener of listeners) listener(); };
export const useReportsBrief = () => useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, () => state);

async function request(path, body) {
  const response = await fetch(`${backendBase()}/api/ui/reports/${path}`, { credentials: "include", signal: AbortSignal.timeout(15000),
    ...(body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
  const value = await response.json().catch(() => null);
  if (!value || !response.ok || value.ok === false) throw new Error(value?.error || "The list of results could not be read.");
  return value.data ?? value;
}

let flight = null;
export function readBrief() {
  flight ||= request("brief").then(brief => { set({ brief, error: "" }); return brief; },
    error => { set({ error: error.message }); throw error; }).finally(() => { flight = null; });
  return flight;
}

/** Opening a chat reads its results, like opening a mail. */
export function noteChatOpened(sessionId) {
  // Before the brief was read once, ask anyway: the service ignores a chat with nothing unread.
  if (!sessionId || state.brief && !state.brief.items?.some(item => item.sessionId === sessionId)) return;
  void request("read", { sessionId }).then(brief => set({ brief })).catch(() => {});
}
export const markAllRead = () => request("read", { all: true }).then(brief => { set({ brief }); return brief; });

function readPresent() { try { return Number(localStorage.getItem(PRESENT_KEY)) || 0; } catch { return 0; } }
function writePresent(at) { try { localStorage.setItem(PRESENT_KEY, String(at)); } catch { /* still works without storage */ } }
const present = () => !document.hidden && document.hasFocus();
/** The PC's own idle time (waiting_agents.presence, GetLastInputInfo): a person who walks away from a focused Neyvia
 *  window is away too. 12 Dec: with focus alone, a window left in front never started "away" and no brief came. */
const IDLE_AWAY_S = 120;
let idleSeconds = 0;
async function readIdle() {
  try {
    const response = await fetch(`${backendBase()}/api/ui/waiting`, { method: "POST", credentials: "include", signal: AbortSignal.timeout(5000),
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ presence: true }) });
    const value = await response.json();
    const seconds = Number((value?.data ?? value)?.presence?.idleSeconds);
    idleSeconds = Number.isFinite(seconds) ? seconds : 0;
  } catch { idleSeconds = 0; /* no reading: window focus decides, as before */ }
  return idleSeconds;
}
/** What Neyvia may answer in your place while you are away (waiting_agents.settings). */
export async function waitingSettings(patch) {
  const response = await fetch(`${backendBase()}/api/ui/waiting`, { method: "POST", credentials: "include", signal: AbortSignal.timeout(8000),
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch ? { settings: patch } : {}) });
  const value = await response.json();
  if (!response.ok || value?.ok === false) throw new Error(value?.error || "This setting could not be read.");
  return (value?.data ?? value).settings;
}
/** Quiet until back (morning_brief.py): away from Neyvia for 30 minutes or more. Only what needs Paul reaches the
 *  desktop then; finished work waits for the come-back brief instead of a notice each. */
export const awayForLong = () => (!present() || idleSeconds >= IDLE_AWAY_S) && readPresent() > 0 && Date.now() - readPresent() >= AWAY_MS;

/**
 * Says what finished while Paul was away: when he comes back after 30 minutes or more (or opens Neyvia after
 * being away that long) and something new finished, failed or needs him, one notice opens Activity.
 * `needs` says how many chats need him now (homeOverview's count). Returns a stop function.
 */
export function startComeBack({ openRecent, needs = () => 0 }) {
  let away = readPresent() ? Date.now() - readPresent() >= AWAY_MS : false;
  let shownFor = 0;
  const check = async () => {
    if (!present()) return;
    const was = readPresent();
    writePresent(Date.now());
    if (!away && !(was && Date.now() - was >= AWAY_MS)) return;
    away = false;
    try {
      const brief = await readBrief();
      const morning = brief.morning;
      if (!brief.unread && !morning?.items?.length) return;
      const newest = morning?.items?.length ? Math.max(...morning.items.map(item => item.at)) : brief.items[0]?.at;
      if (shownFor === newest) return;
      shownFor = newest;
      // The morning brief: one line per chat, what needs Paul first (morning_brief.py); the toast points to it.
      os.notify({ id: "reports-come-back", level: needs() || morning?.counts?.failed ? "warning" : "info", sticky: true,
        message: comeBackWords(morning, needs()),
        detail: morning ? morningDetail(morning) : brief.items.slice(0, 3).map(item => item.title).join(", "),
        action: { label: "See what happened", run: openRecent } });
    } catch { /* the list stays in Recent */ }
  };
  const tick = async () => {
    if (!present() || await readIdle() >= IDLE_AWAY_S) return;  // nobody at the PC: the last-present time stays put
    const was = readPresent();
    if (was && Date.now() - was >= AWAY_MS) void check();  // back after a long idle with the window still in front
    else writePresent(Date.now());
  };
  const onReturn = () => { void check(); };
  window.addEventListener("focus", onReturn);
  document.addEventListener("visibilitychange", onReturn);
  const timer = setInterval(() => { void tick(); }, 30000);
  void check();
  return () => { window.removeEventListener("focus", onReturn); document.removeEventListener("visibilitychange", onReturn); clearInterval(timer); };
}

/** "Good morning: 2 need you, 12 finished, 1 failed." Who needs you is counted now, by the one function that counts it
 *  (homeOverview); the brief only says what happened while you were away. */
export function comeBackWords(morning, needs = 0) {
  const did = String(morning?.did || ""), asks = needs ? `${needs} ${needs === 1 ? "needs" : "need"} you` : "";
  const rest = asks && did ? did[0].toLowerCase() + did.slice(1) : did;
  return `${morning?.greeting || "While you were away"}${asks || rest ? `: ${[asks, rest].filter(Boolean).join(", ")}` : ""}.`;
}
/** A stored summary's title without its own count of who needs you: that number was true when it was written, and the
 *  bell counts now. "Good morning: 29 need you, 74 finished" reads "Good morning: 74 finished". */
export function withoutNeeds(title) {
  return String(title || "").replace(/(:\s*)?\b\d+ needs? you\b(,\s*)?/i, (_, colon = "", comma) => (comma ? colon : "")).trim();
}
/** The toast's detail: the first lines, needs-you first, each "Chat: what" (the brief itself has the proof links). */
export function morningDetail(morning) {
  return (morning?.items || []).slice(0, 3).map(item => `${item.title}: ${cutLine(item.line, 90)}`).join(" · ");
}

// Checked / claimed / felt: one mark per line, never mixed (plain_reports.mark on the service).
export const MARKS = {
  checked: { glyph: "●", label: "Checked", title: "A real check ran in this turn (a command, a test or a look at the page)" },
  claimed: { glyph: "○", label: "Claimed", title: "The agent says so; nothing in this turn checked it" },
  felt: { glyph: "◌", label: "Felt", title: "An impression, not a result" },
};

/** The stall line, the same words as plain_reports.stall_line on the service. */
export function stallLine(quietMs, waitingOn = "", lastStep = "") {
  if (!Number.isFinite(quietMs) || quietMs < 5 * 60000) return "";
  const minutes = Math.max(1, Math.floor(quietMs / 60000));
  const hours = Math.floor(minutes / 60), rest = minutes % 60;
  const span = minutes < 60 ? `${minutes} min` : rest && hours < 6 ? `${hours} h ${rest} min` : `${hours} h`;
  if (waitingOn) return `No progress for ${span}: waiting on ${waitingOn.replace(/\.$/, "")}`;
  if (lastStep) return `No progress for ${span}: last step was ${lastStep.replace(/\.$/, "")}`;
  return `No progress for ${span}: no step reported`;
}
