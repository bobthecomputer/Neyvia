import { DisclosureIcon } from "./NxDisclosure.jsx";
import { useEffect, useMemo, useRef, useState } from "react";
import { Activity, ArrowDownToLine, ArrowRight, Brain, FileImage, FileText, Film, Home, Laptop, LayoutGrid, Monitor, MonitorPlay, Moon, MoreHorizontal, RotateCcw, Search, Square, SquarePen } from "lucide-react";

import "./nxPdf.css";
import "./nxDocs.css";
import "./nxWorkspace.css";
import "./nxRsiHistory.css";
import "./nxMemory.css";
import "./nxRemote.css";
import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { AppSketch, SAMPLE } from "../NeyviaAppFactoryCanvas.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { Button, Icon, IconButton, Kbd, Segmented } from "./nxPrimitives.jsx";
import { buildTree, DEFAULT_CLEANUP } from "./nxSidebarModel.js";
import { SidebarLanes } from "./NxSidebarLanes.jsx";
import { ThreadHeader } from "./NxShellParts.jsx";
import { NxThread } from "./NxThread.jsx";
import { NxComposer } from "./NxComposer.jsx";
import { ChatCard } from "./NxChatCards.jsx";
import { NxLauncher } from "./NxLauncher.jsx";
import { launcherActions, launcherProjects } from "./nxShellLauncher.js";
import { keys } from "./nxMachine.js";
import { TourOrchestration } from "./NxTourOrchestration.jsx";
import { markForHarness, shapeMission } from "./nxMissionsModel.js";
import { ListRow } from "./NxNightShift.jsx";
import { awayList } from "./nxAwayModel.js";
import { shapeBoard } from "./nxNightShiftModel.js";
import { WorkflowPanel } from "./NxWorkflow.jsx";
import { decidedLabel } from "./NxRsiHistory.jsx";
import { SwitchedRow } from "./NxSwitchedOn.jsx";
import { Fold, Page, Row, Section } from "./NxPage.jsx";
import { OtherPcsTree, TransfersStrip } from "./NxOtherPcs.jsx";
import { ChangesSection, RepoSection } from "./NxWorkspacePanel.jsx";
import { Phone } from "./NxMobileStudio.jsx";
import { DictationStrip, MicButton } from "./NxDictation.jsx";
import { NxPdfToolbar } from "./NxPdfToolbar.jsx";
import { NxPdfPage } from "./NxPdfPage.jsx";
import { openDocument, pageTexts, searchTexts } from "./nxPdfModel.js";
import { clearFixture, stageFixture } from "./nxStore.js";
import { sceneKey } from "./nxOnboardingModel.js";
import { LookScene, WatchingScene, FactoryScene, ConnectorsScene, ImagesScene, PlacementScene } from "./NxTourFeatureScenes.jsx";

// The tour's scenes: Neyvia's own components (sidebar rows, chat thread, composer,
// checklist, launcher, missions, workspace, PDF, dictation, phone frame, Night Shift,
// routines, What got better, memory, What's running, other PCs) fed with
// example data and driven by the chapter's progress p (0 → 1). Nothing here is
// drawn by hand; example chats live under "tour:" ids that never reach the PC.
// The canvas is inert, so nothing in a scene can be clicked or focused.

export const TOUR_W = 1120;
export const TOUR_H = 640;

const span = (p, a, b) => Math.max(0, Math.min(1, (p - a) / (b - a)));
const typed = (text, k) => text.slice(0, Math.round(text.length * k));
const words = (text, k) => text.split(" ").slice(0, Math.max(0, Math.ceil(text.split(" ").length * k))).join(" ");
const minutesAgo = minutes => new Date(Date.now() - minutes * 60000).toISOString();
const NOOP = () => {};

const PC = { host_device_id: "tour", host_device_name: "This PC" };
const CAPS = { continue_session: true, new_session: true, stop: true, approvals: true, images: true, model_choice: true, permission_choice: true, compact: true };

/** Example chats for the sidebar (the same shape the PC's chat list returns). */
function exampleSessions(activeId, activeTitle, activeStatus = "working", activeApp = "neyvia") {
  const row = (id, app, title, project, minutes, extra = {}) => ({
    id, app, title, project, cwd: `C:\\Users\\you\\Projects\\${project}`, git_branch: "main", category: app === "neyvia" ? "native" : "connected",
    status: "idle", updated_at: minutesAgo(minutes), workObservedAt: Date.now(), model: app === "claude-code" ? "claude-sonnet-5-5" : "gpt-6.1-sol", effort: "medium", project_known: true, capabilities: CAPS, ...PC, ...extra,
  });
  return [
    row(activeId, activeApp, activeTitle, "pocket-garden", 0, { status: activeStatus, status_since: minutesAgo(1) }),
    row("tour:s2", "claude-code", "Fix the sign-in redirect", "pocket-garden", 42, { pinned: true }),
    row("tour:s3", "codex", "Release notes for 1.4", "pocket-garden", 3, { cwd: "", project: "", project_known: false, status: "done" }),
    row("tour:s4", "codex", "Speed up the photo upload", "pocket-garden", 60 * 26, { status: "waiting_approval", unread: true }),
    row("tour:s5", "claude-code", "Chapter 4 summary", "biology", 60 * 50),
    row("tour:s6", "neyvia", "Weekly plan", "notes", 60 * 72),
  ];
}

function TourSidebar({ sessions, activeId }) {
  const tree = useMemo(() => buildTree(sessions, { policy: DEFAULT_CLEANUP }), [sessions]);
  const now = Date.now();
  return (
    <aside className="nx-side nx-tour-side" aria-label="Chats">
      <div className="nx-side-top">
        <div className="nx-brand"><ProviderMark id="neyvia" size={20} /><span>Neyvia</span></div>
      </div>
      <div className="nx-side-nav">
        <button type="button" className="nx-side-nav-row"><Icon as={SquarePen} size={16} /><span>New chat</span></button>
        <button type="button" className="nx-side-nav-row"><Icon as={Home} size={16} /><span>Home</span></button>
        <button type="button" className="nx-side-nav-row"><Icon as={Activity} size={16} /><span>Activity</span></button>
        <button type="button" className="nx-side-nav-row"><Icon as={LayoutGrid} size={16} /><span>Apps</span><kbd className="nx-side-keys">{keys("Ctrl K")}</kbd></button>
        <button type="button" className="nx-side-nav-row"><Icon as={Moon} size={16} /><span>Work on its own</span></button>
      </div>
      <label className="nx-search"><Icon as={Search} size={14} /><input type="search" placeholder="Search chats" readOnly tabIndex={-1} /></label>
      <nav className="nx-side-list nx-scroll" aria-label="Chats">
        <SidebarLanes tree={tree} activeId={activeId} onSelect={NOOP} now={now} rows={sessions} order="stable" />
      </nav>
    </aside>
  );
}

