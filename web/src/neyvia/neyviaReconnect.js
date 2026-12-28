// The window must never be blank. The startup splash (index.html) leaves 6 s after the app mounts, and the
// workspace shell is a separate chunk fetched from the PC service. Right after a release switch the service is
// down or slow for about a minute, so that chunk arrived late or never and the window stayed empty. This file
// covers that gap without React: a visible "opening" screen while code is on its way, and "Reconnecting to your
// PC…" with automatic retry and backoff when it can't be fetched. It reloads once the service answers again.

import { reloadByItself } from "./next/nxRecoveryPosition.js";

const DELAYS_MS = [1000, 2000, 4000, 8000, 15000];
const STATE_KEY = "neyvia.reconnect.v1";
const STALL_MS = 30000; // code still on its way after this long: treat the service as unreachable
const HOST_ID = "neyvia-reconnect";

/** A failure to fetch code or reach the service, as opposed to a bug in the UI itself. */
export function isUnreachableError(error) {
  const text = String(error?.message || error || "");
  return /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Unable to preload CSS|Failed to fetch|NetworkError|Load failed|ChunkLoadError|Loading chunk .* failed|Loading CSS chunk/i.test(text);
}

/** Wait before retry `attempt` (1-based): 1 s, 2 s, 4 s, 8 s, then every 15 s. */
export function reconnectDelay(attempt) {
  return DELAYS_MS[Math.min(Math.max(1, attempt), DELAYS_MS.length) - 1];
}

/**
 * The retry loop, free of the page: waits, asks whether the service answers, reloads when it does.
 * Returns a stop function. `onState` sees {attempt, waitMs, phase: "waiting" | "checking" | "reloading"}.
 */
export function runReconnect({ probe, reload, onState = () => {}, startAttempt = 1, now = () => Date.now(), setTimer = setTimeout, clearTimer = clearTimeout }) {
  let attempt = startAttempt;
  let timer = 0;
  let stopped = false;
  let tick = 0;
  const step = () => {
    if (stopped) return;
    const waitMs = reconnectDelay(attempt);
    const until = now() + waitMs;
    const countdown = () => {
      if (stopped) return;
      const left = Math.max(0, until - now());
      onState({ attempt, waitMs: left, phase: "waiting" });
      if (left > 0) { tick = setTimer(countdown, Math.min(1000, left)); return; }
      onState({ attempt, waitMs: 0, phase: "checking" });
      Promise.resolve().then(probe).catch(() => false).then(reachable => {
        if (stopped) return;
        if (reachable) { stopped = true; onState({ attempt, waitMs: 0, phase: "reloading" }); reload(attempt); return; }
        attempt += 1;
        timer = setTimer(step, 0);
      });
    };
    countdown();
  };
  step();
  return {
    stop() { stopped = true; clearTimer(timer); clearTimer(tick); },
    now() { if (stopped) return; clearTimer(timer); clearTimer(tick); stopped = true; onState({ attempt, waitMs: 0, phase: "checking" }); Promise.resolve().then(probe).catch(() => false).then(ok => { onState({ attempt, waitMs: 0, phase: "reloading" }); reload(attempt, ok); }); },
  };
}

function readState() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(STATE_KEY) || "null");
    // A failure long ago starts a fresh series.
    if (saved && Date.now() - Number(saved.at || 0) < 5 * 60 * 1000) return saved;
  } catch { /* storage can be unavailable */ }
  return { attempt: 0, at: 0 };
}

function writeState(attempt) {
  try { sessionStorage.setItem(STATE_KEY, JSON.stringify({ attempt, at: Date.now() })); } catch { /* storage can be unavailable */ }
}

/** The workspace opened: the next failure starts again from a short wait. */
export function clearReconnectState() {
  try { sessionStorage.removeItem(STATE_KEY); } catch { /* storage can be unavailable */ }
}

/** Where this page's code comes from: the PC service in the desktop app, otherwise this page's own server. */
function serviceBase() {
  const w = globalThis.window;
  const value = [w?.__NEYVIA_UI_SOURCE__, w?.__NEYVIA_UI_SERVICE__].find(item => typeof item === "string" && item.startsWith("http"));
  try { return value ? new URL(value).origin : w.location.origin; } catch { return ""; }
}

