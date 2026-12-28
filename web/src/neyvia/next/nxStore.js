import { answerKey, rememberConfirmedAnswer } from "./nxAnswerReceiptsModel.js";
import { mergeJudge, withModelPolicy } from "./nxJudgeModel.js";
import { interruptAndSend, mergeSteerReceipt, openPending, sessionForRun, steerCanWait, steerUntilReady } from "./nxTurnControl.js";
import { orderLiveItem, presentSession } from "./nxChatPresentation.js";
import { useSyncExternalStore } from "react";
import { checkSessionEvent } from "./nxSessionChecks.js";
import { backendBase, callNx, isDesktopApp, subscribeEvents, usesFixtures } from "./nxApi.js";
import { connectionSnapshot, subscribeConnection } from "./nxServiceFetch.js";
import { hurryChat } from "../nxConnectionBudget.js";
import { listCacheKey, readListCache, saveListCache, reconcileListSnapshot, snapshotMatches } from './nxListCache.js';
import { stableIds } from './nxOverviewPresentation.js';
import { sendIdentity } from "./nxComposerModel.js";
import { forgetPending, isRetry } from "./nxDeviceContinuity.js";
import { planFromPage } from "./nxPlanModel.js";
import { dropCachedPage, readCachedPage, saveCachedPage } from "./nxThreadCache.js";
import { summaryChanged } from "./nxSummaryCadence.js";
import { cachedProviderOptions, expireProviderOptions } from "./nxProviderOptions.js";
import { previousSentMessage, retryText } from "./nxSentMessages.js";
import { fullMode, savedTurnAccess } from "./nxAccessModel.js";
import { dangerSnapshot, updateDanger } from "./nxDangerState.js";
import { observeWorkChanges } from "./nxLiveWorkModel.js";
import { isReport, placeReports } from "./nxReportPlace.js";
import { providerName } from "./nxRowRecognition.js";

// Single client-side store for the control UI. The backend is the source of
// truth; this only mirrors the list, open threads and live runs, and applies
// the cursor-ordered event stream on top.

const ACTIVE = new Set(["queued", "running", "waiting_approval", "waiting_input"]);
export const isRunActive = run => Boolean(run && ACTIVE.has(run.state));

const cacheKey = listCacheKey(backendBase(), usesFixtures());
const cachedList = readListCache(cacheKey);
let state = {
  connection: "connecting",
  host: null,
  list: { status: cachedList ? "cached" : "idle", error: "", sources: [], total: cachedList?.rows.length || 0, cachedAt: cachedList?.at || null },
  sessions: Object.fromEntries((cachedList?.rows || []).map(row => [row.id, presentSession(row)])),
  // By date again, not as saved: lists saved before 25 Dec could hold a month-old chat above today's.
  order: stableIds(Object.fromEntries((cachedList?.rows || []).map(row => [row.id, row]))),
  threads: {},
  // What the lists read (sidebar, Home, bell, headline): the same threads, but words streaming into one chat reach
  // them at most every 2 s. Before, every streamed frame redrew every list in the app (15 Dec: 95% of the work).
  listThreads: {},
  runs: {},
  feedback: {}, // runId -> {verdict, at, lessons: {lessonId: {state, title}}} from after-task feedback (plan 20 C9)
  amplify: {}, // sessionId -> last prompt.amplified|edited|consumed event (plan 20 C14)
  amplifyLearning: {}, // amplificationId -> {state, reason, lessonIds}: where Paul's edit went (C9 lesson gate)
};
const listeners = new Set();

// Streamed words are applied once per frame (12 Nov): one state change per provider delta re-rendered the whole
// thread for every word. Any other change first applies what is waiting, so the order of events is unchanged.
const pendingDeltas = new Map(); // session id -> Map(item id -> text)
let deltaTimer = null, flushingDeltas = false, listTimer = null;
function flushDeltas() {
  if (deltaTimer) { (typeof cancelAnimationFrame === "function" && deltaTimer.frame ? cancelAnimationFrame(deltaTimer.frame) : clearTimeout(deltaTimer.timeout)); deltaTimer = null; }
  if (!pendingDeltas.size || flushingDeltas) return;
  flushingDeltas = true;
  try {
    const waiting = [...pendingDeltas]; pendingDeltas.clear();
    for (const [sid, byItem] of waiting) withThread(sid, current => {
      let items = current.items, copied = false;
      for (const [itemId, text] of byItem) {
        const index = items.findIndex(item => item.id === itemId);
        if (index < 0) continue;
        if (!copied) { items = items.slice(); copied = true; }
        const item = items[index];
        const field = item.kind === "reasoning" ? "summary" : item.kind === "tool" ? "output" : "text";
        items[index] = { ...item, streaming: true, data: { ...item.data, [field]: `${item.data?.[field] || ""}${text}` } };
      }
      return copied ? { items } : {};
    });
  } finally { flushingDeltas = false; }
}
function queueDelta(sid, itemId, text) {
  if (!sid || !itemId || !text) return;
  const byItem = pendingDeltas.get(sid) || new Map();
  byItem.set(itemId, (byItem.get(itemId) || "") + text);
  pendingDeltas.set(sid, byItem);
  if (deltaTimer) return;
  const visible = typeof document === "undefined" || !document.hidden;
  deltaTimer = visible && typeof requestAnimationFrame === "function"
    ? { frame: requestAnimationFrame(() => { deltaTimer = null; flushDeltas(); }) }
    : { timeout: setTimeout(() => { deltaTimer = null; flushDeltas(); }, 50) };
}

// A chat being opened draws before the lists hear of it: they sort and group every chat again (40 to 100 ms), and did so
// between the press and the words.
let wordsFirst = false, listsSoon = false;
function setWordsFirst(patch) {
  wordsFirst = true;
  try { set(patch); } finally { wordsFirst = false; }
}
function tellListsSoon() {
  if (listsSoon) return;
  listsSoon = true;
  afterPaint(() => { listsSoon = false; if (state.listThreads !== state.threads && !onlyStarted()) set({ listThreads: state.threads }); });
}
// A chat that has only started loading shows nothing in any row: the lists wait for its words (each time they heard of
// it they sorted every chat again, 40 to 60 ms, while the words were still on their way).
const started = thread => thread?.status === "loading" && !thread.items?.length;
function onlyStarted() {
  for (const id of new Set([...Object.keys(state.threads), ...Object.keys(state.listThreads)])) {
    if (state.threads[id] !== state.listThreads[id] && !started(state.threads[id])) return false;
  }
  return true;
}
function afterPaint(work) {
  const then = () => setTimeout(work, 0);
  if (globalThis.document && !document.hidden && typeof requestAnimationFrame === "function") requestAnimationFrame(then); else then();
}

function set(patch) {
  if (pendingDeltas.size && !flushingDeltas) flushDeltas();
  const before = state.threads;
  state = { ...state, ...observeWorkChanges(state, typeof patch === "function" ? patch(state) : patch) };
  if (state.threads !== before) {
    if (wordsFirst) tellListsSoon();
    else if (!flushingDeltas) state.listThreads = state.threads;
    else listTimer ||= setTimeout(() => { listTimer = null; set({ listThreads: state.threads }); }, 2000);
    rememberPages(before);
  }
  for (const listener of listeners) listener();
}

/** Who answers in a chat, by the name its header shows; "" (Neyvia) for one of Neyvia's own. */
const agentOf = id => { const app = state.sessions[id]?.category === "connected" ? state.sessions[id].app : ""; return app ? providerName(app) : ""; };
// Live rows (events, a send, a steer) update the saved last page too, so the next open starts from them.
function rememberPages(before) {
  for (const [id, thread] of Object.entries(state.threads)) {
    if (thread !== before[id] && thread?.status === "ready" && !thread.fromCache && thread.items !== before[id]?.items && !isFixtureId(id)) {
      saveCachedPage(id, thread, agentOf(id));
    }
  }
}

export function useNx(selector) {
  return useSyncExternalStore(
    listener => { listeners.add(listener); return () => listeners.delete(listener); },
    () => selector(state),
  );
}

export const getNx = () => state;
export const subscribeNx = listener => { listeners.add(listener); return () => listeners.delete(listener); };

function sortOrder(sessions) {
  return stableIds(Object.fromEntries(Object.entries(sessions).filter(([, row]) => row.origin !== 'neyvia-harness')), state.order);
}

function withThread(id, update) {
  const current = state.threads[id];
  if (!current) return;
  set({ threads: { ...state.threads, [id]: { ...current, ...update(current) } } });
}