/** Put an example thread on screen under a tour: id; it is removed when the scene ends. */
function useExampleThread(id, frame, app = "neyvia") {
  const key = sceneKey(frame);
  useEffect(() => {
    const session = exampleSessions(id, "Example chat", frame.run ? "working" : "idle", app)[0];
    stageFixture(id, { session, thread: { items: frame.items, context: frame.context || null }, run: frame.run ? { model: session.model, effort: session.effort, workObservedAt: Date.now(), ...frame.run } : null });
  }, [id, key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => clearFixture(id), [id]);
}

let seq = 0;
const at = minutesAgo(1);
function item(id, kind, data, extra = {}) { seq += 1; return { id, seq: Number(id.replace(/\D/g, "")) || seq, kind, at, data, ...extra }; }
const planOp = (steps, current) => ({ op: "replace", source: "neyvia-intent", items: steps.map((text, index) => ({ id: String(index + 1), text, active: null, status: index < current ? "completed" : index === current ? "in_progress" : "pending" })) });

/** A chat column: the real header, thread and composer for one example session. */
function ChatColumn({ session, lead = null }) {
  const appName = { "claude-code": "Claude Code", codex: "Codex" }[session.app] || "Neyvia";
  return (
    <main className="nx-main">
      <ThreadHeader session={session} onBack={NOOP} phone={false} panels panelOpen={false} panelTab="workspace" onPanel={NOOP} floating={false} />
      <div className="nx-main-body">
        <NxThread sessionId={session.id} appName={appName} lead={lead} />
        <NxComposer sessionId={session.id} session={session} appName={appName} onOpenChat={NOOP} />
      </div>
    </main>
  );
}

// ---------------------------------------------------------------- chapters

const ASK = "Three things: sum up notes.md, draft release notes from the last commits, and remind me tomorrow at 9 to send them.";
const STEPS = ["Sum up notes.md", "Draft the release notes", "Reminder tomorrow at 9"];
const ANSWER = "Done. **notes.md**: the beta ships Friday and the sign-in fix is in review. **Release notes** are in `RELEASE.md` (6 changes). I'll remind you **tomorrow at 9:00** to send them.";

function Basics({ p }) {
  const id = "tour:basics";
  const done = p > 0.92;
  const sessions = useMemo(() => exampleSessions(id, "Sum up, release notes, reminder", done ? "idle" : "working"), [done]);
  const session = sessions[0];
  const items = [];
  if (p > 0.04) items.push(item("i1", "user", { text: ASK }));
  if (p > 0.12) items.push(item("i2", "reasoning", { summary: "Three separate asks. I'll put them on the checklist, then do them one by one." }));
  if (p > 0.2) items.push(item("i3", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(STEPS, 0) }));
  if (p > 0.3) items.push(item("i4", "tool", { name: "neyvia_workspace_read", category: "read", title: "notes.md", status: p > 0.36 ? "ok" : "running", output: "# Notes\nBeta ships Friday…" }));
  if (p > 0.38) items.push(item("i5", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(STEPS, 1) }));
  if (p > 0.44) items.push(item("i6", "tool", { name: "terminal_exec", category: "command", title: "git log --oneline -6", status: p > 0.5 ? "ok" : "running", output: "a1c9e2 Fix sign-in redirect\n…" }));
  if (p > 0.53) items.push(item("i7", "tool", { name: "workspace_write", category: "edit", title: "RELEASE.md", status: "ok" }));
  if (p > 0.58) items.push(item("i8", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(STEPS, 2) }));
  if (p > 0.64) items.push(item("i9", "tool", { name: "neyvia.schedule.create", category: "other", title: "Tomorrow 09:00 · send the release notes", status: "ok" }));
  if (p > 0.7) items.push(item("i10", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(STEPS, 3) }));
  if (p > 0.74) items.push(item("i11", "assistant", { text: words(ANSWER, span(p, 0.74, 0.92)) }, { streaming: !done }));
  const run = p > 0.04 && !done ? { runId: "tour-run", state: "running", startedAt: minutesAgo(0.2), canStop: true } : null;
  useExampleThread(id, { items, run, context: { used_tokens: 18400, window_tokens: 200000 } });
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={session} />
    </div>
  );
}

function useLauncherData(sessions) {
  return useMemo(() => ({
    actions: launcherActions({ density: "workshop", theme: "dark", arranging: false, scenes: {}, sidebarHidden: false, stage: null, chatId: null, floating: false, hasPrevious: false }),
    projects: launcherProjects(sessions),
    chats: sessions.map(row => ({ id: row.id, title: row.title, project: row.project })),
  }), [sessions]);
}

function Launcher({ p }) {
  const id = "tour:launcher";
  const sessions = useMemo(() => exampleSessions(id, "Chapter 4 questions", "idle"), []);
  useExampleThread(id, { items: [item("i1", "user", { text: "Can you check chapter 4 with me?" }), item("i2", "assistant", { text: "Sure. Open the notes and I'll follow along." })] });
  const data = useLauncherData(sessions);
  const open = p > 0.18;
  const query = p >= 0.66 ? typed("notes", span(p, 0.66, 0.78)) : "";
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
      {p > 0.04 && !open ? <div className="nx-tour-keys"><Kbd>{keys("Ctrl")}</Kbd><Kbd>K</Kbd></div> : null}
      {open ? <NxLauncher demo={{ query }} actions={data.actions} projects={data.projects} chats={data.chats} onRun={NOOP} /> : null}
    </div>
  );
}

const CHANGES = [
  { path: "src/auth/redirect.ts", status: "M", additions: 12, deletions: 3 },
  { path: "src/auth/redirect.test.ts", status: "A", additions: 28, deletions: 0 },
  { path: "CHANGELOG.md", status: "M", additions: 2, deletions: 0 },
];

function Workspace({ p }) {
  const id = "tour:workspace";
  const done = p > 0.8;
  const sessions = useMemo(() => exampleSessions(id, "Return to the page after sign-in", done ? "idle" : "working"), [done]);
  const shown = CHANGES.filter((_, index) => p > 0.25 + index * 0.17);
  const items = [item("i1", "user", { text: "After sign-in we land on / instead of the page we came from. Fix it and add a test." })];
  if (p > 0.18) items.push(item("i2", "tool", { name: "Edit", category: "edit", title: "src/auth/redirect.ts", status: "ok" }));
  if (p > 0.38) items.push(item("i3", "tool", { name: "Write", category: "edit", title: "src/auth/redirect.test.ts", status: "ok" }));
  if (p > 0.55) items.push(item("i4", "tool", { name: "Bash", category: "command", title: "npm test -- redirect", status: p > 0.66 ? "ok" : "running", output: "✓ returns to the page you came from" }));
  if (p > 0.72) items.push(item("i5", "assistant", { text: "Sign-in now returns you to the page you came from, with a test for it. Choose Show beside, then Changes, to review the files." }));
  useExampleThread(id, { items, run: done ? null : { runId: "tour-ws", state: "running", startedAt: minutesAgo(0.5) } });
  const data = {
    cwd: "C:\\Users\\you\\Projects\\pocket-garden", branch: "fix/sign-in", upstream: "origin/fix/sign-in", ahead: done ? 1 : 0, behind: 0,
    repo: { name: "pocket-garden", root: "C:\\Users\\you\\Projects\\pocket-garden", remoteUrl: "https://github.com/you/pocket-garden.git", github: { owner: "you", name: "pocket-garden", url: "https://github.com/you/pocket-garden" } },
    worktrees: [], changes: shown,
  };
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
      <aside className="nx-tour-panel nx-ws nx-chat-panel" aria-label="Beside the chat">
        <header className="nx-chat-panel-head">Changes</header>
        <ChatCard id="environment" icon={FileText} title="Environment" open onToggle={NOOP}><RepoSection data={data} /></ChatCard>
        <ChatCard id="changes" icon={FileText} title="Changes" value="3" open onToggle={NOOP}><ChangesSection data={data} plan={{ commit: false }} onOpen={NOOP} /></ChatCard>
      </aside>
    </div>
  );
}

