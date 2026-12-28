import { useEffect, useMemo, useSyncExternalStore } from "react";

import { callNx } from "./nxApi.js";
import { readOverview } from "./nxAgentsOverviewApi.js";
import { conductorControl, conductorGet, conductorList, conductorPlan, conductorReview, runtimeMatrix, saveProfile } from "./nxAgentsApi.js";
import { listMissions, missionRequest } from "./nxBus.js";
import { approveAndStart, controlMission } from "./nxOrchestraApi.js";
import { nightshift } from "./nxNightShiftApi.js";
import { useOs } from "./nxOsStore.js";
import { parallelAction, readParallel } from "./nxParallelApi.js";
import { local } from "./nxPrimitives.jsx";
import { allTeams, checksFor, groupTeams } from "./nxTogetherModel.js";

// Every team on this PC in one place: plans (/api/ui/missions), goals a planner splits (conductor_*) and helpers on their
// own copies (/api/ui/parallel). One store for the whole page, so a second visit paints what is known and refreshes behind
// it; each engine fills in as it answers, none waits for another. `?fixtures=1&work=<scene>` shows made-up teams in vite dev.

const query = () => new URLSearchParams(globalThis.location?.search || "");
const scene = () => (import.meta.env?.DEV === true && query().get("fixtures") === "1" ? query().get("work") || "" : "");
const fixture = async () => (import.meta.env?.DEV ? import("./nxTogetherFixture.js") : null); // scene() already asked for dev; said again here so the build leaves the file out

let store = { missions: null, jobs: null, runs: null, chats: {}, faults: {}, pending: null };
const listeners = new Set();
const put = change => { store = { ...store, ...change }; for (const listener of listeners) listener(); };

const SOURCES = {
  missions: async () => (await listMissions())?.missions || [],
  jobs: async () => (await conductorList({ limit: 50 }))?.jobs || [],
  runs: async () => (await readParallel())?.runs || [],
};
const busy = {};
async function read(key) {
  if (busy[key]) return busy[key];
  busy[key] = (async () => {
    try {
      const rows = await (scene() ? fixture().then(module => module.fixtureTeams(scene())[key]) : SOURCES[key]());
      put({ [key]: rows, faults: { ...store.faults, [key]: "" } });
    } catch (failure) {
      put({ [key]: store[key] || [], faults: { ...store.faults, [key]: failure?.message || "Your PC can't be reached." } });
    } finally { busy[key] = null; }
  })();
  return busy[key];
}
export const refreshTeams = () => Promise.all(Object.keys(SOURCES).map(read));

// Which chat belongs to a plan's helper: the PC resolves each run to its chat. Only asked while a helper has one.
let chatsRead = null;
function readChats() {
  chatsRead ||= readOverview().then(data => {
    const chats = {};
    for (const node of data?.nodes || []) if (node.runId && node.sessionId) chats[node.runId] = node.sessionId;
    put({ chats });
  }).catch(() => { /* no link is shown; the helper's words stay readable */ }).finally(() => { chatsRead = null; });
}

const LIVE = new Set(["planning", "working", "needs"]);
const remembered = () => local.get("work.teams", []);
let kept = "";
/** What the next visit can paint before any answer: names, states and counts, never a whole plan. */
function remember(teams) {
  const rows = teams.slice(0, 12).map(({ raw: _raw, turns: _turns, helpers, earlier: _earlier, checks: _checks, ...row }) => ({
    ...row, remembered: true, checks: [], turns: [], earlier: [], helpers: helpers.slice(0, 8).map(({ id, title, state, word, app, model, main }) => ({ id, title, state, word, app, model, main, needs: [], line: "" })),
  }));
  const text = JSON.stringify(rows);
  if (text !== kept && text.length < 60000) { kept = text; local.set("work.teams", rows); }
}