/** The words of a sent message. Files come back as "Attached file: <path>" lines under them, which the row shown while sending has not got. */
const sentWords = item => String(item.data?.text || "").split("\n\nAttached file: ")[0];

export function insertItem(items, item, { live = false } = {}) {
  // Saved pages already have authoritative sequence numbers. Only foreign live
  // counters need reconciling with their saved byte-offset sequence space.
  if (live) item = orderLiveItem(items, item);
  const next = items.filter(existing => existing.id !== item.id && !(existing.optimistic && !item.optimistic
    && item.kind === "user" && sentWords(existing) === sentWords(item) && Number(item.seq) >= Number(existing.seq)));
  let index = next.length;
  while (index > 0 && Number(next[index - 1].seq) > Number(item.seq)) index -= 1;
  next.splice(index, 0, item);
  return placeReports(next);
}

export function nextMessageSequence(items) {
  return Math.max(-1, ...items.map(item => Number(item.seq) || 0)) + 1;
}

let lastQuery = "";

let listRetries = 0;
let observeRetries = 0;
const listRequests = new Map();
// Chats the PC announced live (session.updated) in the last few minutes: a list read that started before the chat
// existed, or a source that hasn't written it yet (Codex's state database lags its live events), must not drop them.
const LIVE_GRACE_MS = 3 * 60 * 1000;
const liveSeen = new Map();
// The event stream can stay connected while a separate list request fails.
// In that case there will be no stream resync to repair the failed snapshot.
subscribeConnection(() => {
  if (!connectionSnapshot() && state.list.status === "error" && state.list.code === "network") void loadList();
});
export function loadList({ query = lastQuery, fresh = false, settle = false } = {}) {
  lastQuery = query;
  // Asked for again, the list comes at once from what the PC last knew; an app still looking (`refreshing`) is waited
  // for by one second read behind it. Who needs a chat that was just made (`fresh`) waits for every app.
  // Archived chats come along: the sidebar folds them away under Archived, and search finds them.
  const whole = { query, limit: 300, includeArchived: true }, payload = settle || fresh ? whole : { ...whole, quick: true };
  // The shell and sidebar may mount together. Share only the exact owner read
  // in the same transport context; a different search still starts immediately.
  const named = body => JSON.stringify(["connected_sessions_list_command", body,
    backendBase(), isDesktopApp(), globalThis.window?.location?.origin || ""]);
  const identity = named(payload);
  const pending = listRequests.get(identity) || listRequests.get(named(whole)); // a full read under way answers both
  // A read already under way may have started before the chat that asks for a fresh one: read again after it.
  if (pending) return fresh ? pending.then(() => query === lastQuery ? loadList({ query, settle: true }) : null) : pending;
  const request = (async () => {
    set(current => ({ list: { ...current.list, status: current.list.status === "ready" ? "refreshing" : "loading", error: "" } }));
    // A slow provider list must not hold back a native reply's push stream.
    // Cursor resync and liveSeen already reconcile events beside the snapshot.
    startLive();
    try {
      const result = await callNx("connected_sessions_list_command", payload);
      if (query !== lastQuery) return;
      // The PC answers in pages; the sidebar holds every chat, not only the first page (642 chats showed 300).
      const rows = (result?.sessions || []).map(presentSession);
      const coverage = new Map((result?.sources || []).map(source => [source.app, source]));
      const publish = () => {
        set(current => {
          const partial = reconcileListSnapshot(current.sessions, rows, [...coverage.values()], false, result?.host || current.host);
          return { host: result?.host || current.host,
          sessions: { ...current.sessions, ...partial }, order: query ? current.order : sortOrder({ ...current.sessions, ...partial }),
          list: { ...current.list, query, matches: query ? snapshotMatches(partial, rows, query) : null, status: "ready", error: "", sources: [...coverage.values()], searchCoverage: result?.searchCoverage || null, total: result?.total ?? rows.length } };
        });
      };
      publish();
      let offset = result?.nextOffset;
      for (let pages = 1; offset != null && pages < 20; pages += 1) {
        const page = await callNx("connected_sessions_list_command", { ...payload, offset });
        if (query !== lastQuery) return;
        for (const source of page?.sources || []) {
          if (coverage.get(source.app)?.available !== false) coverage.set(source.app, source);
        }
        rows.push(...(page?.sessions || []).map(presentSession));
        publish();
        offset = page?.nextOffset;
      }
      const sources = [...coverage.values()];
      const behind = new Set(sources.filter(source => source.refreshing).map(source => source.app));
      const snapshot = reconcileListSnapshot(state.sessions, rows, sources, offset == null, result?.host || state.host);
      // An app still looking has not said a chat is gone: what is known of it stays until it has.
      if (behind.size) {
        for (const [id, row] of Object.entries(state.sessions)) if (!snapshot[id] && behind.has(row.app) && row.origin !== "neyvia-harness") snapshot[id] = row;
        setTimeout(() => { if (query === lastQuery) void loadList({ query, settle: true }); }, 500);
      }
      const sessions = query ? { ...state.sessions, ...snapshot } : snapshot;
      const graceFrom = Date.now() - LIVE_GRACE_MS;
      for (const [id, seenAt] of liveSeen) {
        if (seenAt < graceFrom) liveSeen.delete(id);
        else if (!sessions[id] && state.sessions[id] && !state.sessions[id].archived && state.sessions[id].origin !== "neyvia-harness" && !query) sessions[id] = state.sessions[id];
      }
      const order = query ? state.order : sortOrder(sessions);
      // A chat opened directly (a link, or one the list hides) keeps its details while it is open.
      for (const id of Object.keys(state.threads)) if (!sessions[id] && state.sessions[id]) sessions[id] = state.sessions[id];
      set({
        host: result?.host || state.host,
        eventCursor: !query && typeof result?.cursor === "number" ? result.cursor : state.eventCursor || 0,
        sessions,
        order,
        list: { status: "ready", query, matches: query ? snapshotMatches(snapshot, rows, query) : null, error: "", sources, searchCoverage: result?.searchCoverage || null, total: result?.total ?? Object.keys(sessions).length, cachedAt: query ? state.list.cachedAt : null },
      });
      if (!query) saveListCache(cacheKey, order.map(id => sessions[id]));
      // A source that was still starting up gets quiet retries (3, 6, 12, 24, 30 s...): after a reboot Codex can
      // take a couple of minutes to list its chats.
      const slow = sources.some(source => source.available === false && (source.state === "loading" || /in time/i.test(source.reason || "")));
      if (slow && listRetries < 8) { setTimeout(() => void loadList(), Math.min(30000, 3000 * 2 ** listRetries)); listRetries += 1; }
      else if (!slow) listRetries = 0;
      // The PC observes chat folders (project, repository, worktree) in the background: read again so chats move
      // to their projects once it knows, instead of waiting for the next unrelated refresh.
      const observing = rows.some(row => row?.cwd && row.project_known == null); // not observed yet
      // Backs off (4, 8, 16, 30, 30 s): a first scan of a few hundred folders takes about a minute.
      if (observing && observeRetries < 5) { setTimeout(() => void loadList(), Math.min(30000, 4000 * 2 ** observeRetries)); observeRetries += 1; }
      else if (!observing) observeRetries = 0;
    } catch (error) {
      if (query !== lastQuery) return;
      set(current => ({ list: { ...current.list, status: "error", error: error?.message || "Chats could not be loaded.", code: error?.code || "" } }));
    } finally {
      listRequests.delete(identity);
    }
  })();
  listRequests.set(identity, request);
  return request;
}