// ---- what is unique to Neyvia: three chapters that need their own example threads ----

const LOOK_STEPS = ["Look at the page", "Fix what is off", "Look again"];
function LayaLook({ p }) {
  const id = "tour:laya";
  const done = p > 0.9;
  const sessions = useMemo(() => exampleSessions(id, "Settings on a phone", done ? "idle" : "working"), [done]);
  const items = [item("i1", "user", { text: "The Settings page looks off on my phone. Can you check it?" })];
  if (p > 0.12) items.push(item("i2", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(LOOK_STEPS, p > 0.72 ? 3 : p > 0.5 ? 1 : 0) }));
  if (p > 0.2) items.push(item("i3", "tool", { name: "neyvia.laya_glance", category: "read", title: "LAYA: Settings at 390 px", status: p > 0.34 ? "ok" : "running",
    output: p > 0.34 ? "The theme list runs 24 px past the right edge.\nThe Save button sits under the bottom bar." : "looking…" }));
  if (p > 0.5) items.push(item("i4", "tool", { name: "Edit", category: "edit", title: "src/settings.css", status: "ok" }));
  if (p > 0.6) items.push(item("i5", "tool", { name: "neyvia.laya_glance", category: "read", title: "LAYA: Settings at 390 px, again", status: p > 0.72 ? "ok" : "running", output: p > 0.72 ? "Everything fits. Nothing is clipped." : "looking…" }));
  if (p > 0.76) items.push(item("i6", "assistant", { text: words("Fixed. The theme list now wraps and Save sits above the bar. LAYA looked at the page before and after, on the small local model, so no screenshot went to the big one.", span(p, 0.76, 0.93)) }, { streaming: !done }));
  const run = p > 0.04 && !done ? { runId: "tour-laya", state: "running", startedAt: minutesAgo(0.2), canStop: true } : null;
  useExampleThread(id, { items, run, context: { used_tokens: 9800, window_tokens: 200000 } });
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
    </div>
  );
}

const MANUAL_STEPS = ["Run the Notes manual", "Look at the window", "Report with receipts"];
function Manuals({ p }) {
  const id = "tour:manuals";
  const done = p > 0.9;
  const sessions = useMemo(() => exampleSessions(id, "Check that Notes saves", done ? "idle" : "working"), [done]);
  const items = [item("i1", "user", { text: "Check that Notes saves what I type, and prove it." })];
  if (p > 0.14) items.push(item("i2", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(MANUAL_STEPS, p > 0.7 ? 3 : p > 0.5 ? 1 : 0) }));
  if (p > 0.24) items.push(item("i3", "tool", { name: "neyvia.manual_run", category: "other", title: "notes: save-and-read", status: p > 0.48 ? "ok" : "running",
    output: p > 0.48 ? "pass  opens with an empty note\npass  typed text is saved to the file\npass  the file reads back the same text" : "running the procedure…" }));
  if (p > 0.56) items.push(item("i4", "tool", { name: "neyvia.laya_glance", category: "read", title: "Look at the Notes window", status: p > 0.66 ? "ok" : "running", output: "The note title shows in the header and the text is visible." }));
  if (p > 0.74) items.push(item("i5", "assistant", { text: words("Notes passes **3 of 3** checks. Each one has a receipt saved with this chat, so you can open it and see what was checked.", span(p, 0.74, 0.92)) }, { streaming: !done }));
  const run = p > 0.04 && !done ? { runId: "tour-manual", state: "running", startedAt: minutesAgo(0.2), canStop: true } : null;
  useExampleThread(id, { items, run, context: { used_tokens: 12100, window_tokens: 200000 } });
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
    </div>
  );
}

const MOD_STEPS = ["See who else is working here", "Fix the redirect", "Run the checks"];
function ClaudeMod({ p }) {
  const id = "tour:claudemod";
  const done = p > 0.9;
  const sessions = useMemo(() => exampleSessions(id, "Fix the sign-in redirect", done ? "idle" : "working", "claude-code"), [done]);
  const items = [item("i1", "user", { text: "Fix the sign-in redirect so it returns to the page I came from." })];
  if (p > 0.12) items.push(item("i2", "tool", { name: "update_plan", category: "other", title: "Checklist", status: "ok", plan: planOp(MOD_STEPS, p > 0.7 ? 3 : p > 0.5 ? 2 : p > 0.34 ? 1 : 0) }));
  if (p > 0.2) items.push(item("i3", "tool", { name: "mcp__neyvia__activity", category: "read", title: "neyvia activity", status: p > 0.3 ? "ok" : "running", output: "Codex is writing release notes in RELEASE.md. Nothing else touches src/auth." }));
  if (p > 0.38) items.push(item("i4", "tool", { name: "Edit", category: "edit", title: "src/auth/redirect.ts", status: "ok" }));
  if (p > 0.54) items.push(item("i5", "tool", { name: "mcp__neyvia__manual_run", category: "other", title: "sign-in: return-to-page", status: p > 0.68 ? "ok" : "running", output: p > 0.68 ? "pass  lands on the page the visitor came from" : "running the procedure…" }));
  if (p > 0.74) items.push(item("i6", "assistant", { text: words("Fixed. After sign-in you land on the page you came from, and the check for it passes.", span(p, 0.74, 0.92)) }, { streaming: !done }));
  const run = p > 0.04 && !done ? { runId: "tour-claude", state: "running", startedAt: minutesAgo(0.2), canStop: true } : null;
  useExampleThread(id, { items, run, context: { used_tokens: 31200, window_tokens: 200000 } }, "claude-code");
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
    </div>
  );
}

function CodexSkills({ p }) {
  const id = "tour:codexskills";
  const done = p > 0.9;
  const sessions = useMemo(() => exampleSessions(id, "Numbers from the lab report", done ? "idle" : "working", "codex"), [done]);
  const items = [item("i1", "user", { text: "Read lab-report.pdf and pull out the three measurements." })];
  if (p > 0.12) items.push(item("i2", "tool", { name: "skill", category: "read", title: "neyvia-pdf", status: "ok", output: "Open a PDF, search it, read a page, highlight." }));
  if (p > 0.3) items.push(item("i3", "tool", { name: "neyvia_pdf_search", category: "read", title: "\"mg/L\" in lab-report.pdf", status: p > 0.44 ? "ok" : "running", output: "page 2: 4.8 mg/L\npage 3: 12.1 mg/L\npage 3: 0.6 mg/L" }));
  if (p > 0.5) items.push(item("i4", "tool", { name: "neyvia_pdf_highlight", category: "edit", title: "3 highlights on pages 2 and 3", status: "ok" }));
  if (p > 0.66) items.push(item("i5", "assistant", { text: words("The three measurements are **4.8**, **12.1** and **0.6 mg/L**. I highlighted each one in the PDF.", span(p, 0.66, 0.9)) }, { streaming: !done }));
  const run = p > 0.04 && !done ? { runId: "tour-codex", state: "running", startedAt: minutesAgo(0.2), canStop: true } : null;
  useExampleThread(id, { items, run, context: { used_tokens: 22800, window_tokens: 200000 } }, "codex");
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
    </div>
  );
}

