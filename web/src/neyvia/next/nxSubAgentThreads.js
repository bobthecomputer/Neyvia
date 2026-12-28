import { useCallback, useEffect, useRef, useState } from "react";
import { callNx } from "./nxApi.js";
import { followThread, isRunActive, openThread, useNx } from "./nxStore.js";
import { planOf } from "./nxPlanModel.js";

export const UNSUPPORTED = /Unsupported web backend command/i;
let readUnsupported = false;
const subCache = new Map(); // `${parentId}\0${toolId}` -> last read, so folding and re-rendering never start over

function merge(items, incoming) {
  const byId = new Map(items.map(item => [item.id, item]));
  for (const item of incoming) byId.set(item.id, item);
  return [...byId.values()].sort((a, b) => Number(a.seq) - Number(b.seq));
}


/** A Claude Code sub-agent's own items, read from its sidechain; re-read (only what changed) while it works. */
export function useSidechain(row, parentId, { enabled, live, open }) {
  const key = `${parentId}\0${row.id}`;
  const [state, setState] = useState(() => subCache.get(key) || { items: [], cursor: null, hasEarlier: false, plan: null, error: "", status: "idle" });
  const busy = useRef(false);
  const read = useCallback(async ({ earlier = false } = {}) => {
    if (busy.current || readUnsupported) return;
    busy.current = true;
    const current = subCache.get(key) || state;
    // A peek reads its last few steps; opening it reads a full page once, then only what changed.
    const fresh = !earlier && (!current.cursor || (open && !current.full));
    try {
      const page = await callNx("connected_subagent_read_command", {
        id: parentId, toolId: row.id, agentId: row.agentId, limit: open ? 80 : 16,
        ...(earlier && current.items.length ? { beforeSeq: current.items[0].seq } : !fresh ? { cursor: current.cursor } : {}),
      });
      const next = {
        items: merge(current.items, page?.items || []), cursor: earlier ? current.cursor : page?.cursor ?? current.cursor, full: current.full || (fresh && open),
        hasEarlier: earlier || fresh ? Boolean(page?.hasEarlier) : current.hasEarlier,
        plan: page && "plan" in page ? page.plan : current.plan, agent: page?.agent || current.agent, error: "", status: "ready",
      };
      subCache.set(key, next);
      setState(next);
    } catch (error) {
      if (UNSUPPORTED.test(error?.message || "")) readUnsupported = true;
      const next = { ...current, status: "error", error: readUnsupported ? "This PC's Neyvia doesn't read sub-agent threads yet. It will after the next update." : error?.message || "Its thread couldn't be read." };
      subCache.set(key, next);
      setState(next);
    } finally { busy.current = false; }
  }, [key, parentId, row.id, row.agentId, open]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (enabled && (open || !subCache.get(key)?.items?.length)) void read(); }, [enabled, open, key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!enabled || !live) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void read(); }, open ? 2500 : 5000);
    return () => clearInterval(timer);
  }, [enabled, live, open, read]);
  return { ...state, loadEarlier: () => read({ earlier: true }) };
}

/** A sub-agent that is a chat of its own (a Codex collab thread): the store's thread, followed while it works. */
export function useChildChat(childId, { enabled, live }) {
  const thread = useNx(state => (childId ? state.threads[childId] : null));
  const run = useNx(state => (childId ? state.runs[childId] : null));
  useEffect(() => { if (enabled && childId && !thread) void openThread(childId); }, [enabled, childId, thread]);
  useEffect(() => {
    if (!enabled || !childId || !live || isRunActive(run)) return undefined; // a run Neyvia owns streams its own events
    const timer = setInterval(() => { if (!document.hidden) void followThread(childId); }, 3000);
    return () => clearInterval(timer);
  }, [enabled, childId, live, run]);
  return {
    items: thread?.items || [], plan: planOf(thread), hasEarlier: Boolean(thread?.hasEarlier),
    status: thread?.status || "idle", error: thread?.status === "error" ? thread.error : "", run,
  };
}