// Chats on the owner's other PCs (one network): this PC lists them under pc:<that PC>:<chat> ids and runs every
// read, send, steer and stop for them through that PC, so they open and continue like a chat here.
export const isOtherPc = session => Boolean(session?.pc) || String(session?.id ?? session ?? "").startsWith("pc:");
export const otherPcs = (members, host) => (members || []).filter(member => !host?.deviceId || member?.id !== host.deviceId);
let networkRead = null;
export function loadNetworkChats(expand = null) {
  if (networkRead) return expand ? networkRead.then(() => loadNetworkChats(expand)) : networkRead;
  networkRead = (async () => {
    try {
      // Remember the depth in this window. A refresh must not hide a chat
      // the person just found. A new computer starts with the short list.
      const depths = Object.fromEntries((state.network || []).flatMap(member => {
        const wanted = member.id === expand ? Math.min(member.total, member.loaded + 300) : member.loaded;
        return wanted > 60 ? [[member.id, wanted]] : [];
      }));
      const result = await callNx("connected_network_chats_command", Object.keys(depths).length ? { depths } : {});
      // This PC is never one of "the other PCs" (a copied devices folder still lists it): the chat list's host and the
      // PCs list now name it by the same id (Release QA H5), so its own chats never show twice under pc: ids.
      const members = otherPcs(result?.members, state.host);
      const rows = members.flatMap(member => member.sessions || []).map(presentSession);
      set(current => {
        const sessions = { ...current.sessions };
        // A PC that left the network takes its chats with it (one still open stays until it is closed).
        for (const [id, row] of Object.entries(sessions)) if (row.pc && !current.threads[id]) delete sessions[id];
        for (const row of rows) sessions[row.id] = { ...sessions[row.id], ...row };
        const network = members.map(({ sessions: items, ...member }) => {
          const loaded = items?.length || 0;
          const stalled = member.online && depths[member.id] > loaded && member.total > loaded;
          return { ...member, loaded, more: !stalled && member.more !== false && member.total > loaded };
        });
        return { sessions, order: sortOrder(sessions), network };
      });
      return true;
    } catch {
      return false; // keep the current list on a failed refresh
    } finally {
      networkRead = null;
    }
  })();
  return networkRead;
}

/** Read the other PCs' chats now and every 30 s while the page is in view. */
export function startNetworkChats() {
  void loadNetworkChats();
  const timer = setInterval(() => { if (!document.hidden) void loadNetworkChats(); }, 30000);
  const onShow = () => { if (!document.hidden) void loadNetworkChats(); };
  document.addEventListener("visibilitychange", onShow);
  return () => { clearInterval(timer); document.removeEventListener("visibilitychange", onShow); };
}

// One opening asks up to three times: the row is hovered, then pressed, then the chat's page mounts. An answer asked for
// in the last seconds serves them all while the live link is up and nothing was reported about the chat since.
const FRESH_MS = 4000;
const answered = new Map(); // id -> { at, clock } of the last read that came back, from when it was sent
const openedAt = new Map();
const upToDate = id => {
  const last = answered.get(id);
  return Boolean(last) && state.connection === "live" && Date.now() - last.at < FRESH_MS && (touchedAt.get(id) || 0) <= last.clock;
};

// Since when a chat's known words are being checked against the PC (NxKnownUntil shows it when that takes long). Kept
// beside the store: in it, every press redrew every list in the app before the chat itself.
const checks = new Map(), checkListeners = new Set();
const knownAt = new Map(); // id -> when the PC last said what the chat holds
export const wordsKnownAt = id => knownAt.get(id) || 0;
function noteCheck(id, at) {
  if ((checks.get(id) || 0) === at) return;
  if (at) checks.set(id, at); else checks.delete(id);
  for (const listener of checkListeners) listener();
}
export const useCheckedSince = id => useSyncExternalStore(
  listener => { checkListeners.add(listener); return () => checkListeners.delete(listener); }, () => checks.get(id) || 0);

let lastOpened = ""; // the chat the person is on: only its read takes the line to the PC that is kept for them

/** Read a chat and keep it known. `hovered`: only reached for, so its read waits its turn until the chat is pressed. */
export async function openThread(id, { hovered = false } = {}) {
  if (!id) return;
  if (!hovered) { lastOpened = id; openedAt.set(id, Date.now()); hurryChat(id); }
  const existing = state.threads[id];
  if (existing && (existing.status === "ready" || existing.status === "loading" || existing.items?.length)) {
    if (existing.status === "ready" && !existing.fromCache && upToDate(id)) return;
    // Re-read quietly so a thread opened earlier catches up after a reconnect. A chat already on screen
    // is never blanked back to the skeleton (a failed read keeps its messages). NxKnownUntil says so when it is late.
    if (existing.items?.length && !checks.has(id) && !isFixtureId(id)) noteCheck(id, Date.now());
    return refreshThread(id);
  }
  setWordsFirst({ threads: { ...state.threads, [id]: { status: "loading", error: "", items: [], context: null, hasEarlier: false } } });
  const read = refreshThread(id);
  // The page this screen showed last time appears at once while the PC answers (nxThreadCache.js).
  if (!isFixtureId(id)) {
    void readCachedPage(id).then(page => {
      if (!page || state.threads[id]?.status !== "loading") return;
      knownAt.set(id, page.savedAt);
      noteCheck(id, Date.now());
      for (const item of page.items) savedRows.add(item);
      setWordsFirst(current => ({
        // A message sent before the saved page arrived stays, after the saved history.
        threads: { ...current.threads, [id]: { ...current.threads[id], status: "ready", error: "", items: mergeItems(page.items, current.threads[id]?.items || []),
          hasEarlier: page.hasEarlier, context: current.threads[id]?.context || page.context || null, cursor: null, fromCache: true } },
      }));
    });
  }
  await read;
}

// Live events are newer than any read that started before them. A read that
// comes back late must not roll a finished run back to "running" or a new
// title back to "New conversation", so each session remembers the last
// event applied to it and reads only fill in what events have not covered.
let eventClock = 0;
const touchedAt = new Map();
function touch(id) { eventClock += 1; if (id) touchedAt.set(id, eventClock); }

function mergeItems(read, live) {
  const byId = new Map(read.map(item => [item.id, item]));
  const readSeq = nextMessageSequence(read);
  const readAt = Date.parse(read.findLast(item => item.at)?.at);
  let liveSeq = null;
  for (const item of live) {
    if (item.optimistic) {
      // Matching words in an older turn are not a delivery receipt. When a saved request has no
      // timestamp, keep waiting for its live echo.
      const delivered = read.some(other => other.kind === "user" && other.data?.text === item.data?.text
        && Date.parse(other.at) >= Date.parse(item.at));
      if (!delivered) {
        // Send can precede the first history read: its sequence was reserved without that history,
        // so keep the new turn after the read.
        liveSeq = Math.max(readSeq, Number(item.seq), (liveSeq ?? -1) + 1);
        byId.set(item.id, { ...item, seq: liveSeq });
      }
      continue;
    }
    const known = byId.get(item.id);
    if (!known || item.streaming) {
      // A live echo that replaced the optimistic row can carry a counter smaller than the saved
      // transcript's offsets; a row newer than the read stays after it.
      const afterRead = !known && (liveSeq != null || Date.parse(item.at) >= readAt);
      const seq = afterRead ? (liveSeq = Math.max(readSeq, Number(item.seq), (liveSeq ?? -1) + 1)) : item.seq;
      byId.set(item.id, known ? { ...item, seq: known.seq } : { ...item, seq });
    }
  }
  return placeReports([...byId.values()].sort((a, b) => Number(a.seq) - Number(b.seq)));
}

// Rows that came from this browser's copy of a chat, not from the PC in this visit (nxThreadCache.js).
const savedRows = new WeakSet();

/** What stays of a saved copy once the PC answered: the history that joins the answer's first row without a gap, and
 *  what arrived live meanwhile. Anything else in the copy is gone from the chat or has messages missing after it. */
function keptOfSaved(items, fresh) {
  // The answer carries every Brief card of the chat, also those of messages before its first row: they say nothing here.
  const first = fresh.find(item => !isReport(item)), cards = new Set(fresh.filter(isReport).map(item => item.id));
  const joins = first ? items.findIndex(item => item.id === first.id && item.seq === first.seq) : -1;
  return { older: items.slice(0, Math.max(0, joins)).filter(item => !cards.has(item.id)), live: items.filter(item => !savedRows.has(item)) };
}

// The tour plays real chat components on example threads under "tour:" ids: written
// into temporary client state (never the ordered session list), never sent to the PC.
const FIXTURE = /^tour:/;
export const isFixtureId = id => FIXTURE.test(String(id || ""));
/** Show an example thread (and run) under a "tour:" id, for the tour's real chat scenes. */
export function stageFixture(id, { thread, run = null, session = null }) {
  if (!isFixtureId(id)) throw new Error("Example threads use a tour: id");
  set(current => {
    const runs = { ...current.runs };
    if (run) runs[id] = run; else delete runs[id];
    return {
      ...(session ? { sessions: { ...current.sessions, [id]: session } } : {}),
      threads: { ...current.threads, [id]: { status: "ready", error: "", context: null, hasEarlier: false, plan: null, planSeq: null, ...thread } },
      runs,
    };
  });
}
export function clearFixture(id) {
  if (!isFixtureId(id)) return;
  set(current => {
    const sessions = { ...current.sessions }; delete sessions[id];
    const threads = { ...current.threads };
    const runs = { ...current.runs };
    delete threads[id];
    delete runs[id];
    return { threads, runs, sessions };
  });
}

