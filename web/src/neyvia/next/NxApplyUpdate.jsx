import { useEffect, useState } from "react";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { callNx } from "./nxApi.js";
import { Button } from "./nxPrimitives.jsx";
import { Menu } from "./NxPage.jsx";
import { Setting, SettingError, SettingMore } from "./NxSettingsKit.jsx";
import { saveDraftsForReload } from './nxRecoveryPosition.js';
import { memoryDrafts } from './nxMemoryDrafts.js';

// Apply update (src/grant_agent/neyvia_apply.py): one button that gets what you and your agents changed on this
// PC into the running Neyvia. The same job runs from the command line: npm run apply.
const ACTIVE = new Set(["starting", "comparing", "building", "checking", "switching", "reloading", "waiting", "restarting", "resuming", "verifying", "rolling_back"]);
const KINDS = [["interface", "screen"], ["service", "service"], ["checks", "check"]];

const when = stamp => {
  if (stamp === "editable-tree") return "the editable copy";
  const part = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(String(stamp || ""));
  if (!part) return stamp || "not known";
  return new Date(+part[1], +part[2] - 1, +part[3], +part[4], +part[5])
    .toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};

const COMPARING = "Comparing with the changes on this PC…";
function pendingLine(pending) {
  if (!pending || pending.comparing) return COMPARING;
  if (pending.error) return `Could not compare: ${pending.error}`;
  const parts = KINDS.map(([kind, label]) => [pending.groups?.[kind]?.length || 0, label]).filter(([count]) => count);
  if (!parts.length) return "Up to date with the changes on this PC.";
  return `Waiting to go in: ${parts.map(([count, label]) => `${count} ${label} file${count === 1 ? "" : "s"}`).join(", ")}.`;
}

function Steps({ job }) {
  const steps = job.steps || [];
  if (!steps.length) return null;
  const seen = new Set();
  const shown = steps.filter(step => { const key = step.stage + step.message; if (seen.has(key)) return false; seen.add(key); return true; });
  // Each step with how long it took (until the next one started), so a slow part is easy to spot.
  return <details className="nx-apply-steps">
    <DisclosureSummary>What it did{job.totalSeconds != null ? `, in ${job.totalSeconds} s` : ""}</DisclosureSummary>
    <ol>{shown.map((step, index) => {
      const next = shown[index + 1];
      const took = next ? (next.atMs - step.atMs) / 1000 : null;
      return <li key={index}><span className="nx-apply-at">{took == null ? "" : `${took.toFixed(1)} s`}</span> {step.message}</li>;
    })}</ol>
  </details>;
}

function Recent({ history }) {
  const recent = (history || []).filter(entry => entry.seconds != null).slice(-3).reverse();
  if (!recent.length) return null;
  return <ul className="nx-set-facts" aria-label="Recent updates">{recent.map(entry => <li key={entry.stamp + entry.seconds}><span>{when(entry.stamp)}</span><span>{(entry.how || []).join(", ") || entry.action}, {entry.seconds} s</span></li>)}</ul>;
}

