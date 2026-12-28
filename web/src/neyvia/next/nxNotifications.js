import { useSyncExternalStore } from "react";
import { armSound, completionChime, nativeNotifications, closeAttentionNotice, deliverAttentionNotice, deliverUpdateNotice, stopNotificationSound } from "./nxNotificationDelivery.js";
export { completionChime };
import { backendBase, isDesktopApp } from "./nxApi.js";
import { getOs, os } from "./nxOsStore.js";
import { awayForLong } from "./nxReports.js";
import { getNx, subscribeNx } from "./nxStore.js";
import { refreshClock, subscribeSummaryChanges } from "./nxSummaryCadence.js";
import { attentionBatch, combinedNotice, shouldNotify } from "./nxNotificationPolicy.js";
import { tidyTitle } from "./nxLineWords.js";

export const NOTIFICATION_KINDS = { mission: "Missions", nightshift: "Night Shift", run: "Runs", workflow: "Workflows", job: "Jobs" };
const key = () => `nx.attention.${backendBase() || location.origin}`;
function read() { try { return JSON.parse(localStorage.getItem(key()) || "{}"); } catch { return {}; } }
const saved = read();
// Request identity survives new attention rows for the same question. Event IDs are
// the fallback for older services that do not expose a request or reference.
const choiceKey = event => attentionIdentity(event);
const seenChoices = new Set([...(Array.isArray(saved.seenChoices) ? saved.seenChoices : []), ...(saved.events || []).filter(event => event?.id).map(choiceKey)]);
const activeChoices = new Set();
const CHOICE_NOTICE = "attention-choices";

