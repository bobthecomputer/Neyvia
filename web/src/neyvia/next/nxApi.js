import { deviceRequest } from "./nxDeviceContinuity.js";
import { invoke } from "@tauri-apps/api/core";
import { prioritizeRequest } from './nxRequestPriority.js';
import { whileVisible } from "./nxVisibleStream.js";
import { connectionSnapshot, isReadCommand, serviceFetch, subscribeConnection } from "./nxServiceFetch.js";

// One call path for the desktop app (Tauri IPC into the Python bridge) and
// the browser/phone (authenticated HTTP to the PC service).
export function isDesktopApp() {
  return Boolean(globalThis.window?.__TAURI_INTERNALS__);
}

export function backendBase() {
  const configured = String(
    import.meta.env?.VITE_FLUXIO_BACKEND_URL || globalThis.window?.__FLUXIO_BACKEND_URL__ || "",
  ).trim().replace(/\/$/, "");
  // The desktop page (http://tauri.localhost) is not the service: a relative /api URL there never reaches the PC and
  // carries no session, so "What's running", Image Studio and other direct fetches answered 401 in the desktop app.
  return configured || (isDesktopApp() ? desktopService() : "");
}

/**
 * One plain sentence for a request that failed without its own explanation. Command names and bare
 * HTTP codes mean nothing to the person reading the screen; they stay in the error's data instead.
 */
export function plainFailure(status, what = "") {
  if (!status || status >= 500) return "Neyvia didn't answer (it may be restarting).";
  if (status === 401) return "Sign in again to continue.";
  if (status === 404) return "This Neyvia doesn't offer that yet; an update may add it.";
  return `${what || "That"} didn't work (the PC answered ${status}).`;
}

export class NxError extends Error {
  constructor(message, { code = "", status = 0, data = null } = {}) {
    super(message);
    this.code = code;
    this.status = status;
    this.data = data; // the backend's own answer, kept so a failed git action can still show its output
  }
}

const useFixtures = import.meta.env?.DEV === true && new URLSearchParams(globalThis.location?.search || "").get("fixtures") === "1";
export const usesFixtures = () => useFixtures;

// `priority: "high"` puts a request the person is waiting on (opening a chat) ahead of background polls in the
// browser's connection queue; other calls keep the default.
export function callNx(command, payload = {}, options = {}) {
  if (useFixtures) return prioritizeRequest(command, options, signal => callNxDirect(command, payload, { ...options, signal }));
  if (command === "connected_session_stop_command") return prioritizeRequest(command, { ...options, priority: "high" }, signal =>
    deviceRequest(command, payload, (name, body) => callNxDirect(name, body, { ...options, priority: "high", signal })));
  return deviceRequest(command, payload, (name, body) => prioritizeRequest(name, options, signal => callNxDirect(name, body, { ...options, signal })));
}

async function callNxDirect(command, payload, { signal, priority }) {
  if (useFixtures) {
    const { devFixtureCall } = await import("./nxDevFixtures.js");
    return devFixtureCall(command, payload);
  }
  if (isDesktopApp()) {
    // The desktop app talks to the PC service like a browser does (about 60 ms a call). Its bridge starts a new
    // Python for every call (about 2 s) and keeps no state between calls, which left dictation dead; it stays the
    // fallback for a service that is down or doesn't know the command.
    const service = desktopService();
    if (service) {
      const answer = await serviceCall(service, command, payload, signal, priority);
      if (answer !== BRIDGE) return answer;
    }
    const result = await invoke("call_desktop_backend_command", { request: { command, payload } });
    if (result && result.ok === false) throw new NxError(result.message || result.error || plainFailure(400), { code: result.code, data: { command, ...result } });
    return result;
  }
  let response;
  try {
    response = await serviceFetch(`${backendBase()}/api/backend`, {
      signal,
      ...(priority ? { priority } : {}),
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ command, payload }),
    }, { retryRead: isReadCommand(command) });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw new NxError("The PC service can't be reached.", { code: "network" });
  }
  const result = await response.json().catch(() => ({}));
  if (response.status === 401) askForSignIn();
  if (!response.ok || result?.ok === false) {
    throw new NxError(result?.error || result?.message || plainFailure(response.status), {
      code: result?.code || (response.status === 401 ? "login_required" : ""),
      status: response.status,
      data: { command, ...result },
    });
  }
  return result?.data ?? result;
}

/** This browser's sign-in may have ended: the app asks the PC, and shows the sign-in page only when the PC says so (NeyviaApp). */
export const askForSignIn = () => { globalThis.window?.dispatchEvent?.(new Event("neyvia:sign-in-needed")); };

const BRIDGE = Symbol("bridge");

/** The PC service this desktop page belongs to (set by the desktop loader), or "" when it runs its built-in copy. */
export function desktopService() {
  const w = globalThis.window;
  const value = [w?.__NEYVIA_UI_SOURCE__, w?.__NEYVIA_UI_SERVICE__].find(item => typeof item === "string" && item.startsWith("http"));
  try { return value ? new URL(value).origin : ""; } catch { return ""; }
}