/** Any answer below 500 means the service is up and serving files again. */
async function probeService() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 4000);
  try {
    const response = await fetch(`${serviceBase()}/desktop-entry.json?probe=${Date.now()}`, { cache: "no-store", credentials: "omit", signal: controller.signal });
    return response.status < 500;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function scheme() {
  try {
    if (localStorage.getItem("neyvia.ui.next") === "0") return "dark";
    const theme = JSON.parse(localStorage.getItem("nx.os.theme") || "null");
    return ["dark", "sunset", "night", "terminal", "paper", "star", "ember"].includes(theme) ? theme : "light"; // nothing saved: Neyvia opens in Morning
  } catch { return "light"; }
}

const STYLE = `
#${HOST_ID}{--nr-bg:#143225;--nr-text:#f2f0e7;--nr-muted:#c5d0c2;--nr-accent:#6fbf8a;--nr-line:rgba(237,242,234,.14);position:fixed;inset:0;z-index:2147482000;display:grid;place-items:center;padding:32px 16px;box-sizing:border-box;background:var(--nr-bg);color:var(--nr-text);font:15px/1.55 "Geist","Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;overflow:auto}
#${HOST_ID}[data-scheme="light"]{--nr-bg:#f5f1e6;--nr-text:#17221a;--nr-muted:#465143;--nr-accent:#2f7d4f;--nr-line:rgba(27,33,28,.16)}
#${HOST_ID}[data-scheme="night"]{--nr-bg:#05141a;--nr-text:#e2f1ef;--nr-muted:#7a9ca0;--nr-accent:#36d0a8}
#${HOST_ID}[data-scheme="sunset"]{--nr-bg:#141020;--nr-text:#fbf1ea;--nr-muted:#a99cb4;--nr-accent:#ff9a5e}
#${HOST_ID}[data-scheme="terminal"]{--nr-bg:#040906;--nr-text:#c8f7d6;--nr-muted:#78c28f;--nr-accent:#34e07a}
#${HOST_ID}[data-scheme="paper"]{--nr-bg:#f4f3ee;--nr-text:#15171c;--nr-muted:#4b4f58;--nr-accent:#23408e;--nr-line:rgba(21,23,28,.16)}
#${HOST_ID}[data-scheme="star"]{--nr-bg:#0b1120;--nr-text:#eef2fb;--nr-muted:#a7b3ca;--nr-accent:#7aa3ff}
#${HOST_ID}[data-scheme="ember"]{--nr-bg:#15100d;--nr-text:#f6ece3;--nr-muted:#b19f92;--nr-accent:#e8573d}
#${HOST_ID} .nr-body{width:min(100%,420px);display:grid;justify-items:center;gap:10px;text-align:center}
#${HOST_ID} .nr-mark{width:56px;height:56px;margin-bottom:6px}
#${HOST_ID} h1{margin:0;font-size:19px;font-weight:600;letter-spacing:-.01em}
#${HOST_ID} p{margin:0;color:var(--nr-muted);max-width:38ch}
#${HOST_ID} .nr-status{font-size:13.5px;font-variant-numeric:tabular-nums;min-height:1.55em}
#${HOST_ID} .nr-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--nr-accent);margin-right:8px;vertical-align:1px}
#${HOST_ID} button{margin-top:10px;border:0;border-radius:999px;padding:9px 18px;background:var(--nr-text);color:var(--nr-bg);font:inherit;font-size:14px;font-weight:500;cursor:pointer}
#${HOST_ID} button:focus-visible{outline:3px solid var(--nr-accent);outline-offset:3px}
#${HOST_ID} details{margin-top:14px;width:100%;text-align:left;border-top:1px solid var(--nr-line);padding-top:10px;color:var(--nr-muted);font-size:13px}
#${HOST_ID} summary{cursor:pointer}
#${HOST_ID} code{display:block;margin-top:8px;white-space:pre-wrap;overflow-wrap:anywhere;font:12.5px/1.5 ui-monospace,"Cascadia Mono",Consolas,monospace;color:var(--nr-text)}
@media (prefers-reduced-motion:no-preference){#${HOST_ID} .nr-dot{animation:nr-pulse 1.6s ease-in-out infinite}}
@keyframes nr-pulse{50%{opacity:.25}}
`;

let host = null;
let loop = null;
let stallTimer = 0;
let waiters = 0;
let stalled = false; // reconnecting only because code was slow: its late arrival ends the screen

function endReconnect() {
  clearTimeout(stallTimer);
  loop?.stop();
  loop = null;
  stalled = false;
  host?.remove();
  host = null;
}

function ensureHost() {
  if (host?.isConnected) return host;
  if (!document.getElementById(`${HOST_ID}-style`)) {
    const style = document.createElement("style");
    style.id = `${HOST_ID}-style`;
    style.textContent = STYLE;
    document.head.appendChild(style);
  }
  host = document.createElement("main");
  host.id = HOST_ID;
  host.dataset.scheme = scheme();
  host.innerHTML = `<div class="nr-body"><img class="nr-mark" src="./icons/neyvia-mark.svg" width="56" height="56" alt="" /><h1></h1><p class="nr-lead"></p><p class="nr-status" role="status" aria-live="polite"></p><button type="button" hidden>Retry now</button><details hidden><summary>What went wrong</summary><code></code></details></div>`;
  host.querySelector("img").addEventListener("error", event => { event.currentTarget.hidden = true; });
  document.body.appendChild(host);
  return host;
}

function describe(state) {
  if (state.phase === "checking") return "Checking whether your PC answers…";
  if (state.phase === "reloading") return "Your PC answered. Opening your workspace…";
  const seconds = Math.ceil(state.waitMs / 1000);
  return `Trying again in ${seconds} s · attempt ${state.attempt}`;
}

/** "Reconnecting to your PC…" over everything, retrying with backoff until the service answers, then a reload. */
export function showReconnect(error, { stall = false } = {}) {
  if (typeof document === "undefined") return;
  clearTimeout(stallTimer);
  stalled = stall && (stalled || !loop);
  globalThis.window?.__neyviaBoot?.ready?.(true); // the splash would cover this screen
  const screen = ensureHost();
  screen.dataset.mode = "reconnecting";
  screen.querySelector("h1").textContent = "Reconnecting to your PC…";
  screen.querySelector(".nr-lead").textContent = "Neyvia on your PC is restarting or still starting up. This window reconnects by itself.";
  const status = screen.querySelector(".nr-status");
  const details = screen.querySelector("details");
  const text = error ? String(error?.stack || error?.message || error).slice(0, 1200) : "";
  details.hidden = !text;
  details.querySelector("code").textContent = text;
  const button = screen.querySelector("button");
  button.hidden = false;
  if (loop) return; // already retrying: keep the running countdown
  const saved = readState();
  loop = runReconnect({
    probe: probeService,
    startAttempt: saved.attempt + 1,
    onState: state => {
      writeState(state.attempt);
      status.innerHTML = "";
      const dot = document.createElement("span");
      dot.className = "nr-dot";
      status.append(dot, describe(state));
    },
    reload: () => { if (!reloadByItself("part", window, document)) endReconnect(); },
  });
  button.onclick = () => loop?.now();
}

/**
 * Code for the screen is on its way: keep a visible "Opening your workspace" under the splash, and switch to
 * reconnecting if it takes longer than a working service ever needs. Returns a function for when it arrived.
 */
export function showBootWait() {
  if (typeof document === "undefined") return () => {};
  waiters += 1;
  const screen = ensureHost();
  if (screen.dataset.mode !== "reconnecting") {
    screen.dataset.mode = "opening";
    screen.querySelector("h1").textContent = "Opening your workspace";
    screen.querySelector(".nr-lead").textContent = "Loading Neyvia from your PC…";
    clearTimeout(stallTimer);
    stallTimer = setTimeout(() => showReconnect(new Error(`The workspace code did not arrive within ${STALL_MS / 1000} s.`), { stall: true }), STALL_MS);
  }
  let closed = false;
  return () => {
    if (closed) return;
    closed = true;
    waiters = Math.max(0, waiters - 1);
    if (waiters) return;
    if (screen.dataset.mode === "reconnecting" && !stalled) return; // a failed fetch ends with a reload
    endReconnect();
  };
}
