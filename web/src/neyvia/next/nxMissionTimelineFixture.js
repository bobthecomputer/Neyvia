// Development-only design states for the Mission timeline (`?fixtures=1` under `vite dev`). Same shapes as
// GET /api/ui/mission-timeline (plans/29-mission-timeline-api.md). Nothing here is bundled into a build:
// nxMissionTimelineApi imports it only behind `import.meta.env.DEV`.
//
// Three missions: the Parallel fixture's run (`parallel:orchard-4f2a`, running, an open conflict in src/crates.js,
// matching `&parallel=conflict`), a run ready for review with a protected "Finish into main", and a finished Mission
// plan with its settled summary line. So every mount can be looked at before the backend answers, an id the fixture
// does not know gets the scene for its kind (parallel → review, mission/conductor/night → done) under its own id; the
// fixture chat s-claude-live has a goal, every other chat has none (timeline null). `&timeline=review` swaps the
// Parallel fixture's run for the review scene.
// window.__nxTimelineFixture (dev only): `reads` counts reads; `resolve()` settles the conflict, so a bus event
// (__nxBus.emit("mission.timeline.changed", { missionId: "parallel:orchard-4f2a" }) with ?bus=mock) can be seen to refetch.

const now = Date.now();
const iso = minutesAgo => new Date(now - minutesAgo * 60000).toISOString();
const REPO = "D:\\NeyviaRuns\\29-PARALLEL\\repo";

const claude = { app: "claude", model: "claude-haiku-5-5", label: "" };
const codex = { app: "codex", model: "gpt-6.1-sol", label: "" };
const neyvia = { app: "neyvia", model: "", label: "Neyvia" };
const owner = { app: "owner", model: "", label: "You" };
const ev = (missionId, stage, minutes, kind, actor, summary, evidence = [], status = "done") => ({ missionId, at: iso(minutes), stage, kind, actor, summary, evidence, status });

function running(missionId = "parallel:orchard-4f2a", resolved = false) {
  const e = (...args) => ev(missionId, ...args);
  return {
    missionId, kind: "parallel", title: "Orchard app: Gala labels, crates numbered from 100, and a harvest log",
    state: resolved ? "running" : "attention",
    stages: [
      { id: "goal", label: "Goal received", status: "done", note: "3 tasks", events: [
        e("goal", 14, "plan", owner, "Split the goal into 3 tracks: labels, crates, harvest log", [{ kind: "log", ref: `.agent_control/parallel/orchard-4f2a.jsonl`, label: "Run log" }]),
      ] },
      { id: "work", label: "Work distributed", status: "done", note: "3 agents · 3 branches", events: [
        e("work", 13.6, "track.started", { ...claude, label: "labels" }, "Started labels on its own worktree", [{ kind: "chat", ref: "fx-labels", label: "labels chat" }]),
        e("work", 13.5, "track.started", { ...claude, label: "crates" }, "Started crates on its own worktree", [{ kind: "chat", ref: "fx-crates", label: "crates chat" }]),
        e("work", 13.4, "track.started", { ...codex, label: "harvest" }, "Started harvest log on its own worktree", [{ kind: "chat", ref: "fx-harvest", label: "harvest chat" }]),
        e("work", 9, "claim", { ...claude, label: "crates" }, "Claimed src/crates.js", [{ kind: "file", ref: `${REPO}\\src\\crates.js`, label: "src/crates.js" }], "info"),
        e("work", 6.4, "merge", neyvia, "Merged labels into the integration branch", [{ kind: "commit", ref: "b71e0c4a91", label: "b71e0c4" }]),
      ] },
      { id: "issue", label: "Issue detected", status: resolved ? "done" : "attention", note: resolved ? "1 conflict" : "1 conflict open", events: [
        e("issue", 4.2, "merge.conflict", neyvia, "crates conflicts with labels in src/crates.js", [{ kind: "file", ref: `${REPO}\\src\\crates.js`, label: "src/crates.js" }, { kind: "chat", ref: "fx-main", label: "Main agent" }], "attention"),
      ] },
      { id: "correction", label: "Correction verified", status: resolved ? "done" : "active", note: resolved ? "Check passed" : "Main agent resolving", events: resolved ? [
        e("correction", 0.6, "conflict.resolved", { ...claude, label: "Main agent" }, "Kept Gala and the 100 numbering in src/crates.js", [{ kind: "commit", ref: "5d3f9a8c20", label: "5d3f9a8" }]),
        e("correction", 0.3, "check.passed", neyvia, "node check.js passed: 3 files, 7 checks", [{ kind: "receipt", ref: "gate-orchard-4f2a-2", label: "Check receipt" }]),
      ] : [
        e("correction", 1.2, "resolving", { ...claude, label: "Main agent" }, "Resolving src/crates.js: keeping Gala and the 100 numbering", [{ kind: "chat", ref: "fx-main", label: "Main agent" }], "info"),
      ] },
      { id: "review", label: "Ready for review", status: "pending", note: "", events: [] },
    ],
    actors: [{ ...claude, label: "Main agent" }, { ...claude, label: "labels" }, { ...claude, label: "crates" }, { ...codex, label: "harvest" }],
    counts: { agents: 4, issues: 1, fixed: resolved ? 1 : 0, open: resolved ? 0 : 1, checksPassed: resolved ? 1 : 0, checksFailed: 0 },
    summary: "", actions: [], links: [], updatedAt: iso(resolved ? 0.3 : 1.2), builtMs: 41,
  };
}

