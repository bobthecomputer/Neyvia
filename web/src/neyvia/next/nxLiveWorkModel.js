import { prettyModel } from "./nxModelLabel.js";
import { ModelContractError } from "./nxModelContracts.js";

export const WORK_FRESH_MS = 45000;
const moving = new Set(["working", "running", "queued", "starting", "thinking"]);
const stopped = new Set(["completed", "done", "stopped", "interrupted", "cancelled", "canceled", "idle", "failed", "error"]);

// Nothing is read while the page is hidden, so that time says nothing about the PC. From coming back until the first read
// has answered or failed (10 s at most) it does not count, or every working chat would say that it can't be read.
const SETTLE_MS = 10000;
let hiddenAt = 0, unread = 0, returned = null; // when the page was hidden; time away before that, still not made up for by a read; { away, at } while the read after coming back is under way
export function pageHidden(now = Date.now()) { unread = returned?.away || 0; hiddenAt = now; returned = null; }
export function pageShown(read, now = Date.now()) {
  const mine = returned = { away: hiddenAt ? unread + now - hiddenAt : 0, at: now };
  hiddenAt = 0;
  return Promise.resolve(read).catch(() => {}).then(() => { if (returned === mine) returned = null; });
}
const seenUntil = now => hiddenAt ? Math.min(now, hiddenAt) - unread : returned && now - returned.at < SETTLE_MS ? now - returned.away : now;

const stamp = value => typeof value === "number" ? value * (value < 1e12 ? 1000 : 1) : Date.parse(value || "") || 0;

// Activity is a provider event, never the time a browser polled or rendered it.
// A row object is replaced when its chat changes, never edited, so its time is read once: sorting a thousand chats asked
// for it twenty thousand times.
const timeOf = new WeakMap();
export function activityAt(session) {
  if (!session) return 0;
  let at = timeOf.get(session);
  if (at === undefined) timeOf.set(session, at = Math.max(stamp(session.updated_at), stamp(session.lastActivityAt),
    stamp(session.run?.updatedAt), stamp(session.run?.lastActivityAt), ...(session.loadedThread?.items || []).map(item => stamp(item.at))));
  return at;
}

// Observation time is separate from progress time: a quiet model can think for
// minutes. Cached rows never acquire a fresh clock just because they rendered.
export function observeWorkChanges(previous, patch, now = Date.now()) {
  const result = { ...patch };
  for (const key of ["sessions", "runs"]) if (patch[key] && patch[key] !== previous[key]) {
    result[key] = Object.fromEntries(Object.entries(patch[key]).map(([id, value]) => [id,
      value && value !== previous[key]?.[id] ? { ...value, workObservedAt: value.inventory_stale ? previous[key]?.[id]?.workObservedAt || 0
        : value.providerObservedAt && value.providerObservedAt !== previous[key]?.[id]?.providerObservedAt ? value.providerObservedAt : now } : value]));
  }
  return result;
}

// An effort the agent picks by itself is left out, and an unknown effort is left out rather than spelled "Effort not reported" in every header and chip (12 Nov).
export const MODEL_UNKNOWN = "Model not reported";
export function modelAndEffort(model, effort) {
  const effortText = effort && effort !== "adaptive" ? `${String(effort).replaceAll("_", " ")} effort` : "";
  return [prettyModel(model) || MODEL_UNKNOWN, effortText].filter(Boolean).join(" · ");
}

