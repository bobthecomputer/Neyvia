import { useCallback, useEffect, useRef, useState } from "react";
import { AppWindow, Bot, ExternalLink, Monitor, Plus, RefreshCw, ShieldCheck, Smartphone, TriangleAlert } from "lucide-react";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import "./next/nxDesk.css";
import { APP_FACTORY_COMMANDS, appFactoryJobPayload } from "./neyviaAppFactoryModel.js";
import { NeyviaTasteReview } from "./NeyviaTasteReview.jsx";
import "./neyviaAppFactoryStudio.css";
import { AppSketch, FRAMES, SAMPLE, TargetFrame, frameForTarget } from "./NeyviaAppFactoryCanvas.jsx";
import { LiveFrame, useAdaptivePoll } from "./next/NxLiveSwap.jsx";
import { AppNotHere, openAppTab, useAppAddress } from "./next/NxPageAddress.jsx";
import { backendBase } from "./next/nxApi.js";

// Review the built files directly: the served preview needs a Neyvia session.
function appBuildFileUrl(projectRoot) {
  const root = String(projectRoot || "").trim().replace(/\\/g, "/").replace(/\/+$/, "");
  return root ? `file:///${root.replace(/^\/+/, "")}/dist/index.html` : "";
}

const ACTIVE_JOB_KEY = "neyvia.appFactory.activeJob.v1";

export function rememberAppFactoryJob(jobId, root = "") {
  if (!jobId || typeof window === "undefined") return;
  try {
    window.localStorage.setItem(ACTIVE_JOB_KEY, JSON.stringify({ jobId, root }));
  } catch {
    // A live request still opens Preview when storage is unavailable.
  }
}

function recalledAppFactoryJob() {
  try {
    return JSON.parse(window.localStorage.getItem(ACTIVE_JOB_KEY) || "null") || {};
  } catch {
    return {};
  }
}

