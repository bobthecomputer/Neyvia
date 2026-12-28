import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { Hand, MessageSquarePlus, Moon, RefreshCw, X } from "lucide-react";

import "./nxNightRecap.css";
import { Button, Icon, StatusDot, compactTokens } from "./nxPrimitives.jsx";
import { applyUiAction, os, useOs } from "./nxOsStore.js";
import { nightshift } from "./nxNightShiftApi.js";
import { reloadDelay } from "./nxNightShiftReads.js";
import { EvidenceLink } from "./NxNightShiftParts.jsx";
import { rsi } from "./NxRsiHistory.jsx";
import { completionBasis, duration } from "./nxNightShiftModel.js";
import { clockWords } from "./nxWhen.js";

// The morning recap on the home screen (plan 33 T4): what Night Shift, its suggestions and the self-improvement
// loop did while you were away, per mission and task, with each task's receipts (evidence, files it edited, its
// last words, the chat to open). Built by the backend from saved receipts only (src/grant_agent/nightshift_recap.py);
// nothing here is written by a model. It shows on its own while there is activity you have not seen; "Got it"
// marks it seen, and the Night Shift widget can bring it back.

const TONE = { done: "green", running: "live", blocked: "red", needs_review: "gold", waiting: "idle" };
const WORD = { done: "done", running: "still running", blocked: "blocked", needs_review: "needs review", waiting: "waiting" };
// Mission states as words (raw ids like evidence_ready_for_review never reach the card).
const MISSION_WORD = { completed: "finished", done: "finished", running: "running", active: "running", blocked: "blocked", failed: "failed",
  stopped: "stopped", paused: "paused", evidence_ready_for_review: "ready for your review", needs_review: "needs your review", waiting: "waiting" };
const missionWord = status => MISSION_WORD[status] || String(status || "").replaceAll("_", " ");
// What the mission's verifier decided (nightshift_recap: neyvia_missions.acceptance); pending says nothing yet.
const ACCEPTANCE_WORD = { accepted: "accepted by the verifier", needs_owner: "needs you", evidence_ready_for_review: "ready for your review" };
// A team opens in "Work on its own", whatever screen is showing.
const openMission = id => os.showPane("mission", `mission:${id}`);
const day = iso => { const t = iso ? new Date(iso) : null; return t && Number.isFinite(t.getTime()) ? t.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }) : ""; };

/** One line of the recap's headline, from its counts (pure; shared with the Night Shift widget). */
export function recapHeadline(recap) {
  const counts = recap?.counts || {};
  if (!counts.tasks && !counts.suggestionsTaken && !counts.suggestionsHeld && !counts.rsiPromoted) return "Nothing ran while you were away";
  const parts = [`${counts.done || 0} done`];
  const rows = [...(recap?.tasks || []), ...(recap?.missions || []).flatMap(mission => mission.tasks || [])];
  const verified = rows.filter(row => row.status === "done" && completionBasis(row.evidence) === "Observed completion check passed").length;
  if (verified) parts[0] += ` (${verified} with observed checks)`;
  if (counts.running) parts.push(`${counts.running} still running`);
  if (counts.blocked) parts.push(`${counts.blocked} blocked`);
  if (counts.needsReview) parts.push(`${counts.needsReview} need review`);
  if (counts.needsYou) parts.push(`${counts.needsYou} need you`);
  return parts.join(" · ");
}

