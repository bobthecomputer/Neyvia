#!/usr/bin/env node
import { openWindow, placeWindow, syncStage } from "../web/src/neyvia/next/nxPlacementModel.js";
import { confirmedAnswer } from "../web/src/neyvia/next/nxAnswerReceiptsModel.js";
import { filterItems, storeSuite } from "../web/src/neyvia/neyviaSourceStoreModel.js";
import { normalizedRegion } from "../web/src/neyvia/next/useWatchRegion.js";
import { belongsToChat, framePair, historyItems } from "../web/src/neyvia/next/nxHistoryModel.js";
import { prettyModel } from "../web/src/neyvia/next/nxModelLabel.js";
import { calmPreferences, checkCalmPreferences } from "../web/src/neyvia/next/nxCalmPreferencesModel.js";
import { snapPanelWidth, checkPanelWidth, chatPanelTabs, sidebarShouldHide, checkSidebarSpace } from "../web/src/neyvia/next/nxPanelModel.js";
import { runSummary, checkRunSummary } from "../web/src/neyvia/next/nxRunChipModel.js";
import { calmLanes, checkCalmLanes } from "../web/src/neyvia/next/nxCalmSidebarModel.js";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { initialOsState, reduceUiAction, withOverrides, settingsWindows } from "../web/src/neyvia/next/nxOsStore.js";
import { buildTree, kindOf, placeSession, agentSummary, staleCandidates, shouldOfferTidy, DEFAULT_CLEANUP } from "../web/src/neyvia/next/nxSidebarModel.js";
import { searchLauncher, parseNewChat } from "../web/src/neyvia/next/nxLauncherModel.js";
import { checkSidebar, checkInitial, checkUiAction, checkOverrides, checkLauncher, checkNewChat } from "../web/src/neyvia/next/nxProofsEShellContracts.js";
import { sessionForRun, steerUntilReady } from "../web/src/neyvia/next/nxTurnControl.js";
import { searchLeaves } from "../web/src/neyvia/next/nxCalmSidebarModel.js";
import { visibleTranscriptItems } from "../web/src/neyvia/next/nxTransparencyModel.js";
import { visibleUserText, presentSession, providerError, orderLiveItem } from "../web/src/neyvia/next/nxChatPresentation.js";
import { attentionInbox } from "../web/src/neyvia/next/nxNotificationsModel.js";
import { ModelContractError } from "../web/src/neyvia/next/nxModelContracts.js";
import { orderChats, understandCommand } from "../web/src/neyvia/next/nxCommandModel.js";
import { checkCommand } from "../web/src/neyvia/next/nxCommandContracts.js";

