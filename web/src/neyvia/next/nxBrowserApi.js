import { useEffect, useMemo, useSyncExternalStore } from "react";
import { invoke } from "@tauri-apps/api/core";

import { NxError, backendBase, callNx, isDesktopApp } from "./nxApi.js";
import { layoutPlan, presenceOf } from "./nxBrowserModel.js";
import { listRuns } from "./agentview/nxAgentViewApi.js";
import { serviceFetch } from "./nxServiceFetch.js";

// The integrated browser's user side (plans/15-handoff.md "## T20"): one
// shared state for Paul and agents, read from the PC service and changed only
// through its ops. The bot side (neyvia.browser.*) works on the same state.
//   browser_call_command {op, args}  (web: POST /api/backend, desktop: the bridge)
// Native work (opening a visible tab, observing it) is queued: the answer has an
// actionId, and the real effect arrives later through state / action.get.

/** One browser op. Errors carry the backend's own words and code. `priority` orders it in the browser's connection
 *  queue: "low" for background polls, "high" for what the person is waiting on. */
export async function browserCall(op, args = {}, { signal, priority } = {}) {
  try {
    let result;
    if (isDesktopApp()) {
      signal?.throwIfAborted();
      const pending = callNx("browser_call_command", { op, args }, { priority });
      if (!signal) result = await pending;
      else {
        let aborted;
        try {
          result = await Promise.race([pending, new Promise((_, reject) => {
            aborted = () => reject(signal.reason || new DOMException("The page reading timed out", "AbortError"));
            signal.addEventListener("abort", aborted, { once: true });
          })]);
        } finally { signal.removeEventListener("abort", aborted); }
      }
    }
    else {
      // The owner-authenticated browser endpoint carries renderer authority.
      // Generic command dispatch intentionally has no owner capability.
      const response = await serviceFetch(`${backendBase()}/api/ui/browser`, {
        ...(priority ? { priority } : {}), method: "POST", credentials: "include", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op, args }),
      });
      // An empty or HTML answer (the service restarting, a proxy error) is a plain failure, not a JSON parse error.
      result = await response.json().catch(() => null);
      if (!result) throw new NxError("Neyvia didn't answer (it may be restarting).", { code: "network", status: response.status });
      if (!response.ok) throw new NxError(result.error?.message || "The browser refused that", { code: result.error?.code, status: response.status, data: result });
    }
    if (result?.ok === false) throw new NxError(result.error?.message || result.message || "The browser refused that", { code: result.error?.code || result.code, data: result });
    return result;
  } catch (error) {
    const detail = error?.data?.error;
    if (detail && typeof detail === "object") throw new NxError(detail.message || error.message, { code: detail.code || error.code, status: error.status, data: error.data });
    if (typeof error === "string") {
      const offline = /error sending request|connection refused|os error 10061/i.test(error);
      throw new NxError(offline ? "The PC service can't be reached. Try again when it is connected." : error,
        { code: offline ? "network" : "", data: error });
    }
    throw error;
  }
}

/** Wait for a queued native operation's real outcome (never replays it). */
export async function waitAction(actionId, { timeoutMs = 30000, every = 250, signal } = {}) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    signal?.throwIfAborted();
    const row = await browserCall("action.get", { actionId }, { signal });
    if (row.status === "done") return row;
    if (row.status === "failed") throw new NxError(typeof row.error === "string" ? row.error : row.error?.message || "The page didn't do it", { code: row.error?.code || "action_failed", data: row });
    await new Promise(resolve => setTimeout(resolve, every));
  }
  throw new NxError("The page hasn't answered yet. Its state shows what really happened.", { code: "action_timeout" });
}

/**
 * Fresh DOM projection of a tab (what the agent reads). Headless tabs answer at
 * once; visible tabs answer through the native runtime.
 */
export async function observeTab(tab, options) {
  const result = await browserCall("observe", { tabId: tab.id }, options);
  if (!result.actionId) return result;
  const row = await waitAction(result.actionId, { timeoutMs: 15000, signal: options?.signal });
  return row.result?.observation || browserCall("observe", { tabId: tab.id, cached: true }, options);
}