function TaskLine({ row, onOpenChat }) {
  const [open, setOpen] = useState(false);
  const evidence = row.evidence || null;
  const meta = [];
  if (row.attempts) meta.push(`${row.attempts} attempt${row.attempts === 1 ? "" : "s"}`);
  if (row.elapsedSeconds) meta.push(duration(row.elapsedSeconds));
  if (row.tokens) meta.push(`${compactTokens(row.tokens)} tokens`);
  if (row.capacityRetries) meta.push(`waited for model capacity ${row.capacityRetries}×`);
  const detail = row.files?.length || row.lastMessage;
  return (
    <li className={`nx-recap-task is-${row.status}`}>
      <div className="nx-recap-task-line">
        <StatusDot tone={TONE[row.status] || "idle"} pulse={row.status === "running"} />
        <span className="nx-recap-task-title">{row.title}</span>
        <span className="nx-recap-task-word">{WORD[row.status] || row.status}</span>
        {evidence ? <EvidenceLink evidence={evidence.type === "contracts" ? { type: "file", path: evidence.receipt, verified: evidence.verified } : evidence} onOpenChat={onOpenChat} /> : null}
        {row.sessionId && onOpenChat ? <button type="button" className="nx-link nx-recap-chat" onClick={() => onOpenChat(row.sessionId)}>Open the chat</button> : null}
        {detail ? (
          <button type="button" className="nx-recap-more" aria-expanded={open} onClick={() => setOpen(value => !value)} title={open ? "Hide what it did" : "What it did"}>
            <DisclosureIcon open={open} />
          </button>
        ) : null}
      </div>
      {row.status === "done" ? <p className="nx-recap-why">{completionBasis(evidence)}</p> : null}
      {row.laya && !String(row.reason || "").includes(row.laya.reason) ? <p className="nx-recap-why">Report review (advisory): {row.laya.reason}</p> : null}
      {row.status !== "done" && row.reason ? <p className="nx-recap-why">{row.reason}</p> : null}
      {evidence?.type === "contracts" ? <p className="nx-recap-why is-ok">Contracts passed: {(evidence.contracts || []).join(", ")}{evidence.failedBefore?.length ? ` (failed before: ${evidence.failedBefore.join(", ")})` : ""}</p> : null}
      {meta.length ? <p className="nx-recap-meta">{meta.join(" · ")}{row.harness ? ` · ${row.harness}${row.model ? ` ${row.model}` : ""}` : ""}</p> : null}
      {(row.waits || []).map(wait => <p key={wait.since} className="nx-recap-meta">Waited {duration(wait.seconds)}: {wait.reason}</p>)}
      {open ? (
        <div className="nx-recap-detail">
          {row.files?.length ? <p><b>Files:</b> {row.files.join(", ")}{row.filesTotal > row.files.length ? ` (+${row.filesTotal - row.files.length} more)` : ""}</p> : null}
          {row.lastMessage ? <p><b>Agent:</b> {row.lastMessage}</p> : null}
        </div>
      ) : null}
    </li>
  );
}

/**
 * One "Needs you" line: a held improvement gets Keep / Don't keep right here; a mission the verifier didn't pass opens
 * that mission; a task held at model capacity only says so (it resumes on its own); everything else opens the board.
 */
function NeedsYouLine({ row, onDone }) {
  const [busy, setBusy] = useState("");
  const decide = async op => {
    setBusy(op);
    try {
      const { candidate } = await rsi({ op, candidateId: row.id });
      os.notify({ level: "info", message: op === "keep" ? `Kept: ${row.title}${candidate?.state ? ` (${String(candidate.state).replaceAll("_", " ")})` : ""}` : `Not kept: ${row.title}` });
      onDone();
    } catch (failure) { os.notify({ level: "warning", message: failure.message }); }
    finally { setBusy(""); }
  };
  return (
    <li className="nx-recap-need">
      <span><b>{row.title}</b> — {row.why}{row.kind === "review" && row.laya?.reason && !String(row.why || "").includes(row.laya.reason) ? ` · LAYA: ${row.laya.reason}` : ""}</span>
      {row.action === "rsi" && row.id ? <>
        {row.state !== "failed" ? <Button size="sm" variant="primary" loading={busy === "keep"} disabled={Boolean(busy)} onClick={() => void decide("keep")} title="Keep this change: it goes live, and LAYA learns you wanted it">Keep</Button> : null}
        <Button size="sm" loading={busy === "decline"} disabled={Boolean(busy)} onClick={() => void decide("decline")} title="Don't keep it: it never goes live, its worktree is removed, and LAYA learns you did not want it">Don't keep</Button>
      </> : row.action === "mission" && row.id ? <button type="button" className="nx-link" onClick={() => openMission(row.id)}>Open the mission</button>
        : row.kind === "capacity" ? <span className="nx-recap-need-note" title="Every model it may use was busy or at its limit; it is tried again by itself.">waiting for model capacity; it resumes on its own</span>
        : <button type="button" className="nx-link" onClick={() => os.showPane("mission", "nightshift")}>{row.action === "suggestion" ? "See the suggestion" : "Open on the board"}</button>}
    </li>
  );
}

function Mission({ mission, title, onOpenChat }) {
  const c = mission.counts || {};
  const name = title || mission.goal || "A background task";
  const verdict = ACCEPTANCE_WORD[mission.acceptance] && ACCEPTANCE_WORD[mission.acceptance] !== missionWord(mission.status) ? ACCEPTANCE_WORD[mission.acceptance] : "";
  return (
    <section className="nx-recap-mission" aria-label={name}>
      <header><strong>{name}</strong><span>{missionWord(mission.status)}{verdict ? ` · ${verdict}` : ""} · {c.done || 0} done · {c.blocked || 0} blocked · {c.needs_review || 0} need review</span></header>
      {mission.acceptance === "needs_owner" ? <p className="nx-recap-why">{mission.verificationReason ? `Verifier: ${mission.verificationReason}` : "The verifier did not report a pass"}</p> : null}
      <ul className="nx-recap-list">{mission.tasks.map(row => <TaskLine key={row.id} row={row} onOpenChat={onOpenChat} />)}</ul>
    </section>
  );
}