function missionAt(p) {
  const status = (start, end) => (p > end ? "done" : p > start ? "running" : "waiting");
  return shapeMission({
    id: "tour-m", goal: "Ship the Pocket Garden beta by Friday", folder: "C:\\Users\\you\\Projects\\pocket-garden", updatedAt: minutesAgo(2),
    status: p < 0.25 ? "draft" : p > 0.92 ? "completed" : "running", executionStatus: p > 0.92 ? "finished" : "running",
    acceptance: p > 0.92 ? "evidence_ready_for_review" : "pending", acceptanceChecks: ["Tests pass", "The new screen works on a phone", "Release notes list every change"],
    usage: p > 0.25 ? { reportedTokens: Math.round(span(p, 0.25, 0.92) * 184000), complete: p > 0.92 } : null,
    tasks: [
      { id: "tour-m:fix", title: "Fix the open bugs", harness: "claude-code", model: "Sonnet", permissionMode: "workspace", status: status(0.28, 0.55), needs: [], prompt: "Fix the two open sign-in bugs with tests." },
      { id: "tour-m:notes", title: "Write the release notes", harness: "codex", model: "gpt-6.1-sol", permissionMode: "workspace", status: status(0.3, 0.62), needs: [], prompt: "Draft release notes from the commits since 1.3." },
      { id: "tour-m:phone", title: "Check it on a phone", harness: "neyvia", status: status(0.6, 0.9), needs: ["tour-m:fix"], prompt: "Preview the app on an iPhone frame and report layout problems." },
    ],
  });
}

function Missions({ p }) {
  const id = "tour:orchestration";
  const mission = useMemo(() => missionAt(p), [Math.round(p * 50)]); // eslint-disable-line react-hooks/exhaustive-deps
  const sessions = useMemo(() => exampleSessions(id, "Ship the Pocket Garden beta", p > .92 ? "idle" : "working"), [p > .92]);
  useEffect(() => {
    const timer = setTimeout(() => { const thread = document.querySelector('[data-chapter] .nx-thread'); if (thread) thread.scrollTop = 0; }, 100);
    return () => clearTimeout(timer);
  }, [mission]);
  useExampleThread(id, { items: [item("i1", "user", { text: "Plan the beta release with helper agents in this chat." })] });
  return <div className="nx-tour-os"><TourSidebar sessions={sessions} activeId={id} />
    <ChatColumn session={sessions[0]} lead={<TourOrchestration mission={mission} sessionId={id} />} /></div>;
}

const PDF_URL = "/tour/sample-notes.pdf";
function usePdf() {
  const [state, setState] = useState(null);
  useEffect(() => {
    let live = true;
    let doc = null;
    openDocument({ url: new URL(PDF_URL, window.location.href).href })
      .then(async result => { doc = result.doc; const texts = await pageTexts(result.doc); if (live) setState({ ...result, texts }); else void doc.destroy(); })
      .catch(() => { if (live) setState({ error: true }); });
    return () => { live = false; void doc?.destroy(); };
  }, []);
  return state;
}

function Pdf({ p }) {
  const pdf = usePdf();
  const query = typed("photosynthesis", span(p, 0.12, 0.34));
  const hits = useMemo(() => (pdf?.texts && query.length > 3 ? searchTexts(pdf.texts, query).map((hit, index) => ({ ...hit, key: `${hit.page}:${index}` })) : []), [pdf, query]);
  const active = hits.length ? Math.min(hits.length - 1, Math.floor(span(p, 0.4, 0.62) * hits.length)) : 0;
  const id = "tour:pdf";
  const sessions = useMemo(() => exampleSessions(id, "Chapter 4 questions", p > 0.9 ? "idle" : "working"), [p > 0.9]); // eslint-disable-line react-hooks/exhaustive-deps
  const items = [];
  if (p > 0.5) items.push(item("i1", "user", { text: "Where is photosynthesis explained?" }));
  if (p > 0.62) items.push(item("i2", "assistant", { text: words(`On page 1, in ${hits.length || 3} places; the first is the second paragraph. Search highlights each match on the page.`, span(p, 0.62, 0.86)) }, { streaming: p < 0.86 }));
  useExampleThread(id, { items, run: p > 0.5 && p < 0.86 ? { runId: "tour-pdf", state: "running", startedAt: minutesAgo(0.1) } : null });
  return (
    <div className="nx-tour-os">
      <div className="nx-tour-app nx-pdf">
        <NxPdfToolbar name="biology-notes.pdf" page={1} pages={pdf?.doc?.numPages || 0} scale={1} fitWidth onOpen={NOOP} onGo={NOOP} onZoom={NOOP} onFit={NOOP}
          query={query} onQuery={NOOP} hits={hits.length} activeHit={active} onStepHit={NOOP} searchRef={null}
          canHighlight={false} onHighlight={NOOP} marks={0} marksOpen={false} onToggleMarks={NOOP} searching={false} />
        <div className="nx-pdf-body">
          <div className="nx-pdf-scroll nx-scroll">
            {pdf?.doc ? (
              <NxPdfPage doc={pdf.doc} pdfjs={pdf.pdfjs} number={1} scale={1} query={query} hits={hits} activeHit={hits[active]?.key} highlights={[]} onVisible={NOOP} pageRef={NOOP} onRendered={NOOP} />
            ) : <div className="nx-pdf-empty">{pdf?.error ? "The example PDF didn't load." : "Opening biology-notes.pdf…"}</div>}
          </div>
        </div>
      </div>
      <ChatColumn session={sessions[0]} />
    </div>
  );
}

const NOTE = "# Garden plan\n\nWater the basil on Mondays and Thursdays. Move the tomatoes to the sunny side next week, and ask Maya for mint cuttings.";
const SPOKEN = "Move the tomatoes to the sunny side next week, and ask Maya for mint cuttings.";

function useLevels(live) {
  const levels = useRef(Array.from({ length: 24 }, () => 0));
  if (live) levels.current = levels.current.map((_, index) => 0.15 + Math.abs(Math.sin(Date.now() / 140 + index * 0.9)) * 0.55);
  return levels;
}

function Notes({ p }) {
  const listening = p > 0.18 && p < 0.7;
  const finishing = p >= 0.7 && p < 0.78;
  const partial = listening ? words(SPOKEN, span(p, 0.22, 0.68)) : "";
  const levels = useLevels(listening);
  const dictation = {
    state: { status: listening ? "listening" : finishing ? "finishing" : "idle", message: listening ? "Listening… release to stop" : finishing ? "Writing…" : "" },
    partial, levels, busy: listening, active: listening, press: NOOP, release: NOOP, cancel: NOOP, clear: NOOP, prewarm: NOOP,
  };
  const head = NOTE.slice(0, NOTE.indexOf("Move the"));
  const text = p >= 0.7 ? NOTE : head + partial;
  return (
    <div className="nx-tour-stage">
      <section className="nx-notes-editor nx-tour-note" aria-label="Garden plan">
        <div className="nx-docs-bar">
          <strong className="nx-docs-title">Garden plan</strong>
          <span className={`nx-notes-status is-${p >= 0.78 ? "saved" : "idle"}`}>{p >= 0.78 ? "Saved" : ""}</span>
          <span className="nx-docs-spacer" />
          <MicButton dictation={dictation} size={30} />
        </div>
        <div className="nx-notes-dictation"><DictationStrip dictation={dictation} /></div>
        <div className="nx-notes-panes is-split">
          <textarea className="nx-notes-text nx-scroll" value={text} readOnly tabIndex={-1} aria-label="Note text" />
          <div className="nx-notes-preview nx-scroll" aria-label="Preview"><NeyviaMessageBody text={text} /></div>
        </div>
      </section>
    </div>
  );
}

