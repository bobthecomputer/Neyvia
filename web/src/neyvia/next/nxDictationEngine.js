import { useSyncExternalStore } from "react";
import { engineStatus } from "./nxDictation.js";
import { whileVisible } from "./nxVisibleStream.js";

// One observed engine state for the composer, voice commands and Settings.
let current = null;
let checkedAt = 0;
let pending = null;
let revision = 0;
let stopWatching = null;
let downSince = 0;
let lastStartedInMs = null;
const listeners = new Set();
const START_KEY = "neyvia.dictation.engineStartMs";
const CHECKING = Object.freeze({ state: "checking" });
export const warming = status => ["starting", "loading", "warming", "off"].includes(status?.state);
export const getEngineStatus = () => current;

// What the engine last answered, kept on this device: a new window shows it while its first read is on its way.
// Only for showing: decisions use getEngineStatus(), which holds only what this window has heard itself.
const LAST_KEY = "neyvia.dictation.lastStatus";
let remembered = null;
try {
  const saved = JSON.parse(localStorage.getItem(LAST_KEY) || "null");
  if (typeof saved?.state === "string") remembered = Object.freeze(saved);
} catch { /* nothing remembered */ }
export const getShownEngineStatus = () => current && current.state !== "checking" ? current : remembered;

export function publishEngineStatus(status) {
  revision++;
  if (status.state === "ready") {
    const took = downSince ? Date.now() - downSince : 0;
    downSince = 0;
    if (took > 3000) {
      lastStartedInMs = took;
      try { localStorage.setItem(START_KEY, String(took)); } catch { /* optional estimate */ }
    }
  } else if (warming(status)) downSince ||= Date.now();
  current = status;
  checkedAt = Date.now();
  if (!["checking", "unreachable"].includes(status.state)) {
    const kept = { state: status.state, ...(status.device ? { device: status.device } : {}), ...(status.languages ? { languages: status.languages } : {}) };
    if (JSON.stringify(kept) !== JSON.stringify(remembered)) {
      remembered = Object.freeze(kept);
      try { localStorage.setItem(LAST_KEY, JSON.stringify(kept)); } catch { /* shown from memory then */ }
    }
  }
  listeners.forEach(notify => notify());
  return status;
}

export async function readEngineStatus({ start = false, fresh = false, probe = false, retry = false } = {}) {
  if (!fresh && !start && !probe && !retry && current && Date.now() - checkedAt < 3000) return current;
  while (pending) {
    const request = pending;
    const result = await request.promise;
    if ((!retry || request.retry) && (!probe || request.probe) && (!start || request.start || !warming(result))) return result;
  }
  const request = { start, probe, retry };
  const observedRevision = revision;
  request.promise = engineStatus({ start, probe, retry }).then(
    // Settings may publish a newer state while this read is in flight.
    status => revision === observedRevision && typeof status?.state === "string" ? publishEngineStatus(status) : current || CHECKING,
    // A failed read says nothing about the engine. Do not replace or freshen its last observation.
    () => current || CHECKING,
  ).finally(() => { if (pending === request) pending = null; });
  pending = request;
  return request.promise;
}

function subscribe(notify) {
  listeners.add(notify);
  if (!stopWatching) {
    // Only the idle display sleeps. A take in progress waits for its own
    // engine response even when the person switches to a different app.
    let first = true;
    stopWatching = whileVisible(() => {
      const read = () => { void readEngineStatus({ fresh: true, start: first || (warming(current) && current?.state !== "off") }); };
      read();
      first = false;
      const timer = setInterval(read, 3000);
      return () => clearInterval(timer);
    });
  }
  return () => {
    listeners.delete(notify);
    if (!listeners.size) { stopWatching?.(); stopWatching = null; }
  };
}
export const useEngineStatus = () => useSyncExternalStore(subscribe, getEngineStatus, getEngineStatus);

const cancelled = () => Object.assign(new Error("Cancelled"), { name: "AbortError" });
const sleep = (ms, signal) => new Promise((resolve, reject) => {
  if (signal?.aborted) { reject(cancelled()); return; }
  const abort = () => { clearTimeout(timer); reject(cancelled()); };
  const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
  signal?.addEventListener("abort", abort, { once: true });
});

export async function waitForEngine(say, { signal, audioMs = 0, timeoutMs = 600000 } = {}) {
  const began = Date.now();
  let lostSince = 0;
  for (;;) {
    if (signal?.aborted) throw cancelled();
    if (Date.now() - began >= timeoutMs) throw new Error("The speech model still isn't ready after 10 minutes. Your recording is kept; try again.");
    const status = await readEngineStatus({ fresh: true, start: true });
    if (signal?.aborted) throw cancelled();
    if (status.state === "ready") return { ...status, startedInMs: lastStartedInMs };
    if (["checking", "unreachable"].includes(status.state)) {
      lostSince ||= Date.now();
      if (Date.now() - lostSince > 60000) throw new Error("Neyvia stopped answering while the speech model started.");
      say("Can't reach Neyvia right now. Your speech is kept while it reconnects.");
    } else if (!warming(status)) {
      throw new Error(status.error || "The speech engine couldn't start.");
    } else {
      lostSince = 0;
      const seconds = Math.round((Date.now() - began) / 1000);
      say(`The speech model is warming (${seconds} s). Your ${Math.max(1, Math.round(audioMs / 1000))} s of speech is kept and will be written when ready.`);
    }
    await sleep(1500, signal);
  }
}

export function engineLabel(status) {
  // Nothing has answered and nothing is remembered: name the button, claim nothing about the engine.
  if (!status) return "Voice";
  if (status.state === "ready") return "Voice ready";
  if (status.state === "off") return "Voice asleep";
  if (warming(status)) return "Voice warming";
  if (status.state === "disabled") return "Voice off";
  if (status.state === "browser") return "Browser speech";
  // Not installed is not a failure: the button still works through the browser's speech input (12 Nov).
  if (status.state === "missing") return "Voice not set up";
  if (status.state === "error") return "Voice failed";
  return "Voice";
}
