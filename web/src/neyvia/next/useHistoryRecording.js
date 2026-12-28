import { useEffect, useState } from "react";
import { listRuns, readTimeline } from "./agentview/nxAgentViewApi.js";
import { belongsToChat } from "./nxHistoryModel.js";
import { useNx } from './nxStore.js';
import { refreshClock, subscribeSummaryChanges } from './nxSummaryCadence.js';

const recordings = new Map();

export function useHistoryRecording(sessionId) {
  const working = useNx(current => ['running', 'queued'].includes(current.runs[sessionId]?.state) || current.sessions[sessionId]?.status === 'working');
  const [state, setState] = useState(() => recordings.get(sessionId) || { runs: [], run: null, data: null, error: "", loading: true });
  const [selected, select] = useState("");
  useEffect(() => {
    let alive = true;
    setState(recordings.get(sessionId) || { runs: [], run: null, data: null, error: "", loading: true });
    const load = async () => {
      try {
        const { runs = [] } = await listRuns();
        const own = runs.filter(run => belongsToChat(run, sessionId)).sort((a, b) => Date.parse(b.lastAt || b.startedAt) - Date.parse(a.lastAt || a.startedAt));
        const run = own.find(row => row.key === selected) || own[0] || null;
        const data = run ? await readTimeline(run.key) : null;
        const next = { runs: own, run, data, error: "", loading: false };
        if (alive) { recordings.set(sessionId, next); setState(next); }
      } catch (failure) { if (alive) setState(current => ({ ...current, loading: false, error: failure.message || "Recorded pictures could not be read. Your chat history is still available." })); }
    };
    const clock = refreshClock(load);
    clock.setActive(working);
    clock.nudge();
    const unsubscribe = subscribeSummaryChanges(id => { if (id === sessionId) clock.nudge(); });
    const visible = () => { if (!document.hidden) clock.nudge(); };
    document.addEventListener('visibilitychange', visible);
    return () => { alive = false; clock.stop(); unsubscribe(); document.removeEventListener('visibilitychange', visible); };
  }, [sessionId, selected, working]);
  return { ...state, select };
}
