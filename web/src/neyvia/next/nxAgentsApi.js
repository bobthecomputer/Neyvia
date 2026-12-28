import { backendBase, callNx } from "./nxApi.js";
import { serviceFetch } from "./nxServiceFetch.js";

// The user side of the Conductor (plan 15 T9) and Autopilot (T17). Both are
// owner-only and durable on the PC, so polling a read is the truth and survives
// a backend restart. The bot side is the same state: neyvia.conductor.* and
// neyvia.autopilot.*.
//   Conductor: conductor_{plan,get,list,control}_command through /api/backend
//              (desktop: the same commands over IPC).
//   Autopilot: POST/GET /api/ui/autopilot; when this PC's service answers that
//              route with 404 (an older build), the same function through
//              POST /api/ui/tools/call {tool:"neyvia.autopilot.<op>"}.
//   Routes:    GET/POST /api/ui/runtime {action:"profile", name, route}.

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function request(path, body) {
  let response;
  try {
    response = await serviceFetch(`${base()}${path}`, body ? {
      method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    } : { credentials: "include" });
  } catch {
    throw Object.assign(new Error("The PC service can't be reached."), { status: 0 });
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) {
    const message = response.status === 401 ? "This browser is signed out of your PC. Reload the page to sign in again."
      : result?.error || `Your PC refused that (${response.status}).`;
    throw Object.assign(new Error(message), { status: response.status, data: result?.data ?? null });
  }
  return result?.data ?? result;
}

// ---- conductor ---------------------------------------------------------------

export const conductorList = ({ limit = 25, offset = 0 } = {}) => callNx("conductor_list_command", { limit, offset });
export const conductorGet = id => callNx("conductor_get_command", { id }).then(result => result.job);
export const conductorControl = (id, action) => callNx("conductor_control_command", { id, action }).then(result => result.job);
/** The person's answer to work held for them: "accept", or "send_back" with a note of what must change. */
export const conductorReview = (id, action, task, note = "") => callNx("conductor_review_command", { id, action, task, ...(note ? { note } : {}) }).then(result => result.job);
export const conductorPlan = ({ requestId, goal, folder, acceptanceChecks, maxRuntimeSeconds }) =>
  callNx("conductor_plan_command", { requestId, goal, folder, acceptanceChecks, ...(maxRuntimeSeconds ? { maxRuntimeSeconds } : {}) });

// ---- routing profiles (Runtime matrix) ------------------------------------------

export const runtimeMatrix = () => request("/api/ui/runtime");
export const saveProfile = (name, route) => request("/api/ui/runtime", { action: "profile", name, route });

// ---- autopilot ---------------------------------------------------------------

let autopilotRoute = "http"; // "http" until the service says it has no /api/ui/autopilot
async function autopilot(operation, args = {}) {
  if (autopilotRoute === "http") {
    try {
      if (operation === "get") return await request(`/api/ui/autopilot?runId=${encodeURIComponent(args.runId)}`);
      if (operation === "list") return await request("/api/ui/autopilot");
      return await request("/api/ui/autopilot", { operation, ...args });
    } catch (error) {
      if (error.status !== 404 || !/route/i.test(error.message)) throw error;
      autopilotRoute = "tool";
    }
  }
  const answer = await request("/api/ui/tools/call", { tool: `neyvia.autopilot.${operation}`, arguments: args });
  const result = answer?.result ?? answer;
  if (result?.ok === false && !result.run) throw new Error(result.error || "Autopilot refused that");
  return result;
}

/** Start in the background; a retry with the same requestId returns the same run. */
export const autopilotStart = ({ requestId, text, sessionId, scopeTools, maxModelCalls, maxSeconds, turnOptions }) =>
  autopilot("start", { requestId, text, scopeTools, background: true, ...(sessionId ? { sessionId } : {}),
    ...(maxModelCalls ? { maxModelCalls } : {}), ...(maxSeconds ? { maxSeconds } : {}),
    ...(turnOptions && Object.keys(turnOptions).length ? { turnOptions } : {}) });
