import { Suspense } from "react";
import { FileText } from "lucide-react";

import { ThreadItems } from "./NxThread.jsx";
import { MainChatFirst } from "./NxMainChat.jsx";
import { ObservedPane } from "./NxPaneObserver.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { PaneNote } from "./NxPaneNote.jsx";
import { lazyScreen } from "./nxLazyScreen.jsx";
import { launcherProjects } from "./nxShellLauncher.js";
import { os } from "./nxOsStore.js";

// Each pane's code arrives when it is first opened (or early, from nxPreloadScreens), so the first screen pays for none of them.
const NxSessionsPane = lazyScreen(() => import("./NxSessionsPane.jsx"), "NxSessionsPane");
const NxArtifactPane = lazyScreen(() => import("./NxArtifactPane.jsx"), "NxArtifactPane");
const NxOutputs = lazyScreen(() => import("./NxOutputs.jsx"), "NxOutputs");
const NxPerception = lazyScreen(() => import("./NxPerception.jsx"), "NxPerception");
const NxFilePane = lazyScreen(() => import("./NxFilePane.jsx"), "NxFilePane");
const NxPreviewPane = lazyScreen(() => import("./NxPreviewPane.jsx"), "NxPreviewPane");
const NxLivePreview = lazyScreen(() => import("./NxLivePreview.jsx"), "NxLivePreview");
const NxRunDeck = lazyScreen(() => import("./NxRunDeck.jsx"), "NxRunDeck");
const NxQuestionPane = lazyScreen(() => import("./NxQuestionPane.jsx"), "NxQuestionPane");
const NxRemote = lazyScreen(() => import("./NxRemote.jsx"), "NxRemote");
const NxAgentsOverview = lazyScreen(() => import("./NxAgentsOverview.jsx"), "NxAgentsOverview");
const NxTerminalPane = lazyScreen(() => import("./NxTerminalPane.jsx"), "NxTerminalPane");
const NxBuilder = lazyScreen(() => import("./NxBuilder.jsx"), "NxBuilder");
const NxWork = lazyScreen(() => import("./NxWork.jsx"), "NxWork");
const NxReplay = lazyScreen(() => import("./NxReplay.jsx"), "NxReplay");
const NxUndoPane = lazyScreen(() => import("./NxUndoPane.jsx"), "NxUndoPane");
const NxSettings = lazyScreen(() => import("./NxSettings.jsx"), "NxSettings");
const NxWorkspaceDiff = lazyScreen(() => import("./NxWorkspaceDiff.jsx"), "NxWorkspaceDiff");
const NxWorkspacePanel = lazyScreen(() => import("./NxWorkspacePanel.jsx"), "NxWorkspacePanel");
const NxTeamPane = lazyScreen(() => import("./NxTeamPane.jsx"), "NxTeamPane");
const NxAgentRun = lazyScreen(() => import("./agentview/NxAgentView.jsx"), "NxAgentRun");
const BrowserPane = lazyScreen(() => import("./NxBrowserStage.jsx"), "BrowserPane");
/** The panes people open most: fetched while Home is idle. */
export const PRELOAD_PANES = [NxAgentsOverview, NxSettings, NxOutputs, NxFilePane, NxWork, BrowserPane, NxWorkspacePanel];

// What `pane.show {kind, target}` puts on the stage: a real surface for every
// kind (git diff, the workspace, a web page, a file editor, an agent's
// artifact, a live terminal, the runtime matrix, the app an agent drives).
// Each pane is an ObservedPane: when a pane.show event asked for it, the pane
// that really mounted acknowledges it with what it shows (NxPaneObserver.jsx).

const isUrl = value => /^https?:\/\//i.test(String(value || ""));

// Panes with a runtime of their own report it themselves; every other pane is its own DOM content.
const explicitPane = (kind, target) => ["file", "artifact", "browser", "terminal"].includes(kind)
  || (kind === "preview" && !String(target || "").startsWith("remote"))
  || (kind === "outputs" && !!target && !["all", "file", "diff", "image", "report", "receipt"].includes(target));

/** The pane for a stage, observed when a pane.show event asked for it. */
export function StagePane({ kind, target, request, session, nav, title }) {
  return (
    <Suspense fallback={<PaneLoading what={title || "this screen"} shape={kind === "settings" ? "form" : ["browser", "preview", "terminal", "file"].includes(kind) ? "frame" : "rows"} />}>
      <ObservedPane request={request} kind={kind} explicit={explicitPane(kind, target)}>
        <PaneView kind={kind} target={target} session={session} nav={nav} />
      </ObservedPane>
    </Suspense>
  );
}