function review(missionId = "parallel:orchard-31c9") {
  const e = (...args) => ev(missionId, ...args);
  const run = missionId.split(":")[1];
  return {
    missionId, kind: "parallel", title: "Orchard app: add a crate weight column",
    state: "review",
    stages: [
      { id: "goal", label: "Goal received", status: "done", note: "2 tasks", events: [e("goal", 52, "plan", owner, "Split the goal into 2 tracks: weights, export")] },
      { id: "work", label: "Work distributed", status: "done", note: "3 agents · 2 branches", events: [
        e("work", 51, "track.started", { ...claude, label: "weights" }, "Started weights on its own worktree"),
        e("work", 51, "track.started", { ...codex, label: "export" }, "Started export on its own worktree"),
      ] },
      { id: "issue", label: "Issue detected", status: "done", note: "Held back 1× by checks", events: [
        e("issue", 30, "stop.gate.hold", { ...claude, label: "weights" }, "Held back 1× by checks: weight column missing from the CSV export", [{ kind: "receipt", ref: "stop-gate-31c9-1", label: "Stop gate receipt" }], "attention"),
      ] },
      { id: "correction", label: "Correction verified", status: "done", note: "Check passed", events: [
        e("correction", 22, "gate.pass", { ...claude, label: "weights" }, "Added the column to the export; the check now passes", [{ kind: "commit", ref: "a41c2e9", label: "a41c2e9" }, { kind: "receipt", ref: "stop-gate-31c9-2", label: "Stop gate pass" }]),
      ] },
      { id: "review", label: "Ready for review", status: "active", note: "Finish into main waits for you", events: [
        e("review", 18, "checks.passed", neyvia, "Integration checks passed: 4 checks", [{ kind: "receipt", ref: "gate-31c9", label: "Check receipt" }]),
      ] },
    ],
    actors: [{ ...claude, label: "Main agent" }, { ...claude, label: "weights" }, { ...codex, label: "export" }],
    counts: { agents: 3, issues: 1, fixed: 1, open: 0, checksPassed: 5, checksFailed: 1 },
    summary: "3 agents · 1 issue fixed · 5 checks passed · ready for review",
    actions: [{ id: `finish:${run}`, label: "Finish into main", kind: "parallel.finish", protected: true, request: { path: "/api/ui/parallel", body: { operation: "finish", run, approved: true } } }],
    links: [], updatedAt: iso(18), builtMs: 37,
  };
}

