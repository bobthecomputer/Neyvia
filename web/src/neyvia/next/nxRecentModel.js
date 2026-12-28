// Recent (was "Every agent"): one list, newest activity first, whatever state each chat is in. Live rows from the
// agents overview, plus the chats from the sidebar that are not running, each with its newest plain turn summary.
// Helpers fold under their parent's row (NxAgentPlan), they are not rows of their own.
import { stallLine } from "./nxReports.js";

const DAY = 86400000;
const at = value => { const n = typeof value === "number" ? (value < 1e12 ? value * 1000 : value) : Date.parse(value); return Number.isFinite(n) ? n : null; };
const CHAT_STATE = { working: "working", thinking: "working", running: "working", waiting_input: "asking", waiting_approval: "waiting",
  waiting: "waiting", failed: "failed", done: "done", completed: "done", idle: "done", stopped: "stopped" };

/** Rows for Recent from runningRows() output, the sidebar chats and the stored turn summaries. */
export function recentRows(running, chats = [], turns = {}, now = Date.now(), days = 7) {
  const live = [...(running?.live || []), ...(running?.recent || []), ...(running?.older || [])].filter(row => !row.parentId);
  const seen = new Set(live.map(row => row.sessionId).filter(Boolean));
  const rows = live.map(row => ({ ...row, turnSummary: row.turnSummary || (row.sessionId && turns[row.sessionId]) || null }));
  for (const chat of chats) {
    if (!chat?.id || chat.archived || seen.has(chat.id)) continue;
    const last = Math.max(at(chat.updated_at) || 0, at(turns[chat.id]?.at) || 0);
    if (!last || now - last > days * DAY) continue;
    const state = CHAT_STATE[chat.status] || "done";
    rows.push({ id: `chat:${chat.id}`, sessionId: chat.id, title: chat.title || "Untitled chat", app: chat.app, project: chat.project,
      state, word: state === "working" ? "Working" : state === "failed" ? "Stopped with an error" : state === "asking" || state === "waiting" ? "Needs you" : "Ended",
      tone: state === "working" ? "live" : state === "failed" ? "red" : state === "asking" || state === "waiting" ? "gold" : "idle",
      needs: state === "asking" || state === "waiting", lastActivityAt: new Date(last).toISOString(), actions: {}, helpers: [], source: "sessions",
      activity: "", turnSummary: turns[chat.id] || null, fromSidebar: true });
  }
  for (const row of rows) {
    row.lastAt = Math.max(at(row.lastActivityAt) || 0, at(row.turnSummary?.at) || 0);
    row.unread = Boolean(row.turnSummary?.unread);
    // A working chat that stopped moving says so in one line, including one that is waiting on something.
    row.stallLine = row.stuck || (row.waitingOn && row.state === "working") ? stallLine(row.quietMs, row.waitingOn || "", row.activity || "") : "";
  }
  return rows.sort((a, b) => b.lastAt - a.lastAt || String(a.id).localeCompare(String(b.id)));
}