export function ApplyUpdate() {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState("");
  const [shell, setShell] = useState(null);
  const stage = state?.job?.stage;
  const running = ACTIVE.has(stage);
  useEffect(() => {
    let closed = false;
    let timer;
    const poll = async () => {
      try {
        const desktop = await window.__TAURI_INTERNALS__?.invoke("desktop_shell_status").catch(() => null);
        if (!closed) setShell(desktop || null);
        const next = await callNx("neyvia_update_apply_status_command", { desktopInputs: desktop?.sourceHashes });
        if (!closed) { setState(next); setError(""); }
      } catch (failure) {
        if (!closed) setError(/Unknown|not supported|unknown command/i.test(failure.message || "")
          ? "The running service is older than Apply update. Run “npm run apply” once from the Neyvia folder; after that this button works."
          : failure.message);
      }
      if (!closed) timer = setTimeout(poll, ACTIVE.has(stage) ? 1500 : 5000);
    };
    void poll();
    return () => { closed = true; clearTimeout(timer); };
  }, [stage]);
  const job = state?.job || {};
  const needsRestart = stage === "done" && job.result === "restart_needed";
  const count = (state?.pending?.count || 0) + (state?.desktop?.changes?.length || 0);
  const desktopReady = Boolean(window.__TAURI_INTERNALS__) && state?.desktop?.ready && (!shell || state.desktop.changes?.length > 0);
  const send = async (command, payload = {}) => {
    setSending(command); setError("");
    try {
      await callNx(command, { ...payload, desktopInputs: shell?.sourceHashes });
      setState(current => ({ ...current, job: { ...current?.job, ...(payload.cancel || payload.resumeNow ? { message: payload.cancel ? "Stopping…" : "Restarting now; working chats continue after it…" }
        : { stage: "starting", message: "Starting…", steps: [], error: "", waitingFor: [] }) } }));
    } catch (failure) { setError(failure.message || String(failure)); }
    finally { setSending(""); }
  };
  const live = state?.live;
  const restartDesktop = async (rollback = false) => {
    if (!(window.__neyviaDesktopRecovery?.prepareReload() ?? saveDraftsForReload(window, document, localStorage))) {
      setError(memoryDrafts.hasDrafts() ? "Save or cancel your unfinished memory before restarting."
        : "Your draft could not be saved, or an attachment is still unsent. Keep this window open."); return;
    }
    setSending("desktop"); setError("");
    try {
      if (shell) await window.__TAURI_INTERNALS__.invoke("desktop_shell_restart", { manifest: state?.desktop?.manifest, rollback });
      else {
        const reply = await callNx("neyvia_update_apply_command", { finishDesktop: true });
        if (!reply.readyToExit) throw new Error("The desktop update is not ready. Apply update again.");
        await window.__TAURI_INTERNALS__.invoke("plugin:process|exit", { code: 0 });
      }
    }
    catch (failure) { setError(String(failure?.message || failure)); setSending(""); }
  };
  const interfaceSwitched = stage === "done" && (job.how || []).some(line => line.endsWith("interface served"));
  const waiting = desktopReady && !state?.pending?.count ? 'Restart the window to finish the update.' : state?.desktop?.changes?.length && !state?.pending?.count ? 'The desktop window has changes waiting.' : pendingLine(state?.pending);
  const retry = needsRestart ? <Button variant="primary" disabled={Boolean(sending) || Boolean(error) || Boolean(state?.pending?.error)}
    title="Use the update that is already prepared and try the restart again, with the usual safety checks"
    onClick={() => void send("neyvia_update_apply_command", { retryRestart: true })}>Try the restart again</Button> : null;
  const apply = !needsRestart && (!desktopReady || state?.pending?.count > 0) ? <Button variant={count || running ? "primary" : "outline"} loading={sending === "neyvia_update_apply_command" || (running && job.action !== "rollback")}
    disabled={running || Boolean(state?.desktop?.building && !state?.pending?.count) || Boolean(sending) || Boolean(error) || Boolean(state?.pending?.error) || Boolean(state?.pending?.groups && !count)}
    title="Build only what changed, check it, and switch the running app to it" onClick={() => void send("neyvia_update_apply_command")}>Apply update</Button> : null;
  const goBack = !running && [
    state?.canRollBack ? { id: "go-back", label: "Go back to the previous version", hint: "Switch back to what was running before the last update", disabled: Boolean(sending), onSelect: () => void send("neyvia_update_rollback_command") } : null,
    shell?.canRollBack ? { id: "go-back-desktop", label: "Go back to the previous desktop window", disabled: Boolean(sending), onSelect: () => void restartDesktop(true) } : null,
  ].filter(Boolean);
  const notices = (job.notices || []).filter(line => line !== job.message);
  return <div className="nx-apply">
    <Setting className="nx-set-row" title={live?.web ? `Neyvia from ${when(live.web)}` : "Neyvia"}
      line={<span className="nx-apply-pending" aria-busy={waiting === COMPARING}>{waiting}</span>}
      below={stage || state?.desktop?.building || state?.desktop?.error || shell?.error || error || job.error ? <>
        {state?.desktop?.building && !desktopReady ? <p role="status">The desktop window is being built in the background. Everything else is in.</p> : state?.desktop?.error ? <p role="status"><ErrorNotice error={state.desktop.error} /></p> : null}
        {shell?.error ? <p role="status"><ErrorNotice error={shell.error} /></p> : null}
        {stage ? <div className={`nx-apply-job is-${needsRestart ? "waiting" : stage}`} role="status" aria-live="polite">
          <p>{job.message}</p>
          {stage === "done" && job.afterSwitch?.verdict === "running" ? <p>Still checking voice, the bell and your chats in the background. Keep working.</p> : null}
          {notices.map(line => <p key={line}>{line}</p>)}
          {job.waitingFor?.length ? <ul className="nx-apply-waiting">{job.waitingFor.map(reason => <li key={reason}>{reason}</li>)}</ul> : null}
          {job.resume?.chats?.length ? <ul className="nx-apply-waiting" aria-label="Chats stopped for the restart">{job.resume.chats.map(chat => (
            <li key={chat.sessionId}>{chat.title}: {(chat.resumed ? "continued after the restart" : (job.resume.state === "stopped" ? "stopped for the restart, continues after it" : (<ErrorNotice error={`not continued (${chat.error || "no answer"}); send it a message`} />)))}</li>
          ))}</ul> : null}
          <Steps job={job} />
        </div> : null}
        <SettingError error={error || job.error} />
      </> : null}>
      {interfaceSwitched && !desktopReady ? <Button variant="outline" title="Reload this window to use the new version" onClick={() => { if (window.__neyviaDesktopRecovery?.prepareReload() ?? true) window.location.reload(); }}>{job.action === "rollback" ? "Load the previous version" : "Load the new version"}</Button> : null}
      {stage === "waiting" ? <Button disabled={Boolean(sending)} title="Stop waiting for the restart; what already switched stays live"
        onClick={() => void send("neyvia_update_apply_command", { cancel: true })}>Stop waiting</Button> : null}
      {stage === "waiting" && job.resumeIn != null ? <Button variant="outline" disabled={Boolean(sending)} title="Stop the working chats now, restart, and let them continue by themselves right after"
        onClick={() => void send("neyvia_update_apply_command", { resumeNow: true })}>Restart now, chats continue after</Button> : null}
      {desktopReady ? <Button variant="primary" loading={sending === "desktop"} disabled={Boolean(sending) || running} title="Only the window restarts; your chats keep running"
        onClick={() => void restartDesktop()}>Restart to finish</Button> : null}
      {retry}{apply}
      {goBack.length ? <Menu label="Go back to an earlier version" items={goBack} data-nx-tour="go-back" /> : null}
    </Setting>
    {count || state?.history?.length ? <SettingMore title={count ? "What is waiting to go in" : "Earlier updates"} value={count ? `${count} file${count === 1 ? "" : "s"}` : ""} className="nx-apply-files">
      {KINDS.map(([kind, label]) => state?.pending?.groups?.[kind]?.length ? <div key={kind}>
        <p>{kind === "checks" ? "Checks: they change nothing you see and go in with the next restart" : label === "screen" ? "Screens" : "Service"}</p>
        <ul className="nx-update-files">{state.pending.groups[kind].map(file => <li key={file}>{file}</li>)}</ul>
      </div> : null)}
      {live ? <p>Service from {when(live.code)}, screens from {when(live.web)}{live.reloaded?.length ? `, ${live.reloaded.length} part${live.reloaded.length === 1 ? "" : "s"} replaced while running` : ""}.</p> : null}
      <Recent history={state?.history} />
    </SettingMore> : null}
  </div>;
}
