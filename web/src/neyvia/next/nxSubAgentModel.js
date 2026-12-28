import { prettyModel } from "./nxModelLabel.js";
// Sub-agents a chat started, read from the parent's own transcript items (orchestration lives in the chat).
// Claude Code Agent/Task calls carry `data.agent` (the backend's live summary of the sidechain); Codex collab
// spawns carry `agentThreadIds`; native Neyvia children carry canonical chat ids and an agent summary.

const HOUSEKEEPING = /(^|[._-])(sub_agent|wait|wait_agent|send_input|send_message|interrupt_agent|close_agent|resume_agent|list_agents|followup_task)$/i;
const SPAWN = /(^|[._-])(agent|task|spawn|spawn_?agent|delegate|delegate_task|subagent|work_start)$/i;

/** A call that started a sub-agent (not a wait, a message to one, or a question tool). */
export function isSubAgentSpawn(item) {
  // A neyvia.helper.start call (or a codex exec the agent ran itself) is tagged as a hand-off by the backend.
  if (item?.kind === "tool" && item.data?.agent?.helper) return true;
  if (item?.kind !== "tool" || item.data?.category !== "agent") return false;
  const data = item.data;
  if (data.agent && typeof data.agent === "object") return true;
  const name = String(data.name || "");
  return !HOUSEKEEPING.test(name) && SPAWN.test(name);
}

function parsed(value) {
  if (value && typeof value === "object") return value;
  try { const result = JSON.parse(String(value || "")); return result && typeof result === "object" ? result : {}; } catch { return {}; }
}

const APP_LABEL = { "claude-code": "Claude Code", codex: "Codex", neyvia: "Neyvia", opencode: "OpenCode" };
const ACTIVITY = { started: "running", completed: "ok", failed: "error", errored: "error", interrupted: "ended" };

/** The parent chat id with another thread of the same app and device (Codex collab threads are chats). */
function sibling(parentId, thread) {
  if (String(thread || "").startsWith("external:")) return thread;
  const parts = String(parentId || "").split(":");
  return parts.length >= 4 && parts[0] === "external" && thread ? `external:${parts[1]}:${parts[2]}:${thread}` : null;
}

/** A codex exec the agent ran from its own shell: it ends with that shell step, and what it printed is its result. */
export function selfStartedFacts(data) {
  const status = data.status === "running" ? "running" : data.status === "error" ? "error" : data.status === "ok" ? "ok" : null;
  return status ? { status, result: status === "running" ? "" : String(data.output || "").trim().slice(-4000) } : {};
}

/** One card's facts. `items` is the whole parent thread (Codex reports a child's end in later activity rows). */
export function subAgentRow(item, { parentId, parentApp, items = [], sessions = {} } = {}) {
  const data = item.data || {};
  const agent = data.agent && typeof data.agent === "object" ? data.agent : {};
  const input = parsed(data.input);
  const thread = (data.agentThreadIds || [])[0] || null;
  const childId = agent.childId || agent.sessionId || (parentApp === "codex" || String(thread || "").startsWith("external:") ? sibling(parentId, thread) : null);
  let status = agent.status || null;
  if (!status && thread) {
    const later = items.filter(other => other.kind === "tool" && other.data?.agentActivity && (other.data.agentThreadIds || []).includes(thread)).at(-1);
    status = later ? ACTIVITY[later.data.agentActivity] || null : null;
    const child = childId ? sessions[childId] : null;
    if (child?.status === "working") status = "running";
    else if (child?.status === "waiting_approval" || child?.status === "waiting_input") status = "blocked";
    else if (!status && child?.status === "failed") status = "error";
    else if (!status && child?.status === "idle") status = "idle";
  }
  if (!status && agent.selfStarted) status = selfStartedFacts(data).status || null;
  if (!status) status = data.status === "running" ? "running" : data.status === "error" ? "error" : thread ? "started" : data.status === "ok" ? "ok" : "unknown";
  const output = String(data.output || "");
  const tokens = [agent.inputTokens, agent.outputTokens].filter(Number.isFinite);
  return {
    id: item.id,
    title: String(agent.description || input.description || String(data.title || "").replace(/^Sub-agent:\s*/i, "") || "Sub-agent").trim(),
    type: agent.subagentType || input.subagent_type || null,
    model: agent.model || data.model || input.model || null,
    effort: input.effort || null,
    background: input.run_in_background === true,
    harness: agent.where === "cli" ? "Codex CLI" : APP_LABEL[agent.app || parentApp] || agent.app || parentApp || "Agent",
    status,
    helperId: agent.helperId || null,
    result: agent.selfStarted ? selfStartedFacts(data).result || "" : "",
    where: agent.helper ? agent.where || "neyvia" : null,
    startedAt: agent.startedAt || item.at || null,
    endedAt: agent.endedAt || null,
    durationMs: Number.isFinite(agent.durationMs) ? agent.durationMs : null,
    toolCount: Number.isFinite(agent.toolCount) ? agent.toolCount : null,
    tokens: tokens.length ? tokens.reduce((sum, value) => sum + value, 0) : null,
    now: agent.lastTool || null,
    brief: String(input.prompt || input.brief || input.arguments?.brief || (parentApp === "codex" && !agent.helper ? data.input : "") || "").trim(),
    agentId: output.match(/agentId:\s*([A-Za-z0-9_-]{4,80})/)?.[1] || null,
    childId,
    // Its own items can be read here: a Claude Code sidechain, or a chat of its own.
    readable: parentApp === "claude-code" || Boolean(childId),
  };
}

