// Workflows (plan 33 T8): a reusable one-click pipeline drafted in plain words, run with a check per step,
// retried, resumed, kept in the library, scheduled or handed to Night Shift. This module turns the durable run
// (src/grant_agent/neyvia_workflows.py, neyvia.workflow-run.v1) into what the chat shows. Nothing here is inferred
// from prose: statuses, checks, attempts and tokens come from the saved run.

const STATUS = {
  queued: { label: "Starting", tone: "live" },
  running: { label: "Running", tone: "live" },
  waiting_capacity: { label: "Waiting for capacity", tone: "gold" },
  completed: { label: "Finished", tone: "green" },
  failed: { label: "Stopped · a step failed", tone: "red" },
  stopped: { label: "Stopped", tone: "idle" },
};
export const statusOf = status => STATUS[status] || { label: status || "Unknown", tone: "idle" };
export const isLive = run => ["queued", "running", "waiting_capacity"].includes(run?.status);
export const canResume = run => run?.status === "failed" || run?.status === "stopped";

const STEP = {
  pending: { label: "Not started", mark: "pending" },
  running: { label: "Working", mark: "current" },
  retrying: { label: "Retrying", mark: "current" },
  completed: { label: "Done", mark: "done" },
  failed: { label: "Failed", mark: "bad" },
  skipped: { label: "Skipped", mark: "skipped" },
};
export const stepStatus = status => STEP[status] || { label: status || "Unknown", mark: "pending" };

export const KIND_LABEL = { tool: "Tool", procedure: "Manual procedure", agent: "Agent turn", check: "Check" };

/** The plain words for a step's check: what it reads and what it wants. */
export function checkLine(check) {
  if (!check) return "";
  const path = check.path ? check.path : "the result";
  const value = check.value === undefined ? "" : typeof check.value === "string" ? `"${check.value}"` : JSON.stringify(check.value);
  switch (check.op) {
    case "exists": return `${path} is present`;
    case "truthy": return `${path} is true`;
    case "eq": return `${path} = ${value}`;
    case "contains": return `${path} contains ${value}`;
    case "gte": return `${path} ≥ ${value}`;
    case "file": return `${path} names a file that exists`;
    default: return `${check.op} ${path}`;
  }
}

/** What a step shows on its line: the tool, procedure or app it runs. */
export function stepWhat(step, definition) {
  const source = definition || step;
  if (source.kind === "tool") return source.tool || step.tool || "tool";
  if (source.kind === "procedure") return `${source.manual || ""}/${source.procedure || ""}`;
  if (source.kind === "agent") return `${source.app || "agent"}${source.model ? ` · ${source.model}` : ""}`;
  return source.path || "check";
}

