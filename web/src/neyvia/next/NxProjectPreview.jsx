import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeftRight, Circle, Crosshair, Download, Film, Globe, Monitor, RefreshCw, RotateCcw, SlidersHorizontal, Smartphone, Square, TriangleAlert, X,
} from "lucide-react";

import "./nxProjectPreview.css";
import { NxArtifactPane } from "./NxArtifactPane.jsx";
import { NxMarkPicture, NxMarksTray, markPin } from "./NxMarks.jsx";
import { ServiceImg } from "./NxServiceImg.jsx";
import { ServiceMedia, openPageTab } from "./NxPageAddress.jsx";
import { needsServiceFetch } from "./nxServiceAuth.js";
import { Clock } from "./NxLiveSwap.jsx";
import { sendToChat, sendToChatAndWait } from "./nxGenUi.js";
import { Button, CloseButton, Icon, IconButton, local, Segmented, Spinner } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { sendMessage, useNx } from "./nxStore.js";
import { ago } from "./nxRunViewModel.js";
import { previewCall, previewFileUrl } from "./nxProjectPreviewApi.js";
import { CONTRAST_OPTIONS, DEFAULT_FEEL, DENSITY_OPTIONS, MOTION_OPTIONS, elementDiff, sameFeel } from "./nxProjectPreviewModel.js";

// The project a chat is building, live beside the chat (plan 41 ideas 48-51, 55, 57). The page is the real page from
// the chat's dev server, through this PC's loopback proxy (project_preview.py), at desktop and phone width. Mark the
// page (tap an element or draw a box, as many as you like, a note for each): the chat gets every note with exactly
// what it is about, a picture of it and its source line (exact only when the compiler tagged it; view_marks.py).
// Away from this PC (a phone over Tailscale) the live page cannot load, so the page is marked as a picture. Feel (density, motion, contrast) applies to the page here, is kept for the project and
// goes with the next request. Each settled version of the source is captured, so every change has a before/after.

// A phone (or any browser away from this PC) reaches Neyvia, never this PC's loopback proxy: it marks a picture.
function pictureMode() {
  const host = globalThis.location?.hostname || "";
  return !["127.0.0.1", "localhost", "tauri.localhost", "[::1]", "::1"].includes(host) || local.get("preview.picture", false) === true;
}

/** The page as rendered on this PC, as one picture to mark (phone over Tailscale). */
function PictureStage({ previewId, projectKey, device, version, rows, onMark }) {
  const [shot, setShot] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    setShot(null); setError("");
    previewCall("frame", { id: previewId, device }).then(value => alive && setShot(value), failure => alive && setError(failure.message || "The picture could not be made."));
    return () => { alive = false; };
  }, [previewId, device, version]);
  if (error) return <p className="nx-pp-note is-red">{(<ErrorNotice error={error} />)}</p>;
  if (!shot) return <div className="nx-stage-loading"><Spinner size={16} /></div>;
  return <NxMarkPicture src={previewFileUrl("frame", shot.fileUrl.split("name=").pop(), projectKey)} viewport={shot.viewport}
    rows={rows.filter(row => row.device === device)} onMark={onMark} alt={`Your app at ${device} width, as rendered on your PC`} />;
}

const FRAMES = { desktop: { width: 1440, height: 900, label: "Desktop 1440" }, phone: { width: 390, height: 844, label: "Phone 390" } };
const PING_MS = 60000;

// Only to the proxy's own origin, never "*": if the frame has navigated elsewhere the message is dropped.
function postTo(frame, key, origin, message) {
  if (!origin) return;
  try { frame?.contentWindow?.postMessage({ source: "nx-preview-host", key, ...message }, origin); } catch { /* frame gone */ }
}

function originOf(address) {
  try { return new URL(address).origin; } catch { return ""; }
}

/** One device: the real page at its logical width, scaled to fit the space it has. */
function DeviceFrame({ device, src, version, onFrame, state }) {
  const spec = FRAMES[device];
  const box = useRef(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => setSize({ w: entry.contentRect.width, h: entry.contentRect.height }));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const fitPhone = device === "phone";
  const scale = size.w ? Math.min(1, size.w / spec.width, fitPhone && size.h ? size.h / spec.height : 1) : 0;
  const height = fitPhone ? spec.height : Math.max(320, scale ? size.h / scale : spec.height);
  return (
    <figure className={`nx-pp-device is-${device}`} aria-label={`${spec.label} preview`}>
      <figcaption>
        <Icon as={device === "phone" ? Smartphone : Monitor} size={12} />{spec.label}
        {scale ? <span>{Math.round(scale * 100)}%</span> : null}
        {state?.status === "updated" ? <em><Clock>{now => `updated ${ago(state.at, now)}`}</Clock></em> : null}
      </figcaption>
      <div className="nx-pp-screen" ref={box}>
        {scale ? (
          <div className="nx-pp-scaled" style={{ width: spec.width * scale, height: height * scale }}>
            <iframe key={`${src}#${version}`} ref={element => onFrame(device, element)} src={src} title={`${spec.label}: your app`}
              style={{ width: spec.width, height, transform: `scale(${scale})` }}
              sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-downloads"
              allow="clipboard-write" referrerPolicy="no-referrer" />
          </div>
        ) : <Spinner size={14} />}
        {!state || state.status === "loading" ? <div className="nx-pp-loading" aria-hidden="true"><Spinner size={14} /></div> : null}
      </div>
    </figure>
  );
}

