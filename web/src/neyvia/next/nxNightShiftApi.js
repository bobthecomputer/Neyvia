import { useCallback, useEffect, useRef, useState } from "react";

import { callNx } from "./nxApi.js";
import { useOs } from "./nxOsStore.js";
import { local } from "./nxPrimitives.jsx";
import { MIN_RELOAD_MS, forgetReads, isNightShiftRead, reloadDelay, sharedRead } from "./nxNightShiftReads.js";

// Night Shift over the generic backend command (plan 15 T10 contract):
// nightshift_<action>_command, the same call on the desktop (Tauri IPC) and in
// a browser (owner-authenticated HTTP). Actions: tasks, create, import, tick,
// start, stop, block, resources, summary, begin. The backend reads tasks,
// summary and an empty resources call as reads; everything else writes.
//
// Reads are shared (nxNightShiftReads, 15 Oct): every panel on screen gets one in-flight request per command
// and the same answer for a few seconds; a write forgets the cache so the next read is fresh.

// Under `vite dev` with ?fixtures=1&away=<scene> a made-up list answers instead, with the same shapes (nxAwayFixture).
const fixtures = () => import.meta.env?.DEV === true && /[?&]fixtures=1/.test(globalThis.location?.search || "") && /[?&]away=/.test(globalThis.location?.search || "");
// The guard stands in front of the import itself: only then does the build see that the made-up data is never used.
const rawCall = async (action, payload) => (import.meta.env?.DEV && fixtures() ? (await import("./nxAwayFixture.js")).fixtureNightCall(action, payload) : callNx(`nightshift_${action}_command`, payload));

export function nightshift(action, payload = {}, options = {}) {
  if (isNightShiftRead(action, payload)) return sharedRead(rawCall, action, payload, options);
  return rawCall(action, payload).then(value => { forgetReads(); return value; }, error => { forgetReads(); throw error; });
}

const RUNNING_TICK_MS = MIN_RELOAD_MS;

// The last list read, kept for this page: opening the screen again paints it at once and refreshes behind it.
let known = null;

/** The list as it was when Neyvia was last open, so the first visit paints it too. Whole tasks or nothing: a task opened
    from it must never lose words. Teams' own tasks stay out; they are read with the rest. */
const KEPT = "work.list";
let kept = "";
export const lastList = () => local.get(KEPT, null);
function remember({ tasks = [], counts = {} }, policy) {
  const text = JSON.stringify({ summary: { tasks: tasks.filter(task => !task.missionId), counts }, policy });
  if (text !== kept && text.length < 60000) { kept = text; local.set(KEPT, JSON.parse(text)); }
}

/**
 * The saved board as the morning card sees it (summary: tasks with their
 * effective reasons, evidence links, measured time and tokens) plus the
 * budget policy. Re-read after Night Shift events and after reconnects, no
 * faster than every MIN_RELOAD_MS while visible and never while the tab is
 * hidden (a hidden tab reloads once it is shown again); persisted state is
 * the truth, events only say "look again".
 */
export function useNightShift(active = true) {
  const tasks = useOs(state => state.nightshift);
  const meta = useOs(state => state.nightshiftMeta);
  const bus = useOs(state => state.bus.state);
  const [state, setState] = useState(() => known || { status: "loading", summary: null, policy: null, error: "" });
  const alive = useRef(true);
  const timer = useRef(0);
  const loadedAt = useRef(0);
  const dirty = useRef(false);

  const load = useCallback(async ({ force = false } = {}) => {
    try {
      const [summary, policy] = await Promise.all([nightshift("summary", {}, { force }), nightshift("resources", {}, { force })]);
      loadedAt.current = Date.now();
      dirty.current = false;
      known = { status: "ready", summary, policy, error: "" };
      if (summary) remember(summary, policy);
      if (alive.current) setState(known);
    } catch (error) {
      if (!alive.current) return;
      const offline = error?.code === "network" || error?.status === 401 || error?.status === 403 || /unknown command|not allowed/i.test(error?.message || "");
      setState(current => ({ ...current, status: current.summary ? "ready" : offline ? "offline" : "error", error: error?.message || "Night Shift could not be read." }));
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; clearTimeout(timer.current); };
  }, []);

  // Coalesce bursts of task events (a tick releases several dependents at once) and pace them: the first read is
  // immediate, later ones wait until MIN_RELOAD_MS after the last load. A hidden tab only marks the board dirty.
  useEffect(() => {
    if (!active) return undefined;
    clearTimeout(timer.current);
    if (typeof document !== "undefined" && document.hidden && loadedAt.current) { dirty.current = true; return undefined; }
    timer.current = setTimeout(() => void load(), reloadDelay(loadedAt.current, Date.now()));
    return () => clearTimeout(timer.current);
  }, [active, load, tasks, meta.rev, bus]);

  useEffect(() => {
    if (!active || typeof document === "undefined") return undefined;
    const shown = () => { if (!document.hidden && dirty.current) void load(); };
    document.addEventListener("visibilitychange", shown);
    return () => document.removeEventListener("visibilitychange", shown);
  }, [active, load]);

  const running = Boolean(state.summary?.counts?.running);
  useEffect(() => {
    if (!active || !running) return undefined;
    const interval = setInterval(() => { if (!document.hidden) void load(); }, RUNNING_TICK_MS);
    return () => clearInterval(interval);
  }, [active, running, load]);

  return { ...state, refresh: () => load({ force: true }) };
}
