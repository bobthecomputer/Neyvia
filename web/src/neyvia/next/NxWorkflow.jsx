import { DisclosureIcon } from "./NxDisclosure.jsx";
import { Menu } from "./NxPage.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { BookOpen, CalendarClock, CircleAlert, Copy, Moon, Play, Repeat, RotateCcw, Save, Sparkles, Square, Trash2, X } from "lucide-react";

import "./nxWorkflow.css";
import { Icon, Spinner, StatusDot, compactTokens, local, useTick } from "./nxPrimitives.jsx";
import { cancelScheduled, workflowDelete, workflowDraft, workflowEvolve, workflowGet, workflowList, workflowNightshift, workflowResume, workflowRun, workflowRunGet, workflowRuns, workflowSave, workflowSchedule, workflowStop } from "./nxAgentsApi.js";
import { KIND_LABEL, accessRefusal, authorityLine, checkLine, durationText, libraryLine, missingInputs, newRequestId, parseInput, shapeRun, stepWhat, waitSecondsLeft, whenText } from "./nxWorkflowModel.js";
import { useOs } from "./nxOsStore.js";
import { routineDrafts } from "./nxRoutineDrafts.js";

// Workflows (plan 33 T8), in the normal chat above the composer: Paul describes a multi-step job in plain words
// with the Workflow switch on; Neyvia drafts it (steps = tools, manual procedures, agent turns, a check per step)
// and the draft shows here as a clear step list. Run turns it into a durable run on the PC with live per-step
// status; a model at capacity waits with a countdown; a failed step stops the run where Resume continues it.
// Save keeps it in the library, Schedule runs it later, Night Shift hands it to the board as a dormant task,
// Improve lets it shrink itself from its run history (LAYA keeps or holds). The bus pushes every change
// (workflow.state) and a read every 1.5 s while it runs stays the truth, also across a service restart.

const POLL_MS = 1500;

const drafts = routineDrafts(local);

/** Opens the chat's settings beside the message box this panel sits above: where "What it may do" is chosen. */
const openChatSettings = event => {
  for (let node = event.currentTarget.parentElement; node; node = node.parentElement) {
    const door = node.querySelector("[data-nx-tour='chat-settings']");
    if (door) { door.focus(); if (!door.parentElement.open) door.click(); return; }
  }
};

/** What went wrong with a run. A refusal for this chat's access says what to change and opens the place to change it. */
function RunError({ error }) {
  const refused = accessRefusal(error);
  return refused ? <ErrorNotice kind="permission" title={refused.title} error={{ message: refused.sentence, detail: error }} onAction={openChatSettings} actionLabel="Choose what it may do" /> : <ErrorNotice error={error} />;
}

/** This chat's runs: listed once, kept fresh by the bus and by reading the live one. `draft`: {workflow, needsPerson,
 *  problems, source, text} from the last drafting, `making`: the words one is being made from right now. */
