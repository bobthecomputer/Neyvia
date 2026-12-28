import { DisclosureIcon } from "./NxDisclosure.jsx";
import { Fold, Menu } from "./NxPage.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, CircleAlert, Copy, FileText, Play, PlaneTakeoff, Square, X } from "lucide-react";

import "./nxAutopilot.css";
import { Icon, Spinner, StatusDot, compactTokens, local, useTick } from "./nxPrimitives.jsx";
import { autopilotDismiss, autopilotGet, autopilotList, autopilotResume, autopilotStart, autopilotStop } from "./nxAgentsApi.js";
import { SCOPES, agentTurnsOf, checkLine, isLive, newRequestId, plainProblem, procedureName, runSentence, scopeOf, scopeTools, shapeRun, workerView } from "./nxAutopilotModel.js";
import { durationText } from "./nxConductorModel.js";
import { os, useOs } from "./nxOsStore.js";
import { openOrchestra } from "./nxOrchestraStore.js";

// Autopilot mode on a chat (plan 15 T17). Paul writes a few asks; Neyvia turns
// them into a checklist, runs each item through a manual procedure or its saved
// script with executable checks, and asks a model only where the manual leaves a
// real choice (GPT-6 Luna first, GPT-6.1 Sol on disagreement or a gap). No
// check-ins unless an action would be irreversible or out of scope. The panel
// shows the checklist ticking, which items needed no model at all, which did and
// why, and every model call with its actual tokens. The run is durable on the
// PC: the bus pushes each change (autopilot.state) and a read every 1.5 s while
// it runs stays the truth, also across a service restart.

const POLL_MS = 1500;

