// Which transcript tool items are Night Shift calls a card should follow in the chat (NxNightCards.jsx renders them):
// the scheduler's readings (17), a colleague called by name (18), recipes (19), the morning review (23) and the
// initiative's proposals (24). Pure: no React, no store. The saved Night Shift records stay the truth; this only reads
// the call so a card knows what to fetch. Every harness names the call its own way: Claude Code and Codex go through the
// Neyvia mod's tools_call, Neyvia Native through neyvia_native_call, and some tool lists name the tool directly.

export const NIGHT_ACTIONS = ["scheduler", "colleagues", "recipes", "recap", "initiative"];
const ACTION = new RegExp(`(?:^|["'./_])(?:neyvia[._])?nightshift[._](${NIGHT_ACTIONS.join("|")})(?=["'\\s,}]|$)`);
export const COLLEAGUE_TASK = /\bcolleague-(?:builder|reviewer|designer|tester)-[0-9a-f]{8}\b/;

function parse(value) {
  if (value && typeof value === "object") return value;
  if (typeof value !== "string" || !/^\s*\{/.test(value)) return null;
  try { const parsed = JSON.parse(value); return parsed && typeof parsed === "object" ? parsed : null; } catch { return null; }
}

function text(value) {
  if (typeof value === "string") return value;
  try { return JSON.stringify(value ?? ""); } catch { return ""; }
}

/** The arguments the Night Shift tool itself received, through any wrapper. */
export function nightArgs(data = {}) {
  const raw = parse(data.args ?? data.input) || {};
  const inner = raw.arguments ?? raw.arguments_json ?? raw.args;
  return parse(inner) || (raw.tool || raw.tool_id || raw.toolId ? {} : raw);
}

/** The Night Shift call a tool item is ({action, op, args, output}), or null. */
export function nightCall(item) {
  if (item?.kind !== "tool") return null;
  const data = item.data || {};
  const raw = parse(data.args ?? data.input) || {};
  const named = String(raw.tool || raw.tool_id || raw.toolId || data.name || data.tool || "");
  const match = named.match(ACTION) || (/(tools_call|native[._]call)$/.test(String(data.name || "")) ? text(data.args ?? data.input).match(ACTION) : null);
  if (!match) return null;
  const args = nightArgs(data);
  const output = text(data.output ?? data.result ?? "");
  return { action: match[1], op: String(args.op || (match[1] === "recap" ? "read" : "list")), args, output,
           failed: data.status === "error", running: data.status === "running" };
}

/** The Night Shift calls in one rendered thread block, at most one card per kind of call (the last one wins). */
export function nightCalls(block) {
  const items = block?.type === "tools" ? block.items : block?.item ? [block.item] : [];
  const found = new Map();
  for (const item of items) {
    const call = nightCall(item);
    if (!call || call.failed) continue;
    if (call.action === "colleagues" && call.op !== "call") continue; // listing colleagues needs no card
    found.set(call.action === "colleagues" ? item.id : call.action, { item, call });
  }
  return [...found.values()];
}

/** The colleague task a call created, read from its output. */
export function colleagueTask(call) {
  return (String(call?.output || "").match(COLLEAGUE_TASK) || [])[0] || "";
}

export function minutes(seconds) {
  if (seconds == null) return "";
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

/** "claude-haiku-5-5" -> "Haiku 5.5"; a plain alias stays as it is, capitalised. */
export function modelName(value) {
  const name = String(value || "").trim();
  if (!name) return "";
  const match = name.match(/^claude-([a-z]+)-(\d+)-(\d+)/i);
  if (match) return `${match[1][0].toUpperCase()}${match[1].slice(1)} ${match[2]}.${match[3]}`;
  const short = name.split("|").pop();
  return short[0].toUpperCase() + short.slice(1);
}

export const TASK_WORDS = { waiting: "Waiting", running: "Working", done: "Done", blocked: "Stopped", needs_review: "Finished, check it" };
