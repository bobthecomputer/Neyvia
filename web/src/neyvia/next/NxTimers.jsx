import { DisclosureSummary } from "./NxDisclosure.jsx";
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { Timer } from "lucide-react";
import { ackTimer, callTool, subscribeTimers } from "./nxBus.js";
import { getOs, subscribeOs } from "./nxOsStore.js";
import { elementVisible } from "./nxPaneObserve.js";
import { Icon } from "./nxPrimitives.jsx";
import { timerDuration, timerReading } from "./nxTimerModel.js";
import "./nxTimers.css";

// Every start, stop and new estimate arrives as a timer.changed event, and elapsed time is counted here. The list is
// read when a screen opens and when the stream comes back, then every five minutes in case an event was lost; only
// without the stream is it asked for often. (It was asked for every 3 seconds: 152,158 saved receipts by 15 Dec.)
export const streamLive = () => getOs().bus.state === "live";
function keepRead(read, running) {
  let timer = 0, ended = false, live = streamLive(), missed = false;
  const turn = async () => {
    missed = document.hidden;
    const ok = missed || await read();
    clearTimeout(timer);
    if (!ended) timer = setTimeout(turn, !ok ? 15000 : streamLive() ? 300000 : running() ? 3000 : 30000);
  };
  const unsubscribe = subscribeOs(() => { if (live !== streamLive()) { live = !live; void turn(); } });
  const shown = () => { if (missed && !document.hidden) void turn(); };
  document.addEventListener("visibilitychange", shown);
  void turn();
  return () => { ended = true; clearTimeout(timer); unsubscribe(); document.removeEventListener("visibilitychange", shown); };
}

// One provider-neutral reading for every sidebar row, not one HTTP poll per chat.
const estimateListeners = new Set();
let chatEstimates = new Map(), estimateBus = null, estimateRevision = 0;
function shareEstimates(timers, at) {
  const next = new Map();
  for (const timer of timers) if (timer.status === 'running' && timer.sessionId && !next.has(timer.sessionId)) next.set(timer.sessionId, { timer, at });
  chatEstimates = next;
  for (const listener of estimateListeners) listener();
}
function followEstimates() {
  let alive = true, busy = false;
  estimateBus = subscribeTimers(message => {
    const timer = message.payload?.timer;
    if (!timer?.sessionId) return;
    estimateRevision++;
    const next = new Map(chatEstimates);
    if (timer.status === 'running') next.set(timer.sessionId, { timer, at: Date.now() });
    else if (next.get(timer.sessionId)?.timer.id === timer.id) next.delete(timer.sessionId);
    chatEstimates = next; // an event for one chat cannot make another chat's old reading fresh
    for (const listener of estimateListeners) listener();
  });
  const stop = keepRead(async () => {
    if (busy) return true;
    busy = true;
    const revision = estimateRevision;
    try {
      const receipt = await callTool('neyvia.timer.list', { status: 'running', limit: 100 });
      const result = receipt.schema === 'fluxio.native_tool_receipt.v1' ? receipt.result : receipt;
      if (alive && revision === estimateRevision) shareEstimates(result.timers || [], Date.now());
      return true;
    } catch { return false; /* retain the last measurement; without the stream timerReading marks it stale */ }
    finally { busy = false; }
  }, () => chatEstimates.size > 0);
  return () => { alive = false; stop(); estimateBus?.(); estimateBus = null; };
}
let stopEstimates = null;
function subscribeEstimates(listener) {
  estimateListeners.add(listener);
  if (estimateListeners.size === 1) stopEstimates = followEstimates();
  return () => { estimateListeners.delete(listener); if (!estimateListeners.size) { stopEstimates?.(); stopEstimates = null; } };
}
export function useChatEstimate(sessionId) {
  return useSyncExternalStore(subscribeEstimates, () => chatEstimates.get(sessionId) || null, () => null);
}

