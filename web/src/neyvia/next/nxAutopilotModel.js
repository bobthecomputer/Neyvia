import { checkedProofsEModel } from "./nxProofsEContracts.js";
// Autopilot (plan 15 T17): one intent becomes a checklist; each item runs a
// manual procedure or its compiled script with executable checks, and only real
// judgement points go to a model. This module turns the durable run
// (src/grant_agent/neyvia_autopilot.py) into what the chat shows: which items
// ran with no model at all, which needed one and why, and the model calls with
// their actual tokens. Nothing here is inferred from prose.

export const READ_TOOLS = ["workspace.read", "workspace.search", "runtime.environment", "neyvia.manual.compiled",
  "neyvia.manual.versions", "neyvia.manual.index", "neyvia.notes.list", "neyvia.notes.read",
  "neyvia.files.list", "neyvia.files.stat", "neyvia.files.read"];
export const SCOPES = [
  { value: "look", label: "Look only", tools: READ_TOOLS },
  { value: "edit", label: "Look and edit", tools: [...READ_TOOLS, "workspace.write"] },
];
const raw_scopeTools = scope => (SCOPES.find(entry => entry.value === scope) || SCOPES[0]).tools;
const raw_scopeOf = tools => (Array.isArray(tools) && tools.includes("workspace.write") ? "edit" : "look");

// Plain words for where a run stands (15 Oct: "Held · problem" told Paul nothing he could act on).
const STATUS = {
  planning: { label: "Making the checklist", tone: "live" },
  running: { label: "Working", tone: "live" },
  completed: { label: "Done", tone: "green" },
  needs_review: { label: "Needs review", tone: "gold" },
  blocked: { label: "Stuck", tone: "red" },
  waiting_approval: { label: "Waiting for you", tone: "gold" },
  stopped: { label: "Turned off", tone: "idle" },
};
export const statusOf = status => STATUS[status] || { label: status || "Unknown", tone: "idle" };
export const isLive = run => run?.status === "planning" || run?.status === "running";

const measured = value => Number.isInteger(value) && value >= 0;
const tokenTotal = tokens => {
  if (!tokens || typeof tokens !== "object") return null;
  if (measured(tokens.total)) return tokens.total;
  return measured(tokens.input) && measured(tokens.output) ? tokens.input + tokens.output : null;
};

export function agentTurnsOf(item) {
  const seen = new Set();
  return [...(item?.earlierTurns || []), ...(item?.agentTurns || [])].filter((turn, i) => {
    const key = turn.runId || `missing-${i}`;
    if (seen.has(key)) return false;
    seen.add(key); return true;
  });
}

export function usageOf(run) {
  const models = run?.models || [];
  const orchestration = { calls: models.length, tokens: models.reduce((sum, call) => sum + (tokenTotal(call.tokens) ?? 0), 0), unknownTokens: models.filter(call => tokenTotal(call.tokens) == null).length };
  const turns = (run?.items || []).flatMap(item => [...(item.earlierTurns || []), ...(item.agentTurns || [])]);
  const seen = new Set();
  const unique = turns.filter((turn, i) => { const key = turn.runId || `missing-${i}`; if (seen.has(key)) return false; seen.add(key); return true; });
  const execution = { calls: 0, tokens: 0, unknownCalls: 0, unknownTokens: 0, runs: unique.length };
  for (const turn of unique) {
    const usage = turn.executionUsage;
    const valid = turn.runId && usage?.runId === turn.runId && usage.coverage !== "thread_total_only";
    if (valid && measured(usage.tokens)) execution.tokens += usage.tokens; else execution.unknownTokens++;
    if (valid && measured(usage.calls)) execution.calls += usage.calls; else execution.unknownCalls++;
  }
  const knownTokens = orchestration.tokens + execution.tokens;
  const incomplete = Boolean(orchestration.unknownTokens || execution.unknownTokens || execution.unknownCalls);
  return { orchestration, execution, knownTokens, incomplete, totalTokens: orchestration.unknownTokens || execution.unknownTokens ? null : knownTokens };
}

