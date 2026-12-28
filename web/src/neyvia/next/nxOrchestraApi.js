import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { approveUiRequest, callTool, listMissions, missionRequest } from "./nxBus.js";
import { readOverview } from "./nxAgentsOverviewApi.js";
import { useOs } from "./nxOsStore.js";
import { compileDoc, diffDoc, forNewVersion } from "./nxOrchestraModel.js";

// The orchestration document over the real mission API (/api/ui/missions:
// list, create, control) and the agents overview (which run is which chat).

/** Every stored mission, read while the document is open and whenever Night Shift reports a change. */
export function useMissionList(active = true) {
  const nightshift = useOs(state => state.nightshift);
  const [state, setState] = useState({ status: "loading", missions: [], error: "" });
  const alive = useRef(true);
  const refresh = useCallback(async () => {
    try {
      const data = await listMissions();
      if (alive.current) setState({ status: "ready", missions: data?.missions || [], error: "" });
    } catch (error) {
      if (alive.current) setState(current => ({ ...current, status: current.missions.length ? "ready" : "offline", error: error?.message || "Missions could not be read." }));
    }
  }, []);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { if (active) void refresh(); }, [active, refresh, nightshift]);
  const running = state.missions.some(mission => mission.status === "running");
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, running ? 4000 : 12000);
    return () => clearInterval(timer);
  }, [active, running, refresh]);
  return { ...state, refresh };
}

/**
 * runId -> chat id for the mission's runs, from the agents overview (the
 * backend resolves each Night Shift run to its connected session). Read only
 * while a task of this mission has a run.
 */
export function useRunChats(mission) {
  const runIds = useMemo(() => (mission?.tasks || []).map(task => task.runId).filter(Boolean), [mission]);
  const key = runIds.join(",");
  const running = (mission?.tasks || []).some(task => task.status === "running");
  const [chats, setChats] = useState({});
  useEffect(() => {
    if (!key) { setChats({}); return undefined; }
    let alive = true;
    const read = async () => {
      try {
        const data = await readOverview();
        if (!alive) return;
        const next = {};
        for (const node of data?.nodes || []) if (node.runId && node.sessionId) next[node.runId] = node.sessionId;
        setChats(next);
      } catch { /* no link is shown; the run id stays visible */ }
    };
    void read();
    const timer = running ? setInterval(read, 8000) : 0;
    return () => { alive = false; clearInterval(timer); };
  }, [key, running]);
  return chats;
}

/**
 * Store the document as a mission, or bring the stored one up to date:
 * redirect dormant tasks in place, or save a new version and stop the old
 * one. Returns { missionId, doc, kind }.
 */
export async function applyDoc(doc, mission) {
  const diff = diffDoc(doc, mission);
  if (diff.kind === "same") return { missionId: mission.id, doc, kind: "same" };
  if (diff.kind === "redirect") {
    for (const change of diff.redirects) {
      await missionRequest("control", { id: mission.id, action: "redirect", taskId: change.taskId, ...change.patch });
    }
    return { missionId: mission.id, doc, kind: "redirect", count: diff.redirects.length };
  }
  const next = mission ? forNewVersion(doc, mission, diff.keepDone) : doc;
  const { request, problems } = compileDoc(next);
  if (problems.length) throw new Error(problems[0].text);
  const result = await missionRequest("create", request);
  const missionId = result?.mission?.id;
  if (!missionId) throw new Error("The mission was not stored. Try again.");
  // The old version stops so only one of them can run; its evidence stays readable.
  if (mission && mission.status !== "stopped" && mission.executionStatus !== "finished") {
    await missionRequest("control", { id: mission.id, action: "stop" }).catch(() => null);
  }
  return {
    missionId,
    kind: mission ? "version" : "new",
    doc: { ...next, missionId, history: mission ? [...(next.history || []), mission.id] : next.history || [] },
  };
}

/** start | pause | stop. A start may come back asking for Paul's approval first. */
export async function controlMission(missionId, action) {
  let result;
  try { result = await missionRequest("control", { id: missionId, action }); }
  catch (error) {
    if (error?.data?.status !== "approval_required") throw error;
    result = error.data;
  }
  if (result?.status === "approval_required" && result.approvalId) return { approval: result.approvalId };
  if (result?.status === "denied") throw new Error("You declined this exact mission earlier. Change it to ask again.");
  return { ok: true };
}

export async function approveAndStart(missionId, approvalId) {
  await approveUiRequest(approvalId);
  return controlMission(missionId, "start");
}

/** The existing main-chat scheduler; no second execution or approval path. */
function workResult(answer, id) {
  const work = answer?.result || answer;
  if (work?.schema !== "neyvia.chat-work.v1" || work.id !== id || !Array.isArray(work.workers))
    throw new Error("The saved work plan was not returned. Its previous state is preserved; try reading it again.");
  return work;
}

export function useChatWork(id, initial = null) {
  const [state, setState] = useState({ work: initial, error: "", errorSource: "", busy: "" });
  const generation = useRef(0);
  const reading = useRef(false);
  const changing = useRef(false);
  const refresh = useCallback(async () => {
    if (reading.current || changing.current) return;
    reading.current = true;
    const ticket = generation.current;
    try {
      const answer = await callTool("neyvia.agents.work_state", { workId: id });
      const work = workResult(answer, id);
      if (ticket === generation.current) setState(current => ({ ...current, work,
        ...(current.errorSource === "control" ? {} : { error: "", errorSource: "" }) }));
    } catch (error) {
      if (ticket === generation.current) setState(current => current.errorSource === "control" ? current :
        { ...current, error: error.message, errorSource: "read" });
    } finally { reading.current = false; }
  }, [id]);
  useEffect(() => {
    generation.current += 1;
    setState({ work: initial, error: "", errorSource: "", busy: "" });
    void refresh();
    return () => { generation.current += 1; };
  }, [refresh]);
  const desk = state.work?.desk?.status;
  const deskBusy = desk === "merging" || desk === "checking";
  useEffect(() => {
    // A finished plan still polls while its merge desk works, so the result to accept appears by itself.
    if (["completed", "stopped", "needs_attention"].includes(state.work?.status) && !deskBusy) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, state.work?.status === "running" || deskBusy ? 4000 : 12000);
    return () => clearInterval(timer);
  }, [refresh, state.work?.status, deskBusy]);
  const control = async (action, fields = {}) => {
    if (changing.current) return false;
    changing.current = true;
    generation.current += 1; // an older poll must not undo an accepted click
    setState(current => ({ ...current, busy: action, error: "", errorSource: "" }));
    try {
      const answer = await callTool("neyvia.agents.work_start", { workId: id, action, ...fields });
      const work = workResult(answer, id);
      setState(current => ({ ...current, work }));
      return work;
    } catch (error) {
      setState(current => ({ ...current, error: error.data?.failure?.message || error.message, errorSource: "control" }));
      return false;
    } finally { generation.current += 1; changing.current = false; setState(current => ({ ...current, busy: "" })); }
  };
  const clearError = () => setState(current => ({ ...current, error: "", errorSource: "" }));
  return { ...state, refresh, control, clearError };
}