async function serviceCall(service, command, payload, signal, priority) {
  let response;
  try {
    // nxServiceAuth adds the desktop session as a bearer header to every request for the service.
    response = await serviceFetch(`${service}/api/backend`, { signal, ...(priority ? { priority } : {}), method: "POST", credentials: "omit",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command, payload }) }, { retryRead: isReadCommand(command) });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    return BRIDGE; // the service is down or restarting
  }
  const result = await response.json().catch(() => ({}));
  if (response.status === 401 || /^Unsupported web backend command/.test(String(result?.error || ""))) return BRIDGE;
  if (!response.ok || result?.ok === false) {
    throw new NxError(result?.error || result?.message || plainFailure(response.status), {
      code: result?.code || "", status: response.status, data: { command, ...result },
    });
  }
  // The desktop supervisor can distinguish an active renderer from one
  // that also completed an authenticated backend call. No content is sent.
  if (result?.ok === true || result?.data != null) window.__neyviaServiceAnswered = true;
  return result?.data ?? result;
}

/**
 * Live connected-session events. Browsers use Server-Sent Events; the desktop
 * app long-polls through its bridge. Both resume from the last cursor, so a
 * reconnect never loses or repeats an event.
 */
export function subscribeEvents({ cursor = 0, onEvent, onState }) {
  let closed = false;
  let last = cursor;
  let source = null;
  let retry = 0;
  let timer = 0;
  let pollFlight = null;
  let again = null; // what runs when the wait between two tries ends

  const deliver = event => {
    if (typeof event?.cursor === "number") last = Math.max(last, event.cursor);
    onEvent(event);
  };
  const backoff = () => Math.min(15000, 600 * 2 ** retry++);
  const later = run => { again = () => { clearTimeout(timer); again = null; run(); }; timer = setTimeout(again, backoff()); };
  // The PC answers again (another call got through, or the person pressed Try now): live updates do not sit out their wait.
  const unwatch = subscribeConnection(() => { if (!connectionSnapshot()) again?.(); });

  const openSse = () => {
    if (closed || source) return;
    onState(retry ? "reconnecting" : "connecting");
    source = new EventSource(`${backendBase()}/api/connected/events?cursor=${last}`, { withCredentials: true });
    const stream = source;
    source.onopen = () => { if (stream === source) { retry = 0; onState("live"); } };
    source.onmessage = message => {
      if (stream !== source) return;
      try { deliver(JSON.parse(message.data)); } catch { /* A malformed frame is skipped; the cursor keeps order. */ }
    };
    source.onerror = () => {
      if (stream !== source) return;
      source?.close();
      source = null;
      if (closed) return;
      onState("reconnecting");
      if (retry === 1) askForSignIn(); // a stream does not say why it was refused: an ended sign-in looks like lost contact
      later(openSse);
    };
  };

  const poll = async () => {
    while (!closed) {
      try {
        const controller = new AbortController();
        pollFlight = controller;
        const result = await callNx("connected_events_poll_command", { cursor: last, waitSeconds: 20 }, { signal: controller.signal });
        if (pollFlight === controller) pollFlight = null;
        if (closed) return;
        retry = 0;
        onState("live");
        if (result?.resync) deliver({ type: "resync", cursor: result.cursor });
        for (const event of result?.events || []) deliver(event);
        if (typeof result?.cursor === "number") last = Math.max(last, result.cursor);
      } catch (error) {
        if (closed) return;
        onState(error?.code === "pc_service_offline" ? "offline" : "reconnecting");
        await new Promise(later);
      }
    }
  };

  let stopWatching;
  if (useFixtures) onState("live");
  // Desktop event reads use the same authenticated, renewable session path as
  // its other commands. Browser/phone streams retain their normal SSE transport.
  else if (isDesktopApp() || typeof EventSource === "undefined") void poll();
  else stopWatching = whileVisible(() => {
    openSse();
    return () => {
      clearTimeout(timer);
      again = null;
      const previous = source;
      source = null;
      previous?.close();
    };
  });

  return () => {
    closed = true;
    stopWatching?.();
    unwatch();
    clearTimeout(timer);
    pollFlight?.abort();
    source?.close();
  };
}

let signingOut;
export function signOutHere() {
  if (!signingOut) signingOut = confirmSignOut().finally(() => { signingOut = null; });
  return signingOut;
}

/** Leave the page in place until the service confirms the sign-out. */
async function confirmSignOut() {
  const cache = await import('./nxListCache.js');
  const abort = new AbortController();
  const timeout = setTimeout(() => abort.abort(), 15000);
  try {
    const response = await fetch(`${backendBase()}/api/auth/logout`, { method: "POST", credentials: "include", signal: abort.signal });
    const result = response.ok && await response.json();
    if (result?.ok !== true || result.data?.authenticated !== false) throw new Error();
  } catch {
    throw new Error("Couldn’t confirm sign-out. Check the connection and try again.");
  } finally { clearTimeout(timeout); }
  cache.forgetSavedChats();
  globalThis.location?.reload();
}