const observedCompletion = item => item.route !== "agent" || (item.verification?.basis === "outcome-observation"
  && item.verification.passed === true && Boolean(item.verification.observedAt) && Boolean(item.verification.bindingSha256)
  && item.acceptance?.ask === item.ask && item.acceptance?.doneWhen === item.doneWhen
  && item.verification.ask === item.ask && item.verification.doneWhen === item.doneWhen);

/** What a model call was for, in plain words. */
export function callPurpose(reason = "") {
  const text = String(reason);
  if (/^intent checklist/i.test(text)) return { kind: "plan", text: "Made the checklist and chose how to do each item" };
  if (/^judgement:/i.test(text)) return { kind: "judge", text: `Made the choice "${text.replace(/^judgement:\s*/i, "")}"` };
  if (/^disagreement:/i.test(text)) return { kind: "second", text: `Second opinion at "${text.replace(/^disagreement:\s*/i, "")}"` };
  if (/^frontier/i.test(text)) return { kind: "frontier", text: "Explored a gap in the manual and proposed a fix" };
  if (/^agent check:/i.test(text)) return { kind: "agent", text: `Reviewed the worker report for "${text.replace(/^agent check:\s*/i, "")}"` };
  return { kind: "other", text: text || "Model call" };
}

/**
 * Each model call belongs to the run (the checklist) or to one item. Calls are
 * saved in the order they happened and items run in order, so the n-th item's
 * judgement rounds are the next judgement calls (plus any second opinion right
 * after each), and its frontier calls are the next frontier calls.
 */
function raw_attributeCalls(run) {
  const calls = (run?.models || []).map((call, index) => ({ ...call, index, purpose: callPurpose(call.reason), total: tokenTotal(call.tokens) }));
  const perItem = (run?.items || []).map(() => []);
  const runLevel = calls.filter(call => call.purpose.kind === "plan" || call.purpose.kind === "other");
  const judging = calls.filter(call => call.purpose.kind === "judge" || call.purpose.kind === "second");
  const exploring = calls.filter(call => call.purpose.kind === "frontier");
  const checking = calls.filter(call => call.purpose.kind === "agent");
  let j = 0;
  let f = 0;
  (run?.items || []).forEach((item, index) => {
    // A check of the chat's agent names its step: "agent check: " plus the first 80 characters of the ask.
    if (item.route === "agent") {
      const ask = String(item.ask || "").slice(0, 80);
      const taken = new Set(perItem.flat().map(call => call.index));
      perItem[index].push(...checking.filter(call => !taken.has(call.index) && String(call.reason).replace(/^agent check: /i, "") === ask));
    }
    for (let round = 0; round < (item.modelReasons || []).length && j < judging.length; round += 1) {
      perItem[index].push(judging[j++]);
      while (j < judging.length && judging[j].purpose.kind === "second") perItem[index].push(judging[j++]);
    }
    for (let k = 0; k < (item.frontier || []).length && f < exploring.length; k += 1) perItem[index].push(exploring[f++]);
  });
  // A call still in flight (item in progress) or one we could not place stays visible at run level.
  const placed = new Set(perItem.flat().map(call => call.index));
  const loose = calls.filter(call => !placed.has(call.index) && !runLevel.includes(call));
  return { calls, runLevel: [...runLevel, ...loose], perItem };
}

/** How one item ran, and why it did or didn't need a model. */
export function itemRoute(item, calls = []) {
  const reasons = item?.modelReasons || [];
  const frontier = item?.frontier || [];
  const usage = usageOf({ models: calls, items: [item] });
  const checks = (item?.receipt?.checks || []).length + (item?.verification ? 1 : 0);
  const passed = (item?.receipt?.checks || []).filter(check => check.passed).length + (item?.verification?.passed ? 1 : 0);
  let kind = item?.route === "script" ? "script" : "manual";
  let why = kind === "script"
    ? "Done exactly this way before, so it ran as a saved script with no model."
    : "The manual covers every step here, so no model was needed.";
  if (reasons.length) {
    kind = "model";
    why = `The manual leaves a choice here, so a model decided: ${reasons[reasons.length - 1]}`;
  }
  if (frontier.length) {
    kind = "frontier";
    why = `The manual had a gap. A larger model looked around and proposed a fix, kept aside for review: ${frontier[frontier.length - 1].reason || "see receipt"}`;
  }
  if (item?.route === "agent") {
    // No manual covered the step (or its manual failed), so the chat's own agent worked it, checked after every try.
    const turns = agentTurnsOf(item);
    kind = "agent";
    why = `${item.agentReason || "No manual covers this step"}. `
      + (turns.length ? `The worker made ${turns.length} ${turns.length === 1 ? "attempt" : "attempts"}; its reports are assertions. Only a fresh outcome observation verifies completion.` : "Agent delegation has not run.");
  }
  const label = { script: "Saved script", manual: "Manual step", model: "Model choice", frontier: "Gap explored", agent: "Chat's agent" }[kind];
  const tries = item?.route === "agent" ? agentTurnsOf(item).length : 0;
  return { kind, label, why, tokens: usage.totalTokens, usage, calls: calls.length, checks, passed, tries };
}

