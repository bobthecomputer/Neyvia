// Several agents on one goal, whoever runs them. Three engines on the PC do this work: a plan (mission), a goal split by a
// planner (conductor) and helpers on their own copies of the project (parallel). A person sees one thing, a team: what was
// asked, who is on it, how far each one is, what it needs, and whether the work is in the project. Pure: no requests here.

import { shapeJob } from "./nxConductorModel.js";
import { shapeMission, harnessLabel } from "./nxMissionsModel.js";
import { activityLine, laneQuestions, laneWorking, reviewedCommit, runActions, sessionEnded, shapeRuns } from "./nxParallelModel.js";
import { prettyModel } from "./nxModelLabel.js";
import { canMarkDone } from "./nxNightShiftModel.js";

export const STATE_WORD = {
  planning: "Planning", ready: "Ready to start", working: "Working", needs: "Needs you", paused: "Paused",
  finished: "Finished", failed: "Failed", stopped: "Stopped",
};
const DAY = 24 * 3600e3;
const clean = value => String(value ?? "").replace(/\s+/g, " ").trim();
const folderName = path => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
const CAN = { "read-only": "can only read", workspace: "can change files", "workspace-write": "can change files", auto: "can change files", acceptEdits: "can change files",
  "full-access": "has full access", full: "has full access", bypassPermissions: "has full access", ask: "asks before it acts", manual: "asks before it acts", plan: "can only read" };

/** "Codex, GPT-6.1 Sol": who a helper is, in words. */
export const whoIs = helper => [harnessLabel(helper.app), helper.model && helper.model !== "default" ? prettyModel(helper.model) : ""].filter(Boolean).join(", ");
export const mayDo = helper => CAN[helper.can] || "";

/** What the GPU is reserved for in the limits. The PC calls dictation "ASR". */
export const gpuKept = by => `the GPU is kept for ${/^(asr|dictation)$/i.test(clean(by)) ? "dictation" : clean(by)}`;

// A task the person put on hold is a stop by the person, so the PC neither calls it stuck nor proposes to try it again; the
// words after it say that it is held, and what for.
const HOLD = "Stopped by owner: on hold";
export const holdReason = note => (clean(note) ? `${HOLD}: ${clean(note)}` : HOLD);
/** The note of a hold ("" without one), or null when the reason is no hold. */
export const holdNote = reason => (clean(reason).startsWith(HOLD) ? clean(reason).slice(HOLD.length).replace(/^: /, "") : null);

/** A reason from the PC in the words of the person reading it. Unknown reasons pass through. */
export function plainReason(reason) {
  const text = clean(reason);
  if (!text || text === "Not started") return "";
  if (/^Stopped by owner$/i.test(text)) return "Stopped by you";
  if (/^Waiting on the owner$/i.test(text)) return "Waiting for you";
  if (/^Completion evidence rejected/i.test(text)) return "What it made isn't what was asked for";
  if (/no file output|Outcome not verified/i.test(text)) return "Nothing shows yet that it worked";
  if (/^Waiting for prerequisites/i.test(text)) return "";
  if (holdNote(text) !== null) return holdNote(text) ? `On hold: ${holdNote(text)}` : "On hold until you press Start";
  const gpu = text.match(/^GPU reserved for (.+)$/i)?.[1], places = text.match(/^Waiting: \d+ of (\d+) background tasks already run at once/i)?.[1];
  if (gpu) return `Waits: ${gpuKept(gpu)}`;
  if (/^GPU quiet hours$/i.test(text)) return "Waits until your quiet GPU hours are over";
  if (/^Waiting: dictation\/ASR has machine priority/i.test(text)) return "Waits until dictation is done, then goes on by itself";
  if (/^Another background task holds the GPU$/i.test(text)) return "Waits for the task that uses the GPU now";
  if (places) return places === "1" ? "Starts when the running task is done" : `Starts when one of the ${places} running tasks is done`;
  return planHoldWords(text) || text;
}

