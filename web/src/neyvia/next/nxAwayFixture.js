// Made-up lists for looking at the screen (`?fixtures=1&away=all|empty|morning|paused|long|stuck|held` under `vite dev`).
// Same shape as nightshift_summary_command. Never part of a build: nxNightShiftApi imports it only behind import.meta.env.DEV.

const now = Date.now();
const iso = minutes => new Date(now - minutes * 60000).toISOString();
const SHOP = "C:\\Users\\dev\\Projects\\orchard-shop", LETTER = "C:\\Users\\dev\\Projects\\newsletter";
const row = (id, title, status, extra = {}) => ({ id, title, prompt: extra.prompt || title, status, owner: "Neyvia", harness: "codex", model: "gpt-6.1-sol", effort: "", folder: SHOP, needs: [], permissionMode: "workspace-write", mode: "autonomous", armed: true, runId: null, evidence: null, reason: "", limits: {}, updatedAt: iso(300), ...extra });

const prices = row("prices", "Check every crate price against the supplier's list", "done", { runId: "r1", updatedAt: iso(190), completionEvidence: { type: "file", path: "reports/prices.md", contains: "All prices match" }, evidence: { type: "run", runId: "r1", sessionId: "s-claude-live", verified: true, evidence: { type: "file", path: `${SHOP}\\reports\\prices.md` } } });
const captions = row("captions", "Write a caption for each new product photo", "needs_review", { runId: "r2", harness: "claude-code", model: "claude-opus-5-5", updatedAt: iso(95), reason: "Outcome not verified" });
const stock = row("stock", "Make the stock count load faster", "blocked", { runId: "r3", updatedAt: iso(60), reason: "It needs the database password, which isn't in the project" });
const hours = row("hours", "Put the winter opening hours everywhere they appear", "running", { runId: "r4", updatedAt: iso(12), prompt: "Find every place that names our opening hours: the door notice, the website footer, the map listing text. Change them to the winter hours in hours.md. Leave everything else as it is." });
const letter = row("letter", "Draft the December letter", "waiting", { folder: LETTER, harness: "claude-code", model: "claude-opus-5-5", reason: "" });
const send = row("send", "Sort the reader questions by topic", "waiting", { folder: LETTER, needs: ["letter"], reason: "Waiting for prerequisites: letter" });
const photos = row("photos", "Shrink the photos on the shop page", "waiting", { mode: "night", reason: "" });
const sign = row("sign", "Choose the photo for the front page", "waiting", { owner: "Owner", harness: undefined, model: "", armed: false, reason: "Waiting on the owner" });
const held = [row("a", "Tidy the old price files", "waiting", { armed: false, reason: "Not started" }), row("b", "Find links that no longer open", "waiting", { armed: false, reason: "Not started" })];
const LONG = row("long", "Go through every page of the website and write down each sentence that still says we open in September, with the page it is on and what it should say now that we open in October, and then make the change on every page where the fix is only a date", "waiting", { folder: "C:\\Users\\dev\\Projects\\a-folder-with-a-very-long-name-that-somebody-once-typed" });

const SCENES = {
  empty: [], all: [prices, captions, stock, hours, letter, send, photos, sign], morning: [prices, captions, row("links", "Find links that no longer open", "done", { runId: "r5", updatedAt: iso(240), evidence: { type: "commit", hash: "a1b2c3d4e5f6", verified: true } }), stock],
  paused: [letter, send, photos], held: [...held, letter], stuck: [row("check", "Write the price report", "needs_review", { runId: "r6", completionEvidence: { type: "file", path: "reports/prices.md", contains: "All prices match" }, reason: "Completion evidence rejected: reports/prices.md doesn't contain the expected text" }), stock],
  long: [LONG, letter],
};
let take = "auto";
let ideas = [
  { id: "i1", status: "open", title: "Show the price per kilo", why: "Two customers asked for it in the shop's mail this week", brief: "Add the price per kilo under each box.", source: "agent" },
  { id: "i2", status: "open", title: "Warn when a crate count looks wrong", why: "Last Friday's count was ten times too high and nobody saw it", brief: "Compare a new count with last week's.", source: "agent" },
  { id: "i3", status: "open", title: "Remove the old price list", why: "Nothing reads it since the supplier's file", brief: "Delete prices-2025.csv.", source: "agent", autoEligible: true, layaHold: { why: "unreadable", at: null } },
  { id: "i4", status: "taken", takenBy: "you", title: "Back up the order book", why: "It had no copy", brief: "Copy it nightly.", task: { status: "done" } },
];
let tasks = null;
let paused = null;
const scene = () => new URLSearchParams(globalThis.location?.search || "").get("away") || "all";

