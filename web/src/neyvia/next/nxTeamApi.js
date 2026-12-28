import { useEffect, useRef, useState } from "react";
import { backendBase } from "./nxApi.js";
import { subscribeTeam } from "./nxBus.js";

// Live teams (src/grant_agent/team_room.py, team_tools.py): GET/POST /api/ui/team for the in-chat Team card and the
// Team pane. Nothing here polls: a read happens once, then again whenever the bus says that team changed
// (team.changed), so the card moves the moment an agent posts.

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

export const captureUrl = url => (url ? `${base()}${url}` : "");

export async function readTeam(id, { signal } = {}) {
  let response;
  try { response = await fetch(`${base()}/api/ui/team?id=${encodeURIComponent(id)}`, { credentials: "include", signal }); }
  catch (error) { if (error?.name === "AbortError") throw error; throw new Error("The PC service can't be reached."); }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || `The team could not be read (HTTP ${response.status}).`);
  return result?.data ?? result;
}

/** The latest teams of this PC, for the Team screen opened without one. null while the first read is out. */
export function useRecentTeams() {
  const [teams, setTeams] = useState(null);
  useEffect(() => {
    let alive = true;
    const look = () => fetch(`${base()}/api/ui/team`, { credentials: "include" }).then(response => response.json())
      .then(result => { if (alive) setTeams((result?.data ?? result)?.teams || []); }).catch(() => { if (alive) setTeams(current => current || []); });
    void look();
    const off = subscribeTeam(look);
    return () => { alive = false; off(); };
  }, []);
  return teams;
}

export async function teamAction(operation, body) {
  const response = await fetch(`${base()}/api/ui/team`, { method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ operation, ...body }) });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || `That did not reach the team (HTTP ${response.status}).`);
  return result?.data ?? result;
}

/** The team a chat started at about the time of its start call, when the call's own result does not name it. */
export function useTeamForChat(sessionId, at, enabled) {
  const [found, setFound] = useState({ id: null, done: !enabled });
  useEffect(() => {
    if (!enabled || !sessionId) return undefined;
    let alive = true;
    const look = () => fetch(`${base()}/api/ui/team?chat=${encodeURIComponent(sessionId)}`, { credentials: "include" })
      .then(response => response.json()).then(result => {
        if (!alive) return;
        const since = Date.parse(at || "") || 0;
        const gap = row => Math.abs((Date.parse(row.createdAtUtc || "") || 0) - since);
        const rows = ((result?.data ?? result)?.teams || [])
          .filter(row => row.ownerChat === sessionId && (!since || gap(row) < 10 * 60000))
          .sort((a, b) => gap(a) - gap(b));
        setFound({ id: rows[0]?.teamId || null, done: true });
      }).catch(() => { if (alive) setFound({ id: null, done: true }); });
    look();
    const off = subscribeTeam(payload => { if (payload?.ownerChat === sessionId) look(); });
    return () => { alive = false; off(); };
  }, [sessionId, at, enabled]);
  return found;
}

/** Teams this chat started that are live or closed in the last three hours, newest first. A finished turn folds its
 * tool calls away, and the Team card with them; this keeps the team in sight for as long as it matters. */
export function useChatTeams(sessionId) {
  const [teams, setTeams] = useState([]);
  useEffect(() => {
    if (!sessionId) return undefined;
    let alive = true;
    const look = () => fetch(`${base()}/api/ui/team?chat=${encodeURIComponent(sessionId)}`, { credentials: "include" })
      .then(response => response.json()).then(result => {
        if (!alive) return;
        const recent = Date.now() - 3 * 3600000;
        setTeams(((result?.data ?? result)?.teams || []).filter(row => row.ownerChat === sessionId
          && (row.state === "active" || (Date.parse(row.updatedAtUtc || "") || 0) > recent)));
      }).catch(() => {});
    look();
    const off = subscribeTeam(payload => { if (payload?.ownerChat === sessionId) look(); });
    return () => { alive = false; off(); };
  }, [sessionId]);
  return teams;
}

/** One team's board, read again on every team.changed for it. A slow backup read every 60 s covers a dropped stream. */
export function useTeam(id) {
  const [state, setState] = useState({ team: null, error: "", loading: Boolean(id) });
  const pending = useRef(null);
  useEffect(() => {
    if (!id) return undefined;
    let alive = true;
    let controller = null;
    const load = () => {
      controller?.abort();
      controller = new AbortController();
      readTeam(id, { signal: controller.signal })
        .then(team => { if (alive) setState({ team, error: "", loading: false }); })
        .catch(error => { if (alive && error?.name !== "AbortError") setState(current => ({ ...current, error: error.message, loading: false })); });
    };
    load();
    const off = subscribeTeam(payload => {
      if (payload?.teamId !== id) return;
      clearTimeout(pending.current);
      pending.current = setTimeout(load, 120); // a burst of posts is one read
    });
    const backup = setInterval(load, 60000);
    return () => { alive = false; off(); clearInterval(backup); clearTimeout(pending.current); controller?.abort(); };
  }, [id]);
  return state;
}

const TEAM_CALL = /(?:^|[._])team[._]start$/;
const TEAM_ID = /\\?"teamId\\?"\s*:\s*\\?"(tm-[0-9a-f]{10})/;

function parsed(value) {
  if (value && typeof value === "object") return value;
  try { return JSON.parse(String(value || "")); } catch { return {}; }
}

/** neyvia.team.start called directly (team_start, mcp__neyvia__team_start) or through tools_call. */
export function isTeamStart(item) {
  if (item?.kind !== "tool") return false;
  const data = item.data || {};
  const name = String(data.name || data.tool || "").split("__").pop();
  if (TEAM_CALL.test(name)) return true;
  // Pack chats (Claude Code, Codex) reach mutating tools through CL: neyvia.cl lines "run team.team-run(...)" or
  // "team.start(...)". The result may not name the team (the pack's call can time out while members start), so the
  // card then finds the team this chat started at that time (useTeamForChat).
  if (/(^|[._])cl$/.test(name)) {
    const args = parsed(data.input ?? data.args);
    return /\bteam\.(start|team-run)\(/.test(String(args.lines || ""));
  }
  if (!/(^|[._])(tools_call|call|invoke)$/.test(name)) return false;
  const args = parsed(data.input ?? data.args);
  return ["neyvia.team.start", "team.start"].includes(String(args.tool || args.toolName || args.name || ""));
}

/** The team's id from the call's result. */
export function teamIdOf(item) {
  const data = item?.data || {};
  for (const raw of [data.output, data.result]) {
    const value = parsed(raw);
    if (value.teamId) return String(value.teamId);
    const text = typeof raw === "string" ? raw : JSON.stringify(raw || "");
    const match = text.match(TEAM_ID) || text.match(/\b(tm-[0-9a-f]{10})\b/);
    if (match) return match[1];
  }
  return null;
}

export const ROLE_TONE = { working: "live", starting: "live", waiting: "waiting", idle: "waiting", blocked: "gold", done: "green", failed: "red" };
export const STATUS_WORD = { working: "working", starting: "starting", waiting: "waiting", idle: "idle", blocked: "blocked", done: "done", failed: "failed" };

/** Frames of one artifact, without its contact sheet. */
export const framesOf = artifact => (artifact?.captures || []).filter(capture => !capture.sheet && !capture.extra);
export const sheetOf = artifact => (artifact?.captures || []).find(capture => capture.sheet) || null;
