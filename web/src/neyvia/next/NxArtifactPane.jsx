import { PanelError } from "./NxErrorNotice.jsx";
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ExternalLink, FolderOpen, Pencil, RefreshCw } from "lucide-react";

import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { parentOf } from "./nxDocsApi.js";
import { PaneMessage } from "./NxFilePane.jsx";
import { backendUrl, isUrl, panesCall } from "./nxPanesApi.js";
import { canEditSource, splitMediaTime } from "./nxFileTargets.js";
import { Button } from "./nxPrimitives.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Menu } from "./NxPage.jsx";
import { os } from "./nxOsStore.js";
import { openPageTab } from "./NxPageAddress.jsx";
import { LocalOnlyGate } from "./NxLocalOnly.jsx";
import { OwnedBrowserPane } from "./NxBrowserPane.jsx";
import { ObserveDom, ObservedImage, PaneRefused, usePaneObservation } from "./NxPaneObserver.jsx";
import { FAST_MS, HOT_MS, SLOW_MS, initialWatch, liveLabel, tick } from "./nxLiveModel.js";
import { Clock, LiveFrame, useAdaptivePoll, useOnScreen } from "./NxLiveSwap.jsx";
import { useArtifactPush } from "./nxArtifactWatch.js";
import "./nxPanes.css";
import { NxMediaPreview } from "./NxMediaPreview.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";

// pane.show {kind: "artifact"}: what an agent produced, shown for real. HTML
// runs in a sandboxed page with no access to Neyvia (its own token, an opaque
// origin; files next to it load too), Markdown is rendered, images and PDFs
// open in place. When the agent rewrites the file, the view follows.

const NxPdfApp = lazy(() => import("./NxPdfApp.jsx").then(module => ({ default: module.NxPdfApp })));
const isImage = value => /\.(png|jpe?g|gif|webp|svg|avif|bmp|ico)(\?|$)/i.test(String(value || ""));

// A web address is a page: it opens in a tab Neyvia owns (NxBrowserPane), never in a loose iframe.
function UrlArtifact({ target }) {
  if (isImage(target)) return <LocalOnlyGate url={target}><div className="nx-pane-image"><ObservedImage src={target} alt={target} runtime={`image:${target.slice(0, 100)}`} /></div></LocalOnlyGate>;
  return <LocalOnlyGate url={target}><OwnedBrowserPane target={target} /></LocalOnlyGate>;
}

/**
 * The sandboxed HTML page, reported each time a version is on screen. Its origin is opaque by design, so
 * the projection is the page source it loaded, read again from the same artifact address. A new version
 * loads behind the one shown and takes its place once loaded (LiveFrame), so an edit never flashes white.
 */