// A plan hold, as the task engine words it (nightshift_resources.py), in words a person reads at a glance.
const EVERY_MINUTE = "; it checks every minute";
function planHoldWords(text) {
  let match;
  if ((match = text.match(/^Holding: (.+?) plan limits are (?:unavailable or stale|incomplete)/i))) return `Waiting until Neyvia can see how much of your ${match[1]} plan is left${EVERY_MINUTE}`;
  if (/^Holding: plan limits are unavailable/i.test(text)) return `Waiting until Neyvia can see how much of your plan is left${EVERY_MINUTE}`;
  if ((match = text.match(/^Holding: (.+?) has not reported both plan windows/i))) return `Waiting until ${match[1]} says how much of both its limits is left${EVERY_MINUTE}`;
  if ((match = text.match(/^Holding: (.+?)(?: CLI)? reports the account limit is reached/i))) return `Waiting: ${match[1]} says your account limit is reached${EVERY_MINUTE}`;
  if ((match = text.match(/^Holding: (Claude Code|Codex|OpenCode|\S+) (\S+(?: \S+)?) limit at (\d+)% \(resets (\d\d:\d\d)\)/i))) return `Waiting for your ${match[1]} ${match[2].toLowerCase()} limit: ${match[3]}% used, ${100 - Number(match[3])}% left, it frees up at ${match[4]}`;
  return "";
}

const after = names => (names.length > 2 ? `Starts after “${names[0]}” and ${names.length - 1} others` : `Starts after ${names.map(name => `“${name}”`).join(" and ")}`);

const HELPER_WORD = { waiting: "Waiting", working: "Working", needs: "Needs you", finished: "Finished", failed: "Failed", stopped: "Stopped", paused: "Paused" };
/** One helper with its word: what it is doing now, in a line a person can act on. */
const helper = fields => ({
  line: "", needs: [], after: [], brief: "", app: "neyvia", model: "", effort: "", can: "", sessionId: "", runId: "", made: "", ...fields,
  word: fields.word || HELPER_WORD[fields.state] || "Waiting",
});

// ---------------------------------------------------------------- a plan (mission)

const missionHelperState = (task, mission) => {
  if (task.status === "done") return "finished";
  if (task.status === "running") return "working";
  if (task.status === "needs_review") return "needs";
  if (task.status === "blocked") return /stopped by/i.test(task.reason || "") ? "stopped" : "needs";
  return mission.status === "stopped" ? "stopped" : "waiting";
};

export function teamFromMission(raw, chats = {}) {
  const mission = shapeMission(raw);
  const names = new Map(mission.tasks.map(task => [task.id, task.title || task.localId]));
  const helpers = mission.tasks.map(task => {
    const state = missionHelperState(task, mission);
    const open = task.needs.filter(need => mission.tasks.find(other => other.id === need)?.status !== "done").map(need => names.get(need)).filter(Boolean);
    return helper({
      id: task.id, title: names.get(task.id), state, brief: task.prompt || "", app: task.harness, model: task.model || "", effort: task.effort || "", can: task.permissionMode || "read-only",
      runId: task.runId || "", sessionId: chats[task.runId] || "", needs: open, after: task.needs, updatedAt: task.updatedAt || "", evidence: task.evidence || null, markable: task.status === "needs_review" && canMarkDone(task),
      word: task.status === "needs_review" ? "Have a look" : "",
      line: plainReason(task.reason) || (state === "waiting" && open.length ? after(open) : ""),
      canChange: (task.status === "waiting" || task.status === "blocked") && !task.runId, tokens: null,
    });
  });
  const done = helpers.filter(row => row.state === "finished").length;
  const checks = (mission.acceptanceChecks || []).map((text, index) => {
    const result = (mission.checkResults?.length ? mission.checkResults : mission.verification?.checks || [])[index];
    return { text, ok: result?.ok === true ? true : result?.ok === false ? false : null, seen: result?.observed || "" };
  });
  const finished = mission.executionStatus === "finished" || ["accepted", "needs_owner", "evidence_ready_for_review"].includes(mission.status);
  const state = mission.status === "draft" ? "ready"
    : mission.status === "needs_owner" || mission.acceptance === "needs_owner" ? "needs"
      : finished ? "finished"
        : mission.status === "paused" ? "paused"
          : mission.status === "stopped" ? "stopped"
            : !helpers.some(row => row.state === "working") && helpers.some(row => row.state === "needs") ? "needs" : "working";
  return team({
    id: `mission:${mission.id}`, source: "plan", goal: mission.goal, folder: mission.folder, state, helpers, done, checks,
    since: helpers.filter(row => row.state === "working").map(row => row.updatedAt).sort()[0] || mission.updatedAt, at: mission.updatedAt || mission.createdAt,
    tokens: mission.usage?.reportedTokens || null, why: state === "needs" ? mission.verification?.reason || "" : "",
    can: { start: ["ready", "paused", "stopped", "needs"].includes(state) && mission.status !== "running", pause: mission.status === "running" && !finished, stop: ["running", "paused"].includes(mission.status) && !finished, edit: true },
    replaces: mission.plan?.supersedes || "", raw,
  });
}