export const autopilotGet = runId => autopilot("get", { runId });
export const autopilotList = () => autopilot("list");
export const autopilotStop = runId => autopilot("stop", { runId });
/** Remove a run that isn't working from its chat for good (turns a held run off; clears the checklist it mirrored). */
export const autopilotDismiss = runId => autopilot("dismiss", { runId });
export const autopilotResume = runId => autopilot("resume", { runId, background: true });

// ---- workflows (plan 33 T8) -----------------------------------------------------
// Reusable one-click pipelines: GET/POST /api/ui/workflows (owner only, durable on the PC); the bot side is
// neyvia.workflow.* on the same files. Reads are the truth; the bus event workflow.state only arrives sooner.

async function workflows(operation, args = {}) {
  if (operation === "run_get") return request(`/api/ui/workflows?runId=${encodeURIComponent(args.runId)}`);
  if (operation === "get") return request(`/api/ui/workflows?id=${encodeURIComponent(args.id)}`);
  if (operation === "runs") return request(`/api/ui/workflows?scope=runs${args.sessionId ? `&sessionId=${encodeURIComponent(args.sessionId)}` : ""}${args.limit ? `&limit=${args.limit}` : ""}`);
  if (operation === "list") return request("/api/ui/workflows");
  return request("/api/ui/workflows", { operation, ...args });
}

export const workflowList = () => workflows("list");
/** The owner's Delete in Saved routines: every version leaves the library, its scheduled runs are cancelled; past runs stay. */
export const workflowDelete = id => workflows("delete", { id });
/** Cancel one scheduled run (the same control as What's running › Switched on › Scheduled for later). */
export const cancelScheduled = async id => {
  const { callTool } = await import("./nxBus.js");
  const reply = await callTool("neyvia.agents.switch", { id: `schedule:${id}` });
  const result = reply?.result ?? reply;
  if (result?.ok === false) throw new Error(result.error || "The scheduled run was not cancelled");
  return result;
};
export const workflowGet = id => workflows("get", { id });
export const workflowRuns = ({ sessionId, limit } = {}) => workflows("runs", { sessionId, limit });
export const workflowRunGet = runId => workflows("run_get", { runId });
/** Draft from plain words; save:true keeps it in the library at once. */
export const workflowDraft = ({ text, sessionId, save, title }) => workflows("draft", { text, ...(sessionId ? { sessionId } : {}), ...(save ? { save: true } : {}), ...(title ? { title } : {}) });
export const workflowSave = workflow => workflows("save", { workflow });
// `access` (read-only | workspace | full-access) is the access chosen for the chat in the composer. The PC honours it only on
// the owner's own call and decides a routine's authority itself (plan 36 B23); an agent can't raise it.
const withAccess = access => (access ? { access } : {});
/** Start a saved workflow (id) or an inline document; a retry with the same requestId returns the same run. */
export const workflowRun = ({ id, workflow, inputs, sessionId, requestId, access }) =>
  workflows("run", { ...(id ? { id } : {}), ...(workflow ? { workflow } : {}), inputs: inputs || {}, ...(sessionId ? { sessionId } : {}), ...(requestId ? { requestId } : {}), ...withAccess(access) });
export const workflowStop = runId => workflows("stop", { runId });
export const workflowResume = (runId, access) => workflows("resume", { runId, ...withAccess(access) });
export const workflowSchedule = ({ id, when, afterSeconds, inputs, requestId, sessionId, access }) =>
  workflows("schedule", { id, ...(when ? { when } : {}), ...(afterSeconds ? { afterSeconds } : {}), inputs: inputs || {}, requestId, ...(sessionId ? { sessionId } : {}), ...withAccess(access) });
/** Hand a routine to the shared task engine; the mode records the owner's availability. */
export const workflowNightshift = ({ id, inputs, folder, harness, sessionId, mode = "autonomous" }) =>
  workflows("nightshift", { id, mode, inputs: inputs || {}, ...(folder ? { folder } : {}), ...(harness ? { harness } : {}), ...(sessionId ? { sessionId } : {}) });
export const workflowEvolve = ({ id, apply, sessionId }) => workflows("evolve", { id, apply: Boolean(apply), ...(sessionId ? { sessionId } : {}) });