// A read that fails because the PC or the chat's app is still starting (after a reboot, a service restart, a busy
// list) is retried by itself with backoff (2, 4, 8, 16, 30 s...) for about three minutes, instead of leaving
// "This chat couldn't be opened" on screen until someone clicks away and back.
const TRANSIENT_READ_CODES = new Set(["network", "adapter_busy", "adapter_timeout", "adapter_unavailable", "rpc_timeout",
  "app_server_starting", "app_server_backoff", "app_server_stopped", "app_server_closed"]);
const READ_RETRY_LIMIT = 9;
const readRetries = new Map();
export const isTransientReadError = error => TRANSIENT_READ_CODES.has(error?.code) || [502, 503, 504].includes(error?.status);

export function retryThread(id) {
  readRetries.delete(id);
  set(current => current.threads[id] ? { threads: { ...current.threads, [id]: { ...current.threads[id], status: current.threads[id].items?.length ? "ready" : "loading" } } } : {});
  return refreshThread(id);
}

// One read per chat at a time: the shell, a pane and a reconnect asking together share it (a second read of the
// same chat used to be refused as busy and retried seconds later, 21 Oct).
const threadReads = new Map();
/** Settles when the read of this chat under way has answered (at once when there is none); never fails. */
export const chatRead = id => Promise.resolve(threadReads.get(id)).catch(() => {});
function refreshThread(id) {
  if (isFixtureId(id)) return Promise.resolve();
  if (threadReads.has(id)) return threadReads.get(id);
  const read = readThread(id).finally(() => threadReads.delete(id));
  threadReads.set(id, read);
  return read;
}

// The same for the chat itself: a message that did not change keeps its object, so its row is not drawn again; going back
// to a chat nothing happened in redraws neither it nor the lists.
function withSameThread(threads, id, next) {
  const known = threads[id], before = new Map((known?.items || []).map(item => [item.id, item]));
  const items = next.items.map(item => {
    const old = before.get(item.id);
    return old && (old === item || JSON.stringify(old) === JSON.stringify(item)) ? old : item;
  });
  const same = known && items.length === known.items?.length && items.every((item, index) => item === known.items[index])
    && [...new Set([...Object.keys(known), ...Object.keys(next)])]
      .every(key => key === "items" || key === "cursor" || (known[key] || null) === (next[key] || null) || JSON.stringify(known[key]) === JSON.stringify(next[key]));
  if (!same) return { ...threads, [id]: { ...next, items } };
  known.cursor = next.cursor; // where the next follow read starts: nothing draws it
  return threads;
}

// A read that repeats what is known changes nothing: the same map means the shell and every list stay as drawn (each
// redraw took 40 to 100 ms right after the words arrived). Once a minute the repeat counts as a fresh observation.
const OBSERVED_MS = 60000;
function withNews(map, id, next, whole = false) {
  const known = map[id];
  const same = known && Date.now() - (known.workObservedAt || 0) < OBSERVED_MS
    && Object.keys(next).every(key => key === "workObservedAt" || known[key] === next[key] || JSON.stringify(known[key]) === JSON.stringify(next[key]))
    && (!whole || Object.keys(known).every(key => key === "workObservedAt" || known[key] === undefined || key in next));
  return same ? map : { ...map, [id]: whole ? next : { ...known, ...next } };
}

// After an outage every chat this screen holds may have moved on. The ones opened last are read at once, the others one
// after another behind them: all at once (a day's worth of chats) kept the chat being looked at waiting in its own queue.
let resyncs = 0;
async function resyncThreads() {
  const round = resyncs += 1;
  answered.clear();
  const ids = Object.keys(state.threads).sort((a, b) => (openedAt.get(b) || 0) - (openedAt.get(a) || 0));
  for (const id of ids.slice(0, 3)) void refreshThread(id);
  for (const id of ids.slice(3)) {
    if (round !== resyncs) return;
    if (state.threads[id]) await refreshThread(id);
  }
}

async function readThread(id) {
  const startedAt = eventClock, askedAt = Date.now();
  try {
    // Ahead of the screen's background polls in the browser's request queue when it is the chat the person waits on.
    const page = await callNx("connected_session_read_command", { id, limit: 40, recent: true }, id === lastOpened ? { priority: "high" } : {});
    noteCheck(id, 0); // before a new chat's id becomes its final one
    const canonicalId = page?.redirectSessionId || page?.session?.id || id;
    if (canonicalId !== id) { adoptStartedSession(id, canonicalId); id = canonicalId; }
    if (page?.run) page.items = withModelPolicy(page.items || [], page.run);
    readRetries.delete(id);
    if (page?.plan_pending) setTimeout(() => void refreshThread(id), 700);
    const stale = (touchedAt.get(id) || 0) > startedAt;
    answered.set(id, { at: askedAt, clock: startedAt });
    knownAt.set(id, askedAt);
    setWordsFirst(current => {
      const known = current.threads[id], fresh = placeReports(page?.items || []), saved = known?.fromCache ? keptOfSaved(known.items, fresh) : null;
      const olderLoaded = saved ? saved.older.length > 0 : Boolean(known?.olderLoaded);
      return {
      threads: withSameThread(current.threads, id, {
          status: "ready", error: "",
          transportTruncated: stale && Boolean(current.threads[id]?.transportTruncated),
          items: saved ? saved.live.length ? mergeItems(fresh, [...saved.older, ...saved.live]) : placeReports([...saved.older, ...fresh])
            : stale || olderLoaded || known?.items?.some(item => item.optimistic) ? mergeItems(fresh, known?.items || []) : fresh,
          olderLoaded,
          // A newer live report wins a racing read. Otherwise an explicit
          // unknown report clears the old model's meter too.
          context: stale ? current.threads[id]?.context || null
            : page && "context" in page ? page.context : current.threads[id]?.context || null,
          hasEarlier: olderLoaded ? known.hasEarlier : Boolean(page?.has_earlier ?? page?.hasEarlier),
          loadingEarlier: false,
          cursor: page?.cursor ?? null,
          // The agent's checklist as the backend folded it; live items after planSeq fold on top (nxPlanModel).
          ...planFromPage(page, current.threads[id]),
          // A question the chat is waiting on, kept by the PC with no live run (after a reload or a restart).
          pendingRequest: page?.pendingRequest || null,
          answeredRequests: page?.answeredRequests || current.threads[id]?.answeredRequests || [],
          judge: stale ? mergeJudge(page?.judge, current.threads[id]?.judge) : mergeJudge(current.threads[id]?.judge, page?.judge),
          fromCache: false,
      }),
      sessions: page?.session && !stale && !current.sessions[id] ? { ...current.sessions, [id]: presentSession(page.session) } : current.sessions,
      runs: page?.run && !(stale && current.runs[id]) ? withNews(current.runs, id, page.run, true) : current.runs,
      };
    });
    // Its row in the lists follows the words, unless an event said something newer meanwhile.
    if (page?.session) afterPaint(() => {
      if ((touchedAt.get(id) || 0) > startedAt) return;
      const sessions = withNews(state.sessions, id, presentSession(page.session));
      if (sessions !== state.sessions) set({ sessions });
    });
    if (stale && state.threads[id]?.transportTruncated) recoverTruncatedThread(id);
    saveCachedPage(id, state.threads[id], agentOf(id));
  } catch (error) {
    noteCheck(id, 0);
    if (error?.status === 404 || error?.code === "session_not_found") dropCachedPage(id);
    const tries = readRetries.get(id) || 0;
    const retrying = isTransientReadError(error) && tries < READ_RETRY_LIMIT;
    if (retrying) {
      readRetries.set(id, tries + 1);
      setTimeout(() => { if (readRetries.has(id) && state.threads[id]?.status === "error") void refreshThread(id); }, Math.min(30000, 2000 * 2 ** tries));
    } else {
      readRetries.delete(id);
    }
    set(current => ({
      threads: { ...current.threads, [id]: { ...(current.threads[id] || { items: [] }), status: "error", error: error?.message || "This chat could not be read.", code: error?.code || "", retrying } },
    }));
    // The history can be unreadable while its own turn keeps the app busy (9 Nov: "the site" ran 2.5 h with every
    // read timing out, so the chat had no run and no Stop). The run itself needs no app: fetch it on its own.
    if (error?.status !== 404 && error?.code !== "session_not_found") {
      callNx("connected_session_read_command", { id, runOnly: true }, { priority: "high" }).then(page => {
        if (!page?.run) return;
        set(current => ({ runs: { ...current.runs, [id]: current.runs[id]?.runId === page.run.runId ? { ...current.runs[id], ...page.run } : page.run } }));
      }, () => {});
    }
  }
}