// ---------------------------------------------------------------- a goal a planner splits (conductor)

const JOB_STATE = { queued: "planning", classifying: "planning", planning: "planning", ready: "ready", running: "working", paused: "paused", completed: "finished", needs_review: "needs", failed: "failed", interrupted: "failed", stopped: "stopped" };

export function teamFromJob(raw) {
  const job = shapeJob(raw);
  const names = new Map(job.tasks.map(task => [task.id, task.title || task.id]));
  const helpers = job.tasks.map(task => {
    const route = task.route || job.routes?.[task.routingProfile] || {};
    const asks = task.pendingRequest || null;
    const state = asks ? "needs" : { running: "working", completed: "finished", failed: "failed", needs_review: "needs" }[task.status] || (job.phase === "stopped" ? "stopped" : "waiting");
    const open = task.needs.filter(need => job.tasks.find(other => other.id === need)?.status !== "completed").map(need => names.get(need)).filter(Boolean);
    return helper({
      id: task.id, title: names.get(task.id), state, brief: task.prompt || "", app: route.app || "neyvia", model: route.model || "", effort: route.effort || "", can: route.permissionMode || "",
      runId: task.runId || task.receipt?.runId || "", sessionId: task.sessionId || task.receipt?.sessionId || "", needs: open, after: task.needs, request: asks, checker: task.routingProfile === "verifier",
      line: asks ? "Waits for your answer" : task.error ? clean(task.error) : state === "waiting" && open.length ? after(open) : state === "finished" ? activityLine(task.receipt?.reply, 400) : "",
      tokens: task.receipt?.usage?.totalTokens ?? null, ms: task.receipt?.durationMs || 0,
    });
  });
  const observed = new Map((job.verification?.checks || job.review?.checks || []).map(row => [row.check, row]));
  const asking = helpers.some(row => row.request);
  const state = asking && job.phase === "running" ? "needs" : JOB_STATE[job.phase] || "working";
  return team({
    id: `conductor:${job.id}`, source: "goal", goal: job.goal, folder: job.folder, state, helpers, done: job.done,
    checks: job.acceptanceChecks.map(text => { const row = observed.get(text); return { text, ok: row ? row.passed === true : null, seen: row?.evidence || "" }; }),
    since: job.createdAt, at: job.updatedAt || job.createdAt, tokens: job.tokens, ms: job.durationMs,
    why: job.review ? clean(job.review.reason) : job.phase === "interrupted" ? "Your PC or Neyvia stopped before it was done. What was finished is kept." : clean(job.error),
    can: { start: job.canStart || job.canResume, resume: job.canResume, pause: job.canPause, stop: job.canStop, edit: job.tasks.length > 0, again: ["failed", "stopped", "needs"].includes(state) && !asking },
    held: raw.status === "blocked" && job.phase === "needs_review" && job.review?.task ? { task: job.review.task, unconfirmed: job.review.unconfirmed === true, checks: (job.review.checks || []).map(row => (typeof row === "string" ? row : row?.check)).filter(Boolean) } : null,
    turns: job.planning, raw,
  });
}

