import { backendBase, isDesktopApp, plainFailure } from "./nxApi.js";
import { whileVisible } from "./nxVisibleStream.js";
import { applyReplayedUiActions, applyUiAction, getOs, os, seedFromSnapshot } from "./nxOsStore.js";
import { atOnce } from "./nxAtOnce.js";
import { shellDelivered, shellReady } from './nxShellObserve.js';
import { receiveAttention, syncAttention } from "./nxNotifications.js";
import { summaryChanged } from './nxSummaryCadence.js';
import { prioritizeRequest } from './nxRequestPriority.js';

// Command bus client (11-tonight contract).
//   backend -> UI: SSE GET /api/ui/events, messages { id, ts, action, payload }
//   UI -> backend: POST /api/ui/ack { id, ok, error?, clientId }
// Every message is applied once (ids are increasing integers as strings) and
// acknowledged with the outcome, so a model's neyvia.* tool call can learn
// whether the UI really reacted. The cursor is remembered per browser; events
// emitted while this page was closed are replayed quietly, except attention:
// its durable feed produces one catch-up summary. Other events' state
// changes apply, their moments (toasts, opening a pane) are skipped and not
// acknowledged, because nobody saw them.
// The current never-presented pane is recovered separately on attachment;
// replaying all historical pane opens would take over the owner's workspace.
// `?bus=mock` under `vite dev` swaps the backend for a local emitter;
// `?bus=off` disables the bus.

const params = new URLSearchParams(globalThis.location?.search || "");
const mode = import.meta.env.DEV && params.get("bus") === "mock" ? "mock" : params.get("bus") === "off" ? "off" : "live";
const MOMENTS = new Set(["notify", "pane.show", "session.created", "view.layout", "view.place", "notes.open", "onboarding.open", "devices.pair_request",
  // voice control (plan 15 T3): moments too, never replayed after a reconnect
  "app.open", "stage.close", "launcher.open", "dashboard.open", "session.open", "newchat.open", "composer.send", "sidebar.toggle", "dictation.start", "voice.help",
  // Settings > Re-enter setup (T11): opening setup is a moment too
  "setup.open", "image.open", "image.edited",
  // The canonical snapshot already contains the latest saved look. Old events
  // must not replace it and then be saved back as a new local choice.
  "settings.changed", "view.theme", "view.arrange", "view.scene",
  // an agent's live view offer: only worth showing while the owner is here
  "live.offer", "live.withdrawn"]);
const REPLAY_SLACK_MS = 3000;
const bootAt = Date.now();
// Fresh per document, stable through polling and reconnects on this page.
const attachmentId = `pane-${crypto.randomUUID()}`;
const clientId = (() => {
  try {
    const saved = sessionStorage.getItem("nx.bus.client");
    if (saved) return saved;
    const made = `ui-${Math.random().toString(36).slice(2, 10)}`;
    sessionStorage.setItem("nx.bus.client", made);
    return made;
  } catch { return "ui"; }
})();
const CURSOR_KEY = `nx.bus.cursor.${mode}`;

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

/** This page's bus client id (voice commands send it as context). */
export const busClientId = () => clientId;

let lastId = mode === "live" ? Number(readCursor()) || 0 : 0;
let mock = null; // { ack, callTool } while the mock backend runs

function readCursor() { try { return localStorage.getItem(CURSOR_KEY); } catch { return null; } }
function saveCursor(id) { try { localStorage.setItem(CURSOR_KEY, String(id)); } catch { /* best effort */ } }

async function post(path, body, { signal } = {}) {
  const response = await fetch(`${base()}${path}`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) {
    // Keep the backend's answer: a refused tool call carries its approvalId there.
    throw Object.assign(new Error(result?.error || plainFailure(response.status)), { status: response.status, data: result?.data ?? null });
  }
  return result?.data ?? result;
}

/** Grant a pending neyvia.* approval. The person asked for it by pressing Approve. */
export function approveUiRequest(approvalId) {
  if (mock) return Promise.resolve({ approved: true, id: approvalId });
  return post("/api/ui/approve", { id: approvalId });
}

function ack(message) {
  if (mock) { mock.ack(message); return; }
  void post("/api/ui/ack", { ...message, clientId }).catch(() => { /* an unacknowledged event stays visible to the backend */ });
}

/**
 * A mounted pane's own report for the pane.show event that opened it (FIXCL renderer contract):
 * {id, ok, clientId, observation} or {id, ok:false, error}. Resolves with the backend's answer;
 * a refused report (wrong pane, runtime or content) rejects with the backend's reason.
 */
