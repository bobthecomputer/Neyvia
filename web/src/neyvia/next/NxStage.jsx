import { Suspense } from "react";
import { AppWindow, ChevronLeft } from "lucide-react";

import { StagePane } from "./NxPanes.jsx";
import { Button, CloseButton, Icon, IconButton } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { goBack } from "./nxTrail.js";
import { SHELL_APPS, findApp, useApps } from "./nxApps.js";
import { TOOL_TITLES, NxToolScreen, isToolScreen } from "./NxToolScreens.jsx";
import { AskButton, CommentState, CommentsLayer } from "./NxComments.jsx";
import { StageMenu } from "./NxStageMenu.jsx";
import { StageMenuSlot, useStageMenuSlot } from "./nxStageMenuSlot.js";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { Page } from "./NxPage.jsx";
import { lazyScreen as lazy, SurfaceBoundary } from "./nxLazyScreen.jsx";
import { OwnerOnly, useGuest } from "./NxOwnerOnly.jsx";
import { AppNotHere, useAppAddress } from "./NxPageAddress.jsx";

// The stage: an app or a pane fills the main area while the conversation
// docks beside it (NxShell owns the dock). App screens load on demand so the
// chat bundle stays small.

// App id -> its user side. An app the registry marks ready without an entry
// here is usable by the model only; the stage says so.
const APP_VIEWS = {
  "scroll-generator": lazy(() => import("./NxScrollStudy.jsx").then(module => ({ default: module.NxScrollStudy }))),
  pdf: lazy(() => import("./NxPdfApp.jsx").then(module => ({ default: module.NxPdfApp }))),
  awareness: lazy(() => import("./NxAwareness.jsx").then(module => ({ default: module.NxAwareness }))),
  notes: lazy(() => import("./NxNotesApp.jsx").then(module => ({ default: module.NxNotesApp }))),
  files: lazy(() => import("./NxFilesApp.jsx").then(module => ({ default: module.NxFilesApp }))),
  "mobile-studio": lazy(() => import("./NxMobileStudio.jsx").then(module => ({ default: module.NxMobileStudio }))),
  "image-studio": lazy(() => import("./NxImageStudio.jsx").then(module => ({ default: module.NxImageStudio }))),
  browser: lazy(() => import("./NxBrowser.jsx").then(module => ({ default: module.NxBrowser }))),
  "hill-climb": lazy(() => import("./NxEvolver.jsx").then(module => ({ default: module.NxEvolver }))),
  laya: lazy(() => import("./NxLaya.jsx").then(module => ({ default: module.NxLayaApp }))),
  security: lazy(() => import("./NxSecurity.jsx").then(module => ({ default: module.NxSecurity }))),
  decompile: lazy(() => import("./NxDecompile.jsx").then(module => ({ default: module.NxDecompile }))),
  // The 3D studio is Game Dev's Browser 3D scene editor, opened on its own.
  ...gameDevViews(["godot", "unity", "roblox", "asset-checks", "playtest", "3d-studio"]),
  ...Object.fromEntries(SHELL_APPS.map(app => [app.id, app.view])),
};

// Registry apps whose user side is a tool screen (NxToolScreens), reused as is.
const APP_ALIASES = { research: "citecraft" };

// The Game Dev suite is one screen (NxGameDev.jsx) with a tab per editor; each launcher app opens its tab.
function gameDevViews(apps) {
  return Object.fromEntries(apps.map(app => [app, lazy(() => import("./NxGameDev.jsx").then(module => ({
    default: function GameDevApp(props) { return <module.NxGameDev {...props} app={app} />; },
  })))]));
}

// Apps of the shell itself, not in the launcher registry.
const APP_TITLES = { browser: "Browser", "3d-studio": "3D Studio", laya: "LAYA", research: "Research", "image-studio": "Image Studio", ...Object.fromEntries(SHELL_APPS.map(app => [app.id, app.name])) };