/** One reading for the header, chip, sidebar and crew; never changes provider state. */
export function liveWork(session = {}, run = null, thread = session.loadedThread, { now = Date.now(), source = null, next = null } = {}) {
  const currentRun = run || thread?.run || session.run;
  const runAt = stamp(currentRun?.workObservedAt), sessionAt = stamp(session.workObservedAt), sourceAt = stamp(source?.workObservedAt);
  // The session wins over the run when it reports something the run cannot know:
  // a current question or a new turn that began after the run ended. An active
  // broker run ends through its terminal event, never a later inventory clock.
  const sessionNewer = Boolean(currentRun?.state && session.status) && (
    stopped.has(currentRun.state) && ["waiting_input", "waiting_approval"].includes(session.status)
    || stamp(currentRun.endedAt || currentRun.updatedAt) > 0
      && Math.max(stamp(session.status_since), stamp(session.last_user_at)) > stamp(currentRun.endedAt || currentRun.updatedAt)
      && stopped.has(currentRun.state) && moving.has(session.status));
  const state = !sessionNewer && currentRun?.state || session.status || "idle";
  const runPending = ["waiting_input", "waiting_approval"].includes(currentRun?.state) && currentRun?.pendingRequest;
  const newerRequest = runPending && stamp(currentRun.updatedAt) >= stamp(session.updated_at);
  const pending = newerRequest || (session.attention?.relevant === false ? null : runPending ||
    (session.attention?.relevant ? thread?.pendingRequest || session.attention :
      ["waiting_input", "waiting_approval"].includes(state) ? thread?.pendingRequest : null));
  // Freshness belongs to the observations that support the state shown: the
  // session's clock only counts for a run's "running" when the session agrees.
  const runOnly = !sessionNewer && currentRun?.state && runAt && !(moving.has(currentRun.state) && moving.has(session.status));
  const at = runOnly ? Math.max(runAt, sourceAt) : Math.max(runAt, sessionAt, sourceAt);
  const until = seenUntil(now);
  const runFresh = stamp(currentRun?.workObservedAt) > 0 && until - stamp(currentRun.workObservedAt) <= WORK_FRESH_MS;
  const stale = Boolean(session.inventory_stale && !runFresh || source?.stale || thread?.fromCache && !currentRun || at && until - at > WORK_FRESH_MS);
  const last = (thread?.items || []).findLast(item => !item.optimistic && ["reasoning", "assistant", "tool", "user"].includes(item.kind));
  let kind = "idle", label = "Idle", tone = "muted";
  if (pending) { kind = "waiting_user"; label = "Waiting for you"; tone = "gold"; }
  else if (["failed", "error"].includes(state)) { kind = "error"; label = "Error"; tone = "red"; }
  else if (["waiting", "blocked"].includes(state) || moving.has(state) && currentRun?.waiting) { kind = "waiting"; label = "Waiting"; tone = "waiting"; }
  else if (moving.has(state)) {
    if (stale || !at) { kind = "unknown"; label = at || session.inventory_stale ? "Updates delayed" : "Checking status"; }
    else {
      kind = state === "thinking" || currentRun?.phase === "thinking" || last?.kind === "reasoning" && last.streaming ? "thinking" : "working";
      label = kind === "thinking" ? "Thinking" : ["queued", "starting"].includes(state) ? "Starting" : "Working";
      tone = "live";
    }
  }
  if (kind === "idle" && ["interrupted", "stopped", "cancelled", "canceled"].includes(state)) label = "Stopped";
  else if (kind === "idle" && ["completed", "done"].includes(currentRun?.state || session.last_run_state || state)) label = "Done";
  const active = moving.has(state) || ["waiting", "blocked"].includes(state) || Boolean(pending);
  const current = modelAndEffort(active && !sessionNewer ? currentRun?.model || source?.model || session.model : session.model || currentRun?.model,
    active && !sessionNewer ? currentRun?.effort ?? source?.effort ?? session.effort : session.effort ?? currentRun?.effort);
  const selected = next && Object.keys(next).length ? next : session.nextSettings || {};
  const policy = currentRun?.modelRouting?.effortPolicy;
  const automaticEffort = policy ? "adaptive" : "default";
  const nextLabel = modelAndEffort(selected.model === null ? "Provider default" : selected.model || session.model,
    selected.effort === null ? automaticEffort : selected.effort ?? (Object.hasOwn(selected, "effort") ? undefined : policy ? automaticEffort : session.effort));
  // A turn at work differs from the next one only after a real choice: an automatic model or effort is not a change.
  const nowModel = active && !sessionNewer ? currentRun?.model || source?.model || session.model : session.model || currentRun?.model;
  const nowEffort = active && !sessionNewer ? currentRun?.effort ?? source?.effort ?? session.effort : session.effort ?? currentRun?.effort;
  const changed = Boolean(selected.model && nowModel && prettyModel(selected.model) !== prettyModel(nowModel))
    || Boolean(selected.effort && !["default", "adaptive"].includes(selected.effort) && nowEffort && selected.effort !== nowEffort);
  const nextShown = active && current !== MODEL_UNKNOWN && !changed ? current : nextLabel;
  return checkLiveWork({ pending, state, stale }, { kind, label, tone, active, moving: ["working", "thinking"].includes(kind), stale, observedAt: at,
    current, next: nextShown, detail: `${label}. ${active ? "Current turn" : "Last reported"}: ${current}. Next turn: ${nextShown}.` });
}

export function checkLiveWork(input, result) {
  if (!result.current || !result.next || !result.label || result.moving && (input.pending || input.stale || !result.observedAt)
      || input.pending && result.kind !== "waiting_user") {
    throw new ModelContractError("c8.live-work.truth", "Active work needs a fresh observation; unanswered requests remain waiting for you.");
  }
  return result;
}

// Inline answers are bound to the same observed request as the chat card.
export const inlineQuestion = (attention, request) => attention?.relevant && attention.kind === "question"
  && request?.kind === "question" && request.requestId === attention.requestId ? request : null;