export function ackPane(body) {
  if (mock) { mock.ack(body); return Promise.resolve({ id: body.id, ok: body.ok }); }
  if (mode === "off") return Promise.resolve(null);
  return post("/api/ui/ack", { ...body, clientId });
}

const timerListeners = new Set();
export function subscribeTimers(listener) {
  timerListeners.add(listener);
  return () => timerListeners.delete(listener);
}
export const ackTimer = body => post("/api/ui/ack", { ...body, clientId });

// Live teams (nxTeamApi.js): a team.changed event tells the Team card and pane to read that team again.
const teamListeners = new Set();
export function subscribeTeam(listener) {
  teamListeners.add(listener);
  return () => teamListeners.delete(listener);
}

// pane.show events that ask for a renderer observation are acknowledged by the pane once it
// shows real content (NxPaneObserver.jsx), never here on delivery.
const observedByPane = message => message?.action === "pane.show" && message?.payload?.observationRequired === true;

export function isReplay(message, now = bootAt) {
  const ts = Date.parse(message?.ts || "");
  return Number.isFinite(ts) && ts < now - REPLAY_SLACK_MS;
}

// Ids applied on this page, from the stream or from a direct receipt (a voice command's answer
// carries its events), so neither path applies one twice. The stream's resume cursor (lastId)
// moves only with the stream: a direct receipt for event 100 must not make the stream skip 96-99.
const applied = new Set();
let latestPaneId = 0;
// Replayed history is applied in batches: a new window can receive thousands of past events at once,
// and one state change (one render) per event froze it for minutes. A live event flushes the batch
// first, so order holds; the resume cursor is saved once per batch.
let replayBatch = [];
let replayTimer = 0;
function flushReplay() {
  clearTimeout(replayTimer);
  replayTimer = 0;
  if (!replayBatch.length) return;
  const batch = replayBatch;
  replayBatch = [];
  applyReplayedUiActions(batch);
  if (mode === "live") saveCursor(lastId);
}
function remember(id) {
  applied.add(id);
  if (applied.size > 500) applied.delete(applied.values().next().value);
}
// Actions aimed at one window (the one Paul spoke to): other windows leave them alone, unacknowledged.
const TARGETED = new Set(["composer.send", "dictation.start"]);
const elsewhere = message => Boolean(message?.payload?.clientId) && message.payload.clientId !== clientId;

/**
 * Apply one bus message and acknowledge it. Exported for the mock and tests.
 * `direct`: it came in an HTTP answer, not the stream (applied once, cursor untouched).
 */
export function deliver(message, { direct = false, recover = false } = {}) {
  const id = String(message?.id ?? "");
  const numeric = Number(message?.id);
  if (recover) {
    if (!observedByPane(message) || !id || applied.has(id) || numeric < latestPaneId) return null;
  } else if (direct) {
    if (!id || applied.has(id) || (Number.isFinite(numeric) && numeric <= lastId)) return null; // the stream got it first
  } else if (Number.isFinite(numeric)) {
    if (numeric <= lastId) return null; // already applied (reconnect replay)
    lastId = numeric;
    if (mode === "live" && !isReplay(message)) saveCursor(numeric);
    if (applied.has(id)) return null; // a direct receipt applied (and acknowledged) it already
  }
  if (message?.action === "pane.show" && Number.isFinite(numeric)) latestPaneId = Math.max(latestPaneId, numeric);
  if (TARGETED.has(message?.action) && elsewhere(message)) return null;
  // A new chat opened by voice in another window shows here too, but only the speaker's window records.
  const payload = message?.action === "newchat.open" && elsewhere(message) ? { ...message.payload, dictate: false } : message?.payload || {};
  const replay = !direct && !recover && isReplay(message);
  // Even a young pre-boot pane must use the bounded recovery claim. The
  // ordinary three-second replay allowance must not bypass retry limits.
  if (!direct && !recover && observedByPane(message) && Date.parse(message.ts) < bootAt) return null;
  if (replay && (MOMENTS.has(message?.action) || /^(pdf|mobile)\./.test(String(message?.action)))) return null;
  if (id) remember(id);
  if (message?.action === 'sidebar.refreshed') {
    if (payload.kind === 'transcript' && payload.id) summaryChanged({ type: 'sidebar.refreshed', sessionId: payload.id });
    if (!replay) ack({ id, ok: true });
    return { id, ok: true, replayed: replay };
  }
  if (message?.action === "attention.delivery") {
    // A phone delivery finished: the bell rereads its outcome and the connect-your-phone suggestion.
    void syncAttention({ summary: false });
    if (!replay) ack({ id, ok: true });
    return { id, ok: true, replayed: replay };
  }
  if (message?.action === "attention.raised" || message?.action === "attention.resolved") {
    receiveAttention(payload, { replay });
    if (!replay) ack({ id, ok: true });
    return { id, ok: true, replayed: replay };
  }
  if (message?.action === 'renderer.probe') {
    if (replay || elsewhere(message)) return null;
    const result = { id, ok: shellReady(payload.runtimeId, id) };
    ack(result);
    return result; // control packet: never changes state or records an effect
  }
  if (message?.action === 'team.changed') {
    if (!replay) for (const listener of teamListeners) listener(payload);
    if (!replay) ack({ id, ok: true });
    return { id, ok: true, replayed: replay };
  }
  if (message?.action === 'timer.changed') {
    // The timer component ACKs after its committed DOM, never on delivery.
    if (!replay) for (const listener of timerListeners) listener(message);
    return null;
  }
  if (replay && message?.action) {
    replayBatch.push({ action: message.action, payload, id });
    if (!replayTimer) replayTimer = setTimeout(flushReplay, 40);
    return { id, ok: true, replayed: true };
  }
  flushReplay();
  let result;
  try {
    if (!message?.action) throw new Error("message.action is required");
    const quiet = replay || ["cua.session", "cua.approval", "cua.paused", "artifact.published", "devices.transfer"].includes(message.action) || message.action === "notify" && payload.source !== "reminder";
    applyUiAction(message.action, payload, id, { quiet });
    if (!replay) shellDelivered(message);
    result = { id, ok: true };
  } catch (error) {
    result = { id, ok: false, error: error?.message || String(error) };
  }
  if (!replay && !(result.ok && observedByPane(message))) ack(result);
  return result;
}

