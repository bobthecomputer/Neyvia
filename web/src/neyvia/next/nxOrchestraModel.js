// The orchestration document (Paul's own Autopilot): a block page inside the
// chat that defines a mission — goal, agents, tasks, budget, acceptance — and
// is also its live control surface. This module is pure: it shapes blocks,
// compiles a document into the exact /api/ui/missions create request, and
// compares a document with the stored mission. A stored mission is immutable
// (fingerprinted, src/grant_agent/neyvia_missions.py), so a change is either
// a redirect of dormant tasks in place, or a new mission version that
// replaces the old one.

import { HARNESSES, harnessLabel } from "./nxMissionsModel.js";

export { HARNESSES, harnessLabel };

export const BLOCK_TYPES = [
  { type: "goal", label: "Goal", hint: "What is true when it's done, and the folder it happens in", keys: ["goal", "objective"] },
  { type: "agent", label: "Agent", hint: "Who works, with which model, and what it may change", keys: ["agent", "worker", "harness"] },
  { type: "task", label: "Task", hint: "One piece of work for one agent, and what has to finish first", keys: ["task", "todo", "step"] },
  { type: "budget", label: "Budget", hint: "How many tokens and minutes it may use", keys: ["budget", "limit", "tokens", "time"] },
  { type: "checks", label: "Done when", hint: "How you'll know all of it is finished", keys: ["checks", "acceptance", "done", "verify"] },
  { type: "note", label: "Note", hint: "Free text for you; never sent to an agent", keys: ["note", "text", "comment"] },
];
export const blockLabel = type => BLOCK_TYPES.find(entry => entry.type === type)?.label || type;

