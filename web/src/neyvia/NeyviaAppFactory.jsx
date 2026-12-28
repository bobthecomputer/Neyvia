import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bot, Download, ExternalLink, Hammer, Monitor, PackageCheck, Play, Plus, RefreshCw, Rocket, ShieldCheck, Smartphone, TriangleAlert, Undo2 } from "lucide-react";

import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts } from "./next/NxDesk.jsx";
import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { pcSystem } from "./next/nxMachine.js";
import { Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import { backendBase } from "./next/nxApi.js";
import { AppNotHere, openAppTab, useAppAddress } from "./next/NxPageAddress.jsx";
import { usePoller } from "./usePoller.js";
import "./next/nxDesk.css";
import {
  APP_FACTORY_COMMANDS,
  appFactoryCapabilityPayload,
  appFactoryCreatePayload,
  appFactoryEligibleHandoffs,
  appFactoryHandoffForJob,
  appFactoryJobPayload,
  appFactoryJobTone,
  appFactoryOutcomeImportPayload,
  appFactoryProgress,
  compactFactoryHash,
  normalizeAppFactoryCatalog,
} from "./neyviaAppFactoryModel.js";
import "./neyviaAppFactoryStudio.css";
import { AppSketch, BuildRail, FRAMES, LiveApp, SAMPLE, TargetFrame, frameForTarget } from "./NeyviaAppFactoryCanvas.jsx";
import { rememberAppFactoryJob } from "./NeyviaAppPreviewWorkspace.jsx";

// An app of its own is made for the system this PC runs. Only Windows can install one, so any other PC starts on the browser.
const OWN = { mac: "Mac", linux: "Linux" };
const ownSystem = () => OWN[pcSystem()] || "Windows";
const emptyForm = () => ({
  name: "",
  brief: "",
  target: ownSystem() === "Windows" ? "desktop" : "neyvia",
  template: "auto",
  theme: "midnight",
  directory: "",
});
const STARTING_PAGE = "This is a starting page. Press Change it to have an agent build your idea.";

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

function readableDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

export function NeyviaAppFactory({
  callBackend,
  onOpenPanel,
  onRequestAction,
  onSetSurface,
  workspaceRoot = "",
}) {
  const [catalog, setCatalog] = useState(() => normalizeAppFactoryCatalog({}));
  const [selectedJobId, setSelectedJobId] = useState("");
  const [selectedJob, setSelectedJob] = useState(null);
  const [selectedHandoffId, setSelectedHandoffId] = useState("");
  const [handoffReviewConfirmed, setHandoffReviewConfirmed] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const own = ownSystem();
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const pollRef = useRef(null);
  const previewRef = useRef(null);
  const outcomeImportRef = useRef(false);
  const opened = useRef(false); // the app opens on the last one made, once; "New app" then stays open
  const [frameChoice, setFrameChoice] = useState(null);
  const [showing, setShowing] = useState("work");
  const [reloadKey, setReloadKey] = useState(0);

  const invoke = useCallback(
    async (command, payload = {}) => {
      if (typeof callBackend !== "function") {
        throw new Error("Neyvia's service is not answering.");
      }
      return callBackend(command, payload, { throwOnError: true });
    },
    [callBackend],
  );

  const refreshCatalog = useCallback(
    async ({ selectFirst = false, silent = false } = {}) => {
      if (!silent) setLoading(true);
      setError("");
      try {
        const payload = workspaceRoot ? { root: workspaceRoot } : {};
        const next = normalizeAppFactoryCatalog(
          await invoke(APP_FACTORY_COMMANDS.catalog, payload),
        );
        setCatalog(next);
        const nextId =
          selectedJobId ||
          (selectFirst && !opened.current ? String(next.jobs[0]?.jobId || "") : "");
        opened.current = true;
        if (nextId) {
          const nextJob = next.jobs.find(job => job.jobId === nextId);
          if (nextJob) {
            setSelectedJob(nextJob);
            setSelectedJobId(nextId);
          }
        }
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : String(caught));
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [invoke, selectedJobId, workspaceRoot],
  );

  const refreshJob = useCallback(
    async (jobId = selectedJobId, { silent = false } = {}) => {
      if (!jobId) return null;
      if (!silent) setBusyAction("refresh");
      try {
        const job = await invoke(
          APP_FACTORY_COMMANDS.getJob,
          appFactoryJobPayload(jobId, workspaceRoot),
        );
        setSelectedJob(job);
        setCatalog(current =>
          normalizeAppFactoryCatalog({
            ...current,
            jobs: current.jobs.map(item => (item.jobId === job.jobId ? job : item)),
          }),
        );
        return job;
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : String(caught));
        return null;
      } finally {
        if (!silent) setBusyAction("");
      }
    },
    [invoke, selectedJobId, workspaceRoot],
  );

  useEffect(() => {
    void refreshCatalog({ selectFirst: true });
  }, [refreshCatalog]);

  // A native build is followed at 1.4 s, backing off to 10 s if it reports nothing new; hidden pages are skipped.
  usePoller(async () => {
    const job = await refreshJob(selectedJob.jobId, { silent: true });
    return job?.nativeBuild ?? null; // unchanged build state is what lets the poll slow down
  }, {
    enabled: ["queued", "running"].includes(String(selectedJob?.nativeBuild?.state || "")),
    activeMs: 1400, maxMs: 10000, pollerRef: pollRef,
  });

  const runAction = async (action, task) => {
    setBusyAction(action);
    setError("");
    setNotice("");
    try {
      return await task();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      return null;
    } finally {
      setBusyAction("");
    }
  };

  useEffect(() => {
    const receiveCapabilityOutcomes = async event => {
      if (
        event.source !== previewRef.current?.contentWindow
        || ![window.location.origin, "null"].includes(event.origin) // "null": in the desktop window the app itself speaks, apart from Neyvia
        || event.data?.type !== "neyvia:capability-run-bundle:v2"
      ) {
        return;
      }
      const payload = appFactoryOutcomeImportPayload(
        event.data?.bundle,
        workspaceRoot,
      );
      if (!payload) {
        setError("The app sent results that could not be read.");
        return;
      }
      if (outcomeImportRef.current) return;
      outcomeImportRef.current = true;
      setBusyAction("import-outcomes");
      setError("");
      setNotice("");
      try {
        const result = await invoke(APP_FACTORY_COMMANDS.importOutcomes, payload);
        const imported = Number(result?.importedRunCount || 0);
        const duplicates = Number(result?.duplicateRunCount || 0);
        const patterns = Number(result?.frictionPatternCount || 0);
        setNotice(`${imported} ${imported === 1 ? "result" : "results"} read from the app${duplicates ? `, ${duplicates} known before` : ""}${patterns ? `. ${patterns} ${patterns === 1 ? "thing goes" : "things go"} wrong again and again.` : "."}`);
        onRequestAction?.("capability-evolution:app-outcomes-imported", result);
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : String(caught));
      } finally {
        outcomeImportRef.current = false;
        setBusyAction("");
      }
    };
    window.addEventListener("message", receiveCapabilityOutcomes);
    return () => window.removeEventListener("message", receiveCapabilityOutcomes);
  }, [invoke, onRequestAction, workspaceRoot]);

  const createJob = async event => {
    event.preventDefault();
    const selectedHandoff = catalog.capabilityHandoffs.find(
      item => item.handoffId === selectedHandoffId,
    );
    const capabilityPayload = selectedHandoff
      ? appFactoryCapabilityPayload(
        selectedHandoff,
        form,
        workspaceRoot,
        handoffReviewConfirmed,
      )
      : null;
    if (selectedHandoff && !capabilityPayload) {
      setError("Look at what it is made from first, then tick the box.");
      return;
    }
    const job = await runAction("create", () =>
      invoke(
        selectedHandoff
          ? APP_FACTORY_COMMANDS.createFromCapability
          : APP_FACTORY_COMMANDS.create,
        selectedHandoff
          ? capabilityPayload
          : appFactoryCreatePayload(form, workspaceRoot),
      ),
    );
    if (!job) return;
    setSelectedJob(job);
    setSelectedJobId(job.jobId);
    rememberAppFactoryJob(job.jobId, workspaceRoot);
    setNotice(selectedHandoff || !job.agentHandoff?.prompt ? "" : STARTING_PAGE);
    setForm(emptyForm());
    setSelectedHandoffId("");
    setHandoffReviewConfirmed(false);
    await refreshCatalog({ silent: true });
  };

  const resumeJob = async () => {
    if (!selectedJob?.jobId) return;
    const job = await runAction("resume", () =>
      invoke(
        APP_FACTORY_COMMANDS.resume,
        appFactoryJobPayload(selectedJob.jobId, workspaceRoot),
      ),
    );
    if (job) {
      setSelectedJob(job);
      setNotice("It goes on from the last step that worked.");
      await refreshCatalog({ silent: true });
    }
  };

  const buildNative = async () => {
    if (!selectedJob?.jobId) return;
    const job = await runAction("native", () =>
      invoke(
        APP_FACTORY_COMMANDS.buildNative,
        appFactoryJobPayload(selectedJob.jobId, workspaceRoot),
      ),
    );
    if (job) {
      setSelectedJob(job);
      setNotice("");
    }
  };

  const testJob = async () => {
    if (!selectedJob?.jobId) return;
    const result = await runAction("test", () => invoke(
      APP_FACTORY_COMMANDS.testJob,
      appFactoryJobPayload(selectedJob.jobId, workspaceRoot),
    ));
    if (!result) return;
    setSelectedJob(result.job);
    setNotice(result.job?.verification?.runtimeVerified
      ? "It works: adding, opening again and removing were all tried."
      : `The test stopped at ${String(result.cleanupRun?.status || result.run?.status || "a step that could not be checked").replace(/[_-]+/g, " ")}. Ask an agent to repair it.`);
  };

  const installNative = async () => {
    if (!selectedJob?.jobId) return;
    const job = await runAction("install", () => invoke(
      APP_FACTORY_COMMANDS.installNative,
      appFactoryJobPayload(selectedJob.jobId, workspaceRoot),
    ));
    if (job) {
      setSelectedJob(job);
      setNotice("Installed. You find it in the Start menu.");
    }
  };

  const rollbackNative = async () => {
    if (!selectedJob?.jobId) return;
    const job = await runAction("rollback", () => invoke(
      APP_FACTORY_COMMANDS.rollbackNative,
      appFactoryJobPayload(selectedJob.jobId, workspaceRoot),
    ));
    if (job) {
      setSelectedJob(job);
      setNotice("The version before is back in the Start menu.");
    }
  };

  const selectJob = job => {
    setSelectedJobId(job.jobId);
    setSelectedJob(job);
    rememberAppFactoryJob(job.jobId, workspaceRoot);
    setError("");
    setNotice("");
    setFrameChoice(null);
    setShowing("work");
  };

  const selectHandoff = handoff => {
    const suggested = handoff?.suggestedApp || {};
    setSelectedHandoffId(String(handoff?.handoffId || ""));
    setHandoffReviewConfirmed(false);
    setForm({
      name: String(suggested.name || handoff?.label || ""),
      brief: String(suggested.brief || ""),
      target: String(suggested.target || "neyvia"),
      template: "capability",
      theme: String(suggested.theme || "midnight"),
      directory: String(suggested.directory || ""),
    });
    setError("");
    setNotice("");
  };

  const clearHandoff = () => {
    setSelectedHandoffId("");
    setHandoffReviewConfirmed(false);
    setForm(emptyForm());
  };

  const tone = appFactoryJobTone(selectedJob);
  const nativeBuild = selectedJob?.nativeBuild || {};
  const installation = selectedJob?.installation || {};
  const nativeBusy = ["queued", "running"].includes(nativeBuild.state);
  const packageReceipt = selectedJob?.package || {};
  const previewUrl = String(selectedJob?.previewUrl || "");
  const verified = selectedJob?.verification?.state === "passed";
  const canBuildNative =
    selectedJob?.spec?.target === "desktop" &&
    verified &&
    !nativeBusy &&
    nativeBuild.state !== "ready";
  const canInstallNative = nativeBuild.state === "ready" && selectedJob?.verification?.runtimeVerified === true
    && ["not_installed", "update_available"].includes(installation.state);
  const selectedTarget = useMemo(
    () => catalog.targets.find(target => target.id === form.target),
    [catalog.targets, form.target],
  );
  const eligibleHandoffs = useMemo(
    () => appFactoryEligibleHandoffs(catalog),
    [catalog],
  );
  const selectedHandoff = useMemo(
    () => catalog.capabilityHandoffs.find(
      item => item.handoffId === selectedHandoffId,
    ) || null,
    [catalog.capabilityHandoffs, selectedHandoffId],
  );
  const selectedJobHandoffReview = useMemo(
    () => appFactoryHandoffForJob(catalog, selectedJob),
    [catalog, selectedJob],
  );
  const selectedJobHandoff = selectedJob?.capabilityHandoff || null;
  // ---- what the canvas shows -------------------------------------------------------------
  // A selected job shows its real app once the checks pass, and a sketch of its brief until then.
  // With no job, the form's brief is sketched as you type; an empty form shows a sample.
  const typing = Boolean(form.name.trim() || form.brief.trim());
  const sketchSpec = selectedJob
    ? { name: selectedJob.spec?.name, brief: selectedJob.spec?.brief, template: selectedJob.spec?.template, theme: selectedJob.spec?.theme || "midnight" }
    : typing ? { name: form.name, brief: form.brief, template: form.template, theme: form.theme } : SAMPLE;
  const target = selectedJob ? (selectedJob.capabilityHandoff ? "neyvia" : selectedJob.spec?.target || "desktop") : form.target;
  const frame = frameChoice || frameForTarget(target);
  const live = Boolean(selectedJob && verified && previewUrl);
  const building = busyAction === "create" || busyAction === "resume" || tone === "working";
  const address = useAppAddress({ job: live ? selectedJob.jobId : "" }, reloadKey);
  const liveSrc = address.src ? `${address.src}${address.again ? `?r=${address.again}` : ""}` : "";
  const appTitle = String(sketchSpec.name || "").trim() || "Your app";
  const tested = selectedJob?.verification?.runtimeVerified === true;
  const status = live ? { tone: "live", label: tested ? "It works" : "Running" }
    : selectedJob ? { tone: tone === "danger" ? "danger" : "sketch", label: tone === "danger" ? "It stopped" : building ? "Being made" : "A sketch" }
      : building ? { tone: "sketch", label: "Being made" } : typing ? { tone: "sketch", label: "Sketch of your brief" } : { tone: "sample", label: "An example" };
  const sketchItems = !selectedJob && !typing ? SAMPLE.items : [];
  const sketchLight = (sketchSpec.theme || "midnight") === "paper";
  const newApp = () => { setSelectedJob(null); setSelectedJobId(""); setError(""); setNotice(""); setFrameChoice(null); setShowing("work"); };

  const preview = (
    <TargetFrame
      kind={frame}
      title={appTitle}
      address={live ? `localhost${previewUrl.split("?")[0]}` : `localhost/apps/${appTitle.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "app"}`}
      light={sketchLight}
      working={building}
      badge={selectedJob ? null : <span className="af-badge" data-tone={status.tone}><i />{status.label}</span>}
    >
      {size => (
        <div className="af-crossfade" key={live ? `live:${selectedJob.jobId}` : selectedJob ? `job:${selectedJob.jobId}` : typing ? "brief" : "sample"}
          data-nx-comment-target={`app-factory:${appTitle.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "app"}`} data-nx-comment-kind="dom" data-nx-comment-label={`${appTitle} preview`}>
          {live && address.error ? <AppNotHere error={address.error} code={address.code} /> : live
            ? <LiveApp src={liveSrc} title={`${selectedJob.spec?.name || "Generated app"} preview`} frameRef={previewRef} width={size.width} height={size.height - (frame === "iphone" ? 84 : frame === "android" ? 62 : 0)} />
            : <AppSketch spec={sketchSpec} items={sketchItems} narrow={frame === "iphone" || frame === "android"} />}
        </div>
      )}
    </TargetFrame>
  );

  // The next step for the app that is open: carry on, try it, make it an app of its own, install it, open it.
  const canTest = verified && ["notes", "checklist"].includes(selectedJob?.spec?.template);
  const openIt = { id: "open", label: "Open it", icon: Play, onSelect: () => onRequestAction?.("app-factory:open-preview", { jobId: selectedJob.jobId, root: workspaceRoot }) };
  const testIt = { id: "test", label: "Test it", icon: ShieldCheck, busy: "test", onSelect: () => void testJob() };
  const next = !selectedJob ? null
    : ["failed", "needs_attention"].includes(selectedJob.status) ? { id: "resume", label: "Carry on", icon: RefreshCw, busy: "resume", onSelect: () => void resumeJob() }
      : canTest && !tested ? testIt
        : canBuildNative || nativeBusy ? { id: "native", label: `Make the ${own} app`, icon: Hammer, busy: "native", onSelect: () => void buildNative() }
          : canInstallNative ? { id: "install", label: installation.state === "update_available" ? "Update it" : "Install it", icon: Download, busy: "install", onSelect: () => void installNative() }
            : previewUrl ? openIt : null;
  const frameRows = FRAMES.map(item => ({ id: `frame-${item.id}`, label: `Show it ${item.id === "window" ? "in a window" : item.id === "browser" ? "in a browser" : `on ${item.id === "iphone" ? "an iPhone" : "an Android phone"}`}`, icon: ["iphone", "android"].includes(item.id) ? Smartphone : Monitor,
    checked: frame === item.id, onSelect: () => setFrameChoice(item.id === frameForTarget(target) ? null : item.id) }));
  const menuRows = [...frameRows, ...(selectedJob ? ["-",
    previewUrl && next !== openIt ? openIt : null,
    previewUrl ? { id: "page", label: "Open it in your browser", icon: ExternalLink, onSelect: () => void openAppTab({ job: selectedJob.jobId }, `${previewUrl.startsWith("/") ? backendBase() : ""}${previewUrl}`) } : null,
    { id: "again", label: "Load it again", icon: RefreshCw, onSelect: () => { setReloadKey(value => value + 1); void refreshJob(); } },
    canTest && next !== testIt ? { ...testIt, label: "Test it again" } : null,
    installation.rollbackAvailable ? { id: "back", label: "Put the version before back", icon: Undo2, onSelect: () => void rollbackNative() } : null,
    { id: "share", label: "Get it ready for the Marketplace", icon: PackageCheck, onSelect: () => onOpenPanel?.("marketplace") }] : [])].filter(Boolean);
  const set = key => event => { const { value } = event.target; setForm(current => ({ ...current, [key]: value })); };
  const problem = error ? <p className="nx-desk-problem" role="alert"><TriangleAlert size={14} aria-hidden="true" /><span><ErrorNotice error={error} /></span></p> : null;
  const said = notice ? <p className="nx-desk-muted" role="status">{notice}</p> : null;
  const runs = Number(selectedJobHandoff?.evidenceSummary?.qualifyingRunCount || selectedJobHandoffReview?.evidenceSummary?.qualifyingRunCount || 0);

  const briefForm = (
    <form className="af-form nx-desk-form" onSubmit={createJob}>
      <label className="nx-desk-field"><span>Name</span>
        <input className="nx-input" autoComplete="off" maxLength={80} onChange={set("name")} placeholder="Pocket Field Notes" required value={form.name} /></label>
      <label className="nx-desk-field"><span>What should it help someone do?</span>
        <textarea className="nx-input" maxLength={900} minLength={12} onChange={set("brief")} placeholder="Write down what I see outside, find it again quickly, and save it as a file." required rows={4} value={form.brief} /></label>
      <label className="nx-desk-field"><span>Made for</span>
        <select className="nx-input" onChange={event => { set("target")(event); setFrameChoice(null); }} value={form.target}>
          <option value="desktop">{own}</option><option value="neyvia">A browser on this PC</option><option value="ios-studio">iPhone or iPad</option>
        </select>
        {form.target !== "ios-studio" && selectedTarget?.available === false ? <small>You can make it and try it here. To turn it into a {own} app, this PC needs {/\bGB\b/.test(selectedTarget.readiness || "") ? "2 GB of free space" : "Rust, which is not installed"}.</small> : null}</label>
      {selectedHandoff ? <>
        <p className="nx-desk-muted">Made from {selectedHandoff.label || selectedHandoff.skillId}, which passed {Number(selectedHandoff.evidenceSummary?.qualifyingRunCount || 0)} runs. {selectedHandoff.rule} <button type="button" className="nx-desk-link" onClick={clearHandoff}>Start from nothing instead</button></p>
        <label className="nx-desk-check"><input checked={handoffReviewConfirmed} onChange={event => setHandoffReviewConfirmed(event.target.checked)} type="checkbox" /> I looked at what it does and what it may touch</label>
      </> : <Fold label="More choices">
        <div className="nx-desk-form">
          <label className="nx-desk-field"><span>First screen</span>
            <select className="nx-input" onChange={set("template")} value={form.template}><option value="auto">Whatever fits</option><option value="checklist">A list to tick off</option><option value="notes">Notes</option></select></label>
          <label className="nx-desk-field"><span>Colours</span>
            <select className="nx-input" onChange={set("theme")} value={form.theme}><option value="midnight">Midnight</option><option value="paper">Paper</option><option value="warm">Warm</option></select></label>
          <label className="nx-desk-field"><span>Folder</span>
            <input className="nx-input" autoComplete="off" onChange={set("directory")} placeholder="apps/app-name" value={form.directory} /><small>Leave it empty and it is named after the app</small></label>
        </div>
      </Fold>}
      {selectedHandoff || form.target === "ios-studio" ? null : <p className="nx-desk-muted">You get a simple starting page first. Press Change it there and an agent builds your idea.</p>}
      {problem}{said}
      <div>{form.target === "ios-studio" ? <Button variant="primary" icon={Smartphone} onClick={() => onSetSurface?.("ios-studio")}>Carry on in iOS Studio</Button>
        : <Button type="submit" variant="primary" icon={Rocket} busy={busyAction === "create"} disabled={busyAction === "create" || (Boolean(selectedHandoff) && !handoffReviewConfirmed)}>Make the app</Button>}</div>
    </form>
  );

  return (
    <AppFrame label="App Factory" className="neyvia-app-factory af" data-app-factory="true" showing={showing} onBack={() => setShowing("list")} listLabel="Your apps"
      title={selectedJob ? appTitle : "New app"} status={selectedJob ? <span className="af-badge" data-tone={status.tone}><i />{status.label}</span> : null}
      tools={selectedJob?.agentHandoff?.prompt ? <Button icon={Bot} onClick={() => onRequestAction?.("app-factory:continue-agent", { jobId: selectedJob.jobId, projectRoot: selectedJob.projectRoot, previewUrl: selectedJob.previewUrl, prompt: selectedJob.agentHandoff.prompt })}>Change it</Button> : null}
      actionOn="work" action={next ? <Button variant="primary" icon={next.icon} busy={busyAction === next.busy || (next.id === "native" && nativeBusy)} disabled={Boolean(busyAction) || (next.id === "native" && nativeBusy)} onClick={next.onSelect}>{next.label}</Button> : null}
      menu={<Menu label="More for this app" items={menuRows} />}
      list={<>
        <Section title="Your apps" action={selectedJob ? <Button size="sm" icon={Plus} onClick={newApp}>New app</Button> : null}>
          {selectedJob ? null : <Row title={form.name.trim() || "New app"} line="Not made yet" current onOpen={newApp} />}
          {catalog.jobs.map(job => {
            const jobTone = appFactoryJobTone(job);
            return <Row key={job.jobId} title={job.spec?.name || "An app without a name"} line={job.spec?.target === "desktop" ? own : "Browser"} tone={jobTone === "danger" ? "error" : jobTone === "working" ? "running" : ""}
              meta={jobTone === "danger" ? "stopped" : jobTone === "working" ? `${appFactoryProgress(job).percent}%` : null} current={job.jobId === selectedJobId} onOpen={() => selectJob(job)} />;
          })}
          {loading && !catalog.jobs.length ? <p className="nx-desk-muted" role="status">Looking for your apps</p> : null}
        </Section>
        {eligibleHandoffs.length ? <Section title="Make one from tested work">
          {eligibleHandoffs.map(handoff => <Row key={handoff.handoffId} title={handoff.label || handoff.skillId} line={`Passed ${Number(handoff.evidenceSummary?.qualifyingRunCount || 0)} runs`} current={handoff.handoffId === selectedHandoffId} onOpen={() => { newApp(); selectHandoff(handoff); }} />)}
        </Section> : null}
      </>}>
      {selectedJob ? (
        <div className="af-canvas">
          {problem}{said}
          <div className="af-stage">{preview}</div>
          {building || tone === "danger" ? <BuildRail job={selectedJob} building={building} /> : null}
          <Fold label="What was checked, and where it is">
            <Facts rows={[
              ["What it does", selectedJob.spec?.brief],
              ["Its files", selectedJob.verification?.summary || "Not checked yet"],
              ["Using it", tested ? "Adding, opening again and removing all work" : selectedJob.verification?.runtimeProof ? "The test did not pass" : canTest ? "Not tried yet" : ""],
              [`${own} app`, nativeBuild.error || (nativeBuild.state === "ready" ? `Made, ${formatBytes(nativeBuild.bytes)}` : nativeBusy ? "Being made" : "")],
              ["Installed", installation.state === "installed" ? "Yes, in the Start menu" : installation.state === "update_available" ? "An older version" : installation.state === "broken" ? "Yes, but it is damaged" : ""],
              ["Made from", selectedJobHandoff ? `${selectedJobHandoff.skillId}${runs ? `, which passed ${runs} runs` : ""}` : ""],
              ["Folder", selectedJob.projectRoot],
              ["Made", readableDate(selectedJob.createdAt)],
              ["Package", packageReceipt.sha256 ? `${[formatBytes(packageReceipt.bytes), compactFactoryHash(packageReceipt.sha256)].filter(Boolean).join(", ")}` : ""],
              ["Number", selectedJob.jobId],
            ]} />
          </Fold>
        </div>
      ) : (
        <div className="af-new"><div className="af-brief">{briefForm}</div><div className="af-stage">{preview}</div></div>
      )}
    </AppFrame>
  );
}
