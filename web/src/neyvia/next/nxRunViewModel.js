// The chat screen's view of a run (connected_session_run_view_command): every sub-agent of any harness, the
// images the chat and its sub-agents made or looked at, the newest viewable output, and LAYA use. Pure, so the
// chat-ux contracts load it under node.

import { commandText } from "./nxCommandText.js";
import { cardWords } from "./nxSummarySignals.js";

const CARD_STATUS = { running: "running", done: "ok", interrupted: "interrupted", error: "error", unknown: "unknown", idle: "idle", blocked: "blocked", waiting: "waiting" };


/** A run-view roster row as a SubAgentCard row (NxSubAgents): the card reads its transcript when opened. */
export function cardRow(row) {
  // A Claude Code sidechain is read by its Agent call's tool id; a chat of its own by its child id.
  const sidechain = row.app === "claude-code" && row.toolId && !row.childId;
  return {
    id: sidechain ? row.toolId : row.id,
    rosterId: row.id,
    title: row.title || "Sub-agent",
    nickname: row.nickname || null,
    opening: row.opening || "",
    type: row.type || null,
    model: row.model || null,
    effort: null,
    background: false,
    harness: row.harness || "Agent",
    status: CARD_STATUS[row.status] || "unknown",
    // A clock only when its start is on record: an agent started before the chat's read window has no honest duration.
    // and a finished agent whose start and end are the same moment (both seen only in one later event) has none either.
    startedAt: row.sawStart === false || (row.status !== "running" && row.startedAt && row.startedAt === (row.endedAt || row.lastAt)) ? null : row.startedAt || null,
    endedAt: row.status === "running" ? null : row.endedAt || row.lastAt || null,
    durationMs: Number.isFinite(row.durationMs) ? row.durationMs : null,
    toolCount: Number.isFinite(row.toolCount) && row.toolCount > 0 ? row.toolCount : null,
    tokens: Number.isFinite(row.tokens) ? row.tokens : null,
    now: row.lastAction || null,
    lastOutput: row.lastOutput || "",
    lastActionRunning: Boolean(row.lastActionRunning),
    brief: row.brief || "",
    agentId: row.agentId || null,
    childId: row.childId || null,
    readable: Boolean(row.readable),
    depth: row.parentAgent ? 1 : 0,
    images: Number(row.images) || 0,
    path: row.path || null,
    // A helper chat (neyvia.helper.start, or a CLI linked by lineage) reads its own newest line while on screen.
    summarised: !(row.source === "helper" || row.source === "linked"),
    helperId: row.helperId || null,
    where: row.where || null,
    terminalId: row.terminalId || null,
    result: row.result || "",
    readError: row.readError || "",
    progress: row.progress || null,
    plan: row.plan || null,
    lastActiveAt: row.lastActiveAt || null,
    lastActionAt: row.lastActionAt || null,
    blocker: row.blocker || "",
  };
}

/** Rows in a stable order: as they started, nested agents right under the one that started them. */
export function rosterRows(view) {
  const rows = view?.agents || [];
  const top = rows.filter(row => !row.parentAgent);
  const result = [];
  const seen = new Set();
  const visit = row => {
    if (seen.has(row.id)) return;
    seen.add(row.id);
    result.push(row);
    for (const child of rows.filter(other => other.parentAgent === row.id)) visit(child);
  };
  for (const row of top) visit(row);
  for (const row of rows) visit(row);
  return result;
}

/** "23 agents · 3 working · 17 done · 3 stopped" as parts, plain words. */
export function rosterWords(view) {
  const counts = view?.counts || {};
  const total = counts.total || 0;
  if (!total) return [];
  const parts = [{ text: `${total} observed ${total === 1 ? "agent" : "agents"}`, tone: "" }];
  if (counts.running) parts.push({ text: `${counts.running} working`, tone: "live" });
  if (counts.done) parts.push({ text: `${counts.done} done`, tone: "" });
  if (counts.interrupted) parts.push({ text: `${counts.interrupted} stopped`, tone: "muted" });
  if (counts.error) parts.push({ text: `${counts.error} failed`, tone: "red" });
  if (counts.unknown) parts.push({ text: `${counts.unknown} unknown`, tone: "muted" });
  if (counts.idle) parts.push({ text: `${counts.idle} idle`, tone: "muted" });
  if (counts.blocked) parts.push({ text: `${counts.blocked} blocked`, tone: "red" });
  return parts;
}