const PANE_TITLES = { question: "Question", "main-chat": "Main chat", "task-history": "Activity", diff: "Changes", file: "File", artifact: "Artifact", terminal: "Terminal", browser: "Browser", mission: "Work on its own", replay: "History", builder: "Projects", accounts: "Settings", runtime: "Settings", settings: "Settings", preview: "Preview", outputs: "Outputs", perception: "What the agent sees", agentview: "Agent at work", sessions: "Watch together", usage: "Settings", agents: "Activity", parallel: "Work on its own", live: "Live output", runboard: "Who's on it", team: "Team", undo: "Undo changes" };

/** An app added from the Store, at the address the PC gives for it here. */
function StoreApp({ app, label, query = "" }) {
  const { src, error, code } = useAppAddress({ application: app });
  if (error) return <AppNotHere error={error} code={code} />;
  return src ? <iframe className="nx-store-app-frame" title={label || app} src={`${src}${query}`} /> : <PaneLoading what={label || "this app"} shape="frame" />;
}

function AppBody({ stage, session, nav, onShowChat, readOnly }) {
  const { suites } = useApps();
  const found = findApp(suites, stage.app);
  const View = APP_VIEWS[stage.app];
  const tool = APP_ALIASES[stage.app] || stage.app;
  if (stage.type === "app" && stage.target?.sourceApplication === stage.app) return <StoreApp app={stage.app} label={stage.target.label} query={stage.target.query} />;
  // Tool screens (App Factory, Harnesses, Lab…) run here unchanged, on the same backend (NxToolScreens).
  if (!View && (isToolScreen(tool) || tool === "agent")) {
    return <NxToolScreen app={tool} target={stage.target} session={session} nav={nav} onShowChat={onShowChat} readOnly={readOnly} />;
  }
  // A user side that exists opens when asked (the model's pdf.open), whatever the registry says.
  if (View) {
    return <Suspense fallback={<PaneLoading what={found?.app.name || APP_TITLES[stage.app] || "this app"} shape={stage.app === "browser" ? "frame" : stage.app === "files" ? "rows" : "page"} />}><View target={stage.target} session={session} nav={nav} onShowChat={onShowChat} /></Suspense>;
  }
  return (
    <div className="nx-pane-honest">
      <Icon as={AppWindow} size={22} />
      <strong>{found?.app.name || stage.app}</strong>
      <p>{found?.app.status === "ready"
        ? "The model can already use this app. Its screen is not in this build of the interface yet."
        : found?.app.status === "unknown"
          ? "Your PC hasn't said yet whether this app is ready. This page updates when it answers."
          : "There is no screen for this app yet."}</p>
    </div>
  );
}

// Screens the PC opens to its owner only: every app, and the panes that run something or read its files.
const OWNER_PANES = new Set(["terminal", "browser", "mission", "parallel", "main-chat", "preview", "file", "question", "perception"]);

export function stageTitle(stage, suites) {
  if (!stage) return "";
  if (stage.type === "app" && stage.target?.sourceApplication === stage.app) return stage.target.label || stage.app;
  if (stage.type === "pane" && stage.kind === "preview" && String(stage.target || "").startsWith("remote")) return "Apps on other PCs";
  if (stage.type === "pane") return PANE_TITLES[stage.kind] || stage.kind;
  return findApp(suites, stage.app)?.app.name || TOOL_TITLES[stage.app] || APP_TITLES[stage.app] || stage.app;
}