const IPHONE = { id: "iphone-16", name: "iPhone 16", platform: "ios", width: 393, height: 852, radius: 55, cutout: "island", statusBar: 54, home: "indicator", safe: { portrait: [59, 0, 34, 0], landscape: [0, 59, 21, 59] } };
const PIXEL = { id: "pixel-9", name: "Pixel 9", platform: "android", width: 412, height: 923, radius: 46, cutout: "punch", statusBar: 40, home: "gesture", safe: { portrait: [40, 0, 24, 0], landscape: [24, 0, 24, 40] } };

function Studio({ p }) {
  const landscape = p > 0.55 && p < 0.85;
  return (
    <div className="nx-tour-stage is-center nx-tour-phone">
      <div className="nx-tour-phone-label"><b>Mobile Studio</b><span>{IPHONE.name} · {landscape ? "landscape" : "portrait"}{p > 0.85 ? " · dark" : ""}</span><small>Sample app in the same phone frame</small></div>
      <Phone device={IPHONE} orientation={landscape ? "landscape" : "portrait"} dark={p > 0.85} scale={landscape ? 0.62 : 0.68}>
        <AppSketch spec={SAMPLE} items={["Water the tomatoes", "Repot the basil", "Order seeds"]} narrow />
      </Phone>
    </div>
  );
}

function PhoneChats({ p }) {
  const id = "tour:phone";
  const sessions = useMemo(() => exampleSessions(id, "Faster uploads on slow Wi-Fi", p > 0.88 ? "idle" : "working"), [p > 0.88]); // eslint-disable-line react-hooks/exhaustive-deps
  const tree = useMemo(() => buildTree(sessions, { policy: DEFAULT_CLEANUP }), [sessions]);
  const openChat = p > 0.42;
  const items = [item("i1", "user", { text: "Make the photo upload faster on slow Wi-Fi." })];
  if (p > 0.5) items.push(item("i2", "tool", { name: "Edit", category: "edit", title: "src/upload.ts", status: "ok" }));
  if (p > 0.64) items.push(item("i3", "assistant", { text: words("Photos are now resized on the phone before upload, so a 12 MB picture sends as about 900 KB. Tests pass.", span(p, 0.64, 0.88)) }, { streaming: p < 0.88 }));
  useExampleThread(id, { items, run: openChat && p < 0.88 ? { runId: "tour-phone", state: "running", startedAt: minutesAgo(0.3) } : null });
  return (
    <div className="nx-tour-stage is-center nx-tour-phone">
      <div className="nx-tour-phone-label"><b>Neyvia on your phone</b><span>Same chats, running on your PC</span><small>Open it from the browser over your private network</small></div>
      <Phone device={PIXEL} orientation="portrait" dark scale={0.62} app={null}>
        {openChat ? (
          <div className="nx-tour-phone-chat"><NxThread sessionId={id} appName="Neyvia" /></div>
        ) : (
          <div className="nx-side nx-tour-phone-side">
            <div className="nx-side-top"><div className="nx-brand"><ProviderMark id="neyvia" size={20} /><span>Neyvia</span></div></div>
            <nav className="nx-side-list">
              <SidebarLanes tree={tree} activeId={p > 0.34 ? id : null} onSelect={NOOP} now={Date.now()} rows={sessions} order="stable" />
            </nav>
          </div>
        )}
      </Phone>
    </div>
  );
}

function AsksFirst({ p }) {
  const id = "tour:asks";
  const approved = p > 0.68;
  const done = p > 0.9;
  const sessions = useMemo(() => exampleSessions(id, "Publish the 1.4 release", done ? "idle" : approved ? "working" : "waiting_approval"), [done, approved]);
  const items = [item("i1", "user", { text: "Tag 1.4 and push it." }), item("i2", "tool", { name: "terminal_exec", category: "command", title: "git tag v1.4", status: "ok" })];
  if (approved) items.push(item("i3", "tool", { name: "terminal_exec", category: "command", title: "git push origin main --tags", status: p > 0.8 ? "ok" : "running", output: "To github.com:you/pocket-garden.git\n * [new tag] v1.4 -> v1.4" }));
  if (p > 0.82) items.push(item("i4", "assistant", { text: "Pushed. v1.4 is on GitHub." }));
  const pending = p > 0.18 && !approved ? {
    requestId: "tour-approve", kind: "approval", title: "Neyvia wants to run a command", command: "git push origin main --tags",
    cwd: "C:\\Users\\you\\Projects\\pocket-garden", detail: "This sends your commits and the new tag to GitHub.", choices: ["approve", "deny"],
  } : null;
  const run = done ? null : { runId: "tour-ask", state: pending ? "waiting_approval" : "running", startedAt: minutesAgo(0.4), canStop: true, pendingRequest: pending };
  useExampleThread(id, { items, run });
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
    </div>
  );
}

function Help({ p }) {
  const id = "tour:help";
  const sessions = useMemo(() => exampleSessions(id, "Weekly plan", "idle"), []);
  useExampleThread(id, { items: [item("i1", "user", { text: "What's on this week?" }), item("i2", "assistant", { text: "Friday: the beta ships. Thursday: book the room." })] });
  const data = useLauncherData(sessions);
  const open = p > 0.14;
  const query = p > 0.5 ? typed("settings", span(p, 0.5, 0.66)) : typed("tour", span(p, 0.2, 0.32));
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
      {p > 0.02 && !open ? <div className="nx-tour-keys"><Kbd>{keys("Ctrl")}</Kbd><Kbd>K</Kbd></div> : null}
      {open ? <NxLauncher demo={{ query }} actions={data.actions} projects={data.projects} chats={data.chats} onRun={NOOP} /> : null}
    </div>
  );
}

// ---- managing it all: Night Shift, routines, what got better, memory, what's running, other PCs ----
// The list for while you're away, routines and other PCs mount the shipped parts that take their data as props (ListRow and the
// night tree, WorkflowPanel, OtherPcsTree, TransfersStrip). What got better, memory and What's running read the PC
// themselves, so their rows are drawn here with the same classes, primitives and models (switchedOnView,
// decidedLabel): the same look, on example data only.

/** A chat column with something pinned under the thread, where the chat shows it (a routine, What got better). */
function ChatWith({ session, children }) {
  return (
    <main className="nx-main">
      <ThreadHeader session={session} onBack={NOOP} phone={false} panels panelOpen={false} panelTab="workspace" onPanel={NOOP} floating={false} />
      <div className="nx-main-body">
        <NxThread sessionId={session.id} appName="Neyvia" />
        {children ? <div className="nx-tour-inchat">{children}</div> : null}
        <NxComposer sessionId={session.id} session={session} appName="Neyvia" onOpenChat={NOOP} />
      </div>
    </main>
  );
}

/** The title row a pane shows above its content. */
function PaneHead({ icon, title, sub }) {
  return <header className="nx-tour-panehead"><Icon as={icon} size={16} /><strong>{title}</strong>{sub ? <span>{sub}</span> : null}</header>;
}

const stepState = (p, start, end) => (p >= end ? "done" : p >= start ? "running" : "waiting");

