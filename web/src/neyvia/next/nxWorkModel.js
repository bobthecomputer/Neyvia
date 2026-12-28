// Pieces of work in the Agents overview (3 Dec 2026, plan 47 with seven tracks at once): a lead chat with the helper
// and linked chats it started under one heading, each row with its remaining time and finish clock, what it waits
// on, and a warning when two live chats do the same task in the same folder and branch. The backend
// (agents_overview_work.py) supplies leadId / workId / eta / waits / gpu / duplicates; this file only words them.

const at = value => { const n = typeof value === "number" ? value : Date.parse(value); return Number.isFinite(n) ? n : null; };

/** "under a minute", "12 min", "1 h 5 min". */
export function spanWords(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return "under a minute";
  const minutes = Math.round(s / 60);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
}

/** A clock time Paul reads at a glance: "15:40", or "Thu 09:10" when it is not today. */
export function clockWords(ms, now = Date.now()) {
  if (!Number.isFinite(ms)) return "";
  const date = new Date(ms), today = new Date(now);
  const time = date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return date.toDateString() === today.toDateString() ? time : `${date.toLocaleDateString("en-GB", { weekday: "short" })} ${time}`;
}

/**
 * One estimate, counted down from when it was measured: remaining seconds (negative once it runs over), the finish
 * clock, and how often it was revised. Null without an estimate.
 */
export function etaReading(eta, now = Date.now()) {
  if (!eta || typeof eta.remainingSeconds !== "number") return null;
  const measured = at(eta.at) ?? now;
  const remaining = eta.remainingSeconds - Math.max(0, now - measured) / 1000;
  const finishAt = now + remaining * 1000;
  const overdue = remaining <= 0;
  const revised = eta.revisionCount || eta.revisions?.length || 0;
  const last = eta.revisions?.length ? eta.revisions[eta.revisions.length - 1] : null;
  const first = typeof eta.originalTargetSeconds === "number" ? eta.originalTargetSeconds : null;
  return {
    remaining, finishAt, overdue, revised,
    left: overdue ? `${spanWords(-remaining)} over its estimate` : remaining < 60 ? "Less than a minute left" : `About ${spanWords(remaining)} left`,
    finish: overdue ? "estimate passed" : `done about ${clockWords(finishAt, now)}`,
    revisedWords: revised ? `revised ${revised === 1 ? "once" : `${revised} times`}` : "",
    title: [eta.label ? `Estimate: ${eta.label}` : "", first != null ? `First estimate: ${spanWords(first)}` : "",
      ...(eta.revisions || []).map(row => `Revised${row.at ? ` at ${clockWords(at(row.at), now)}` : ""}: ${spanWords(row.remainingSeconds)} left${row.reason ? ` (${row.reason})` : ""}`),
      eta.source === "report" ? "Reported by the chat" : eta.source === "timer" ? "From the chat's own timer" : ""].filter(Boolean).join("\n"),
    lastReason: last?.reason || "",
  };
}

const WAIT_WORDS = { you: "Waiting for you", gpu: "Waiting on the GPU", capacity: "Waiting on capacity", chat: "Waiting on another chat", other: "Waiting" };
const waitLine = text => (/^waiting\b/i.test(text) ? text : `Waiting on ${text}`);
/** The row's wait in plain words: a short state word and the full line. */
export function waitWords(row) {
  const wait = row?.waits;
  if (wait) return { kind: wait.kind, word: WAIT_WORDS[wait.kind] || "Waiting", line: waitLine(String(wait.text || "")), since: wait.since || null };
  if (row?.waitingOn) return { kind: "other", word: "Waiting", line: waitLine(String(row.waitingOn)), since: null };
  return null;
}

const WAIT_COUNT = { you: "waiting for you", gpu: "waiting on the GPU", capacity: "waiting on capacity", chat: "waiting on another chat", other: "waiting" };
const LIVE = new Set(["working", "waiting", "asking"]);
const live = row => LIVE.has(row.state);