// The three permission levels every harness accepts (harness_mode translates them).
export const PERMISSIONS = [
  { id: "read-only", label: "Only read", short: "read" },
  { id: "workspace", label: "Change files", short: "edit" },
  { id: "full-access", label: "Full access", short: "full" },
];
export const permissionLabel = id => PERMISSIONS.find(entry => entry.id === id)?.label || id || "Read only";
export const EFFORTS = [["", "Its usual"], ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Extra high"]];

// Task states the backend reports, with Paul's words and the dot tone.
export const TASK_STATE = {
  waiting: { label: "Waiting", tone: "idle" },
  running: { label: "Running", tone: "live" },
  blocked: { label: "Blocked", tone: "red" },
  needs_review: { label: "Needs review", tone: "gold" },
  done: { label: "Done", tone: "green" },
};

const DOC_KIND = "neyvia.orchestra";
let counter = 0;
export const newBlockId = () => `b${Date.now().toString(36)}${(counter++).toString(36)}${Math.random().toString(36).slice(2, 5)}`;
const clean = value => String(value ?? "").trim();
const lines = value => (Array.isArray(value) ? value : String(value ?? "").split("\n")).map(clean).filter(Boolean);
const normHarness = id => (id === "claude" ? "claude-code" : HARNESSES.some(entry => entry.id === id) ? id : "codex");
const normPermission = id => ({ plan: "read-only", ask: "read-only", acceptEdits: "workspace", "workspace-write": "workspace", auto: "workspace", full: "full-access", bypassPermissions: "full-access", dontAsk: "full-access" })[id] || (PERMISSIONS.some(entry => entry.id === id) ? id : "read-only");

/** A fresh block of a type, with sensible empty fields. `doc` lets a task pick the next key and the only agent. */
export function makeBlock(type, doc = null) {
  const id = newBlockId();
  switch (type) {
    case "goal": return { id, type, text: "", folder: "" };
    case "agent": return { id, type, name: "", role: "", harness: "codex", model: "", effort: "", permissionMode: "workspace", prompt: "" };
    case "task": {
      // A new task goes to whoever took the last one (else the first agent); one click changes it.
      const blocks = doc?.blocks || [];
      const agents = blocks.filter(block => block.type === "agent");
      const previous = blocks.filter(block => block.type === "task").at(-1)?.agent;
      const agent = agents.some(entry => entry.id === previous) ? previous : agents[0]?.id || "";
      return { id, type, key: nextTaskKey(doc), title: "", prompt: "", agent, needs: [], checks: [] };
    }
    case "budget": return { id, type, maxTokens: "", maxTaskTokens: "", maxTaskMinutes: "" };
    case "checks": return { id, type, items: [""] };
    default: return { id, type: "note", text: "" };
  }
}

export function nextTaskKey(doc) {
  const used = new Set((doc?.blocks || []).filter(block => block.type === "task").map(block => block.key));
  let index = used.size + 1;
  while (used.has(`t${index}`)) index += 1;
  return `t${index}`;
}

/** A new document for a chat (or a folder), seeded with the blocks a mission always needs. */
export function emptyDoc({ sessionId = "", folder = "", goal = "" } = {}) {
  const agent = { ...makeBlock("agent"), name: "Builder", role: "makes the change", harness: "codex", permissionMode: "workspace" };
  const doc = { kind: DOC_KIND, version: 1, sessionId, missionId: "", history: [], blocks: [] };
  doc.blocks = [
    { ...makeBlock("goal"), text: goal, folder },
    agent,
    { ...makeBlock("task", { blocks: [agent] }), key: "t1", agent: agent.id },
    { ...makeBlock("checks"), items: [""] },
  ];
  return doc;
}

/** Plain numbers for agents and for tasks, in document order. */
export function numbering(blocks) {
  const agents = new Map();
  const tasks = new Map();
  const byKey = new Map();
  for (const block of blocks) {
    if (block.type === "agent") agents.set(block.id, String(agents.size + 1));
    if (block.type === "task") { tasks.set(block.id, String(tasks.size + 1)); byKey.set(block.key, block); }
  }
  return { agents, tasks, byKey, taskLabel: key => (byKey.has(key) ? tasks.get(byKey.get(key).id) : key) };
}

export const agentName = (agent, label = "") => clean(agent?.name) || (agent ? harnessLabel(agent.harness) : "") || label || "Agent";

/** The exact text an agent receives for a task: its standing instructions, the goal, the task and its checks. */
export function compileTaskPrompt(task, agent, goal) {
  if (task.verbatim) return clean(task.prompt);
  const who = agent ? `You are ${agentName(agent)}${clean(agent.role) ? `, ${clean(agent.role)}` : ""}.` : "";
  const parts = [
    [who, clean(agent?.prompt)].filter(Boolean).join("\n"),
    clean(goal) ? `Mission goal: ${clean(goal)}` : "",
    `Task${clean(task.title) ? ` · ${clean(task.title)}` : ""}:\n${clean(task.prompt)}`,
    lines(task.checks).length ? `Done when:\n${lines(task.checks).map(check => `- ${check}`).join("\n")}` : "",
  ];
  return parts.filter(Boolean).join("\n\n");
}

const taskTitle = task => clean(task.title) || clean(task.prompt).split("\n")[0].slice(0, 100);
const positive = value => {
  const number = Number(String(value ?? "").replace(/[\s_,]/g, ""));
  return Number.isFinite(number) && number > 0 ? Math.round(number) : null;
};

/**
 * Compile the document into the mission create request, and say in plain
 * words what stops it. Tasks finished in an earlier version (doneIn) are left
 * out and prerequisites on them are dropped: their evidence stays there.
 */
export function compileDoc(doc) {
  const blocks = doc?.blocks || [];
  const goalBlock = blocks.find(block => block.type === "goal");
  const goal = clean(goalBlock?.text);
  const folder = clean(goalBlock?.folder);
  const agents = new Map(blocks.filter(block => block.type === "agent").map(block => [block.id, block]));
  const tasks = blocks.filter(block => block.type === "task");
  const live = tasks.filter(task => !task.doneIn);
  const liveKeys = new Set(live.map(task => task.key));
  const checks = blocks.filter(block => block.type === "checks").flatMap(block => lines(block.items));
  const budgetBlock = blocks.find(block => block.type === "budget");
  const problems = [];
  if (!goal) problems.push({ text: "Say what should be true when it's done.", block: goalBlock?.id, field: "goal" });
  if (!folder) problems.push({ text: "Choose the folder it works in.", block: goalBlock?.id, field: "folder" });
  if (!live.length) problems.push({ text: tasks.length ? "Every task is already finished. Add one to run." : "Add at least one task.", block: null, field: "end" });
  if (!checks.length) {
    const block = blocks.find(entry => entry.type === "checks")?.id;
    problems.push({ text: "Write one thing you can check at the end.", block, field: block ? "checks" : "end" });
  }
  const keys = new Set();
  for (const task of live) {
    if (!clean(task.prompt)) problems.push({ text: "Say what the agent should do.", block: task.id, field: "prompt" });
    if (!task.verbatim && !agents.has(task.agent)) problems.push({ text: "Choose who does it.", block: task.id, field: "agent" });
    if (keys.has(task.key)) problems.push({ text: "Another task has the same name.", block: task.id, field: "title" });
    keys.add(task.key);
  }
  for (const agent of agents.values()) {
    if (!HARNESSES.some(entry => entry.id === agent.harness)) problems.push({ text: "Choose which app it works in.", block: agent.id, field: "harness" });
  }
  const budget = {};
  if (budgetBlock) {
    for (const [field, key, scale] of [["maxTokens", "maxTokens", 1], ["maxTaskTokens", "maxTaskTokens", 1], ["maxTaskMinutes", "maxTaskSeconds", 60]]) {
      const raw = clean(budgetBlock[field]);
      if (!raw) continue;
      const value = positive(raw);
      if (value == null) problems.push({ text: "Limits are numbers above 0.", block: budgetBlock.id, field: "budget" });
      else budget[key] = value * scale;
    }
  }
  if (hasCycle(live)) problems.push({ text: "Two tasks wait for each other. Let one of them start first.", block: null, field: "end" });
  const request = {
    goal,
    folder,
    acceptanceChecks: checks,
    ...(Object.keys(budget).length ? { budget } : {}),
    tasks: live.map(task => {
      const agent = agents.get(task.agent);
      const route = task.verbatim && !agent ? task.route || {} : {
        harness: normHarness(agent?.harness), model: clean(agent?.model), effort: clean(agent?.effort), permissionMode: normPermission(agent?.permissionMode),
      };
      return {
        id: task.key,
        title: taskTitle(task),
        prompt: compileTaskPrompt(task, agent, goal),
        harness: normHarness(route.harness),
        ...(clean(route.model) ? { model: clean(route.model) } : {}),
        ...(clean(route.effort) ? { effort: clean(route.effort) } : {}),
        permissionMode: normPermission(route.permissionMode),
        needs: (task.needs || []).filter(need => need !== task.key && liveKeys.has(need)),
      };
    }),
    plan: { kind: DOC_KIND, version: 1, sessionId: doc.sessionId || "", supersedes: doc.missionId || "", blocks: stripRuntime(blocks) },
  };
  return { request, problems, ready: !problems.length };
}

function hasCycle(tasks) {
  const needs = new Map(tasks.map(task => [task.key, (task.needs || []).filter(need => need !== task.key)]));
  const state = new Map();
  const visit = key => {
    if (state.get(key) === 1) return true;
    if (state.get(key) === 2 || !needs.has(key)) return false;
    state.set(key, 1);
    for (const need of needs.get(key)) if (visit(need)) return true;
    state.set(key, 2);
    return false;
  };
  return [...needs.keys()].some(visit);
}

const stripRuntime = blocks => blocks.map(({ id, ...rest }) => ({ id, ...rest }));

const localKey = (missionId, taskId) => (String(taskId).startsWith(`${missionId}:`) ? String(taskId).slice(missionId.length + 1) : String(taskId));
const same = (a, b) => clean(a) === clean(b);
// The backend stores the resolved folder; compare the way Windows does (case, slashes, a trailing separator).
const folderKey = value => clean(value).replace(/[\\/]+/g, "/").replace(/\/$/, "").toLowerCase();
const sameList = (a = [], b = []) => a.length === b.length && a.every((value, index) => value === b[index]);

/**
 * How a document differs from its stored mission:
 *   "same"     nothing executable changed;
 *   "redirect" only prompts/routes of tasks that have not run (applied in place);
 *   "version"  anything else: a new mission replaces the old one.
 * Also returns which stored tasks are done and unchanged (kept as finished).
 */
export function diffDoc(doc, mission) {
  if (!mission) return { kind: "new", redirects: [], reasons: [], keepDone: [] };
  const { request } = compileDoc(doc);
  const stored = new Map((mission.tasks || []).map(task => [localKey(mission.id, task.id), task]));
  const reasons = [];
  const redirects = [];
  const keepDone = [];
  if (!same(request.goal, mission.goal)) reasons.push("the goal changed");
  if (folderKey(request.folder) !== folderKey(mission.folder)) reasons.push("the folder changed");
  if (!sameList(request.acceptanceChecks, (mission.acceptanceChecks || []).map(clean))) reasons.push("the acceptance checks changed");
  const budget = mission.budget || {};
  const want = request.budget || {};
  if (["maxTokens", "maxTaskTokens", "maxTaskSeconds"].some(key => (want[key] || null) !== (budget[key] || null))) reasons.push("the budget changed");
  const sentKeys = new Set(request.tasks.map(task => task.id));
  const finished = (doc.blocks || []).filter(block => block.type === "task" && block.doneIn).map(block => block.key);
  for (const [key, task] of stored) {
    if (!sentKeys.has(key) && !finished.includes(key)) reasons.push(`${task.title || key} was removed`);
  }
  for (const task of request.tasks) {
    const old = stored.get(task.id);
    if (!old) { reasons.push(`${task.title} is new`); continue; }
    const oldNeeds = (old.needs || []).map(need => localKey(mission.id, need)).sort();
    const structural = !same(task.harness, normHarness(old.harness)) || !same(task.title, old.title) || !sameList([...task.needs].sort(), oldNeeds);
    const patch = {};
    if (!same(task.prompt, old.prompt)) patch.prompt = task.prompt;
    if (!same(task.model, old.model)) patch.model = task.model || "";
    if (!same(task.effort, old.effort)) patch.effort = task.effort || "";
    if (!same(task.permissionMode, normPermission(old.permissionMode))) patch.permissionMode = task.permissionMode;
    const changed = structural || Object.keys(patch).length > 0;
    if (!changed) { if (old.status === "done") keepDone.push(task.id); continue; }
    if (structural) { reasons.push(`${task.title}'s route or prerequisites changed`); continue; }
    if (("model" in patch && !patch.model) || ("effort" in patch && !patch.effort)) { reasons.push(`${task.title}'s model or effort was cleared`); continue; }
    if (old.status === "running" || old.status === "done") { reasons.push(`${task.title} is ${old.status === "running" ? "running" : "done"}`); continue; }
    redirects.push({ taskId: old.id, key: task.id, title: task.title, patch });
  }
  if (reasons.length) return { kind: "version", redirects: [], reasons, keepDone };
  return { kind: redirects.length ? "redirect" : "same", redirects, reasons, keepDone };
}

/** The document for a new version: tasks done and unchanged in the old mission stay finished there. */
export function forNewVersion(doc, mission, keepDone) {
  const keep = new Set(keepDone);
  return {
    ...doc,
    blocks: doc.blocks.map(block => (block.type === "task" && keep.has(block.key) ? { ...block, doneIn: block.doneIn || mission.id } : block)),
  };
}

/** A stored mission as a document: its own saved plan when Neyvia wrote it, otherwise rebuilt from its tasks. */
export function docFromMission(mission, sessionId = "") {
  const plan = mission?.plan;
  if (plan?.kind === DOC_KIND && Array.isArray(plan.blocks)) {
    return { kind: DOC_KIND, version: 1, sessionId: plan.sessionId || sessionId, missionId: mission.id, history: plan.supersedes ? [plan.supersedes] : [], blocks: plan.blocks.map(block => ({ ...block })) };
  }
  const agents = new Map();
  const agentFor = task => {
    const route = { harness: normHarness(task.harness), model: clean(task.model), effort: clean(task.effort), permissionMode: normPermission(task.permissionMode) };
    const key = JSON.stringify(route);
    if (!agents.has(key)) {
      const twins = [...agents.values()].filter(agent => agent.harness === route.harness).length;
      agents.set(key, { ...makeBlock("agent"), ...route, name: `${harnessLabel(route.harness)}${twins ? ` ${twins + 1}` : ""}`, role: "" });
    }
    return agents.get(key).id;
  };
  const tasks = (mission?.tasks || []).map(task => ({
    ...makeBlock("task"), key: localKey(mission.id, task.id), title: clean(task.title), prompt: String(task.prompt || ""), verbatim: true,
    agent: agentFor(task), needs: (task.needs || []).map(need => localKey(mission.id, need)), checks: [],
  }));
  const budget = mission?.budget || {};
  return {
    kind: DOC_KIND, version: 1, sessionId, missionId: mission?.id || "", history: [],
    blocks: [
      { ...makeBlock("goal"), text: clean(mission?.goal), folder: clean(mission?.folder) },
      ...agents.values(),
      ...tasks,
      ...(Object.keys(budget).length ? [{ ...makeBlock("budget"), maxTokens: budget.maxTokens ? String(budget.maxTokens) : "", maxTaskTokens: budget.maxTaskTokens ? String(budget.maxTaskTokens) : "", maxTaskMinutes: budget.maxTaskSeconds ? String(Math.round(budget.maxTaskSeconds / 60)) : "" }] : []),
      { ...makeBlock("checks"), items: (mission?.acceptanceChecks || []).length ? [...mission.acceptanceChecks] : [""] },
    ],
  };
}

/** An Autopilot run's checklist as a document: one Neyvia agent, one task per item, in order. */
export function docFromAutopilot(run, { sessionId = "", folder = "" } = {}) {
  const agent = { ...makeBlock("agent"), name: "Neyvia", role: "works through the checklist", harness: "neyvia", permissionMode: "workspace" };
  const items = run?.items || [];
  const tasks = items.map((item, index) => ({
    ...makeBlock("task"), key: `t${index + 1}`, title: clean(item.ask).split("\n")[0].slice(0, 100), prompt: clean(item.ask),
    agent: agent.id, needs: index ? [`t${index}`] : [], checks: clean(item.doneWhen) ? [clean(item.doneWhen)] : [],
  }));
  return {
    kind: DOC_KIND, version: 1, sessionId, missionId: "", history: [],
    blocks: [
      { ...makeBlock("goal"), text: clean(run?.text).split("\n")[0].slice(0, 400), folder },
      agent,
      ...tasks,
      { ...makeBlock("checks"), items: items.map(item => clean(item.doneWhen)).filter(Boolean).slice(0, 12).concat(items.length ? [] : [""]) },
      ...(run?.needsPerson?.length ? [{ ...makeBlock("note"), text: `Autopilot left these for you:\n${run.needsPerson.map(entry => `- ${entry}`).join("\n")}` }] : []),
    ],
  };
}

/** A Conductor job's task tree as a document: one agent per routing profile it used. */
export function docFromConductor(job, sessionId = "") {
  const agents = new Map();
  const agentFor = (profile, route = {}) => {
    const key = profile || "executor";
    if (!agents.has(key)) {
      agents.set(key, {
        ...makeBlock("agent"), name: key.charAt(0).toUpperCase() + key.slice(1), role: key === "verifier" ? "checks the result on its own" : key === "planner" ? "plans, never edits" : "does the work",
        harness: normHarness(route.app || route.harness), model: clean(route.model), effort: clean(route.effort), permissionMode: normPermission(route.permissionMode),
      });
    }
    return agents.get(key).id;
  };
  const tasks = (job?.tasks || []).map(task => ({
    ...makeBlock("task"), key: String(task.id), title: clean(task.title), prompt: String(task.prompt || ""),
    agent: agentFor(task.routingProfile, task.route || job.routes?.[task.routingProfile]), needs: (task.needs || []).map(String), checks: [],
  }));
  return {
    kind: DOC_KIND, version: 1, sessionId, missionId: "", history: [],
    blocks: [
      { ...makeBlock("goal"), text: clean(job?.goal), folder: clean(job?.folder) },
      ...agents.values(),
      ...tasks,
      { ...makeBlock("checks"), items: (job?.acceptanceChecks || []).length ? [...job.acceptanceChecks] : [""] },
    ],
  };
}

/** Where a task stands, with the reason in plain words (the Night Shift reason text, cleaned). */
export function taskStatus(task) {
  if (!task) return null;
  const state = TASK_STATE[task.status] || TASK_STATE.waiting;
  let reason = clean(task.reason);
  if (reason === "Not started") reason = "";
  if (reason.startsWith("Waiting for prerequisites: ")) reason = `Starts after ${reason.slice(27)}`;
  return { ...state, status: task.status, reason };
}

/** The mission's phase for the header: what Paul can do now. */
export function missionControls(mission) {
  if (!mission) return { canStart: false, canPause: false, canStop: false, label: "Not saved" };
  const running = mission.status === "running";
  return {
    canStart: !running && mission.executionStatus !== "finished",
    startLabel: mission.status === "draft" ? "Start" : "Resume",
    canPause: running,
    canStop: running || mission.status === "paused",
    label: mission.status === "draft" ? "Saved, not started" : mission.status === "paused" ? "Paused" : mission.status === "stopped" ? "Stopped"
      : mission.executionStatus === "finished" ? "Evidence ready" : mission.executionStatus === "blocked" ? "Blocked" : running ? "Running" : "Waiting",
  };
}

/** Insert, move and remove blocks without mutating. */
export function insertBlock(blocks, index, block) {
  const next = [...blocks];
  next.splice(Math.max(0, Math.min(index, next.length)), 0, block);
  return next;
}
export function moveBlock(blocks, from, to) {
  if (from === to || from < 0 || from >= blocks.length) return blocks;
  const next = [...blocks];
  const [block] = next.splice(from, 1);
  next.splice(Math.max(0, Math.min(to, next.length)), 0, block);
  return next;
}
export function removeBlock(blocks, id) {
  const gone = blocks.find(block => block.id === id);
  return blocks.filter(block => block.id !== id).map(block => {
    if (gone?.type === "task" && block.type === "task") return { ...block, needs: (block.needs || []).filter(need => need !== gone.key) };
    if (gone?.type === "agent" && block.type === "task" && block.agent === id) return { ...block, agent: "" };
    return block;
  });
}

/** Slash-menu matches for what was typed after "/". */
export function matchBlockTypes(query) {
  const text = clean(query).toLowerCase();
  if (!text) return BLOCK_TYPES;
  return BLOCK_TYPES.filter(entry => entry.label.toLowerCase().includes(text) || entry.keys.some(key => key.startsWith(text)));
}

export const formatTokens = value => {
  const number = positive(value);
  if (number == null) return "";
  if (number >= 1e6) return `${(number / 1e6).toFixed(number % 1e6 ? 1 : 0)} M`;
  if (number >= 1e3) return `${(number / 1e3).toFixed(number % 1e3 ? 1 : 0)} k`;
  return String(number);
};
