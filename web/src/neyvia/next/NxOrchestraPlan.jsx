import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { NxWorkerHandin } from "./NxWorkerHandin.jsx";
import { useWorkStatus } from "./NxWorkStatus.jsx";
import { useNx } from "./nxStore.js";
import { useEffect, useState } from "react";
import { Check, ChevronRight, GitMerge, Pause, Play, Plus, Square, Workflow, X } from "lucide-react";
import { Button, Icon, Spinner, StatusDot } from "./nxPrimitives.jsx";
import { callTool } from "./nxBus.js";
import { useChatWork } from "./nxOrchestraApi.js";
import { useChildChat } from "./nxSubAgentThreads.js";
import { lastLine, modelLabel } from "./nxSubAgentModel.js";
import { planProgress } from "./nxPlanModel.js";
import { reviewedCommit } from "./nxParallelModel.js";
import { NxOrchestraDrawer } from "./NxOrchestraDrawer.jsx";
import { SaveRecipe } from "./NxNightCards.jsx";
import { useRunView } from "./nxRunViewApi.js";
import "./nxOrchestraPlan.css";

const ROLES = { volume: "Reader", build: "Builder", review: "Reviewer", architecture: "Architect" };
const HARNESS = { neyvia: "Neyvia", "claude-code": "Claude Code", codex: "Codex", opencode: "OpenCode" };
const STATES = { pending: "Waiting", dispatched: "Starting", running: "Working", queued: "Queued", completed: "Finished",
  dispatch_pending: "Waiting to start", recovery_pending: "Waiting for recovery",
  cancelled: "Stopped", interrupted: "Interrupted", failed: "Failed", needs_attention: "Needs attention",
  waiting_input: "Waiting for an answer", waiting_approval: "Waiting for approval", resume_pending: "Waiting to resume", stopping: "Stopping" };
const ACTIVE = new Set(["dispatched", "dispatch_pending", "recovery_pending", "running", "queued", "resume_pending", "stopping"]);
const FINISHED = new Set(["completed", "cancelled", "failed", "interrupted"]);
const KIND_WORDS = { finding: "found", decision: "decided", question: "asks", note: "notes" };
const harness = worker => HARNESS[worker.app] || HARNESS.neyvia;
const route = worker => `${harness(worker)} · ${modelLabel(worker.model)}${worker.effort ? ` · ${worker.effort} effort` : ""}`;
const who = id => (id === "you" ? "You" : `Worker ${id}`);
const workerRow = worker => ({ id: `work.${worker.id}`, workerId: worker.id, title: worker.title, model: worker.model, harness: harness(worker), childId: worker.sessionId,
  readable: Boolean(worker.sessionId), status: ACTIVE.has(worker.status) ? "running" : worker.status === "completed" ? "ok" : worker.status === "failed" ? "error" : worker.status,
  brief: worker.task, summarised: false });

function Scope({ worker }) {
  return <span className="nx-op-scope">{worker.readOnly ? "Read only" : `Owns ${(worker.files || []).join(", ") || "workspace"}`}</span>;
}

function ScopeEditor({ worker, busy, onSave, onCancel }) {
  const [task, setTask] = useState(worker.task);
  return <form className="nx-op-editor nx-op-rescope" onSubmit={event => { event.preventDefault(); void onSave(task); }}>
    <label><span>New scope for worker {worker.id}</span>
      <textarea aria-label={`Worker ${worker.id} new scope`} rows={5} required maxLength={4000} value={task} onChange={event => setTask(event.target.value)} /></label>
    <p className="nx-oc-fine">Change Files: to give or take away files, and Done when: for the new check. A working worker is told at once; its file guard follows the new scope.</p>
    <div className="nx-oc-actions"><Button size="sm" type="submit" variant="primary" disabled={task.trim() === worker.task.trim()} loading={busy === "rescope"}>Change scope</Button>
      <Button size="sm" onClick={onCancel}>Cancel</Button></div>
  </form>;
}