/** What the bar says after the name: the file a pane is about, or the chat a history belongs to. Nothing else has one. */
const NAMED_BY_TARGET = new Set(["file", "artifact", "diff", "undo"]);
const isPath = value => /^([A-Za-z]:[\\/]|\/|~[\\/])/.test(value);
const lastPart = value => value.split(/[\\/]/).filter(Boolean).pop() || value;
function stageDetail(stage, session) {
  if (stage.type !== "pane") return "";
  if (stage.kind === "replay") return session?.title || "";
  const target = String(stage.target || "");
  return NAMED_BY_TARGET.has(stage.kind) && !/^\s*\{/.test(target) ? target : "";
}

/** What a person calls the open thing: a file goes by its own name, everything else by its screen's. */
export function stageName(stage, suites) {
  const detail = stageDetail(stage);
  return detail && (stage.kind === "file" || stage.kind === "artifact") ? lastPart(detail) : stageTitle(stage, suites);
}

/**
 * One open app or pane, in whatever place it has (NxPlacement draws the
 * window; this is its title bar and body). The bar is the same everywhere: the
 * name, Ask, one Menu, close. `place` is how the window moves ({ onPlace,
 * onRestore }); `headProps` make the bar a drag handle. Beside a chat the bar also
 * holds the chat's tabs (`tabs`), and the open one is the title.
 */
export function NxStage({ stage, session, chatDocked, onToggleChat, phone, nav, placement = "main", place = null, headProps = null, tabs = null, onClose = os.closeStage, readOnly = false }) {
  const { suites } = useApps();
  const guest = useGuest();
  const detail = stageDetail(stage, session);
  // A file is called by its own name, with the whole path on hover; a chat's changes keep "Changes" and the file after it.
  const named = detail && (stage.kind === "file" || stage.kind === "artifact");
  const title = stageName(stage, suites);
  const after = named ? "" : isPath(detail) ? lastPart(detail) : detail;
  const behind = new URLSearchParams(globalThis.location?.search || "").get("chat") ? "Back to chat" : "Back to home";
  const { slot, items: appItems } = useStageMenuSlot();
  return (
    <section className="nx-stage" aria-label={title} data-placement={placement}>
      <header className={`nx-stage-head${headProps ? " is-handle" : ""}`} {...(headProps || {})}>
        {phone ? <IconButton icon={ChevronLeft} label="Back" onClick={() => (window.history.state?.nxInner ? goBack() : onClose())} /> : null}
        {tabs || <div className="nx-stage-title">
          <strong role="heading" aria-level={placement === "main" || placement === "full" ? 1 : 2} title={named ? detail : stage.kind === "diff" ? "This chat's git changes" : undefined}>{title}</strong>
          {after && placement !== "bubble" ? <span title={detail}>{after}</span> : null}
        </div>}
        <div className="nx-head-spacer" />
        <CommentState stage={stage} />
        {placement === "full" && place && !phone ? <Button size="sm" title={`${behind} (Esc)`} onClick={place.onRestore}>{behind}</Button> : null}
        {phone || guest ? null : <AskButton stage={stage} session={session} title={title} />}
        <StageMenu stage={stage} title={title} phone={phone} placement={placement} onPlace={place?.onPlace} onRestore={place?.onRestore} appItems={appItems}
          onShowChat={!phone && placement === "main" && onToggleChat && !chatDocked ? onToggleChat : null} />
        {!phone ? <CloseButton label={`Close ${title}`} onClick={onClose} /> : null}
      </header>
      <div className="nx-stage-body" data-seen-surface={stage.type === "pane" ? stage.kind : stage.app} key={stage.type === "pane" ? `${stage.kind}:${stage.target}` : stage.app}>
        <StageMenuSlot.Provider value={slot}><SurfaceBoundary name={title}>{guest && (stage.type !== "pane" || OWNER_PANES.has(stage.kind)) ? <Page label={title}><OwnerOnly>Only the owner of this PC can use {title}. You can read the chats here.</OwnerOnly></Page>
          : stage.type === "pane" ? <StagePane title={title} kind={stage.kind} target={stage.target} request={stage.request} session={session} nav={nav} /> : <AppBody stage={stage} session={session} nav={nav} onShowChat={chatDocked ? undefined : onToggleChat} readOnly={readOnly} />}</SurfaceBoundary></StageMenuSlot.Provider>
      </div>
      <CommentsLayer stage={stage} session={session} title={title} />
    </section>
  );
}