// This event comes from the authenticated backend's current pending request,
// not arbitrary history. Its id may be behind the saved stream cursor.
export function recoverPendingPane(message) {
  return message ? deliver(message, { recover: true }) : null;
}

/** Call a neyvia.* tool as the user (sidebar pin/archive/move/rename). */
export async function callTool(tool, args) {
  if (mock) return mock.callTool(tool, args);
  if (mode === "off") throw new Error("The command bus is off");
  const result = await post("/api/ui/tools/call", { tool, arguments: args });
  if (result?.ok === false) throw Object.assign(new Error(result.error || result.reason || "The action was refused"), { data: result });
  return result;
}

/** Owner Workshop reads share the native evaluator without waiting on a chat's CL host. */
export function callJbheavenRead(operation, args = {}) {
  if (mock) return mock.callTool(`neyvia.jbheaven.${operation}`, args);
  if (mode === "off") throw new Error("The command bus is off");
  const read = signal => post("/api/ui/jbheaven/read", { operation, arguments: args }, { signal });
  return prioritizeRequest(["catalog", "graphs", "alphabets", "runs"].includes(operation)
    ? "jbheaven_workshop_refresh_command" : "jbheaven_workshop_read_command", {}, read);
}

/** Owner Workshop buttons use the same version/receipt engine without waiting on a chat's CL host. */
export function callJbheavenAction(operation, args = {}) {
  if (mock) return mock.callTool(`neyvia.jbheaven.${operation}`, args);
  if (mode === "off") throw new Error("The command bus is off");
  return post("/api/ui/jbheaven/action", { operation, arguments: args });
}

/** The user's own session actions: shown at once, then made durable through the backend. */
// Archive, pin, rename, move: every chat takes the change on screen at the press, then the PC is told, one chat after
// the other. A chat the PC refuses gets its old values back and the reason is said. A chat's next change (Undo) waits for
// the one before it, so the chat ends the way the last press left it.
const sending = new Map(); // chat id -> its last change still on the way
export async function sessionsAction(ids, verb, args, patch) {
  const accepted = [];
  const failures = [];
  let previous = null;
  const all = ids.map(id => {
    const before = Object.fromEntries(Object.keys(patch).map(key => [key, getOs().overrides[id]?.[key]]));
    const done = atOnce({ show: () => { os.patchMany([id], patch); return () => os.patchMany([id], before); },
      send: () => callTool(`neyvia.session.${verb}`, { id, ...args }), after: Promise.all([sending.get(id), previous]) })
      .then(error => { if (error) failures.push(error.message || "refused"); else accepted.push(id); });
    sending.set(id, done); previous = done;
    void done.then(() => { if (sending.get(id) === done) sending.delete(id); });
    return done;
  });
  await Promise.all(all);
  if (failures.length) {
    os.notify({ level: "warning", message: `${failures.length === 1 ? "A chat is back as it was" : `${failures.length} chats are back as they were`}: ${failures[0]}` });
  }
  return accepted;
}