function nightSummary(p) {
  const tasks = [
    { id: "deps", title: "Update the dependencies", harness: "codex", model: "GPT-5.6", needs: [], status: stepState(p, 0.08, 0.3), evidence: { type: "commit", hash: "4f1c9a2e77d0" } },
    { id: "flaky", title: "Fix the flaky upload test", harness: "claude-code", model: "Sonnet", needs: [], status: stepState(p, 0.12, 0.46), evidence: { type: "commit", hash: "b83e0d51c2aa" } },
    { id: "notes", title: "Write the 1.4 release notes", harness: "codex", model: "GPT-5.6", needs: ["deps"], status: stepState(p, 0.32, 0.66), evidence: { type: "file", path: "C:\\Users\\you\\Projects\\pocket-garden\\RELEASE.md" } },
    { id: "grid", title: "Speed up the photo grid", harness: "claude-code", model: "Sonnet", needs: ["flaky"], status: p >= 0.62 ? "blocked" : p >= 0.48 ? "running" : "waiting", reason: p >= 0.62 ? "The test phone went offline at 03:10" : "" },
    { id: "phone", title: "Check it on a phone", harness: "neyvia", needs: ["notes"], status: stepState(p, 0.68, 0.9), evidence: { type: "file", path: "C:\\Users\\you\\Projects\\pocket-garden\\phone-check.md" } },
    { id: "sign", title: "Sign the installer", owner: "owner", needs: ["notes"], status: "waiting" },
  ];
  const done = tasks.filter(task => task.status === "done").length;
  const hours = 0.5 + span(p, 0, 0.92) * 6.7;
  const tokens = Math.round(span(p, 0.05, 0.92) * 412000);
  const run = (id, share, seconds) => ({ knownRuns: Math.max(0, tasks.filter(task => task.harness === id && task.status !== "waiting").length), running: tasks.some(task => task.harness === id && task.status === "running"),
    reportedTokens: Math.round(tokens * share), elapsedSeconds: Math.round(hours * 3600 * seconds), maxTokens: id === "neyvia" ? null : 600000 * share });
  return {
    tasks,
    blocked: tasks.filter(task => task.status === "blocked"),
    waitingOnPerson: tasks.filter(task => task.owner === "owner"),
    needsReview: [],
    evidenceLinks: [],
    usage: { reportedTokens: tokens, inputTokens: Math.round(tokens * 0.31), cachedInputTokens: Math.round(tokens * 0.62), outputTokens: Math.round(tokens * 0.07), complete: true, attempts: done },
    perHarness: { codex: run("codex", 0.45, 0.4), "claude-code": run("claude-code", 0.45, 0.45), neyvia: run("neyvia", 0.1, 0.15) },
    elapsedSeconds: Math.round(hours * 3600 * 0.9),
    night: { startedAt: minutesAgo(hours * 60), elapsedSeconds: Math.round(hours * 3600) }, // no nightId: the mission timeline would read the PC
  };
}

function NightShift({ p }) {
  const summary = useMemo(() => nightSummary(p), [Math.round(p * 60)]); // eslint-disable-line react-hooks/exhaustive-deps
  const list = useMemo(() => awayList(shapeBoard(summary.tasks)), [summary]);
  return (
    <div className="nx-tour-stage nx-tour-pane">
      <PaneHead icon={Moon} title="Work on its own" sub="" />
      <Page label="Work on its own" tools={<><Segmented label="Work on its own" value="away" onChange={NOOP} options={[{ value: "together", label: "Several agents, one goal" }, { value: "away", label: "A list for while you're away" }]} /><span data-end=""><IconButton icon={MoreHorizontal} label="More for this list" /></span></>}>
        {list.needs.length ? <Section title="Needs you">{list.needs.map(row => <ListRow key={row.id} row={row} onOpen={NOOP} />)}</Section> : null}
        {list.came.length ? <Section title="What came out">{list.came.map(row => <ListRow key={row.id} row={row} onOpen={NOOP} />)}</Section> : null}
        {list.now.length ? <Section title="Being done now">{list.now.map(row => <ListRow key={row.id} row={row} onOpen={NOOP} />)}</Section> : null}
        {list.next.length ? <Section title="Up next">{list.next.map((row, index) => <ListRow key={row.id} row={row} number={index + 1} onOpen={NOOP} />)}</Section> : null}
      </Page>
    </div>
  );
}

const ROUTINE_STEPS = [
  { id: "read", title: "Read last week's sales", kind: "tool", tool: "neyvia.files.read", check: { op: "exists", path: "rows" } },
  { id: "chart", title: "Chart them by day", kind: "tool", tool: "neyvia.chart.render", check: { op: "file", path: "image" } },
  { id: "sum", title: "Write a short summary", kind: "agent", app: "claude-code", model: "Sonnet", check: { op: "contains", path: "text", value: "sales" } },
  { id: "note", title: "Save it to Notes", kind: "tool", tool: "neyvia.notes.write", check: { op: "file", path: "path" } },
];
const ROUTINE = {
  id: "weekly-sales", title: "Weekly sales summary", version: 1, steps: ROUTINE_STEPS,
  description: "Read sales.csv, chart last week by day, write three lines about it and save the result to Notes.",
  inputs: { file: { type: "string", default: "sales.csv", description: "The sales file" } },
};

function routineRun(p) {
  const start = 0.36;
  const each = 0.11;
  const steps = ROUTINE_STEPS.map((step, index) => {
    const status = stepState(p, start + index * each, start + (index + 1) * each);
    return { id: step.id, title: step.title, kind: step.kind, status: status === "done" ? "completed" : status === "running" ? "running" : "pending",
      check: status === "done" ? { passed: true } : null, elapsedMs: status === "done" ? [900, 2100, 8400, 600][index] : 0, tokens: status === "done" && step.kind === "agent" ? 2900 : 0 };
  });
  const finished = steps.every(step => step.status === "completed");
  return {
    runId: "tour-routine-1", workflowId: ROUTINE.id, workflowTitle: ROUTINE.title, workflowVersion: 1, sessionId: "tour:routines",
    status: finished ? "completed" : "running", startedAt: new Date(Date.now() - Math.round(12000 * span(p, 0.36, 0.8))).toISOString(), steps, workflow: ROUTINE, inputs: { file: "sales.csv" },
    outputs: finished ? { note: "Notes/Weekly sales.md" } : {}, totals: { tokens: finished ? 2900 : 0, elapsedMs: finished ? 12000 : 0 },
    folder: "C:\\Users\\you\\Neyvia\\routines\\weekly-sales",
  };
}

const ROUTINE_ASK = "Every Monday: read sales.csv, chart last week by day, write three lines about it and save that to Notes.";
function Routines({ p }) {
  const id = "tour:routines";
  const drafted = p >= 0.12;
  const running = p >= 0.36;
  const sessions = useMemo(() => exampleSessions(id, "Weekly sales summary", running && p < 0.8 ? "working" : "idle"), [running && p < 0.8]); // eslint-disable-line react-hooks/exhaustive-deps
  const items = [];
  if (p > 0.03) items.push(item("i1", "user", { text: ROUTINE_ASK }));
  if (drafted) items.push(item("i2", "assistant", { text: "Here it is as a routine: four steps, each with a check. Run it now, or save it and schedule it for Mondays." }));
  useExampleThread(id, { items });
  const draft = useMemo(() => (drafted && !running ? { workflow: ROUTINE, needsPerson: [], problems: [], source: "drafted", ok: true } : null), [drafted, running]);
  const latest = useMemo(() => (running ? routineRun(p) : null), [running, Math.round(p * 40)]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatWith session={sessions[0]}>
        <WorkflowPanel sessionId={id} runs={latest ? { [latest.runId]: latest } : {}} latest={latest} draft={draft} readError="" onChanged={NOOP} onDraftChange={NOOP} />
      </ChatWith>
    </div>
  );
}

