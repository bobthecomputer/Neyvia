import { useEffect, useSyncExternalStore } from "react";

import { callNx } from "./nxApi.js";
import { dangerSnapshot, updateDanger, watchDanger } from "./nxDangerState.js";

// Danger mode: one switch on the PC service (neyvia_danger_mode_command,
// payload {} reads, {enabled} sets; answers {enabled, changedAt}). Off by
// default. It lives in the permission menu under a chat's message box
// (NxPermissionPicker.jsx): turning it on asks once more there; turning it
// off is one click there or in Switched on.

// The switch as the rest of the UI sees it (the chat badge, the composer's
// permission default): read once, again when the window comes back, and set
// by setDangerMode when Paul changes it.
let reading = null;
function readDanger() {
  const before = dangerSnapshot();
  reading ||= callNx("neyvia_danger_mode_command", {})
    .then(result => {
      if (dangerSnapshot() === before) updateDanger(result);
    })
    .catch(() => { /* unknown stays off: nothing is widened on a failed read */ })
    .finally(() => { reading = null; });
  return reading;
}

/** True while Danger mode is on for this PC. */
export function useDangerMode() {
  const value = useSyncExternalStore(watchDanger, dangerSnapshot);
  useEffect(() => {
    if (!dangerSnapshot().known) void readDanger();
    const again = () => { if (!document.hidden) void readDanger(); };
    document.addEventListener("visibilitychange", again);
    return () => document.removeEventListener("visibilitychange", again);
  }, []);
  return value.enabled;
}

/** Turn Danger mode on or off on this PC; every badge and picker follows. Throws with a plain reason on failure. */
export async function setDangerMode(enabled) {
  const result = await callNx("neyvia_danger_mode_command", { enabled: enabled === true });
  updateDanger(result);
  return result;
}
