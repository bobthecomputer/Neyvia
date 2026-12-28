import { useCallback, useEffect, useRef, useState } from "react";
import { backendBase } from "./nxApi.js";
import { applyUiAction } from "./nxOsStore.js";

// Today's changes, scoped undo (/api/ui/changes) and the morning/evening summary (/api/ui/day-summary).
// Both are owner-only reads of records other parts already keep; see change_history.py and day_summary.py.

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function call(path, body) {
  let response;
  try {
    response = await fetch(`${base()}${path}`, body ? { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : { credentials: "include" });
  } catch { throw new Error("The PC service can't be reached."); }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result?.error || `HTTP ${response.status}`);
  return result?.data ?? result;
}

export const readToday = () => call("/api/ui/changes");
/** Demo clips recorded when a change in this chat landed (merge desk Accept, a release); see landing_clips.py. */
export const readLandingClips = sessionId => call(`/api/ui/landing-clips?${new URLSearchParams({ session: sessionId })}`);
export const landingClipUrl = name => `${base()}/api/ui/landing-clips/file?${new URLSearchParams({ name })}`;
export const changeAction = body => call("/api/ui/changes", body);
/** What still holds: claims earlier turns proved, the lines they rest on (grant_agent/prove/promises.py). */
export const readPromises = project => call(`/api/ui/prove/promises?${new URLSearchParams(project ? { project } : {})}`);
export const promiseAction = body => call("/api/ui/prove/promises", body);
export function readDaySummary({ period, notify } = {}) {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  const query = new URLSearchParams({ tz, ...(period ? { period } : {}), ...(notify ? { notify: "1" } : {}) });
  return call(`/api/ui/day-summary?${query}`);
}

/** Open the scoped undo for one change, several, or an agent's last N minutes (a stage pane; the chat stays home). */
export function openUndo(sessionId, { ids, minutes } = {}) {
  applyUiAction("pane.show", { kind: "undo", target: JSON.stringify({ s: sessionId, ...(ids?.length ? { ids } : {}), ...(minutes ? { m: minutes } : {}) }), placement: "full" });
}

/** Open the recovery of an undo that was interrupted or stopped part way: a read-only preview, restore only on request. */
export function openRecovery(sessionId, receipt) {
  applyUiAction("pane.show", { kind: "undo", target: JSON.stringify({ s: sessionId, r: receipt }), placement: "full" });
}

/** A read that keeps its last good value on screen while it reads again, and after a failed read. */
export function useRead(read, { every = 60000, deps = [], enabled = true } = {}) {
  const [state, setState] = useState({ data: null, error: "", busy: enabled });
  const live = useRef(true);
  const reload = useCallback(async () => {
    setState(current => ({ ...current, busy: true }));
    try { const data = await read(); if (live.current) setState({ data, error: "", busy: false }); }
    catch (error) { if (live.current) setState(current => ({ ...current, error: error.message, busy: false })); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => {
    live.current = true;
    if (!enabled) return () => { live.current = false; };
    void reload();
    const timer = every ? setInterval(() => { if (!document.hidden) void reload(); }, every) : null;
    return () => { live.current = false; if (timer) clearInterval(timer); };
  }, [reload, every, enabled]);
  return { ...state, reload };
}