const BETTER_ROWS = [
  { id: "b1", title: "PDF search reads only the pages it needs", kind: "tool", state: "live", decidedBy: "laya", decision: { confidence: 0.94 }, measure: { before: "2.4 s per search", after: "0.9 s per search" }, canRollBack: true },
  { id: "b2", title: "Weekly sales summary in 4 steps instead of 6", kind: "routine", state: "live", decidedBy: "owner", measure: { before: "6 steps, 41k tokens", after: "4 steps, 23k tokens" }, canRollBack: true },
  { id: "b3", title: "Smaller screenshots for LAYA", kind: "change", state: "rolled_back", rolledBackBy: "loop", measure: { before: "every check passed", after: "2 checks failed" }, canRollBack: false },
];

/** One "What got better" row, as the card draws it (NxRsiHistory.jsx). */
function BetterRow({ row, confirming, pressing }) {
  const live = row.state !== "rolled_back";
  return (
    <li className={`nx-rsi-row is-${row.state}`}>
      <div className="nx-rsi-line">
        <span className="nx-rsi-more"><DisclosureIcon open={false} /></span>
        <span className="nx-rsi-title" title={row.title}>{row.title}</span>
        <span className={`nx-rsi-state is-${row.state}`}>{live ? (row.kind === "tool" ? "New tool" : "In use") : "Undone"}</span>
        <span className="nx-rsi-who">{decidedLabel(row)}</span>
        <span className="nx-rsi-actions">{row.canRollBack && live && !confirming ? <Button size="sm" icon={RotateCcw} className={pressing ? "nx-tour-press" : ""}>Undo it</Button> : null}</span>
      </div>
      {confirming ? (
        <div className="nx-confirm" role="presentation">
          <div className="nx-confirm-words"><strong>Undo this change?</strong><p>Neyvia goes back to how it worked before it, and LAYA learns you did not want it.</p></div>
          <div className="nx-confirm-acts"><Button variant="warn" className="nx-tour-press" icon={RotateCcw}>Undo it</Button><Button>Keep it</Button></div>
        </div>
      ) : null}
      <p className="nx-rsi-measure"><span>{row.measure.before}</span><Icon as={ArrowRight} size={12} /><span>{row.measure.after}</span></p>
    </li>
  );
}

function Better({ p }) {
  const id = "tour:better";
  const sessions = useMemo(() => exampleSessions(id, "Weekly sales summary", "idle"), []);
  useExampleThread(id, { items: [item("i1", "user", { text: "Run the weekly sales summary." }), item("i2", "assistant", { text: "Done. The summary is in **Notes/Weekly sales.md**, with the chart." })] });
  const rolled = p >= 0.82;
  const rows = BETTER_ROWS.filter((_, index) => p >= 0.1 + index * 0.12)
    .map(row => (row.id === "b2" && rolled ? { ...row, state: "rolled_back", rolledBackBy: "owner", canRollBack: false } : row));
  const live = rows.filter(row => row.state !== "rolled_back").length;
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatWith session={sessions[0]}>
        {rows.length ? (
          <details className="nx-rsi" open aria-label="What got better">
            <summary><DisclosureIcon open /><strong>What got better</strong><span>{live} in use{rows.length > live ? `, ${rows.length - live} undone` : ""}</span></summary>
            <p className="nx-rsi-sub">What Neyvia changed about itself, each one measured first. You can undo any of them.</p>
            <ul className="nx-rsi-list">
              {rows.map(row => <BetterRow key={row.id} row={row} pressing={row.id === "b2" && p >= 0.5 && p < 0.62} confirming={row.id === "b2" && p >= 0.62 && !rolled} />)}
            </ul>
          </details>
        ) : null}
      </ChatWith>
    </div>
  );
}

const MEMORIES = [
  { id: "m1", key: "Project goal", content: "Ship the Pocket Garden beta by Friday.", kind: "intent", provider: true },
  { id: "m2", key: "Release day", content: "Releases go out on Fridays, never on a public holiday.", kind: "fact", provider: true, agent: true, from: 0.3 },
  { id: "m3", key: "Code style", content: "Small commits, each fix with its own test.", kind: "preference", provider: false },
];

function Memory({ p }) {
  const id = "tour:memory";
  const sessions = useMemo(() => exampleSessions(id, "Plan the 1.4 release", "idle"), []);
  const items = [item("i1", "user", { text: "Remember that our releases go out on Fridays, never on a public holiday." })];
  if (p > 0.16) items.push(item("i2", "tool", { name: "neyvia.memory.remember", category: "edit", title: "Remember: Release day", status: p > 0.26 ? "ok" : "running", output: "Saved on this PC · used when you plan a release" }));
  if (p > 0.3) items.push(item("i3", "assistant", { text: words("Saved. I'll use it whenever we plan a release. You can see, change or forget it under Memory.", span(p, 0.3, 0.44)) }, { streaming: p < 0.44 }));
  useExampleThread(id, { items });
  const shown = MEMORIES.filter(row => p >= (row.from || 0));
  const query = p >= 0.52 ? typed("plan the 1.4 release", span(p, 0.52, 0.64)) : "";
  const recalled = p >= 0.66;
  const forgetting = p >= 0.82;
  // Before the Forget, scroll the panel down to the last memory so its confirm shows.
  const panel = useRef(null);
  useEffect(() => {
    const node = panel.current;
    if (node) node.scrollTop = (node.scrollHeight - node.clientHeight) * span(p, 0.7, 0.76);
  }, [p]);
  return (
    <div className="nx-tour-os">
      <TourSidebar sessions={sessions} activeId={id} />
      <ChatColumn session={sessions[0]} />
      <aside className="nx-tour-panel nx-tour-memory nx-chat-panel" aria-label="Beside the chat">
        <header className="nx-chat-panel-head">Details</header>
        <ChatCard id="memory" icon={Brain} title="Memory" open onToggle={NOOP}>
        <section className="nx-memory" aria-label="Memory" ref={panel}>
          <header className="nx-memory-head"><div><h2><Icon as={Brain} size={18} /> Memory</h2><p>you · pocket-garden</p></div></header>
          <p className="nx-memory-note">Instructions and the project map are shared with chats in this project when agent context is allowed. Relevant memories include their sources; corrections replace earlier versions.</p>
          <div className="nx-memory-list">
            {shown.map(row => (
              <article key={row.id} className={`nx-memory-row${row.from && p < row.from + 0.08 ? " nx-tour-new" : ""}`}>
                <h3>{row.key}</h3><p className="nx-memory-content">{row.content}</p>
                <span className="nx-memory-meta">{{ intent: "Lasting instruction", fact: "Fact", preference: "Preference" }[row.kind]} · Active · {row.provider ? "Agent context allowed" : "Local only"}{row.agent ? " · Saved by the agent" : ""}</span>
                <details><summary>When and why</summary><p>Source: saved in this example project.</p></details>
                <div className="nx-memory-actions"><button type="button" tabIndex={-1}>Edit</button><button type="button" tabIndex={-1} className={row.id === "m3" && p >= 0.74 && !forgetting ? "nx-tour-press" : ""}>Forget</button></div>
                {row.id === "m3" && forgetting ? (
                  <div className="nx-memory-confirm"><p>Forget this memory? Its saved content and cues will be removed.</p>
                    <button type="button" tabIndex={-1} className="nx-tour-press">Forget this memory</button><button type="button" tabIndex={-1}>Keep memory</button></div>
                ) : null}
              </article>
            ))}
          </div>
          <div className="nx-memory-preview nx-tour-recall">
            <label>Check what comes to mind<input value={query} readOnly tabIndex={-1} placeholder="What are you working on?" /></label>
            <button type="button" className={p >= 0.64 && !recalled ? "nx-tour-press" : ""}>Preview recall</button>
            {recalled ? <div role="presentation"><p>2 recalled · 61/256 tokens · local</p><p>Release day: release, plan</p><p>Project goal: always included</p></div> : null}
          </div>
        </section>
        </ChatCard>
      </aside>
    </div>
  );
}

