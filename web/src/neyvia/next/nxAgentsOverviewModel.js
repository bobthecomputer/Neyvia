// Plain names for where a row comes from (15 Oct: "Conductor" and "Missions" named the engine, not what it does for you).
import { storyLabel, endedLabel, needsYou } from './nxSummaryMeaning.js';
export function overviewStateLabel(row) {
  if (!['done', 'completed'].includes(row.state)) return STATE_NAMES[row.state] || row.state;
  const report = row.activity || row.progress?.text || row.lastMessage;
  if (needsYou(report)) return row.attention?.reason || "Finished with a question";
  return storyLabel(report) || row.outcomeLabel || endedLabel(report);
}
export const SOURCE_NAMES = { activity: "Latest steps", sessions: "Chats", parallel: "Parallel branches", conductor: "Goal runs", missions: "Big jobs", nightshift: "Work on its own", autopilot: "Autopilot", routines: "Routines", timers: "Timers", "computer-use": "Computer use", apps: "Apps" };
export const STATE_NAMES = { working: "Working", waiting: "Waiting for you", asking: "Asking you", done: "Done", failed: "Failed", stopped: "Stopped", ended: "Ended", unknown: "Not started / unreported" };

/** When to ask again without waiting for the 15 s fallback: soon while chat tails are still being read
 *  (stillReading), backing off 0.5, 1, 2, 3 s; 3 s while the overview is loading; otherwise not at all. */
export function rereadDelay(data, tries = 0) {
  if (data?.stillReading) return Math.min(3000, 500 * 2 ** Math.max(0, tries));
  return data?.loading ? 3000 : null;
}

// "Is it working?" (plan 33 §7): a working row that has shown no activity for this long is called quiet,
// so a wedged run stands out from a busy one. The backend sends lastActivityAt; nothing here guesses it.
export const QUIET_AFTER_MS = 10 * 60 * 1000;
// A live row idle for longer than this (a mission that stopped waiting two days ago, a chat nobody touched since
// yesterday) is folded into "Older": still honest, out of the way. "Waiting for you" then means today's work.
export const OLDER_AFTER_MS = 24 * 60 * 60 * 1000;
// A chat that stopped with an error asks for a look while the error is fresh: the sidebar's Needs you lane and Home's
// headline. After this its row still reads "Stopped with an error", but it no longer heads the screen (15 Dec: a
// 22-hour-old error sat above six working chats).
export const ERROR_FRESH_MS = 2 * 60 * 60 * 1000;
const LIVE = new Set(["working", "waiting", "asking"]);

const at = value => { const time = value ? Date.parse(value) : NaN; return Number.isFinite(time) ? time : null; };

/** Milliseconds since the row last showed life (its latest event, else its start); null when unknown. */
export function quietFor(row, now = Date.now()) {
  const last = at(row?.lastActivityAt) ?? at(row?.startedAt);
  return last == null ? null : Math.max(0, now - last);
}

/**
 * When the picture was taken: the oldest observation among the sources that answered (each is read on its own
 * clock and served from a short cache), else the aggregate's own stamp; null when nothing says. Silence is
 * measured as of this moment, so a snapshot read minutes later cannot call every row quiet.
 */
export function observationTime(data) {
  const stamps = (data?.sources || []).filter(source => source?.available).map(source => at(source.at)).filter(value => value != null);
  return stamps.length ? Math.min(...stamps) : at(data?.at);
}

