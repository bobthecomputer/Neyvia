// Which transcript tool items are neyvia.design.pictures / .directions / .check calls (NxDesignTaste.jsx draws them).
// Pure: no React, no store. The saved search or deal (src/grant_agent/neyvia_design_taste.py) is the truth; the card
// finds it by the pics-/dir-/chk- id the call's output names first, and before that shows the call's own query, brief or page.
// Contract: design-taste.card.harness-shapes (src/grant_agent/proofs_design_taste.py runs it under node).

const PREFIX = { pictures: "pics", directions: "dir", check: "chk" };
const IDS = { pictures: /\bpics-[0-9a-f]{12}\b/, directions: /\bdir-[0-9a-f]{12}\b/, check: /\bchk-[0-9a-f]{12}\b/ };

function parseObject(text) {
  if (text && typeof text === "object") return text;
  if (typeof text !== "string" || !/^\s*\{/.test(text)) return null;
  try { const value = JSON.parse(text); return value && typeof value === "object" ? value : null; } catch { return null; }
}

// A shortened transcript cuts the JSON; a leading string field is still readable on its own.
function field(text, key) {
  const match = typeof text === "string" ? text.match(new RegExp(`"${key}"\\s*:\\s*"((?:[^"\\\\]|\\\\.)*)("|$)`)) : null;
  if (!match) return "";
  try { return JSON.parse(`"${match[1].replace(/\\$/, "")}"`); } catch { return match[1]; }
}

function rawOf(data) {
  const raw = data.args ?? data.input;
  return typeof raw === "string" ? raw : JSON.stringify(raw ?? "");
}

/** The design tool an item calls ("pictures" | "directions" | "check"), through any harness's wrapper, or null. */
function toolOf(data) {
  const name = String(data.name || "");
  const raw = rawOf(data);
  for (const tool of ["pictures", "directions", "check"]) {
    const direct = new RegExp(`(^|neyvia[._/]|__)design[._]${tool}$`).test(name)
      || (data.server === "neyvia" && new RegExp(`^design[._]${tool}$`).test(String(data.tool || "")));
    // Neyvia Native wraps every tool (neyvia_native_call / neyvia.native.call); the Claude Code mod has tools_call.
    const wrapped = (/(^|[._])native[._]call$/.test(name) || /(^|__|[._])tools[._]call$/.test(name))
      && new RegExp(`"(tool_id|toolId|toolName|tool)"\\s*:\\s*"neyvia\\.design\\.${tool}"`).test(raw);
    if (direct || wrapped) return tool;
  }
  return null;
}

function argsOf(data) {
  const parsed = parseObject(data.args ?? data.input);
  if (parsed && (parsed.tool_id || parsed.toolId || parsed.toolName || /^neyvia\.design\./.test(String(parsed.tool || "")))) {
    const inner = parsed.arguments_json ?? parsed.arguments;
    return parseObject(inner) || { query: field(String(inner || ""), "query"), brief: field(String(inner || ""), "brief"), url: field(String(inner || ""), "url") };
  }
  if (parsed) return parsed;
  const raw = rawOf(data);
  const nested = field(raw, "arguments_json");
  const source = nested || raw;
  return parseObject(nested) || { query: field(source, "query"), brief: field(source, "brief"), url: field(source, "url") };
}

/** The design.pictures / design.directions / design.check call a transcript tool item is, or null. */
export function designCall(item) {
  if (item?.kind !== "tool") return null;
  const data = item.data || {};
  if (data.status === "error") return null;
  const tool = toolOf(data);
  if (!tool) return null;
  const args = argsOf(data) || {};
  const out = `${typeof data.output === "string" ? data.output : JSON.stringify(data.output ?? "")} ${typeof data.result === "string" ? data.result : JSON.stringify(data.result ?? "")}`;
  const id = (out.match(IDS[tool]) || [])[0] || "";
  const running = data.status === "running";
  if (!id && !running) return null; // a finished call that saved nothing has nothing to show
  return { tool, id, prefix: PREFIX[tool], running, query: String(args.query || ""), brief: String(args.brief || ""), url: String(args.url || ""), video: Boolean(args.video) };
}

/** The design calls in one rendered thread block (a run of tool calls, or one item). */
export function designCalls(block) {
  const items = block?.type === "tools" ? block.items : block?.item ? [block.item] : [];
  return items.map(item => ({ item, call: designCall(item) })).filter(entry => entry.call);
}

/** "1:05" from seconds. */
export function clock(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/** The short line under a picture: creator and date, without "unknown". */
export function byline(row) {
  const creator = /^(unknown|anonymous)\b/i.test(row?.creator || "") ? "" : String(row?.creator || "");
  return [creator, row?.date ? String(row.date).slice(0, 30) : ""].filter(Boolean).join(", ");
}
