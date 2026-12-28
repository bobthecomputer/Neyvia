import { markForHarness } from "./nxMissionsModel.js";

// Mission timeline (plan 29): pure helpers for NxMissionTimeline. The backend (src/grant_agent/mission_timeline.py)
// decides every stage from evidence; nothing here infers a stage, an issue or a check. It only orders, labels and
// points evidence at the pane that opens it. Shapes: plans/29-mission-timeline-api.md.

export const STAGES = [
  { id: "goal", label: "Goal received" },
  { id: "work", label: "Work distributed" },
  { id: "issue", label: "Issue detected" },
  { id: "correction", label: "Correction verified" },
  { id: "review", label: "Ready for review" },
];
const STAGE_STATUSES = ["pending", "active", "done", "attention", "skipped"];

export const STATE_LABEL = { running: "Running", attention: "Needs you", review: "Ready for you", done: "Done", stopped: "Stopped", failed: "Failed" };
export const STATE_TONE = { running: "live", attention: "red", review: "gold", done: "green", stopped: "idle", failed: "red" };
export const STATUS_WORD = { pending: "not reached", active: "in progress", done: "done", attention: "needs attention", skipped: "skipped" };
// A stage named for its outcome reads as already true while it is still happening ("Correction verified · resolving").
const ACTIVE_LABEL = { correction: "Fixing", review: "Getting ready" };
// The PC's own stage names ("Work distributed") are for its records; a person reads one plain word.
const PLAIN_LABEL = { goal: "Goal", work: "Work", issue: "Problems", correction: "Fixes", review: "Your review" };
export const stageLabel = stage => (stage?.status === "active" && ACTIVE_LABEL[stage.id]) || PLAIN_LABEL[stage?.id] || stage?.label || "";

/** `parallel:<run>` → { kind, id }. */
export function splitMissionId(missionId) {
  const text = String(missionId || "");
  const at = text.indexOf(":");
  return at > 0 ? { kind: text.slice(0, at), id: text.slice(at + 1) } : { kind: "", id: text };
}

/** The timeline in the contract's shape, with the five stages always present and in order. Null stays null. */
export function shapeTimeline(raw) {
  if (!raw || typeof raw !== "object") return null;
  const given = new Map((Array.isArray(raw.stages) ? raw.stages : []).map(stage => [stage?.id, stage]));
  const stages = STAGES.map(({ id, label }) => {
    const stage = given.get(id) || {};
    const status = STAGE_STATUSES.includes(stage.status) ? stage.status : "pending";
    const events = (Array.isArray(stage.events) ? stage.events : []).filter(Boolean)
      .map((event, index) => ({ ...event, key: event.id || `${event.at || ""}:${event.kind || ""}:${index}`, evidence: Array.isArray(event.evidence) ? event.evidence.filter(item => item?.ref || item?.label) : [] }))
      .sort((a, b) => (Date.parse(a.at) || 0) - (Date.parse(b.at) || 0));
    return { id, label: stage.label || label, status, note: stage.note || (status === "skipped" ? "No issues" : ""), events };
  });
  return {
    missionId: String(raw.missionId || ""), kind: raw.kind || splitMissionId(raw.missionId).kind, title: raw.title || "",
    state: raw.state in STATE_LABEL ? raw.state : "running", stages,
    actors: Array.isArray(raw.actors) ? raw.actors : [], counts: raw.counts || {}, summary: raw.summary || "",
    actions: (Array.isArray(raw.actions) ? raw.actions : []).filter(action => action?.id && action?.request),
    links: Array.isArray(raw.links) ? raw.links.map(String) : [], updatedAt: raw.updatedAt || "", builtMs: raw.builtMs ?? null,
  };
}

/** Review and done settle into the one calm summary line. */
export const settled = timeline => ["review", "done"].includes(timeline?.state);

/** The stage that holds the eye: one that needs attention, else the active one. */
export function focusStage(timeline) {
  const stages = timeline?.stages || [];
  return stages.find(stage => stage.status === "attention") || stages.find(stage => stage.status === "active") || null;
}

