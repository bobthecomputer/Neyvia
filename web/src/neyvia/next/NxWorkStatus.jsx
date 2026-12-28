import { useEffect, useState, useSyncExternalStore } from "react";
import { MODEL_UNKNOWN, liveWork } from "./nxLiveWorkModel.js";
import { useNx, loadList } from "./nxStore.js";
import { Spinner, StatusDot, local } from "./nxPrimitives.jsx";
import "./nxWorkStatus.css";

let clock = Date.now(), timer = null;
const listeners = new Set();
function subscribe(listener) {
  listeners.add(listener);
  if (!timer) timer = setInterval(() => {
    clock = Date.now();
    for (const changed of listeners) changed();
    if (!document.hidden && clock - lastRead > 20000) { lastRead = clock; void loadList(); }
  }, 5000);
  return () => { listeners.delete(listener); if (!listeners.size) { clearInterval(timer); timer = null; } };
}
let lastRead = 0;
// Only a chat that is doing something can go out of date, so a chat at rest is not redrawn every five seconds.
const RESTING = new Set(["idle", "done", "completed", "failed", "error", "stopped", "interrupted", "cancelled", "canceled"]);

export function useWorkStatus(session, next = null) {
  const run = useNx(state => state.runs[session?.id]);
  const thread = useNx(state => state.listThreads[session?.id]);
  const resting = RESTING.has(session?.status || "idle") && (!run?.state || RESTING.has(run.state));
  const now = useSyncExternalStore(subscribe, () => resting ? 0 : clock);
  const [, settingsChanged] = useState(0);
  useEffect(() => {
    const changed = () => settingsChanged(value => value + 1);
    window.addEventListener("nx:chat-settings", changed);
    return () => window.removeEventListener("nx:chat-settings", changed);
  }, []);
  const choice = next || local.get(`choice.${session?.id}`, {});
  return liveWork(session, run, thread, { now: Math.max(now, Date.now()), next: choice });
}

/** `quiet`: a chat at rest says nothing; only news (working, waiting, stopped, an error) takes the space. */
export function WorkStatus({ session, next = null, models = false, quiet = false, className = "" }) {
  const reading = useWorkStatus(session, next);
  if (quiet && ["Idle", "Done"].includes(reading.label)) return null;
  return <span className={`nx-work-status is-${reading.tone} ${className}`} data-work-state={reading.kind} title={reading.detail}>
    <span className="nx-work-reading">{reading.moving ? <Spinner size={10} /> : <StatusDot tone={reading.tone} />}<span>{reading.label}</span></span>
    {/* One line when the next turn uses the same settings; nothing when the app reports neither (12 Nov). */}
    {models && !(reading.current === MODEL_UNKNOWN && reading.next === MODEL_UNKNOWN) ? <span className="nx-work-models">
      {reading.current === reading.next ? <span>{reading.current}</span> : <>
        {reading.current !== MODEL_UNKNOWN ? <span>{reading.active ? "Now" : "Last"}: {reading.current}</span> : null}
        <span>Next: {reading.next}</span></>}
    </span> : null}
  </span>;
}
