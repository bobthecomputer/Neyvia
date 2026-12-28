import { useEffect, useRef, useState } from "react";

import { backendUrl } from "./nxPanesApi.js";

// Changes to open artifacts, pushed by the PC (GET /api/ui/panes/artifacts, src/grant_agent/neyvia_panes.py
// stream_artifacts). Every artifact pane on screen shares one stream: the browser keeps only a few connections per
// address, so one per pane would starve the rest of the app. The stream sends each file's current version when
// it opens and a new one each time the file changes and holds still; when the set of watched files changes it
// reopens (a few ms). While the stream is down (a PC service from before it, a dropped connection) `up` is false
// and the pane falls back to asking on a timer.

const REOPEN_MS = 30;
const RETRY_MS = [1000, 2000, 5000, 15000, 30000];
const listeners = new Map(); // path -> Set<(frame) => void>
const statusListeners = new Set();
let source = null;
let up = false;
let reopenTimer = 0;
let retryTimer = 0;
let failures = 0;
const latest = new Map(); // path -> last frame, so a pane that joins an open stream hears the current version

function setUp(next) {
  if (up === next) return;
  up = next;
  for (const listener of statusListeners) listener(up);
}

function close(keepStatus = false) {
  if (source) { source.onopen = source.onmessage = source.onerror = null; source.close(); }
  source = null;
  if (!keepStatus) setUp(false);
}

function open() {
  reopenTimer = 0;
  clearTimeout(retryTimer);
  retryTimer = 0;
  // Reopening for a changed set of files is not an outage: the panes keep waiting for pushes instead of polling.
  close(up);
  const paths = [...listeners.keys()];
  if (!paths.length || typeof EventSource !== "function") { setUp(false); return; }
  const query = paths.map(path => `path=${encodeURIComponent(path)}`).join("&");
  const stream = new EventSource(backendUrl(`/api/ui/panes/artifacts?${query}`), { withCredentials: true });
  source = stream;
  stream.onopen = () => { failures = 0; setUp(true); };
  stream.onmessage = event => {
    let frame;
    try { frame = JSON.parse(event.data); } catch { return; }
    if (!frame?.path) return;
    latest.set(frame.path, frame);
    for (const listener of listeners.get(frame.path) || []) listener(frame);
  };
  stream.onerror = () => {
    // The browser retries a dropped stream by itself, but not one the service refused (an older PC service
    // answers 404); either way the panes poll meanwhile and the stream is tried again, more slowly each time.
    if (source !== stream) return;
    close();
    retryTimer = setTimeout(open, RETRY_MS[Math.min(failures++, RETRY_MS.length - 1)]);
  };
}

function reopenSoon() {
  clearTimeout(reopenTimer);
  reopenTimer = setTimeout(open, REOPEN_MS);
}

/** Hear `path`'s pushed versions until the returned function is called. */
export function watchArtifact(path, onFrame) {
  let set = listeners.get(path);
  const added = !set;
  if (!set) { set = new Set(); listeners.set(path, set); }
  set.add(onFrame);
  if (added) reopenSoon();
  else if (latest.has(path) && up) onFrame(latest.get(path));
  return () => {
    set.delete(onFrame);
    if (set.size) return;
    listeners.delete(path);
    latest.delete(path);
    if (listeners.size) reopenSoon();
    else { clearTimeout(reopenTimer); clearTimeout(retryTimer); reopenTimer = retryTimer = 0; failures = 0; close(); }
  };
}

/**
 * Pushed versions of `path` while `active` (the pane shows it and is on screen). Returns whether the stream
 * is up: while it is not, the caller asks on a timer instead.
 */
export function useArtifactPush(path, { active, onFrame }) {
  const handler = useRef(onFrame);
  handler.current = onFrame;
  const [streaming, setStreaming] = useState(false);
  useEffect(() => {
    if (!active || !path) { setStreaming(false); return undefined; }
    const status = next => setStreaming(next);
    statusListeners.add(status);
    setStreaming(up);
    const stop = watchArtifact(path, frame => handler.current?.(frame));
    return () => { statusListeners.delete(status); stop(); };
  }, [path, active]);
  return streaming;
}