export const sessionAction = (id, verb, args, patch) => sessionsAction([id], verb, args, patch);

/** Archive (or restore) with an undo toast. */
export async function archiveSessions(ids, message) {
  if (!ids.length) return;
  const id = `archived-${ids.join(",")}-${Date.now()}`;
  os.notify({ id, level: "success", message, undo: { ids, verb: "archive", args: { archived: false }, patch: { archived: false } } });
  const accepted = await sessionsAction(ids, "archive", { archived: true }, { archived: true });
  if (!accepted.length) os.dismiss(id); // all back where they were: the warning says why, and there is nothing to undo
}

// What an app's user side shows right now (page, selection…), for its bot
// side. Proposed route: POST /api/ui/app-state { app, state, clientId }.
// A backend without it answers 404 once and is not asked again.
const appStatePending = new Map();
const appStateFlights = new Map();
const appStateSent = new Map();
function appStateSignature(app, state) {
  // Measurement cost is not a UI change. Preserve every observed outcome,
  // delivery/probe identity and geometry; never freshen cached observations.
  if (app === 'shell' && state?.dom?.outcomes) {
    const { durationMs: _, ...outcomes } = state.dom.outcomes;
    return JSON.stringify({ ...state, dom: { ...state.dom, outcomes } });
  }
  return JSON.stringify(state);
}
let appStateUnsupported = false;
export function reportAppState(app, state) {
  if (mock) { mock.appState[app] = state; return; }
  if (appStateUnsupported || mode === "off") return;
  // Observation heartbeats are useful locally; an unchanged observation is
  // not a change to push across HTTP. Keep failed writes retryable.
  if (appStateSent.get(app) === appStateSignature(app, state) && !appStateFlights.has(app)) return;
  appStatePending.set(app, state);
  if (appStateFlights.has(app)) {
    // A closing window may get no more turns once this event finishes.
    // Only interrupt foreground visibility. Hidden reports can finish on
    // teardown, and the service rejects older revisions in either order.
    if (app === "visibility" && state?.visible === false) appStateFlights.get(app)?.abort();
    return;
  }
  appStateFlights.set(app, null);
  void (async () => {
    try {
      while (appStatePending.has(app) && !appStateUnsupported && mode !== "off") {
        const latest = appStatePending.get(app);
        appStatePending.delete(app);
        const signature = appStateSignature(app, latest);
        if (appStateSent.get(app) === signature) continue;
        const controller = new AbortController();
        if (app === "visibility") appStateFlights.set(app, latest?.visible ? controller : null);
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
          const response = await fetch(`${base()}/api/ui/app-state`, {
            method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
            // WebKit can deliver visibilitychange after pagehide. Let this
            // small last report finish without keeping regular updates alive.
            keepalive: app === "visibility" && latest?.visible === false,
            body: JSON.stringify({ app, state: latest, clientId }), signal: controller.signal,
          });
          if (response.status === 404) appStateUnsupported = true;
          if (!response.ok) break;
          appStateSent.set(app, signature);
        } catch {
          if (app === "visibility" && controller.signal.aborted && appStatePending.has(app)) continue;
          break; // offline: the next observation retries
        }
        finally { clearTimeout(timeout); }
      }
    } finally { appStateFlights.delete(app); }
  })();
}

async function getJson(path) {
  try {
    const response = await fetch(`${base()}${path}`, { credentials: "include" });
    if (!response.ok) return null;
    const result = await response.json();
    return result?.data ?? result;
  } catch { return null; }
}

/** Durable state first (bus snapshot, Night Shift board), then the live stream. */
async function loadSnapshot() {
  // Canonical Settings (T11): theme, density, local-only and the rest come from the PC service. Asked beside the bus
  // snapshot, not after it, so a look saved elsewhere shows in the first moment.
  const settings = import("./nxSettingsApi.js").then(module => module.startSettings()).catch(() => {});
  // view=window: only the fields seedFromSnapshot reads. The whole state was 5 MB and took 15 s to arrive (15 Dec 2026).
  const [snapshot, board] = await Promise.all([getJson("/api/ui/state?view=window"), getJson("/api/nightshift/tasks")]);
  seedFromSnapshot({ ...(snapshot || {}), nightshift: Array.isArray(board) ? board : board?.tasks });
  await settings;
}

