import assert from "node:assert/strict";
import test from "node:test";

import { DEFAULT_CLEANUP, buildTree, kindOf, placeSession, shouldOfferTidy, staleCandidates } from "./nxSidebarModel.js";
import { initialOsState, reduceUiAction, withOverrides } from "./nxOsStore.js";
import { parseNewChat, searchLauncher } from "./nxLauncherModel.js";

const NOW = Date.parse("2026-10-01T02:00:00Z");
const ago = days => new Date(NOW - days * 86400000).toISOString();
const row = (id, cwd, extra = {}) => ({ id, cwd, title: id, updated_at: ago(0.1), status: "idle", ...extra });

test("Codex dated folders, generated images and temp dirs go to No folder", () => {
  assert.equal(placeSession(row("a", "C:\\Users\\sam\\Documents\\Codex\\2026-09-29\\logo-ideas")).group, "nofolder");
  assert.equal(placeSession(row("b", "C:\\Users\\sam\\.codex\\generated_images\\7f3a")).group, "nofolder");
  assert.equal(placeSession(row("c", "C:\\Users\\sam\\AppData\\Local\\Temp\\x")).group, "nofolder");
  assert.equal(placeSession(row("d", "C:\\Users\\sam\\Projects\\Neyvia-next\\.sandbox-scratch")).group, "nofolder");
  assert.equal(placeSession(row("e", "C:\\Users\\sam")).group, "nofolder");
  assert.equal(placeSession(row("e2", "C:/Users/sam")).group, "nofolder");
  // Seen in the real list on 1 Oct: Claude scratch workspaces, Neyvia's read-only chat copies and proof folders.
  assert.equal(placeSession(row("h", "C:\\Users\\sam\\AppData\\Roaming\\Claude\\scratch-workspaces\\9175\\8ae6\\scratch-2026-09-30-88a2d8")).group, "nofolder");
  assert.equal(placeSession(row("i", "C:/Users/sam/Projects/Neyvia/.agent_control/read_only_workspaces/neyvia-readonly-8ab4m7xr/workspace")).group, "nofolder");
  assert.equal(placeSession(row("j", "C:/Users/sam/AppData/Local/Neyvia/read-only-chat/ff89/.agent_control/read_only_workspaces/x/workspace")).group, "nofolder");
  assert.equal(placeSession(row("k", "C:/Users/sam/Projects/vibe-coding-platform/.agent_control/nas_pull/20260811/editable-source-complete")).group, "nofolder");
  assert.equal(placeSession(row("l", "C:\\Users\\sam\\Documents\\Codex\\2026-09-20\\laya\\outputs\\laya-improvement-kit")).group, "nofolder");
  // A Codex worktree joins its project by name.
  assert.equal(placeSession(row("m", "C:\\Users\\sam\\.codex\\worktrees\\adbc\\vibe-coding-platform", { project: "vibe-coding-platform", project_known: true })).project, "vibe-coding-platform");
  const project = placeSession(row("f", "C:\\Users\\sam\\Projects\\dictation", { project: "dictation", project_known: true }));
  assert.deepEqual([project.group, project.project], ["project", "dictation"]);
  assert.equal(placeSession(row("unknown", "C:\\unknown\\dictation", { project: "dictation" })).group, "nofolder");
  // A git repo in the home folder is still a project.
  assert.equal(placeSession(row("g", "C:\\Users\\sam", { git_branch: "main" })).group, "project");
});

test("No folder sub-groups: images, quick, other, as the PC read them from the chat", () => {
  for (const kind of ["images", "quick", "other"]) assert.equal(kindOf(row("a", "", { sidebar: { kind } })), kind);
  // Not read yet, or something this window does not know: never guessed from the folder, the title or a count.
  assert.equal(kindOf(row("b", "C:\\Users\\p\\.codex\\generated_images\\1", { title: "Make a logo for the app", turn_count: 2 })), "other");
  assert.equal(kindOf(row("c", "", { sidebar: { kind: "video" } })), "other");
});