function done(missionId = "mission:m-harvest-docs", title = "Write the harvest log help page and screenshots") {
  const e = (...args) => ev(missionId, ...args);
  return {
    missionId, kind: missionId.split(":")[0], title,
    state: "done",
    stages: [
      { id: "goal", label: "Goal received", status: "done", note: "4 tasks", events: [e("goal", 400, "plan", owner, "4 tasks planned and approved")] },
      { id: "work", label: "Work distributed", status: "done", note: "4 agents", events: [
        e("work", 398, "task.started", { ...claude, label: "Draft" }, "Drafted the help page", [{ kind: "file", ref: "C:\\Users\\dev\\Projects\\orchard\\docs\\harvest-log.md", label: "docs/harvest-log.md" }]),
        e("work", 396, "task.started", { ...codex, label: "Screens" }, "Captured 3 screenshots", [{ kind: "file", ref: "C:\\Users\\dev\\Projects\\orchard\\docs\\img\\harvest-1.png", label: "harvest-1.png" }]),
        e("work", 380, "task.started", { app: "laya", model: "", label: "LAYA" }, "Checked the page on a phone-sized window"),
      ] },
      { id: "issue", label: "Issue detected", status: "done", note: "1 failed check", events: [
        e("issue", 360, "check.failed", neyvia, "Link check failed: 1 broken link to the crate list", [{ kind: "receipt", ref: "cl-docs-links-1", label: "Observer receipt" }], "attention"),
      ] },
      { id: "correction", label: "Correction verified", status: "done", note: "Link check passes", events: [
        e("correction", 350, "check.passed", { ...claude, label: "Draft" }, "Fixed the link; the link check passes", [{ kind: "commit", ref: "c92a6e1", label: "c92a6e1" }, { kind: "receipt", ref: "cl-docs-links-2", label: "Observer receipt" }]),
      ] },
      { id: "review", label: "Ready for review", status: "done", note: "Reviewed", events: [
        e("review", 340, "brief", neyvia, "Evidence collected in the morning brief", [{ kind: "brief", ref: "night:n-1010", label: "Morning brief" }]),
      ] },
    ],
    actors: [{ ...claude, label: "Draft" }, { ...codex, label: "Screens" }, { app: "laya", model: "", label: "LAYA" }, neyvia],
    counts: { agents: 4, issues: 1, fixed: 1, open: 0, checksPassed: 6, checksFailed: 1 },
    summary: "4 agents · 1 issue fixed · 6 checks passed · ready for review",
    actions: [], links: [], updatedAt: iso(340), builtMs: 29,
  };
}

// `&timeline=review` shows the Parallel fixture's run as ready for review (summary line, protected Finish into main).
const state = { reads: 0, resolved: false, finished: false, scene: new URLSearchParams(globalThis.location?.search || "").get("timeline") || "" };

function lookup(missionId) {
  const kind = missionId.split(":")[0];
  if (missionId === "parallel:orchard-4f2a") return state.scene === "review" ? review(missionId) : running(missionId, state.resolved);
  if (missionId === "parallel:orchard-31c9") return state.finished ? { ...review(missionId), state: "done", actions: [] } : review(missionId);
  if (missionId === "mission:m-harvest-docs") return done(missionId);
  if (kind === "parallel") return review(missionId);
  if (kind === "night") return done(missionId, "Night of 10 Oct: docs, screenshots and a link check");
  if (["mission", "conductor"].includes(kind)) return done(missionId);
  return null;
}

/** GET /api/ui/mission-timeline?<query> */
export function fixtureTimelineRead(query) {
  state.reads += 1;
  const params = new URLSearchParams(query || "");
  if (params.has("chat")) {
    const chat = params.get("chat");
    if (chat !== "s-claude-live") return { ok: true, timeline: null };
    return { ok: true, timeline: { ...running(`chat:${chat}`, state.resolved), kind: "chat", links: ["parallel:orchard-4f2a"] } };
  }
  if (params.has("mission")) return { ok: true, timeline: lookup(params.get("mission")) };
  const all = [running(undefined, state.resolved), review(), done()];
  const kind = params.get("kind");
  const rows = all.filter(row => !kind || row.kind === kind).map(({ missionId, kind: k, title, state: s, summary, updatedAt }) => ({ missionId, kind: k, title, state: s, summary, updatedAt }));
  return { ok: true, missions: rows.slice(0, Number(params.get("limit")) || rows.length) };
}

if (globalThis.window) {
  globalThis.window.__nxTimelineFixture = {
    get reads() { return state.reads; },
    resolve: () => { state.resolved = true; },
    finished: () => { state.finished = true; },
  };
}
