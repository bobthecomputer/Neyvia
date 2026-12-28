// Catch-up uses recorded times and provenance. Missing observations stay missing.
import { milestoneText, plainWords } from './nxSummarySignals.js';
// Recorded senders only: a message with no recorded sender is a "Sent message", never assumed to be the person's.
export const messageAuthor = item => {
  const data = item?.data || {};
  if (data.notDelivered) return data.deliveryUnconfirmed ? "Delivery not confirmed" : "Not delivered";
  if (data.author === "neyvia") return "Neyvia";
  if (data.author === "overseer") return "Overseer";
  if (data.author === "agent") return data.sender?.name || data.agentName || "Agent";
  if (data.brief) return "Agent";
  if (data.author && data.author !== "person") return "Agent";
  if (item?.kind !== "user") return "Agent";
  return data.author === "person" || item.optimistic ? "You" : "Sent message";
};
export function unreadBoundary(items, seen) {
  if (!seen?.at) return null;
  return items.find(item => !item.optimistic && Date.parse(item.at) > Date.parse(seen.at))?.id || null;
}
export function outputGroups(assets = []) {
  const sorted = [...assets].sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
  return { made: sorted.filter(row => row.made === true), read: sorted.filter(row => row.made !== true) };
}
export function historyChapters(entries, assets = []) {
  const images = new Set(assets.filter(row => row.kind === "image").map(row => row.itemId));
  return entries.filter(({ item }) => ["user", "assistant", "frame", "question", "approval"].includes(item.kind) || images.has(item.id) || milestoneText(item) || (Array.isArray(item.data?.attachments) && item.data.attachments.some(row => row?.kind === "image")))
    .map(row => ({ ...row, label: row.item.kind === "frame" || images.has(row.item.id) ? "Image" : row.item.kind === "user" ? messageAuthor(row.item) : row.item.kind === "assistant" ? (plainWords(row.item.data?.text).replace(/[*#]/g, "").split(/\n/).map(line => line.trim()).find(Boolean) || "Agent update").slice(0, 90) : milestoneText(row.item).slice(0, 90) || "Needs you" }));
}
// The one line a failed tool call said, from its output (a JSON failure, or the first line of plain text).
export function failureText(data = {}) {
  const raw = data.error ?? data.output ?? data.result ?? "";
  let text = typeof raw === "string" ? raw : JSON.stringify(raw);
  try {
    const value = JSON.parse(text);
    text = value?.failure?.message || value?.error?.message || value?.error || value?.message || value?.reason || text;
  } catch { /* plain text */ }
  text = String(text).replace(/<\/?[a-z_]+>/gi, "").replace(/\s+/g, " ").trim();
  return text.length > 140 ? `${text.slice(0, 139)}…` : text;
}
const shortTool = name => String(name || "a tool").replace(/^mcp__[^_]+__/, "").split(/[./]/).filter(Boolean).slice(-2).join(".");
// Two failures are "the same" when only ids, hashes or numbers differ ("Held by Neyvia (w-ddb07fc9fd)").
const sameness = text => text.toLowerCase().replace(/\b[a-z]*-?[0-9a-f]*\d[0-9a-f-]*\b/g, "#");
// A shell command that exits non-zero is routine (grep finding nothing); only one that says why counts.
const SHELL = /^(shell|bash|powershell|exec_command|run_command|terminal)$/i;

/**
 * A steer worth one click while the chat works: only when this turn is visibly stuck, never a generic nudge.
 * The old keyword chips ("Check it first", "Finish this step") showed on most turns whatever happened.
 * Stuck = the same tool failed the same way twice with no success of that tool since, or the last three
 * tool calls all failed. The chip quotes the real error so the agent knows exactly what Paul means.
 */
export function steerSuggestions(items = []) {
  const start = items.findLastIndex(row => row.kind === "user");
  const tools = items.slice(start + 1).filter(row => row.kind === "tool" && row.data?.status !== "running");
  if (tools.length < 2) return [];
  const failed = row => row.data?.status === "error" && (!SHELL.test(String(row.data?.name || "")) || Boolean(failureText(row.data)));
  const groups = new Map();
  for (const row of tools) {
    const name = String(row.data?.name || "");
    if (!failed(row)) { for (const key of groups.keys()) if (key.startsWith(`${name}\u0000`)) groups.delete(key); continue; }
    const message = failureText(row.data);
    const key = `${name}\u0000${sameness(message)}`;
    groups.set(key, { name, message, count: (groups.get(key)?.count || 0) + 1 });
  }
  const repeated = [...groups.values()].filter(group => group.count >= 2 && group.message).sort((a, b) => b.count - a.count)[0];
  if (repeated) {
    const tool = shortTool(repeated.name);
    return [{ label: `Stuck on ${tool}?`, text: `${tool} has failed ${repeated.count} times with the same error: "${repeated.message}". Stop retrying it. Tell me what it needs from me, or take a different route.` }];
  }
  const last = tools.slice(-3);
  if (last.length === 3 && last.every(failed)) {
    const seen = last.map(row => `${shortTool(row.data?.name)}: "${failureText(row.data)}"`).join("; ");
    return [{ label: "Three errors in a row", text: `Your last three tool calls failed (${seen}). Stop and tell me what is blocking you, or take a different route.` }];
  }
  return [];
}
export function decidedForYou(items = []) {
  return items.filter(row => row.kind === "user" && row.data?.author === "overseer" && row.data?.text);
}
