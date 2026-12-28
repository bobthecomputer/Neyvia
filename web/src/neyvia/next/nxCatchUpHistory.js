import { useEffect, useRef, useState } from "react";
import { loadEarlier, followThread, useNx } from "./nxStore.js";
import { refreshClock, subscribeSummaryChanges } from "./nxSummaryCadence.js";
import { catchUpWindow } from './nxSummarySignals.js';

// Load the requested hour through the same paged history path as the thread.
// Stop on a failed page instead of spinning or silently calling a partial hour complete.
export function useCatchUpHistory(sessionId, enabled = true) {
  const thread = useNx(state => state.threads[sessionId]);
  const working = useNx(state => ['running', 'queued'].includes(state.runs[sessionId]?.state) || state.sessions[sessionId]?.status === 'working');
  const visit = useRef({ sessionId, enabled, start: null, end: null, tried: null });
  const [attempt, refresh] = useState(0);
  if (visit.current.sessionId !== sessionId || (enabled && !visit.current.enabled)) visit.current = { sessionId, enabled, start: null, end: null, tried: null };
  visit.current.enabled = enabled;
  const items = thread?.items || [];
  const times = items.filter(row => !row.optimistic).map(row => Date.parse(row.at)).filter(Number.isFinite);
  Object.assign(visit.current, catchUpWindow(visit.current, items));
  const end = visit.current.end;
  const oldest = times.length ? Math.min(...times) : Infinity;
  const key = items[0]?.id;
  const needsEarlier = Boolean(enabled && thread?.hasEarlier && (end == null || oldest > visit.current.start));
  const failed = needsEarlier && !thread?.loadingEarlier && visit.current.tried === key;
  useEffect(() => {
    if (!needsEarlier || thread?.loadingEarlier || visit.current.tried === key) return;
    visit.current.tried = key;
    void loadEarlier(sessionId).finally(() => refresh(value => value + 1));
  }, [sessionId, needsEarlier, thread?.loadingEarlier, key, attempt]);
  useEffect(() => {
    if (!enabled || !sessionId) return undefined;
    const clock = refreshClock(() => followThread(sessionId));
    clock.setActive(working);
    const wake = () => { if (!document.hidden) clock.nudge(); };
    const unsubscribe = subscribeSummaryChanges((id, event) => {
      if (id === sessionId && ['session.updated', 'run.state'].includes(event.type)) clock.nudge();
    });
    document.addEventListener('visibilitychange', wake);
    clock.nudge();
    return () => { clock.stop(); unsubscribe(); document.removeEventListener('visibilitychange', wake); };
  }, [sessionId, enabled, working]);
  return { end, start: visit.current.start, loading: needsEarlier && !failed, failed, retry: () => { visit.current.tried = null; refresh(value => value + 1); } };
}