/** Drag, touch or keys: how much of the before shows over the after. */
export function BeforeAfter({ before, after, beforeLabel, afterLabel }) {
  const [split, setSplit] = useState(50);
  const area = useRef(null);
  const dragging = useRef(false);
  const place = event => {
    const rect = area.current.getBoundingClientRect();
    setSplit(Math.max(0, Math.min(100, ((event.clientX - rect.left) / rect.width) * 100)));
  };
  const keys = event => {
    const step = { ArrowLeft: -5, ArrowRight: 5, PageDown: -20, PageUp: 20 }[event.key];
    if (step) { event.preventDefault(); setSplit(value => Math.max(0, Math.min(100, value + step))); }
    if (event.key === "Home") { event.preventDefault(); setSplit(0); }
    if (event.key === "End") { event.preventDefault(); setSplit(100); }
  };
  return (
    <div className="nx-pp-compare" ref={area}
      onPointerDown={event => { dragging.current = true; event.currentTarget.setPointerCapture(event.pointerId); place(event); }}
      onPointerMove={event => { if (dragging.current) place(event); }}
      onPointerUp={() => { dragging.current = false; }} onPointerCancel={() => { dragging.current = false; }}>
      <ServiceImg src={after} alt={afterLabel} draggable={false} />
      <ServiceImg src={before} alt={beforeLabel} draggable={false} className="is-before" style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }} />
      <div className="nx-pp-handle" style={{ left: `${split}%` }} role="slider" tabIndex={0} aria-label="Before and after: drag or use the arrow keys"
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(split)} aria-valuetext={`${Math.round(split)}% before`} onKeyDown={keys}>
        <span><Icon as={ArrowLeftRight} size={14} /></span>
      </div>
      <span className="nx-pp-tag is-left">Before</span><span className="nx-pp-tag is-right">After</span>
    </div>
  );
}

