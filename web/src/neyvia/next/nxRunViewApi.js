import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { callNx } from "./nxApi.js";
import { OBSERVATION_MS, observationState, observedView, stillMoving } from "./nxRunViewModel.js";
import { chatRead, isFixtureId, useNx } from "./nxStore.js";
import { subscribeSummaryChanges } from "./nxSummaryCadence.js";

// One read of a chat's run view (connected_session_run_view_command) shared by every surface that shows it: the
// chat's run deck, the images after each step and the live preview pane. Read as soon as the chat's own items
// change (a step started or finished, output arrived), and otherwise every 5 s while the run works. No idle poll.
// Active reads are counted from the start of the previous read, so a read is younger than the 15 s a run view
// counts as current. Never while the window is hidden or nothing shows it; failed reads back off from 5 s to 120 s.
// The chat's own messages come first: this read waits for the chat's read under way, and one still running when its
// chat is left is given up, so it never keeps the next chat waiting for a line to the PC (17 Dec: up to 45 s).

const LIVE_MS = 5000;
const NUDGE_MS = 600; // after the chat's items change: let a burst of rows land, then read once
const RETRY_MS = 5000;
const MAX_RETRY_MS = 120000;
const views = new Map(); // sessionId -> { state, listeners:Set, timer, users, busy, again, failures, nudge }
const EMPTY = { status: "idle", view: null, error: "" };

function entry(sessionId) {
  let found = views.get(sessionId);
  if (!found) {
    found = { state: EMPTY, listeners: new Set(), timer: null, users: 0, busy: false, again: false, failures: 0, nudge: null };
    views.set(sessionId, found);
  }
  return found;
}

/** Observe a cached run view without starting background reads for every home row. */
export function useCachedRunView(sessionId) {
  const found = entry(sessionId);
  return useSyncExternalStore(listener => { found.listeners.add(listener); return () => found.listeners.delete(listener); }, () => found.state);
}

function publish(sessionId, next) {
  const found = entry(sessionId);
  found.state = next;
  for (const listener of found.listeners) listener();
}

async function read(sessionId) {
  const found = entry(sessionId);
  if (!sessionId || isFixtureId(sessionId) || !String(sessionId).startsWith("external:")) return;
  if (found.busy) { found.again = true; return; } // read once more when this one lands
  found.busy = true;
  found.startedAt = Date.now();
  clearTimeout(found.timer);
  publish(sessionId, found.state.view ? { ...found.state, updating: true } : { ...found.state, status: "loading" });
  const leaving = found.leaving = new AbortController();
  try {
    await null; // the shell starts the chat's read in the same pass as this effect, after it
    await chatRead(sessionId);
    if (leaving.signal.aborted) throw leaving.signal.reason;
    const view = await callNx("connected_session_run_view_command", { id: sessionId }, { priority: "low", signal: leaving.signal });
    found.failures = 0;
    publish(sessionId, { status: "ready", view, error: "", updating: found.again || !!found.nudge, lastSuccessAt: view.readAt ? view.readAt * 1000 : Date.now() });
  } catch (error) {
    if (leaving.signal.aborted) { publish(sessionId, found.state.view ? { ...found.state, updating: false } : EMPTY); return; }
    found.failures += 1;
    // A PC service from before the run view answers "unknown command": say so once, keep the chat as it is.
    const old = /unknown|unsupported/i.test(`${error?.code || ""} ${error?.message || ""}`);
    publish(sessionId, { ...found.state, status: "error", error: old ? "This PC's Neyvia shows sub-agents, images and the live preview after its next update." : error?.message || "The run couldn't be read." });
  } finally {
    found.busy = false;
    if (found.again && found.users) { found.again = false; void read(sessionId); } else schedule(sessionId);
  }
}

function schedule(sessionId) {
  const found = entry(sessionId);
  clearTimeout(found.timer);
  if (!found.users || (!stillMoving(found.state.view) && !found.failures)) return;
  const every = LIVE_MS;
  const wait = found.failures ? Math.min(MAX_RETRY_MS, RETRY_MS * 2 ** (found.failures - 1)) : Math.max(500, every - (Date.now() - (found.startedAt || 0)));
  found.timer = setTimeout(() => { if (typeof document !== "undefined" && document.hidden) schedule(sessionId); else void read(sessionId); }, wait);
}

/** Read again now (a turn ended, a new step streamed in). */
export function refreshRunView(sessionId) { if (sessionId && entry(sessionId).users) void read(sessionId); }

/** Read soon: the chat's items changed. Bursts of rows become one read. */
function nudge(sessionId) {
  const found = views.get(sessionId);
  if (!found?.users || found.nudge) return;
  publish(sessionId, { ...found.state, updating: true });
  found.nudge = setTimeout(() => { found.nudge = null; if (!document.hidden) void read(sessionId); }, NUDGE_MS);
}
subscribeSummaryChanges(nudge);

/** What changes when a step starts, ends or a new row arrives (not every streamed character). */
const itemsMark = items => {
  const last = items?.at?.(-1);
  return last ? `${items.length}:${last.id}:${last.data?.status || ""}` : "";
};
/** The chat's run view, kept fresh while this component shows it. `working` reads sooner when the chat starts working. */
export function useRunView(sessionId, { working = false } = {}) {
  const found = sessionId ? entry(sessionId) : null;
  const state = useSyncExternalStore(
    listener => { if (!found) return () => {}; found.listeners.add(listener); return () => found.listeners.delete(listener); },
    () => (found ? found.state : EMPTY),
  );
  useEffect(() => {
    if (!sessionId) return undefined;
    const mine = entry(sessionId);
    mine.users += 1;
    if (mine.users === 1 || mine.state.status === "idle") void read(sessionId);
    const onVisible = () => { if (!document.hidden) void read(sessionId); };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      mine.users -= 1;
      if (!mine.users) { clearTimeout(mine.timer); clearTimeout(mine.nudge); mine.nudge = null; mine.leaving?.abort(); }
    };
  }, [sessionId]);
  // A run that starts working is read at once, not at the next idle tick.
  useEffect(() => { if (sessionId && working && entry(sessionId).state.view && !entry(sessionId).state.view.working) refreshRunView(sessionId); }, [sessionId, working]);
  // The chat's own rows arrive live (event stream): a change there is read at once, not at the next tick.
  const mark = useNx(state => (sessionId ? itemsMark(state.threads[sessionId]?.items) : ""));
  const seenMark = useRef(null);
  useEffect(() => {
    const first = seenMark.current === null || seenMark.current.sessionId !== sessionId;
    seenMark.current = { sessionId, mark };
    if (sessionId && mark && !first) nudge(sessionId); // the first mark is the read on mount
  }, [sessionId, mark]);
  // Re-render only when the observation's freshness flips (it expires OBSERVATION_MS after the last read), not every second.
  const [now, setNow] = useState(Date.now);
  const lastSuccessAt = state.lastSuccessAt;
  useEffect(() => {
    if (!lastSuccessAt) return undefined;
    const wait = lastSuccessAt + OBSERVATION_MS + 20 - Date.now();
    if (wait <= 0) { setNow(Date.now()); return undefined; }
    const timer = setTimeout(() => setNow(Date.now()), wait);
    return () => clearTimeout(timer);
  }, [lastSuccessAt, state.status]);
  const freshness = observationState(state, Math.max(now, Date.now()));
  return { ...state, ...freshness, view: observedView(state.view, freshness.stale) };
}