function WorkerLine({ worker, handin, observed, onPeek, onStop, onRescope, busy }) {
  const session = useNx(state => state.sessions[worker.sessionId]);
  const reading = useWorkStatus(session || { id: worker.sessionId, model: worker.model, effort: worker.effort, status: ({ running: "working", dispatched: "starting", queued: "queued", failed: "failed" }[worker.status] || "idle") });
  const live = reading.moving;
  const child = useChildChat(worker.sessionId, { enabled: Boolean(worker.sessionId), live });
  const progress = planProgress(child.plan || observed?.plan);
  const line = lastLine(child.items) || (observed?.lastAction ? { text: observed.lastAction } : null);
  const tone = worker.sessionId ? reading.tone : "muted";
  const changes = worker.scopeChanges?.length || 0;
  return <li className="nx-op-worker" data-worker-id={worker.id} data-worker-state={worker.status}>
    <button className="nx-op-worker-main" type="button" disabled={!worker.sessionId} onClick={() => onPeek(workerRow(worker))}
      aria-label={`Peek at ${worker.title}`}>
      <StatusDot tone={tone} pulse={live} />
      <span className="nx-op-worker-words"><strong>{worker.title}</strong>
        <span className="nx-op-live-line">{line?.text || (worker.needs?.length && worker.status === "pending" ? `After worker ${worker.needs.join(", ")}` : worker.check || "Waiting for its first update")}</span>
      </span>
      <span className="nx-op-worker-state">{worker.sessionId ? reading.label : STATES[worker.status] || "No status yet"}
        {progress.total ? <small>{progress.done}/{progress.total} checks</small> : null}</span>
      {worker.sessionId ? <Icon as={ChevronRight} size={13} /> : null}
    </button>
    <div className="nx-op-worker-foot"><span>{harness(worker)} · {reading.active ? "Now" : "Last"}: {reading.current}<br />Next: {reading.next}</span><Scope worker={worker} />
      {changes ? <span className="nx-op-changed">Scope changed{changes > 1 ? ` ${changes}×` : ""}</span> : null}
      {!FINISHED.has(worker.status) ? <>
        <button type="button" disabled={Boolean(busy)} onClick={() => onRescope(worker.id)} aria-label={`Change the scope of ${worker.title}`}>Change scope</button>
        <button type="button" className="is-stop" disabled={Boolean(busy)} onClick={() => onStop(worker.id)} aria-label={`Stop ${worker.title}`}>Stop</button>
      </> : null}</div>
    <NxWorkerHandin worker={worker} handin={handin} />
  </li>;
}

function Handoffs({ workers }) {
  const reports = workers.filter(worker => worker.handoff);
  if (!reports.length) return null;
  return <details className="nx-op-handoffs"><DisclosureSummary>{reports.length} {reports.length === 1 ? "handoff" : "handoffs"} · reported, not verified</DisclosureSummary>
    {reports.map(worker => <section key={worker.id} aria-label={`${worker.title} handoff`}><h3>{worker.title}</h3>
      <dl>{[["Done", "done"], ["Proof", "proof"], ["Not done", "notDone"], ["Risks", "risks"]].map(([label, key]) =>
        <div key={key}><dt>{label}</dt><dd>{worker.handoff[key] || "Not reported"}</dd></div>)}</dl>
    </section>)}
  </details>;
}

/** The plan's shared board: what workers posted, who read it, and every edit the file guard refused. */
function Board({ board }) {
  const posts = board?.posts || [];
  const refusals = board?.refusals || [];
  const claims = board?.claims || [];
  if (!posts.length && !refusals.length && !claims.length) return null;
  const summary = [posts.length ? `${posts.length} ${posts.length === 1 ? "post" : "posts"}` : "",
    refusals.length ? `${refusals.length} refused ${refusals.length === 1 ? "edit" : "edits"}` : ""].filter(Boolean).join(" · ") || "File claims";
  return <details className="nx-op-board" open={posts.length > 0 || refusals.length > 0}>
    <DisclosureSummary>Plan board · {summary}</DisclosureSummary>
    {posts.length ? <ol aria-label="Plan board posts">{posts.map(post => <li key={post.id} data-post-id={post.id}>
      <span className="nx-op-board-who">{who(post.worker)} {KIND_WORDS[post.kind] || "notes"}</span>
      <span className="nx-op-board-text">{post.text}</span>
      <span className="nx-op-board-meta">{post.files?.length ? `${post.files.join(", ")} · ` : ""}{post.readBy?.length ? `read by ${post.readBy.map(id => who(id).toLowerCase()).join(", ")}` : "not read yet"}</span>
    </li>)}</ol> : null}
    {refusals.length ? <ul className="nx-op-refusals" aria-label="Refused edits">{refusals.map((refusal, index) => <li key={index}>
      <Icon as={X} size={12} />{who(refusal.worker)} tried to edit {refusal.path}: refused, {refusal.reason}.</li>)}</ul> : null}
    {claims.length ? <p className="nx-op-claims">Claimed while working: {claims.map(claim => `${claim.path} (worker ${claim.worker})`).join(", ")}</p> : null}
  </details>;
}