export async function fixtureNightCall(action, payload = {}) {
  if (scene() === "gone") throw Object.assign(new Error("Failed to fetch"), { code: "network" });
  if (scene() === "slow") return new Promise(() => {});
  tasks ||= SCENES[scene()] || SCENES.all;
  paused ??= scene() === "paused";
  const change = (id, patch) => { tasks = tasks.map(task => (task.id === id ? { ...task, ...patch, updatedAt: new Date().toISOString() } : task)); return tasks.find(task => task.id === id); };
  switch (action) {
    case "summary": case "tasks": {
      const of = status => tasks.filter(task => task.status === status);
      return { tasks, counts: { running: of("running").length }, evidenceLinks: [], blocked: of("blocked"), needsReview: of("needs_review"), waitingOnPerson: tasks.filter(task => task.owner === "Owner"), usage: { reportedTokens: 412000, inputTokens: 240000, outputTokens: 31000, cachedInputTokens: 160000, complete: true, attempts: 4 }, perHarness: {}, elapsedSeconds: tasks.length ? 4200 : 0, night: { nightId: "n1", startedAt: iso(540) } };
    }
    case "resources": if ("paused" in payload) paused = payload.paused; return { paused, maxConcurrent: 2, perHarnessBudgets: {}, holdAtPlanPercent: 70, ...payload };
    case "recap": return { counts: {}, missions: [], tasks: [{ id: "prices", sessionId: "s-claude-live", lastMessage: "All 14 prices match the supplier's list. I wrote the comparison to reports/prices.md and left the page as it was.", files: ["reports/prices.md"] }, { id: "captions", sessionId: "s-codex-approve", lastMessage: "Nine captions written. Two photos show no product, so I left those without one and listed them at the end of captions.md.", files: ["captions.md"] }, { id: "stock", sessionId: "s-codex-approve" }, { id: "hours", sessionId: "s-claude-live" }] };
    case "create": { const task = row(`t${tasks.length + 1}`, payload.title || payload.prompt.slice(0, 100), "waiting", { ...payload, armed: false, reason: "Not started", updatedAt: new Date().toISOString() }); tasks = [...tasks, task]; return task; }
    case "start": for (const id of payload.ids) change(id, { armed: true, status: "waiting", reason: "" }); return { tasks };
    case "stop": return change(payload.id, { armed: false, status: "blocked", reason: "Stopped by owner" });
    case "block": return change(payload.id, { status: "blocked", reason: payload.reason });
    case "edit": return change(payload.id, { ...payload.patch, armed: false });
    case "tick": throw new Error("reports/prices.md doesn't contain “All prices match” yet.");
    case "scheduler": return { at: iso(0), lines: ["Memory: 9 GB free of 24", "Codex: 41% of this week used", "Claude Code: 62% of this week used"], waiting: [{ id: "photos", title: "Shrink the photos on the shop page", reason: "Starts at 23:00", seconds: 3000 }] };
    case "initiative": return { enabled: true, proposals: [] };
    case "colleagues": return { enabled: true, colleagues: scene() === "empty" ? [] : [
      ["Builder", "builds what is asked: implementation, small and complete, in this project's style", "claude-opus-5-5", ["Prices are kept in pence, never in pounds", "The shop page is checked on a phone first"]],
      ["Reviewer", "reviews changes and plans: finds real defects and risks, says what to change, edits nothing", "claude-opus-5-5", []],
      ["Designer", "designs interfaces and structure: layout, wording, visual and code shape", "claude-opus-5-5", ["The shop's green is for buttons only"]],
      ["Tester", "proves behaviour: runs the real thing, measures, reports what passed and failed with evidence", "claude-sonnet-5", []],
    ].map(([name, about, model, memory], at) => ({ name, about, harness: "claude-code", model, modelChoice: "auto", routed: { harness: "claude-code", model }, preferences: at ? "" : "Keep changes small.", memory: memory.map(text => ({ text, at: iso(900) })), enabled: at !== 3 })) };
    case "recipes": return scene() === "empty" ? { recipes: [], plans: [] } : payload.op === "candidates"
      ? { plans: [{ workId: "w1", goal: "Put the winter opening hours everywhere they appear", project: SHOP, workers: 3, reasons: [], saved: false }, { workId: "w2", goal: "Draft three covers for the December letter", project: LETTER, workers: 2, reasons: ["one helper didn't finish"], saved: false }] }
      : { recipes: [{ id: "rc1", name: "Season change", goal: "Change every page, notice and listing from the summer to the winter season.", fromProject: SHOP, workers: [{ role: "build", task: "Find every place that names the season, in the pages and the pictures." }, { role: "build", task: "Change them, one page at a time." }, { role: "review", task: "Open every page and read it once." }], reruns: [{ project: LETTER, status: "finished" }] }] };
    case "suggestions": {
      if (payload.op === "policy") take = payload.patch.take;
      if (["give", "dismiss", "ungive"].includes(payload.op)) ideas = ideas.map(idea => (idea.id === payload.id ? { ...idea, status: { give: "given", dismiss: "dismissed", ungive: "open" }[payload.op], givenAt: iso(0) } : idea));
      const of = status => ideas.filter(idea => idea.status === status);
      if (payload.op === "list") return { suggestions: of("open") };
      return { given: of("given"), auto: of("open").filter(idea => idea.autoEligible), taken: of("taken"), policy: { take, harness: "neyvia", permissionMode: "workspace-write" }, nightLive: true };
    }
    default: return {};
  }
}