/** Fresh article text, acknowledged by the native observer at its actual document revision. */
export async function readTab(tab) {
  const result = await browserCall("reader", { tabId: tab.id });
  if (!result.actionId) return result.reader || result;
  const row = await waitAction(result.actionId, { timeoutMs: 15000 });
  if (!row.result?.reader) throw new NxError("This page didn't return readable text. Show the page and try Reader again.", { code: "reader_unavailable", data: row });
  return row.result.reader;
}

// ---------------------------------------------------------------- the shared state

let snapshot = { status: "loading", state: null, error: "" };
let stateText = ""; // the last state as read: a poll that returns the same state publishes nothing (no re-render)
const listeners = new Set();
let timer = 0;
let inflight = null;
let users = 0;

function publish(next) {
  snapshot = next;
  for (const listener of listeners) listener();
}

/** A new state from the service, keeping the previous objects of tabs that did not change (screens keyed on them stay still). */
function adopt(state) {
  const text = JSON.stringify(state);
  if (text === stateText && snapshot.status === "ready" && !snapshot.error) return false;
  stateText = text;
  const before = new Map((snapshot.state?.tabs || []).map(tab => [tab.id, tab]));
  if (Array.isArray(state?.tabs)) {
    state.tabs = state.tabs.map(tab => {
      const old = before.get(tab.id);
      return old && JSON.stringify(old) === JSON.stringify(tab) ? old : tab;
    });
  }
  publish({ status: "ready", state, error: "" });
  return true;
}

/** Something is moving: poll quickly until it settles. */
function busy(state) {
  return Boolean(state?.tabs?.some(tab => tab.loading || ["queued", "promoting"].includes(tab.status))) || pending.size > 0;
}

export async function refreshBrowser() {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      if (adopt(await browserCall("state", {}, { priority: "low" }))) flushLayout(); // the poll waits behind clicks
      keepAttached(snapshot.state);
    } catch (error) {
      publish({ ...snapshot, status: snapshot.state ? "ready" : "error", error: error.message, code: error.code });
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}

