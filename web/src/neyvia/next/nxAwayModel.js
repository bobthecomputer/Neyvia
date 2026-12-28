// The list for while you're away, in the order a person reads it: what needs them, what came out, what is being done, what
// is next. Shapes the board (nxNightShiftModel.shapeBoard) and the recap of the last night; no requests here.

import { holdNote, plainReason } from "./nxTogetherModel.js";
import { canMarkDone, completionOptions, evidenceView, harnessLabel } from "./nxNightShiftModel.js";
import { folderWords } from "./nxFolderWords.js";
import { prettyModel } from "./nxModelLabel.js";
import { plainWords } from "./nxSummarySignals.js";

const folderName = path => folderWords(String(path || "").split(/[\\/]/).filter(Boolean).pop() || "", path);
const oneLine = text => plainWords(text).replace(/[*`#>]+/g, "").replace(/\s+/g, " ").trim();
const onHold = task => task.status === "blocked" && holdNote(task.reason) !== null;
const stoppedByYou = task => task.status === "blocked" && /^stopped by/i.test(task.reason || "");
export const tonight = task => task.mode === "night";
/** When a task starts, as one choice in the box and as a word on its row. */
export const STARTS = [
  { value: "now", label: "As soon as there's room", line: "Starts as soon as there's room" },
  { value: "night", label: "Tonight from 23:00", line: "Tonight from 23:00" },
  { value: "hold", label: "When I press Start", line: "Waits until you press Start" },
];
export const MAY = [
  { value: "read-only", label: "Can only read" },
  { value: "workspace-write", label: "Can change files" },
  { value: "full-access", label: "Full access" },
];

export const who = task => (task.yours ? "You" : [harnessLabel(task.harness), task.model ? prettyModel(task.model) : ""].filter(Boolean).join(", "));

/** What must be true for a task to count as finished. The PC keeps the check as code; this says what the person set. */
export function doneWhen(check) {
  if (check?.type === "file") return `${String(check.path || "").split(/[\\/]/).filter(Boolean).pop() || "The file"} contains “${check.contains}”`;
  return { commit: "The change is committed", contracts: "Its checks in the project pass" }[check?.type] || (check?.contains ? `The result says “${check.contains}”` : "The result is what the task asked for");
}

/** What a finished task left behind, for one that said nothing itself. */
function made(task) {
  const { kind, label } = evidenceView(task.evidence) || {};
  return kind === "file" ? `Made ${label}` : kind === "commit" ? `Saved its work in ${folderName(task.folder)}` : label || "Finished";
}

/** Why a waiting task hasn't started, or when it will. */
function nextLine(task, board) {
  if (task.missing?.length) return `Needs ${task.missing.join(", ")}, which isn't on this list`;
  if (task.open?.length) {
    const yours = task.open.filter(id => { const other = board.byId.get(id); return other?.status === "needs_review" && canMarkDone(other); });
    if (yours.length === task.open.length) return `Waits until you mark “${board.byId.get(yours[0]).title || yours[0]}”${yours.length > 1 ? ` and ${yours.length - 1} more` : ""} done`;
    const names = task.open.map(id => `“${board.byId.get(id)?.title || id}”`);
    return `Starts after ${names.length > 2 ? `${names[0]} and ${names.length - 1} others` : names.join(" and ")}`;
  }
  if (!task.armed) return STARTS[2].line;
  // A task started again keeps the words it was stopped with until the PC has looked at it.
  return (/^stopped by/i.test(task.reason || "") ? "" : plainReason(task.reason)) || (tonight(task) ? STARTS[1].line : STARTS[0].line);
}

/** What can't begin until this one is done, for a task that is the person's own. */
function waitedFor(task, board) {
  const names = (task.dependents || []).map(id => board.byId.get(id)?.title || id);
  return names.length ? `“${names[0]}”${names.length > 1 ? ` and ${names.length - 1} more` : ""} can't start before this` : "Only you can do this one";
}

/** One row of the list. state: needs | came | now | next | earlier. */
function shapeRow(task, board, recap, read, waiting) {
  const told = recap.get(task.id) || {};
  const asks = task.status === "running" ? waiting.find(chat => (task.runId && chat.runId === task.runId) || (told.sessionId && chat.sessionId === told.sessionId)) : null;
  const sessionId = asks?.sessionId || told.sessionId || task.evidence?.sessionId || "";
  const shared = { id: task.id, title: task.title || task.id, where: task.missionId ? `${folderName(task.folder)}, from a team` : folderName(task.folder), task, sessionId, files: told.files || [], at: task.updatedAt || "", yours: task.yours };
  const key = `${task.id}@${task.updatedAt || ""}`;
  if (asks) return { ...shared, state: "needs", word: "Asks you something", line: "It waits for your answer in its chat" };
  if (task.status === "running") return { ...shared, state: "now", word: "Working", line: `${who(task)} is on it` };
  if (task.status === "done") return { ...shared, state: read.has(key) ? "earlier" : "came", word: "Finished", line: oneLine(told.lastMessage) || made(task) };
  if (task.status === "needs_review") {
    const checked = completionOptions(task).length > 0;
    if (checked) return { ...shared, state: "needs", word: "Check didn't pass", line: plainReason(task.reason) || `Not yet true: ${doneWhen(task.completionEvidence)}` };
    return { ...shared, state: read.has(key) ? "earlier" : "came", word: "Finished", line: oneLine(told.lastMessage) || "Open it to read what it made" };
  }
  if (onHold(task)) return { ...shared, state: "next", word: "On hold", line: plainReason(task.reason), waits: true, onHold: true };
  if (stoppedByYou(task)) return { ...shared, state: "earlier", word: "Stopped by you", line: "" };
  if (task.status === "blocked") return { ...shared, state: "needs", word: "Stuck", line: plainReason(task.reason) || "It stopped before it was finished" };
  if (task.yours) return task.open?.length ? { ...shared, state: "next", word: "Yours", line: nextLine(task, board) } : { ...shared, state: "needs", word: "Yours to do", line: oneLine(task.prompt) !== oneLine(shared.title) ? oneLine(task.prompt) : waitedFor(task, board) };
  return { ...shared, state: "next", word: "", line: nextLine(task, board), waits: !task.armed };
}

/** `waiting`: chats that stopped to ask the person something, as { sessionId, runId }. */
export function awayList(board, { recap = null, read = [], waiting = [] } = {}) {
  const told = new Map([...(recap?.tasks || []), ...(recap?.missions || []).flatMap(mission => mission.tasks || [])].map(row => [row.id, row]));
  const seen = new Set(read);
  const rows = board.tasks.map(task => shapeRow(task, board, told, seen, waiting));
  const of = state => rows.filter(row => row.state === state);
  // What is on hold keeps its place on the list, after everything that will start.
  const next = [...of("next").filter(row => !row.onHold), ...of("next").filter(row => row.onHold)];
  const newest = list => list.sort((a, b) => String(b.at).localeCompare(String(a.at)));
  return { rows, needs: newest(of("needs")), came: newest(of("came")), now: of("now"), next, earlier: newest(of("earlier")), held: rows.filter(row => row.waits && !row.yours && !row.onHold) };
}
export const readKey = row => `${row.id}@${row.at}`;
