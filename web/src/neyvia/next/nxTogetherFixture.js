// Made-up teams for looking at the screen (`?fixtures=1&work=all|empty|planning|ready|working|needs|paused|finished|failed|long`
// under `vite dev`). Same shapes as conductor_list_command and GET /api/ui/missions. Never part of a build: nxTogetherApi
// imports it only behind import.meta.env.DEV.

const now = Date.now();
const iso = minutes => new Date(now - minutes * 60000).toISOString();
const FOLDER = "C:\\Users\\dev\\Projects\\orchard-shop";
const builder = { app: "codex", model: "gpt-6.1-sol", effort: "medium", permissionMode: "auto" };
const checker = { app: "claude-code", model: "claude-opus-5-5", effort: "medium", permissionMode: "plan" };
const planner = { app: "neyvia", model: "neyvia-agent|openai-codex|gpt-6.1-sol", effort: "medium", permissionMode: "read-only" };
const GOAL = "The shop page sells apples by the crate, with prices that match the supplier list";
const CHECKS = ["Every price on the page matches suppliers.csv", "The page reads well on a phone"];
const LONG = "Ship the autumn opening: a notice for the door with the new hours, a post for the website that says the same thing, a price list for every crate we sell this season checked against the supplier's file, and a short message for people who asked to be told when we open again, all in our own words and none of them longer than it needs to be";

const receipt = (sessionId, reply, tokens, minutes) => ({ state: "completed", sessionId, runId: `fx-run-${sessionId}`, reply, usage: { totalTokens: tokens }, durationMs: minutes * 60000 });
const task = (id, title, prompt, extra = {}) => ({ id, title, prompt, needs: [], routingProfile: "executor", route: builder, status: "waiting", ...extra });
const tasks = {
  prices: extra => task("prices", "Copy the prices from the supplier list", "Read suppliers.csv and write prices.json with one entry per crate. Change nothing else.", extra),
  page: extra => task("page", "Build the shop page", "Write shop.html from prices.json: one card per crate with its name, weight and price.", { needs: ["prices"], ...extra }),
  phone: extra => task("phone", "Make it read well on a phone", "Check shop.html at 375 px and fix what doesn't fit.", { needs: ["page"], ...extra }),
  check: extra => task("check", "Check every price and the phone view", "Compare every price on the page with suppliers.csv yourself.", { needs: ["phone"], routingProfile: "verifier", route: checker, ...extra }),
};

const SCENES = {
  planning: {},
  ready: { tasks: [tasks.prices(), tasks.page(), tasks.phone(), tasks.check()] },
  working: { tasks: [
    tasks.prices({ status: "completed", receipt: receipt("s-claude-live", "prices.json has 14 crates. Two had no price in the list; I left them out and named them in the file.", 41200, 4) }),
    tasks.page({ status: "running", runId: "fx-run-page", sessionId: "s-codex-approve" }), tasks.phone(), tasks.check()] },
  needs: { phase: "running", tasks: [
    tasks.prices({ status: "completed", receipt: receipt("s-claude-live", "prices.json has 14 crates.", 41200, 4) }),
    tasks.page({ status: "running", runId: "fx-run-page", sessionId: "s-codex-approve", pendingRequest: { requestId: "fx-ask", title: "Run a command", detail: "npm install sharp\nin C:\\Users\\dev\\Projects\\orchard-shop" } }), tasks.phone(), tasks.check()] },
  paused: { tasks: [tasks.prices({ status: "completed", receipt: receipt("s-claude-live", "prices.json has 14 crates.", 41200, 4) }), tasks.page(), tasks.phone(), tasks.check()] },
  finished: { phase: "completed", status: "completed", tasks: [
    tasks.prices({ status: "completed", receipt: receipt("s-claude-live", "prices.json has 14 crates.", 41200, 4) }),
    tasks.page({ status: "completed", receipt: receipt("s-codex-approve", "shop.html shows 14 crates with name, weight and price.", 96500, 11) }),
    tasks.phone({ status: "completed", receipt: receipt("s-claude-live", "The cards stack under 480 px and nothing scrolls sideways.", 38800, 5) }),
    tasks.check({ status: "completed", receipt: receipt("s-claude-live", "All 14 prices match.", 22100, 3), verification: { passed: true, checks: [{ check: CHECKS[0], passed: true, evidence: "14 of 14 prices match suppliers.csv" }, { check: CHECKS[1], passed: true, evidence: "No sideways scroll at 375 px" }] } })] },
  failed: { status: "failed", error: "The check failed: two prices don't match the supplier list.", tasks: [
    tasks.prices({ status: "completed", receipt: receipt("s-claude-live", "prices.json has 14 crates.", 41200, 4) }),
    tasks.page({ status: "failed", error: "shop.html still shows last year's price for Elstar and Boskoop.", runId: "fx-run-page", sessionId: "s-codex-approve" }), tasks.phone(), tasks.check()] },
};

