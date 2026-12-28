import { useCallback, useEffect, useRef, useState } from "react";
import { backendBase } from "./nxApi.js";
import { useOs } from "./nxOsStore.js";
import { parallelAction } from "./nxParallelApi.js";
import { shapeTimeline, watchedIds } from "./nxMissionTimelineModel.js";

// Mission timeline (plan 29): the UI side of GET /api/ui/mission-timeline (plans/29-mission-timeline-api.md).
// A shown timeline is read again when the bus says `mission.timeline.changed` for its mission (or a mission it links);
// a slow 15 s read stands in only while the bus is not live. The last good timeline stays on screen while it is read
// again and after a failed read, so nothing flickers; a reload reads it back from the backend.
// Under `vite dev` with ?fixtures=1 the design fixture answers instead, with the same shapes.

const fixtures = () => import.meta.env?.DEV === true && new URLSearchParams(globalThis.location?.search || "").get("fixtures") === "1";
const FALLBACK_POLL_MS = 15000;

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function getTimeline(query, { signal } = {}) {
  if (import.meta.env?.DEV && fixtures()) return (await import("./nxMissionTimelineFixture.js")).fixtureTimelineRead(query);
  let response;
  try { response = await fetch(`${base()}/api/ui/mission-timeline${query ? `?${query}` : ""}`, { credentials: "include", signal }); }
  catch (error) { if (error?.name === "AbortError") throw error; throw new Error("The PC service can't be reached."); }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw Object.assign(new Error(result?.error || `The mission timeline could not be read (HTTP ${response.status}).`), { status: response.status });
  const data = result?.data ?? result; // HTTP wraps a result as { ok, data }
  if (data?.ok === false) throw new Error(data.error || "The mission timeline could not be read.");
  return data;
}

/** `"parallel:x"`, `{ mission }` or `{ chat }` → the query string, or "" when there is nothing to read. */
export function timelineQuery(target) {
  if (!target) return "";
  if (typeof target === "string") return `mission=${encodeURIComponent(target)}`;
  if (target.chat) return `chat=${encodeURIComponent(target.chat)}`;
  if (target.mission) return `mission=${encodeURIComponent(target.mission)}`;
  return "";
}

/**
 * A protected action, sent only after the owner pressed its button (and confirmed it where it is irreversible).
 * parallel.finish goes through the Parallel pane's own call; any other path posts the given body as it is.
 */
export async function postTimelineAction(action) {
  const { path = "", body = {} } = action?.request || {};
  if (path === "/api/ui/parallel") {
    const { operation, ...rest } = body;
    return parallelAction(operation, rest);
  }
  if (!path.startsWith("/api/ui/")) throw new Error("This action has no route the UI can call.");
  let response;
  try { response = await fetch(`${base()}${path}`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw new Error("The PC service can't be reached."); }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || `${action.label || "The action"} failed (HTTP ${response.status}).`);
  return result?.data ?? result;
}

// The last good timeline per query, shared by every mount: switching back to a mission shows it at once.
const cache = new Map();

/**
 * Bus revisions for the given mission ids (and events that named none), summed: it moves only when an event arrives,
 * not when the first read adds a chat's linked missions to the watched ids.
 */
const useRevisions = ids => useOs(state => {
  const revs = state.missionTimeline || {};
  return ids.reduce((sum, id) => sum + (revs[id] || 0), revs["*"] || 0);
});

/**
 * The timeline for a mission id (`parallel:<run>`), `{ mission }` or `{ chat: sessionId }`. Returns
 * { timeline, status: "loading" | "ready" | "empty" | "offline", error, reload }. `enabled: false` reads nothing.
 */
export function useMissionTimeline(target, { enabled = true } = {}) {
  const query = enabled ? timelineQuery(target) : "";
  const [state, setState] = useState(() => ({ query, ...fromCache(query) }));
  const current = state.query === query ? state : { query, ...fromCache(query) };
  const alive = useRef(true), inflight = useRef(""), again = useRef(false), latest = useRef(query);
  latest.current = query;
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const load = useCallback(async () => {
    if (!query) return;
    if (inflight.current === query) { again.current = true; return; } // one read at a time; a change during it reads once more
    inflight.current = query;
    try {
      const raw = await getTimeline(query);
      const timeline = shapeTimeline(raw?.timeline ?? null);
      cache.set(query, timeline);
      if (alive.current && latest.current === query) setState({ query, timeline, status: timeline ? "ready" : "empty", error: "" });
    } catch (failure) {
      if (alive.current && latest.current === query) {
        setState(previous => {
          const kept = previous.query === query ? previous.timeline : cache.get(query) ?? null;
          return { query, timeline: kept, status: kept ? "ready" : "offline", error: failure.message };
        });
      }
    } finally {
      if (inflight.current === query) inflight.current = "";
      if (again.current) { again.current = false; if (latest.current === query) void load(); }
    }
  }, [query]);

  // A chat's own timeline is `chat:<session>`: an event for it (the chat gained a goal) reads it again too.
  const missionId = query.startsWith("mission=") ? decodeURIComponent(query.slice(8)) : query.startsWith("chat=") ? `chat:${decodeURIComponent(query.slice(5))}` : "";
  const revisions = useRevisions(watchedIds(missionId, current.timeline));
  useEffect(() => { void load(); }, [load, revisions]);

  // The bus is the trigger. Only while it is not live does a slow read stand in, and never on a hidden page.
  const bus = useOs(s => s.bus?.state);
  useEffect(() => {
    if (!query || bus === "live") return undefined;
    const timer = setInterval(() => { if (!document.hidden) void load(); }, FALLBACK_POLL_MS);
    return () => clearInterval(timer);
  }, [query, bus, load]);

  return { timeline: current.timeline, status: current.status, error: current.error, reload: load };
}

function fromCache(query) {
  if (!query) return { timeline: null, status: "empty", error: "" };
  if (!cache.has(query)) return { timeline: null, status: "loading", error: "" };
  const timeline = cache.get(query);
  return { timeline, status: timeline ? "ready" : "empty", error: "" };
}
