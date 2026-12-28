import { ErrorNotice } from "./NxErrorNotice.jsx";
import { ExternalLink } from "lucide-react";
import { useEffect, useState } from "react";
import { act, attachRuntime, openInSearch, returnToAgent, runtimeProblem, useBrowser } from "./nxBrowserApi.js";
import { isDesktopApp } from "./nxApi.js";
import { AgentLive, SideLine, useProjection } from "./NxBrowserParts.jsx";
import { NativeSlot } from "./NxBrowser.jsx";
import { NxSearchMarks } from "./NxMarks.jsx";
import { OwnedBrowserPane, pageProjection } from "./NxBrowserPane.jsx";
import { usePaneObservation } from "./NxPaneObserver.jsx";
import { PaneNote } from "./NxPaneNote.jsx";
import { Button } from "./nxPrimitives.jsx";
import "./nxBrowser.css";

const isUrl = value => /^https?:\/\//i.test(String(value || ""));

/** The browser pane: a page by address, or a tab Neyvia owns (Paul's or an agent's). */
export function BrowserPane({ target, session }) {
  if (isUrl(target)) return <OwnedBrowserPane target={target} />;
  return <OwnedTabPane target={target} session={session} />;
}

function NativeOwnerHandoff({ tab }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const waiting = tab.ownerTask?.status === "needs_owner";
  if (!waiting && !tab.fromAgent) return null;
  const resume = async () => {
    setBusy(true); setError("");
    try {
      if (tab.fromAgent) { await returnToAgent(tab); return; }
      const result = await act("task.resume", { taskId: tab.ownerTask.taskId });
      if (result.status === "needs_owner") setError("The page still needs your help. Resolve its check here, then resume.");
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  };
  if (tab.fromAgent && !waiting) {
    // The pane's side line above already says whose page this is and what the agent asked; only the action is left.
    return <div className="nx-br-agent-banner is-handed">
      {error || tab.handBackError ? <p role="alert">{(<ErrorNotice error={error || tab.handBackError} />)}</p> : null}
      <Button size="sm" variant="primary" disabled={busy || tab.status === "returning"} onClick={() => void resume()}>
        {busy || tab.status === "returning" ? "Handing back…" : tab.backRequested ? "Return to the agent (it asks)" : "Return to the agent"}</Button>
    </div>;
  }
  const say = tab.fromAgent
    ? (waiting ? (tab.ownerTask.reason === "sign_in" ? "Sign in on the page as usual (your saved sign-ins work here), then hand it back. The agent continues signed in." : "Do what the agent asked on the page, then hand it back.")
      : "You have this page in Search, your own browser. The agent waits until you hand it back.")
    : tab.ownerTask.prompt;
  return <div className="nx-br-agent-banner is-waiting">
    <div className="nx-br-agent-say"><strong>{waiting ? "This task needs your help" : "Your page"}</strong><span>{say}</span>{error || tab.handBackError ? <p role="alert">{(<ErrorNotice error={error || tab.handBackError} />)}</p> : null}</div>
    <Button size="sm" variant={tab.fromAgent ? "primary" : undefined} disabled={busy || tab.status === "returning"} onClick={() => void resume()}>
      {busy || tab.status === "returning" ? (tab.fromAgent ? "Handing back…" : "Resuming…") : tab.fromAgent ? "Return to the agent" : "Resume task"}</Button>
  </div>;
}

function OwnedTabPane({ target, session }) {
  const { state, error } = useBrowser();
  const observation = usePaneObservation();
  const tab = state?.tabs?.find(row => row.id === target);
  const projection = useProjection(tab);
  const value = projection.status === "ready" ? projection.value : null;
  useEffect(() => {
    if (tab && value) void observation.report({ runtimeId: `browser:${tab.engine || "webview2"}:${tab.id}`, content: pageProjection(value) });
  }, [observation, tab?.id, tab?.engine, value]);
  useEffect(() => {
    if (projection.status === "error" && !value) observation.fail(projection.error || "The page could not be read");
  }, [observation, projection.status, projection.error, value]);
  useEffect(() => { if (tab && tab.live === false) observation.withdraw(); }, [observation, tab?.live]);
  // An agent hands a tab here (browser.task.pause) to be signed in or checked: in the desktop app its page can move
  // into a visible tab, the only place Paul types a password, so attach the page view once.
  const desktop = isDesktopApp();
  useEffect(() => { if (desktop) void attachRuntime().catch(() => {}); }, [desktop]);
  if (!tab) return <PaneNote icon={ExternalLink} title="Select an owned browser tab" target={target} refused>{(error ? (<ErrorNotice error={error} />) : "Open a browser tab, then show its tab id here.")}</PaneNote>;
  // Sign in / Take over move the page into Search, Paul's own visible browser (no streamed picture); "Return to the
  // agent" there hands it back to Obscura.
  if (tab.engine === "obscura") return <div className="nx-pane-browser"><SideLine tab={tab} wrap />
    <AgentLive tab={tab} projection={projection} sessionId={state?.headless?.sessionId} desktop={desktop}
      runtimeConnected={Boolean(state?.runtime?.connected)} onWatch={() => openInSearch(tab)} onTakeOver={() => openInSearch(tab)} /></div>;
  if (!state.runtime?.connected) return <PaneNote icon={ExternalLink} title="Search is reconnecting" target={tab.url} refused>{runtimeProblem ? <ErrorNotice error={runtimeProblem} /> : "Your page comes back here in a moment."}</PaneNote>;
  // Paul marks this real page (view_marks.py): the switch and his notes sit around the page, never over it.
  return <div className="nx-pane-browser" data-seen-page={tab.url} data-tab-id={tab.id} data-interactive={Boolean(desktop && tab.live)}><SideLine tab={tab} wrap /><NativeOwnerHandoff tab={tab} />
    {desktop ? <NxSearchMarks tab={tab} sessionId={session?.id} /> : null}
    <NativeSlot slot="owner-handoff" tabId={tab.id} className="nx-pane-native" /></div>;
}
