// Plan 41 R4: the needs line a model writes at the start of its turn (neyvia.needs, src/grant_agent/needs_ladder.py),
// read back from the tool call so the chat can show it as chips. No new backend field: the call's own input is the
// needs line, and its output lists what the ladder matched for each need ("need: X" then "  - id: line").

const NEEDS_TOOL = /(^|[._])needs$/;

/** A needs-step call from any harness: neyvia_needs (native), neyvia.needs (Codex), mcp__neyvia__needs (Claude Code). */
export function isNeedsCall(item) {
  if (item?.kind !== "tool") return false;
  const name = String(item.data?.name || item.data?.tool || "").replace(/^mcp__[a-z_]+__/, "");
  return NEEDS_TOOL.test(name) && !/ladder/.test(name);
}

function inputNeeds(input) {
  let text = input;
  if (typeof input === "string") {
    try { text = JSON.parse(input); } catch { text = input; }
  }
  const line = typeof text === "object" && text ? String(text.needs || "") : String(text || "");
  return line.replace(/^\s*needs\s*:\s*/i, "").split(/[;\n]/).map(part => part.trim()).filter(part => part.length > 1).slice(0, 6);
}

function ladderText(output) {
  const text = String(output || "");
  if (!text.trim().startsWith("{")) return text;
  try {  // Codex and Claude Code return the structured answer; its text field is the same ladder text
    const value = JSON.parse(text);
    return String(value?.text || value?.result?.text || value?.structuredContent?.text || "");
  } catch { return text; }
}

function ladderLines(output) {
  const rows = new Map();
  let current = null;
  for (const raw of ladderText(output).split(/\r?\n/)) {
    const need = raw.match(/^need:\s*(.+)$/);
    if (need) { current = need[1].trim(); rows.set(current, []); continue; }
    if (/^\S/.test(raw)) { current = null; continue; }  // "offers:" and the closing hints belong to no need
    const match = raw.match(/^\s+-\s+([a-z]+:[^:\s]+):\s*(.+)$/);
    if (match && current) rows.get(current).push({ id: match[1], line: match[2] });
  }
  return rows;
}

// A short word for each chip, from what the ladder matched first; the need's own words when nothing matched.
const WORDS = [
  [/^(ui:question-card|tool:ask_user)$/, "question"], [/^ui:browser-pane$/, "browser"], [/^tool:browser\.open$/, "browser"],
  [/^tool:pane\.show$/, "show"], [/^ui:preview$/, "preview"], [/^tool:web\.(search|read)$/, "search"],
  [/^tool:research\./, "research"], [/^(memory:|tool:memory\.)/, "memory"], [/^tool:(image\.generate|ui\.inspiration\.search)$/, "image"],
  [/^tool:notify$/, "notify"], [/^ui:neyvia-ui-block$/, "control"], [/^ui:what-(?:paul|the-person)-sees$/, "show"],
];

function shortWord(need, matches) {
  const first = matches[0]?.id || "";
  for (const [pattern, word] of WORDS) if (pattern.test(first)) return word;
  if (first.startsWith("skill:")) return first.slice(6);
  if (first.startsWith("tool:")) return first.slice(5).split(".").at(-1);
  return need;  // nothing matched: the need itself, cut with an ellipsis by the chip (full text in its title)
}

/** The needs of one call: [{ need, word, matches: [{id, line}] }]. */
export function needsOf(item) {
  const data = item?.data || {};
  const lines = ladderLines(data.output);
  return inputNeeds(data.input ?? data.args ?? "").map(need => {
    const matches = lines.get(need) || [];
    return { need, word: shortWord(need, matches), matches };
  });
}

/** What Paul's correction says to the model: the old need, what he meant, phrased so the correction ledger reads it. */
export function correctionText(need, meant) {
  return `Correction to your needs: not "${need}". I meant: ${meant.trim()}`;
}