/** Short "2m" / "1h 5m" for a span of milliseconds. */
export function spanText(ms) {
  if (!Number.isFinite(ms) || ms < 0) return "";
  const minutes = Math.floor(ms / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ""}`;
}

/**
 * Every live row as one flat list for the "Running now" section: state word, tone, how long it has been
 * quiet, and a stable order by start time and identity. `recent` is what
 * finished in the last hour, newest first, so "did it finish?" has an answer too.
 */
export function runningRows(data, now = Date.now(), quietAfter = QUIET_AFTER_MS, olderAfter = OLDER_AFTER_MS) {
  const nodes = Array.isArray(data?.nodes) ? data.nodes : [];
  const shaped = nodes.map(input => {
    // A cached waiting label is not an open request. All current producers
    // publish requestOpen from the same evidence the chat's answer card uses.
    const row = ['waiting', 'asking'].includes(input.state) && !(input.requestOpen || input.attention?.relevant)
      ? { ...input, state: 'unknown' } : input;
    const quiet = quietFor(row, now);
    // A timer counts down, it never reports: silence is not a sign it is stuck.
    const stuck = row.state === "working" && !row.waitingOn && !row.waits && row.source !== "timers" && quiet != null && quiet >= quietAfter;
    const needs = row.state === "waiting" || row.state === "asking";
    // Idle for more than a day (timers excepted): folded into "Older", not counted as today's work.
    const older = LIVE.has(row.state) && !needs && row.source !== "timers" && quiet != null && quiet >= olderAfter;
    const word = stuck ? `Quiet for ${spanText(quiet)}` : overviewStateLabel(row);
    const tone = word?.startsWith('Needs you') || needs ? "gold" : word === 'Blocked' ? 'red' : stuck ? "caution" : row.state === "working" ? "live" : row.state === "failed" ? "red" : "idle";
    const rank = needs ? 0 : stuck ? 1 : row.state === "working" ? 2 : 3;
    // Helpers nest under their parent's plan (idea 58); the flat list itself is unchanged.
    const helpers = nodes.filter(child => child.parentId === row.id).map(child => ({ id: child.id, title: child.title, state: child.state, activity: child.activity, plan: child.plan || null,
      eta: child.eta || null, waits: child.waits || null, reported: Boolean(child.reported), lastActivityAt: child.lastActivityAt || null, startedAt: child.startedAt || null }));
    return { ...row, helpers, quietMs: quiet, stuck, needs, older, word, tone, rank, source: row.source || "sessions", sourceName: SOURCE_NAMES[row.source] || row.source || "" };
  });
  // Activity and status changes do not move a live row under the owner's pointer.
  const byRank = (a, b) => a.rank - b.rank || (at(b.lastActivityAt) || 0) - (at(a.lastActivityAt) || 0) || String(a.id).localeCompare(String(b.id));
  const live = shaped.filter(row => LIVE.has(row.state) && !row.older).sort(byRank);
  const older = shaped.filter(row => row.older).sort(byRank);
  const recent = shaped.filter(row => ["done", "failed", "stopped", "ended"].includes(row.state) && quietFor(row, now) != null && quietFor(row, now) <= 60 * 60 * 1000)
    .sort((a, b) => (a.quietMs ?? 0) - (b.quietMs ?? 0));
  // Background chats (codex exec, harness runs) work outside the sidebar: the footer's "N chats working" cannot count them.
  // Counted with the same rule as "working": a quiet background row is quiet, not "1 of them in the background".
  const background = live.filter(row => row.state === "working" && !row.stuck && row.source === "sessions" && row.background).length;
  // A request folded into Older is still unanswered; the fold hides it from today's list, never from the count.
  const olderNeeds = older.filter(row => row.needs).length;
  return { live, older, recent, counts: { working: live.filter(row => row.state === "working" && !row.waitingOn && !row.waits && !row.stuck).length, waitingOn: live.filter(row => (row.waitingOn || row.waits) && !row.needs).length, needs: live.filter(row => row.needs).length, quiet: live.filter(row => row.stuck).length, older: older.length, background, olderNeeds } };
}

/**
 * Who works with whom: every lead that started someone, followed by its helpers in the order they hang under it
 * ({ row, depth }), split into teams where someone still works and the rest; and the messages, questions and waits
 * between two of them. A chat that works alone is in the list itself and not here.
 */
export function workTeams(data) {
  const nodes = data?.nodes || [], byId = new Map(nodes.map(row => [row.id, row])), under = new Map();
  for (const row of nodes) if (row.parentId && byId.has(row.parentId)) under.set(row.parentId, [...(under.get(row.parentId) || []), row]);
  const order = (a, b) => Number(LIVE.has(b.state)) - Number(LIVE.has(a.state)) || (at(b.lastActivityAt) || 0) - (at(a.lastActivityAt) || 0);
  const seen = new Set();
  const walk = (row, depth) => seen.has(row.id) ? [] : (seen.add(row.id), [{ row, depth }, ...(under.get(row.id) || []).sort(order).flatMap(child => walk(child, depth + 1))]);
  const teams = nodes.filter(row => under.has(row.id) && !byId.has(row.parentId)).sort(order).map(row => walk(row, 0));
  const live = team => team.some(({ row }) => LIVE.has(row.state));
  const talks = (data?.edges || []).filter(edge => edge.kind !== "parent").map(edge => ({ ...edge, from: byId.get(edge.from), to: byId.get(edge.to) })).filter(edge => edge.from && edge.to)
    // What an ended chat once waited for is over; a message stays, it was said.
    .filter(edge => edge.kind !== "waiting on" || LIVE.has(edge.from.state));
  return { working: teams.filter(live), earlier: teams.filter(team => !live(team)), talks };
}