test("the tree puts needs-you first, pinned next, empty new projects as branches, and hides archived", () => {
  const sessions = [
    row("run", "C:\\P\\Projects\\sero", { project: "sero", project_known: true, status: "working" }),
    row("ask", "C:\\P\\Projects\\sero", { project: "sero", status: "waiting_approval", attention: { relevant: true, kind: "approval" } }),
    row("answered", "C:\\P\\Projects\\sero", { project: "sero", project_known: true, status: "waiting_approval", attention: { relevant: false } }),
    row("pin", "C:\\P\\Projects\\sero", { project: "sero", pinned: true }),
    row("gone", "C:\\P\\Projects\\sero", { project: "sero", archived: true }),
    row("img", "C:\\P\\.codex\\generated_images\\1", { sidebar: { kind: "images" } }),
  ];
  const tree = buildTree(sessions, { projects: [{ name: "chronos", path: "C:\\P\\Projects\\chronos" }], now: NOW });
  assert.deepEqual(tree.needsYou.map(leaf => leaf.session.id), ["ask"]);
  assert.deepEqual(tree.pinned.map(leaf => leaf.session.id), ["pin"]);
  assert.deepEqual(tree.projects.map(branch => branch.name), ["sero", "chronos"]);
  assert.deepEqual(tree.projects[0].sessions.map(leaf => [leaf.session.id, leaf.state]).sort(), [["answered", "ok"], ["run", "running"]]);
  assert.equal(tree.noFolder.images.length, 1);
  assert.equal(tree.total, 5);
});

test("cleanup: 7 days for No folder, 30 for projects; never pinned, needs you or running", () => {
  const sessions = [
    row("nf-old", "C:\\P\\Documents\\Codex\\2026-09-01\\x", { updated_at: ago(8) }),
    row("nf-new", "C:\\P\\Documents\\Codex\\2026-09-28\\y", { updated_at: ago(6) }),
    row("p-old", "C:\\P\\Projects\\a", { updated_at: ago(31) }),
    row("p-mid", "C:\\P\\Projects\\a", { updated_at: ago(20) }),
    row("pinned", "C:\\P\\Projects\\a", { updated_at: ago(90), pinned: true }),
    row("running", "C:\\P\\Projects\\a", { updated_at: ago(90), status: "working" }),
    row("asks", "C:\\P\\Projects\\a", { updated_at: ago(90), status: "waiting_input" }),
    row("dirty", "C:\\P\\Projects\\a", { updated_at: ago(90), has_uncommitted: true }),
    row("jobs", "C:\\P\\Projects\\a", { updated_at: ago(90), has_running_jobs: true }),
  ].map(session => ({ project_known: session.cwd.includes("\\Projects\\"),
    cleanup_safety: { status: "observed" }, has_uncommitted: false, has_running_jobs: false, ...session }));
  sessions.push(row("unknown-safety", "C:\\P\\Projects\\a", { updated_at: ago(90), project_known: true }));
  assert.deepEqual(staleCandidates(sessions, DEFAULT_CLEANUP, NOW).map(s => s.id).sort(), ["nf-old", "p-old"]);
  assert.deepEqual(staleCandidates(sessions, { ...DEFAULT_CLEANUP, projectDays: 10 }, NOW).map(s => s.id).sort(), ["nf-old", "p-mid", "p-old"]);
  assert.equal(shouldOfferTidy(12, 2, DEFAULT_CLEANUP), false);
  assert.equal(shouldOfferTidy(40, 2, DEFAULT_CLEANUP), true);
  assert.equal(shouldOfferTidy(12, 10, DEFAULT_CLEANUP), true);
});