// ---- the run board: one roomy card per agent, in lanes by state, in Paul's own order.

export const LANES = [
  { key: "running", title: "Working now", hint: "Working right now; cards update by themselves." },
  { key: "attention", title: "Needs a look", hint: "Stopped or failed before finishing." },
  { key: "unknown", title: "Unknown / idle", hint: "Last observation only; no completion observed." },
  { key: "done", title: "Finished", hint: "Done. Remove a card once you've read it." },
];
const LANE_OF = { running: "running", thinking: "running", unknown: "unknown", idle: "unknown", blocked: "attention", waiting: "attention", waiting_input: "attention", waiting_approval: "attention", error: "attention", interrupted: "attention", done: "done" };

/** A card can leave the board only once its agent stopped working (a working agent always shows). */
export const removable = row => LANE_OF[row?.status] !== "running";

/** The board's lanes: rows in Paul's saved order (new agents after, in start order), removed cards left out. */
export function boardLanes(rows, { order = [], hidden = [] } = {}) {
  const rank = new Map(order.map((id, index) => [id, index]));
  const gone = new Set(hidden);
  const placed = rows
    .map((row, index) => ({ row, index }))
    .filter(({ row }) => !(gone.has(row.id) && removable(row)))
    .sort((a, b) => (rank.get(a.row.id) ?? order.length + a.index) - (rank.get(b.row.id) ?? order.length + b.index))
    .map(({ row }) => row);
  return LANES.map(lane => ({ ...lane, rows: placed.filter(row => LANE_OF[row.status] === lane.key) }));
}

/** The saved order after moving `id` next to `target` (`after`: behind it); every row keeps a place. */
export function moveCard(rows, order, id, target, after = false) {
  const ids = boardLanes(rows, { order }).flatMap(lane => lane.rows.map(row => row.id));
  for (const row of rows) if (!ids.includes(row.id)) ids.push(row.id);
  const from = ids.indexOf(id);
  if (from < 0 || id === target) return ids;
  ids.splice(from, 1);
  const at = ids.indexOf(target);
  if (at < 0) return [...ids, id];
  ids.splice(after ? at + 1 : at, 0, id);
  return ids;
}

/** One step earlier (-1) or later (+1) among the cards of its own lane, for the keyboard. */
export function nudgeCard(rows, order, id, step) {
  const lane = boardLanes(rows, { order }).find(entry => entry.rows.some(row => row.id === id));
  if (!lane) return order;
  const index = lane.rows.findIndex(row => row.id === id);
  const target = lane.rows[index + step];
  return target ? moveCard(rows, order, id, target.id, step > 0) : moveCard(rows, order, id, id);
}

/** Markdown an agent wrote, as plain words for a card (code marks, links, emphasis and list marks dropped). */
export function plainWords(text) {
  return cardWords(text)
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s?)/gm, "")
    .replace(/^…/, "")
    .replace(/\s*\n\s*/g, "\n")
    .trim();
}