function openLive(ready) {
  let source = null;
  let timer = 0;
  let retry = 0;
  let closed = false;
  let pollTimer = 0;
  let pollFlight = null;
  let catchingUp = true;
  let pendingFrames = [];
  const recoverPane = async () => {
    const pending = await post("/api/ui/pending-pane", { attachmentId }).catch(() => null);
    if (!closed) recoverPendingPane(pending?.event);
  };
  const accept = message => {
    if (closed) return;
    if (catchingUp) pendingFrames.push(message);
    else deliver(message);
  };
  const catchUp = async () => {
    catchingUp = true;
    await syncAttention();
    if (closed) return;
    catchingUp = false;
    const frames = pendingFrames.sort((a, b) => Number(a.id) - Number(b.id));
    pendingFrames = [];
    for (const message of frames) deliver(message);
    await recoverPane();
  };
  const reconcile = async () => {
    if (closed) return;
    // A healthy stream is already cursor-ordered push. Poll only while it is
    // unavailable; onopen performs the authoritative attention/pane catch-up.
    if (source?.readyState === 1) {
      pollTimer = setTimeout(reconcile, 30000);
      return;
    }
    pollFlight = new AbortController();
    const deadline = setTimeout(() => pollFlight?.abort(), 12000);
    try {
      const response = await fetch(`${base()}/api/ui/events?poll=1&cursor=${lastId}`, {
        credentials: "include", signal: pollFlight.signal,
      });
      if (!response.ok) throw new Error(`Bus reconciliation failed (${response.status})`);
      const result = await response.json();
      for (const event of result?.data?.events || []) accept(event);
      if (!catchingUp) await recoverPane();
    } catch { /* Existing stream and reconnect state remain authoritative. */ }
    finally {
      clearTimeout(deadline);
      pollFlight = null;
      if (!closed) pollTimer = setTimeout(reconcile, 1000);
    }
  };
  const connect = () => {
    if (closed) return;
    os.setBus({ state: retry ? "reconnecting" : "connecting", source: "live" });
    source = new EventSource(`${base()}/api/ui/events?cursor=${lastId}`, { withCredentials: true });
    source.onopen = () => { if (!closed) { retry = 0; pollFlight?.abort(); os.setBus({ state: "live" }); void catchUp(); } };
    const onFrame = frame => {
      try { accept(JSON.parse(frame.data)); } catch { /* malformed frame: skipped, never acked as ok */ }
    };
    source.onmessage = onFrame;
    source.addEventListener("ui", onFrame);
    source.onerror = () => {
      catchingUp = true;
      source?.close();
      source = null;
      if (closed) return;
      clearTimeout(pollTimer);
      if (!pollFlight) void reconcile();
      os.setBus({ state: retry > 2 ? "offline" : "reconnecting" });
      timer = setTimeout(connect, Math.min(20000, 800 * 2 ** retry++));
    };
  };
  void ready.finally(() => { if (!closed) { connect(); void reconcile(); } });
  return () => { closed = true; clearTimeout(timer); clearTimeout(pollTimer); pollFlight?.abort(); source?.close(); };
}

let stop = null;
export function startBus() {
  if (stop) return stop;
  if (mode === "off" || (mode === "live" && typeof EventSource === "undefined")) {
    os.setBus({ state: "off", source: "none" });
    stop = () => {};
  } else if (import.meta.env.DEV && mode === "mock") {
    os.setBus({ state: "live", source: "mock" });
    let cancel = () => {};
    void import("./nxBusMock.js").then(({ startMock }) => {
      const started = startMock({ deliver });
      mock = started;
      cancel = started.stop;
    });
    stop = () => { cancel(); mock = null; };
  } else {
    // Load the saved shell once. On return, reconnect from lastId and let
    // catchUp refresh attention without replacing the open draft or pane.
    let ready;
    const start = () => openLive(ready ||= Promise.all([loadSnapshot(), syncAttention()]));
    stop = isDesktopApp() ? start() : whileVisible(start);
  }
  return () => { stop?.(); stop = null; };
}

// ---- missions (orchestration) over the UI API, owner session required ----

/** Missions with their task trees; null when the backend can't be reached. */
export function listMissions() {
  return getJson("/api/ui/missions");
}

/** create | control. A start that needs the owner's approval answers { status: "approval_required", approvalId }. */
export function missionRequest(operation, body) {
  return post("/api/ui/missions", { operation, ...body });
}