export function fixtureJob(name, intent = {}) {
  const at = SCENES[name] || {};
  const conductor = { phase: at.phase || (name === "working" ? "running" : name), goal: intent.goal || GOAL, folder: intent.folder || FOLDER, acceptanceChecks: CHECKS, tasks: at.tasks || [], receipts: (at.tasks || []).map(row => row.receipt).filter(Boolean), routes: { planner, executor: builder, verifier: checker }, startedAt: iso(20) };
  return { id: intent.id || `fx-${name}`, status: at.status || "running", createdAt: iso(name === "planning" ? 0.2 : 20), updatedAt: iso(name === "finished" ? 90 : 0.2), pid: 4200, error: at.error || null, conductor, request: { intent: { goal: conductor.goal, folder: conductor.folder, acceptanceChecks: CHECKS }, routes: conductor.routes } };
}

const mission = (id, status, goal, states, extra = {}) => ({
  id, goal, folder: "C:\\Users\\dev\\Projects\\newsletter", status, acceptance: "pending", acceptanceChecks: ["The letter is one page", "Every link opens"], budget: {}, createdAt: iso(2900), updatedAt: iso(2880),
  executionStatus: states.every(state => state === "done") ? "finished" : states.includes("running") ? "running" : "waiting",
  tasks: states.map((state, index) => ({ id: `${id}:t${index + 1}`, title: ["Collect this month's news", "Write the letter", "Try to prove it wrong"][index], prompt: ["Read notes/ and list what happened.", "Write letter.md, one page, in our own words.", "Open every link and check every date."][index], harness: index === 2 ? "claude-code" : "codex", model: index === 2 ? "claude-sonnet-5" : "gpt-6.1-sol", permissionMode: index === 2 ? "read-only" : "workspace", needs: index ? [`${id}:t${index}`] : [], status: state, armed: state === "running", runId: state === "done" || state === "running" ? `fx-run-${index}` : null, reason: "", updatedAt: iso(2880) })), ...extra,
});

let live = null;
export function fixtureTeams(name) {
  if (name === "gone") throw new Error("Failed to fetch");
  if (name === "slow") return { missions: new Promise(() => {}), jobs: new Promise(() => {}), runs: new Promise(() => {}) };
  if (live) return live;
  const only = (...names) => ({ missions: [], jobs: names.map(item => fixtureJob(item)), runs: [] });
  if (name === "empty") live = { missions: [], jobs: [], runs: [] };
  else if (name === "long") live = { missions: [], jobs: [fixtureJob("working", { goal: LONG, folder: "C:\\Users\\dev\\Projects\\a-folder-with-a-very-long-name-that-somebody-once-typed" })], runs: [] };
  else if (name === "plan") live = { missions: [mission("letter", "draft", "The December letter is ready to send", ["waiting", "waiting", "waiting"])], jobs: [], runs: [] };
  else if (name === "all") live = {
    missions: [mission("letter", "paused", "The December letter is ready to send", ["done", "waiting", "waiting"]), mission("photos", "running", "Every product photo has a caption", ["done", "done", "done"], { status: "accepted", acceptance: "accepted" })],
    jobs: [fixtureJob("ready", { id: "fx-a", goal: "The opening hours say the same thing everywhere" }), fixtureJob("working"), fixtureJob("failed", { id: "fx-b", goal: "The stock count loads in under a second" })], runs: [],
  };
  else live = only(name);
  return live;
}

export async function fixtureTell(team, action, fields) {
  await new Promise(resolve => setTimeout(resolve, 350));
  const id = team.id.slice(team.id.indexOf(":") + 1);
  const step = { start: "working", resume: "working", pause: "paused", stop: "stopped", answer: "working" }[action];
  live = { ...live,
    jobs: live.jobs.map(job => (job.id !== id ? job : step === "stopped" ? { ...job, status: "cancelled", conductor: { ...job.conductor, phase: "stopped" } } : { ...fixtureJob(step, { id, goal: job.conductor.goal, folder: job.conductor.folder }) })),
    missions: live.missions.map(row => (row.id !== id ? row : { ...row, status: step === "working" ? "running" : step, tasks: row.tasks.map((item, index) => (step === "working" && item.status !== "done" && index === row.tasks.findIndex(other => other.status !== "done") ? { ...item, status: "running", runId: "fx-run-x" } : item)) })),
  };
  return fields;
}

export const fixtureMatrix = () => ({
  profiles: query("routes") === "none" ? {} : { planner, executor: builder, verifier: checker },
  runtimes: [
    { id: "neyvia", connected: true, options: { models: [{ id: "neyvia-agent|openai-codex|gpt-6.1-sol", label: "GPT-6.1 Sol", default: true, efforts: ["low", "medium", "high"] }], permissionModes: [{ id: "read-only", label: "Read only" }, { id: "workspace", label: "Edit the folder" }, { id: "full-access", label: "Full access" }] } },
    { id: "codex", connected: true, options: { models: [{ id: "gpt-6.1-sol", label: "GPT-6.1 Sol", default: true, efforts: ["low", "medium", "high"] }], permissionModes: [{ id: "ask", label: "Ask" }, { id: "auto", label: "Auto" }, { id: "full", label: "Full access" }] } },
    { id: "claude-code", connected: true, options: { models: [{ id: "claude-opus-5-5", label: "Opus 5.5", default: true }], permissionModes: [{ id: "acceptEdits", label: "Accept edits" }, { id: "plan", label: "Plan" }] } },
  ],
});
const query = name => new URLSearchParams(globalThis.location?.search || "").get(name);