// Transcript-backed providers can advance their saved history without emitting
// item events, even when Neyvia owns the run (for example Claude's terminal
// transport). Follow the open chat with its cheap incremental cursor as well.
const followBusy = new Set();
export function isWorkingElsewhere(session, run) {
  // A chat on another PC sends no live events here at all: follow it while it or its run works.
  if (isOtherPc(session)) return isRunActive(run) || ["working", "waiting_approval", "waiting_input"].includes(session.status);
  if (!session || isRunActive(run)) return false;
  const working = ["working", "waiting_approval", "waiting_input"].includes(session.status);
  return working && session.live_owner !== "neyvia" && ["codex", "claude-code"].includes(session.app);
}

export function needsTranscriptFollow(session, run) {
  return isWorkingElsewhere(session, run)
    || Boolean(session && ["codex", "claude-code", "neyvia"].includes(session.app) && isRunActive(run));
}

export async function followThread(id) {
  const readId = id;
  const thread = state.threads[id];
  if (!thread || thread.status !== "ready" || followBusy.has(id)) return;
  followBusy.add(id);
  const startedAt = eventClock;
  try {
    const page = await callNx("connected_session_read_command", { id, limit: 160, ...(thread.cursor ? { cursor: thread.cursor } : {}) });
    const canonicalId = page?.redirectSessionId || page?.session?.id || id;
    if (canonicalId !== id) { adoptStartedSession(id, canonicalId); id = canonicalId; }
    if ((touchedAt.get(id) || 0) > startedAt) return;  // a live event got there first; the next round catches up
    set(current => {
      const existing = current.threads[id];
      if (!existing) return {};
      let items = existing.items;
      const replacedTurn = page?.replace_turn_id;
      if (replacedTurn) items = items.filter(item => item.id !== replacedTurn && !item.id.startsWith(`${replacedTurn}#`));
      for (const item of page?.items || []) items = insertItem(items, item);
      for (const item of page?.updated_items || []) items = insertItem(items, item);
      // With no live events (a chat on another PC), the read is what replaces the message shown while it was sent.
      const delivered = new Set(items.filter(item => item.kind === "user" && !item.optimistic).map(sentWords));
      if (items.some(item => item.optimistic && delivered.has(sentWords(item)))) items = items.filter(item => !item.optimistic || !delivered.has(sentWords(item)));
      return {
        threads: { ...current.threads, [id]: { ...existing, items, cursor: page?.cursor ?? existing.cursor, context: page && "context" in page ? page.context : existing.context, judge: mergeJudge(existing.judge, page?.judge), ...planFromPage(page, existing) } },
        sessions: page?.session ? { ...current.sessions, [id]: { ...current.sessions[id], ...presentSession(page.session) } } : current.sessions,
        // Missing live events may hide a lifecycle change too. The event clock
        // above prevents this older read from overwriting a newer live event.
        runs: page && "run" in page ? { ...current.runs, [id]: page.run || null } : current.runs,
      };
    });
  } catch {
    /* the next round tries again */
  } finally {
    followBusy.delete(readId);
  }
}

export async function loadEarlier(id) {
  const thread = state.threads[id];
  if (!thread?.hasEarlier || thread.loadingEarlier || !thread.items.length) return false;
  withThread(id, () => ({ loadingEarlier: true }));
  // Never from a Brief card: its number is not the chat's, and reading before it found nothing.
  const oldest = items => items.find(item => !isReport(item)) || items[0];
  const first = oldest(thread.items);
  try {
    const page = await callNx("connected_session_read_command", { id, beforeSeq: first.seq, limit: 160 });
    withThread(id, current => {
      // A fresh answer can have replaced a saved copy meanwhile: these rows end where the copy began, not where the chat does now.
      if (oldest(current.items)?.id !== first.id) return { loadingEarlier: false };
      const older = (page?.items || []).filter(item => !current.items.some(existing => existing.id === item.id));
      if (current.fromCache) for (const item of older) savedRows.add(item);
      return { items: placeReports([...older, ...current.items]), hasEarlier: Boolean(page?.has_earlier ?? page?.hasEarlier), olderLoaded: true, loadingEarlier: false };
    });
    return true;
  } catch {
    withThread(id, () => ({ loadingEarlier: false }));
    return false;
  }
}

// Earlier messages stay while their chat is on a screen. Once no screen shows it and it was left at its newest message,
// it goes back to what a chat opens with: a year of messages kept in memory made every return to that chat freeze.
const OPENS_WITH = 40;
const screens = new Map();
const leftAtEnd = id => { try { return JSON.parse(sessionStorage.getItem(`nx.recovery.scroll.${id}`))?.pinned === true; } catch { return false; } };
/** A screen that shows this chat's messages holds them; the answer lets go again (made for an effect). */
export function holdThread(id) {
  screens.set(id, (screens.get(id) || 0) + 1);
  return () => {
    screens.set(id, screens.get(id) - 1);
    setTimeout(() => {
      if (screens.get(id)) return;
      screens.delete(id);
      const thread = state.threads[id];
      if (!thread?.olderLoaded || thread.loadingEarlier || thread.status !== "ready" || isFixtureId(id) || !leftAtEnd(id)) return;
      if (thread.items.length > OPENS_WITH) withThread(id, current => ({ items: current.items.slice(-OPENS_WITH), hasEarlier: true, olderLoaded: false }));
    }, 1000);
  };
}

// "Find earlier sent message": page back until a sent message appears (bounded, only on click).
export const loadPreviousSent = id => previousSentMessage(() => state.threads[id], () => loadEarlier(id));

// The id a message goes out with, kept for a retry when no answer came: { id, chat, failedAt }.
const requestIds = new Map();
const earlyStops = new Map(); // preserve Pause while a send is still being admitted
function requestIdFor(key, chat = "") {
  const kept = requestIds.get(key);
  if (!kept || (kept.failedAt && !isRetry(kept.failedAt))) requestIds.set(key, { id: globalThis.crypto?.randomUUID?.() || `nx-${Date.now()}-${Math.random().toString(36).slice(2)}`, chat, failedAt: 0 });
  return requestIds.get(key).id;
}
const forgetIds = chat => { for (const [key, kept] of requestIds) if (kept.chat === chat && kept.failedAt) requestIds.delete(key); };
/** A message of this chat that got no answer is settled (the chat shows it, or the person changed the words): the same words are a new message now. */
export function forgetUnanswered(chat) {
  forgetIds(chat);
  forgetPending([chat, state.runs[chat]?.runId].filter(Boolean));
}
/** A refusal the PC answered is final: pressing again is a new request. Kept with the same id, the device ledger
 *  replayed the first refusal and Try again never reached the chat again (16 Nov). An uncertain outcome (no answer,
 *  timeout, delivery not confirmed) keeps the id, so a send is never doubled. A session or request mismatch means the
 *  message was taken by another run (7 Dec): the id is kept too, so pressing again replays that run. */
function forgetRefused(key, error) {
  const code = String(error?.code || "");
  if (!code || error?.name === "AbortError" || /^(network|delivery_unconfirmed|session_mismatch|request_mismatch)$|timeout/.test(code)) {
    if (requestIds.has(key)) requestIds.get(key).failedAt = Date.now();
    return;
  }
  requestIds.delete(key);
}

// The row on its way already names its files; the PC's copy brings them back as "Attached file:" lines.
const fileNames = options => (options.files || []).map(file => file.name).filter(Boolean);

function currentAccess(id) {
  const session = state.sessions[id];
  const automatic = dangerSnapshot().enabled && !isOtherPc(id) && session?.capabilities?.permission_choice
    ? fullMode(cachedProviderOptions(session.app, id)?.permissionModes) : null;
  return savedTurnAccess(id, undefined, automatic);
}

