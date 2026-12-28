// Which transcript tool items are neyvia.suggest calls, and what they say (NxSuggestion.jsx renders them).
// Pure: no React, no store. The saved suggestion (src/grant_agent/neyvia_suggest.py) stays the truth; this only
// reads the call itself, so a card can find its record and show something before the record arrives.
// Contract: suggest.card.harness-shapes (src/grant_agent/proofs_suggest.py runs it under node).

export const SUGGESTION_ID = /\bsug-[0-9a-f]{12}\b/;

function parseObject(text) {
  if (text && typeof text === "object") return text;
  if (typeof text !== "string" || !/^\s*\{/.test(text)) return null;
  try { const value = JSON.parse(text); return value && typeof value === "object" ? value : null; } catch { return null; }
}

// A shortened transcript cuts the JSON; the leading fields are still readable one by one.
export function jsonField(text, key) {
  const match = typeof text === "string" ? text.match(new RegExp(`"${key}"\\s*:\\s*"((?:[^"\\\\]|\\\\.)*)("|$)`)) : null;
  if (!match) return "";
  try { return JSON.parse(`"${match[1].replace(/\\$/, "")}"`); } catch { return match[1]; }
}

function loose(text) {
  const value = typeof text === "string" ? text : "";
  return { title: jsonField(value, "title"), why: jsonField(value, "why"), brief: jsonField(value, "brief") };
}

function argsOf(data) {
  const raw = data.args ?? data.input;
  const parsed = parseObject(raw);
  // Neyvia Native wraps every tool: neyvia_native_call(tool_id, arguments_json) or neyvia.native.call(toolId, arguments).
  if (parsed && (parsed.tool_id || parsed.toolId)) {
    const inner = parsed.arguments_json ?? parsed.arguments;
    return parseObject(inner) || loose(String(inner || ""));
  }
  if (parsed) return parsed;
  // A cut-off Native wrapper still names the tool; its arguments_json is an escaped string inside it.
  const nested = typeof raw === "string" ? jsonField(raw, "arguments_json") : "";
  return nested ? (parseObject(nested) || loose(nested)) : loose(raw);
}

/** The neyvia.suggest call a transcript tool item is, or null. Every harness names it its own way. */
export function suggestionCall(item) {
  if (item?.kind !== "tool") return null;
  const data = item.data || {};
  if (data.status === "error") return null;
  const name = String(data.name || "");
  const raw = String(typeof (data.args ?? data.input) === "string" ? (data.args ?? data.input) : JSON.stringify(data.args ?? data.input ?? ""));
  const native = /(^|[._])native[._]call$/.test(name) && /"(tool_id|toolId)"\s*:\s*"neyvia\.suggest"/.test(raw);
  const direct = /(^|neyvia[._/]|__)suggest$/.test(name) || (data.server === "neyvia" && data.tool === "suggest");
  if (!native && !direct) return null;
  const args = argsOf(data) || {};
  const id = (String(data.output || "").match(SUGGESTION_ID) || String(data.result || "").match(SUGGESTION_ID) || [])[0] || "";
  if (!id && !args.title) return null;
  return { id, title: String(args.title || ""), why: String(args.why || ""), brief: String(args.brief || ""), running: data.status === "running" };
}

/** The suggest calls in one rendered thread block (a run of tool calls, or one item). */
export function suggestionCalls(block) {
  const items = block?.type === "tools" ? block.items : block?.item ? [block.item] : [];
  return items.map(item => ({ item, call: suggestionCall(item) })).filter(entry => entry.call);
}

const HOLD_REASON = {
  held: "it may not fit what you asked for.",
  unsure: "it wasn't sure this fits what you asked for.",
  unavailable: "it wasn't running, so it couldn't check this against what you asked for.",
};

/** LAYA's word on a suggestion Night Shift could take on its own (neyvia_suggest.laya_verdict): approved, or held and why.
 *  Contract: suggest.card.laya-verdict. */
export function layaText(row) {
  if (row?.status === "taken" && row.takenBy === "auto" && row.laya?.decision === "take") {
    return { tone: "approved", label: "LAYA approved for tonight", note: "" };
  }
  const hold = row?.status === "open" ? row.layaHold : null;
  if (!hold) return null;
  // A saved hold without a readable reason (older record, odd field) is still shown, and says so, rather than guessing one.
  const reason = typeof hold === "object" && HOLD_REASON[hold.why];
  if (!reason) return { tone: "held", label: "Held by LAYA", note: "LAYA held this for you, but the saved reason can't be read." };
  return { tone: "held", label: "Held by LAYA", note: `LAYA held this for you: ${reason}` };
}

/** The chip and note of a suggestion Night Shift took, from its saved task (or the live task event). */
export function nightText(row, live) {
  const status = live?.status || row?.task?.status;
  const reason = live?.reason ?? row?.task?.reason;
  const word = { waiting: reason ? "waiting" : "queued", running: "running", done: "done", blocked: "blocked", needs_review: "needs review" }[status] || "taken";
  const label = (live?.mode || row?.task?.mode || row?.nightShift?.mode) === "autonomous" ? "On its own" : "Night Shift";
  return { label: `${label} · ${word}`, reason: ["waiting", "blocked", "needs_review"].includes(status) ? reason || "" : "" };
}