function schedule() {
  clearTimeout(timer);
  if (!users) return;
  const fast = busy(snapshot.state) || followers > 0;
  timer = setTimeout(async () => {
    if (!document.hidden) await refreshBrowser();
    schedule();
  }, fast ? 700 : 2500);
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The shared browser state; polls while any screen shows it. */
export function useBrowser() {
  useEffect(() => {
    users += 1;
    void refreshBrowser().then(schedule);
    return () => { users -= 1; if (!users) clearTimeout(timer); };
  }, []);
  return useSyncExternalStore(subscribe, () => snapshot);
}

// A view that follows an agent closely (the live agent view) asks for quick polls.
let followers = 0;
export function useFastPoll(active) {
  useEffect(() => {
    if (!active) return undefined;
    followers += 1;
    schedule();
    return () => { followers -= 1; };
  }, [active]);
}

/** Wait (at most 20 s) until a visible tab is live and done loading. */
export async function settled(tabId, timeoutMs = 20000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const state = await browserCall("state");
    const tab = state.tabs?.find(row => row.id === tabId);
    if (!tab) throw new NxError("The tab was closed.", { code: "unknown_tab" });
    if (tab.live && !tab.loading && tab.engine !== "obscura") return tab;
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  throw new NxError("The page is still loading. Let the agent act from the tab once it has.", { code: "still_loading" });
}

const pending = new Set();
/** Run an op; queued native work is followed until it lands, then state refreshes. */
export async function act(op, args = {}, { wait = false } = {}) {
  const result = await browserCall(op, args);
  if (result?.actionId) {
    pending.add(result.actionId);
    schedule();
    const settle = waitAction(result.actionId).finally(() => { pending.delete(result.actionId); void refreshBrowser(); });
    if (wait) return settle.then(row => ({ ...result, ...row })); // what the first answer said, and how it ended
    settle.catch(() => {});
  }
  if (result?.revision != null && Array.isArray(result.tabs)) adopt(result);
  else void refreshBrowser();
  flushLayout();
  return result;
}

// ---------------------------------------------------------------- native runtime (desktop app)

let attaching = null;

/** Where the native runtime reaches the PC service (loopback only). */
function runtimeBase() {
  const configured = backendBase();
  if (/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(configured)) return configured;
  const here = globalThis.location;
  if (here?.protocol === "http:" && /^(127\.0\.0\.1|localhost)$/.test(here.hostname)) return here.origin;
  return "";
}

/**
 * In the desktop app, attach the WebView2 runtime that draws visible tabs
 * (runtime.connect, then browser_runtime_start with the memory-only grant).
 * Elsewhere (a browser, a phone) pages can't be embedded; the UI says so.
 */
export function attachRuntime() {
  if (!isDesktopApp()) return Promise.resolve({ attached: false, reason: "web" });
  if (snapshot.state?.runtime?.connected) return Promise.resolve({ attached: true });
  if (attaching) return attaching;
  attaching = (async () => {
    const start = async () => {
      const grant = await browserCall("runtime.connect");
      const baseUrl = grant.baseUrl || runtimeBase();
      if (!/^http:\/\/(127\.0\.0\.1|localhost):\d+$/.test(baseUrl)) throw new NxError("The PC service must supply its explicit local address and port before pages can be drawn here.", { code: "runtime_base" });
      return invoke("browser_runtime_start", { baseUrl, token: grant.token });
    };
    try {
      await start();
    } catch (error) {
      // The window kept an older runtime (the service restarted): stop it and attach again.
      if (!/previous browser runtime/i.test(String(error?.message || error))) throw error;
      await invoke("browser_runtime_stop");
      await start();
    }
    // Started is not attached: the page view must also reach the service. Check it did, so a silent failure is said.
    for (let tries = 0; tries < 10; tries += 1) {
      await new Promise(resolve => setTimeout(resolve, 300));
      const state = await browserCall("state", {}, { priority: "low" });
      if (state?.runtime?.connected) { adopt(state); flushLayout(); return { attached: true }; }
    }
    throw new NxError("The page view started but never reached the PC service. It is tried again by itself.", { code: "runtime_silent" });
  })().finally(() => { attaching = null; });
  return attaching;
}

/**
 * Hand an agent's page to Paul: it opens in Search, his real visible tab (a native page, no picture streamed), with
 * the agent engine's cookies, storage and form values. Attaches the page view first when it is not running.
 */
export async function openInSearch(tab) {
  if (!isDesktopApp()) throw new NxError("Search opens pages in the Neyvia desktop app.", { code: "web" });
  await attachRuntime();
  await act("promote", { tabId: tab.id }, { wait: true });
  await act("tab.activate", { tabId: tab.id });
}

/** Paul is done in Search: the page goes back to the agent's engine (Obscura) with its site's sign-in, and the agent continues. */
export async function returnToAgent(tab) {
  await act("return", { tabId: tab.id }, { wait: true });
  // The engine takes the page back after the native export; follow it until the tab is the agent's again.
  const end = Date.now() + 45000;
  while (Date.now() < end) {
    const state = await browserCall("state", {}, { priority: "low" });
    adopt(state);
    const row = state.tabs?.find(item => item.id === tab.id);
    if (!row) return;
    if (row.handBackError) throw new NxError(row.handBackError, { code: "hand_back" });
    if (row.engine === "obscura" && row.status === "live") return;
    await new Promise(resolve => setTimeout(resolve, 400));
  }
  throw new NxError("The agent's browser is still taking the page back. It finishes by itself.", { code: "hand_back_slow" });
}

// 11 Nov (Paul): an agent's visible tab waited forever ("queued") whenever no screen showed the browser, because the page
// view attached only while a Browser screen was open. In the desktop app it now stays attached while the window is open:
// every 15 s, with no browser screen polling, read the state and attach again if the page view is gone.
let keeper = 0;
export function keepRuntimeAttached() {
  if (!isDesktopApp() || keeper) return () => {};
  const check = () => {
    if (users || attaching) return;  // a browser screen already re-attaches on each state read (keepAttached below)
    browserCall("state", {}, { priority: "low" }).then(state => {
      adopt(state);  // fresh snapshot, so attachRuntime does not trust a stale "connected"
      if (!state?.runtime?.connected) attachRuntime().catch(() => {});
    }, () => {});
  };
  check();
  keeper = setInterval(check, 15000);
  return () => { clearInterval(keeper); keeper = 0; };
}

// The page view must stay attached while any screen shows the browser: it drops when the service restarts (an update,
// a crash), when the window reloads or when another window took it over. Before, each screen attached once when it
// opened, so after any of those the Browser showed a read-only picture from the agent engine (slow, clicks ignored)
// until Neyvia was restarted. Now every state read checks it and attaches again: at once the first time, then only
// after it stayed down for 8 s (a busy service can miss a poll without the page view being gone), backing off on
// failure. The newest failure is kept for screens to show.
let downSince = 0;
let nextTry = 0;
let failures = 0;
export let runtimeProblem = "";
function keepAttached(state) {
  if (!isDesktopApp() || !users || !state) return;
  if (state.runtime?.connected) { downSince = 0; failures = 0; if (runtimeProblem) { runtimeProblem = ""; publish({ ...snapshot }); } return; }
  const now = Date.now();
  if (!downSince) downSince = now;
  if (attaching || now < nextTry || (failures > 0 && now - downSince < 8000)) return;
  nextTry = now + [0, 3000, 8000, 20000, 30000][Math.min(failures, 4)];
  attachRuntime().then(() => { failures = 0; runtimeProblem = ""; }, error => {
    failures += 1;
    nextTry = Date.now() + [3000, 8000, 20000, 30000][Math.min(failures - 1, 3)];
    runtimeProblem = error?.message || String(error);
    publish({ ...snapshot });
  });
}

// ---------------------------------------------------------------- native layout

// Each screen that shows a page registers a slot: where on screen that tab goes.
// Native views draw above the interface, so an overlay (command bar, menu) covers them.
const slots = new Map();
let covers = 0;
let lastSent = "";
let layoutTimer = 0;

export function setSlot(key, slot) {
  if (slot) slots.set(key, slot); else slots.delete(key);
  flushLayout();
}

export function coverNative(on) {
  covers = Math.max(0, covers + (on ? 1 : -1));
  flushLayout(true);
}

// The page colour (#rrggbb) of the place that shows each native page goes with every layout, so what shows behind it
// before it paints (and around it while it resizes) matches that pane: its app skin, which follows the theme
// (nxAppSkinModel), and right after Paul switches themes. Read at layout time, never cached.
function themePage(node) {
  const root = node?.isConnected ? node : typeof document !== "undefined" && document.querySelector(".nx-root");
  if (!root) return "";
  const value = getComputedStyle(root).getPropertyValue("--nx-bg").trim();
  if (/^#[0-9a-f]{6}$/i.test(value)) return value.toLowerCase();
  if (/^#[0-9a-f]{3}$/i.test(value)) return `#${value.slice(1).split("").map(c => c + c).join("")}`.toLowerCase();
  const rgb = value.match(/^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i);
  return rgb ? `#${rgb.slice(1, 4).map(n => Number(n).toString(16).padStart(2, "0")).join("")}` : "";
}
let themeWatch = null;
function watchTheme() {
  if (themeWatch || typeof MutationObserver === "undefined") return;
  const root = document.querySelector(".nx-root");
  if (!root) return;
  themeWatch = new MutationObserver(() => flushLayout(true));
  themeWatch.observe(root, { attributes: true, attributeFilter: ["data-nx-theme", "data-nx-look", "style"] });
}

export function flushLayout(now = false) {
  if (!isDesktopApp() || !snapshot.state?.runtime?.connected) return;
  watchTheme();
  clearTimeout(layoutTimer);
  layoutTimer = setTimeout(() => {
    const nodes = new Map([...slots.values()].filter(slot => slot?.tabId && slot.node).map(slot => [slot.tabId, slot.node]));
    const plan = layoutPlan(snapshot.state.tabs, [...slots.values()], covers > 0).map(item => {
      const background = item.visible ? themePage(nodes.get(item.tabId)) : "";
      return background ? { ...item, background } : item;
    });
    const key = JSON.stringify(plan);
    if (!plan.length || key === lastSent) return;
    lastSent = key;
    browserCall("layout", { tabs: plan }).catch(() => { lastSent = ""; });
  }, now ? 0 : 60);
}

/** The desktop UI reloaded while a native page was showing (Search, a handed-over page): the window keeps drawing it
 *  above the new interface until a pane lays it out again. Once at boot, before any pane has placed one, hide them all;
 *  the pane that shows a page places it again as soon as it mounts. */
export async function hideNativeAfterReload() {
  if (!isDesktopApp()) return;
  const state = await browserCall("state", {}, { priority: "low" }).catch(() => null);
  if (!state?.runtime?.connected || slots.size) return;
  const plan = layoutPlan(state.tabs, [], true);
  if (!plan.length) return;
  lastSent = "";
  await browserCall("layout", { tabs: plan }).catch(() => {});
  if (slots.size) flushLayout(true); // a pane mounted meanwhile: its own layout wins
}

// ---------------------------------------------------------------- picture in picture

let pip = null;
const pipListeners = new Set();
export function setPip(tabId) {
  pip = tabId || null;
  for (const listener of pipListeners) listener();
}
export function usePip() {
  return useSyncExternalStore(listener => { pipListeners.add(listener); return () => pipListeners.delete(listener); }, () => pip);
}

// ---------------------------------------------------------------- the agent's page, at the pane's size

/** Make a headless tab's page the size of the area that shows it, so its frame is the page at 1:1. */
export function sizeAgentPage(tabId, { width, height, scale }) {
  return browserCall("viewport", { tabId, width, height, scale }, { priority: "high" }); // it starts the live picture
}

// ---------------------------------------------------------------- who drives which agent tab (one shared poll)

// The agent view's runs, read once for every screen that wants them (the browser, each agent pane) at the quickest pace
// any of them asked for, and only while one is on screen and the window is visible. Unchanged runs publish nothing.
const EMPTY = [];
let runsValue = EMPTY;
let runsText = "[]";
let runsTimer = 0;
let runsBusy = false;
const runsWanted = new Map();
const runsListeners = new Set();

async function readRuns() {
  clearTimeout(runsTimer);
  if (!runsWanted.size) return;
  if (!document.hidden && !runsBusy) {
    runsBusy = true;
    try {
      const next = (await listRuns()).runs || EMPTY;
      const text = JSON.stringify(next);
      if (text !== runsText) { runsText = text; runsValue = next; for (const listener of runsListeners) listener(); }
    } catch { /* tabs still show their own state */ }
    finally { runsBusy = false; }
  }
  if (runsWanted.size) runsTimer = setTimeout(readRuns, document.hidden ? 4000 : Math.min(...runsWanted.values()));
}

function useRuns(enabled, every) {
  useEffect(() => {
    if (!enabled) return undefined;
    const token = {};
    const first = runsWanted.size === 0;
    runsWanted.set(token, every);
    if (first) void readRuns();
    return () => { runsWanted.delete(token); if (!runsWanted.size) clearTimeout(runsTimer); };
  }, [enabled, every]);
  return useSyncExternalStore(listener => { runsListeners.add(listener); return () => runsListeners.delete(listener); }, () => runsValue);
}

/**
 * Who is driving a headless tab and what it is about to touch (the agent view's run for that tab), while the tab is on
 * screen. null: nobody known, or the tab is not a headless one. The same object until something in it changes.
 */
export function useAgentPresence(tab, every = 1000) {
  const id = tab?.engine === "obscura" ? tab.id : "";
  const runs = useRuns(Boolean(id), every);
  const value = id ? presenceOf(runs, { id }) : null;
  const text = JSON.stringify(value);
  return useMemo(() => value, [text]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** Every agent run the agent view knows (who is driving which tab), while `enabled`; the same array until it changes. */
export function useAgentRuns(enabled, every = 1000) {
  const runs = useRuns(enabled, every);
  return enabled ? runs : EMPTY;
}

// The last picture of each headless tab, so a tab that becomes a visible page keeps its look while the page opens.
const lastFrames = new Map();
const drop = url => { if (String(url || "").startsWith("blob:")) URL.revokeObjectURL(url); };
export function rememberFrame(tabId, url) {
  if (!url) return;
  if (lastFrames.get(tabId) !== url) drop(lastFrames.get(tabId));
  lastFrames.delete(tabId); lastFrames.set(tabId, url);
  if (lastFrames.size > 12) { const oldest = lastFrames.keys().next().value; drop(lastFrames.get(oldest)); lastFrames.delete(oldest); }
}
export function recallFrame(tabId) { return lastFrames.get(tabId) || ""; }