export async function sendMessage(id, message, options = currentAccess(id)) {
  // An exact retry reuses its request ID; a changed model, route or image is a new request.
  const key = sendIdentity(id, message, options);
  const requestId = requestIdFor(key, id);
  const attachments = (options.images || []).map((image, index) => ({
    id: `optimistic-${requestId}-${index}`, kind: "image", label: image.name || "Image", url: `data:${image.mime};base64,${image.data}`,
  }));
  const at = new Date().toISOString();
  const starting = { runId: `optimistic-${requestId}`, sessionId: id, state: "queued", optimistic: true, canSteer: false, canStop: true,
    startedAt: at };
  const previousRun = state.runs[id];
  try {
    // Admission and optimistic painting proceed together. One notification
    // avoids rendering the whole chat twice before the request can even start.
    const pending = callNx("connected_session_send_command", { id, message, requestId, options }, { priority: "high" });
    set(current => {
      const thread = current.threads[id];
      return { runs: { ...current.runs, [id]: starting }, ...(thread ? { threads: { ...current.threads, [id]: { ...thread,
        items: insertItem(thread.items, { id: `optimistic-${requestId}`, seq: nextMessageSequence(thread.items),
          kind: "user", optimistic: true, at, data: { text: message, attachments, files: fileNames(options) } }),
      } } } : {}) };
    });
    touch(id); // A read already in flight must merge, rather than replace, this submission.
    const run = await pending;
    if (run?.delivery && run.delivery.status !== "accepted") {
      const failure = new Error(run.error || "Codex has not confirmed delivery. Check the chat before trying again.");
      failure.code = run.delivery.status === "unconfirmed" ? "delivery_unconfirmed" : "delivery_not_sent";
      throw failure; // keep the same request id: an uncertain send must never be automatically replayed
    }
    requestIds.delete(key);
    forgetIds(id);
    if (run?.replayed) {
      // The first try had arrived; this is its old answer. The chat itself says how far that one is by now.
      withThread(id, current => ({ items: current.items.filter(item => item.id !== `optimistic-${requestId}`) }));
      if (state.runs[id]?.runId === starting.runId) set(current => ({ runs: { ...current.runs, [id]: previousRun } }));
      await refreshThread(id);
      return state.runs[id] || run;
    }
    if ((run?.retryOfSessionId === id || run?.resolvedFromSessionId === id) && run.sessionId && run.sessionId !== id) {
      // A chat that failed to start sends by starting again from this message (ConnectedBroker.send -> new). Follow the
      // new chat as Try again does, or its reply lands where the page is not looking (17 Nov preview). A pending id
      // whose chat has a real thread now answers with that thread (resolvedFromSessionId): follow it the same way.
      withThread(id, current => ({ items: current.items.filter(item => item.id !== `optimistic-${requestId}`) }));
      adoptStartedSession(id, run.sessionId);
      void loadList({ fresh: true });
      return run;
    }
    // A streamed acknowledgement/finish can beat the HTTP response. Never
    // replace its newer state with the initial queued HTTP record.
    if (state.runs[id]?.optimistic || state.runs[id]?.runId !== run?.runId) {
      set(current => ({ runs: { ...current.runs, [id]: run } }));
    }
    if (earlyStops.has(id)) { const options = earlyStops.get(id); earlyStops.delete(id); await stopRun(id, options); }
    return run;
  } catch (error) {
    earlyStops.delete(id);
    forgetRefused(key, error);
    withThread(id, current => ({ items: current.items.filter(item => item.id !== `optimistic-${requestId}`) }));
    if (state.runs[id]?.runId === starting.runId) set(current => ({ runs: { ...current.runs, [id]: previousRun } }));
    throw error;
  }
}

/** Compact a chat now; the run shows like any other turn. */
export async function compactSession(sessionId, options = null, instructions = null) {
  const next = await callNx("connected_session_compact_command", { id: sessionId, options, instructions });
  set(current => ({ runs: { ...current.runs, [sessionId]: next } }));
  return next;
}

/** Add a message to the run that is working now (Codex turn/steer, Claude Code's input stream). */
/** The app is between steps and can't take a steer this instant; it can a moment later. */
const notSteerableYet = steerCanWait;

/**
 * Into the running turn. Between steps the message waits in the chat (marked queued) and is
 * retried until the step ends; if the turn finishes first it goes as the next message instead
 * (`sendOptions`). `onWaiting` is told once when it starts waiting.
 */
const pendingSteers = new Map();
export async function steerRun(sessionId, message, options = {}, { sendOptions = options, onWaiting = null, patience = 10 * 60_000 } = {}) {
  const run = state.runs[sessionId];
  if (!run?.runId) throw new Error("Nothing is running in this chat any more. Send your message as a new one.");
  const controller = new AbortController();
  pendingSteers.set(sessionId, controller);
  const id = `optimistic-steer-${Date.now().toString(36)}`;
  const attachments = (options.images || []).map((image, index) => ({
    id: `${id}-${index}`, kind: "image", label: image.name || "Image", url: `data:${image.mime};base64,${image.data}`,
  }));
  withThread(sessionId, current => ({ items: insertItem(current.items, { id, seq: nextMessageSequence(current.items), kind: "user", optimistic: true,
    at: new Date().toISOString(), data: { text: message, attachments, files: fileNames(options), steered: true } }) }));
  const drop = () => withThread(sessionId, current => ({ items: current.items.filter(item => item.id !== id) }));
  try {
    return await steerUntilReady({ runId: run.runId, readRun: () => state.runs[sessionId], signal: controller.signal, patience, retryable: notSteerableYet,
      refreshRun: async () => {
        const page = await callNx("connected_session_read_command", { id: sessionId, runOnly: true }, { signal: controller.signal, priority: 'high' });
        if (!controller.signal.aborted) set(current => ({ runs: { ...current.runs,
          [sessionId]: page.run && page.run.runId === current.runs[sessionId]?.runId
            ? { ...current.runs[sessionId], ...page.run } : page.run } }));
        return page.run;
      },
      steer: async () => {
        const next = await callNx("connected_session_steer_command", { runId: run.runId, message, options }, { signal: controller.signal, priority: 'high' });
        next.lastSteer = mergeSteerReceipt(state.runs[sessionId]?.lastSteer, next.lastSteer);
        if (!controller.signal.aborted) set(current => ({ runs: { ...current.runs, [sessionId]: next } }));
        withThread(sessionId, current => ({ items: current.items.map(item => item.id === id ? {
          ...item, data: { ...item.data, queued: next.lastSteer?.delivery === "queued",
                          steerId: next.lastSteer?.id, steerDelivery: next.lastSteer?.delivery,
                          deliveredAt: next.lastSteer?.delivery === "accepted" ? next.lastSteer.at : null },
        } : item) }));
        return next;
      },
      send: () => { drop(); return sendMessage(sessionId, message, sendOptions); },
      onWaiting: () => {
        withThread(sessionId, current => ({ items: current.items.map(item => item.id === id ? { ...item, data: { ...item.data, queued: true } } : item) }));
        onWaiting?.();
      },
    });
  } catch (error) { drop(); throw error; }
  finally { if (pendingSteers.get(sessionId) === controller) pendingSteers.delete(sessionId); }
}

export async function startSession(app, cwd, message, options = {}, onRequest) {
  const key = sendIdentity(`new\0${app}\0${cwd}`, message, options);
  const requestId = requestIdFor(key);
  onRequest?.(requestId);
  let run;
  try { run = await callNx("connected_session_new_command", { app, cwd, message, requestId, options }); }
  catch (error) { forgetRefused(key, error); throw error; }
  requestIds.delete(key);
  const id = sessionForRun(state.runs, run.runId) || run.sessionId;
  if (id) set(current => ({
    runs: { ...current.runs, [id]: current.runs[id]?.runId === run.runId ? current.runs[id] : run },
    sessions: { ...current.sessions, [id]: current.sessions[id] || presentSession({ id, app, cwd: run.workspaceRoot || cwd,
      title: message.split("\n")[0].slice(0, 100), status: isRunActive(run) ? "working" : run.state === "failed" ? "failed" : "idle" }) },
    order: current.order.includes(id) ? current.order : [id, ...current.order],
  }));
  return { ...run, sessionId: id || run.sessionId };
}

function adoptStartedSession(from, to, runId) {
  if (!from || !to || from === to) return;
  set(current => {
    const sessions = { ...current.sessions };
    const runs = { ...current.runs };
    const threads = { ...current.threads };
    if (threads[from] && !threads[to]) {
      // The pending page uses a synthetic id until the broker knows the real
      // conversation. Reconcile this echo with the durable first user turn.
      // Stable transcript ids, including identical repeated messages, are kept.
      const pending = threads[from];
      threads[to] = { ...pending, items: pending.items.map(item =>
        item.id === "pending-" + runId && item.kind === "user" ? { ...item, optimistic: true } : item) };
    }
    delete threads[from];
    delete sessions[from];
    delete runs[from];
    return { sessions, runs, threads, order: current.order.filter(id => id !== from) };
  });
  window.dispatchEvent(new CustomEvent("nx-session-adopted", { detail: { from, to } }));
}