export function durationText(ms) {
  const n = Number(ms) || 0;
  if (n < 1000) return `${Math.round(n)} ms`;
  if (n < 60000) return `${(n / 1000).toFixed(n < 10000 ? 1 : 0)} s`;
  const minutes = Math.floor(n / 60000);
  const seconds = Math.round((n % 60000) / 1000);
  return minutes < 60 ? `${minutes} min${seconds ? ` ${seconds} s` : ""}` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

// The composer's permission mode, in every harness's words, as one of a routine's three access levels (the same table as
// neyvia_workflows.HARNESS_ACCESS); "" when unknown, so the PC falls back to what the chat last ran with.
const MODE_ACCESS = { "read-only": "read-only", plan: "read-only", ask: "read-only", manual: "read-only", default: "read-only", dontAsk: "read-only",
  workspace: "workspace", "workspace-write": "workspace", auto: "workspace", acceptEdits: "workspace",
  "full-access": "full-access", full: "full-access", bypassPermissions: "full-access", "danger-full-access": "full-access" };
export const accessOf = mode => MODE_ACCESS[String(mode || "")] || "";
const ACCESS_WORDS = { "read-only": "Read-only access", workspace: "Workspace access", "full-access": "Full access" };

/** The PC's refusal of a routine this chat may not run (neyvia_workflows.refusal), as one title and one thing to do; null for any
 *  other error. The PC's own text lists every step by its tool's name, so it stays under Details. */
export function accessRefusal(error) {
  const text = String(error || ""), may = /^This routine has (Read-only|Workspace) access/.exec(text)?.[1];
  if (!may) return null;
  const more = /needs Full access/.test(text) ? "Give it full access" : "Let it change files";
  const later = /A scheduled run keeps/.test(text) ? "schedule the routine again" : /hand-off keeps/.test(text) ? "hand the routine over again" : "";
  return { title: `This chat can only ${may === "Read-only" ? "read" : "change files in its folder"}`, sentence: `${more}, then ${later || "run the routine again"}.` };
}

/** "Runs with Workspace access: the access this chat runs with" from the run's authority (decided by the PC). */
export function authorityLine(authority) {
  const words = ACCESS_WORDS[authority?.access];
  if (!words) return "";
  return authority.reason ? `Runs with ${words}: ${authority.reason}` : `Runs with ${words}`;
}

/** The observer's verdict on a step's effect (it re-reads the real state after the step), or null when none was taken. */
export function effectOf(state) {
  const seen = state?.effect && typeof state.effect === "object" ? state.effect : state?.observer && typeof state.observer === "object" ? state.observer : null;
  if (!seen || typeof seen.passed !== "boolean") return null;
  const what = String(seen.expectation || "").trim();
  const reason = String(seen.reason || "").trim();
  return { passed: seen.passed, text: `${seen.passed ? "Effect seen" : "Effect not seen"}${what ? `: ${what}` : ""}${!seen.passed && reason ? ` (${reason})` : ""}` };
}

/** The shape the panel renders: counts, the current step, every step with its definition beside it. */
export function shapeRun(run) {
  if (!run?.runId) return null;
  const definitions = run.workflow?.steps || [];
  const steps = (run.steps || []).map((state, index) => {
    const definition = definitions[index] || {};
    const waiting = state.waiting && typeof state.waiting === "object" ? state.waiting : null;
    return {
      index, id: state.id, title: state.title || definition.title || state.id, kind: state.kind || definition.kind,
      what: stepWhat(state, definition), why: definition.why || "", status: state.status, state: stepStatus(state.status),
      check: state.check, checkText: checkLine(definition.check || state.check), elapsedMs: state.elapsedMs || 0, tokens: state.tokens || 0,
      attempts: state.attempts || [], capacityWaits: (state.attempts || []).filter(row => row.kind === "capacity").length,
      failures: (state.attempts || []).filter(row => row.kind === "failure").length, error: state.error || "",
      waiting, receiptPath: state.receiptPath || "", result: state.result, save: state.save, optional: Boolean(definition.optional),
      effect: effectOf(state), refused: (state.attempts || []).some(row => row.kind === "refused"),
    };
  });
  const total = steps.length;
  const done = steps.filter(step => step.status === "completed").length;
  const current = run.current != null ? steps[run.current] : steps.find(step => ["running", "retrying"].includes(step.status)) || null;
  const totals = run.totals || {};
  return {
    runId: run.runId, workflowId: run.workflowId, title: run.workflowTitle || run.workflow?.title || run.workflowId, version: run.workflowVersion,
    status: run.status, state: statusOf(run.status), live: isLive(run), resumable: canResume(run), sessionId: run.sessionId,
    startedAt: run.startedAt, endedAt: run.endedAt, error: run.error || "", stopRequested: Boolean(run.stopRequested),
    steps, total, done, current, outputs: run.outputs || {}, inputs: run.inputs || {}, workflow: run.workflow || null,
    tokens: totals.tokens || 0, elapsedMs: totals.elapsedMs || 0, capacityWaits: totals.capacityWaits || 0, attempts: totals.attempts || 0,
    folder: run.folder || "", resumeFrom: run.resumeFrom, resumes: run.resumes || 0,
    authority: run.authority || null, refused: steps.some(step => step.refused),
    trial: Boolean(run.workflow?.evolving) || /^evolve-/.test(String(run.requestId || "")), // Improve's measured candidate run, not a version
  };
}

/** Seconds left of a capacity wait, from the saved "until" and the clock; null when not waiting. */
export function waitSecondsLeft(waiting, now = Date.now()) {
  if (!waiting || !Number.isFinite(waiting.until)) return null;
  return Math.max(0, Math.round(waiting.until - now / 1000));
}

/** Inputs a person must fill before a workflow can run: those without a default. */
export function missingInputs(workflow, values = {}) {
  const fields = workflow?.inputs || {};
  return Object.entries(fields).filter(([name, field]) => field.default === undefined && field.required !== false && (values[name] === undefined || values[name] === ""))
    .map(([name, field]) => ({ name, description: field.description || "", type: field.type || "string" }));
}

/** Parse one typed input from a text field. */
export function parseInput(field, text) {
  const type = field?.type || "string";
  if (type === "string") return text;
  if (text === "") return undefined;
  if (type === "boolean") return /^(true|yes|on|1)$/i.test(text);
  if (type === "integer") { const value = Number.parseInt(text, 10); return Number.isFinite(value) ? value : undefined; }
  if (type === "number") { const value = Number(text); return Number.isFinite(value) ? value : undefined; }
  try { return JSON.parse(text); } catch { return text.split(",").map(item => item.trim()).filter(Boolean); }
}

/** "Thu 16 Oct, 09:00" for a scheduled run (due: epoch seconds, else when: ISO); "" when unknown. */
export function whenText(row) {
  const ms = Number.isFinite(Number(row?.due)) && row?.due != null ? Number(row.due) * 1000 : Date.parse(row?.when || "");
  if (!Number.isFinite(ms)) return "";
  return new Date(ms).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

const LAST_RUN = { completed: "finished", failed: "a step failed", stopped: "stopped", running: "still running", queued: "starting",
  waiting_capacity: "waiting for capacity" };

/** One plain line for a routine in Saved routines: where it came from, its size, and how it went last time. */
export function libraryLine(row) {
  const steps = Number(row?.steps) || 0;
  const runs = Number(row?.runs) || 0;
  const last = row?.lastRun?.status ? LAST_RUN[row.lastRun.status] || statusOf(row.lastRun.status).label.toLowerCase() : "";
  return [
    row?.source === "starter" ? "Starter you can copy" : "Saved by you",
    `${steps} ${steps === 1 ? "step" : "steps"}`,
    Number(row?.version) > 1 ? `version ${row.version}` : null,
    runs ? `ran ${runs} ${runs === 1 ? "time" : "times"}${last ? `, last run: ${last}` : ""}` : "never run",
  ].filter(Boolean).join(" · ");
}

export function newRequestId(prefix = "wf") {
  const random = globalThis.crypto?.randomUUID ? globalThis.crypto.randomUUID().replace(/-/g, "").slice(0, 12) : Math.random().toString(16).slice(2, 14);
  return `${prefix}-${Date.now().toString(36)}-${random}`;
}