/** The whole run, ready to draw. */
function raw_shapeRun(run) {
  if (!run) return null;
  const unverified = (run.items || []).some(item => item.status === "completed" && !observedCompletion(item));
  if (unverified) run = { ...run, status: "needs_review", items: run.items.map(item => item.status === "completed" && !observedCompletion(item) ? { ...item, status: "needs_review" } : item) };
  const usage = usageOf(run);
  const { calls, runLevel, perItem } = attributeCalls(run);
  const items = (run.items || []).map((item, index) => ({ ...item, index, how: itemRoute(item, perItem[index]), modelCalls: perItem[index] }));
  const done = items.filter(item => item.status === "completed").length;
  const noModel = items.filter(item => item.status === "completed" && (item.how.kind === "script" || item.how.kind === "manual")).length;
  const scripts = items.filter(item => item.status === "completed" && item.how.kind === "script").length;
  const byAgent = items.filter(item => item.status === "completed" && item.how.kind === "agent").length;
  return {
    ...run,
    items,
    calls,
    runLevel,
    done,
    noModel,
    scripts,
    byAgent,
    total: items.length,
    usage,
    totalTokens: usage.totalTokens,
    state: run.stopRequested && run.status !== "completed" ? { label: "Stop requested", tone: "gold" } : statusOf(run.status),
    live: isLive(run),
    current: items.find(item => item.status === "in_progress") || null,
  };
}

/**
 * The run as the PC really has it (15 Oct): `workerActive` is the PC's answer on whether this run's worker thread is
 * alive (autopilot.get, stop and start return it as `active`), and `stopping` is set from Stop until that worker has
 * returned. A saved "running" with no live worker is never shown as running; when the answer is unknown (an older PC
 * service, a bus copy) the saved status stands. Takes and returns a shaped run (shapeRun).
 */
export function workerView(run) {
  if (!run) return run;
  if (run.stopping && run.workerActive !== false && run.live) return { ...run, state: { label: "Stopping…", tone: "gold" } };
  if (run.workerActive === false && run.live) return { ...run, live: false, notRunning: true, state: { label: "Not running", tone: "idle" } };
  // Once the run is off, a Stop it got is history: the chip says what it is now ("Turned off"), not "Stop requested".
  if (run.stopRequested && !run.live && run.status !== "completed") return { ...run, state: statusOf(run.status) };
  return run;
}