export async function retryChatTurn(id, expectedRunId) {
  const run = state.runs[id];
  if (run?.state !== "failed" || (expectedRunId && run.runId !== expectedRunId)) throw new Error("The chat changed. Check its latest message first.");
  const message = retryText(state.threads[id]?.items || [], run);
  if (!message) throw new Error("Review your message and any attachments in the message box before sending.");
  const options = { model: run.model, effort: run.effort, ...currentAccess(id) };
  const key = sendIdentity(`retry\0${id}`, message, options);
  const requestId = requestIdFor(key, id);
  // Keep the failure card and its busy/error state mounted until admission is
  // acknowledged. An optimistic run here unmounted its own retry error.
  let next;
  try {
    next = await callNx("connected_session_send_command", { id, message, requestId, options }, { priority: "high" });
  } catch (error) { forgetRefused(key, error); throw error; }
  requestIds.delete(key);
  if (next.sessionId === id) set(current => ({ runs: { ...current.runs, [id]: next } }));
  if (next.sessionId && next.sessionId !== id) {
    adoptStartedSession(id, next.sessionId);
    void loadList({ fresh: true });
  }
  return next;
}

const sessionWaiters = new Map(); // runId -> resolve, for a new chat whose session id comes after the start
/** The chat a just-started run created; null if it hasn't said within `ms`. */
export function waitForRunSession(runId, ms = 30000) {
  if (!runId) return Promise.resolve(null);
  const known = sessionForRun(state.runs, runId);
  if (known) return Promise.resolve(known);
  return new Promise(resolve => {
    const timer = setTimeout(() => { sessionWaiters.delete(runId); resolve(null); }, ms);
    sessionWaiters.set(runId, id => { clearTimeout(timer); sessionWaiters.delete(runId); resolve(id); });
  });
}

export async function stopRun(sessionId, { pause = false } = {}) {
  // Every stop path (header, phone menu, Esc, controller, voice) tells the composer, so a prompt-rewrite card for
  // this chat is cancelled with the turn (12 Nov: only the header buttons did).
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("nx:stop", { detail: { sessionId } }));
  pendingSteers.get(sessionId)?.abort();
  window.dispatchEvent(new CustomEvent("nx:stop", { detail: { sessionId } }));
  const run = state.runs[sessionId];
  if (!run?.runId) return;
  if (run.optimistic) { earlyStops.set(sessionId, { pause }); return; }
  // Pause is the same stop, kept as paused: the chat keeps everything and offers Resume.
  const next = await callNx("connected_session_stop_command", { runId: run.runId, ...(pause ? { pause: true } : {}) }, { priority: "high" });
  set(current => current.runs[sessionId]?.runId === run.runId ? { runs: { ...current.runs, [sessionId]: next } } : {});
}

export const RESUME_MESSAGE = "Resume: continue the work exactly where you were paused. Check what was already done before redoing anything.";

/** A paused chat continues: one message in the same chat, with its own settings. */
export function resumeRun(sessionId) {
  const run = state.runs[sessionId];
  if (/unconfirmed/i.test(run?.error || "")) return interruptAndSend({ id: sessionId, runId: run.runId,
    message: RESUME_MESSAGE, stop: async () => {}, read: id => callNx("connected_session_read_command", { id, limit: 1 }), send: sendMessage });
  return sendMessage(sessionId, RESUME_MESSAGE);
}

export const RESTART_MESSAGE = "Restart: your last turn in this chat was cut off before it finished and did not continue by itself. "
  + "Check the current state first (files, git status, running commands, what you already reported), do not repeat work that already finished, then continue the task.";
const CUT_OFF = new Set(["interrupted", "failed", "stop_unconfirmed"]);

/** Restart is offered when the last turn was cut off and nothing continued it, or while a turn sits waiting
 * (a model or plan limit) instead of coming back by itself. A paused chat has Resume instead. */
export function canRestart(run) {
  if (!run?.runId || run.paused || run.optimistic) return false;
  if (CUT_OFF.has(run.state)) return true;
  return isRunActive(run) && Boolean(run.waiting) && run.canStop !== false;
}

/** The person restarts a cut-off chat by hand: one message in the same chat with its own settings. A turn that
 * is still waiting is stopped first, so the restart never runs beside it. */
export function restartRun(sessionId) {
  const run = state.runs[sessionId];
  const read = id => callNx("connected_session_read_command", { id, limit: 1 });
  if (isRunActive(run)) return interruptAndSend({ id: sessionId, runId: run.runId, message: RESTART_MESSAGE,
    stop: id => stopRun(id), read, send: sendMessage });
  if (/unconfirmed/i.test(run?.error || "") || run?.state === "stop_unconfirmed") return interruptAndSend({ id: sessionId,
    runId: run.runId, message: RESTART_MESSAGE, stop: async () => {}, read, send: sendMessage });
  return sendMessage(sessionId, RESTART_MESSAGE);
}

export async function answerRun(sessionId, response, expectedRequestId = null, expectedRunId = null) {
  const run = state.runs[sessionId];
  // A live run's own request first; otherwise the chat's stored question (no live run needed),
  // which the PC records and continues as the chat's next turn.
  const request = openPending({ run, thread: state.threads[sessionId] });
  if (!request?.requestId || (expectedRequestId && request.requestId !== expectedRequestId)
    || (expectedRunId !== null && (run?.runId || "") !== expectedRunId)) {
    throw new Error("This question is no longer waiting. Read the current request before answering.");
  }
  const next = await callNx("connected_session_answer_command", { runId: run?.runId || "", sessionId, requestId: request.requestId, response });
  const owned = request === run?.pendingRequest ? { ...request, runId: run.runId } : request;
  const receipt = rememberConfirmedAnswer(sessionId, owned, response);
  set(current => {
    const live = current.runs[sessionId], thread = current.threads[sessionId], session = current.sessions[sessionId];
    // A stream update may have shown the next card before this HTTP reply.
    // Keep the receipt without replacing that card or reviving an ended run.
    const moved = live?.runId !== run?.runId || (live?.pendingRequest && live.pendingRequest.requestId !== request.requestId)
      || (isRunActive(run) && !isRunActive(live));
    const threads = thread ? { ...current.threads, [sessionId]: { ...thread,
      pendingRequest: !moved && thread.pendingRequest?.requestId === request.requestId ? null : thread.pendingRequest,
      answeredRequests: [...(thread.answeredRequests || []).filter(row => answerKey(row) !== answerKey(receipt)), receipt],
    } } : current.threads;
    if (moved) return { threads };
    return {
      threads, runs: { ...current.runs, [sessionId]: next },
      sessions: session ? { ...current.sessions, [sessionId]: { ...session,
        attention: next.pendingRequest ? { relevant: true, requestId: next.pendingRequest.requestId, kind: next.pendingRequest.kind }
          : { relevant: false, reason: null },
        status: next.state === "running" || next.state === "queued" ? "working" : session.status } } : current.sessions,
    };
  });
  void loadList({ fresh: true });
}

const seenSent = new Map();
/** `watched`: the turn ran in front of the person, so it is read although the list has not called it unread yet (it is
 *  read again up to 20 s later, and the row turned bold after they had left). */
export function markSeen(id, { watched = false } = {}) {
  const items = state.threads[id]?.items || [];
  const seq = items.filter(item => !item.optimistic).at(-1)?.seq;
  const session = state.sessions[id];
  if (seq == null || !session || !watched && !session.unread || seenSent.get(id) === seq) return;
  seenSent.set(id, seq);
  // The row loses its bold after the words have painted: it runs right after the chat opens, and changing a row then
  // sorted every chat again (40 to 60 ms) before the words showed. The PC hears at once.
  afterPaint(() => {
    seenSent.delete(id);
    if (state.sessions[id]?.unread) set(current => ({ sessions: { ...current.sessions, [id]: { ...current.sessions[id], unread: false } } }));
  });
  void callNx("connected_session_mark_seen_command", { id, seq }).catch(() => {});
}

/** Marks chats as seen without opening them ("Mark all as read"). The PC keeps how far you read, so the newest place is
 *  asked for when the chat is not loaded. */