// The backend owns the measurement. The local tick only advances the last reading
// between refreshes; stale readings are explicitly marked as disconnected.
export function NxTimers({ sessionId = null }) {
  const [reading, setReading] = useState(null);
  const [now, setNow] = useState(Date.now());
  const pending = useRef(new Map());
  const nodes = useRef(new Map());
  const revision = useRef(0);
  useEffect(() => subscribeTimers(message => {
    const timer = message.payload?.timer;
    if (!timer?.id) return;
    if (sessionId && timer.sessionId !== sessionId) return;
    revision.current += 1;
    pending.current.set(String(message.id), timer);
    setReading(current => ({ at: Date.now(), timers: [
      ...(current?.timers || []).filter(row => row.id !== timer.id).map(row => ({ ...row,
        elapsedSeconds: row.elapsedSeconds + (row.status === 'running' && (streamLive() || Date.now() - current.at <= 10000) ? Math.max(0, Date.now() - current.at) / 1000 : 0) })),
      ...((sessionId || timer.status === 'running') ? [timer] : []),
    ] }));
  }), [sessionId]);
  useLayoutEffect(() => {
    for (const [id, timer] of pending.current) {
      const node = nodes.current.get(timer.id);
      if (sessionId || timer.status === 'running') {
        if (!elementVisible(node) || !node.textContent.includes(timer.label) || node.dataset.timerStatus !== timer.status) continue;
      } else if (node?.isConnected) continue;
      pending.current.delete(id);
      void ackTimer({ id, ok: true }).catch(() => {});
    }
  }, [reading]);
  useEffect(() => {
    let alive = true, busy = false;
    const stop = keepRead(async () => {
      if (busy) return true;
      busy = true;
      const startedRevision = revision.current;
      try {
        const receipt = await callTool("neyvia.timer.list", { status: sessionId ? "all" : "running", limit: 100, ...(sessionId ? { chatId: sessionId } : {}) });
        const result = receipt.schema === "fluxio.native_tool_receipt.v1" ? receipt.result : receipt;
        if (alive && startedRevision === revision.current) setReading({ timers: result.timers || [], at: Date.now() });
        return true;
      } catch {
        if (alive) setReading(null);
        return false;
      } finally { busy = false; }
    }, () => timersRunning.current);
    return () => { alive = false; stop(); };
  }, [sessionId]);
  const timersRunning = useRef(false);
  timersRunning.current = Boolean(reading?.timers?.some(row => row.status === 'running'));
  useEffect(() => {
    if (!timersRunning.current) return undefined;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, [Boolean(reading?.timers?.some(row => row.status === 'running'))]);
  if (!reading) return null;
  // In a chat only a running clock earns a row; once it stops, the turn's own "Finished in" line already says how long it took.
  const rows = sessionId ? reading.timers.filter(row => row.status === 'running') : reading.timers;
  const timers = rows.map(timer => {
    const state = timerReading(timer, now, reading.at, streamLive());
    const body = <><span className={`nx-estimate-clock${state.running && !state.stale ? " is-ticking" : ""}`} aria-hidden="true"><Icon as={Timer} size={sessionId ? 17 : 12} /></span>
      <span className="nx-estimate-text"><strong>{timer.label}</strong><span>{state.text}</span>{sessionId && state.note ? <small>{state.note}</small> : null}</span></>;
    const props = { ref: node => { if (node) nodes.current.set(timer.id, node); else nodes.current.delete(timer.id); },
      "data-timer-id": timer.id, "data-timer-status": timer.status, "data-overdue": state.overdue || undefined,
      className: sessionId ? "nx-chat-estimate" : "nx-ind is-static nx-timer",
      "aria-label": `Timer ${timer.label}: ${state.text}`, title: `${timerDuration(state.elapsed)} so far, ${timer.clockBasis}` };
    if (!sessionId) return <span key={timer.id} {...props}>{body}</span>;
    return <details key={timer.id} {...props}><DisclosureSummary>{body}</DisclosureSummary><div className="nx-estimate-details">
      <span>{timer.completion?.reason || `Now: ${timer.phase || 'working'}`}</span>
      {timer.originalTargetSeconds != null ? <span>First estimate: {timerDuration(timer.originalTargetSeconds)}</span> : null}
      {(timer.revisions || []).map(row => <p key={row.id}>{row.reason}, now {timerDuration(row.remainingSeconds)} left</p>)}
      {(timer.laps || []).map(row => <p key={row.id}>{row.label}, {timerDuration(row.intervalSeconds)}</p>)}
      {timer.review?.reason ? <p>{timer.review.reason}</p> : null}
    </div></details>;
  });
  return sessionId && timers.length ? <section className="nx-chat-estimates" aria-label="Chat time estimates">{timers}</section> : timers;
}