export const STATUS = {
  running: { tone: "live", word: "Working" },
  started: { tone: "live", word: "Started" },
  ok: { tone: "green", word: "Done" },
  error: { tone: "red", word: "Failed" },
  ended: { tone: "muted", word: "Ended with the turn" },
  interrupted: { tone: "muted", word: "Stopped" },
  waiting: { tone: "idle", word: "Waiting" },
  idle: { tone: "muted", word: "Idle" },
  blocked: { tone: "red", word: "Blocked" },
  unknown: { tone: "idle", word: "Status unknown" },
};
export const statusOf = status => STATUS[status] || STATUS.unknown;
export const isLive = row => row.status === "running" || row.status === "started";

/** "4m 12s": elapsed while it works, its duration once done. */
export function clock(row, now = Date.now()) {
  const start = Date.parse(row.startedAt || "");
  const end = row.durationMs != null && Number.isFinite(start) ? start + row.durationMs : Date.parse(row.endedAt || "");
  const ms = row.durationMs ?? (Number.isFinite(start) ? (isLive(row) ? now : Number.isFinite(end) ? end : NaN) - start : NaN);
  if (!Number.isFinite(ms) || ms < 0) return "";
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m ${String(seconds % 60).padStart(2, "0")}s` : `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

/** The newest line of what it is doing, from its own items: a reply line, a thought, or a step. */
export function lastLine(items = []) {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    const data = item?.data || {};
    if (item.kind === "assistant" && String(data.text || "").trim()) return { kind: "text", text: firstLine(data.text, true) };
    if (item.kind === "reasoning" && String(data.summary || "").trim()) return { kind: "thought", text: firstLine(data.summary) };
    if (item.kind === "tool" && (data.title || data.command)) return { kind: "step", text: stepWords(data), running: data.status === "running" };
  }
  return null;
}

/** A worker's step in words: a tool search showed "select:mcp__plugin_neyvia_neyvia__tools_call" as its live line. */
function stepWords(data) {
  const name = String(data.name || "");
  if (name === "ToolSearch") return "Looking up its tools";
  const neyvia = name.match(/^mcp__(?:plugin_)?neyvia(?:_neyvia)?__([a-z0-9_]+)$/i);
  if (neyvia) return "Neyvia: " + ({ agents_work_board: "plan board", cl: "Neyvia steps" }[neyvia[1]] || neyvia[1].replace(/_/g, " "));
  return firstLine(data.command || data.title);
}