/** Every team, kept live while shown: quickly while one works, slowly otherwise, never on a hidden page. */
export function useTeams() {
  const state = useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, () => store);
  const events = useOs(os => os.nightshift);
  const ready = state.missions !== null && state.jobs !== null && state.runs !== null;
  const teams = useMemo(() => {
    const fresh = allTeams({ missions: state.missions || [], jobs: state.jobs || [], runs: state.runs || [], chats: state.chats });
    const known = new Set([state.missions && "plan", state.jobs && "goal", state.runs && "copies"].filter(Boolean));
    return [...(state.pending ? [state.pending] : []), ...fresh, ...(ready ? [] : remembered().filter(row => !known.has(row.source)))];
  }, [state, ready]);
  const live = teams.some(row => LIVE.has(row.state));
  useEffect(() => { void refreshTeams(); }, [events]);
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) void refreshTeams(); }, live ? 3000 : 15000);
    return () => clearInterval(timer);
  }, [live]);
  const runs = (state.missions || []).some(row => (row.tasks || []).some(task => task.runId));
  useEffect(() => { if (runs && !scene()) readChats(); }, [runs, live]);
  const groups = useMemo(() => groupTeams(teams), [teams]);
  useEffect(() => { if (ready && !state.pending) remember([...groups.needs, ...groups.working, ...groups.earlier]); }, [ready, groups, state.pending]);
  const fault = ready && !teams.length ? Object.values(state.faults).find(Boolean) || "" : "";
  return { teams, groups, ready, fault };
}

/** The open team's own file, read faster than the list while a planner or a helper works on it. */
export function useTeamDetail(id, live) {
  useEffect(() => {
    const job = String(id || "").startsWith("conductor:") ? id.slice(10) : "";
    if (!job || scene()) return undefined;
    let alive = true;
    const load = () => conductorGet(job).then(found => {
      if (!alive || !found) return;
      const rows = store.jobs || [];
      put({ jobs: rows.some(row => row.id === job) ? rows.map(row => (row.id === job && String(found.updatedAt || "") >= String(row.updatedAt || "") ? found : row)) : [found, ...rows] });
    }).catch(() => {});
    void load();
    const timer = live ? setInterval(() => { if (!document.hidden) void load(); }, 1500) : 0;
    return () => { alive = false; clearInterval(timer); };
  }, [id, live]);
}

let matrix = null;
let matrixRead = null;
const matrixListeners = new Set();
const readMatrix = () => {
  matrixRead ||= (scene() ? fixture().then(module => module.fixtureMatrix()) : runtimeMatrix()).then(found => { matrix = found; for (const listener of matrixListeners) listener(); }).catch(() => {}).finally(() => { matrixRead = null; });
};
/** Which apps and models this PC offers, and who plans, builds and checks. Remembered, so the choice shows at once. */
export function useRouting() {
  const value = useSyncExternalStore(listener => { matrixListeners.add(listener); return () => matrixListeners.delete(listener); }, () => matrix);
  useEffect(() => { if (!matrix) readMatrix(); }, []);
  const saved = useMemo(() => (value ? null : local.get("work.profiles", null)), [value]);
  useEffect(() => { if (value?.profiles) local.set("work.profiles", value.profiles); }, [value]);
  return value || (saved ? { runtimes: [], profiles: saved } : null);
}
export async function saveRoute(name, route) {
  if (scene()) { matrix = { ...matrix, profiles: { ...matrix?.profiles, [name]: route } }; }
  else { const answer = await saveProfile(name, route); matrix = { ...(matrix || {}), profiles: answer.profiles }; }
  for (const listener of matrixListeners) listener();
}

