/** Review readiness and task completion cannot stand in for mission acceptance. */
import { endedLabel, needsYou } from './nxSummaryMeaning.js';
import { shouldNotify } from './nxNotificationPolicy.js';
export function attentionState(event) {
  if (event?.kind === "run" && event.state === "done" && needsYou(event.body || event.detail || event.message)) return "needs_you";
  return event?.kind === "mission" && (event.phase === "evidence_ready_for_review" || /^all task evidence is ready for (your )?review[.;]/i.test(event.body || "")) ? "needs_you" : event.state;
}
export const isPendingChoice = event => attentionState(event) === "needs_you" && event.actionable !== false && !event.resolvedAt;
export function attentionLabel(event) {
  if (event.resolvedAt) return "Resolved";
  if (event.kind === "run" && attentionState(event) === "done") return shouldNotify(event) ? ({ review: "Ready for review", merged: "Merged", live: "Live" }[event.outcome] || "Result ready") : endedLabel(event.body || event.detail || event.message);
  if (event.kind === "mission" && attentionState(event) === "needs_you" && (event.phase === "evidence_ready_for_review" || /evidence is ready for/i.test(event.body || ""))) return "Ready for review";
  if (event.kind === "mission" && event.phase === "task-completion") return "Task done";
  if (event.kind === "mission" && event.phase === "accepted") return "Accepted";
  return { done: "Done", failed: "Failed", needs_you: "Needs you" }[attentionState(event)] || "Unknown";
}
/** Providers may reuse short request IDs; scope them to the chat and run.
 * Native q- UUIDs survive a resumed run, so retain their canonical identity. */
export function attentionIdentity(event) {
  return JSON.stringify([event.kind || "", attentionChat(event) || event.sessionId || event.runId || "",
    event.requestId && !String(event.requestId).startsWith("q-") ? event.runId || "" : "",
    event.requestId ? "request" : event.ref ? "ref" : "event", event.requestId || event.ref || String(event.id)]);
}
export function attentionInbox(events) {
  const latest = new Map();
  for (const event of [...events].sort((a, b) => Date.parse(b.at) - Date.parse(a.at) || Number(b.id) - Number(a.id))) {
    const key = attentionIdentity(event);
    const known = latest.get(key);
    // An explicit answer wins over a late duplicate raise of that same request.
    if (!known || event.requestId && event.resolvedAt && !known.resolvedAt) latest.set(key, event);
  }
  const current = [], earlier = [];
  for (const event of latest.values()) (isPendingChoice(event) ? current : earlier).push(event);
  return { current, earlier };
}

const saysNeeds = /^needs you:\s*/i;
/** What each chat asked as it ended its turn, in plain words and not as a request: chat id to { text, at }. Only a chat's
 *  newest notice counts, so the answer to it, once the chat ends that turn, takes the question away. */
const questionsKept = new WeakMap();
export function closingQuestions(events) {
  if (questionsKept.has(events)) return questionsKept.get(events);
  const newest = new Map(), questions = new Map();
  for (const event of events) {
    const chat = event.kind === "run" ? attentionChat(event) : "", at = Date.parse(event.at) || 0;
    if (chat && at > (newest.get(chat)?.at || 0)) newest.set(chat, { event, at });
  }
  for (const [chat, { event, at }] of newest) {
    const text = String(event.body || "").replace(saysNeeds, "").trim();
    if (text && !event.resolvedAt && attentionState(event) === "needs_you" && !isPendingChoice(event)) questions.set(chat, { text, at });
  }
  questionsKept.set(events, questions);
  return questions;
}

/** A notice about a chat that ended on a question: the chat's own name, then the question. The service's title and text
 *  both say that it needs you, next to a count that says nobody does. */
export function plainNotice(event, title = "") {
  if (attentionState(event) !== "needs_you" || isPendingChoice(event)) return event;
  return { ...event, title: title || String(event.title || "").replace(/: needs your (?:answer|decision)$/i, ""), body: String(event.body || "").replace(saysNeeds, "") };
}

/** What a waiting question's notice says: which chat asks, then what for. The service's own title is the same for every chat. */
export function choiceTitle(event, title = "") {
  const said = String(event.title || "");
  if (!title || said.startsWith(title)) return said || "A question needs you";
  return /^Agent needs /.test(said) ? title + said.slice(5) : `${title}: ${said}`;
}

// Every list asks this for every event on each draw; an address never changes its chat, so each is parsed once.
const chats = new Map();
export function attentionChat(event) {
  const href = event.href || '';
  let chat = chats.get(href);
  if (chat === undefined) {
    try { const url = new URL(href, 'http://neyvia.local'); chat = url.searchParams.get('chat') || url.searchParams.get('chatSessionId') || ''; } catch { chat = ''; }
    if (chats.size >= 5000) chats.clear();
    chats.set(href, chat);
  }
  return chat;
}
