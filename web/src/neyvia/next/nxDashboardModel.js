import { readingState } from "./nxReadingModel.js";
import { checkedProofsEModel } from "./nxProofsEContracts.js";
// Pure helpers for the read of running chats (Watch together, Usage and a chat's details).

/** "in 3h 12m", "in 2d 4h", "now"; empty when the app gave no reset time. */
function raw_resetsIn(iso, now = Date.now()) {
  const time = iso ? Date.parse(iso) : NaN;
  if (!Number.isFinite(time)) return "";
  const minutes = Math.round((time - now) / 60000);
  if (minutes <= 0) return "now";
  if (minutes < 60) return `in ${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `in ${hours}h${minutes % 60 ? ` ${minutes % 60}m` : ""}`;
  return `in ${Math.floor(hours / 24)}d${hours % 24 ? ` ${hours % 24}h` : ""}`;
}

/** How worried to look: the app's own warning first, then the share used. */
function raw_limitTone(limit) {
  if (!limit) return "idle";
  if (readingState(limit).stale || limit.availability === "unavailable") return "idle";
  if (limit.status === "rejected") return "red";
  const used = limitPercent(limit);
  if (used === null && limit.status !== "allowed_warning") return "idle";
  if (Number.isFinite(used) && used >= 90) return "red";
  if (limit.status === "allowed_warning" || (Number.isFinite(used) && used >= 75)) return "caution";
  return "green";
}

/** A plan percentage said both ways: a bare "93%" was read as 93% left. */
export function usedLeft(percent) {
  const used = Math.max(0, Math.min(100, Math.round(Number(percent))));
  return `${used}% used, ${100 - used}% left`;
}

/** Missing percentages must never become a reassuring 0% meter. */
export function limitPercent(limit) {
  const value = limit?.usedPercent;
  if (value == null || value === "") return null;
  const percent = Number(value);
  return Number.isFinite(percent) ? percent : null;
}

/** One line for what a chat is doing, from the dashboard row. */
export function nowText(row) {
  if (row?.now?.text) return row.now.text;
  if (row?.plan?.next) return `Next: ${row.plan.next}`;
  if (row?.status === "waiting_approval") return "Waiting for your approval";
  if (row?.status === "waiting_input") return "Waiting for your answer";
  return "";
}

export const DASH_PAGE = 16;

// Choose the chat before taking a page. An unanswered question and a live
// update can name the same chat, but it still has only one tile.
export function watchOrder(rows, target) {
  const unique = new Map();
  for (const row of rows) if (row?.id && !unique.has(row.id)) unique.set(row.id, row);
  const picked = unique.get(target);
  if (!picked) return [...unique.values()];
  unique.delete(target);
  return [picked, ...unique.values()];
}

/**
 * Pages of running chats read one after another, merged into one list. A chat can move
 * between pages while they are read (its status changed); it shows once, where it was seen first.
 */
function raw_mergePages(pages = []) {
  const seen = new Set();
  const sessions = [];
  for (const page of pages) {
    for (const row of page?.sessions || []) {
      if (!row?.id || seen.has(row.id)) continue;
      seen.add(row.id);
      sessions.push(row);
    }
  }
  const last = pages[pages.length - 1] || {};
  const first = pages[0] || {};
  const total = Number.isFinite(last.total) ? last.total : sessions.length;
  return { ...first, sessions, total, nextOffset: last.nextOffset ?? null, hasMore: Boolean(last.hasMore ?? last.nextOffset != null) };
}

// Public observers check the executable manual claims on every invocation.
export function resetsIn(...args) { return checkedProofsEModel("dashboard.resetsIn", args, raw_resetsIn(...args)); }
export function limitTone(...args) { return checkedProofsEModel("dashboard.limitTone", args, raw_limitTone(...args)); }
export function mergePages(...args) { return checkedProofsEModel("dashboard.mergePages", args, raw_mergePages(...args)); }