/** An agent's own first words, as "Set out to", only when they say what it means to do (not a first report). */
export function intentWords(text) {
  const words = plainWords(text).split(/\n/)[0] || "";
  return /^(?:I['’]ll|I will|I['’]m going to|I am going to|I['’]m (?:\w+ing)|First,? I|Next,? I|Starting)\b/i.test(words) ? words : "";
}

/** The first sentence of what an agent said (the headline) and the rest, as plain words. */
export function headline(text, limit = 180) {
  const words = plainWords(text).replace(/\n+/g, " ").trim();
  if (!words) return { head: "", rest: "" };
  const match = words.match(/^(.{12,}?[.!?:])(\s|$)/);
  let head = match ? match[1] : words;
  if (head.length > limit) head = `${head.slice(0, limit - 1).replace(/\s+\S*$/, "")}…`;
  return { head, rest: words.slice(match ? match[1].length : words.length).trim() };
}

const base = path => String(path || "").replace(/["']/g, "").split(/[\\/]/).filter(Boolean).pop() || "";
const ACTIONS = [
  [/^Edited\s+(.+)/i, m => `Edited ${base(m[1])}`],
  [/^(?:Created|Wrote)\s+(.+)/i, m => `Wrote ${base(m[1])}`],
  [/^(?:Get-Content|gc|cat|type|head|tail|less|more)\b(.*)/i, m => {
    const file = m[1].split(/\s+/).filter(part => part && !part.startsWith("-") && !/^\d+$/.test(part) && part !== "|")[0];
    return file ? `Reading ${base(file)}` : "Reading a file";
  }],
  [/^(?:rg|grep|findstr|Select-String|sls)\b(.*)/i, m => {
    const pattern = m[1].match(/["']([^"']{2,60})["']/)?.[1] || m[1].split(/\s+/).find(part => part && !part.startsWith("-"));
    return pattern ? `Searching for “${pattern.slice(0, 48)}”` : "Searching the files";
  }],
  [/^(?:Get-ChildItem|gci|ls|dir|tree)\b(.*)/i, m => { const folder = m[1].split(/\s+/).find(part => part && !part.startsWith("-")); return folder ? `Looking in ${base(folder)}` : "Looking through a folder"; }],
  [/^python\w*(?:\.exe)?\s+(?:-\w+\s+)*-m\s+([\w.]+)/i, m => `Running ${m[1].split(".").pop()}`],
  [/^python\w*(?:\.exe)?\s+(?:-\w+\s+)*(\S+\.py)\b/i, m => `Running ${base(m[1])}`],
  [/^(?:from\s+\w[\w.]*\s+import|import\s+\w|#!.*python|def\s+\w+\(|python\w*(?:\.exe)?\s+-)/i, () => "Running a Python script"],
  [/^git\s+(\w+)/i, m => ({ diff: "Comparing changes in git", status: "Checking git status", log: "Reading git history", show: "Reading a git change", commit: "Saving a git commit", add: "Staging files in git" }[m[1]] || `Running git ${m[1]}`)],
  [/^(?:npm|npx|pnpm|yarn|node)\s+(\S+)/i, m => `Running ${m[1]}`],
  [/^(?:Copy-Item|cp|copy|robocopy|Move-Item|mv|move)\b/i, () => "Copying files"],
  [/^(?:Remove-Item|rm|del|rmdir)\b/i, () => "Removing files"],
  [/^(?:New-Item|mkdir|md)\b/i, () => "Making a folder"],
  [/^(?:Start-Process|start)\b/i, () => "Starting a program"],
  [/^(?:Stop-Process|taskkill)\b/i, () => "Stopping a program"],
  [/^(?:Test-Path|Resolve-Path)\b/i, () => "Checking a path"],
  [/^(?:Get-FileHash|certutil|sha256sum)\b/i, () => "Checking file hashes"],
  [/^neyvia\.native\.call\b/i, () => "Using Neyvia's native tools"],
  [/^neyvia\.(\w+)\.(\w+)/i, m => `Neyvia ${m[1]}: ${m[2].replace(/_/g, " ")}`],
  [/^(?:web_search|Searched the web)\b(.*)/i, m => `Searching the web${m[1] ? ` for ${m[1].replace(/^\s*for\s+/i, "").slice(0, 48)}` : ""}`],
  [/^Viewed image\b/i, () => "Looking at an image"],
  [/^\$\w+\s*=/, () => "Running a PowerShell script"],
];

/** A step as plain words ("Reading rea_hashlink_build.py") from the command or tool title an agent ran. */
export function actionWords(action) {
  // Read through a shell wrapper ("pwsh.exe -Command '…'", "bash -lc …") to the command it runs.
  const line = String(action || "").replace(/\\\\/g, "\\").trim()
    .replace(/^"?[^"\s]*?(?:pwsh|powershell|bash|sh|zsh|cmd)(?:\.exe)?"?\s+(?:-NoProfile\s+|-NoLogo\s+|-ExecutionPolicy\s+\w+\s+)*(?:-Command|-lc|-c|\/c)\s+/i, "")
    .replace(/^["'&\s]+|["';\s]+$/g, "");
  if (!line) return "";
  for (const [pattern, words] of ACTIONS) {
    const match = line.match(pattern);
    if (match) return words(match).replace(/[;,]+$/, "");
  }
  return line.length > 72 ? `${line.slice(0, 71)}…` : line;
}

const ENDED = { Running: "Ran", Reading: "Read", Searching: "Searched", Looking: "Looked", Comparing: "Compared", Checking: "Checked", Saving: "Saved", Staging: "Staged", Copying: "Copied", Removing: "Removed", Making: "Made", Starting: "Started", Stopping: "Stopped", Using: "Used" };
/** The same step once it is over: "Running check.py" reads "Ran check.py". */
export const endedWords = words => String(words || "").replace(/^([A-Z][a-z]+ing)\b/, word => ENDED[word] || word);

// ---- progress points: what an agent really did, never an estimate. Its own plan's steps when it keeps one
// (connected_run_view.progress_points), else each report it made at the time it made it; a working agent's current
// step is the live tip.

const at = stamp => { const value = Date.parse(stamp || ""); return Number.isFinite(value) ? value : null; };

/** {kind, points:[{text, at, state}], tip} for an agent row; `state` is done, current or next. */
export function progressOf(row) {
  const progress = row?.progress?.kind ? row.progress : row?.plan?.items ? { kind: "plan", points: row.plan.items } : { kind: "reports", points: [] };
  const live = row?.status === "running" && row?.lastActionRunning === true;
  if (progress.kind === "plan") {
    const points = (progress.points || []).map(point => ({
      text: point.status === "in_progress" && point.active ? point.active : point.text, at: null,
      state: point.status === "completed" ? "done" : point.status === "in_progress" ? "current" : "next",
    }));
    return { kind: "plan", points, tip: null, done: points.filter(point => point.state === "done").length };
  }
  const points = (progress.points || []).map(point => ({ text: point.text, at: at(point.at), state: "done" }));
  const step = actionWords(row?.lastAction);
  const actionAt = at(row?.lastActionAt);
  if (!live && step && actionAt && !points.some(point => point.at === actionAt && point.text === step)) points.push({ text: step, at: actionAt, state: "observed" });
  const tip = live && actionAt ? { text: step || "Running action", at: actionAt, state: "current" } : null;
  return { kind: "reports", points, tip, done: (progress.points || []).length };
}

/** The shared time axis of the progress map: from the earliest real moment on record to now. */
export function mapRange(rows, now = Date.now()) {
  let start = Infinity;
  for (const row of rows) {
    for (const point of progressOf(row).points) if (point.at) start = Math.min(start, point.at);
    if (row.sawStart !== false) { const begun = at(row.startedAt); if (begun) start = Math.min(start, begun); }
  }
  if (!Number.isFinite(start) || start >= now) start = now - 3600_000;
  return { start, end: now, span: Math.max(60_000, now - start) };
}

/** Where a moment sits on the map, 0..1. */
export const mapPlace = (moment, range) => Math.min(1, Math.max(0, (moment - range.start) / range.span));

/** "18:40" for a map tick, in local time. */
export function clockTime(moment) {
  const date = new Date(moment);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

/** The images an agent made or looked at (`null`: the chat's own), newest first. */
export function agentImages(view, id) {
  return (view?.assets || []).filter(asset => asset.kind === "image" && (asset.agent || null) === id);
}

/** The gallery's "from" choices: every agent with images, with counts, the chat's own last. */
export function imageSources(view) {
  const counts = new Map();
  for (const asset of view?.assets || []) if (asset.kind === "image") counts.set(asset.agent || null, (counts.get(asset.agent || null) || 0) + 1);
  const rows = rosterRows(view).filter(row => counts.has(row.id)).map(row => ({ id: row.id, label: row.title, count: counts.get(row.id) }));
  return counts.has(null) ? [...rows, { id: null, label: "The chat itself", count: counts.get(null) }] : rows;
}

/** Images to show after one block of the chat: the ones its items named (the chat's own, not a sub-agent's). */
export function assetsByItem(view) {
  const map = new Map();
  for (const asset of view?.assets || []) {
    if (asset.agent || asset.kind !== "image" || !asset.itemId || asset.made !== true) continue;
    const list = map.get(asset.itemId) || [];
    list.push(asset);
    map.set(asset.itemId, list);
  }
  return map;
}

/** The attachment shape NxMedia shows (served from the chat's media route), from a run-view asset. */
export function assetAttachment(asset, { thumb = false } = {}) {
  const ref = thumb && asset.thumbRef ? asset.thumbRef : asset.mediaRef;
  return { id: ref, mediaRef: ref, kind: "image", label: asset.name || "Image", version: asset.mediaRef };
}

/** The last part of a folder path ("C:/a/b/frames" -> "frames"); a plain name stays as it is. */
export function folderName(folder) {
  return String(folder || "").split(/[\\/]/).filter(Boolean).pop() || "";
}

/** The sub-agent an asset came from, as words ("from Art tonight"), or "" for the chat's own. */
export function assetSource(asset, view) {
  const row = (view?.agents || []).find(agent => agent.id === asset?.agent);
  const who = row?.title || (asset?.agent ? "a sub-agent" : "the chat");
  // The folder's own name, never its whole path: a caption is read on screen, and a path carries the PC's user name
  // (11 Dec: the 3D viewer printed "Found in C:\\Users\\<name>\\…\\frames" under every frame).
  if (asset?.provenance === "discovered") return `Found in ${folderName(asset.folder) || "a mentioned folder"}`;
  if (asset?.made && ["written", "generated"].includes(asset.provenance)) return `${asset.provenance === "generated" ? "Generated" : "Written"} by ${who}`;
  return `${asset?.provenance === "read" ? "Read" : "Mentioned"} by ${who}`;
}

// ---- LAYA: the screen and vision layer. Mirrors connected_run_view.laya_steps so a step lights up the moment
// it streams in, before the next run-view read.
const LAYA_NAME = /(^|[._/-])(laya|computer[_-]?use|screen[._-]?(?:look|read|see|glance)|vision[._-]?look)([._/-]|$)/i;
// Looking LAYA up is not using it: a tool search or catalog read that mentions LAYA stays an ordinary step.
const LAYA_LOOKUP = /(^|[._/-])(search|find|list|describe|catalog|help|schema|docs?)([._/-]|$)/i;

/** How a tool step used LAYA ("tool", "neyvia", "program"), or null. */
export function layaUse(data = {}) {
  const name = String(data.name || "");
  let args = data.input ?? data.args;
  if (typeof args === "string") { try { args = JSON.parse(args); } catch { args = {}; } }
  const called = typeof args?.tool === "string" ? args.tool : "";
  if ((/^(neyvia[._]|mcp__neyvia)/.test(name) || data.category === "mcp") && /^(?:neyvia\.)?(?:laya(?:3d)?|computer|screen)(?:\.[a-z]\w*)+$/i.test(called) && !LAYA_LOOKUP.test(called)) return "neyvia";
  if (data.category !== "command" && LAYA_NAME.test(name) && !LAYA_LOOKUP.test(name)) return "tool";
  return null;
}

export const OBSERVATION_MS = 15000;
/** Something in this reading still goes on. Only such a chat is read again (nxRunViewApi), so only such a reading grows old:
 *  what a finished chat did stays true until it works again, and that is read at once. */
export const stillMoving = view => Boolean(view?.working) || (view?.agents || []).some(row => ["running", "blocked", "waiting"].includes(row.status));
export function observationState(state, now = Date.now()) {
  const lastSuccessAt = state.lastSuccessAt || epochMs(state.view?.readAt) || null;
  const stale = Boolean(state.view) && (state.status === "error" || !lastSuccessAt || (stillMoving(state.view) && now - lastSuccessAt > OBSERVATION_MS));
  return { lastSuccessAt, stale };
}

/** Cached observations stay readable, but never keep present-tense activity alive. */
export function observedView(view, stale) {
  if (!view || !stale) return view;
  return { ...view, stale: true, working: false,
    agents: (view.agents || []).map(row => ({ ...row, lastActionRunning: false, status: row.status === "running" ? "unknown" : row.status })),
    counts: { ...view.counts, running: 0, unknown: (view.counts?.unknown || 0) + (view.counts?.running || 0) },
    laya: { ...view.laya, active: false } };
}

export function layaState(view, items = [], now = Date.now()) {
  const fromView = view?.laya || { steps: [], count: 0 };
  const merged = new Map((fromView.steps || []).map(step => [`${step.agent || ""}:${step.itemId}`, step]));
  for (const item of items) {
    if (item?.kind !== "tool" || !layaUse(item.data)) continue;
    const data = item.data;
    let args = data.input ?? data.args;
    if (typeof args === "string") { try { args = JSON.parse(args); } catch { args = {}; } }
    const called = args?.tool || data.name || "";
    merged.set(`:${item.id}`, { itemId: item.id, at: item.at, running: data.status === "running",
      visual: /(?:^|[._])(?:look|glance|watch|screenshot|see|read_screen)(?:$|[._])/i.test(called),
      outcome: data.status === "ok" ? "succeeded" : ["error", "failed", "refused"].includes(data.status) ? "failed" : "attempted" });
  }
  const steps = [...merged.values()];
  const fresh = !view?.stale && epochMs(view?.readAt) != null && now - epochMs(view.readAt) <= OBSERVATION_MS;
  const running = fresh && steps.some(step => step.running);
  const active = fresh && steps.some(step => step.running && step.visual);
  const lastAt = Math.max(epochMs(fromView.lastAt) || 0, ...steps.map(step => epochMs(step.at) || 0));
  return { count: Math.max(fromView.count || 0, steps.length), active, running, lastAt: lastAt || null, steps,
    succeeded: fromView.succeeded ?? steps.filter(step => step.outcome === "succeeded").length,
    failed: fromView.failed ?? steps.filter(step => step.outcome === "failed").length };
}

// ---- live preview: follow the newest viewable output unless Paul pinned one.

/** The preview to show: the pinned one while it still exists, else the newest. */
export function previewShown(view, pinned) {
  const list = view?.previews || [];
  if (pinned) {
    const kept = list.find(row => row.target === pinned);
    if (kept) return { row: kept, following: false };
  }
  return { row: list[0] || null, following: true };
}

/** How long a written frame or page still counts as live output. */
export const FRESH_MS = 5 * 60 * 1000;
const epochMs = stamp => (typeof stamp === "number" ? stamp * (stamp < 1e12 ? 1000 : 1) : at(stamp));

/** What the live preview may show, live things only: local servers that answer, the command running right now
 * (its output streams into the chat's items), frames and pages written in the last few minutes, and each working
 * agent's current step. An image from an hour ago is not live output, so it is left out. `pick` is what to show
 * first; when nothing runs, the latest command's output stays, marked as finished. */
export function liveNow(view, items = [], now = Date.now(), freshMs = FRESH_MS) {
  const commands = (items || []).filter(item => item?.kind === "tool" && item.data?.category === "command" && !item.data?.agentActivity);
  const running = commands.filter(item => item.data.status === "running");
  const item = running.at(-1) || commands.at(-1) || null;
  // A step that ended keeps its result however old the reading is; only one that was running can have moved on since.
  const goingOn = item?.data.status === "running", words = actionWords(commandText(item?.data.command || item?.data.input || "").split(/\r?\n/)[0]);
  const terminal = item ? {
    id: item.id, live: !view?.stale && goingOn, status: view?.stale && goingOn ? "unknown" : item.data.status, words: (goingOn ? words : endedWords(words)) || item.data.title || "A command",
    command: String(item.data.command || item.data.input || ""), output: String(item.data.output || ""), at: at(item.at),
    exitCode: item.data.exitCode ?? null, failed: item.data.status === "error", durationMs: item.data.durationMs ?? null, others: Math.max(0, running.length - 1),
  } : null;
  const previews = view?.previews || [];
  const addresses = previews.filter(row => row.kind === "url");
  const servers = addresses.filter(row => row.confirmed === true && !view?.stale);
  const fresh = view?.stale ? [] : previews.filter(row => (row.kind === "image" || row.kind === "page") && now - (epochMs(row.modified) ?? 0) <= freshMs);
  const crew = rosterRows(view).filter(row => row.status === "running" && row.lastActionRunning && !view?.stale)
    .map(row => ({ id: row.id, name: row.nickname || row.title, title: row.title, step: actionWords(row.lastAction) || "Working", at: at(row.lastActiveAt) }));
  const pick = servers.length ? "server" : terminal?.live ? "terminal" : fresh.length ? "fresh" : terminal ? "terminal" : null;
  return { terminal, servers, addresses, fresh, crew, pick, working: Boolean(view?.working) || Boolean(terminal?.live) || crew.length > 0 };
}

/** "12s ago", "4 min ago": how fresh a preview is. */
export function ago(stamp, now = Date.now()) {
  const at = typeof stamp === "number" ? stamp * (stamp < 1e12 ? 1000 : 1) : Date.parse(stamp || "");
  if (!Number.isFinite(at)) return "";
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  return `${days} days ago`;
}