function firstLine(text, last = false) {
  const lines = String(text || "").split(/\n+/).map(line => line.replace(/^[#>*\-\s]+|\*+$/g, "").trim()).filter(Boolean);
  return (last ? lines.at(-1) : lines[0]) || "";
}

/** Plain words for a delivery the backend reported. */
export function deliveryWords(delivery, lead) {
  return {
    steered: "Sent into its run.",
    "new turn": "Sent. It starts a new turn with it.",
    relayed: `Sent to ${lead} mid-turn, to pass on to this agent.`,
    queued: `Queued for ${lead}: it passes it on when it next checks in.`,
  }[delivery] || "Sent.";
}

// ---- orchestration proposals: an agent's `mission.create` call (any harness) is the plan Paul confirms in place.

const MISSION_CREATE = /(^|[._])mission[._]create$/i;
const WORK_PLAN = /(^|[._])agents[._]work_plan$/i;

/** The requestId of a Claude Code or Codex chat's plan call (agents.work_plan, or main-chat-work.plan through CL). */
export function workPlanRequest(item) {
  if (item?.kind !== "tool") return null;
  const data = item.data || {};
  // A CL batch can save the plan and still end "error" on a later line (seen 2 Nov: a closing done() refused).
  if (data.status === "error" && !/R (agents\.work_plan|main-chat-work\.plan) ok/.test(String(data.output || ""))) return null;
  const name = String(data.name || data.tool || "").replace(/^mcp__(plugin_neyvia_)?neyvia__/, "");
  const raw = data.input ?? data.args ?? {};
  const input = typeof raw === "string" ? raw : JSON.stringify(raw);
  const direct = WORK_PLAN.test(name) || WORK_PLAN.test(name.split(/[/:]/).pop());
  const viaCl = /(^|[._])cl$/.test(name) && /main-chat-work\.plan\(/.test(input);
  if (!direct && !viaCl) return null;
  return input.match(/requestId\\?"?\s*[=:]\s*\\?"([^"\\]{1,240})\\?"/)?.[1] || null;
}

export function isMissionProposal(item) {
  if (workPlanRequest(item)) return true;
  if (item?.kind !== "tool" || item.data?.status === "error") return false;
  const data = item.data || {};
  if (data.name === "neyvia.orchestration.proposal" && data.workId) return true;
  return MISSION_CREATE.test(String(data.name || "").replace(/^mcp__neyvia__/, "")) || MISSION_CREATE.test(String(data.tool || "").split(/[/:]/).pop());
}

/** The stored mission's id: from the call's result, else the id it asked for. */
export function missionIdOf(item) {
  const data = item?.data || {};
  for (const raw of [data.output, data.result]) {
    const value = parsed(raw);
    const id = value.mission?.id || value.result?.mission?.id || value.structuredContent?.mission?.id;
    if (id) return String(id);
    const text = typeof raw === "string" ? raw : JSON.stringify(raw || "");
    const match = text.match(/"mission"\s*:\s*\{[^{}]*?"id"\s*:\s*"([^"]+)"/);
    if (match) return match[1];
  }
  return parsed(data.input).id || parsed(data.args).id || null;
}

const TASK_STATUS = { waiting: "waiting", running: "running", done: "ok", blocked: "blocked", needs_review: "blocked" };

/** A mission task as a sub-agent card row; `chat` is the session its run opened (agents overview). */
export function taskRow(task, chat = null) {
  return {
    id: task.id, title: task.title || task.id.split(":").pop(), type: null, model: task.model || null, effort: task.effort || null,
    harness: APP_LABEL[task.harness] || task.harness || task.owner || "Agent", status: TASK_STATUS[task.status] || "unknown",
    startedAt: task.startedAt || null, endedAt: null, durationMs: null, toolCount: null, tokens: null,
    now: task.status === "blocked" || task.status === "needs_review" ? task.reason || null : null,
    brief: task.prompt || "", agentId: null, childId: chat, readable: Boolean(chat), mission: true,
  };
}

/** "claude-opus-5-5" -> "Opus 5.5", "gpt-6.1-sol" -> "GPT-6.1-Sol", "opus" -> "Opus"; anything else as reported. */
export function modelLabel(id) {
  const raw = String(id || "").split("|").pop();
  if (prettyModel(raw) !== raw) return prettyModel(raw);
  const claude = raw.match(/^claude-([a-z]+)-(\d+)-(\d+)/i);
  if (claude) return `${claude[1][0].toUpperCase()}${claude[1].slice(1)} ${claude[2]}.${claude[3]}`;
  if (/^gpt-/i.test(raw)) return raw.split("-").map((part, index) => (index === 0 ? "GPT" : part.replace(/^[a-z]/, letter => letter.toUpperCase()))).join("-");
  return /^[a-z]+$/.test(raw) ? raw[0].toUpperCase() + raw.slice(1) : raw;
}