export function PaneView({ kind, target, session, nav }) {
  switch (kind) {
    case "question":
      return <NxQuestionPane key={target} target={target} />;
    case "main-chat": // before the main chat exists; afterwards it is a chat like any other
      return <MainChatFirst onOpenChat={nav.onOpenChat} />;
    case "undo":
      return <NxUndoPane target={target} onOpenChat={nav.onOpenChat} />;
    // Accounts, Connections and Usage are groups of Settings with their own ways in.
    case "accounts":
      return <NxSettings home={["pcs", "other-pcs"].includes(target) ? "pcs" : "account"} rows={nav.rows} />;
    case "settings":
      return <NxSettings target={target} rows={nav.rows} />;
    case "builder":
      return <NxBuilder rows={nav.rows} target={target} onOpenChat={nav.onOpenChat} onNewChat={nav.onNewChat} />;
    case "replay":
      return <NxReplay key={target || session?.id} sessionId={target || session?.id} title={session?.title} />;
    case "browser":
      return <BrowserPane target={target} session={session} />;
    case "diff":
      if (!session) return <PaneNote icon={FileText} title="Open a chat to see its diff" target={target} refused>Diffs are read from the open chat's workspace.</PaneNote>;
      if (!target || target === "workspace" || target === session.cwd) return <NxWorkspacePanel key={session.id} session={session} />;
      return (
        <NxWorkspaceDiff sessionId={session.id} change={{ path: target }} index={0} total={1} version={0}
          onBack={() => os.showPane("diff", "workspace")} onStep={() => {}} />
      );
    case "file":
      if (isUrl(target)) return <NxArtifactPane target={target} />;
      return <NxFilePane target={target} />;
    case "artifact":
      return <NxArtifactPane target={target} />;
    case "terminal":
      return <NxTerminalPane target={target} session={session} />;
    case "runtime":
      return <NxSettings home="connections" rows={nav.rows} />;
    case "usage":
      return <NxSettings home="usage" rows={nav.rows} />;
    case "agents":
    case "task-history": // its old name, still used by links and by agents; the target is the chat whose steps to show
      return <NxAgentsOverview onOpenChat={nav.onOpenChat} target={target} />;
    case "preview":
      // "remote", "remote:host" or "remote:<connection>": an app on another PC, live (plan 15 T19).
      if (String(target || "").startsWith("remote")) return <NxRemote target={target} />;
      return <NxPreviewPane target={target} session={session} />;
    case "outputs":
      return <NxOutputs key={target} target={target} session={session} />;
    case "live": {
      // A chat's live preview (target = chat id, else the open chat): the newest image, page or local server its run made.
      // preview.show_user sends "<chat id>|<address>" (or just the address): that page is shown first (plan 41 L4).
      const value = String(target || "");
      const cut = value.indexOf("|");
      const address = cut >= 0 ? value.slice(cut + 1) : /^https?:\/\//i.test(value) ? value : "";
      const chat = cut >= 0 ? value.slice(0, cut) || session?.id : address ? session?.id : value || session?.id;
      return <NxLivePreview key={`${chat}|${address}`} sessionId={chat} prefer={address} />;
    }
    case "runboard":
      // One chat's run board beside it (target = chat id, else the open chat): every agent as a card, its images, LAYA.
      return <NxRunDeck key={target || session?.id} sessionId={target === "choose" ? "" : target || session?.id} ThreadItems={ThreadItems} rows={nav.rows} />;
    case "perception":
      return <NxPerception key={target} target={target} />;
    case "sessions":
      // Every running session side by side (plan 29): live tails, checklist, tokens, mod chips and actions.
      return <NxSessionsPane nav={nav} target={target} />;
    case "team":
      // A live team's captures, large (target = "teamId|artifactId|file"): the newest version plays as a loop.
      return <NxTeamPane key={String(target || "").split("|")[0]} target={target} rows={nav.rows} onOpenChat={nav.onOpenChat} />;
    case "agentview":
      // One agent run, live and as a time-lapse (target = run key, or its computer-use session / chat id).
      return <NxAgentRun key={target} target={target} />;
    case "mission":
    case "parallel":
      // "Work on its own": several agents on one goal, and the list for while you're away. nxWorkPlace reads the target
      // (a tab, a team's id, "new[:folder]", "plan", a parallel run's id).
      return <NxWork kind={kind} target={target} folders={launcherProjects(nav.rows)} onOpenChat={nav.onOpenChat} />;
    default:
      return <PaneNote icon={FileText} title="This screen does not exist" target={target || kind} refused />;
  }
}