function ArtifactFrame({ artifact, version }) {
  const observation = usePaneObservation();
  const src = backendUrl(artifact.url);
  const runtime = `artifact-frame:${artifact.name}:${artifact.modified ?? ""}:${version}`.slice(0, 128);
  const onShow = async () => {
    if (!observation.active) return;
    try {
      const response = await fetch(src, { credentials: "include" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      await observation.report({ runtimeId: runtime, content: await response.text() });
    } catch (error) { observation.fail(`The page loaded but couldn't be read back: ${error.message}`); }
  };
  // The server sends the page with a CSP sandbox (opaque origin, no top navigation), so the
  // frame needs no sandbox attribute of its own; some embedded browsers refuse that attribute.
  // ?nx-live=1 adds the PC's small scroll helper to the copy shown here, so an update keeps the reader's place.
  const shownSrc = `${src}${src.includes("?") ? "&" : "?"}nx-live=1`;
  return <LiveFrame className="nx-ap-live" frameClassName="nx-ap-frame" src={shownSrc} version={version} title={artifact.name}
    referrerPolicy="no-referrer" onShow={() => void onShow()} />;
}

/** Text the pane displays (Markdown source rendered, or plain text), reported as shown. */
function ReportText({ artifact }) {
  const observation = usePaneObservation();
  useEffect(() => {
    void observation.report({ runtimeId: `artifact-${artifact.kind}:${artifact.name}:${artifact.modified ?? ""}`.slice(0, 128), content: artifact.text || "" });
  }, [observation, artifact.kind, artifact.name, artifact.modified, artifact.text]);
  return null;
}

export function NxArtifactPane({ target: requested }) {
  const { path: target, time } = isUrl(requested) ? { path: requested, time: "" } : splitMediaTime(requested);
  const [artifact, setArtifact] = useState({ status: "loading" });
  const [version, setVersion] = useState(0);
  const [updatedAt, setUpdatedAt] = useState(null);
  const modified = useRef(null);
  const marker = useRef(null);
  // The pane's element as state, so "on screen" is watched once it exists (it renders after the first load).
  const [paneElement, setPaneElement] = useState(null);
  const pane = useMemo(() => ({ current: paneElement }), [paneElement]);

  const load = useCallback(async (quiet, shown = false) => {
    try {
      const data = await panesCall("artifact.open", { path: target });
      modified.current = data.modified;
      if (!quiet && data.version) marker.current = initialWatch(data.version);
      setArtifact({ status: "ready", ...data });
      if (quiet && !shown) { setVersion(value => value + 1); setUpdatedAt(Date.now()); }
    } catch (error) {
      if (!quiet) setArtifact({ status: "error", error: error.message, missing: error.status === 404 });
    }
  }, [target]);

  useEffect(() => {
    if (!target || isUrl(target)) return;
    setArtifact({ status: "loading" });
    modified.current = null;
    marker.current = null;
    setUpdatedAt(null);
    void load(false);
  }, [target, load]);

  // Follow the file while it is open: an agent often rewrites its output. The PC pushes each version once it
  // holds still (nxArtifactWatch); the new version loads behind the one on screen, without flashing. A page,
  // image or video address depends only on the version, so it starts loading at once and the file's details
  // are refreshed alongside; Markdown and text need the new content first.
  const readyKind = artifact.status === "ready" ? artifact.kind : null;
  const show = useCallback(async () => {
    if (readyKind === "html" || readyKind === "image" || readyKind === "video" || readyKind === "audio") {
      setVersion(value => value + 1);
      setUpdatedAt(Date.now());
      void load(true, true);
    } else await load(true);
  }, [load, readyKind]);
  const following = Boolean(target) && !isUrl(target) && artifact.status === "ready";
  const onScreen = useOnScreen(pane);
  const onFrame = useCallback(frame => {
    if (frame.status !== "ok" || !frame.version) return;
    if (marker.current == null) { marker.current = initialWatch(frame.version); return; }
    if (frame.version === marker.current.shown) return;
    marker.current = initialWatch(frame.version);
    void show();
  }, [show]);
  const pushed = useArtifactPush(target, { active: following && onScreen, onFrame });

  // Without the push (an older PC service, a dropped stream): a cheap marker is read every FAST_MS while it
  // changes, slower while it holds still, never while the pane is hidden; a change is shown once it holds still.
  const watch = useCallback(async () => {
    const read = async () => {
      const stat = await panesCall("artifact.stat", { path: target });
      if (marker.current == null) { marker.current = initialWatch(stat.version); return { moved: false, reload: false }; }
      const moved = stat.version != null && stat.version !== marker.current.seen;
      const step = tick(marker.current, stat.version);
      marker.current = step.watch;
      return { moved, reload: step.reload };
    };
    let step = await read();
    // Just changed: look again shortly instead of a whole tick later, so a write that is done shows sooner.
    if (step.moved && !step.reload) { await new Promise(resolve => setTimeout(resolve, 120)); step = await read(); }
    if (step.reload) await show();
    return step.moved || step.reload;
  }, [target, show]);
  useAdaptivePoll(watch, { active: following && !pushed, ref: pane, fastMs: FAST_MS, slowMs: SLOW_MS, hotMs: HOT_MS });

  if (isUrl(target)) return <UrlArtifact target={target} />;
  if (!target) return <PaneMessage title="No artifact chosen"><PaneRefused reason="No artifact chosen" />An agent shows its output here: a web page, Markdown, an image or a PDF.</PaneMessage>;
  if (artifact.status === "loading") return <PaneLoading what="this file" shape="page" />;
  if (artifact.status === "error") {
    return (
      <><PaneRefused reason={artifact.error} /><PanelError error={artifact.error} kind={artifact.missing ? "not_found" : undefined} onRetry={() => void load(false)} /></>
    );
  }
  const { kind } = artifact;
  return (
    <div className="nx-artifact" ref={setPaneElement}>
      <AppFrame label={artifact.name || "Result"}
        status={Number.isFinite(updatedAt) ? <Clock every={5000} active>{now => liveLabel(updatedAt, now)}</Clock> : null}
        tools={canEditSource(artifact) ? <Button icon={Pencil} onClick={() => os.showPane("file", artifact.path)}>Edit the text</Button> : null}
        menu={<Menu label="More for this file" items={[
          { id: "read", label: "Load it again", icon: RefreshCw, onSelect: () => { setVersion(value => value + 1); void load(false); } },
          kind === "html" && artifact.url && { id: "tab", label: "Open in a browser tab", icon: ExternalLink, onSelect: () => void openPageTab(backendUrl(artifact.url)) },
          { id: "files", label: "Show it in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", parentOf(artifact.path)) }]} />}>
      {kind === "html" ? (
        <div className="nx-app-plate"><ArtifactFrame artifact={artifact} version={version} /></div>
      ) : kind === "markdown" ? (
        <div className="nx-ap-doc nx-app-plate nx-scroll"><ReportText artifact={artifact} /><div className="nx-ap-prose"><NeyviaMessageBody text={artifact.text} /></div></div>
      ) : kind === "image" || kind === "video" || kind === "audio" ? (
        <NxMediaPreview key={artifact.path + time} file={artifact} version={version} time={time} />
      ) : kind === "pdf" ? (
        <Suspense fallback={<PaneLoading what="the PDF" shape="frame" />}><ObserveDom /><NxPdfApp key={version} target={artifact.path} embedded /></Suspense>
      ) : kind === "text" ? (
        <pre className="nx-ap-text nx-app-plate nx-scroll"><ReportText artifact={artifact} />{artifact.text}</pre>
      ) : (
        <PaneMessage title={artifact.name}><PaneRefused reason={artifact.reason || "This artifact can't be shown"} />{artifact.reason}</PaneMessage>
      )}
      </AppFrame>
    </div>
  );
}