/** Reads the recap; `force` shows it even after it was seen. Renders nothing while there is nothing to tell. */
export function NxNightRecap({ onOpenChat, force = false, onClose }) {
  const meta = useOs(state => state.nightshiftMeta);
  const tasks = useOs(state => state.nightshift);
  const [state, setState] = useState({ status: "loading", recap: null, error: "" });
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  const loadedAt = useRef(0);
  const dirty = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const load = useCallback(async ({ force: fresh = false } = {}) => {
    try {
      // reopened on purpose after Got it: the latest night again, not the (empty) window since it was seen
      const recap = await nightshift("recap", force ? { scope: "latest-night" } : {}, { force: fresh });
      loadedAt.current = Date.now();
      dirty.current = false;
      if (alive.current) setState({ status: "ready", recap, error: "" });
    } catch (error) {
      if (alive.current) setState(current => ({ ...current, status: current.recap ? "ready" : "error", error: error?.message || "The recap can't be read." }));
    }
  }, [force]);
  // Task events re-read the recap no faster than every MIN_RELOAD_MS (nxNightShiftReads); a hidden tab waits until shown.
  useEffect(() => {
    if (typeof document !== "undefined" && document.hidden && loadedAt.current) { dirty.current = true; return undefined; }
    const timer = setTimeout(() => void load(), reloadDelay(loadedAt.current, Date.now()));
    return () => clearTimeout(timer);
  }, [load, meta.rev, tasks]);
  useEffect(() => {
    if (typeof document === "undefined") return undefined;
    const shown = () => { if (!document.hidden && dirty.current) void load(); };
    document.addEventListener("visibilitychange", shown);
    return () => document.removeEventListener("visibilitychange", shown);
  }, [load]);

  if (state.status !== "ready" || !state.recap) return null;
  const recap = state.recap;
  const show = force || (recap.unseen && recap.counts && (recap.counts.tasks || recap.counts.suggestionsTaken || recap.counts.suggestionsHeld || recap.counts.rsiPromoted || recap.counts.rsiRolledBack));
  if (!show) return null;
  const night = recap.nights?.[0];
  const seen = async () => {
    setBusy(true);
    try { await nightshift("recap", { op: "seen", at: recap.until }); await load({ force: true }); onClose?.(); }
    catch (failure) { os.notify({ level: "warning", message: failure.message }); }
    finally { setBusy(false); }
  };
  const discuss = () => applyUiAction("newchat.open", { prompt: "Here is last night's recap. Read it, then tell me what deserves my attention first and what you would do next.\n\n" + (recap.text || "") });
  const groups = [];
  for (const mission of recap.missions || []) {  // rounds of one mission share a goal: one block
    const key = mission.goal || mission.id;
    const group = groups.find(entry => entry.key === key) || (groups.push({ key, rounds: [] }), groups[groups.length - 1]);
    group.rounds.push(mission);
  }
  const suggestions = recap.suggestions || {};
  const rsi = recap.rsi || {};
  return (
    <section className="nx-recap" aria-label="Background work report">
      <header className="nx-recap-head">
        <Icon as={Moon} size={15} className="nx-recap-moon" />
        <div className="nx-recap-title">
          <strong>Background work report</strong>
          <span>{night ? `${day(night.startedAt)} · ${clockWords(recap.since)} to ${clockWords(recap.until)}` : `${clockWords(recap.since)} to ${clockWords(recap.until)}`}{recap.usage?.reportedTokens ? ` · ${compactTokens(recap.usage.reportedTokens)} tokens with cache reads · ${duration(recap.usage.elapsedSeconds)} of agent time` : ""}</span>
        </div>
        <Button size="sm" icon={RefreshCw} onClick={() => void load()} title="Read the receipts again">Refresh</Button>
        <Button size="sm" icon={MessageSquarePlus} onClick={discuss} title="Open a new chat with this recap in its box">Discuss</Button>
        <Button size="sm" variant="primary" icon={X} disabled={busy} loading={busy} onClick={() => void seen()}>Got it</Button>
      </header>
      <p className="nx-recap-sub">What Neyvia did on its own, for you and to improve itself, since the last report. Got it hides this until something new happens; the Work on its own widget brings it back.</p>
      <p className="nx-recap-headline">{recapHeadline(recap)}{recap.counts?.capacityRetries ? ` · waited for model capacity ${recap.counts.capacityRetries}×` : ""}</p>
      {recap.needsYou?.length ? (
        <section className="nx-recap-needs" aria-label="Needs you">
          <h4><Icon as={Hand} size={13} />Needs you</h4>
          <ul>{recap.needsYou.map(row => <NeedsYouLine key={`${row.kind}:${row.id}`} row={row} onDone={() => void load({ force: true })} />)}</ul>
        </section>
      ) : null}
      {groups.map(group => (
        <section key={group.key} className="nx-recap-group">
          {group.rounds.length > 1 ? <h4>{group.key} <small>{group.rounds.length} rounds</small></h4> : null}
          {group.rounds.map((mission, index) => <Mission key={mission.id} mission={mission} title={group.rounds.length > 1 ? `Round ${index + 1}` : ""} onOpenChat={onOpenChat} />)}
        </section>
      ))}
      {recap.tasks?.length ? (
        <section className="nx-recap-group"><h4>Tasks</h4>
          <ul className="nx-recap-list">{recap.tasks.map(row => <TaskLine key={row.id} row={row} onOpenChat={onOpenChat} />)}</ul>
        </section>
      ) : null}
      {suggestions.taken?.length || suggestions.held?.length || suggestions.given?.length ? (
        <section className="nx-recap-group"><h4>Suggestions</h4>
          <ul className="nx-recap-list is-plain">
            {(suggestions.taken || []).map(row => (
              <li key={row.id}><StatusDot tone={TONE[row.taskStatus] || "idle"} /><span className="nx-recap-task-title">{row.title}</span>
                <span className="nx-recap-task-word">{row.takenBy === "auto" ? `taken on its own · LAYA said ${row.laya?.decision || "?"}${Number.isFinite(row.laya?.confidence) ? ` (${Math.round(row.laya.confidence * 100)}% sure)` : ""}` : "you gave it"} · task {WORD[row.taskStatus] || "gone"}{row.taskReason ? `: ${row.taskReason}` : ""}</span></li>
            ))}
            {(suggestions.held || []).map(row => (
              <li key={row.id}><StatusDot tone="gold" /><span className="nx-recap-task-title">{row.title}</span><span className="nx-recap-task-word">{row.layaHold?.label || "held by LAYA"} · {clockWords(row.layaHold?.at)}</span></li>
            ))}
            {(suggestions.given || []).map(row => (
              <li key={row.id}><StatusDot tone="idle" /><span className="nx-recap-task-title">{row.title}</span><span className="nx-recap-task-word">given, not taken yet{(row.nightShiftError ? (<ErrorNotice error={`: ${row.nightShiftError}`} />) : "")}</span></li>
            ))}
          </ul>
        </section>
      ) : null}
      {rsi.promoted?.length || rsi.held?.length || rsi.rolledBack?.length || rsi.building?.length ? (
        <section className="nx-recap-group"><h4>Neyvia improving itself</h4>
          <ul className="nx-recap-list is-plain">
            {[["promoted", "green", "kept and live"], ["rolledBack", "red", "rolled back"], ["held", "gold", "held for your call"], ["building", "live", "being built"]].map(([key, tone, word]) => (rsi[key] || []).map(row => (
              <li key={`${key}:${row.id}`}><StatusDot tone={tone} /><span className="nx-recap-task-title">{row.title || row.id}</span><span className="nx-recap-task-word">{word}{row.reason ? ` · ${row.reason}` : ""}{row.contracts?.length ? ` · ${row.contracts.join(", ")}` : ""}</span></li>
            )))}
          </ul>
        </section>
      ) : null}
      {recap.review ? (
        <section className="nx-recap-group" aria-label="Plan limits used and risks"><h4>Plan limits used</h4>
          <ul className="nx-recap-list is-plain">{recap.review.limitsUsed.map(line => <li key={line}><span className="nx-recap-task-word">{line}</span></li>)}</ul>
          {recap.review.risks.length ? <><h4>Risks</h4><ul className="nx-recap-list is-plain">{recap.review.risks.map(line => <li key={line}><StatusDot tone="gold" /><span className="nx-recap-task-word">{line}</span></li>)}</ul></> : null}
        </section>
      ) : null}
      <footer className="nx-recap-foot">
        <button type="button" className="nx-link" onClick={() => os.showPane("mission", "nightshift")}>Open the list</button>
        <span>Read from saved receipts and each run's own transcript; no model wrote this.</span>
      </footer>
    </section>
  );
}