export async function markChatsSeen(ids) {
  await Promise.all(ids.map(async id => {
    const seq = (state.threads[id]?.items || []).filter(item => !item.optimistic).at(-1)?.seq
      ?? (await callNx("connected_session_read_command", { id, limit: 1, recent: true })).items?.at(-1)?.seq;
    if (seq == null) return;
    await callNx("connected_session_mark_seen_command", { id, seq });
    if (state.sessions[id]?.unread) set(current => ({ sessions: { ...current.sessions, [id]: { ...current.sessions[id], unread: false } } }));
  }));
}

const recoveryTimers = new Map();
function recoverTruncatedThread(id) {
  if (!state.threads[id] || recoveryTimers.has(id)) return;
  recoveryTimers.set(id, setTimeout(() => {
    recoveryTimers.delete(id);
    void refreshThread(id);
  }, 400));
}

function applyEvent(event) {
  summaryChanged(event);
  const sid = event.sessionId || event.session?.id;
  touch(sid);
  // The bounded event ring can shorten any field, or omit the item entirely.
  // Never apply that partial payload as if it were the complete provider item.
  if (event.truncated && sid) {
    withThread(sid, () => ({ transportTruncated: true }));
    recoverTruncatedThread(sid);
    return;
  }
  switch (event.type) {
    case "danger.changed":
      if (!isOtherPc(sid)) updateDanger(event);
      break;
    case "provider.models.changed":
      if (Array.isArray(event.apps)) expireProviderOptions(event.apps);
      break;
    case "item.added":
    case "item.updated":
      withThread(sid, current => ({ items: insertItem(current.items, event.item, { live: !sid.startsWith("external:neyvia:") }) }));
      break;
    case "item.removed":
      withThread(sid, current => ({ items: current.items.filter(item => item.id !== event.itemId) }));
      break;
    case "item.delta":
      queueDelta(sid, event.itemId, event.textDelta || "");
      break;
    case "judge.updated":
      withThread(sid, current => ({ judge: mergeJudge(current.judge, event.judge) }));
      if (sid && state.runs[sid]?.runId === event.runId)
        set(current => ({ runs: { ...current.runs, [sid]: { ...current.runs[sid], judge: mergeJudge(current.runs[sid].judge, event.judge) } } }));
      break;
    case "run.steered":
      if (sid && state.runs[sid]?.runId === event.runId) {
        set(current => ({ runs: { ...current.runs, [sid]: { ...current.runs[sid], lastSteer: mergeSteerReceipt(current.runs[sid]?.lastSteer, event.lastSteer) } } }));
        // The runtime took the queued correction into its next model step: the waiting bubble now says delivered.
        const receipt = event.steer || event.lastSteer;
        if (receipt?.delivery === "accepted")
          withThread(sid, current => ({ items: current.items.map(item => item.optimistic && item.data?.steered && (item.data.queued || item.data.steerDelivery === "queued")
            && (!receipt.id || item.data.steerId === receipt.id)
            ? { ...item, data: { ...item.data, queued: false, steerDelivery: "accepted", deliveredAt: receipt.at } } : item) }));
      }
      break;
    case "usage.updated":
      if (sid && event.runId && state.runs[sid]?.runId === event.runId && event.usage && typeof event.usage === 'object')
        set(current => ({ runs: { ...current.runs, [sid]: { ...current.runs[sid], usage: event.usage } } }));
      break;
    case "run.activity":
      if (sid && state.runs[sid]?.runId === event.runId && event.lastActivityAt) {
        set(current => ({ runs: { ...current.runs, [sid]: { ...current.runs[sid], lastActivityAt: event.lastActivityAt } } }));
      }
      break;
    case "run.state":
      if (event.pendingSessionId && event.pendingSessionId !== sid) adoptStartedSession(event.pendingSessionId, sid, event.runId);
      if (!sid) break; // A new provider run can start before it has a chat address.
      if (sid && sessionWaiters.has(event.runId)) sessionWaiters.get(event.runId)(sid);
      // `waiting` is this event's own (a capacity hold), never carried over from an earlier state.
      set(current => ({ runs: { ...current.runs, [sid]: { ...(current.runs[sid] || {}), ...event, state: event.state, waiting: event.waiting || null } } }));
      if (event.modelRouting) withThread(sid, current => ({ items: withModelPolicy(current.items, state.runs[sid]) }));
      if (!isRunActive(event)) {
        withThread(sid, current => ({ items: current.items.map(item => (item.streaming ? { ...item, streaming: false } : item)) }));
        // Reconcile once with what the app stored (final text, title, usage).
        if (state.threads[sid]) setTimeout(() => void refreshThread(sid), 400);
      }
      break;
    case "feedback.saved":
      setFeedback(event.runId, { verdict: event.verdict, at: event.at });
      break;
    case "prompt.amplified":
    case "prompt.edited":
    case "prompt.consumed":
      if (sid) set(current => ({ amplify: { ...current.amplify, [sid]: { ...event } } }));
      if (event.type === "prompt.edited" && event.learning) setAmplifyLearning(event.amplificationId, event.learning);
      break;
    case "lesson.state":
      // An edit's lessons run as "prompt:<amplificationId>:<revision>" (plans/15-handoff.md ## C14).
      if (String(event.runId || "").startsWith("prompt:")) {
        const id = String(event.runId).split(":")[1];
        const known = state.amplifyLearning[id] || {};
        setAmplifyLearning(id, event.lessonId
          ? { state: event.state, reason: event.reason || "", lessonIds: [...new Set([...(known.lessonIds || []), event.lessonId])] }
          : { state: "failed", reason: event.reason || event.title || "", lessonIds: known.lessonIds || [] });
      } else if (event.runId) {
        const lessons = { ...(state.feedback[event.runId]?.lessons || {}), [event.lessonId]: { state: event.state, title: event.title || "" } };
        setFeedback(event.runId, { lessons });
      }
      break;
    case "context.updated":
      withThread(sid, () => ({ context: event.context }));
      break;
    case "session.updated": {
      if (!event.session?.id) break;
      const session = presentSession(checkSessionEvent(event.session, event, state.sessions[event.session.id]));
      liveSeen.set(session.id, Date.now());
      const before = state.sessions[session.id];
      if (state.threads[session.id]?.status === "ready" && before && before.status !== session.status
          && !isRunActive(state.runs[session.id])) {
        setTimeout(() => void refreshThread(session.id), 300);
      }
      set(current => {
        const sessions = { ...current.sessions, [session.id]: { ...current.sessions[session.id], ...session } };
        // Chats the list hides (Neyvia's own test runs) stay out of the sidebar even while open.
        const listed = Object.fromEntries(Object.entries(sessions).filter(([id, row]) => row.origin !== "neyvia-harness"));
        return { sessions, order: sortOrder(listed) };
      });
      break;
    }
    case "resync":
      void loadList();
      void resyncThreads();
      break;
    default:
      break;
  }
}

/** After-task feedback (plan 20 C9): merge what the backend saved or reported for one run. */
export function setFeedback(runId, patch) {
  if (!runId) return;
  set(current => ({ feedback: { ...current.feedback, [runId]: { ...(current.feedback[runId] || {}), ...patch } } }));
}

/** Where an edit of an amplified prompt went (plan 20 C14). */
export function setAmplifyLearning(id, learning) {
  if (!id || !learning) return;
  set(current => ({ amplifyLearning: { ...current.amplifyLearning, [id]: { ...(current.amplifyLearning[id] || {}), ...learning } } }));
}

let unsubscribe = null;
/** Subscribe after the first list load, from the cursor that list reported. */
export function startLive() {
  if (unsubscribe) return unsubscribe;
  let disposeControls; let controlsStopped = false;
  void import("./NxDeviceAccessibility.jsx").then(module => { if (!controlsStopped) disposeControls = module.installDeviceAccessibility(); });
  unsubscribe = subscribeEvents({
    cursor: state.eventCursor || 0,
    onEvent: applyEvent,
    onState: connection => {
      const wasDown = state.connection === "reconnecting" || state.connection === "offline";
      set({ connection });
      // After an outage, re-read what the user is looking at.
      if (connection === "live" && wasDown) applyEvent({ type: "resync" });
    },
  });
  return () => { controlsStopped = true; disposeControls?.(); unsubscribe?.(); unsubscribe = null; };
}

// Development only (like window.__nxComments): replay connected-session events into the store from a browser check.
if (import.meta.env?.DEV && globalThis.window) globalThis.window.__nxStore = { applyEvent, getNx, flushDeltas };