// ---------------------------------------------------------------- helpers on their own copies (parallel)

const RUN_STATE = { starting: "working", working: "working", merging: "working", conflict: "working", checking: "working", ready: "needs", checks_failed: "needs", finished: "finished", settled: "finished", stopped: "stopped", failed: "failed" };

export function teamFromRun(raw) {
  const [run] = shapeRuns({ run: raw });
  const lane = (row, main = false) => {
    const asks = row.pendingRequest && !["merged", "settled"].includes(row.state) ? row.pendingRequest : null;
    const question = laneQuestions(row).find(item => item.answer == null) || null;
    const merged = row.state === "merged" || row.mergeResult?.status === "merged" || (row.state === "settled" && row.mergeResult?.status !== "conflict");
    const working = laneWorking(row, run);
    const over = ["finished", "settled"].includes(run.state);
    const state = asks ? "needs" : row.error ? "failed" : main ? (over ? "finished" : working ? "working" : run.state === "stopped" ? "stopped" : "waiting")
      : merged || row.state === "done" ? "finished" : run.state === "stopped" ? "stopped" : working || row.state === "asking" ? "working" : sessionEnded(row) ? "needs" : "waiting";
    const say = clean(row.summary) || activityLine(row.lastActivity, 400);
    return helper({
      id: row.id, title: main ? "Lead" : row.title || row.id, main, state, brief: row.brief || "", app: row.agent, model: row.model || "", effort: row.effort || "",
      runId: row.runId || "", sessionId: row.session || "", request: asks, question, questions: laneQuestions(row), branch: row.branch || "", made: clean(row.summary),
      commits: row.commitsAhead || 0, joined: merged, conflict: row.state === "conflict" ? row.mergeResult?.files || run.conflict?.files || [] : null,
      line: asks ? "Waits for your answer" : row.error ? clean(row.error) : row.state === "conflict" ? "Changed the same lines as another helper"
        : question ? `Asked the lead: ${clean(question.question)}` : state === "needs" ? "Stopped without saying it was finished" : main && state !== "working" && !say ? "Answered their questions and put the work together" : say,
    });
  };
  const helpers = [...run.tracks.map(row => lane(row)), ...(run.main ? [lane(run.main, true)] : [])];
  const waits = helpers.some(row => row.request) || (run.state === "conflict" && !laneWorking(run.main, run));
  const state = waits ? "needs" : RUN_STATE[run.state] || "working";
  const tracks = helpers.filter(row => !row.main);
  const landed = run.state === "finished" || Boolean(run.finish?.commit);
  return team({
    id: `parallel:${run.id}`, source: "copies", goal: run.goal, folder: run.repo, state, helpers, done: tracks.filter(row => row.state === "finished").length, total: tracks.length,
    checks: run.checks ? [{ text: run.checks.command ? `The check you set runs: ${run.checks.command}` : "The work holds together", ok: run.checks.passed === true, seen: run.checks.output && !/^\s*\{/.test(run.checks.output) ? run.checks.output : "" }] : [],
    since: run.createdAt, at: run.updatedAt || run.createdAt, why: clean(run.error), base: run.base, branch: run.integrationBranch, landed,
    joining: run.state === "merging" ? "Putting the work together" : run.state === "checking" ? "Checking the result" : run.state === "conflict" ? "Two helpers changed the same lines" : "",
    phase: run.state, can: { ...Object.fromEntries(Object.entries(runActions(run)).map(([key, value]) => [key, value.enabled])), edit: false }, raw: run,
  });
}

// ---------------------------------------------------------------- the team a person sees

function team(fields) {
  // Once a team is over, a helper that never ran isn't waiting for anything.
  const over = ["failed", "stopped"].includes(fields.state);
  const helpers = (fields.helpers || []).map(row => (over && row.state === "waiting" ? { ...row, word: "Didn't start", line: "" } : row));
  const total = fields.total ?? helpers.length;
  return { tokens: null, why: "", joining: "", base: "", branch: "", landed: null, phase: "", turns: [], replaces: "", earlier: [], checks: [], ...fields, helpers, goal: clean(fields.goal) || "A goal without words", project: folderName(fields.folder), total, word: STATE_WORD[fields.state] };
}

/** Which round a helper starts in: 1 starts at once, and helpers in the same round work at the same time. */
export function roundOf(row, id, seen = new Set()) {
  const own = row.helpers.find(item => item.id === id);
  if (!own || seen.has(id)) return 1;
  const before = row.helpers.filter(item => own.after?.includes(item.id));
  return before.length ? 1 + Math.max(...before.map(item => roundOf(row, item.id, new Set([...seen, id])))) : 1;
}

/** The one line under the goal: how far it is. Never a word about how it is built. */
export function progressLine(row) {
  if (row.state === "planning") return "Working out who does what";
  if (row.state === "ready") return `${plural(row.total, "helper")} ready`;
  const parts = [];
  if (row.joining) parts.push(row.joining);
  else if (row.total) parts.push(row.done === row.total ? `All ${plural(row.total, "helper")} finished` : `${row.done} of ${plural(row.total, "helper")} finished`);
  const asks = row.helpers.filter(item => item.state === "needs").length;
  if (asks && row.state !== "finished") parts.push(`${asks} ${asks === 1 ? "needs" : "need"} you`);
  return parts.join(", ") || "No helpers yet";
}

const listed = names => (names.length > 2 ? `${names.slice(0, 2).join(", ")} and ${names.length - 2} more` : names.join(" and "));
/** The line under a team in the list: what is going on now, or what came of it. */
export function rowLine(row) {
  const asks = row.helpers.find(item => item.request);
  if (asks) return `${asks.title} asks: ${clean(asks.request.title) || "may it go on?"}`;
  if (row.state === "planning") return "Working out who does what";
  if (row.state === "ready") return `${plural(row.total, "helper")} picked, nothing has started`;
  if (row.joining) return row.joining;
  if (row.state === "working") {
    const now = row.helpers.filter(item => item.state === "working" && !item.main).map(item => item.title);
    return now.length ? listed(now) : "The next helper is about to start";
  }
  if (row.source === "copies" && row.phase === "ready") return `Finished and checked, not in ${row.project} yet`;
  if (row.state === "failed" || row.state === "needs") {
    const stuck = row.helpers.find(item => ["failed", "needs"].includes(item.state) && item.line);
    return row.why || (stuck ? `${stuck.title}: ${stuck.line}` : progressLine(row));
  }
  if (row.state === "finished") return [whereItIs(row), row.checks.length && row.checks.every(check => check.ok) ? "every check passed" : ""].filter(Boolean).join(", ") || progressLine(row);
  return progressLine(row);
}

/** Whether the work is in the project, said once and plainly. */
export function whereItIs(row) {
  if (row.source !== "copies") return row.state === "finished" ? "In the project" : "";
  if (row.landed) return `In the project, on ${row.base}`;
  return ["finished", "stopped", "failed"].includes(row.state) ? "Not in the project yet" : "";
}

/**
 * The one thing there is to do now, or null. A team that only works has none.
 * kind: start | approve | answer | join | look | again | resume | review (work held for the person) | done (a step only they can call done)
 */
export function nextStep(row) {
  const asks = row.helpers.find(item => item.request);
  if (asks) return { kind: "approve", helper: asks };
  if (row.state === "ready") return { kind: "start", count: row.total };
  if (row.source === "copies" && row.phase === "ready") return { kind: "join", commit: reviewedCommit(row.raw?.checks) };
  if (row.source === "copies" && row.phase === "checks_failed") return { kind: "look", helper: row.helpers.find(item => item.main), what: "checks" };
  if (row.source === "copies" && row.phase === "conflict" && row.state === "needs") return { kind: "look", helper: row.helpers.find(item => item.main), what: "conflict" };
  if (row.state === "paused") return { kind: "resume" };
  if (row.state === "needs" && row.held) return { kind: "review", helper: row.helpers.find(item => item.id === row.held.task) };
  if (row.state === "needs" || row.state === "failed") {
    const looked = row.source === "plan" && row.helpers.find(item => item.markable);
    if (looked) return { kind: "done", helper: looked };
    const stuck = row.helpers.find(item => ["needs", "failed"].includes(item.state));
    if (row.can.again) return { kind: "again", helper: stuck };
    return { kind: "look", helper: stuck || row.helpers[0], what: "helper" };
  }
  return null;
}

/** Newest first, one row for a goal that was tried several times (the older tries stay inside it), in the order a person needs them. */
export function groupTeams(teams, now = Date.now()) {
  const replaced = new Set(teams.map(row => row.replaces).filter(Boolean).map(id => `mission:${id}`));
  const seen = new Map();
  for (const row of teams.filter(item => !replaced.has(item.id)).sort((a, b) => String(b.at || "").localeCompare(String(a.at || "")))) {
    const key = `${row.goal.toLowerCase()}|${String(row.folder).toLowerCase()}`;
    const first = seen.get(key);
    const live = ["working", "planning", "ready", "needs"].includes(row.state);
    if (first && !live) first.earlier.push(row); else seen.set(first ? `${key}|${row.id}` : key, { ...row, earlier: [] });
  }
  const rows = [...seen.values()];
  const fresh = row => now - Date.parse(row.at || 0) < DAY;
  const needs = rows.filter(row => ["needs", "ready"].includes(row.state) || (row.state === "failed" && fresh(row)));
  const working = rows.filter(row => ["planning", "working"].includes(row.state) || (row.state === "paused" && fresh(row)));
  return { needs, working, earlier: rows.filter(row => !needs.includes(row) && !working.includes(row)) };
}

export const allTeams = ({ missions = [], jobs = [], runs = [], chats = {} }) => [
  ...missions.map(row => teamFromMission(row, chats)), ...jobs.map(teamFromJob), ...runs.map(teamFromRun),
];

/** What a goal is checked against when the person wrote no check: the goal itself. */
export const checksFor = (goal, text = "") => {
  const lines = String(text || "").split("\n").map(line => line.trim()).filter(Boolean);
  return lines.length ? lines : [`What was asked for is true: ${clean(goal)}`];
};

// Who plans, who builds, who checks. A saved choice wins; otherwise the first app on this PC that answers, with the least it needs.
const LEAST = { planner: ["read-only", "plan", "ask"], executor: ["workspace", "auto", "acceptEdits"], verifier: ["read-only", "plan", "ask"] };
export function routesFor(matrix) {
  const saved = matrix?.profiles || {};
  const runtimes = (matrix?.runtimes || []).filter(row => ["neyvia", "codex", "claude-code", "opencode"].includes(row.id) && row.connected && row.options?.models?.length);
  const first = runtimes[0];
  const pick = name => {
    if (saved[name]) return { ...saved[name], saved: true };
    if (!first) return null;
    const modes = (first.options.permissionModes || []).map(mode => mode.id);
    const model = first.options.models.find(row => row.default) || first.options.models[0];
    return { app: first.id, model: model.id, permissionMode: LEAST[name].find(id => modes.includes(id)) || modes[0] || "", saved: false };
  };
  return { planner: pick("planner"), executor: pick("executor"), verifier: pick("verifier"), runtimes };
}
export const canWrite = route => Boolean(route) && !["read-only", "plan"].includes(route.permissionMode);
/** The same route, allowed to change files in the folder (what a builder needs). */
export function withWriting(route, runtimes = []) {
  const modes = (runtimes.find(row => row.id === route?.app)?.options?.permissionModes || []).map(mode => mode.id);
  const mode = LEAST.executor.find(id => modes.includes(id)) || "workspace";
  const { saved: _saved, ...rest } = route || {};
  return { ...rest, permissionMode: mode };
}