const requestId = () => `ui-work-${globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`}`;
let lastAsk = { key: "", id: "" };

/**
 * One sentence in, a plan out: nothing runs until the person starts it. The team shows at once as "Planning"; asking again
 * with the same words after a lost connection joins the same plan instead of making a second one.
 */
export async function planGoal({ goal, folder, checks = "", minutes = 30, routes = {} }) {
  const key = JSON.stringify([goal, folder, checks, minutes]);
  if (lastAsk.key !== key) lastAsk = { key, id: requestId() };
  put({ pending: {
    id: "new", source: "goal", goal, folder, project: String(folder).split(/[\\/]/).filter(Boolean).pop() || "", state: "planning", word: "Planning", helpers: [], checks: checksFor(goal, checks).map(text => ({ text, ok: null, seen: "" })),
    done: 0, total: 0, since: new Date().toISOString(), at: new Date().toISOString(), can: {}, earlier: [], turns: [], why: "", joining: "", tokens: null,
  } });
  try {
    for (const name of ["planner", "executor", "verifier"]) {
      const route = routes[name];
      if (route && !route.saved) { const { saved: _saved, ...plain } = route; await saveRoute(name, plain); }
    }
    const seconds = Math.min(86400, Math.max(30, Math.round(Number(minutes) * 60) || 1800));
    const answer = scene() ? { job: (await fixture()).fixtureJob("planning", { goal, folder }) } : await conductorPlan({ requestId: lastAsk.id, goal, folder, acceptanceChecks: checksFor(goal, checks), maxRuntimeSeconds: seconds });
    lastAsk = { key: "", id: "" };
    put({ pending: null, jobs: [answer.job, ...(store.jobs || []).filter(row => row.id !== answer.job.id)] });
    return `conductor:${answer.job.id}`;
  } catch (failure) { put({ pending: null }); throw failure; }
}

const idOf = team => team.id.slice(team.id.indexOf(":") + 1);
const keepJob = job => { if (job) put({ jobs: (store.jobs || []).map(row => (row.id === job.id ? job : row)) }); };

/** Everything a team can be told to do, whichever engine runs it. Resolves after the new state is read. */
export async function tellTeam(team, action, fields = {}) {
  const id = idOf(team);
  if (scene() && team.source !== "copies") await (await fixture()).fixtureTell(team, action, fields);
  else if (team.source === "goal") keepJob(await conductorControl(id, action === "start" && team.can.resume ? "resume" : action));
  else if (team.source === "plan") {
    // The press on Start, with every helper and its words on the screen, is the owner's yes to exactly this plan.
    const outcome = await controlMission(id, action === "resume" ? "start" : action);
    if (outcome.approval) {
      const second = await approveAndStart(id, outcome.approval);
      if (second.approval) throw new Error("Neyvia still asks for your approval. It is in Needs you.");
    }
  } else {
    const reply = await parallelAction(action, { run: id, ...fields });
    await read("runs");
    return reply;
  }
  await read(team.source === "goal" ? "jobs" : "missions");
  return null;
}

/** The person looked at work held for them: take it as it is, or send it back with what must change. */
export async function reviewWork(team, task, note = "") {
  if (scene()) await (await fixture()).fixtureTell(team, "answer", {});
  else keepJob(await conductorReview(idOf(team), note ? "send_back" : "accept", task, note));
  await read("jobs");
}
/** A step of a plan that nothing could check is done because the person says so. */
export async function markDone(helper) {
  if (!scene()) await nightshift("accept", { id: helper.id });
  await read("missions");
}

/** Yes or no to what a helper asked before it goes on. The answer goes to that helper's own chat. */
export async function answerRequest(team, helper, decision) {
  if (scene() && team.source !== "copies") await (await fixture()).fixtureTell(team, "answer", { helper: helper.id, decision });
  else await callNx("connected_session_answer_command", { runId: helper.runId, requestId: helper.request.requestId, response: { decision } });
  await read(team.source === "copies" ? "runs" : "jobs");
}
/** New words for a helper that has not started. */
export async function changeBrief(team, helper, prompt) {
  if (scene()) return;
  await missionRequest("control", { id: idOf(team), action: "redirect", taskId: helper.id, prompt });
  await read("missions");
}