const RUNNING_ROWS = [
  { id: "r1", app: "claude-code", title: "Fix the sign-in redirect", line: "Editing src/auth/redirect.ts", where: "shop", time: "for 6 min" },
  { id: "r2", app: "codex", title: "Write the 1.4 release notes", line: "Reading the commits since 1.3", where: "shop", time: "for 22 min" },
];

function switchedItems(p) {
  const speechOff = p >= 0.66;
  return {
    items: [
      { id: "speech", group: "services", on: !speechOff, name: "Speech engine", what: "Turns your voice into text, on this PC's graphics card.", detail: speechOff ? "Stopped. It starts again the next time you talk to Neyvia." : "Uses 2.1 GB of graphics memory", state: speechOff ? "Off" : "Loaded", control: { by: "service", label: speechOff ? "Start" : "Stop" } },
      { id: "laya", group: "services", on: true, name: "LAYA", what: "Looks at app screens for your agents, on a small local model.", state: "Ready", control: { by: "service", label: "Stop" } },
      { id: "reminder", group: "scheduled", on: true, name: "Send the release notes", what: "A reminder in Fix the sign-in redirect.", detail: "Tomorrow at 09:00", state: "Scheduled", control: { by: "service", label: "Cancel" } },
      { id: "share", group: "sharing", on: true, name: "Renders folder", what: "Studio PC can take files from it.", state: "Shared", control: { by: "service", label: "Stop sharing" } },
      { id: "night", group: "switches", on: true, name: "Work on its own", what: "Starts tonight's list at 23:00, within the budget you set.", state: "On", control: { by: "settings", label: "Turn off" } },
    ],
  };
}

function Running({ p }) {
  const items = switchedItems(p).items, off = items.filter(item => !item.on);
  return (
    <div className="nx-tour-stage nx-tour-pane">
      <section className="nx-tour-am" aria-label="Activity">
        <Page width="work">
          <Section title="Working">{RUNNING_ROWS.map(row => <Row key={row.id} mark={<ProviderMark id={markForHarness(row.app)} size={18} />} title={row.title} where={row.where} line={row.line} meta={row.time} />)}</Section>
          <Section title="Running in the background">{items.filter(item => item.on).map(item => <SwitchedRow key={item.id} item={item} pressed={item.id === "speech" && p >= 0.54 && p < 0.66} />)}</Section>
          {off.length ? <Fold label={`Off (${off.length})`} open><div>{off.map(item => <SwitchedRow key={item.id} item={item} />)}</div></Fold> : null}
        </Page>
      </section>
    </div>
  );
}

const PCS = {
  devices: [
    { id: "studio", name: "Studio PC", status: "paired", online: true },
    { id: "laptop", name: "Travel laptop", status: "paired", online: false },
    { id: "office", name: "Office desktop", status: "waiting" },
  ],
};
const RENDERS = [
  { name: "trailer-final.mp4", size: "1.8 GB", kind: "video" },
  { name: "trailer-v3.mp4", size: "1.7 GB", kind: "video" },
  { name: "poster.png", size: "6.2 MB", kind: "image" },
  { name: "shot-list.pdf", size: "240 KB", kind: "pdf" },
];

function RemotePcs({ p }) {
  const open = p >= 0.12;
  const taking = p >= 0.34;
  const total = 1.8 * 1024 ** 3;
  const done = Math.round(total * span(p, 0.36, 0.62));
  const transfer = taking ? [{
    id: "t1", direction: "take", deviceName: "Studio PC", name: "trailer-final.mp4", from: "D:\\Renders\\trailer-final.mp4", to: "C:\\Users\\you\\Videos\\trailer-final.mp4",
    status: p >= 0.62 ? "done" : "running", done, size: total, bytesPerSecond: 96 * 1024 ** 2, updatedAt: new Date().toISOString(), finishedAt: p >= 0.62 ? new Date().toISOString() : "",
  }] : [];
  const sharing = p >= 0.68;
  return (
    <div className="nx-tour-stage nx-tour-pane nx-tour-pcs">
      <PaneHead icon={Monitor} title="Files" sub="Your other PCs, beside this one's folders" />
      <div className="nx-tour-pcs-body">
        <div className="nx-tour-pcs-tree"><OtherPcsTree data={PCS} current={open ? "studio" : null} onOpen={NOOP} /></div>
        <div className="nx-tour-pcs-main">
          {open ? (
            <>
              <div className="nx-tour-pcs-path"><Icon as={Laptop} size={14} /><strong>Studio PC</strong><span>› Renders</span><span className="nx-head-spacer" /><small>Shared by its owner · read only</small></div>
              <ul className="nx-tour-pcs-files">
                {RENDERS.map((file, index) => (
                  <li key={file.name} className={index === 0 && p >= 0.24 && p < 0.36 ? "is-picked" : ""}>
                    <Icon as={file.kind === "pdf" ? FileText : file.kind === "image" ? FileImage : Film} size={15} />
                    <span>{file.name}</span><small>{file.size}</small>
                    {index === 0 ? <Button size="sm" icon={ArrowDownToLine} className={p >= 0.24 && p < 0.36 ? "nx-tour-press" : ""}>Take</Button> : null}
                  </li>
                ))}
              </ul>
            </>
          ) : <p className="nx-tour-pcs-hint">Pick a PC on the left to see what it shares.</p>}
          <TransfersStrip transfers={transfer} onShow={NOOP} />
          {sharing ? (
            <section className="nx-rm-card nx-tour-remote" aria-label="Use an app on another PC">
              <header className="nx-rm-card-head"><h3>Using an app on another PC</h3></header>
              <div className="nx-tour-remote-row">
                <Icon as={MonitorPlay} size={16} />
                <span><strong>DaVinci Resolve on Studio PC</strong><small>You see its window and click in it from here · ends in 25 min</small></span>
                <Button size="sm" icon={Square}>Stop now</Button>
              </div>
              <p className="nx-rm-note">That PC shows a warning window with Stop now the whole time, and nothing is shared until its owner chooses the app.</p>
            </section>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** Chapter id → scene. The chapters and their words live in config/neyvia_onboarding.json. */
export const SCENES = {
  laya: LayaLook,
  look: LookScene,
  watching: WatchingScene,
  nightshift: NightShift,
  better: Better,
  routines: Routines,
  memory: Memory,
  running: Running,
  remote: RemotePcs,
  factory: FactoryScene,
  connectors: ConnectorsScene,
  images: ImagesScene,
  placement: PlacementScene,
  basics: Basics,
  launcher: Launcher,
  workspace: Workspace,
  orchestration: Missions,
  manuals: Manuals,
  claudemod: ClaudeMod,
  codexskills: CodexSkills,
  missions: Missions,
  pdf: Pdf,
  notes: Notes,
  studio: Studio,
  phone: PhoneChats,
  lab: AsksFirst,
  help: Help,
};