test("every contract action reduces; malformed payloads throw so the ack reports them", () => {
  let state = initialOsState();
  state = reduceUiAction(state, "pane.show", { kind: "diff", target: "src/app.py" });
  assert.deepEqual(state.stage, { type: "pane", kind: "diff", target: "src/app.py" });
  state = reduceUiAction(state, "project.created", { name: "chronos", path: "C:\\P\\chronos" });
  state = reduceUiAction(state, "session.moved", { id: "s1", project: "C:\\P\\chronos" });
  state = reduceUiAction(state, "session.renamed", { id: "s1", title: "Renamed" });
  state = reduceUiAction(state, "session.pinned", { id: "s1", pinned: true });
  state = reduceUiAction(state, "session.archived", { id: "s2" });
  state = reduceUiAction(state, "session.created", { id: "s3", app: "codex", folder: "C:\\P\\chronos" });
  state = reduceUiAction(state, "view.layout", { level: "grove" });
  state = reduceUiAction(state, "notify", { message: "Hi", level: "warning", approvalId: "ab" });
  state = reduceUiAction(state, "nightshift.task.updated", { id: "T07", status: "done", evidence: "abc123" });
  assert.equal(state.density, "grove");
  assert.equal(state.nightshift.T07.evidence, "abc123");
  assert.equal(state.created.s3.cwd, "C:\\P\\chronos");
  assert.equal(state.notices.at(-1).approvalId, "ab");
  const moved = withOverrides({ id: "s1", title: "Old" }, state.overrides, state.projects);
  assert.deepEqual([moved.title, moved.pinned, moved.projectOverride.name], ["Renamed", true, "chronos"]);
  assert.equal(placeSession(moved).project, "chronos");
  assert.equal(placeSession(withOverrides({ id: "x", cwd: "C:\\P\\Projects\\a" }, { x: { project: null } }, {})).group, "nofolder");
  assert.equal(withOverrides({ id: "s2" }, state.overrides, state.projects).archived, true);
  for (const [action, payload] of [["pane.show", { kind: "nope" }], ["view.layout", { level: "max" }], ["session.renamed", { id: "a" }], ["nightshift.task.updated", { id: "a", status: "later" }], ["bogus", {}]]) {
    assert.throws(() => reduceUiAction(state, action, payload), undefined, action);
  }
});

test("launcher: new-chat phrases, apps, coming apps and chats rank sensibly", () => {
  assert.deepEqual(parseNewChat("new opencode chat in dictation"), { app: "opencode", project: "dictation" });
  assert.deepEqual(parseNewChat("new claude code chat"), { app: "claude-code", project: null });
  assert.equal(parseNewChat("newsletter"), null);
  const suites = [{ id: "documents", name: "Documents", description: "", apps: [{ id: "pdf", name: "PDF viewer", status: "ready" }, { id: "latex", name: "LaTeX", status: "coming" }] }];
  const projects = [{ name: "dictation-workbench", path: "C:\\P\\dictation-workbench" }];
  const chats = [{ id: "c1", title: "Fix the PDF export", project: "sero" }];
  const newChat = searchLauncher("new codex chat in dictation", { suites, projects, chats })[0];
  assert.equal(newChat.title, "New Codex chat in dictation-workbench");
  assert.equal(newChat.payload.folder.path, "C:\\P\\dictation-workbench");
  const opencode = searchLauncher("new opencode chat in dictation", { suites, projects, chats })[0];
  assert.deepEqual([opencode.disabled, opencode.title], [false, "New OpenCode chat in dictation-workbench"]);
  assert.equal(searchLauncher("new gemini chat", { suites, projects, chats }).some(result => result.payload?.type === "new-chat"), false, "an agent that can't be started is not offered");
  const pdf = searchLauncher("pdf", { suites, projects, chats });
  assert.equal(pdf[0].key, "app:pdf");
  assert.ok(pdf.some(result => result.key === "chat:c1"));
  assert.equal(searchLauncher("latex", { suites })[0].disabled, true);
});

test("pdf commands: open starts the app, the rest need it open, bad payloads are refused", () => {
  let state = initialOsState();
  assert.throws(() => reduceUiAction(state, "pdf.goto", { page: 2 }), /not open/);
  state = reduceUiAction(state, "pdf.open", { source: "C:\\docs\\a.pdf", page: 3 });
  assert.deepEqual(state.stage, { type: "app", app: "pdf", suite: "documents", target: "C:\\docs\\a.pdf" });
  state = reduceUiAction(state, "pdf.goto", { page: 2 });
  state = reduceUiAction(state, "pdf.zoom", { scale: "fit-width" });
  state = reduceUiAction(state, "pdf.search", { query: "manual" });
  state = reduceUiAction(state, "pdf.highlight", { page: 1, text: "same state" });
  assert.deepEqual(state.inbox.map(entry => entry.action), ["pdf.open", "pdf.goto", "pdf.zoom", "pdf.search", "pdf.highlight"]);
  for (const [action, payload] of [["pdf.goto", { page: 0 }], ["pdf.zoom", { scale: 9 }], ["pdf.search", {}], ["pdf.highlight", { page: 1 }], ["pdf.open", {}]]) {
    assert.throws(() => reduceUiAction(state, action, payload), undefined, action);
  }
});
