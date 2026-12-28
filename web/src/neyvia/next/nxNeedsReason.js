// What a chat needs from Paul, in a few words for its row: "Approve screen control", "Approve: npm run clean",
// "Answer: Which slot should I use?", "Review PR #209". Only a real request gives a reason; a chat waiting
// without a readable request gives "" and the row keeps what it said before, rather than a guess.

import { commandText, shortPaths } from "./nxCommandText.js";

const clip = (text, size) => {
  const flat = String(text || "").replace(/\s+/g, " ").trim();
  return flat.length > size ? `${flat.slice(0, size - 1).trimEnd()}…` : flat;
};
const PULL_REQUEST = /\b(?:PR|pull request)\s*#?(\d+)\b/i;
const SCREEN = /\b(?:screen|computer use|desktop control)\b/i;
const GENERIC = new Set(["", "needs you", "waiting for you"]);

/** A pending request (live run, chat read or the PC's attention record) in a few words, or "" when it says nothing. */
export function requestReason(request) {
  if (!request || typeof request !== "object") return "";
  const questions = request.questions || request.data?.questions || [];
  const title = String(request.title || "").trim();
  const named = GENERIC.has(title.toLowerCase()) ? "" : title;
  const pr = `${named} ${request.text || ""}`.match(PULL_REQUEST);
  if (pr && request.kind !== "approval") return `Review PR #${pr[1]}`;
  if (request.kind === "question" || questions.length) {
    const asked = questions[0]?.question || questions[0]?.header || request.text || named;
    return asked ? `Answer: ${clip(asked, 40)}` : "";
  }
  if (request.category === "native" || SCREEN.test(named)) return "Approve screen control";
  if (request.command) return `Approve: ${clip(shortPaths(commandText(request.command)), 34)}`;
  return named ? `Approve: ${clip(named.replace(/\?\s*$/, ""), 34)}` : "";
}

/** The row's reason for a chat waiting on Paul (`waiting` true), from the newest request it can read. */
export function needsReason(session = {}, { waiting = false, thread = null, run = null } = {}) {
  if (!waiting) return "";
  return requestReason(run?.pendingRequest) || requestReason(thread?.pendingRequest) || requestReason(session.attention);
}