function appPreviewUrl(value) {
  const source = String(value || "").trim();
  if (!/^\/api\/app-factory\/[a-zA-Z0-9_-]+\//.test(source)) return "";
  return `${backendBase()}${source}`;
}

export function NeyviaAppPreviewWorkspace({ callBackend, onRequestAction, onSetSurface, previewRequest, workspaceRoot = "" }) {
  const [selection, setSelection] = useState(() => recalledAppFactoryJob());
  const [job, setJob] = useState(null);
  const [catalog, setCatalog] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [testing, setTesting] = useState(false);
  const [showing, setShowing] = useState("work");
  const requestedId = String(previewRequest?.jobId || "").trim();
  const selectedId = String(selection.jobId || requestedId || "").trim();
  const root = String(previewRequest?.root || selection.root || workspaceRoot || "").trim();

  useEffect(() => {
    if (!requestedId) return;
    const next = { jobId: requestedId, root: String(previewRequest?.root || workspaceRoot || "").trim() };
    rememberAppFactoryJob(next.jobId, next.root);
    setSelection(next);
  }, [previewRequest, requestedId, workspaceRoot]);

  const refresh = useCallback(async () => {
    if (typeof callBackend !== "function") return;
    setLoading(true);
    setError("");
    try {
      const options = { throwOnError: true };
      const payload = root ? { root } : {};
      const listing = await callBackend(APP_FACTORY_COMMANDS.catalog, payload, options);
      const jobs = Array.isArray(listing?.jobs) ? listing.jobs : [];
      setCatalog(jobs);
      const activeId = selectedId || String(jobs[0]?.jobId || "");
      if (activeId) {
        const active = await callBackend(APP_FACTORY_COMMANDS.getJob, appFactoryJobPayload(activeId, root), options);
        setJob(active);
        if (activeId !== selectedId) {
          setSelection({ jobId: activeId, root });
          rememberAppFactoryJob(activeId, root);
        }
      } else {
        setJob(null);
      }
    } catch (caught) {
      setJob(null);
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }, [callBackend, root, selectedId]);

  useEffect(() => { void refresh(); }, [refresh]);

  // Follow the app while Preview is open: when the agent rebuilds it (the job's updatedAt moves), the new build
  // loads behind the one on screen and takes its place once loaded. Fast for a while after a change, slower when
  // nothing changes, never while Preview is hidden.
  const canvas = useRef(null);
  const follow = useCallback(async () => {
    if (typeof callBackend !== "function" || !job?.jobId || testing) return false;
    const latest = await callBackend(APP_FACTORY_COMMANDS.getJob, appFactoryJobPayload(job.jobId, root), { throwOnError: true });
    if (!latest || latest.jobId !== job.jobId || latest.updatedAt === job.updatedAt) return false;
    setJob(latest);
    if (latest.previewUrl === job.previewUrl) setReloadKey(value => value + 1); // same address, new files: load it again
    return true;
  }, [callBackend, job, root, testing]);
  useAdaptivePoll(follow, { active: Boolean(job?.jobId) && !loading, ref: canvas, fastMs: 1000, slowMs: 6000, hotMs: 30000 });

  const previewUrl = appPreviewUrl(job?.previewUrl);
  const staticPassed = job?.verification?.state === "passed";
  const runtimePassed = job?.verification?.runtimeVerified === true;
  const current = job?.jobId === selectedId || (!selectedId && job);
  const visiblePreview = Boolean(current && staticPassed && previewUrl);
  const canRunStarterJourney = staticPassed && ["notes", "checklist"].includes(job?.spec?.template);
  const testApp = async () => {
    if (!job?.jobId || !canRunStarterJourney || testing) return;
    setTesting(true);
    setError("");
    try {
      const result = await callBackend(APP_FACTORY_COMMANDS.testJob,
        appFactoryJobPayload(job.jobId, root), { throwOnError: true });
      setJob(result.job);
      setReloadKey(value => value + 1);
      if (result.job?.verification?.runtimeVerified !== true) setError(`The test stopped at ${String(result.cleanupRun?.status || result.run?.status || "a step that could not be checked").replace(/[_-]+/g, " ")}.`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setTesting(false);
    }
  };

  const [frameChoice, setFrameChoice] = useState(null);
  const target = job?.capabilityHandoff ? "neyvia" : job?.spec?.target || "neyvia";
  const frame = frameChoice || frameForTarget(target);
  const address = useAppAddress({ job: visiblePreview ? job.jobId : "" }, reloadKey);
  const liveSrc = address.src ? `${address.src}${address.again ? `?r=${address.again}` : ""}` : "";
  const appName = (current && job?.spec?.name) || (job ? "An app without a name" : SAMPLE.name);
  const sketch = job && current ? { name: job.spec?.name, brief: job.spec?.brief, template: job.spec?.template, theme: job.spec?.theme || "midnight" } : SAMPLE;
  const badge = visiblePreview ? { tone: "live", label: runtimePassed ? "It works" : "Running, not tried yet" }
    : loading ? { tone: "sketch", label: "Opening" } : job ? { tone: "danger", label: "Not made yet" } : { tone: "sample", label: "An example" };
  const choose = jobId => { setSelection({ jobId, root }); rememberAppFactoryJob(jobId, root); setFrameChoice(null); setShowing("work"); };
  const newApp = () => onSetSurface?.("app-factory");
  const frameRows = FRAMES.map(item => ({ id: `frame-${item.id}`, label: `Show it ${item.id === "window" ? "in a window" : item.id === "browser" ? "in a browser" : `on ${item.id === "iphone" ? "an iPhone" : "an Android phone"}`}`, icon: ["iphone", "android"].includes(item.id) ? Smartphone : Monitor,
    checked: frame === item.id, onSelect: () => setFrameChoice(item.id === frameForTarget(target) ? null : item.id) }));

  return (
    <AppFrame label="App preview" className="neyvia-app-preview" data-app-preview-workspace="true" showing={showing} onBack={() => setShowing("list")} listLabel="Your apps"
      title={appName} status={<span className="af-badge" data-tone={badge.tone}><i />{badge.label}</span>}
      tools={current && job?.agentHandoff?.prompt ? <Button icon={Bot} onClick={() => onRequestAction?.("app-factory:continue-agent", { jobId: job.jobId, projectRoot: job.projectRoot, previewUrl: job.previewUrl, prompt: job.agentHandoff.prompt })}>Change it</Button> : null}
      actionOn="work" action={visiblePreview ? (canRunStarterJourney ? <Button variant="primary" icon={ShieldCheck} busy={testing} disabled={testing} onClick={() => void testApp()}>{runtimePassed ? "Test it again" : "Test it"}</Button> : null)
        : loading ? null : <Button variant="primary" icon={job ? AppWindow : Plus} onClick={newApp}>{job ? "Finish it in App Factory" : "Make an app"}</Button>}
      menu={<Menu label="More for this app" items={[...frameRows, "-",
        { id: "again", label: "Load it again", icon: RefreshCw, onSelect: () => { setReloadKey(value => value + 1); void refresh(); } },
        previewUrl ? { id: "page", label: "Open it in your browser", icon: ExternalLink, onSelect: () => void openAppTab({ job: job.jobId }, previewUrl) } : null,
        job && visiblePreview ? { id: "factory", label: "Open it in App Factory", icon: AppWindow, onSelect: newApp } : null].filter(Boolean)} />}
      list={<Section title="Your apps">
        {catalog.length ? catalog.map(item => <Row key={item.jobId} title={item.spec?.name || "An app without a name"} line={item.spec?.target === "desktop" ? "Windows" : "Browser"} current={item.jobId === selectedId} onOpen={() => choose(item.jobId)} />)
          : <Row title={SAMPLE.name} line="An example, until you make your own" current onOpen={() => setShowing("work")} />}
      </Section>}>
      <div className="af-canvas" ref={canvas}>
        {error ? <p className="nx-desk-problem" role="alert"><TriangleAlert size={14} aria-hidden="true" /><span><ErrorNotice error={error} /></span></p> : null}
        <div className="af-stage neyvia-app-preview-stage">
          <TargetFrame kind={frame} title={appName} address={visiblePreview ? `localhost${String(job?.previewUrl || "").split("?")[0]}` : "localhost/apps/preview"}
            light={(sketch.theme || "midnight") === "paper"} working={loading || testing}>
            {size => (
              <div className="af-crossfade" key={visiblePreview ? `live:${job.jobId}` : job ? `job:${job.jobId}` : "sample"}>
                {visiblePreview && address.error ? <AppNotHere error={address.error} code={address.code} /> : visiblePreview
                  ? <LiveFrame src={liveSrc} title={`${job.spec?.name || "Generated app"} interactive preview`} className="af-live-swap"
                      style={{ width: size.width, height: size.height - (frame === "iphone" ? 84 : frame === "android" ? 62 : 0) }}
                      loading={<span className="af-live-loading" role="status"><span className="af-shimmer" />Opening the app</span>} />
                  : <AppSketch spec={sketch} items={job ? [] : SAMPLE.items} narrow={frame === "iphone" || frame === "android"} />}
              </div>
            )}
          </TargetFrame>
        </div>
        {visiblePreview ? <Fold label="Review how it looks">
          <NeyviaTasteReview callBackend={callBackend} goal={job.spec?.brief || ""} key={`${job.jobId}-${job.updatedAt}`}
            savedJourney={runtimePassed ? job.verification?.runtimeProof : null} url={appBuildFileUrl(job.projectRoot)} />
        </Fold> : null}
      </div>
    </AppFrame>
  );
}