/** One result to accept: the workers' folders merged, easy clashes settled, checks run. */
function Desk({ desk, busy, control }) {
  if (!desk) return null;
  const commit = reviewedCommit(desk);
  const working = ["merging", "checking"].includes(desk.status);
  const conflict = desk.status === "conflict" ? desk.conflict : null;
  return <section className={`nx-op-desk is-${desk.status}`} aria-label="Merge desk" data-desk-state={desk.status}>
    <h3><Icon as={GitMerge} size={13} />Merge desk{working ? <Spinner size={10} /> : null}</h3>
    <p className="nx-op-desk-message" role="status">{desk.message}</p>
    {desk.steps?.length ? <ol className="nx-op-desk-steps">{desk.steps.map((step, index) => <li key={index}>
      <strong>Worker {step.worker}</strong> {step.title}: {step.result}</li>)}</ol> : null}
    {conflict ? <div className="nx-op-conflict">
      <p>{conflict.question}</p>
      {conflict.files.map(file => <div key={file.file} className="nx-op-sides"><span>{file.file}: {file.why}</span>
        <div><small>Worker {conflict.first || "earlier"}</small><pre>{file.sides?.first || ""}</pre></div>
        <div><small>Worker {conflict.worker}</small><pre>{file.sides?.second || ""}</pre></div></div>)}
      <div className="nx-oc-actions">
        <Button size="sm" disabled={Boolean(busy)} onClick={() => void control("resolve", { decision: "first" })}>Keep worker {conflict.first || "earlier"}'s</Button>
        <Button size="sm" disabled={Boolean(busy)} onClick={() => void control("resolve", { decision: "second" })}>Keep worker {conflict.worker}'s</Button>
        <Button size="sm" variant="ghost" disabled={Boolean(busy)} onClick={() => void control("resolve", { decision: "skip" })}>Leave worker {conflict.worker}'s work out</Button>
      </div></div> : null}
    {desk.status === "ready" ? <>
      <p className="nx-op-desk-files">{desk.files.length} {desk.files.length === 1 ? "file" : "files"}: {desk.files.slice(0, 8).join(", ")}{desk.files.length > 8 ? "…" : ""}{desk.stat ? ` · ${desk.stat}` : ""}</p>
      <ul className="nx-op-checks" aria-label="Checks">{desk.checks.map((check, index) => <li key={index} className={check.ok ? "is-ok" : "is-failed"}>
        <Icon as={check.ok ? Check : X} size={12} /><span>{check.name}</span><small>{check.seconds} s</small>
        {check.output && !check.ok ? <pre>{check.output}</pre> : check.output ? <small className="nx-op-check-line">{check.output}</small> : null}</li>)}</ul>
      <div className="nx-oc-actions">
        <Button variant="primary" icon={Check} loading={busy === "accept"} disabled={Boolean(busy) || !commit} onClick={() => void control("accept", { commit })}>Accept change</Button>
        <Button variant="ghost" loading={busy === "reject"} disabled={Boolean(busy)} onClick={() => void control("reject")}>Reject</Button>
        <span className="nx-oc-fine">{commit ? <>Revision <code title={commit}>{commit.slice(0, 12)}</code>. {desk.passed ? "Accept adds it to your project as one commit." : "Some checks failed. You can still accept or reject."}</>
          : "The revision is missing. Reopen this plan to review the latest change before accepting."}</span>
      </div></> : null}
    {["conflict", "nothing", "failed"].includes(desk.status) ? <div className="nx-oc-actions">
      {desk.status === "failed" ? <Button size="sm" disabled={Boolean(busy)} onClick={() => void control("prepare")}>Try again</Button> : null}
      <Button size="sm" variant="ghost" disabled={Boolean(busy)} onClick={() => void control("reject")}>Discard the workers' copies</Button></div> : null}
  </section>;
}

function PlanEditor({ workers, busy, onSave, onCancel }) {
  const [draft, setDraft] = useState(() => workers.map(({ role, task, kind }) => ({ role, task, ...(kind ? { kind } : {}) })));
  return <form className="nx-op-editor" onSubmit={event => { event.preventDefault(); void onSave(draft); }}>
    {draft.map((worker, index) => <label key={index}><span>Worker {index + 1}</span>
      <select aria-label={`Worker ${index + 1} role`} value={worker.role} onChange={event => setDraft(current => current.map((w, i) => i === index ? { ...w, role: event.target.value } : w))}>
        {Object.entries(ROLES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
      <textarea aria-label={`Worker ${index + 1} task`} rows={5} required maxLength={4000} value={worker.task}
        onChange={event => setDraft(current => current.map((w, i) => i === index ? { ...w, task: event.target.value } : w))} />
    </label>)}
    <p className="nx-oc-fine">Use Files: for owned paths, Read only: for reading, After: for worker numbers, and Done when: for the check.</p>
    <div className="nx-oc-actions"><Button type="submit" variant="primary" loading={Boolean(busy)}>Save plan</Button><Button onClick={onCancel}>Cancel</Button></div>
  </form>;
}

function AddWorker({ busy, app, onAdd, onCancel }) {
  const [role, setRole] = useState("volume");
  const [task, setTask] = useState("");
  return <form className="nx-op-editor" onSubmit={event => { event.preventDefault(); void onAdd({ role, task }); }}>
    <label><span>Role</span><select aria-label="New worker role" value={role} onChange={event => setRole(event.target.value)}>
      {Object.entries(ROLES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
    <label><span>Task, files and check</span><textarea aria-label="New worker task" rows={4} required maxLength={4000} value={task} onChange={event => setTask(event.target.value)}
      placeholder={"Task title\nRead only: relevant paths\nDone when: the result can be checked"} /></label>
    <p className="nx-oc-fine">{app === "claude-code" ? "A Claude Code chat: Haiku for every role, Opus for Architect." : app === "codex" ? "A Codex chat: Reader uses GPT-6 Luna; Builder and Reviewer use GPT-6.1 Sol; Architect uses GPT-6 Astra."
      : "Reader uses GPT-6 Luna; Builder and Reviewer use GPT-6.1 Sol; Architect uses GPT-6 Astra. Medium effort."} Existing permission and capacity gates still apply.</p>
    <div className="nx-oc-actions"><Button type="submit" variant="primary" disabled={!task.trim()} loading={Boolean(busy)}>Add and start</Button><Button onClick={onCancel}>Cancel</Button></div>
  </form>;
}

/** The same stored proposal becomes the live map. No navigation, new screen or raw dispatch. */
export function NxOrchestraPlan({ id, initial, sessionId, ThreadItems }) {
  const { work, error, busy, control, clearError } = useChatWork(id, initial);
  const [peek, setPeek] = useState(null);
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [rescoping, setRescoping] = useState("");
  const [choice, setChoice] = useState("");
  const workers = work?.workers || [];
  const { view } = useRunView(sessionId, { working: work?.status === "running" });
  const proposed = !work?.decisionId;
  const stopped = work?.status === "stopped" || work?.status === "stopping";
  const offered = proposed && !stopped;
  const done = workers.filter(worker => worker.status === "completed").length;
  const packet = work?.options?.packet;
  const alternatives = packet ? [{ ...packet.original, id: "original" }, ...(packet.alternatives || [])] : [];
  const selected = choice || packet?.recommendation || "original";
  const waiting = work && work.options?.status !== "ready";
  const app = workers.find(worker => worker.app)?.app || "neyvia";
  const kinds = [...new Set(workers.map(harness))].join(" and ");
  const submit = async (action, fields, close) => { if (await control(action, fields)) close?.(); };
  const rescopeWorker = workers.find(worker => worker.id === rescoping);
  const desk = work?.desk;
  const headWord = stopped ? work.status === "stopped" ? "Stopped" : "Stopping" : desk?.status === "ready" ? "One change to accept" : desk?.status === "accepted" ? "Accepted" : desk?.status === "conflict" ? "Needs your choice"
    : proposed ? busy === "refresh" ? "Checking" : waiting ? "Waiting" : "Awaiting approval" : work?.status === "stopping" ? "Stopping" : work?.outcomeVerified ? "Reports accepted" : `${done}/${workers.length} reported`;
  return <section className={`nx-oc nx-op${proposed ? " is-proposal" : " is-live"}`} aria-label="Work plan" data-work-plan={id} data-work-state={work?.status} data-nx-effect="unfold">
    <header className="nx-oc-head"><span className="nx-oc-icon"><Icon as={Workflow} size={15} /></span>
      <div className="nx-oc-heading"><span className="nx-oc-eyebrow">{proposed ? "A plan for this request" : "Working together"}</span>
        <span className="nx-oc-goal">{work?.goal || "Reading the plan…"}</span></div>
      {work ? <span className="nx-oc-state">{work.outcomeVerified || desk?.status === "accepted" ? <Icon as={Check} size={13} /> : <StatusDot tone={work.status === "running" ? "live" : "idle"} />}
        {headWord}</span> : null}</header>
    <p className="nx-oc-fine">Helper agents work on this plan; their progress and results stay here in this chat.</p>
    {!work ? <p className="nx-oc-muted"><Spinner size={11} />Reading the saved plan…</p> : editing ?
      <PlanEditor workers={workers} busy={busy} onSave={draft => submit("revise", { workers: draft }, () => setEditing(false))} onCancel={() => { setEditing(false); clearError(); }} /> : <>
      {/* The line already names each worker and file it applied (it showed "Applied: [object Object]", 2 Nov). */}
      {proposed && work.learned?.line ? <p className="nx-op-learned"><strong>From earlier plans here:</strong> {work.learned.line}</p> : null}
      {proposed ? <ol className="nx-op-parts">{workers.map(worker => <li key={worker.id}>
        <span className="nx-op-number">{worker.id}</span><div><strong>{worker.title}</strong><span className="nx-op-route">{ROLES[worker.role]} · {route(worker)}</span>
          <Scope worker={worker} /><span className="nx-op-check">Done when: {worker.check || "The parent checks its result"}</span>
          <span className="nx-op-order">{worker.needs?.length ? `After worker ${worker.needs.join(", ")}` : "Can run in parallel"}</span></div></li>)}</ol> :
        <ol className="nx-op-map" aria-label="Worker live map">{workers.map(worker => <WorkerLine key={worker.id} worker={worker} handin={work.handins?.[worker.id]} busy={busy} observed={view?.agents?.find(agent => agent.childId === worker.sessionId)}
          onPeek={setPeek} onStop={workerId => void control("stop_worker", { workerId })} onRescope={setRescoping} />)}</ol>}
      {rescopeWorker ? <ScopeEditor key={rescopeWorker.id} worker={rescopeWorker} busy={busy}
        onSave={text => submit("rescope", { workerId: rescopeWorker.id, text }, () => setRescoping(""))} onCancel={() => { setRescoping(""); clearError(); }} /> : null}
      {alternatives.length > 1 ? <details className="nx-op-options"><DisclosureSummary>{packet.recommendation !== "original" ? "A better way is available" : "Compare approaches"}</DisclosureSummary>
        {packet.reason ? <p>{packet.reason}</p> : null}{alternatives.map(option => <label key={option.id}>
          <input type="radio" name={`approach-${id}`} value={option.id} checked={selected === option.id} disabled={!proposed || Boolean(busy)} onChange={() => setChoice(option.id)} />
          <span><strong>{option.title}</strong><small>{option.gain} · {option.cost}</small></span></label>)}</details> : null}
      {work.recoveryPolicy ? <p className="nx-op-message" data-plan-recovery-policy="one-attempt">
        <strong>Automatic recovery: one attempt.</strong>{" "}
        {work.recoveryPolicyDescription || "An eligible failed worker can resume once in the same chat with its original scope, model and permissions. Pause and Stop still apply."}
        {proposed ? stopped ? " This plan was stopped before approval." : " Approving this plan includes this recovery policy." : " This is the policy approved for this plan."}
      </p> : null}
      {work.continuationPolicy ? <p className="nx-op-message" data-plan-continuation-policy="owner-resume">
        <strong>Continue after a verified pause.</strong>{" "}
        Resume can continue eligible work once after each verified pause, keeping its task, model, effort, permissions and outstanding checks. Stopped work, denied permission and uncertain changes prevent continuation.
        {proposed ? stopped ? " This plan was stopped before approval." : " Approving this plan includes this continuation policy." : " This is the continuation policy approved for this plan."}
      </p> : null}
      {busy === "refresh" ? <p className="nx-op-message" role="status">Checking capacity…</p> :
        waiting || (!proposed && work.message && !desk) ? <p className="nx-op-message" role="status">{work.message || work.options?.message}</p> : null}
      <Board board={work.board} />
      <Handoffs workers={workers} />
      <Desk desk={desk} busy={busy} control={control} />
      <SaveRecipe workId={id} desk={desk} />
      {adding ? <AddWorker busy={busy} app={app} onAdd={worker => submit("add", { worker }, () => setAdding(false))} onCancel={() => { setAdding(false); clearError(); }} /> : null}
      <div className="nx-oc-actions">{offered ? <>
        <Button variant="primary" icon={Play} loading={busy === "start" || busy === "refresh"} disabled={Boolean(busy)}
          onClick={() => void control(waiting ? "refresh" : "start", waiting ? {} : { choice: selected, expectedRecoveryPolicy: work.recoveryPolicy || null, expectedContinuationPolicy: work.continuationPolicy ?? null })}>{waiting ? "Check availability" : "Approve and start"}</Button>
        <Button disabled={Boolean(busy)} onClick={() => setEditing(true)}>Edit plan</Button>
        <Button size="sm" variant="ghost" icon={Square} disabled={Boolean(busy)} onClick={() => void control("stop")}>Stop plan</Button>
        <span className="nx-oc-fine">{workers.length} {kinds} {workers.length === 1 ? "worker" : "workers"} · at most {work.maxActive || 2} at once{work.options?.source === "off" ? " · approaches not compared" : ""}</span>
      </> : work.status === "running" || work.status === "paused" ? <>
        <Button size="sm" icon={work.status === "paused" ? Play : Pause} disabled={Boolean(busy)} onClick={() => void control(work.status === "paused" ? "resume" : "pause")}>{work.status === "paused" ? "Resume" : "Pause"}</Button>
        <Button size="sm" icon={Plus} disabled={Boolean(busy) || workers.length >= 8} onClick={() => setAdding(true)}>Add worker</Button>
        <Button size="sm" variant="ghost" icon={Square} disabled={Boolean(busy)} onClick={() => void control("stop")}>Stop all</Button>
      </> : null}
      {["running", "needs_attention"].includes(work.status) && workers.some(worker => worker.status === "failed" && !worker.retries) ?
        <Button size="sm" disabled={Boolean(busy)} onClick={() => void control("retry")}>Retry failed workers</Button> : null}</div>
    </>}
    {error ? <p className="nx-notice is-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
    {peek ? <NxOrchestraDrawer key={peek.id} row={peek} parentId={sessionId} ThreadItems={ThreadItems} onClose={() => setPeek(null)}
      onSend={async text => { const sent = await control("message", { workerId: peek.workerId, text }); if (!sent) throw new Error("Message was not accepted; see the plan's error."); return sent.delivery; }} /> : null}
  </section>;
}

/** A Claude Code or Codex chat's plan call (agents.work_plan, directly or through CL) becomes the same card. */
export function NxOrchestraPlanFor({ requestId, sessionId, running, ThreadItems }) {
  const [found, setFound] = useState(null);
  useEffect(() => {
    let alive = true, tries = 0, timer = 0;
    const read = async () => {
      try {
        const answer = await callTool("neyvia.agents.work_state", { mainChatId: sessionId, requestId });
        const work = answer?.result || answer;
        if (!alive) return;
        if (work?.schema === "neyvia.chat-work.v1" && work.status !== "not_started") { setFound(work); return; }
      } catch { /* read again below */ }
      tries += 1;
      if (alive && (running || tries < 6)) timer = setTimeout(read, 3000);
      else if (alive) setFound(false);
    };
    void read();
    return () => { alive = false; clearTimeout(timer); };
  }, [requestId, sessionId, running]);
  if (found === false) return <p className="nx-oc-muted">This plan call did not save a plan.</p>;
  if (!found) return <section className="nx-oc nx-op is-proposal" aria-label="Work plan"><p className="nx-oc-muted"><Spinner size={11} />Reading the plan…</p></section>;
  return <NxOrchestraPlan id={found.id} initial={found} sessionId={sessionId} ThreadItems={ThreadItems} />;
}
