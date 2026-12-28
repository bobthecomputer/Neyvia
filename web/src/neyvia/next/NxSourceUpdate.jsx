import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useRef, useState } from "react";
import { backendBase, callNx, isDesktopApp } from "./nxApi.js";
import { Button } from "./nxPrimitives.jsx";

const ACTIVE = new Set(["starting", "freezing", "dependencies", "compiling", "checking", "switching", "waiting_turns", "rolling_back"]);
const date = value => value ? new Date(value).toLocaleString("en-GB") : "Not recorded by this older release";

export function SourceUpdate() {
  const inPreview = window.location.pathname.startsWith("/api/neyvia-update/preview/");
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [previewStamp, setPreviewStamp] = useState("");
  const [viewedStamp, setViewedStamp] = useState("");
  const previewRef = useRef(null);
  useEffect(() => {
    let closed = false;
    let timer;
    const poll = async () => {
      try {
        const next = await callNx("neyvia_update_status_command");
        if (closed) return;
        setState(next); setError("");
        if (next.job?.stage === "ready" && !inPreview && !isDesktopApp()) setPreviewStamp(next.job.candidate.stamp);
      } catch (failure) {
        if (!closed) setError(failure.message);
      }
      if (!closed) timer = setTimeout(poll, 2500);
    };
    void poll();
    return () => { closed = true; clearTimeout(timer); };
  }, []);
  const job = state?.job || {};
  const candidate = job.candidate;
  const busy = sending || ACTIVE.has(job.stage);
  const ready = !inPreview && job.stage === "ready" && job.check?.ok;
  const previewBase = backendBase() || (isDesktopApp() ? "http://127.0.0.1:47881" : "");
  const previewUrl = candidate ? `${previewBase}${candidate.previewUrl}` : "";
  const openPreview = async () => {
    try {
      if (isDesktopApp()) await callNx("neyvia_update_preview_command", { stamp: candidate.stamp });
      setPreviewStamp(candidate.stamp);
    } catch (failure) { setError(failure.message || String(failure)); }
  };
  useEffect(() => {
    const rendered = event => {
      if (event.data?.type === "neyvia-candidate-ready" && event.data.stamp === candidate?.stamp && event.source === previewRef.current?.contentWindow && event.origin === new URL(previewUrl, window.location.href).origin) setViewedStamp(candidate.stamp);
    };
    window.addEventListener("message", rendered);
    return () => window.removeEventListener("message", rendered);
  }, [candidate?.stamp, previewUrl]);
  const run = async action => {
    setSending(true); setError("");
    const previous = state;
    setState(current => ({ ...current, job: { ...current?.job, ...(action === "build" ? { candidate: null, check: null } : {}), error: "", rollback: "not_required", stage: action === "switch" ? "switching" : "starting", message: action === "switch" ? "Switching service; reconnecting automatically…" : "Starting candidate build…" } }));
    if (action === "build") { setPreviewStamp(""); setViewedStamp(""); }
    try {
      await callNx(`neyvia_update_${action}_command`, action === "switch" ? { stamp: candidate.stamp, confirm: "Switch to this previewed candidate" } : {});
    } catch (failure) { setError(failure.message); setState(previous); }
    finally { setSending(false); }
  };
  return <div className="nx-source-update">
    <p>Builds a whole version from this PC, lets you try it, then switches. It goes back by itself if the new one fails.</p>
    {state ? <p>Running now: {state.running.version || "version not recorded"}, {state.running.stamp}, built {date(state.running.builtAt)}.</p> : null}
    <div className="nx-set-buttons">
      <Button variant="outline" disabled={inPreview || !state?.supported || busy} onClick={() => void run("build")}>Build a version to try</Button>
      {ready ? <Button variant="outline" onClick={() => void openPreview()}>Try it</Button> : null}
      {ready && isDesktopApp() && previewStamp === candidate.stamp && viewedStamp !== candidate.stamp ? <Button variant="outline" onClick={() => setViewedStamp(candidate.stamp)}>I tried it</Button> : null}
      {ready ? <Button disabled={busy || viewedStamp !== candidate.stamp} onClick={() => void run("switch")}>Switch to it</Button> : null}
      {job.stage === "switched" ? <Button onClick={() => window.location.reload()}>Load the new version</Button> : null}
    </div>
    <p className="nx-set-said" role="status" aria-live="polite">{inPreview ? "You are looking at the version to try. Go back to the running app to switch." : job.message || "Nothing changes until you switch."}{busy ? " You can keep working; it goes on if you leave this page." : ""}</p>
    {candidate ? <p>Ready to try: {candidate.version}, {candidate.stamp}, built {date(candidate.builtAt)}{job.check?.ok ? ". It loads." : "."}</p> : null}
    {error || job.error ? <div role="alert" className="nx-update-error"><p>{(error ? (<ErrorNotice error={error} />) : (<ErrorNotice error={job.error} />))}</p><p>Going back: {job.rollback || "not started"}{job.servingStamp ? `. Running ${job.servingStamp}` : ""}.</p></div> : null}
    {state?.changes ? <details><DisclosureSummary>{state.changes.pending ? "Comparing changes…" : `Changes since the running version (${state.changes.files.length}${state.changes.complete ? "" : "+"})`}</DisclosureSummary><p className="nx-set-said">{state.changes.note}</p><ul className="nx-update-files">{state.changes.files.map(file => <li key={file}>{file}</li>)}</ul></details> : null}
    {ready && !isDesktopApp() && previewStamp === candidate?.stamp ? <div className="nx-update-preview">
      <p>Only for trying; what runs has not changed. <a href={previewUrl} target="_blank" rel="noreferrer">Open it full screen</a></p>
      <iframe ref={previewRef} title={`Neyvia candidate ${candidate.stamp}`} src={previewUrl} />
    </div> : null}
  </div>;
}