const repository = fileURLToPath(new URL("../", import.meta.url));
export async function runProofsEShell({ root = resolve(repository, ".agent_control/proofs-e/shell") } = {}) {
  const started = performance.now(), failures = [], procedures = [], observers = [], witnesses = new Map();
  const manual = JSON.parse(await readFile(resolve(repository, "config/proofs/proofs-e-shell.json"), "utf8"));
  const require = (okay, message) => { if (!okay) throw new Error(message); };
  const procedure = (id, execute) => { try { const calls = execute(); procedures.push({ id, status: "passed", calls }); } catch (error) { failures.push({ id, error: error.message }); procedures.push({ id, status: "failed", error: error.message }); } };
  const witness = (name, execute, corrupt) => witnesses.set(name, { execute, corrupt });
  const now = Date.now(), ago = days => new Date(now - days * 86400000).toISOString();
  const row = (id, cwd, extra = {}) => ({ id, cwd, title: id, updated_at: ago(0.1), status: "idle", ...extra });
  procedure("shell.open-from-fullscreen", () => {
    const notes = { type: "app", app: "notes" }, files = { type: "app", app: "files" };
    let windows = placeWindow(openWindow([], notes), "app:notes", "full");
    windows = syncStage(windows, null, files);
    require(!windows.some(win => win.placement === "full"), "The previous full-screen app covers the new one");
    require(windows.find(win => win.id === "app:notes")?.placement === "bubble" && windows.find(win => win.id === "app:files")?.placement === "side", "Navigation lost the parked app or the selected app");
    windows = syncStage(windows, files, { type: "pane", kind: "mission", target: "nightshift" });
    require(!windows.some(win => win.placement === "side") && windows.some(win => win.desc.kind === "mission" && win.placement === "main"), "A side app covers the selected pane on a phone");
    require(windows.some(win => win.id === "app:files" && win.placement === "bubble"), "Pane navigation lost the app tab");
    return 4;
  });
  procedure("shell.settings-above-apps", () => {
    const app = { id: "app:notes", desc: { type: "app", app: "notes" }, placement: "side", back: null, peek: false, x: 1, y: .3, tabbed: true };
    const next = settingsWindows([app], "look");
    require(next.find(win => win.id === app.id)?.placement === "bubble" && !next.find(win => win.id === app.id)?.peek, "An app still covers Settings");
    require(next.find(win => win.placement === "main")?.desc.kind === "settings" && next.length === 2, "Settings lost a parked app or did not open");
    return 2;
  });
  procedure("shell.saved-theme-replay", () => {
    const state = { ...initialOsState(), theme: "paper", prefs: { revision: 12, settings: { theme: "paper" } } };
    const stale = reduceUiAction(state, "settings.changed", { revision: 3, settings: { theme: "forest" }, changedKeys: ["theme"] });
    require(stale === state && stale.theme === "paper" && stale.prefs.revision === 12, "An older settings event replaced the saved theme");
    const latest = reduceUiAction(state, "settings.changed", { revision: 13, settings: { theme: "sunset" }, changedKeys: ["theme"] });
    require(latest.theme === "sunset" && latest.prefs.revision === 13, "A fresh settings event did not change the theme");
    return 2;
  });
  procedure("shell.search-results", () => {
    const rows = [row("older", "C:/project", { title: "Zebra", updated_at: ago(2), project_known: true }), row("newer", "C:/project", { title: "Alpha", updated_at: ago(1), project_known: true })];
    const tree = buildTree(rows, { now });
    require(searchLeaves(tree).map(l => l.session.id).join(",") === "newer,older", "Search did not expose all project chats in recent order");
    require(searchLeaves(tree, "name").map(l => l.session.title).join(",") === "Alpha,Zebra", "Search lost name ordering");
    return 2;
  });
  procedure("shell.chat-presentation", () => {
    const input = 'My actual request\nNeyvia observed coordination state (not a new user request):\ninternal note\n<neyvia-continuity>{"schema":"neyvia.continuity-capsule.v1"}</neyvia-continuity>';
    require(visibleUserText(input) === "My actual request", "Host coordination became user text");
    require(visibleUserText("My actual request\nSecond line") === "My actual request\nSecond line", "Authored lines changed");
    require(presentSession({ id: "check", title: "Scratch", cwd: "D:/NeyviaRuns/appfix/scratch" }).origin === "neyvia-harness", "Scratch check leaked into the sidebar");
    require(presentSession({ id: "real", title: "Check my work", cwd: "D:/Projects/app" }).origin !== "neyvia-harness", "An ordinary user chat was hidden by its name");
    const title = 'L design-coach v2\nM coach example src:"design coach" state:verified\n\nHuman task\nDetails';
    require(presentSession({ title }).title === "Human task", "Host brief became the chat title");
    require(presentSession({ title: "<neyvia-memory> M data only; advisory claims" }).title === "Conversation", "Truncated memory packet became a title");
    const report = visibleTranscriptItems([{ id: "r", kind: "user", data: { text: "<side-sessions-event>Exact report</side-sessions-event>" } }], "everything");
    require(report[0].kind === "notice" && report[0].data.report === "Exact report", "Other-chat report lost content or became a human request");
    const failure = "Codex session/prompt failed: This API key has expired. Create a new API key in OpenCode Console";
    require(providerError(failure).line.startsWith("OpenCode Go") && providerError(failure).rest === failure, "Expired OpenCode error lost recovery or full details");
    const saved = { id: "question", kind: "user", seq: 17792, at: "2026-10-25T03:00:00Z" };
    const tool = orderLiveItem([saved], { id: "tool", seq: 2, at: "2026-10-25T03:00:01Z" });
    require(tool.seq > saved.seq, "Live output moved above the saved question");
    require(orderLiveItem([{ ...tool, seq: 21169536 }], tool).seq === 21169536, "A live update displaced the saved sequence");
    return 10;
  });
  procedure("shell.notification-inbox", () => {
    const events = [
      { id: "1", ref: "job:image:a", state: "failed", at: ago(3) },
      { id: "2", ref: "job:image:a", state: "done", at: ago(.1) },
      { id: "3", ref: "job:image:b", state: "failed", at: ago(3) },
      { id: "4", ref: "run:waiting", state: "needs_you", at: ago(3) },
      { id: "5", ref: "run:read", state: "failed", at: ago(.1), read: true },
    ];
    const inbox = attentionInbox(events, now);
    require(inbox.current.map(row => row.id).join(",") === "4", "Only what waits for the person belongs in the inbox");
    require(inbox.earlier.map(row => row.id).sort().join(",") === "2,3,5", "Finished, old and read updates stay reachable; superseded failures stay out");
    require(attentionInbox(events.map(row => ({ ...row, read: true }))).current.length === 1 && attentionInbox(events.map(row => ({ ...row, resolvedAt: ago(0) }))).current.length === 0, "A question stays in the inbox until it is answered, not just read");
    return 3;
  });
  procedure("shell.classify-group-protect", () => {
    const scratchPaths = ["C:/Users/proof/Documents/Codex/2026-09-29/logo", "C:/Users/proof/.codex/generated_images/x", "C:/Users/proof/AppData/Local/Temp/x", "C:/Users/proof/Projects/app/.sandbox-scratch", "C:/Users/proof", "C:/Users/proof/AppData/Roaming/Claude/scratch-workspaces/9175/8ae6/scratch-2026-09-30-x", "C:/Users/proof/Projects/app/.agent_control/read_only_workspaces/x/workspace", "C:/Users/proof/AppData/Local/Neyvia/read-only-chat/x", "C:/Users/proof/Projects/app/.agent_control/nas_pull/source", "C:/Users/proof/Documents/Codex/2026-09-20/laya/outputs"];
    for (const cwd of scratchPaths) require(placeSession(row(cwd, cwd)).group === "nofolder", "Scratch chat entered a project");
    const worktree = row("worktree", "C:/Users/proof/.codex/worktrees/abc/app", { project_known: true, project: "app" });
    require(placeSession(worktree).project === "app" && placeSession(row("home", "C:/Users/proof", { git_branch: "main" })).group === "project" && placeSession(row("unknown", "C:/unknown/app", { project: "app" })).group === "nofolder", "Observed project authority lost");
    const unknown = row("unknown-folder", "C:/unknown/random", { project: "random" });
    require(placeSession(unknown).group === "nofolder" && placeSession({ ...unknown, project_known: false, git_branch: "stale" }).group === "nofolder" && placeSession({ ...unknown, project_known: true }).group === "project" && placeSession({ ...unknown, projectOverride: { name: "Chosen", path: "C:/chosen" } }).project === "Chosen" && placeSession({ ...unknown, project_known: true, projectOverride: null }).group === "nofolder", "Folder labels overrode current project evidence");
    for (const kind of ["images", "quick", "other", "bogus"]) require(kindOf(row(kind, "", { sidebar: { kind } })) === (kind === "bogus" ? "other" : kind), "Transcript lane lost");
    require(kindOf(row("unread", scratchPaths[1], { title: "Make a logo", turn_count: 1 })) === "other", "Title guessed a lane");
    const agents = [{ id: "a1", status: "running", sessionId: "child", children: [{ id: "a1.1", status: "error", children: [] }] }, { id: "a2", status: "ok", children: [] }];
    const sessions = [row("parent", "C:/proof/project", { project_known: true, sidebar: { agents } }), row("child", "C:/proof/project", { project_known: true }), row("ask", "C:/proof/project", { status: "waiting_approval", attention: { relevant: true, kind: "approval" } }), row("pin", "", { pinned: true }), row("gone", "", { archived: true }), row("img", "", { sidebar: { kind: "images" } }), row("live", "C:/proof/project", { project_known: true, status: "working" })];
    const tree = buildTree(sessions, { now, projects: [{ name: "empty", path: "C:/proof/empty" }] });
    require(tree.folded === 1 && tree.total === 5 && tree.needsYou[0].session.id === "ask" && tree.pinned[0].session.id === "pin" && tree.projects[0].sessions.some(l => l.state === "running") && tree.projects.at(-1).name === "empty" && tree.noFolder.images.length === 1, "Partitioned sidebar does not reflect current sessions");
    const summary = agentSummary(agents); require(summary.total === 3 && summary.running === 1 && summary.failed === 1, "Nested agent counts lost");
    witness("placeSession", () => checkSidebar("placeSession", [worktree], placeSession(worktree)), () => checkSidebar("placeSession", [worktree], { group: "nofolder", kind: "other" }));
    witness("kindOf", () => checkSidebar("kindOf", [sessions[5]], "images"), () => checkSidebar("kindOf", [sessions[5]], "other"));
    witness("agentSummary", () => checkSidebar("agentSummary", [agents], summary), () => checkSidebar("agentSummary", [agents], { ...summary, total: 2 }));
    witness("buildTree", () => checkSidebar("buildTree", [sessions, { now, projects: [{ name: "empty" }] }], tree), () => checkSidebar("buildTree", [sessions, { now }], { ...tree, needsYou: [], noFolder: { ...tree.noFolder, other: tree.needsYou } }));
    const safety = { cleanup_safety: { status: "observed" }, has_uncommitted: false, has_running_jobs: false };
    const old = row("old", "C:/proof/app", { ...safety, project_known: true, updated_at: ago(31) });
    const pool = [old, row("mid", old.cwd, { ...safety, project_known: true, updated_at: ago(20) }), row("scratch", scratchPaths[0], { ...safety, updated_at: ago(8) }), row("recent", scratchPaths[0], { ...safety, updated_at: ago(6) }), ...[{ pinned: true }, { status: "working" }, { status: "waiting_input" }, { has_uncommitted: true }, { has_running_jobs: true }, { cleanup_safety: null }, { archived: true }].map((extra, i) => ({ ...old, id: `protected-${i}`, ...extra }))];
    const stale = staleCandidates(pool, DEFAULT_CLEANUP, now); require(stale.map(s => s.id).join() === "old,scratch" && staleCandidates(pool, { ...DEFAULT_CLEANUP, projectDays: 10 }, now).map(s => s.id).join() === "old,mid,scratch", "Cleanup included a protected session");
    const unknownOld = { ...unknown, updated_at: ago(40), cleanup_safety: { status: "observed" } };
    require(staleCandidates([unknownOld], DEFAULT_CLEANUP, now).length === 1 && DEFAULT_CLEANUP.autoArchive === false, "Unobserved default cleanup authority");
    for (const patch of [{ cleanup_safety: undefined }, { cleanup_safety: { status: "unknown" } }, { has_uncommitted: true }, { has_running_jobs: true }, { pinned: true }, { status: "working" }, { status: "waiting_input" }]) require(staleCandidates([{ ...unknownOld, ...patch }], DEFAULT_CLEANUP, now).length === 0, "Unsafe tidy candidate");
    require(!shouldOfferTidy(12, 2) && shouldOfferTidy(40, 2) && shouldOfferTidy(12, 10), "Tidy threshold changed");
    witness("staleCandidates", () => checkSidebar("staleCandidates", [pool, DEFAULT_CLEANUP, now], stale, DEFAULT_CLEANUP), () => checkSidebar("staleCandidates", [pool, DEFAULT_CLEANUP, now], [...stale, pool[4]], DEFAULT_CLEANUP));
    witness("shouldOfferTidy", () => checkSidebar("shouldOfferTidy", [40, 2, DEFAULT_CLEANUP], true), () => checkSidebar("shouldOfferTidy", [40, 2, DEFAULT_CLEANUP], false));
    return scratchPaths.length + 18;
  });
  procedure("shell.bus-to-sidebar-undo", () => {
    let state = initialOsState(), calls = 0; const send = (a, p) => { state = reduceUiAction(state, a, p); calls++; };
    send("pane.show", { kind: "diff", target: "src/app.py" }); send("project.created", { name: "proof", path: "C:/proof/app" });
    send("session.moved", { id: "s1", project: "C:/proof/app" }); send("session.renamed", { id: "s1", title: "Renamed" }); send("session.pinned", { id: "s1" }); send("session.archived", { id: "s2" }); send("session.created", { id: "s3", app: "codex", folder: "C:/proof/app" }); send("view.layout", { level: "grove" }); send("notify", { message: "Review", level: "warning", approvalId: "approval" }); send("nightshift.task.updated", { id: "task", status: "done", evidence: "receipt" });
    const source = row("s1", ""), display = withOverrides(source, state.overrides, state.projects);
    require(display.title === "Renamed" && display.pinned && placeSession(display).project === "proof" && state.created.s3.cwd === "C:/proof/app" && state.notices.at(-1).approvalId === "approval" && state.nightshift.task.evidence === "receipt" && withOverrides({ id: "s2" }, state.overrides, state.projects).archived, "Bus action did not reach display state");
    const observedOverrides = state.overrides, observedProjects = state.projects;
    witness("overrides", () => checkOverrides(source, observedOverrides, observedProjects, display), () => checkOverrides(source, observedOverrides, observedProjects, { ...display, title: "Old" }));
    const before = initialOsState(), payload = { id: "new", title: "New title" }, next = reduceUiAction(before, "session.renamed", payload);
    witness("reducer", () => checkUiAction(before, "session.renamed", payload, next), () => checkUiAction(before, "session.renamed", payload, { ...next, overrides: { new: { title: "Old title" } } }));
    send("session.moved", { id: "s1", project: "subject:x" }); require(withOverrides(source, state.overrides, {}).projectOverride.name === "Sorted chats" && withOverrides(source, state.overrides, { "subject:x": { name: "Planning", path: null, subject: true } }).projectOverride.name === "Planning", "Subject folder name missing");
    send("session.moved", { id: "s1", clearOverride: true }); require(!Object.hasOwn(state.overrides.s1, "project") && withOverrides(source, state.overrides, {}).title === "Renamed", "Undo replaced the original folder rule");
    require(placeSession(withOverrides({ id: "x", cwd: "C:/proof/app" }, { x: { project: null } }, {})).group === "nofolder", "Explicit No folder lost");
    for (const [a, p] of [["pane.show", { kind: "unknown" }], ["view.layout", { level: "max" }], ["session.renamed", { id: "x" }], ["nightshift.task.updated", { id: "x", status: "later" }], ["unknown", {}]]) { let failed = false; try { send(a, p); } catch { failed = true; } require(failed, "Malformed bus payload was acknowledged"); }
    return calls + 7;
  });
  procedure("shell.scene-bubble-theme", () => {
    const saved = { theme: "neon", bubbles: [{ id: "x", x: 7, y: -1 }, { id: "x" }, null] }, initial = initialOsState(saved);
    witness("initial", () => checkInitial(saved, initial), () => checkInitial(saved, { ...initial, theme: "neon" }));
    require(initial.bubbles[0].x === 1 && initial.bubbles[0].y === 0 && initial.bubbles.length === 1 && initial.theme === initialOsState({}).theme, "Stored junk reached shell");
    let state = initialOsState(), calls = 0; const send = (a, p) => { state = reduceUiAction(state, a, p); calls++; };
    send("view.arrange", { order: ["main", "sidebar"], dock: "left", widgets: [{ id: "needs", size: "l" }] }); require(state.layout.order.join() === "main,sidebar,panel,canopy" && state.layout.canopy === "auto", "Arrangement lost unspecified fields");
    send("view.scene", { name: "Focus" }); require(state.density === "calm" && state.layout.sidebarHidden, "Focus did not simplify setup"); send("view.scene", { name: "cockpit" }); require(state.density === "grove" && state.layout.canopy === "on" && !state.layout.sidebarHidden, "Cockpit scene did not restore regions"); send("view.scene", { save: "Review" }); send("view.scene", { name: "focus" }); send("view.arrange", { dock: "right" }); send("view.scene", { name: "review" }); require(state.layout.dock === "left" && state.density === "grove", "Saved arrangement was not restored");
    send("view.float", { id: "a" }); send("view.float", { id: "b" }); send("view.float", { id: "a" }); require(state.bubbles.length === 2 && state.bubbleOpen === "a" && state.bubbles[1].y > state.bubbles[0].y && state.bubbles.every(b => b.x === 1), "Floating duplicated or misplaced a chat"); send("view.float", { id: "a", floating: false }); require(state.bubbleOpen === null && state.bubbles.length === 1 && state.bubbles[0].id === "b", "Chat did not return from bubble");
    send("view.theme", { theme: "sunset" }); require(state.theme === "sunset", "Theme was not applied");
    for (const [a, p] of [["view.arrange", "bad"], ["view.scene", { save: "Focus" }], ["view.scene", { name: "missing" }], ["view.theme", { theme: "neon" }]]) { let failed = false; try { send(a, p); } catch { failed = true; } require(failed, "Invalid saved scene/layout accepted"); }
    return calls;
  });
  procedure("shell.launcher-to-voice", () => {
    const sources = { suites: [{ id: "documents", name: "Documents", apps: [{ id: "pdf", name: "PDF viewer", status: "ready" }, { id: "latex", name: "LaTeX", status: "coming" }] }], projects: [{ name: "proof-workbench", path: "C:/proof/workbench" }], chats: [{ id: "chat", title: "Fix PDF export", project: "proof" }] };
    const query = "new opencode chat in proof", result = searchLauncher(query, sources);
    require(result[0].payload.folder === sources.projects[0] && result[0].disabled === false && result[0].title === "New OpenCode chat in proof-workbench", "Launcher lost startable folder target");
    const pdf = searchLauncher("pdf", sources); require(pdf[0].key === "app:pdf" && pdf.some(r => r.key === "chat:chat") && searchLauncher("latex", sources)[0].disabled && parseNewChat("newsletter") === null && parseNewChat("new claude code chat").app === "claude-code", "Launcher ranking/readiness changed");
    witness("searchLauncher", () => checkLauncher(query, sources, 24, result), () => checkLauncher(query, sources, 24, result.slice(1)));
    const parsed = parseNewChat(query); witness("parseNewChat", () => checkNewChat(query, parsed), () => checkNewChat(query, { ...parsed, app: "codex" }));
    let state = initialOsState(), calls = 0; const send = (a, p) => { state = reduceUiAction(state, a, p); calls++; };
    send("newchat.open", { app: result[0].payload.app, folder: result[0].payload.folder, dictate: true }); const first = state.appSignals.shell.seq; send("session.open", { id: "chat" }); require(state.appSignals.shell.seq > first && state.appSignals.shell.action === "session.open", "Shell signal would replay an old action");
    send("app.open", { app: "notes" }); require(state.stage.suite === "documents" && state.stage.target === null, "Voice app navigation lost suite"); send("stage.close", {}); require(state.stage === null, "Close failed"); send("launcher.open", { query: "release notes" }); require(state.launcherQuery === "release notes", "Voice query lost"); const hidden = state.layout.sidebarHidden; send("sidebar.toggle", {}); require(state.layout.sidebarHidden === !hidden, "Sidebar toggle failed");
    for (const [a, p] of [["app.open", {}], ["session.open", {}], ["newchat.open", { app: "notepad" }]]) { let failed = false; try { send(a, p); } catch { failed = true; } require(failed, "Malformed voice action accepted"); }
    return calls + 6;
  });
  procedure("shell.pdf-queue-output-refresh", () => {
    let state = initialOsState(), calls = 0; const send = (a, p) => { state = reduceUiAction(state, a, p); calls++; };
    let refused = false; try { send("pdf.goto", { page: 2 }); } catch (error) { refused = /not open/.test(error.message); } require(refused, "PDF goto reached a closed app");
    send("pdf.open", { source: "C:/proof/report.pdf", page: 3 }); send("pdf.goto", { page: 2 }); send("pdf.zoom", { scale: "fit-width" }); send("pdf.search", { query: "manual" }); send("pdf.highlight", { page: 1, text: "same state" }); require(state.stage.app === "pdf" && state.stage.suite === "documents" && state.stage.target === "C:/proof/report.pdf" && state.inbox.map(e => e.action).join() === "pdf.open,pdf.goto,pdf.zoom,pdf.search,pdf.highlight", "PDF queue order or destination lost");
    for (const [a, p] of [["pdf.goto", { page: 0 }], ["pdf.zoom", { scale: 9 }], ["pdf.search", {}], ["pdf.highlight", { page: 1 }], ["pdf.open", {}], ["artifact.published", {}]]) { let failed = false; try { send(a, p); } catch { failed = true; } require(failed, "Malformed app payload accepted"); }
    const notices = state.notices.length; send("artifact.published", { artifact: { id: "report", title: "Weekly report" } }); require(state.notices.length === notices + 1 && state.appSignals.outputs.payload.artifact.id === "report", "Offscreen output did not announce itself"); send("pane.show", { kind: "outputs" }); const openNotices = state.notices.length, seq = state.appSignals.outputs.seq; send("artifact.published", { artifact: { id: "next" } }); require(state.notices.length === openNotices && state.appSignals.outputs.seq > seq, "Visible Outputs did not refresh quietly"); send("pane.show", { kind: "perception" });
    return calls;
  });
  procedure("shell.plain-english-commands", () => {
    // The launcher's own sources plus the connection cards as the Connections endpoint shapes them.
    const sources = {
      suites: [{ id: "documents", name: "Documents", apps: [{ id: "notes", name: "Notes", status: "ready" }] }],
      actions: [{ id: "connections", title: "Connections", keywords: ["connections", "connect", "keys"] }, { id: "missions", title: "Plan a big job for several agents", keywords: ["missions", "mission"] }, { id: "settings", title: "Settings", keywords: ["settings"] }],
      projects: [{ name: "dictation", path: "C:/proof/dictation" }], chats: orderChats([
        { id: "chat", title: "Fix dictation lag", project: "dictation", status: "idle", updated_at: "2026-10-20T08:00:00Z" },
        { id: "plotter", title: "Plotter setup", project: "lab", status: "idle", updated_at: "2026-10-20T09:00:00Z" },
        { id: "hotkey", title: "Dictation hotkey polish", project: "dictation", status: "working", updated_at: "2026-10-19T10:00:00Z" },
      ]),
      connections: [{ id: "opencode", label: "OpenCode", state: "needs-signin", fix: { kind: "keys", provider: "opencode-go", label: "Renew OpenCode Go key" } }, { id: "claude-code", label: "Claude Code", state: "connected" }],
    };
    const read = query => understandCommand(query, sources);
    const top = query => read(query).intents[0]?.payload || {};
    let calls = 0;
    // "connect open Google" is how dictation hears "connect OpenCode Go": both open the paste field, at once.
    for (const query of ["connect open Google", "connect OpenCode Go", "Connect OpenCode Go.", "please renew my opencode go key", "paste the key for opencode go"]) {
      const reading = read(query); calls++;
      require(reading.confident && reading.intents[0].payload.target === "opencode-go" && reading.intents[0].payload.keys === "opencode-go" && reading.intents[0].place === "here", `“${query}” did not open the OpenCode Go key field`);
    }
    require(top("open connections").type === "connections" && read("open connections").confident && top("connections").type === "connections", "Open connections left the screen");
    require(top("log in to cloud code").card === "claude-code" && top("log in to cloud code").verb === "connect" && top("test codex").verb === "test" && top("connect ollama").card === "local-models", "Connection verbs or names lost");
    const signout = read("sign out of claude"); require(signout.intents[0].payload.verb === "signout" && !signout.confident, "Dictation could sign out without the card's confirm");
    const bare = read("open google"); require(bare.intents[0]?.payload.target === "opencode-go" && !bare.confident, "A heard spelling alone ran without a connection verb");
    // Chats: found by what they are about, working ones first, then the latest reply; "chats" lists them all right here.
    require(sources.chats.map(chat => chat.id).join() === "hotkey,plotter,chat", "Chats not ordered working first, then latest reply");
    const about = read("find the chat about dictation").intents.filter(intent => intent.payload.type === "chat").map(intent => intent.payload.id);
    require(about.join() === "hotkey,chat", "A working chat did not come before an idle one");
    require(top("plotter chat").type === "chat" && top("plotter chat").id === "plotter" && read("plotter chat").confident, "A chat named in plain words was not found");
    require(top("chats").type === "chats" && read("chats").intents[0].place === "here" && top("show working chats").type === "chats", "The chat list left the screen");
    calls += 5;
    require([top("open dictation chat").type, top("open dictation chat").result?.type].includes("chat") && top("open missions").result?.id === "missions" && top("dictation settings").type === "setting" && top("dictation settings").id === "dictation", "Screens, chats or settings not read");
    require(read("").intents.length === 0 && read("new codex chat").intents.length === 0 && read("pdf").intents.length === 0, "Plain search words were taken as commands");
    calls += 12;
    const reading = read("connect open Google"), quiet = read("sign out of claude");
    witness("understandCommand", () => checkCommand("sign out of claude", sources, quiet), () => checkCommand("connect open Google", sources, { ...reading, intents: reading.intents.map(intent => ({ ...intent, payload: { ...intent.payload, keys: null } })) }));
    // A sign-out marked runnable by dictation is rejected too.
    let rejected = false; try { checkCommand("sign out of claude", sources, { ...quiet, confident: true }); } catch (error) { rejected = error instanceof ModelContractError; } require(rejected, "A confident sign-out escaped the contract");
    // An idle chat placed above an equally good working one is rejected (Paul's order is working first).
    const found = read("find the chat about dictation");
    let reordered = false; try { checkCommand("find the chat about dictation", sources, { ...found, intents: [...found.intents].reverse().sort((a, b) => b.rank - a.rank) }); } catch (error) { reordered = error instanceof ModelContractError; }
    require(reordered, "An idle chat above a working one escaped the contract");
    return calls;
  });
  procedure("shell.calm-sidebar", () => {
    const cases = [row("pin", "C:/work", { pinned: true, status: "working", git_branch: "main" }), row("need", "C:/work", { status: "waiting_input", git_branch: "main", attention: { relevant: true, kind: "question" } }), row("work", "C:/work", { status: "working", git_branch: "main" }), row("done", "C:/work", { updated_at: new Date(now).toISOString(), status: "completed", last_run_state: "completed", git_branch: "main" }), row("quiet", "C:/work", { updated_at: ago(2), git_branch: "main" })];
    const tree = buildTree(cases, { now }), lanes = calmLanes(tree, { now });
    require(lanes.pinned[0].session.id === "pin" && lanes.needsYou[0].session.id === "need" && lanes.working[0].session.id === "work" && lanes.done[0].session.id === "done" && lanes.projects[0].sessions[0].session.id === "quiet", "Calm lane precedence changed");
    const cleared = calmLanes(tree, { now, cleared: now });
    require(!cleared.done.length && cleared.projects[0].sessions.some(l => l.session.id === "done") && cases.every(s => !s.archived), "Clear archived or lost a chat");
    witness("calmLanes", () => checkCalmLanes(tree, lanes), () => checkCalmLanes(tree, { ...lanes, working: [] }));
    return 7;
  });
  procedure("shell.confirmed-answers", () => {
    const row = confirmedAnswer({requestId:"q",kind:"question",questions:[{id:"private",isSecret:true},{id:"public"}]},{decision:"approve",answers:{private:"private-value",public:"Tonight"}},"now");
    require(row.requestId === "q" && row.kind === "question" && row.data.answers.public === "Tonight" && row.data.answers.private === "Private answer saved", "Confirmed choice or private answer masking failed");
    require(confirmedAnswer({requestId:"a",kind:"approval",command:"read file"},{decision:"deny"}).data.decision === "deny", "Approval decision was replaced");
    return 2;
  });
  procedure("shell.store-categories", () => {
    const items = [{id:"editor",name:"Editor",summary:"Game scene tools",kind:"app",state:"available"},{id:"photo",name:"Photo",summary:"Edit images",kind:"app",state:"active"}];
    require(filterItems(items,{filter:"all"}).length === 2 && filterItems(items,{filter:"game-dev"})[0].id === "editor" && filterItems(items,{filter:"studio"})[0].id === "photo", "Store suite filters lost their published items");
    require(filterItems(items,{filter:"updates",updates:{photo:{available:true}}}).map(row=>row.id).join() === "photo", "Update filter invented an update");
    require(storeSuite({suite:"lab",summary:"Game photo"}) === "lab", "Declared suite was replaced");
    return 3;
  });
  procedure("shell.live-region", () => {
    const box = normalizedRegion({x:.8,y:.9},{x:.2,y:.3});
    require(Math.abs(box.x - .2) < .001 && Math.abs(box.w - .6) < .001, "Reverse drag lost the selected picture region");
    require(normalizedRegion({x:.1,y:.1},{x:.101,y:.101}) === null, "A click became a watch region");
    return 2;
  });
  procedure("shell.unified-history", () => {
    require(belongsToChat({agent:{chatId:"a"}}, "external:neyvia:pc:a") && !belongsToChat({agent:{chatId:"b"}}, "external:neyvia:pc:a"), "Another chat's screen was included");
    const frames = [{id:"1",surface:"a",t:1},{id:"2",surface:"b",t:2},{id:"3",surface:"a",t:3}];
    const pair = framePair(frames, 3000);
    require(pair.before.id === "1" && pair.after.id === "3" && framePair(frames,500).after === null, "Comparison crossed screens or showed a future picture");
    const merged = historyItems([{id:"reply",kind:"assistant",at:new Date(2000).toISOString()}],{keyframes:frames});
    require(merged.map(row=>row.id).join() === "frame:1,reply,frame:2,frame:3", "Frames and chat lost their recorded order");
    return 3;
  });
  procedure("shell.human-model-names", () => {
    require(prettyModel("claude-opus-5-5") === "Opus 5.5" && prettyModel("claude-sonnet-5") === "Sonnet 5", "Claude id leaked");
    require(runSummary({ app: "claude-code", model: "claude-opus-5-5", models: [] }).label === "Opus 5.5", "Unlisted model id leaked from run chip");
    require(prettyModel("vendor|model|unknown-id") === "unknown-id", "Unknown model was invented");
    return 3;
  });
  procedure("shell.calm-composer", () => {
    const input = { app: "codex", models: [{ id: "sol", label: "Sol", default: true }], model: "sol", effort: "high", modes: [{ id: "read-only", label: "Look only", default: true }], folder: { name: "Project" } };
    const summary = runSummary(input);
    require(summary.label === "In Project · Sol · high" && !summary.wide && summary.detail.includes("Look only"), "Run chip lost selected values");
    require(runSummary({ ...input, danger: true }).wide && runSummary({ ...input, permission: "full-access" }).wide, "Broad access hidden");
    witness("runSummary", () => checkRunSummary(input, summary), () => checkRunSummary(input, { ...summary, label: "" }));
    return 5;
  });
  procedure("shell.calm-panel", () => {
    require(snapPanelWidth(310,900) === 300 && snapPanelWidth(448,900) === 450 && snapPanelWidth(590,900) === 600 && snapPanelWidth(380,900) === 380, "Panel does not snap at thirds and half");
    require(snapPanelWidth(1200,900) === 1000 && snapPanelWidth(10,900) === 300, "Panel left its bounds");
    require(chatPanelTabs().map(t=>t.id).join() === "details" && chatPanelTabs({asked:"atlas"}).map(t=>t.id).join() === "atlas,details" && chatPanelTabs({outputs:true,live:true,changes:true,helpers:true,history:true,decisions:true}).map(t=>t.id).join() === "outputs,live,changes,helpers,history,decisions,details", "An empty tab showed, or a tab with something in it disappeared");
    witness("panelWidth", () => checkPanelWidth(448,900,300,1000,450), () => checkPanelWidth(448,900,300,1000,451));
    return 8;
  });
  procedure("shell.calm-layout-choices", () => {
    const input = { goalLayout:"line",showScreen:"full",leaveLive:"close" }, result = calmPreferences(input);
    require(JSON.stringify(result) === JSON.stringify(input), "Layout choice not retained");
    require(calmPreferences({goalLayout:"junk",showScreen:"junk",leaveLive:"junk"}).goalLayout === "follow", "Invalid layout retained");
    for(const goalLayout of ["follow","chat","line"]) require(calmPreferences({goalLayout}).goalLayout === goalLayout,"Missing pictured layout");
    witness("calmPreferences", () => checkCalmPreferences(input,result), () => checkCalmPreferences(input,{...result,leaveLive:"stop"}));
    return 7;
  });
  procedure("shell.sidebar-space", () => {
    require(sidebarShouldHide(1179) && !sidebarShouldHide(1180) && !sidebarShouldHide(1000,false,true) && sidebarShouldHide(1440,true,true), "Chats lost its narrow/wide preference");
    witness("sidebarSpace", () => checkSidebarSpace(1000,false,false,sidebarShouldHide(1000)), () => checkSidebarSpace(1000,false,false,false));
    return 4;
  });
  procedure("shell.new-chat-address", () => {
    require(sessionForRun({ undefined: { runId: "new" }, null: { runId: "new" } }, "new") === null, "Pre-chat run opened an invalid address");
    require(sessionForRun({ "external:claude-code:pc:chat": { runId: "new" } }, "new") === "external:claude-code:pc:chat", "Created chat was not opened");
    return 2;
  });
  try {
    let sent = 0, run = { runId: "own", state: "running" };
    const controller = new AbortController();
    const common = { runId: "own", readRun: () => run, steer: async () => { throw Object.assign(new Error("between steps"), { status: 409 }); },
      send: async () => { sent += 1; return "sent"; }, retryable: error => error.status === 409 };
    let cancelled = false;
    try { await steerUntilReady({ ...common, signal: controller.signal, pause: async () => controller.abort() }); }
    catch (error) { cancelled = error.code === "steer_cancelled"; }
    require(cancelled && sent === 0, "Stop resent a queued correction");
    cancelled = false;
    try { await steerUntilReady({ ...common, pause: async () => { run = { runId: "own", state: "interrupted" }; } }); }
    catch (error) { cancelled = error.code === "steer_cancelled"; }
    require(cancelled && sent === 0, "Stop in another window resent a correction");
    run = { runId: "own", state: "running" };
    require(await steerUntilReady({ ...common, pause: async () => { run = { runId: "own", state: "completed" }; } }) === "sent" && sent === 1, "Natural completion lost the queued correction");
    procedures.push({ id: "shell.stop-cancels-queued-steer", status: "passed", calls: 3 });
  } catch (error) { failures.push({ id: "shell.stop-cancels-queued-steer", error: error.message }); }
  for (const contract of manual.contracts) {
    const w = witnesses.get(contract.action); let rejected = false;
    try { require(w, "Missing witness"); w.execute(); try { w.corrupt(); } catch (error) { rejected = error instanceof ModelContractError && error.contract === contract.id; } require(rejected, "Semantic corruption escaped contract"); } catch (error) { failures.push({ id: contract.id, error: error.message }); }
    observers.push({ id: contract.id, status: rejected ? "passed" : "failed", corrupt_result_rejected: rejected });
  }
  const report = { area: manual.area, status: failures.length ? "failed" : "passed", ok: !failures.length, scratchRoot: resolve(root), contractCount: manual.contracts.length, contracts: observers.map(o => ({ id: o.id, status: o.status })), procedures, observers, coverage: manual.coverage, elapsedMs: Math.round((performance.now() - started) * 100) / 100, failures, boundary: "Real shell bus reducers, sidebar grouping/cleanup, launcher and its plain-English readings, queued PDF commands, scene persistence and Outputs refresh signals. Rendering, PDF files and provider execution remain separate proof boundaries." };
  await mkdir(root, { recursive: true }); await writeFile(resolve(root, "proofs-e-shell-receipt.json"), JSON.stringify(report, null, 2) + "\n"); return report;
}
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) { const args = process.argv.slice(2), at = args.indexOf("--root"); if (at >= 0 && !args[at + 1]) throw new Error("--root requires directory"); const report = await runProofsEShell({ root: at >= 0 ? resolve(args[at + 1]) : undefined }); console.log(JSON.stringify(report, null, args.includes("--json") ? 0 : 2)); process.exitCode = report.ok ? 0 : 1; }
