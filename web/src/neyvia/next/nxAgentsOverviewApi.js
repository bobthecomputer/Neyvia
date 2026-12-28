import { useCallback, useEffect, useRef, useState } from "react";
import { backendBase, callNx } from "./nxApi.js";
import { connectionSnapshot, serviceFetch, subscribeConnection } from "./nxServiceFetch.js";
import { callTool } from "./nxBus.js";
import { useOs } from "./nxOsStore.js";
import { autopilotStop, conductorControl } from "./nxAgentsApi.js";
import { nightshift } from "./nxNightShiftApi.js";
import { rereadDelay } from "./nxAgentsOverviewModel.js";
import { rememberOverview } from './nxSidebarObserve.js';
import { pressDesk } from "./nxDeskApi.js";
import { isRunActive, sendMessage } from "./nxStore.js";

let overviewRead = 0;
// The last answer, so a screen that opens shows it at once and only then asks for a newer one.
let kept = null;
export async function readOverview() {
  const request = ++overviewRead;
  try {
    const response = await serviceFetch(`${backendBase()}/api/ui/agents/overview`, { credentials: "include" }, { retryRead: false });
    // An empty or HTML answer (the service restarting, a proxy error) is a plain failure, not a JSON parse error.
    const value = await response.json().catch(() => null);
    if (!value) throw new Error("Neyvia didn't answer (it may be restarting).");
    if (!response.ok || value.ok === false) throw new Error(value.error || `Agents overview is unavailable (${response.status})`);
    const data = value.data ?? value;
    if (request === overviewRead) { rememberOverview(data); kept = data; }
    return data;
  } catch (error) {
    if (request === overviewRead && !connectionSnapshot()) rememberOverview(null);
    throw error;
  }
}

export function useAgentsOverview(pane, { enabled = true } = {}) {
  const [state, setState] = useState({ data: kept, error: "", busy: false });
  const revision = useOs(s => s.agentsOverviewRevision);
  const night = useOs(s => s.nightshift);
  const bus = useOs(s => s.bus.state);
  const flight = useRef(false), alive = useRef(true), last = useRef(0), tries = useRef(0);
  const load = useCallback(async () => {
    if (!enabled || flight.current || document.hidden || connectionSnapshot() || pane.current?.closest('[aria-hidden="true"], [inert]')) return;
    flight.current = true; last.current = Date.now();
    setState(s => ({ ...s, busy: true }));
    try { const data = await readOverview(); if (alive.current) setState({ data, error: data.error || "", busy: false }); }
    catch (error) { if (alive.current) setState(s => ({ ...s, busy: false, error: error.message })); }
    finally { flight.current = false; }
  }, [pane, enabled]);
  useEffect(() => {
    if (!enabled) return;
    alive.current = true; void load();
    // One aggregate fallback for sources without events. No per-source polls;
    // hidden panes/pages stop requesting, event bursts coalesce below.
    const timer = setInterval(load, 15000);
    const visible = () => { if (!document.hidden) void load(); };
    const unwatch = subscribeConnection(() => { if (!connectionSnapshot()) visible(); });
    const surface = pane.current?.closest(".nx-surface");
    const observer = new MutationObserver(visible);
    if (surface) observer.observe(surface, { attributes: true, attributeFilter: ["aria-hidden", "inert"] });
    document.addEventListener("visibilitychange", visible);
    return () => { alive.current = false; unwatch(); clearInterval(timer); observer.disconnect(); document.removeEventListener("visibilitychange", visible); };
  }, [load, enabled]);
  useEffect(() => {
    const timer = setTimeout(load, Math.max(400, 3000 - (Date.now() - last.current)));
    return () => clearTimeout(timer);
  }, [revision, night, bus, load]);
  useEffect(() => {
    const delay = rereadDelay(state.data, tries.current);
    tries.current = state.data?.stillReading ? tries.current + 1 : 0;
    if (delay == null) return;
    const timer = setTimeout(load, delay);
    return () => clearTimeout(timer);
  }, [state.data, load]);
  return { ...state, reload: load };
}

export function stopOverviewAgent(target) {
  if (target.kind === "session") return callNx("connected_session_stop_command", { runId: target.id });
  if (target.kind === "nightshift") return nightshift("stop", { id: target.id });
  if (target.kind === "conductor") return conductorControl(target.id, "stop");
  if (target.kind === "mission") return callTool("neyvia.mission.control", { id: target.id, action: "stop" });
  if (target.kind === "autopilot") return autopilotStop(target.id);
  if (target.kind === "timer") return callTool("neyvia.timer.stop", { id: target.id });
  if (target.kind === "routine") return callTool("neyvia.workflow.stop", { runId: target.id });
  if (target.kind === "app") return pressDesk("security", "stop", { job: target.id }); // any app's job stops the same way
  if (target.kind === "unity-editor") return pressDesk("unity", "editor-stop", { project: target.id });
  if (target.kind === "redteam") return pressDesk("security", "campaign-stop", { id: target.id });
  if (target.kind === "cua") return callNx("cua_end_command", { sessionId: target.id }); // the session's own End: the agent loses the app, nothing else changes
  return callTool(`neyvia.${target.kind}.stop`, { run: target.id });
}

export async function messageOverviewAgent(row, text) {
  // The person's own message, sent the way the chat's box sends it: into the running turn, else as the next one.
  const { run } = await callNx("connected_session_read_command", { id: row.sessionId, runOnly: true }, { priority: "high" });
  if (!isRunActive(run)) { await sendMessage(row.sessionId, text); return { delivery: "sent" }; }
  const steered = await callNx("connected_session_steer_command", { runId: run.runId, message: text, options: {} }, { priority: "high" });
  return { delivery: steered.lastSteer?.delivery || "sent" };
}