export function useWorkflowRuns(sessionId) {
  const pushed = useOs(state => state.workflows);
  const [runs, setRuns] = useState({});
  const [error, setError] = useState("");
  const { draft, making, failure } = useSyncExternalStore(drafts.subscribe, () => drafts.get(sessionId));
  useEffect(() => {
    let alive = true;
    setRuns({}); setError("");
    if (!sessionId) return undefined;
    workflowRuns({ sessionId, limit: 20 })
      .then(result => { if (alive) { setRuns(Object.fromEntries((result?.runs || []).map(run => [run.runId, run]))); setError(""); } })
      .catch(failure => { if (alive) setError(failure.message); });
    return () => { alive = false; };
  }, [sessionId]);
  const merged = useMemo(() => {
    const next = { ...runs };
    for (const run of Object.values(pushed || {})) {
      if (run.sessionId !== sessionId) continue;
      const known = next[run.runId];
      if (!known || (run.updatedAt || "") >= (known.updatedAt || "")) next[run.runId] = run;
    }
    return Object.values(next).sort((a, b) => (a.startedAt || "").localeCompare(b.startedAt || ""));
  }, [runs, pushed, sessionId]);
  const latest = merged[merged.length - 1] || null;
  const live = latest && ["queued", "running", "waiting_capacity"].includes(latest.status);
  const latestId = latest?.runId;
  useEffect(() => {
    if (!live || !latestId) return undefined;
    let alive = true;
    const timer = setInterval(async () => {
      if (document.hidden) return;
      try {
        const result = await workflowRunGet(latestId);
        if (alive && result?.run) { setRuns(current => ({ ...current, [latestId]: result.run })); setError(""); }
      } catch (failure) { if (alive) setError(failure.message); }
    }, POLL_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [live, latestId]);
  const put = useCallback(run => { if (run?.runId) setRuns(current => ({ ...current, [run.runId]: run })); }, []);
  const setDraft = useCallback(next => drafts.setDraft(sessionId, next), [sessionId]);
  const heard = useCallback(() => drafts.heard(sessionId), [sessionId]);
  return { runs: merged, latest, error, put, draft, setDraft, making, failure, heard };
}

/** The composer's routine switch (user-facing name "Routine" since 15 Oct; code keeps "workflow"). */
export function WorkflowToggle({ on, onChange, disabled }) {
  return (
    <button type="button" className={`nx-wf-toggle${on ? " is-on" : ""}`} aria-label="Make a routine" aria-pressed={on} disabled={disabled} onClick={() => onChange(!on)}
      title={on ? "On: your next message isn't sent to the chat. Neyvia turns it into a routine, a saved list of steps it runs and checks one by one, that you can run now, run again, schedule or hand to Night Shift. Turning this off doesn't stop a routine that is running." : "Make a routine from your next message: a saved list of steps Neyvia runs and checks one by one, so the same job can run again, on a schedule or overnight."}>
      <Icon as={Repeat} size={14} />
      <span>{on ? "Making a routine" : "Make a routine"}</span>
    </button>
  );
}

/** Per-chat Workflow switch, kept in this browser. */
export function useWorkflowMode(sessionId) {
  const [mode, setMode] = useState(() => local.get(`workflow.${sessionId}`, { on: false }));
  useEffect(() => { setMode(local.get(`workflow.${sessionId}`, { on: false })); }, [sessionId]);
  const update = patch => setMode(current => {
    const next = { ...current, ...patch };
    local.set(`workflow.${sessionId}`, next.on ? next : null);
    return next;
  });
  return [mode, update];
}

/** Draft a workflow from the composer's message. Once this resolves the draft is kept with its chat, whatever is on screen. */
export const draftWorkflow = ({ sessionId, text }) => drafts.make(sessionId, text, async () => {
  const result = await workflowDraft({ text, sessionId });
  if (!result?.workflow) throw new Error(result?.error || "No routine came back. Your words are kept; try again.");
  return { workflow: result.workflow, needsPerson: result.needsPerson || [], problems: result.problems || [], source: result.source || "model", ok: result.ok !== false, text };
});

function Mark({ mark }) {
  if (mark === "done") {
    return (
      <svg className="nx-checklist-mark is-done" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="8" cy="8" r="7" />
        <path d="M4.8 8.3 7 10.4l4.2-4.6" pathLength="1" />
      </svg>
    );
  }
  if (mark === "bad") return <Icon as={CircleAlert} size={16} className="nx-wf-mark-bad" />;
  if (mark === "skipped") return <span className="nx-checklist-mark is-pending nx-wf-mark-skipped" aria-hidden="true" />;
  return <span className={`nx-checklist-mark is-${mark === "current" ? "current" : "pending"}`} aria-hidden="true" />;
}

function Countdown({ waiting }) {
  useTick(Boolean(waiting), 1000);
  const left = waitSecondsLeft(waiting);
  if (!waiting) return null;
  return <span className="nx-wf-wait" role="status">Waiting for capacity · retrying in {left ?? "a few"} s{waiting.attempt ? ` (attempt ${waiting.attempt})` : ""}</span>;
}

function Step({ step, open, onToggle }) {
  const copy = () => { void navigator.clipboard?.writeText(JSON.stringify({ step: step.id, check: step.check, result: step.result, receiptPath: step.receiptPath }, null, 2)); };
  const cost = [step.elapsedMs ? durationText(step.elapsedMs) : null, step.tokens ? `${compactTokens(step.tokens)} tokens` : null].filter(Boolean).join(" · ");
  return (
    <li className={`nx-wf-step is-${step.status}`}>
      <button type="button" className="nx-wf-step-line" aria-expanded={open} onClick={onToggle}>
        <Mark mark={step.state.mark} />
        <span className="nx-wf-step-title">{step.index + 1}. {step.title}</span>
        <span className="nx-wf-step-what is-mono" title={KIND_LABEL[step.kind] || step.kind}>{step.what}</span>
        {step.waiting ? <Countdown waiting={step.waiting} /> : null}
        {step.status === "retrying" ? <span className="nx-wf-chip is-gold">retry {step.failures}</span> : null}
        {step.status === "completed" && step.check ? <span className={`nx-wf-chip ${step.check.passed ? "is-green" : "is-red"}`}>check {step.check.passed ? "passed" : "failed"}{cost ? ` · ${cost}` : ""}</span> : null}
        {step.effect ? <span className={`nx-wf-chip ${step.effect.passed ? "is-green" : "is-red"}`} title={`${step.effect.text}. Neyvia read the real state again after this step.`}>effect {step.effect.passed ? "seen" : "not seen"}</span> : null}
        {step.status === "failed" ? <span className="nx-wf-chip is-red">failed{step.failures > 1 ? ` after ${step.failures} tries` : ""}</span> : null}
        {step.status === "skipped" ? <span className="nx-wf-chip">skipped, it was optional</span> : null}
        <DisclosureIcon open={open} />
      </button>
      {open ? (
        <div className="nx-wf-step-more">
          {step.why ? <p className="nx-wf-why">{step.why}</p> : null}
          <dl>
            <div><dt>Runs</dt><dd className="is-mono">{KIND_LABEL[step.kind] || step.kind} · {step.what}</dd></div>
            <div><dt>Check</dt><dd className="is-mono">{step.checkText}{step.check ? (step.check.passed ? " · passed" : ` · failed (saw ${JSON.stringify(step.check.observed)})`) : ""}</dd></div>
            {step.effect ? <div><dt>Effect</dt><dd className={step.effect.passed ? "" : "nx-wf-bad"}>{step.effect.text}</dd></div> : null}
            {step.capacityWaits ? <div><dt>Waits</dt><dd>{step.capacityWaits} capacity {step.capacityWaits === 1 ? "wait" : "waits"}; the step went again each time</dd></div> : null}
            {step.failures ? <div><dt>Attempts</dt><dd>{step.failures} failed {step.failures === 1 ? "attempt" : "attempts"}{step.attempts.filter(row => row.kind === "failure").slice(-1).map(row => `: ${row.reason}`)}</dd></div> : null}
            {step.error && step.status !== "completed" ? <div><dt>Problem</dt><dd className="nx-wf-bad">{(<ErrorNotice error={step.error} />)}</dd></div> : null}
            {step.receiptPath ? <div><dt>Receipt</dt><dd className="is-mono">{step.receiptPath}</dd></div> : null}
          </dl>
          {step.result !== null && step.result !== undefined ? <button type="button" className="nx-wf-copy" onClick={copy}><Icon as={Copy} size={12} />Copy result</button> : null}
        </div>
      ) : null}
    </li>
  );
}

/** A drafted workflow before it runs: its inputs (editable), its steps and what no tool here can do. */
function DraftCard({ draft, busy, onRun, onSave, onDiscard }) {
  const workflow = draft.workflow;
  const [values, setValues] = useState(() => Object.fromEntries(Object.entries(workflow.inputs || {}).map(([name, field]) => [name, field.default === undefined ? "" : typeof field.default === "string" ? field.default : JSON.stringify(field.default)])));
  useEffect(() => { setValues(Object.fromEntries(Object.entries(workflow.inputs || {}).map(([name, field]) => [name, field.default === undefined ? "" : typeof field.default === "string" ? field.default : JSON.stringify(field.default)]))); }, [workflow.id]); // typed values survive a save (same draft, new version)
  const inputs = Object.entries(workflow.inputs || {});
  const parsed = () => Object.fromEntries(inputs.map(([name, field]) => [name, parseInput(field, values[name] ?? "")]).filter(([, value]) => value !== undefined && value !== ""));
  const missing = missingInputs(workflow, parsed());
  return (
    <section className="nx-wf-draft" aria-label="Routine draft">
      <header className="nx-wf-draft-head">
        <Icon as={Sparkles} size={14} className="nx-wf-icon" />
        <strong>{workflow.title}</strong>
        <span className="nx-wf-chip">{draft.source === "starter" ? "from the library" : "drafted"} · {workflow.steps.length} {workflow.steps.length === 1 ? "step" : "steps"}</span>
      </header>
      {workflow.description ? <p className="nx-wf-desc">{workflow.description}</p> : null}
      {inputs.length ? (
        <div className="nx-wf-inputs">
          {inputs.map(([name, field]) => (
            <label key={name} className="nx-wf-input">
              <span>{name}{field.default === undefined && field.required !== false ? " *" : ""}<small>{field.description || field.type}</small></span>
              <input value={values[name] ?? ""} placeholder={field.type} onChange={event => setValues(current => ({ ...current, [name]: event.target.value }))} />
            </label>
          ))}
        </div>
      ) : null}
      <RoutineSteps steps={workflow.steps} />
      {(draft.needsPerson || []).length ? <p className="nx-wf-note is-needs"><Icon as={CircleAlert} size={13} />No tool here can do: {draft.needsPerson.join("; ")}</p> : null}
      {(draft.problems || []).length ? <p className="nx-wf-note is-bad" role="alert"><Icon as={CircleAlert} size={13} />The draft has problems: {draft.problems.join("; ")}</p> : null}
      <div className="nx-wf-actions">
        <button type="button" className="nx-wf-act is-primary" disabled={Boolean(busy) || !draft.ok || missing.length > 0} title={missing.length ? `Fill ${missing.map(m => m.name).join(", ")} first` : "Run this routine now"} onClick={() => onRun(parsed())}><Icon as={Play} size={11} />Run</button>
        <button type="button" className="nx-wf-act" disabled={Boolean(busy) || !draft.ok} onClick={onSave}><Icon as={Save} size={11} />Save to library</button>
        <button type="button" className="nx-wf-act" disabled={Boolean(busy)} onClick={onDiscard}><Icon as={X} size={11} />Discard</button>
        {busy ? <span className="nx-wf-busy"><Spinner size={10} /> {busy}</span> : null}
      </div>
    </section>
  );
}

function RoutineSteps({ steps }) {
  return <ol className="nx-wf-plan">
    {steps.map((step, index) => (
      <li key={step.id}>
        <span className="nx-wf-plan-n">{index + 1}</span>
        <span className="nx-wf-plan-title">{step.title}</span>
        <span className="nx-wf-plan-what is-mono">{stepWhat(step)}</span>
        {step.check ? <span className="nx-wf-plan-check">Check {checkLine(step.check)}</span> : null}
      </li>
    ))}
  </ol>;
}

// Settings has no chat in which to run a routine. Show the same steps without
// creating a draft in whichever chat happens to be behind the settings page.
function RoutinePreview({ id }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setError("");
    workflowGet(id).then(({ workflow }) => {
      if (!Array.isArray(workflow?.steps)) throw new Error("The steps couldn’t be read.");
      if (active) setDetail(workflow);
    }).catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [id, attempt]);
  if (error) return <ErrorNotice error={error} actionLabel="Try again" onAction={() => setAttempt(n => n + 1)} />;
  if (!detail) return <p className="nx-wf-note" role="status">Reading steps…</p>;
  return <>
    {detail.description ? <p className="nx-wf-desc">{detail.description}</p> : null}
    <RoutineSteps steps={detail.steps} />
  </>;
}

/**
 * Saved routines: the starters and the person's own, each with its upcoming scheduled runs (Cancel) and Delete.
 * Picking one opens it as a draft to run. Delete asks once; it takes every version out of the library and cancels
 * its scheduled runs, while past runs keep their records.
 */
export function RoutineLibrary({ onPick, onClose }) {
  const [rows, setRows] = useState(null);
  const [preview, setPreview] = useState("");
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const load = useCallback(() => {
    setError("");
    return workflowList().then(result => setRows(result?.workflows || [])).catch(failure => setError(failure.message));
  }, []);
  useEffect(() => { void load(); }, [load]);
  const act = async (key, work, done) => {
    setBusy(key); setError(""); setNote("");
    try { await work(); setNote(done); setConfirm(""); await load(); } catch (failure) { setError(failure.message); } finally { setBusy(""); }
  };
  return (
    <div className="nx-wf-library" role={onPick ? "dialog" : "region"} aria-label="Saved routines">
      {onClose ? <header><Icon as={BookOpen} size={13} /><strong>Saved routines</strong><button type="button" className="nx-wf-act" onClick={onClose}><Icon as={X} size={11} />Close</button></header> : null}
      <p className="nx-wf-library-intro">{onPick ? "Pick a routine to review its steps before running it here."
        : "To use a routine, open a chat and choose Add, Make a routine, then Saved routines."}</p>
      {error ? <ErrorNotice error={error} onAction={rows === null ? load : undefined} actionLabel={rows === null ? "Try again" : undefined} /> : null}
      {note ? <p className="nx-wf-note" role="status">{note}</p> : null}
      {rows === null ? (error ? null : <p className="nx-wf-note"><Spinner size={10} /> Reading your routines…</p>) : rows.length === 0 ? <p className="nx-wf-note">Nothing saved yet. Turn on Make a routine and describe a job.</p> : (
        <ul>
          {rows.map(row => (
            <li key={row.id} className="nx-wf-library-item">
              <div className="nx-wf-library-line">
                <button type="button" className="nx-wf-library-row" aria-expanded={onPick ? undefined : preview === row.id}
                  onClick={() => onPick ? onPick(row) : setPreview(preview === row.id ? "" : row.id)} title={row.description || undefined}>
                  <span className="nx-wf-library-title">{row.title}</span>
                  <span className="nx-wf-library-meta">{libraryLine(row)}</span>
                  {onPick ? null : <DisclosureIcon open={preview === row.id} />}
                </button>
                {confirm === row.id ? null : (
                  <button type="button" className="nx-wf-act nx-wf-library-delete" aria-label={`Delete ${row.title}`} disabled={Boolean(busy)}
                    title="Delete this routine from your saved routines. Its scheduled runs are cancelled; past runs keep their records."
                    onClick={() => setConfirm(row.id)}><Icon as={Trash2} size={11} /></button>
                )}
              </div>
              {preview === row.id ? <RoutinePreview key={row.id} id={row.id} /> : null}
              {confirm === row.id ? <Confirm question={`Delete ${row.title}?`} yes="Delete it" icon={Trash2} busy={Boolean(busy)} onKeep={() => setConfirm("")}
                onYes={() => void act(row.id, () => workflowDelete(row.id), `Deleted ${row.title}. Its past runs keep their records.`)}>
                {row.scheduled?.length ? `Its ${row.scheduled.length} scheduled ${row.scheduled.length === 1 ? "run is" : "runs are"} cancelled too. Past runs keep their records.` : "Past runs keep their records."}</Confirm> : null}
              {(row.scheduled || []).map(entry => (
                <div key={entry.id} className="nx-wf-library-scheduled">
                  <Icon as={CalendarClock} size={11} />
                  <span>Runs by itself {whenText(entry) || "later"}</span>
                  <button type="button" className="nx-wf-act" disabled={Boolean(busy)} title="Cancel this scheduled run. Nothing else changes."
                    onClick={() => void act(entry.id, () => cancelScheduled(entry.id), `Cancelled the scheduled run of ${row.title}.`)}>
                    {busy === entry.id ? <Spinner size={10} /> : null}Cancel</button>
                </div>
              ))}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const SCHEDULES = [
  { label: "In 10 minutes", seconds: 600 }, { label: "In 1 hour", seconds: 3600 }, { label: "Tonight at 02:00", at: () => { const d = new Date(); d.setHours(26, 0, 0, 0); return d.toISOString(); } },
  { label: "Tomorrow 09:00", at: () => { const d = new Date(); d.setDate(d.getDate() + 1); d.setHours(9, 0, 0, 0); return d.toISOString(); } },
];

/** The latest workflow run of this chat (and the draft before it), above the composer. */
/** access: the access chosen for this chat in the composer (accessOf), sent on the owner's run, resume and schedule. */
export function WorkflowPanel({ sessionId, runs, latest, draft, readError, onChanged, onDraftChange, idle = false, access = "" }) {
  const run = useMemo(() => shapeRun(latest), [latest]);
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [library, setLibrary] = useState(false);
  const seen = useRef(null);
  useTick(Boolean(run?.live), 1000);
  useEffect(() => { setExpanded(null); setError(""); setNotice(""); }, [sessionId, run?.runId]);
  const visibilityKey = `workflow.hidden.${sessionId}.${run?.runId || ""}`;
  const dismissKey = `workflow.dismissed.${sessionId}.${run?.runId || ""}`;
  const [hiddenKey, setHiddenKey] = useState("");
  const [dismissedKey, setDismissedKey] = useState("");
  const [revealedKey, setRevealedKey] = useState("");
  // A run that finished while this chat was open stays open with its results; a finished run found on coming back is folded to one line.
  const watchedLive = useRef(new Set());
  if (run?.live) watchedLive.current.add(run.runId);
  const hidden = Boolean(run) && (hiddenKey === visibilityKey || Boolean(local.get(visibilityKey, false)) || (!run.live && !watchedLive.current.has(run.runId) && revealedKey !== visibilityKey && !draft));
  const dismissed = Boolean(run) && (dismissedKey === dismissKey || Boolean(local.get(dismissKey, false)));
  useEffect(() => { if (run?.runId && seen.current && seen.current !== run.runId) setOpen(true); seen.current = run?.runId || null; }, [run?.runId]);
  useEffect(() => { if (draft) setOpen(true); }, [draft]);
  const act = async (label, fn) => {
    setBusy(label); setError(""); setNotice("");
    try { return await fn(); } catch (failure) { setError(failure.message || String(failure)); return null; } finally { setBusy(""); }
  };
  const startRun = (workflow, inputs, id) => act("Starting…", async () => {
    const result = await workflowRun({ ...(id ? { id } : { workflow }), inputs, sessionId, requestId: newRequestId("wf"), access });
    if (result?.run) { onChanged(result.run); onDraftChange?.(null); setOpen(true); setRevealedKey(""); setHiddenKey(""); local.set(`workflow.hidden.${sessionId}.${result.run.runId}`, null); }
    if (result?.ok === false && result.error) setError(result.error);
    return result;
  });
  const saveDraft = () => act("Saving…", async () => {
    const result = await workflowSave(draft.workflow);
    if (result?.workflow) { setNotice(`"${result.workflow.title}" is in Saved routines now.`); onDraftChange?.({ ...draft, workflow: result.workflow, saved: true }); }
  });
  const control = action => act(action === "stop" ? "Stopping…" : "Resuming…", async () => {
    const result = action === "stop" ? await workflowStop(run.runId) : await workflowResume(run.runId, access);
    if (result?.run) onChanged(result.run);
    if (result?.ok === false && result.error) setError(result.error);
  });
  const saveRun = () => act("Saving…", async () => {
    const result = await workflowSave(run.workflow);
    if (result?.workflow) setNotice(`"${result.workflow.title}" is in Saved routines now.`);
  });
  const schedule = choice => act("Scheduling…", async () => {
    const saved = await workflowSave(run.workflow);
    const result = await workflowSchedule({ id: saved.workflow.id, ...(choice.seconds ? { afterSeconds: choice.seconds } : { when: choice.at() }), inputs: run.inputs, requestId: newRequestId("wfs"), sessionId, access });
    setNotice(`Scheduled "${saved.workflow.title}" ${choice.label.toLowerCase()} (${new Date(result.when).toLocaleString("en-GB")}). It will show here when it runs.`);
  });
  const nightshift = mode => act("Handing over…", async () => {
    const saved = await workflowSave(run.workflow);
    const result = await workflowNightshift({ id: saved.workflow.id, inputs: run.inputs, sessionId, mode });
    setNotice(`"${saved.workflow.title}" is on the list${mode === "night" ? " for tonight" : ""}. Start it in Work on its own.`);
  });
  const improve = () => act("Improving from history…", async () => {
    const saved = await workflowSave(run.workflow);
    const result = await workflowEvolve({ id: saved.workflow.id, apply: true, sessionId });
    const d = result?.decision || {};
    const m = result?.measured;
    const numbers = m ? ` (${m.stepsBefore}→${m.stepsAfter} steps, ${m.tokensBefore}→${m.tokensAfter} tokens, ${durationText(m.elapsedBefore)}→${durationText(m.elapsedAfter)})` : "";
    setNotice(d.outcome === "keep" ? `Kept as v${result.workflow?.version}${numbers}: ${d.reason}` : d.outcome === "nothing" ? d.reason : `Held${numbers}: ${d.reason}`);
  });
  const pick = row => { setLibrary(false); onDraftChange?.({ workflow: null, pending: row.id }); void act("Reading…", async () => { const got = await workflowGet(row.id); onDraftChange?.({ workflow: got.workflow, needsPerson: got.workflow.needsPerson || [], problems: [], source: "starter", ok: true }); }); };

  const toggle = () => setOpen(!open);
  const hide = () => { local.set(visibilityKey, true); setHiddenKey(visibilityKey); setRevealedKey(""); setOpen(false); };
  const reveal = () => { local.set(visibilityKey, null); setHiddenKey(""); setRevealedKey(visibilityKey); setOpen(true); };
  const dismiss = () => { local.set(dismissKey, true); setDismissedKey(dismissKey); };
  const libraryButton = <button type="button" className="nx-wf-act" title="Routines you saved, and starters to copy" onClick={() => setLibrary(value => !value)}><Icon as={BookOpen} size={11} />Saved routines</button>;

  if ((!run && !draft) || (run && dismissed && !draft)) {
    // Nothing to show for this chat; with the routine switch on, the library stays one click away.
    return idle ? <>{library ? <RoutineLibrary onPick={pick} onClose={() => setLibrary(false)} /> : null}<div className="nx-wf-reopen" aria-label="Routine library">{libraryButton}</div></> : null;
  }
  const elapsedMs = run?.live && run.startedAt ? Math.max(run.elapsedMs || 0, Date.now() - Date.parse(run.startedAt)) : run?.elapsedMs;
  const headline = !run ? "" : run.status === "waiting_capacity" ? (run.current?.waiting ? `${run.current.title} · waiting for capacity` : "Waiting for capacity") : run.current ? `${run.current.index + 1}. ${run.current.title}` : run.state.label;

  return (
    <>
      {draft?.workflow ? <DraftCard key={sessionId} draft={draft} busy={busy} onRun={inputs => startRun(draft.workflow, inputs, draft.saved ? draft.workflow.id : null)} onSave={saveDraft} onDiscard={() => onDraftChange?.(null)} /> : null}
      {draft?.pending && !draft.workflow ? <p className="nx-wf-note"><Spinner size={10} /> Reading the routine…</p> : null}
      {library ? <RoutineLibrary onPick={pick} onClose={() => setLibrary(false)} /> : null}
      {run && hidden ? (
        <div className="nx-wf-reopen" aria-label="Routine run, folded" data-workflow-folded={run.status}>
          <button type="button" className="nx-wf-act" title="Show this run's steps" onClick={reveal}><Icon as={Repeat} size={11} />Routine · {run.title} · {run.state.label}{run.total ? ` · ${run.done} of ${run.total}` : ""} · Show</button>
          {libraryButton}
          {run.live ? null : <button type="button" className="nx-wf-act" title="Remove this finished run from the chat. Nothing is deleted; the run stays in the routine's history." onClick={dismiss}><Icon as={X} size={11} />Remove</button>}
          {readError ? <span role="alert">Status unavailable: {(<ErrorNotice error={readError} />)}</span> : null}
        </div>
      ) : run ? (
        <section className={`nx-wf${open ? " is-open" : ""}${run.live ? " is-live" : ""}`} aria-label="Routine" data-workflow-status={run.status}>
          <div className="nx-wf-head">
            <button type="button" className="nx-wf-head-main" aria-expanded={open} onClick={toggle} title={open ? "Collapse the steps" : "Show the steps"}>
              <Icon as={Repeat} size={15} className="nx-wf-icon" />
              <strong>Routine</strong>
              <span className="nx-wf-title">{run.title}</span>
              <span className={`nx-wf-status is-${run.state.tone}`}>{run.live ? <Spinner size={10} /> : <StatusDot tone={run.state.tone} />}{run.state.label}</span>
              {run.total ? <span className="nx-wf-count">{run.done} of {run.total}</span> : null}
              <span className="nx-wf-now" aria-live="polite">{run.live ? headline : ""}</span>
              <DisclosureIcon open={open} />
            </button>
            {run.live ? (
              <button type="button" className="nx-wf-act" title="Stop before the next step. A step already working may still finish." disabled={Boolean(busy)} onClick={() => void control("stop")}><Icon as={Square} size={11} />Stop</button>
            ) : run.resumable ? (
              <button type="button" className="nx-wf-act is-primary" title="Go on from the step that did not finish. Finished steps are not run again." disabled={Boolean(busy)} onClick={() => void control("resume")}><Icon as={Play} size={11} />Go on</button>
            ) : (
              <button type="button" className="nx-wf-act" title="Run this routine again with the same inputs" disabled={Boolean(busy)} onClick={() => startRun(run.workflow, run.inputs, null)}><Icon as={RotateCcw} size={11} />Run again</button>
            )}
            <Menu label="More for this routine" items={[
              ...(!run.live && run.resumable ? [{ id: "again", label: "Run it again from the start", icon: RotateCcw, onSelect: () => startRun(run.workflow, run.inputs, null) }] : []),
              ...(run.live ? [] : [
                { id: "save", label: "Keep it in Saved routines", icon: Save, onSelect: saveRun },
                ...SCHEDULES.map(choice => ({ id: choice.label, label: `Run it again ${choice.label.charAt(0).toLowerCase()}${choice.label.slice(1)}`, icon: CalendarClock, onSelect: () => schedule(choice) })),
                { id: "now", label: "Put it on the list to work on its own", icon: Moon, onSelect: () => nightshift("autonomous") },
                { id: "night", label: "Put it on the list for tonight", icon: Moon, onSelect: () => nightshift("night") },
                ...(run.status === "completed" ? [{ id: "shrink", label: "Make it shorter from its past runs", icon: Sparkles, onSelect: improve }] : []),
              ]),
              { id: "library", label: "Saved routines", icon: BookOpen, onSelect: () => setLibrary(value => !value) },
              { id: "fold", label: "Fold it to one line", icon: Repeat, onSelect: hide },
              ...(run.live ? [] : [{ id: "remove", label: "Remove it from this chat", icon: X, onSelect: dismiss }]),
            ]} />
            {busy ? <span className="nx-wf-busy" role="status"><Spinner size={10} /> {busy}</span> : null}
          </div>
          {open ? (
            <div className="nx-wf-body nx-scroll">
              <p className="nx-wf-sum">
                {[
                  `${run.done} of ${run.total} steps done`,
                  run.capacityWaits ? `${run.capacityWaits} capacity ${run.capacityWaits === 1 ? "wait" : "waits"}` : null,
                  run.tokens ? `${run.tokens.toLocaleString()} tokens` : null,
                  elapsedMs ? durationText(elapsedMs) : null,
                  run.resumes ? `resumed ${run.resumes}×` : null,
                  run.trial ? "trial of a smaller version (kept only if LAYA keeps it)" : run.version ? `v${run.version}` : null,
                ].filter(Boolean).join(" · ")}
              </p>
              {authorityLine(run.authority) ? <p className="nx-wf-authority" title="The PC decides this from the chat that runs the routine; a step that needs more access is refused, not asked.">{authorityLine(run.authority)}</p> : null}
              {run.stopRequested && run.live ? <p className="nx-wf-note is-needs">Stop requested before the next step.</p> : null}
              <ol className="nx-wf-steps">
                {run.steps.map(step => <Step key={step.index} step={step} open={expanded === step.index} onToggle={() => setExpanded(expanded === step.index ? null : step.index)} />)}
              </ol>
              {run.error && run.status !== "completed" ? <p className="nx-wf-note is-bad" role="alert"><Icon as={CircleAlert} size={13} />{(<RunError error={run.error} />)}{run.resumable && !run.refused ? " · Resume continues from this step." : ""}</p> : null}
              {run.status === "completed" && Object.keys(run.outputs).length ? (
                <dl className="nx-wf-outputs">
                  {Object.entries(run.outputs).map(([name, value]) => <div key={name}><dt>{name}</dt><dd className="is-mono">{typeof value === "string" ? value : JSON.stringify(value)}</dd></div>)}
                </dl>
              ) : null}
              {notice ? <p className="nx-wf-note is-ok" role="status">{notice}</p> : null}
              {error || readError ? <p className="nx-wf-note is-bad" role="alert">{(error ? (<RunError error={error} />) : (<ErrorNotice error={readError} />))}</p> : null}
              {run.folder ? <p className="nx-wf-foot">What each step did is kept in {run.folder}</p> : null}
            </div>
          ) : null}
          {!open && (error || readError) ? <p className="nx-wf-note is-bad" role="alert">Status or control error: {(error ? (<RunError error={error} />) : (<ErrorNotice error={readError} />))}</p> : null}
        </section>
      ) : null}
      {!run && (notice || error) ? <p className={`nx-wf-note ${error ? "is-bad" : "is-ok"}`} role={error ? "alert" : "status"}>{(error ? (<RunError error={error} />) : notice)}</p> : null}
    </>
  );
}