const defaults = Object.fromEntries(Object.keys(NOTIFICATION_KINDS).map(kind => [kind, { in_app: true, phone: false, desktop: true, sound: false }]));
const savedKinds = saved.settings?.kinds || {};
let state = { events: saved.events || [], cursor: saved.cursor || "0", version: saved.version ?? null, epoch: saved.epoch || "", phoneSetup: saved.phoneSetup, unread: saved.unread || 0, settings: { ...saved.settings, kinds: { ...defaults, ...savedKinds } }, error: "", available: false };
let remoteSettings = null;
const listeners = new Set();
function set(patch) {
  state = { ...state, ...patch };
  try { localStorage.setItem(key(), JSON.stringify({ events: state.events, cursor: state.cursor, version: state.version, epoch: state.epoch, phoneSetup: state.phoneSetup, unread: state.unread, settings: state.settings, popsVersion: 3, seenChoices: [...seenChoices] })); } catch { /* This window still works without storage. */ }
  for (const listener of listeners) listener();
}
export const useNotifications = () => useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, () => state);
export const getNotifications = () => state;
export async function attentionRequest(path, body) {
  let response;
  try {
    response = await fetch(`${backendBase()}/api/ui/attention${path}`, { credentials: "include", signal: AbortSignal.timeout(body === undefined ? 15000 : 30000), ...(body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
  } catch (error) {
    throw new Error(error.name === "TimeoutError" || error.name === "AbortError" ? "Updates are taking longer than usual. Try again." : "Could not reach the PC for updates. Try again when it is connected.", { cause: error });
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result.ok === false) throw new Error(result.error || `Notifications are unavailable (${response.status}).`);
  return result.data ?? result;
}
import { attentionIdentity, attentionInbox, attentionState, attentionLabel, choiceTitle, isPendingChoice, plainNotice } from "./nxNotificationsModel.js";
export { attentionInbox, attentionState, attentionLabel };
/** The chat a notice is about (its link's chat), or "". A notice of Neyvia's own run carries the PC's short id: the list has the whole one. */
export function chatOf(event) {
  let id = "";
  try { const url = new URL(event?.href || "", location.origin); id = url.searchParams.get("chat") || url.searchParams.get("chatSessionId") || ""; } catch { return ""; }
  return !id || id.includes(":") ? id : Object.keys(getNx().sessions).find(whole => whole.endsWith(`:${id}`)) || id;
}
// Results, failures and owner questions that are not choices (PR #210). Only events raised after this
// window opened can interrupt; the announced set keeps refreshes and reconnects from repeating a notice.
const openedAt = Date.now();
const announced = new Set();
let desktopPresent = false;
/** The native window's own visibility and focus decide whether you are away: WebView2 can claim DOM focus while hidden in the tray. */
async function refreshPresence() {
  if (!isDesktopApp()) return;
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const win = getCurrentWindow();
    desktopPresent = await win.isVisible() && await win.isFocused() && !await win.isMinimized();
  } catch { desktopPresent = false; }
}
const present = () => isDesktopApp() ? desktopPresent : !document.hidden && document.hasFocus();
// The chat the shell shows right now, told by the shell: the address still names a chat that a page, an app or the phone's
// sheet covers.
let shownChat = "";
export function setShownChat(id) {
  if (shownChat === id) return;
  shownChat = id;
  refreshChoiceNotice();
  if (id && getOs().notices.some(notice => notice.id === `attention-${id}`)) os.dismiss(`attention-${id}`); // you are looking at what it says
}
const chatOnScreen = () => (document.hidden || isDesktopApp() && !desktopPresent ? "" : shownChat);
const chatTitle = event => tidyTitle(getNx().sessions[chatOf(event)]?.title);
const isUpdate = event => !isPendingChoice(event) && !event.resolvedAt && !(event.read || event.readAt || event.read_at) && shouldNotify(event);
const pops = attentionBatch({ send: notice => {
  const visible = notice.members.filter(row => state.settings.kinds[row.kind]?.in_app !== false && (!chatOf(row) || chatOf(row) !== chatOnScreen()));
  if (visible.length) {
    const toast = combinedNotice(visible);
    // One notice per chat: a stopped turn can be reported twice, by the run and by the chat.
    os.notify({ id: `attention-${visible.length === 1 && chatOf(toast) || toast.id}`, away: true, about: visible.length === 1 ? chatTitle(toast) : "", level: toast.state === "failed" ? "error" : toast.state === "needs_you" ? "warning" : "success",
      message: `${toast.title}. ${toast.body}`, onDismiss: () => void markAttentionRead(visible.map(row => row.id)).catch(() => {}), sticky: toast.state !== "done",
      action: { label: "Open", run: () => openAttention(toast) } });
  }
  // Quiet until back (morning_brief.py): away for a while, only what needs Paul reaches the desktop; finished work
  // waits for the come-back brief. One notice per chat: the newest event of each chat stands for the others.
  const quiet = awayForLong();
  const perChat = new Map();
  for (const row of notice.members) if (!quiet || row.state === "needs_you" || row.interrupt) perChat.set(chatOf(row) || `id:${row.id}`, row);
  const away = [...perChat.values()].filter(row => state.settings.kinds[row.kind]?.desktop || state.settings.kinds[row.kind]?.sound);
  if (away.length) void refreshPresence().then(() => present() ? undefined : deliverUpdateNotice(combinedNotice(away), {
    desktop: away.some(row => state.settings.kinds[row.kind]?.desktop), sound: away.some(row => state.settings.kinds[row.kind]?.sound) }, openAttention));
} });
function announce(event) {
  const id = String(event.id);
  if (announced.has(id) || !isUpdate(event) || !(Date.parse(event.at) >= openedAt)) return;
  announced.add(id);
  // You are looking at the chat it is about: it is read, not announced.
  if (chatOf(event) && chatOf(event) === chatOnScreen()) { void markAttentionRead([event.id]).catch(() => {}); return; }
  pops.add(plainNotice(event, getNx().sessions[chatOf(event)]?.title));
}
function merge(events) {
  const rows = new Map(state.events.map(event => [String(event.id), event]));
  for (const event of events) if (event?.id) rows.set(String(event.id), { ...rows.get(String(event.id)), ...event });
  return [...rows.values()].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).filter((event, index) => index < 500 || isPendingChoice(event));
}
let flight = null;
let flightSummary = false;
/** What this window already holds, so the service only sends what changed since. Empty asks for the full list. */
const heldVersion = () => state.version != null && state.epoch ? { after: state.version, epoch: state.epoch } : {};
export function syncAttention({ summary = true } = {}) {
  // A quiet refresh may join a request that announces; neither consumes the other's notices.
  if (flight) { flightSummary ||= summary; return flight; }
  flightSummary = summary;
  flight = (async () => {
    try {
      // Ask by version, not by the raise cursor: answers and reads change rows that already exist.
      const query = new URLSearchParams(heldVersion()).toString();
      const result = await attentionRequest(query ? `?${query}` : "");
      if (!Array.isArray(result.events) || result.cursor == null) throw new Error("The attention feed is not available on this service yet.");
      const known = new Map(state.events.map(event => [String(event.id), event]));
      const first = !state.available;
      // A changes-only answer lays its rows over the held list; a full one replaces it, keeping rows raised since.
      const full = result.full !== false;
      const arriving = full
        ? [...result.events, ...(result.pending || []), ...state.events.filter(event => Number(event.id) > Number(result.cursor))]
        : [...state.events, ...result.events, ...(result.pending || [])];
      const events = [...new Map(arriving.map(event => {
        const old = known.get(String(event.id));
        return [String(event.id), old?.resolvedAt && !event.resolvedAt ? old : event];
      })).values()].sort((a, b) => Number(b.id) - Number(a.id)).filter((event, index) => index < 500 || isPendingChoice(event));
      const pending = attentionInbox(events).current;
      // The first snapshot is a baseline, not a stream of new interruptions: only what was asked since this window opened is new.
      // Later snapshots can repair missed live events without replaying known ones.
      const fresh = pending.filter(event => !seenChoices.has(choiceKey(event)) && (!first || Date.parse(event.at) >= openedAt));
      for (const event of events) if (event?.id) seenChoices.add(choiceKey(event));
      // Nothing changed: leave the list, the screen and the saved copy as they are.
      const unchanged = !full && !result.events.length && !(result.pending || []).length && state.available && !state.error
        && state.unread === (Number(result.unread) || 0) && state.phoneSetup?.needed === result.phoneSetup?.needed && state.phoneSetup?.dismissed === result.phoneSetup?.dismissed;
      if (!unchanged) set({ events, cursor: result.cursor, version: result.version ?? null, epoch: result.epoch || "", unread: Number(result.unread) || 0, phoneSetup: result.phoneSetup, available: true, error: "" });
      for (const event of events) {
        if (event.resolvedAt && (first || !known.get(String(event.id))?.resolvedAt)) clearNotice(event);
      }
      for (const event of fresh) { presentChoice(event); refreshChoiceRequest(event); }
      refreshChoiceNotice();
      if (flightSummary) {
        await refreshPresence();
        for (const event of [...events].reverse()) announce(event);
      }
      return result;
    } catch (error) { set({ error: error.message }); return null; }
    finally { flight = null; flightSummary = false; }
  })();
  return flight;
}
export async function markAttentionRead(ids) {
  await attentionRequest("/read", { ...(ids ? { ids } : { all: true }), ...heldVersion() });
  const selected = ids && new Set(ids.map(String));
  const events = state.events.map(event => !selected || selected.has(String(event.id)) ? { ...event, read: true } : event);
  set({ events, unread: attentionInbox(events).current.length });
}
export async function answerAttentionApproval(event, decision) {
  const screen = event.ref?.startsWith("request:cua:");
  if (!(screen || event.ref?.startsWith("approval:")) || !["approve", "decline"].includes(decision)) throw new Error("Unknown approval.");
  // A screen-control request (#206) is answered on the CUA service, bound to its session and request.
  const [, sessionId = "", approvalId = ""] = event.ref.slice(8).match(/^cua:(.+):([^:]+)$/) || [];
  const response = screen
    ? await fetch(`${backendBase()}/api/ui/cua/approvals`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sessionId: String(event.runId || "").replace(/^cua:/, "") || sessionId, approvalId: event.requestId || approvalId, decision: decision === "approve" ? "allow" : "deny" }) })
    : await fetch(`${backendBase()}/api/ui/${decision}`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: event.ref.slice(9) }) });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result.ok === false) throw new Error(result.error || "The approval was not saved. Try again.");
  receiveAttention({ ...event, resolvedAt: new Date().toISOString(), read: true });
  await syncAttention();
}
export function openAttention(event) {
  let url;
  try { url = new URL(event.href, location.origin); } catch { return; }
  if (url.origin !== location.origin || !/^https?:$/.test(url.protocol)) return;
  if (chatOf(event)) url.searchParams.set("chat", chatOf(event));
  if (url.searchParams.get("cuaSessionId")) os.showPane("preview", url.searchParams.get("cuaSessionId"));
  if (!chatOf(event) && (event.kind === "mission" || event.kind === "nightshift")) os.showPane("mission", url.searchParams.get("missionId") || "nightshift");
  if (url.searchParams.get("app") === "image-studio") os.showPane("image-studio", url.searchParams.get("jobId") || "");
  else if (!url.searchParams.get("chat") && (event.kind === "job" || event.kind === "workflow")) os.showPane("agents", event.ref || "");
  // Same-origin navigation retains next-shell query parameters and its normal route handling.
  history.pushState(null, "", `${url.pathname}${url.search}${url.hash}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
  refreshChoiceRequest(event);
  if (event.id && !isPendingChoice(event)) void markAttentionRead([event.id]).catch(error => os.notify({ level: "error", message: error.message }));
  if (event.ref?.startsWith("approval:")) window.dispatchEvent(new Event("nx:notifications-open"));
}
function refreshChoiceRequest(event) {
  const chat = chatOf(event);
  if (chat && event.requestId) void import("./nxStore.js").then(({ getNx, retryThread }) => {
    const snapshot = getNx();
    const request = snapshot.runs[chat]?.pendingRequest || snapshot.threads[chat]?.pendingRequest;
    if (snapshot.threads[chat] && request?.requestId !== event.requestId) void retryThread(chat);
  });
}
function clearNotice(event) {
  refreshChoiceNotice();
  void closeAttentionNotice(event).catch(() => {});
  if (event.sessionId && event.requestId) void import("./nxStore.js").then(({ getNx, retryThread }) => {
    const snapshot = getNx(), chat = event.sessionId;
    const request = snapshot.runs[chat]?.pendingRequest || snapshot.threads[chat]?.pendingRequest;
    if (request?.requestId === event.requestId) void retryThread(chat);
  });
}
// Only choices that alerted in this window may appear here. Dismissing or
// opening this notice never changes the question or the bell's read state.
// The question of the chat you are looking at is on screen already: it waits here, and is announced once you leave without answering.
function refreshChoiceNotice() {
  const pending = attentionInbox(state.events).current.filter(event => activeChoices.has(choiceKey(event)) && state.settings.kinds[event.kind]?.in_app !== false);
  const live = new Set(pending.map(choiceKey));
  for (const key of activeChoices) if (!live.has(key)) activeChoices.delete(key);
  const shown = pending.filter(event => !shownChat || chatOf(event) !== shownChat);
  const letGo = () => { for (const event of shown) activeChoices.delete(choiceKey(event)); };
  if (!shown.length) {
    const waiting = [...activeChoices];
    os.dismiss(CHOICE_NOTICE); // runs the notice's own letGo, which is for a person's press only
    for (const key of waiting) activeChoices.add(key);
    return;
  }
  const open = () => {
    letGo();
    if (shown.length === 1) openAttention(shown[0]);
    else window.dispatchEvent(new Event("nx:notifications-open"));
  };
  os.notify({ id: CHOICE_NOTICE, level: "warning", message: shown.length === 1 ? choiceTitle(shown[0], chatTitle(shown[0])) : `${shown.length} questions need you`, sticky: true,
    action: { label: shown.length === 1 ? "Open question" : "Open questions", run: open }, onDismiss: letGo });
}
function presentChoice(event) {
  if (!isPendingChoice(event)) return;
  if (state.settings.kinds[event.kind]?.in_app !== false) { activeChoices.add(choiceKey(event)); refreshChoiceNotice(); }
  void deliverAttentionNotice({ ...event, title: choiceTitle(event, chatTitle(event)) }, state.settings.kinds[event.kind], openAttention);
}
export function receiveAttention(event, { replay = false } = {}) {
  if (!event?.id || !NOTIFICATION_KINDS[event.kind] || !["done", "failed", "needs_you"].includes(event.state)) return;
  if (replay) { void syncAttention(); return; }
  const existing = state.events.find(row => String(row.id) === String(event.id));
  if (existing?.resolvedAt && !event.resolvedAt) return; // a late raise must not resurrect an answer
  const events = merge([event]);
  const pending = attentionInbox(events).current;
  const choice = pending.find(row => String(row.id) === String(event.id));
  const fresh = choice && !seenChoices.has(choiceKey(choice));
  if (choice) seenChoices.add(choiceKey(choice));
  set({ events, unread: pending.length });
  if (event.resolvedAt) clearNotice(event);
  if (fresh) { presentChoice(choice); refreshChoiceRequest(choice); }
  refreshChoiceNotice();
  if (!choice) void refreshPresence().then(() => announce(events.find(row => String(row.id) === String(event.id)) || event));
}
export async function loadNotificationSettings() {
  try {
    const result = await attentionRequest("/settings");
    const settings = result.settings || result;
    remoteSettings = settings;
    const kinds = Object.fromEntries(Object.keys(defaults).map(kind => {
      const remote = settings.kinds?.[kind] || {};
      const legacyPhone = "done" in remote ? { phone: Boolean((settings.webPush || settings.ntfyTopic) && ["done", "failed", "needs_you"].some(state => remote[state])) } : {};
      return [kind, { ...defaults[kind], ...state.settings.kinds[kind], ...legacyPhone, ...remote }];
    }));
    set({ settings: { ...state.settings, ...settings, kinds } });
    refreshChoiceNotice();
    return settings;
  } catch (error) { set({ error: error.message }); return null; }
}
export async function changeNotificationSetting(kind, channel, enabled) {
  if (channel === "desktop" && enabled) {
    if (!isDesktopApp() && !window.Notification) throw new Error("This browser cannot show Neyvia’s notifications here. Everything still waits in the bell.");
    const permission = isDesktopApp() ? await (await nativeNotifications(openAttention)).requestPermission() : await window.Notification?.requestPermission();
    if (permission !== "granted") throw new Error("Desktop notifications are off for Neyvia. Allow them in this device’s notification settings or its browser.");
  }
  if (channel === "sound" && enabled) await armSound();
  const settings = { ...state.settings, kinds: { ...state.settings.kinds, [kind]: { ...state.settings.kinds[kind], [channel]: enabled } } };
  if (!remoteSettings) throw new Error("Connect to the PC service before changing notification preferences.");
  // Older services expose per-state phone delivery. Keep device choices local there;
  // newer services store in-app and phone channels explicitly.
  const remoteKind = remoteSettings.kinds?.[kind] || {};
  let patch = null;
  if (channel === "phone" && "done" in remoteKind && !("phone" in remoteKind)) patch = {
    ...(enabled ? { webPush: true } : {}),
    kinds: Object.fromEntries(Object.keys(defaults).map(id => [id, id === kind ? { done: enabled, failed: enabled, needs_you: enabled } :
      state.settings.kinds[id]?.phone ? remoteSettings.kinds[id] : { done: false, failed: false, needs_you: false } ])),
  };
  else if (channel in remoteKind) patch = { kinds: { [kind]: { [channel]: enabled } } };
  if (patch) {
    const result = await attentionRequest("/settings", { settings: patch });
    remoteSettings = result.settings || remoteSettings;
  }
  set({ settings });
  refreshChoiceNotice();
}
export async function saveNotificationTopic(ntfyTopic) {
  const result = await attentionRequest("/settings", { settings: { ntfyTopic } });
  remoteSettings = result.settings || remoteSettings;
  set({ settings: { ...state.settings, ntfyTopic } });
}
export async function saveNotificationDigest(digest) {
  const result = await attentionRequest("/settings", { settings: { digest } });
  remoteSettings = result.settings || remoteSettings;
  set({ settings: { ...state.settings, digest } });
}
export function startNotifications() {
  void loadNotificationSettings();
  // Reconciliation also announces a missed live result once; known choices and announced updates never repeat.
  const clock = refreshClock(() => syncAttention());
  let lastSessions, lastRuns;
  const active = () => {
    const current = getNx();
    if (current.sessions === lastSessions && current.runs === lastRuns) return;
    lastSessions = current.sessions; lastRuns = current.runs;
    clock.setActive(Object.values(current.sessions).some(row => row.status === 'working') || Object.values(current.runs).some(row => ['running', 'queued'].includes(row.state)));
  };
  active();
  const unsubscribe = subscribeNx(active);
  const unwatch = subscribeSummaryChanges((_id, event) => {
    if (['run.state', 'session.updated'].includes(event.type)) clock.nudge();
  });
  const visible = () => { if (!document.hidden) clock.nudge(); void refreshPresence(); };
  clock.nudge();
  const arm = () => { if (Object.values(state.settings.kinds).some(row => row.sound)) void armSound().catch(() => {}); };
  window.addEventListener("pointerdown", arm, { once: true });
  window.addEventListener("keydown", arm, { once: true });
  const refresh = () => { void syncAttention(); };
  window.addEventListener("online", refresh);
  // The device's own notification was pressed (notificationNavigation.js): the same as pressing it in the bell.
  const pressed = event => {
    event.preventDefault();
    openAttention(state.events.find(item => new URL(item.href || "", location.href).href === event.detail) || { href: event.detail });
  };
  window.addEventListener("neyvia:open-address", pressed);

  document.addEventListener("visibilitychange", visible);
  if (isDesktopApp()) void nativeNotifications(openAttention).catch(() => {});
  return () => { clock.stop(); pops.close(); unsubscribe(); unwatch(); window.removeEventListener("online", refresh); window.removeEventListener("neyvia:open-address", pressed); document.removeEventListener("visibilitychange", visible); window.removeEventListener("pointerdown", arm); window.removeEventListener("keydown", arm); stopNotificationSound(); };
}

// A service-worker reply may arrive while this window is in the background.
globalThis.navigator?.serviceWorker?.addEventListener("message", event => {
  if (event.data?.type === "neyvia:question-answered") {
    void syncAttention();
    void import("./nxStore.js").then(({ loadList }) => loadList({ fresh: true }));
  }
});