/** This chat's runs: listed once, then kept fresh by the bus and by reading the live one. */
export function useAutopilotRuns(sessionId) {
  const pushed = useOs(state => state.autopilot);
  const [runs, setRuns] = useState({});
  const [error, setError] = useState("");
  // Per run: the PC's last word on its worker (active, with the elapsedMs it was given at) and whether Stop is waiting.
  const [worker, setWorker] = useState({});
  useEffect(() => {
    let alive = true;
    setRuns({});
    setError("");
    setWorker({});
    if (!sessionId) return undefined;
    autopilotList()
      .then(result => { if (alive) { setRuns(Object.fromEntries((result?.runs || []).filter(run => run.sessionId === sessionId).map(run => [run.runId, run]))); setError(""); } })
      .catch(failure => { if (alive) setError(failure.message); });
    return () => { alive = false; };
  }, [sessionId]);
  // The bus copy wins when it is newer (it carries elapsedMs that only grows).
  const merged = useMemo(() => {
    const next = { ...runs };
    for (const run of Object.values(pushed || {})) {
      if (run.sessionId !== sessionId) continue;
      const known = next[run.runId];
      if (!known || (run.elapsedMs || 0) > (known.elapsedMs || 0) || ((run.elapsedMs || 0) === (known.elapsedMs || 0) && run.status !== known.status)) next[run.runId] = run;
    }
    // "Not alive" holds only until the run shows it moved on (its elapsedMs grew): then it was resumed somewhere.
    return Object.values(next).sort((a, b) => (a.startedAt || 0) - (b.startedAt || 0)).map(run => {
      const known = worker[run.runId];
      if (!known) return run;
      const gone = known.active === false && (run.elapsedMs || 0) <= (known.at || 0);
      return { ...run, workerActive: gone ? false : known.active === true ? true : undefined, stopping: Boolean(known.stopping) && !gone && isLive(run) };
    });
  }, [runs, pushed, sessionId, worker]);
  const latest = merged[merged.length - 1] || null;
  const live = isLive(latest);
  const latestId = latest?.runId;
  const stopping = Boolean(latest?.stopping);
  const gone = latest?.workerActive === false;
  /** Keep a run the PC returned; `active` is its word on the worker, `stopping` marks a Stop that's waiting for it. */
  const put = useCallback((run, { active, stopping: waiting } = {}) => {
    if (!run?.runId) return;
    setRuns(current => ({ ...current, [run.runId]: run }));
    if (active === undefined && waiting === undefined) return;
    setWorker(current => {
      const before = current[run.runId] || {};
      const now = { ...before, ...(active === undefined ? {} : { active, at: run.elapsedMs || 0 }), ...(waiting === undefined ? {} : { stopping: waiting }) };
      if (active === false) now.stopping = false;
      return { ...current, [run.runId]: now };
    });
  }, []);
  // Read the live run (and a Stop until its worker has returned); a run whose worker is gone isn't read again.
  useEffect(() => {
    if (!latestId || !(stopping || (live && !gone))) return undefined;
    let alive = true;
    const timer = setInterval(async () => {
      if (document.hidden) return;
      try {
        const result = await autopilotGet(latestId);
        if (alive && result?.run) { put(result.run, { active: result.active }); setError(""); }
      } catch (failure) { if (alive) setError(failure.message); }
    }, POLL_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [live, gone, stopping, latestId, put]);
  return { runs: merged, latest, error, put };
}

/** The composer's Autopilot switch. */
export function AutopilotToggle({ on, onChange, disabled }) {
  return (
    <button type="button" className={`nx-ap-toggle${on ? " is-on" : ""}`} aria-pressed={on} disabled={disabled} onClick={() => onChange(!on)}
      title={on ? "Use Autopilot for the next message. Turning this off does not stop an existing run." : "Use a scoped manual checklist for the next message"}>
      <Icon as={PlaneTakeoff} size={14} />
      <span>Autopilot {on ? 'on' : 'off'}</span>
    </button>
  );
}

/** What Autopilot may touch, chosen per chat. */
export function AutopilotScope({ value, onChange, disabled }) {
  return (
    <span className="nx-ap-scope" role="radiogroup" aria-label="What Autopilot may do">
      {SCOPES.map(scope => (
        <button key={scope.value} type="button" disabled={disabled} role="radio" aria-checked={value === scope.value} className={value === scope.value ? "is-on" : ""} onClick={() => onChange(scope.value)}>
          {scope.label}
        </button>
      ))}
    </span>
  );
}

/** Per-chat Autopilot choice (on/off, scope), kept in this browser. */
export function useAutopilotMode(sessionId) {
  const [mode, setMode] = useState(() => local.get(`autopilot.${sessionId}`, { on: false, scope: "look" }));
  useEffect(() => { setMode(local.get(`autopilot.${sessionId}`, { on: false, scope: "look" })); }, [sessionId]);
  const update = patch => setMode(current => {
    const next = { ...current, ...patch };
    local.set(`autopilot.${sessionId}`, next.on || next.scope !== "look" ? next : null);
    return next;
  });
  return [mode, update];
}

/** Start a run for this chat. Returns the run so the panel shows it before the first bus event. */
export async function startAutopilot({ sessionId, text, scope, turnOptions }) {
  // The backend enforces the saved tool scope; chat authority cannot widen it.
  const result = await autopilotStart({ requestId: newRequestId(sessionId), text, sessionId, scopeTools: scopeTools(scope), turnOptions: { ...turnOptions, permission_mode: "read-only" } });
  if (result?.ok === false && !result.run) throw new Error(result.error || "Autopilot didn't start");
  if (!result?.run?.runId) throw new Error("Autopilot returned no run. Your request is kept; try again.");
  return result.run;
}

const counted = (count, thing) => `${count.toLocaleString()} ${thing}${count === 1 ? "" : "s"}`;

/** What a checked try still lacks, without repeating the broker's refusal shown on its own line above it. */
function stillMissing(turn) {
  const gap = String(turn.gap || "");
  const refused = (turn.scopeRefusals || []).map(row => row.reason).find(reason => reason && gap.startsWith(reason));
  return (refused ? gap.slice(refused.length) : gap).trim();
}

function Mark({ status }) {
  if (status === "completed") {
    return (
      <svg className="nx-checklist-mark is-done" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="8" cy="8" r="7" />
        <path d="M4.8 8.3 7 10.4l4.2-4.6" pathLength="1" />
      </svg>
    );
  }
  if (status === "blocked") return <Icon as={CircleAlert} size={16} className="nx-ap-mark-bad" />;
  return <span className={`nx-checklist-mark is-${status === "in_progress" ? "current" : "pending"}`} aria-hidden="true" />;
}

function CallLine({ call }) {
  return (
    <li className={`nx-ap-call${call.status === "failed" ? " is-failed" : ""}`}>
      <span className="nx-ap-call-model">{call.model || "Model not reported"}</span>
      <span className="nx-ap-call-why">{call.purpose.text}</span>
      <span className="nx-ap-call-cost">{call.total != null ? `${call.total.toLocaleString()} tokens` : "tokens not reported"}{call.elapsedMs ? ` · ${durationText(call.elapsedMs)}` : ""}{call.status === "failed" ? " · failed" : ""}</span>
    </li>
  );
}

function Item({ item, open, onToggle }) {
  const { how } = item;
  const tries = how.kind === "agent" && how.tries ? `${how.tries} ${how.tries === 1 ? "try" : "tries"}` : "";
  const cost = [tries, how.tokens == null ? "tokens not fully reported" : `${compactTokens(how.tokens) || 0} tokens`, how.usage.incomplete ? "usage incomplete" : ""].filter(Boolean).join(", ");
  const copy = () => { void navigator.clipboard?.writeText(JSON.stringify({ selection: item.selection, receipt: item.receipt, verification: item.verification, frontier: item.frontier }, null, 2)); };
  return (
    <li className={`nx-ap-item is-${item.status}`}>
      <button type="button" className="nx-ap-item-line" aria-expanded={open} onClick={onToggle}>
        <Mark status={item.status} />
        <span className="nx-ap-item-ask">{item.ask}</span>
        {item.status !== "completed" && item.status !== "blocked" ? null : (
          <span className={`nx-ap-route is-${how.kind}`} title={`${how.why} ${cost}`}>{how.label}</span>
        )}
        <DisclosureIcon open={open} />
      </button>
      {open ? (
        <div className="nx-ap-item-more">
          <p className="nx-ap-why">{item.status === "pending" ? "Not started yet." : how.why}</p>
          <dl>
            {procedureName(item.selection) ? <div><dt>Step</dt><dd className="is-mono">{procedureName(item.selection)}{item.scriptId ? " (saved script)" : ""}</dd></div> : null}
            <div><dt>Done when</dt><dd>{item.doneWhen}</dd></div>
            {item.status === "completed" || item.status === "blocked" ? <div><dt>Used</dt><dd>{cost}</dd></div> : null}
            {item.verification || item.selection?.verify ? (
              <div><dt>Final check</dt><dd className="is-mono">{checkLine(item.verification || item.selection.verify)}{item.verification ? (item.verification.passed ? " · passed" : " · failed") : ""}</dd></div>
            ) : null}
            {how.checks ? <div><dt>Checks</dt><dd>{how.passed} of {how.checks} passed, no model needed for them</dd></div> : null}
          </dl>
          {(item.agentTurns || []).length || (item.earlierTurns || []).length ? (
            <ol className="nx-ap-turns">
              {agentTurnsOf(item).map((turn, index) => (
                <li key={turn.runId || index} className={turn.done && turn.by === "observation" && item.verification?.basis === "outcome-observation" ? "is-done" : turn.checked ? "is-gap" : "is-live"}>
                  <span className="nx-ap-turn-head">Try {index + 1} · {turn.checked ? (turn.done && turn.by === "observation" && item.verification?.basis === "outcome-observation" ? "outcome observed" : (turn.done || turn.reportedDone || /(?:^|\n)\s*\**Done:/i.test(turn.report || "") ? "Reported done — not verified" : "Outcome not verified")) : "outcome not checked"}</span>
                  {(turn.scopeRefusals || []).map((refusal, at) => <span key={refusal.requestId || at} className="nx-ap-turn-gap">{refusal.reason}</span>)}
                  {turn.checked && !turn.done && stillMissing(turn) ? <span className="nx-ap-turn-gap">Still missing: {stillMissing(turn)}</span> : null}
                  {turn.report ? <span className="nx-ap-turn-report">Worker report (asserted): {turn.report.trim().split(/\n/).filter(Boolean).slice(-1)[0]}</span> : null}
                </li>
              ))}
            </ol>
          ) : null}
          {item.modelCalls.length ? <ul className="nx-ap-calls">{item.modelCalls.map(call => <CallLine key={call.index} call={call} />)}</ul> : null}
          {(item.frontier || []).map((patch, index) => (
            <p key={index} className="nx-ap-frontier">Proposed manual fix, kept aside for review: {patch.reason}{patch.patchId || patch.id ? <span className="is-mono"> ({patch.patchId || patch.id})</span> : null}</p>
          ))}
          {item.receipt ? <button type="button" className="nx-ap-copy" onClick={copy}><Icon as={Copy} size={12} />Copy the record</button> : null}
        </div>
      ) : null}
    </li>
  );
}

/**
 * This chat's latest Autopilot run, above the composer, as ONE item (15 Oct: one run used to show as a checklist, a
 * Mission card and this line, and a held run couldn't be removed). The line says in plain words what Autopilot is
 * doing for you or why it isn't; Details opens the steps. A working run has Stop; any other run has Remove, which
 * takes it out of the chat for good on the PC (a held run is turned off first; receipts stay in What's running).
 */
export function AutopilotPanel({ sessionId, runs, latest, readError, onChanged }) {
  const run = useMemo(() => workerView(shapeRun(latest)), [latest]);
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [removedKey, setRemovedKey] = useState("");
  useTick(Boolean(run?.live), 1000);
  useEffect(() => { setExpanded(null); setError(""); setOpen(false); }, [sessionId, run?.runId]);
  // Removed on the PC (run.dismissed) for every window and device; this browser's key covers an older PC service.
  const removeKey = `autopilot.dismissed.${sessionId}.${run?.runId || ""}`;
  const removed = Boolean(run?.dismissed) || removedKey === removeKey || Boolean(local.get(removeKey, false));
  if (!run || removed) return null;
  const control = async action => {
    setBusy(action); setError("");
    try {
      // Stop answers within about 1.5 s; until the PC says the worker has returned, the item reads Stopping….
      if (action === "stop") onChanged(latest, { stopping: true });
      const result = action === "stop" ? await autopilotStop(run.runId) : action === "resume" ? await autopilotResume(run.runId) : await autopilotDismiss(run.runId);
      if (result?.run) onChanged(result.run, { active: result.active, ...(action === "resume" ? { stopping: false } : {}) });
      if (result?.ok === false && result.error) setError(result.error);
    } catch (failure) {
      // An older PC service has no Remove: hide it in this browser anyway. A refusal ("still working") is shown instead.
      if (action === "dismiss" && /unknown autopilot operation/i.test(failure.message)) { local.set(removeKey, true); setRemovedKey(removeKey); return; }
      setError(failure.message);
    } finally { setBusy(""); }
  };
  const elapsedMs = run.live && run.startedAt ? Math.max(run.elapsedMs || 0, Date.now() - run.startedAt * 1000) : run.elapsedMs;
  const usedModel = run.items.filter(item => item.status === "completed" && (item.how.kind === "model" || item.how.kind === "frontier")).length;
  const sentence = runSentence(run);
  return (
    <section className={`nx-ap${open ? " is-open" : ""}${run.live ? " is-live" : ""} is-${run.state.tone}`} aria-label="Autopilot" data-autopilot={run.status}>
      <div className="nx-ap-head">
        <button type="button" className="nx-ap-head-main" aria-expanded={open} onClick={() => setOpen(!open)}
          title={open ? "Hide the steps" : "Show the steps, what each one used and why"}>
          <Icon as={PlaneTakeoff} size={15} className="nx-ap-icon" />
          <strong>Autopilot</strong>
          <span className={`nx-ap-status is-${run.state.tone}`}>{run.live ? <Spinner size={10} /> : <StatusDot tone={run.state.tone} />}{run.state.label}</span>
          {run.total ? <span className="nx-ap-count">{run.done} of {run.total}</span> : null}
          <span className="nx-ap-now" aria-live="polite" title={sentence}>{sentence}</span>
          <DisclosureIcon open={open} />
        </button>
        {run.stopping && run.live ? (
          <button type="button" className="nx-ap-act" disabled title="Stop was sent; waiting for the PC to end the action under way."><Spinner size={10} />Stopping…</button>
        ) : run.live ? (
          <button type="button" className="nx-ap-act" title="Stop this run. The action under way is ended; finished steps are kept." disabled={Boolean(busy)} onClick={() => void control("stop")}><Icon as={Square} size={11} />Stop</button>
        ) : run.notRunning ? (
          <button type="button" className="nx-ap-act" title="Nothing on the PC is working on this run. Turn it back on to go on from where it was; finished steps are kept."
            disabled={Boolean(busy)} onClick={() => void control("resume")}>{busy === "resume" ? <Spinner size={10} /> : <Icon as={Play} size={11} />}Turn back on</button>
        ) : (
          <button type="button" className="nx-ap-act" aria-label="Remove Autopilot from this chat" disabled={Boolean(busy)}
            title={run.status === "completed" ? "Remove this run from the chat. Its record stays in Activity." : "Turn this run off and remove it from the chat, with its checklist. Nothing is undone; its record stays in What's running."}
            onClick={() => void control("dismiss")}>{busy === "dismiss" ? <Spinner size={10} /> : <Icon as={X} size={12} />}Remove</button>
        )}
      </div>
      {open ? (
        <div className="nx-ap-body nx-scroll">
          {run.stopRequested && run.status !== "completed" && run.live ? <p className="nx-ap-note is-needs">Stop requested before the next action. An action already under way may still finish.</p> : null}
          {run.items.length ? (
            <ol className="nx-ap-items">
              {run.items.map(item => <Item key={item.index} item={item} open={expanded === item.index} onToggle={() => setExpanded(expanded === item.index ? null : item.index)} />)}
            </ol>
          ) : <p className="nx-ap-wait">{run.live ? "Preparing the checklist and choosing a safe step for each item…" : "No checklist was saved."}</p>}
          {run.waiting ? <p className="nx-ap-note is-needs"><Icon as={CircleAlert} size={13} />Needs you: {run.waiting.reason}{run.waiting.asks?.length ? ` (${run.waiting.asks.join("; ")})` : ""}</p> : null}
          {run.error && run.status !== "completed" && plainProblem(run.error) !== run.error ? <p className="nx-ap-note"><Icon as={CircleAlert} size={13} />Recorded reason: {(<ErrorNotice error={run.error} />)}</p> : null}
          {(run.dropped || []).length ? <p className="nx-ap-note">Left out: {run.dropped.map(row => `${row.ask} (${row.reason})`).join("; ")}</p> : null}
          {(run.needsPerson || []).length && !run.waiting ? <p className="nx-ap-note is-needs">Needs you: {run.needsPerson.join("; ")}</p> : null}
          <Fold label="What it used">
            <p className="nx-ap-sum">
            {[
              run.total && run.byAgent ? `${run.byAgent} of ${run.done || 0} done by this chat's agent` : null,
              run.done && (run.noModel || !run.byAgent) ? `${run.noModel} of ${run.done || 0} done with no model${run.scripts ? ` (${run.scripts} as saved scripts)` : ""}` : null,
              usedModel ? `${usedModel} needed a model` : null,
              run.usage.orchestration.calls ? `${counted(run.usage.orchestration.calls, "model call")} to plan it` : null,
              run.usage.execution.calls ? `${counted(run.usage.execution.calls, "model call")} to do the work` : null,
              run.usage.knownTokens ? `${run.usage.knownTokens.toLocaleString()} tokens` : null,
              run.usage.incomplete ? "not everything it used was reported" : null,
              elapsedMs ? durationText(elapsedMs) : null,
            ].filter(Boolean).join(" · ") || "Nothing yet."}
          </p>
            {run.runLevel.length ? <ul className="nx-ap-calls" aria-label="Calls to plan the work">{run.runLevel.map(call => <CallLine key={call.index} call={call} />)}</ul> : null}
            <p className="nx-ap-foot">
              {scopeOf(run.scopeTools) === "edit" ? "It may edit files in this folder, and checks each file after it saves it." : "It only reads files. Nothing in your folder changes."}
              {run.sessionId ? (scopeOf(run.scopeTools) === "edit" ? " Steps it can't check are left for you." : " Steps it has no manual for go to this chat's agent, which can look but not edit.") : ""}
              {runs.length > 1 ? ` ${runs.length - 1} earlier ${runs.length === 2 ? "run" : "runs"} in this chat.` : ""}
            </p>
          </Fold>
          <div className="nx-ap-actions">
            {run.status === "stopped" || (run.status === "blocked" && run.sessionId) ? (
              <button type="button" className="nx-ap-act" disabled={Boolean(busy)} title={run.status === "blocked" ? (scopeOf(run.scopeTools) === "edit" ? "Retry within the saved tool scope. Handing steps to the chat's agent stays refused for Look and edit." : "Retry within the saved tool scope. Steps handed to the chat's agent stay look-only.") : undefined}
                onClick={() => void control("resume")}><Icon as={Play} size={11} />{run.status === "blocked" ? "Try again" : "Turn back on"}</button>
            ) : null}
            <Menu text="More" label="More about this run" items={[
              { id: "plan", label: "Edit it as a plan", icon: FileText, onSelect: () => openOrchestra(`autopilot:${run.runId}`) },
              { id: "activity", label: "Show it in Activity", icon: Activity, onSelect: () => os.showPane("agents", "") },
            ]} />
          </div>
        </div>
      ) : null}
      {error || readError ? <p className="nx-ap-note is-bad nx-ap-error" role="alert">{(error ? (<ErrorNotice error={error} />) : (<ErrorNotice error={`Status unavailable: ${readError}`} />))}</p> : null}
    </section>
  );
}