// What a collapsed card says for each stage: what is happening for the person, not the stage's name
// ("Work distributed" read as jargon in the chat, 15 Oct). The stage names stay in the opened timeline.
const STAGE_NOW = {
  goal: "Goal noted, planning the work",
  work: "Work under way",
  issue: "Needs attention",
  correction: "Checking a fix",
  review: "Ready for you to review",
};

/** One short line for a collapsed card: where the mission stands, in plain words. */
export function headline(timeline) {
  if (!timeline) return "";
  if (settled(timeline) && timeline.summary) return timeline.summary;
  const stage = focusStage(timeline);
  if (stage) {
    const now = STAGE_NOW[stage.id] || stage.label;
    return stage.note ? `${now}: ${stage.note}` : now;
  }
  return STATE_LABEL[timeline.state] || "";
}

/** ProviderMark id for an actor. LAYA is Neyvia's own agent; the owner gets no brand mark. */
export function actorMark(actor) {
  const app = String(actor?.app || "");
  if (app === "owner" || app === "you") return "";
  if (app === "laya") return "neyvia";
  return markForHarness(app);
}

export function actorName(actor) {
  if (!actor) return "";
  if (actor.label) return actor.label;
  const app = { claude: "Claude Code", "claude-code": "Claude Code", codex: "Codex", opencode: "OpenCode", neyvia: "Neyvia", laya: "LAYA", owner: "You" }[actor.app] || actor.app || "";
  return [app, actor.model].filter(Boolean).join(" · ");
}

/** "5m ago" / "just now", and the exact time for the title. */
export function timeOf(at, ago) {
  const time = Date.parse(at || "");
  if (!Number.isFinite(time)) return { short: "", exact: "" };
  const rel = ago(at);
  return { short: rel === "now" ? "just now" : `${rel} ago`, exact: new Date(time).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "medium" }) };
}

const looksLikePath = ref => /[\\/]/.test(ref) && /\.[A-Za-z0-9]{1,8}$/.test(ref);

/**
 * Where an evidence chip leads. file/log paths → the file pane; chat → the session; run/brief → the pane that owns it;
 * commit and a receipt that is not a file → show (copy) the ref.
 */
export function evidenceTarget(evidence) {
  const kind = String(evidence?.kind || "");
  const ref = String(evidence?.ref || "");
  if (!ref) return { type: "none" };
  if (kind === "chat") return { type: "chat", sessionId: ref.startsWith("chat:") ? ref.slice(5) : ref };
  if ((kind === "file" || kind === "log" || kind === "receipt") && looksLikePath(ref)) return { type: "pane", kind: "file", target: ref };
  if (kind === "file") return { type: "pane", kind: "file", target: ref };
  if (kind === "brief") return { type: "pane", kind: "mission", target: "nightshift" };
  if (kind === "run") {
    const { kind: owner, id } = splitMissionId(ref);
    if (owner === "parallel") return { type: "pane", kind: "parallel", target: id };
    if (owner === "conductor") return { type: "pane", kind: "mission", target: ref };
    if (owner === "mission") return { type: "pane", kind: "mission", target: id };
    if (owner === "night") return { type: "pane", kind: "mission", target: "nightshift" };
    return { type: "pane", kind: "agentview", target: ref };
  }
  return { type: "copy", text: ref, what: kind === "commit" ? "Commit" : kind === "receipt" ? "Receipt" : "Reference" };
}

/** The label a chip shows: the backend's own, or a short ref. */
export function evidenceLabel(evidence) {
  if (evidence?.label) return evidence.label;
  const ref = String(evidence?.ref || "");
  if (evidence?.kind === "commit") return ref.slice(0, 7);
  return ref.split(/[\\/]/).filter(Boolean).pop() || ref;
}

/** Every mission id a shown timeline depends on: its own and its links (a chat's parallel runs). */
export function watchedIds(missionId, timeline) {
  return [...new Set([missionId, timeline?.missionId, ...(timeline?.links || [])].filter(Boolean))];
}

/** Overview row → mission id. Only root rows of a mission kind have one (`parallel:<run>`, not `parallel:<run>:<lane>`). */
export function rowMissionId(row) {
  if (!row || row.parentId) return "";
  const match = /^(parallel|conductor|mission|night|chat):[^:]+$/.exec(String(row.id || ""));
  return match ? row.id : "";
}