// The run's recorded error, said as what happened to the person's ask. Unknown errors are shown as recorded.
const PLAIN_PROBLEMS = [
  [/no safe scoped manual procedure/i, "it found no safe way to do this within what it may touch, so it changed nothing"],
  [/elapsed-time budget/i, "it ran out of the time it was given"],
  [/model[- ]call budget|maxModelCalls/i, "it used up the model calls it was given"],
  [/reconcile/i, "an earlier step's result is unclear, so it won't guess"],
  [/chat's agent could not finish this step after \d+ tries: (.*)/i, "the chat's agent couldn't finish it after several tries"],
];
export function plainProblem(error) {
  const text = String(error || "").trim();
  if (!text) return "";
  const known = PLAIN_PROBLEMS.find(([pattern]) => pattern.test(text));
  return known ? known[1] : text.replace(/\.$/, "");
}

/**
 * One plain sentence for the run's single line in the chat: what Autopilot is doing for the person right now,
 * or why it isn't and what is kept. Takes a shaped run (shapeRun).
 */
export function runSentence(run) {
  if (!run) return "";
  const step = run.current ? `step ${run.current.index + 1} of ${run.total}` : "";
  if (run.notRunning) return "Nothing on the PC is working on it now (the service may have restarted). Turn it back on to go on; finished steps are kept.";
  if (run.stopping && run.live) return "Ending the action under way. Finished steps are kept.";
  if (run.stopRequested && run.live) return "Stopping before its next action.";
  switch (run.status) {
    case "planning": return "Turning your ask into steps.";
    case "running": {
      if (run.waiting) return `Waiting for you in the chat: ${run.waiting.reason || "the agent asked something"}.`;
      if (!run.current) return "Working through your steps.";
      const tries = run.current.route === "agent" ? (run.current.agentTurns || []).length : 0;
      return run.current.route === "agent"
        ? `This chat's agent is on ${step}${tries > 1 ? ` (try ${tries})` : ""}: ${run.current.ask}`
        : `Working on ${step}: ${run.current.ask}`;
    }
    case "needs_review": return (run.items.some(item => item.status === "needs_review" && (item.reportedDone || agentTurnsOf(item).some(turn => turn.reportedDone || turn.done || /(?:^|\n)\s*\**Done:/i.test(turn.report || ""))))
      ? "Reported done — not verified." : "Outcome not verified.") + " A fresh outcome check is required.";
    case "waiting_approval": return `Waiting for you: ${run.waiting?.reason || "it needs your OK before it goes on"}.`;
    case "blocked": {
      const stuck = run.items.find(item => item.status === "blocked");
      const where = stuck && run.total > 1 ? ` at step ${stuck.index + 1} of ${run.total}` : "";
      return `Stuck${where}: ${plainProblem(run.error) || "it hit a problem it can't solve alone"}. Nothing is running.`;
    }
    case "stopped": return run.done ? `Turned off after ${run.done} of ${run.total} steps. Finished steps are kept.` : "Turned off. Nothing is running.";
    case "completed": return run.total ? `Finished all ${run.total} ${run.total === 1 ? "step" : "steps"}.` : "Finished.";
    default: return run.state?.label || "";
  }
}

/**
 * True when the chat's checklist is this run's own mirror: Autopilot publishes its asks as the chat's steps, and
 * the chat's Mission is built from those steps. One run is then shown once, as the Autopilot item.
 */
export function mirrorsPlan(run, plan) {
  const asks = (run?.items || []).map(item => item?.ask);
  const steps = (plan?.items || []).map(item => item?.text);
  return asks.length > 0 && asks.length === steps.length && asks.every((ask, index) => ask === steps[index]);
}

/** What a selection did, as "workspace › files › read-and-confirm". */
export const procedureName = selection => (selection ? [selection.id, selection.chapter, selection.procedure].filter(Boolean).join(" › ") : "");

/** One line for the final check: "workspace.read alpha.txt: content contains “cobalt orchard”". */
function raw_checkLine(verification) {
  if (!verification) return "";
  const target = verification.args?.path || verification.args?.query || "";
  const expect = verification.expect || {};
  const value = typeof expect.value === "string" ? `“${expect.value}”` : JSON.stringify(expect.value);
  const op = { contains: "contains", eq: "is", exists: "exists" }[expect.op] || expect.op;
  return `${verification.tool}${target ? ` ${target}` : ""}: ${expect.path || "result"} ${op}${expect.op === "exists" ? "" : ` ${value}`}`;
}

/** A stable request id for one send, so a retry never starts a second run. */
export function newRequestId(sessionId) {
  const random = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `ui-${String(sessionId || "chat").slice(-24)}-${random}`;
}

// Public observers check the executable manual claims on every invocation.
export function scopeTools(...args) { return checkedProofsEModel("autopilot.scopeTools", args, raw_scopeTools(...args)); }
export function scopeOf(...args) { return checkedProofsEModel("autopilot.scopeOf", args, raw_scopeOf(...args)); }
export function attributeCalls(...args) { return checkedProofsEModel("autopilot.attributeCalls", args, raw_attributeCalls(...args)); }
export function shapeRun(...args) { return checkedProofsEModel("autopilot.shapeRun", args, raw_shapeRun(...args)); }
export function checkLine(...args) { return checkedProofsEModel("autopilot.checkLine", args, raw_checkLine(...args)); }