/** A group's one-line state and its finish: counts by state and wait, the last finish clock, rows without estimates. */
export function groupSummary(members, now = Date.now()) {
  const rows = members.flatMap(row => [row, ...(row.helpers || []).filter(child => child.reported || child.eta)]);
  const count = { working: 0, needs: 0, done: 0, failed: 0, waits: {} };
  for (const row of rows) {
    const wait = waitWords(row);
    if (row.state === "waiting" || row.state === "asking") count.needs++;
    else if (wait && live(row)) count.waits[wait.kind] = (count.waits[wait.kind] || 0) + 1;
    else if (row.state === "working") count.working++;
    else if (row.state === "failed") count.failed++;
    else if (["done", "ended", "stopped"].includes(row.state)) count.done++;
  }
  const readings = rows.filter(live).map(row => ({ row, eta: etaReading(row.eta, now) }));
  const timed = readings.filter(item => item.eta);
  const finishAt = timed.length ? Math.max(...timed.map(item => item.eta.finishAt)) : null;
  const untimed = readings.filter(item => !item.eta).length;
  const revised = timed.filter(item => item.eta.revised).length;
  const waitText = Object.entries(count.waits).map(([kind, n]) => `${n} ${WAIT_COUNT[kind] || "waiting"}`);
  const parts = [count.needs ? `${count.needs} need${count.needs === 1 ? "s" : ""} you` : "", count.working ? `${count.working} working` : "",
    ...waitText, count.failed ? `${count.failed} stopped with an error` : "", count.done ? `${count.done} done` : ""].filter(Boolean);
  const anyLive = readings.length > 0;
  const word = count.needs ? "Needs you" : count.working ? "Working" : Object.keys(count.waits).length ? "Waiting" : count.failed ? "Stopped with an error" : "Finished";
  const tone = count.needs ? "gold" : count.working ? "live" : Object.keys(count.waits).length ? "caution" : count.failed ? "red" : "idle";
  const finish = finishAt == null ? (anyLive ? "No finish time yet: nobody in this piece gave an estimate" : "")
    : finishAt <= now ? "Every estimate has passed; still running" : `All done about ${clockWords(finishAt, now)} · in ${spanWords((finishAt - now) / 1000)}`;
  const notes = [revised ? `${revised} estimate${revised === 1 ? "" : "s"} revised` : "", finishAt != null && untimed ? `${untimed} without an estimate` : ""].filter(Boolean);
  return { word, tone, line: parts.join(" · "), finish, notes, finishAt, untimed, rows: rows.length };
}

/**
 * Fold the flat Recent rows into pieces of work: a lead row (workId === its id) carries its members, in the place of
 * its most recent member, and the members leave the flat list. Rows without a piece stay as they were.
 */
export function foldWork(rows) {
  const pieces = new Map();
  for (const row of rows) if (row.workId) (pieces.get(row.workId) || pieces.set(row.workId, []).get(row.workId)).push(row);
  const out = [], placed = new Set();
  for (const row of rows) {
    if (!row.workId || !pieces.has(row.workId)) { out.push({ kind: "row", row }); continue; }
    if (placed.has(row.workId)) continue;
    placed.add(row.workId);
    const members = pieces.get(row.workId);
    const lead = members.find(member => member.id === row.workId);
    if (!lead || members.length < 2) { members.forEach(member => out.push({ kind: "row", row: member })); continue; }
    const rank = member => member.needs ? 0 : member.state === "working" ? 1 : LIVE.has(member.state) ? 2 : 3;
    const helpers = members.filter(member => member !== lead).sort((a, b) => rank(a) - rank(b) || String(a.startedAt || "").localeCompare(String(b.startedAt || "")));
    out.push({ kind: "work", id: row.workId, lead, helpers });
  }
  return out;
}

/** "the GPU is held by X for 12 min; 2 waiting" in parts the pane lays out. */
export function gpuWords(gpu, titles, now = Date.now()) {
  if (!gpu) return null;
  if (!gpu.available) return { problem: gpu.error || "The GPU lock could not be read" };
  const name = item => (item.rowId && titles.get(item.rowId)) || shortCommand(item.label) || `process ${item.pid}`;
  const holder = gpu.holder ? { name: name(gpu.holder), command: gpu.holder.label, since: at(gpu.holder.since), rowId: gpu.holder.rowId } : null;
  const waiters = (gpu.waiters || []).map(item => ({ name: name(item), command: item.label, since: at(item.since), rowId: item.rowId, pid: item.pid }));
  return { holder, waiters, free: !holder, held: holder?.since ? spanWords((now - holder.since) / 1000) : "" };
}

/** The script a GPU job runs, not the interpreter path in front of it. */
export function shortCommand(command) {
  const parts = String(command || "").split(/\s+/).filter(Boolean);
  const script = parts.find(part => /\.(py|js|mjs|ps1|exe|bat|cmd)$/i.test(part) && !/python(w)?(\d|\.)*\.exe$/i.test(part)) || parts[0] || "";
  return script.split(/[\\/]/).pop();
}