const shotTime = stamp => (stamp ? new Date(stamp * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");

function ChangeView({ change, projectKey, onBack }) {
  const comparable = change.comparable || [];
  const [device, setDevice] = useState(comparable[0] || "desktop");
  const after = change.after?.shots?.[device];
  const before = change.before?.shots?.[device];
  const paired = comparable.includes(device);
  return (
    <section className="nx-pp-change" aria-label="Before and after">
      <header>
        <Button size="sm" icon={X} onClick={onBack}>Back to the page</Button>
        <Segmented size="sm" label="Device" value={device} onChange={setDevice}
          options={[{ value: "desktop", label: "Desktop" }, { value: "phone", label: "Phone" }]} />
      </header>
      <p className="nx-pp-meta">
        {change.files?.length ? `${change.files.length} file${change.files.length === 1 ? "" : "s"} changed: ${change.files.slice(0, 4).join(", ")}${change.files.length > 4 ? "…" : ""}` : "Source changed"}
        {" · "}version {change.fromIdentity?.slice(0, 7)} → {change.toIdentity?.slice(0, 7)}
      </p>
      {paired ? (
        <>
          <BeforeAfter before={previewFileUrl("capture", before.file, projectKey)} after={previewFileUrl("capture", after.file, projectKey)}
            beforeLabel={`Before, captured ${shotTime(before.capturedAt)}`} afterLabel={`After, captured ${shotTime(after.capturedAt)}`} />
          <p className="nx-pp-meta">Before captured {shotTime(before.capturedAt)} from version {change.fromIdentity?.slice(0, 7)} · after captured {shotTime(after.capturedAt)} from version {change.toIdentity?.slice(0, 7)}</p>
        </>
      ) : (
        <div className="nx-pp-missing" role="status">
          <Icon as={TriangleAlert} size={16} />
          <div>
            <strong>{change.beforeMissing ? "No before for this change" : after?.status !== "ok" ? "The after could not be captured" : `No matched pair at ${device} width`}</strong>
            <p>{change.beforeMissing || (after?.status !== "ok" ? `${after?.status || "missing"}: ${after?.detail || "no frame"}` : "Only one side was captured at this width.")}</p>
          </div>
          {after?.status === "ok" ? <ServiceImg src={previewFileUrl("capture", after.file, projectKey)} alt={`After, captured ${shotTime(after.capturedAt)}`} /> : null}
        </div>
      )}
    </section>
  );
}

function ChangesPanel({ previewId, projectKey, open, onOpen }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    const read = () => previewCall("changes", { id: previewId }).then(value => { if (alive) { setData(value); setError(""); } }, failure => alive && setError(failure.message));
    read();
    const timer = setInterval(read, 4000);
    return () => { alive = false; clearInterval(timer); };
  }, [open, previewId]);
  if (!open) return null;
  if (error) return <p className="nx-pp-note is-red">{(<ErrorNotice error={error} />)}</p>;
  if (!data) return <Spinner size={12} />;
  if (!data.switches?.captures) return <p className="nx-pp-note">Before/after captures are switched off on this PC (NEYVIA_PREVIEW_CAPTURES=0).</p>;
  return (
    <div className="nx-pp-list">
      <p className="nx-pp-note">Each version of the source is captured at desktop and phone width once it settles; a change compares the version before it with the one after.</p>
      {!data.changes.length ? <p className="nx-pp-note">No change yet{data.captureCount ? ` (${data.captureCount} version${data.captureCount === 1 ? "" : "s"} captured)` : ""}. Ask the chat for one and it shows here.</p> : null}
      <ul>
        {data.changes.map(change => (
          <li key={change.id}>
            <button type="button" onClick={() => onOpen(change, projectKey || data.projectKey)}>
              <strong>{shotTime(change.at)}</strong>
              <span>{change.files?.slice(0, 2).join(", ") || "source changed"}{change.files?.length > 2 ? ` +${change.files.length - 2}` : ""}</span>
              <em className={change.beforeMissing || !change.comparable.length ? "is-warn" : ""}>{change.beforeMissing ? "before missing"
                : change.comparable.length ? `${change.comparable.length} matched` : "after not a page"}</em>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function FeelPanel({ feel, previous, onChange, onReset, onRestore, onTell, reduced }) {
  return (
    <div className="nx-pp-feel">
      <label><span>Density</span><Segmented size="sm" label="Density" value={feel.density} options={DENSITY_OPTIONS} onChange={value => onChange({ ...feel, density: value })} /></label>
      <label><span>Motion speed</span><Segmented size="sm" label="Motion speed" value={feel.motion} options={MOTION_OPTIONS} onChange={value => onChange({ ...feel, motion: value })} /></label>
      <label><span>Contrast</span><Segmented size="sm" label="Contrast" value={feel.contrast} options={CONTRAST_OPTIONS} onChange={value => onChange({ ...feel, contrast: value })} /></label>
      <p className="nx-pp-note">{feel.motion === 0 ? `Reduced motion: animations stop and the page's own reduced-motion check answers yes${reduced === false ? " (not confirmed by the page yet)" : ""}. ` : ""}
        Kept for this project. The next change you ask for here carries it, so the chat keeps your choice.</p>
      <div className="nx-pp-row">
        <Button size="sm" icon={RotateCcw} disabled={sameFeel(feel, DEFAULT_FEEL)} onClick={onReset}>Reset to the page's own</Button>
        {previous && sameFeel(feel, DEFAULT_FEEL) && !sameFeel(previous, DEFAULT_FEEL) ? <Button size="sm" onClick={onRestore}>Undo reset</Button> : null}
        <Button size="sm" variant="outline" disabled={sameFeel(feel, DEFAULT_FEEL)} onClick={onTell}>Ask the chat to build it in</Button>
      </div>
    </div>
  );
}

function ClipsPanel({ open, recording, steps, onRecord, onStop, onDiscard, busy, error, refresh }) {
  const [clips, setClips] = useState(null);
  const [exported, setExported] = useState({});
  const [title, setTitle] = useState("");
  const [feature, setFeature] = useState("");
  useEffect(() => {
    if (!open) return;
    previewCall("clips", {}).then(value => setClips(value), failure => setClips({ error: failure.message, clips: [] }));
  }, [open, refresh]);
  if (!open) return null;
  return (
    <div className="nx-pp-list">
      {recording ? (
        <div className="nx-pp-rec" role="status">
          <span className="nx-pp-recdot" aria-hidden="true" /> Recording what you do in the page · {steps.length} step{steps.length === 1 ? "" : "s"}
          <div className="nx-pp-row">
            <input className="nx-pp-field" aria-label="What this clip shows" placeholder="What it shows (optional)" maxLength={120}
              value={title} onChange={event => setTitle(event.target.value)} />
            <input className="nx-pp-field is-short" aria-label="Feature number it shows" placeholder="Feature no." inputMode="numeric" title="The feature this clip is evidence for, such as 49"
              value={feature} onChange={event => setFeature(event.target.value.replace(/[^\d, ]/g, "").slice(0, 12))} />
          </div>
          <div className="nx-pp-row">
            <Button size="sm" variant="primary" icon={Square} disabled={!steps.length} loading={busy} onClick={() => onStop({ title: title.trim(), feature: feature.trim() })}>Stop and make the clip</Button>
            <Button size="sm" onClick={onDiscard}>Discard</Button>
          </div>
        </div>
      ) : (
        <div className="nx-pp-row">
          <Button size="sm" icon={Circle} disabled={clips?.switches && !clips.switches.clips} onClick={onRecord}>Record a clip</Button>
          <span className="nx-pp-note">Use the page as you would; the clip replays your steps in Chrome and keeps a video with no sound.</span>
        </div>
      )}
      {error ? <p className="nx-pp-note is-red">{(<ErrorNotice error={error} />)}</p> : null}
      {clips?.switches && !clips.switches.clips ? <p className="nx-pp-note">Demo clips are switched off on this PC (NEYVIA_DEMO_CLIPS=0).</p> : null}
      {!clips ? <Spinner size={12} /> : clips.clips.length ? (
        <ul className="nx-pp-clips">
          {clips.clips.slice(0, 8).map(clip => (
            <li key={clip.id}>
              <ServiceMedia src={previewFileUrl("clip", clip.file)} poster={clip.poster ? previewFileUrl("clip", clip.poster) : undefined}
                controls muted playsInline preload="metadata" />
              <div>
                <strong>{clip.label || clip.featureId || "Clip"}</strong>
                <span>{shotTime(clip.recordedAt)} · {clip.seconds}s · {clip.steps.length} steps · {clip.device} · {clip.present ? `sha ${clip.sha256.slice(0, 8)}` : "file missing"}</span>
                {clip.build?.identity ? <span>From source version {clip.build.identity.slice(0, 7)}</span> : null}
                <div className="nx-pp-row">
                  <Button size="sm" icon={Download} disabled={!clip.present} onClick={() => previewCall("clip.export", { id: clip.id }).then(
                    value => setExported(current => ({ ...current, [clip.id]: value.path })),
                    failure => setExported(current => ({ ...current, [clip.id]: `Not exported: ${failure.message}` })))}>Export</Button>
                  {clip.present ? <a className="nx-pp-link" href={previewFileUrl("clip", clip.file, "", true)} download
                    onClick={event => { if (needsServiceFetch(event.currentTarget.href)) { event.preventDefault(); void openPageTab(event.currentTarget.href); } }}>Download</a> : null}
                </div>
                {exported[clip.id] ? <span className="nx-pp-note">{exported[clip.id]}</span> : null}
              </div>
            </li>
          ))}
        </ul>
      ) : <p className="nx-pp-note">No clips yet.</p>}
    </div>
  );
}

function Banner({ problem, onReload, onAsk }) {
  if (!problem) return null;
  const title = problem.type === "build-error" ? "Build error" : problem.type === "server-down" ? "The dev server is not answering" : "The page hit an error";
  return (
    <div className={`nx-pp-banner is-${problem.type}`} role="alert">
      <Icon as={TriangleAlert} size={15} />
      <div>
        <strong>{title}{(problem.file ? (<ErrorNotice error={` · ${problem.file.split(/[\\/]/).slice(-2).join("/")}`} />) : "")}</strong>
        <p>{String(problem.message || problem.detail || "").split("\n").slice(0, 3).join(" ").slice(0, 300)}</p>
      </div>
      <div className="nx-pp-row">
        <Button size="sm" variant="outline" onClick={onAsk}>{problem.type === "server-down" ? "Ask the chat to start it" : "Ask the chat to fix it"}</Button>
        <Button size="sm" icon={RefreshCw} onClick={onReload}>Try again</Button>
      </div>
    </div>
  );
}

export function NxProjectPreview({ url, sessionId }) {
  const session = useNx(state => state.sessions[sessionId]);
  const run = useNx(state => state.runs[sessionId]);
  const project = session?.cwd || "";
  const [opened, setOpened] = useState({ status: "opening" });
  const [attempt, setAttempt] = useState(0);
  const [device, setDevice] = useState(() => local.get(`preview.device.${project}`, "both"));
  const [version, setVersion] = useState(0);
  const [frames, setFrames] = useState({});
  const [pointing, setPointing] = useState(false);
  const [marks, setMarks] = useState([]);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState("");
  const marksRef = useRef(marks);
  marksRef.current = marks;
  const [picture] = useState(pictureMode);
  const [panel, setPanel] = useState(null);
  const [feel, setFeel] = useState(DEFAULT_FEEL);
  const [previousFeel, setPreviousFeel] = useState(null);
  const [reduced, setReduced] = useState(null);
  const [problem, setProblem] = useState(null);
  const [change, setChange] = useState(null);
  const [asked, setAsked] = useState(null);
  const [recording, setRecording] = useState(false);
  const [steps, setSteps] = useState([]);
  const [clipBusy, setClipBusy] = useState(false);
  const [clipError, setClipError] = useState("");
  const [clipsVersion, setClipsVersion] = useState(0);
  const [narrow, setNarrow] = useState(false);
  const [agentFrame, setAgentFrame] = useState(null);
  const [agentView, setAgentView] = useState(false);
  const refs = useRef({});
  const root = useRef(null);
  const preview = opened.preview;
  const key = preview?.key;
  const previewId = preview?.id;
  const proxyOrigin = preview ? originOf(preview.proxyUrl) : "";

  useEffect(() => {
    setAgentFrame(null); setAgentView(false);
    if (!previewId) return undefined;
    let alive = true, busy = false;
    const read = async () => {
      if (busy || document.hidden) return;
      busy = true;
      try { const value = await previewCall("model.latest", { id: previewId }); if (alive) setAgentFrame(value.frame || null); }
      catch { /* The normal preview ping handles a closed server. */ }
      finally { busy = false; }
    };
    void read();
    const timer = setInterval(read, 3000);
    return () => { alive = false; clearInterval(timer); };
  }, [previewId]);

  // Open (or reuse) the proxy for this chat's project and dev server; close it when the pane goes.
  useEffect(() => {
    // The service finds the chat's folder itself; a chat the UI has no folder for yet (a native agent's new chat)
    // still gets its preview instead of a plain browser page.
    if (!sessionId) { setOpened({ status: "no-project" }); return undefined; }
    let alive = true;
    let id = null;
    let hold = null;
    // The service binds the chat's own folder and checks that this address is a dev server the chat started.
    previewCall("open", { url, sessionId }).then(value => {
      if (!alive) { if (value.preview) void previewCall("close", { id: value.preview.id, hold: value.hold }).catch(() => {}); return; }
      if (value.off) { setOpened({ status: "off" }); return; }
      id = value.preview.id;
      hold = value.hold;
      setOpened({ status: "ready", preview: value.preview });
      setFeel(value.feel.feel); setPreviousFeel(value.feel.previous || null);
    }, failure => alive && setOpened({ status: "error", error: failure.message }));
    const timer = setInterval(() => { if (id) void previewCall("ping", { id, hold }).catch(() => setOpened({ status: "error", error: "The preview closed; open it again." })); }, PING_MS);
    // Releases only this view's hold: another window on the same chat keeps its preview.
    return () => { alive = false; clearInterval(timer); if (id) void previewCall("close", { id, hold }).catch(() => {}); };
  }, [project, url, sessionId, attempt]);

  useLayoutEffect(() => {
    const element = root.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => setNarrow(entry.contentRect.width < 640));
    observer.observe(element);
    return () => observer.disconnect();
  }, [opened.status]);
  const shown = (narrow || picture) && device === "both" ? "phone" : device;
  const devices = shown === "both" ? ["desktop", "phone"] : [shown];

  const broadcast = useCallback(message => {
    for (const frame of Object.values(refs.current)) postTo(frame, key, proxyOrigin, message);
  }, [key, proxyOrigin]);
  const onFrame = useCallback((name, element) => { refs.current[name] = element; }, []);

  // Messages from the page's bridge, matched to the frame that sent them.
  useEffect(() => {
    if (!key) return undefined;
    const listen = event => {
      const data = event.data;
      if (event.origin !== proxyOrigin || !data || data.source !== "nx-preview" || data.key !== key) return;
      const name = Object.keys(refs.current).find(device => refs.current[device]?.contentWindow === event.source);
      if (!name) return;
      const frame = refs.current[name];
      if (data.type === "ready" || data.type === "loaded") {
        setFrames(current => ({ ...current, [name]: { status: current[name]?.status === "updated" ? "updated" : "ready", at: data.at, sourceTags: data.sourceTags } }));
        postTo(frame, key, proxyOrigin, { type: "feel", feel });
        postTo(frame, key, proxyOrigin, { type: "pins", pins: marksRef.current.filter(row => row.device === name).map(row => markPin(row.mark, row.n)) });
        if (pointing) postTo(frame, key, proxyOrigin, { type: "point", on: true });
        if (recording) postTo(frame, key, proxyOrigin, { type: "record", on: true });
      } else if (data.type === "updated") {
        setFrames(current => ({ ...current, [name]: { ...current[name], status: "updated", at: data.at } }));
        setProblem(current => (current?.type === "runtime-error" ? null : current));
      } else if (data.type === "build-error" || data.type === "server-down" || data.type === "runtime-error") {
        setProblem({ ...data, device: name });
      } else if (data.type === "build-ok") {
        // Every new page says this once; a runtime error it raised while loading stays shown.
        setProblem(current => (current?.type === "runtime-error" ? current : null));
      } else if (data.type === "mark" && data.mark) {
        addMark(name, data.mark);
      } else if (data.type === "point-cancel") {
        setPointing(false); broadcast({ type: "point", on: false });
      } else if (data.type === "step") {
        setSteps(current => (current.length >= 40 ? current : [...current, { ...data.step, at: data.at }]));
      } else if (data.type === "feel-applied") {
        setReduced(data.reducedMotion);
      } else if (data.type === "found") {
        setAsked(current => (current && data.request === current.request ? { ...current, after: data.element, checkedAt: Date.now() } : current));
      }
    };
    window.addEventListener("message", listen);
    return () => window.removeEventListener("message", listen);
  }, [key, proxyOrigin, previewId, feel, pointing, recording, broadcast]);

  useEffect(() => { broadcast({ type: "point", on: pointing }); }, [pointing, broadcast]);
  // The numbered pins on each page follow the list: a removed mark leaves the page too.
  useEffect(() => {
    for (const [name, frame] of Object.entries(refs.current)) postTo(frame, key, proxyOrigin, { type: "pins", pins: marks.filter(row => row.device === name).map(row => markPin(row.mark, row.n)) });
  }, [marks, key, proxyOrigin]);
  useEffect(() => { broadcast({ type: "record", on: recording }); }, [recording, broadcast]);
  useEffect(() => {
    if (!pointing) return undefined;
    const escape = event => { if (event.key === "Escape") setPointing(false); };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [pointing]);

  // After the chat's change, look for the element again and say what changed on it. The change is the project's
  // files changing (polled from the service while a request is open), not any movement in the page (its own
  // animations, the person's clicks, the feel). The chat's own run says whether it still works.
  const working = run ? ["running", "starting", "waiting", "queued", "waiting_approval"].includes(run.state) : session?.status === "working";
  const sawWork = useRef(false);
  useEffect(() => { if (asked && working) sawWork.current = true; }, [asked, working]);
  const askedAt = asked?.at;
  useEffect(() => {
    if (!askedAt || !previewId) return undefined;
    const timer = setInterval(() => {
      previewCall("source", { id: previewId }).then(value => setAsked(current => (
        current && current.at === askedAt && current.signature && value.signature !== (current.signatureNow || current.signature)
          ? { ...current, signatureNow: value.signature, changedAt: Date.now() } : current)), () => {});
    }, 2000);
    return () => clearInterval(timer);
  }, [askedAt, previewId]);
  useEffect(() => {
    if (!asked) return undefined;
    if (asked.changedAt && (!asked.checkedAt || asked.changedAt > asked.checkedAt)) {
      // Hot reload lands within a second or two; look once the page has had that time (again after a later edit).
      const timer = setTimeout(() => {
        const frame = refs.current[asked.device] || Object.values(refs.current)[0];
        const exact = asked.located?.basis === "compiler-jsx-source" && asked.located.exact;
        postTo(frame, key, proxyOrigin, { type: "find", request: asked.request, src: exact ? asked.element.src : "", srcIndex: exact ? asked.element.srcIndex : -1,
          selector: asked.element.selector, highlight: true });
      }, 2500);
      return () => clearTimeout(timer);
    }
    if (!working && sawWork.current && !asked.changedAt && !asked.noChange) {
      // The run ended: give the last poll a moment, then say plainly that no file changed.
      const timer = setTimeout(() => setAsked(current => (current && !current.changedAt ? { ...current, noChange: true } : current)), 4500);
      return () => clearTimeout(timer);
    }
    return undefined;
  }, [asked, working, key, proxyOrigin]);

  // Every feel change shows at once and reaches the service in the order it was made. A reply only updates the
  // screen when nothing newer was chosen meanwhile: a slow Reset reply used to put the page's own feel back over
  // choices made after it, while the service kept those choices (seen on 0da3e24 at 390 and 1440).
  const feelQueue = useRef(Promise.resolve());
  const feelEpoch = useRef(0);
  const sendFeel = (op, args, apply) => {
    const epoch = ++feelEpoch.current;
    const sent = feelQueue.current.then(() => previewCall(op, { id: previewId, ...args }));
    feelQueue.current = sent.catch(() => {});
    return sent.then(value => { if (epoch === feelEpoch.current) apply(value); return value; });
  };
  const showFeel = next => { setFeel(next); broadcast({ type: "feel", feel: next }); };
  const saveFeel = next => {
    showFeel(next);
    void sendFeel("feel.set", { feel: next }, value => setPreviousFeel(value.previous || null)).catch(() => {});
  };
  const fromService = value => { setPreviousFeel(value.previous || null); if (!sameFeel(value.feel, feel)) showFeel(value.feel); };
  const resetFeel = () => { setPreviousFeel(feel); showFeel(DEFAULT_FEEL); return sendFeel("feel.reset", {}, fromService); };
  const restoreFeel = () => { if (previousFeel) { showFeel(previousFeel); setPreviousFeel(null); } return sendFeel("feel.restore", {}, fromService); };
  const tellFeel = () => previewCall("feel.get", { id: previewId }).then(value => {
    const text = `${value.note}\nPlease build this into the project's own styles so it holds outside the preview too.`;
    if (!sendToChat(sessionId, text)) void sendMessage(sessionId, text);
  });
  const askFix = () => {
    const text = problem?.type === "server-down"
      ? `The preview of ${url} says the dev server is not answering. Please start it again (same port) and tell me when it is up.`
      : `The preview of ${url} shows this ${problem?.type === "build-error" ? "build error" : "error"}${problem?.file ? ` in ${problem.file}` : ""}:\n${String(problem?.message || "").slice(0, 1500)}\nPlease fix it.`;
    if (!sendToChat(sessionId, text)) void sendMessage(sessionId, text);
  };
  function addMark(device, mark) {
    setMarks(current => (current.length >= 12 ? current : [...current, { n: (current.at(-1)?.n || 0) + 1, device, mark, note: "" }]));
  }
  const sendMarks = async () => {
    if (!marks.length || sending) return;
    setSending(true); setSendError("");
    try {
      const sent = await previewCall("marks.send", { id: previewId, marks: marks.map(row => ({ ...row.mark, device: row.device, note: row.note })) });
      let { how, outcome } = sendToChatAndWait(sessionId, sent.text);
      if (!how) { await sendMessage(sessionId, sent.text); how = "sent"; }
      else {
        if (!outcome) throw new Error("The notes are in the chat's box; they have not been sent.");
        const ended = await outcome;
        if (!ended.ok) throw new Error(ended.message || "The notes weren't sent. Check the chat's box.");
      }
      // The first marked element is watched after the chat's change (the others are in its message and pictures).
      const first = sent.marks.find(row => row.element);
      setAsked(first ? { how, element: first.element, located: first.located, device: first.device || "desktop", at: Date.now(),
        signature: sent.signature, request: `r${Date.now()}`, count: sent.marks.length } : null);
      sawWork.current = false;
      setMarks([]); setPointing(false);
    } catch (failure) {
      setSendError(failure.message || "The notes weren't sent.");
    } finally {
      setSending(false);
    }
  };
  const reload = () => { setProblem(null); setFrames({}); setVersion(value => value + 1); };
  const makeClip = async ({ title = "", feature = "" } = {}) => {
    setClipBusy(true); setClipError("");
    try {
      const recorded = steps.map((step, index) => ({ ...step, ms: Math.max(400, Math.min(2500, (steps[index + 1]?.at || step.at + 900) - step.at)) }));
      await previewCall("clip.record", { id: previewId, steps: recorded, device: shown === "both" ? "desktop" : shown,
        label: title || `${session?.title || "Preview"}: ${recorded.length} steps`, featureId: feature, evidence: `chat ${sessionId}` });
      setRecording(false); setSteps([]); setClipsVersion(value => value + 1);
    } catch (failure) {
      setClipError(failure.message || "The clip was not made.");
    } finally {
      setClipBusy(false);
    }
  };

  const verdict = useMemo(() => (asked && asked.after !== undefined ? elementDiff(asked.element, asked.after) : null), [asked]);

  if (opened.status === "off") return <NxArtifactPane target={url} />;
  if (opened.status === "no-project") return <NxArtifactPane target={url} />;
  if (opened.status === "opening") return <div className="nx-stage-loading"><Spinner size={16} /></div>;
  if (opened.status === "error") {
    return (
      <div className="nx-pp-banner is-server-down" role="alert"><Icon as={TriangleAlert} size={15} />
        <div><strong>The preview could not open</strong><p>{(<ErrorNotice error={opened.error} />)}</p></div>
        <Button size="sm" onClick={() => { setOpened({ status: "opening" }); setAttempt(value => value + 1); }}>Try again</Button>
      </div>
    );
  }
  const tags = Object.values(frames).some(frame => frame?.sourceTags);
  return (
    <div className={`nx-pp nx-pp-root${narrow ? " is-narrow" : ""}${pointing ? " is-pointing" : ""}`} ref={root}>
      <header className="nx-pp-bar">
        <span className="nx-pp-url" title={`${preview.upstream} (shown through this PC's preview copy)`}><Icon as={Globe} size={13} />{preview.upstream.replace(/^http:\/\//, "")}</span>
        <Segmented size="sm" label="Device" value={shown} onChange={value => { setDevice(value); local.set(`preview.device.${project}`, value); }}
          options={[{ value: "desktop", label: "Desktop" }, { value: "phone", label: "Phone" }, ...(narrow || picture ? [] : [{ value: "both", label: "Both" }])]} />
        <span className="nx-head-spacer" />
        {agentFrame ? <Button size="sm" variant={agentView ? "primary" : "ghost"} onClick={() => setAgentView(value => !value)}>{agentView ? "Your page" : "Agent’s view"}</Button> : null}
        {picture ? null : <IconButton size="sm" icon={Crosshair} label={pointing ? "Stop marking (Esc)" : "Mark the page: tap an element or draw a box, then say what should change"} active={pointing}
          onClick={() => setPointing(value => !value)} />}
        <IconButton size="sm" icon={SlidersHorizontal} label="Feel: density, motion, contrast" active={panel === "feel"} onClick={() => setPanel(value => (value === "feel" ? null : "feel"))} />
        <IconButton size="sm" icon={ArrowLeftRight} label="Changes: before and after" active={panel === "changes"} onClick={() => setPanel(value => (value === "changes" ? null : "changes"))} />
        <IconButton size="sm" icon={Film} label="Demo clips" active={panel === "clips" || recording} onClick={() => setPanel(value => (value === "clips" ? null : "clips"))} />
        <IconButton size="sm" icon={RefreshCw} label="Reload the page" onClick={reload} />
        <Button size="sm" variant="ghost" icon={Globe} onClick={() => os.openApp("browser", "", url)}>{narrow ? "Browser" : "Open in Browser"}</Button>
      </header>
      {pointing ? <p className="nx-pp-hint" role="status">Tap an element, or drag a box around an area; write a note for each, as many as you like. Esc stops.{tags ? "" : " This page carries no compiler source, so source lines will be likely places, not exact."}</p> : null}
      {picture ? <p className="nx-pp-hint" role="status">This is your app as rendered on your PC. Tap an element (or draw a box) and write what should change.</p> : null}
      <Banner problem={problem} onReload={reload} onAsk={askFix} />
      {asked ? (
        <p className={`nx-pp-asked${verdict?.found === false ? " is-warn" : ""}`} role="status">
          {asked.after === undefined ? (asked.noChange && !working ? "The chat finished without changing the project's files, so the page is as before."
            : working ? <><Spinner size={10} /> The chat is changing &lt;{asked.element.tag}&gt;{asked.count > 1 ? ` and ${asked.count - 1} more` : ""}…</> : `Sent ${asked.count > 1 ? `${asked.count} notes` : "your note"} to this chat${asked.how === "drafted" ? " (added to your message box: the chat was busy)" : ""}. Waiting for its change.`)
            : verdict?.found === false ? "After the change, the picked element is no longer at that place in the page."
              : verdict?.changes.length ? `Changed on <${asked.element.tag}>: ${verdict.changes.map(row => `${row.what} ${row.from ?? "—"} → ${row.to ?? "—"}`).join("; ")}`
                : `The chat finished, and <${asked.element.tag}> looks the same as before.`}
          <CloseButton size="sm" label="Dismiss" onClick={() => setAsked(null)} />
        </p>
      ) : null}
      <div className="nx-pp-body">
        {agentView && agentFrame ? <figure className="nx-pp-agent-view"><figcaption>Agent’s view · {agentFrame.device} · {agentFrame.colorScheme}. This is the page the agent clicks and types in.</figcaption><ServiceImg src={previewFileUrl("frame", agentFrame.fileUrl.split("name=").pop(), preview.projectKey)} alt={`Latest rendered ${agentFrame.device} page used by the agent`} /></figure>
        : change ? <ChangeView change={change.row} projectKey={change.projectKey} onBack={() => setChange(null)} /> : (
          picture ? <PictureStage previewId={previewId} projectKey={preview.projectKey} device={shown} version={version} rows={marks} onMark={mark => addMark(shown, mark)} /> : (
          <div className={`nx-pp-stage is-${shown}`}>
            {devices.map(name => <DeviceFrame key={name} device={name} src={preview.proxyUrl} version={version} onFrame={onFrame} state={frames[name]} />)}
          </div>)
        )}
        {panel ? (
          <aside className="nx-pp-panel" aria-label={panel === "feel" ? "Feel" : panel === "changes" ? "Changes" : "Demo clips"}>
            <header><strong>{panel === "feel" ? "Feel for this project" : panel === "changes" ? "Before and after" : "Demo clips"}</strong>
              <CloseButton size="sm" label="Close" onClick={() => setPanel(null)} /></header>
            {panel === "feel" ? <FeelPanel feel={feel} previous={previousFeel} onChange={saveFeel} onReset={resetFeel} onRestore={restoreFeel} onTell={tellFeel} reduced={reduced} /> : null}
            <ChangesPanel previewId={previewId} projectKey={preview.projectKey} open={panel === "changes"} onOpen={(row, projectKey) => setChange({ row, projectKey })} />
            <ClipsPanel open={panel === "clips"} recording={recording} steps={steps} busy={clipBusy} error={clipError} refresh={clipsVersion}
              onRecord={() => { setSteps([]); setRecording(true); setPointing(false); }} onStop={meta => void makeClip(meta)} onDiscard={() => { setRecording(false); setSteps([]); }} />
          </aside>
        ) : null}
      </div>
      <NxMarksTray marks={marks} sending={sending} error={sendError}
        hint={!sameFeel(feel, DEFAULT_FEEL) ? "Your feel choice for this project goes with them." : ""}
        onNote={(n, note) => setMarks(current => current.map(row => (row.n === n ? { ...row, note } : row)))}
        onRemove={n => setMarks(current => current.filter(row => row.n !== n))} onClear={() => setMarks([])} onSend={() => void sendMarks()} />
    </div>
  );
}
