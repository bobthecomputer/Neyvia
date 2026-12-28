// The recap beside a chat and the context every question carries (Paul, 3 Dec: "read in seconds"; "every time it asks a
// question, recap everything connected to it so I can take an informed decision"). Pure, so contracts can run it under
// node. The Python twin is src/grant_agent/question_context.py; keep LABELS and the rules in step.

/** The recap's four rows, always in this order. `tone` picks the semantic colour; `label` is what Paul reads. */
export const RECAP_KINDS = Object.freeze([
  { kind: "changed", label: "Changed", tone: "changed" },
  { kind: "proof", label: "Proof", tone: "proof" },
  { kind: "open", label: "Still open", tone: "unfinished" },
  { kind: "waiting", label: "Waiting on you", tone: "waiting" },
]);

const clean = (value, limit = 600) => typeof value === "string" || typeof value === "number"
  ? String(value).replace(/\s+/g, " ").trim().slice(0, limit) : "";
const list = value => (Array.isArray(value) ? value : typeof value === "string" ? [value] : []).map(item => clean(item, 300)).filter(Boolean);

/**
 * Rows grouped by kind, in the fixed order, without empty groups. Each group keeps its items (text, detail, sources);
 * a group's line is its first item, and `more` says how many follow one tap away.
 */
export function recapGroups(rows) {
  const items = (Array.isArray(rows) ? rows : []).filter(row => row && RECAP_KINDS.some(kind => kind.kind === row.kind) && clean(row.text));
  return RECAP_KINDS.map(kind => {
    const group = items.filter(row => row.kind === kind.kind).map(row => ({
      text: clean(row.text, 220), detail: clean(row.detail, 1200), sources: Array.isArray(row.sources) ? row.sources.filter(id => typeof id === "string") : [],
    }));
    return group.length ? { ...kind, line: group[0].text, items: group, more: group.length - 1 } : null;
  }).filter(Boolean);
}

export const CONTEXT_LABELS = Object.freeze({
  why: "why it came up", options: "at least two options, each with what it changes", recommended: "the recommended option and why",
  affects: "what the answer affects", unknown: "what is unknown or untested ([] when nothing is)",
});

/** The same parts in two or three words, for the note on a card that asks without them. */
export const CONTEXT_SHORT = Object.freeze({
  [CONTEXT_LABELS.why]: "why", [CONTEXT_LABELS.options]: "options with effects", [CONTEXT_LABELS.recommended]: "a recommendation",
  [CONTEXT_LABELS.affects]: "what it affects", [CONTEXT_LABELS.unknown]: "what is untested",
});

/** The context in its one shape, or null. Accepts the node itself or {context:{...}}; tolerant of near-miss keys. */
export function normalizeContext(raw) {
  if (!raw || typeof raw !== "object") return null;
  const value = raw.context && typeof raw.context === "object" ? raw.context : raw;
  const options = (Array.isArray(value.options) ? value.options : []).map(item => item && typeof item === "object"
    ? { label: clean(item.label ?? item.choice ?? item.value, 120), effect: clean(item.effect ?? item.consequence ?? item.description, 300) }
    : { label: clean(item, 120), effect: "" }).filter(item => item.label).slice(0, 6);
  const rec = typeof value.recommended === "string" ? { choice: value.recommended } : value.recommended && typeof value.recommended === "object" ? value.recommended : {};
  const context = {
    why: clean(value.why), options, recommended: { choice: clean(rec.choice ?? rec.label, 120), why: clean(rec.why, 300) },
    affects: list(value.affects), unknown: Object.hasOwn(value, "unknown") ? list(value.unknown) : null,
  };
  return context.why || options.length || context.recommended.choice || context.affects.length || context.unknown?.length ? context : null;
}

/** The parts a question's context lacks, in plain words; [] when complete. Same rules as question_context.missing. */
export function missingContext(raw) {
  const value = normalizeContext(raw);
  if (!value) return Object.values(CONTEXT_LABELS);
  const gaps = [];
  if (!value.why) gaps.push(CONTEXT_LABELS.why);
  if (value.options.length < 2 || !value.options.every(item => item.effect)) gaps.push(CONTEXT_LABELS.options);
  const choice = value.recommended.choice.toLowerCase();
  if (!choice || !value.recommended.why || (value.options.length && !value.options.some(item => item.label.toLowerCase() === choice))) gaps.push(CONTEXT_LABELS.recommended);
  if (!value.affects.length) gaps.push(CONTEXT_LABELS.affects);
  if (value.unknown === null) gaps.push(CONTEXT_LABELS.unknown);
  return gaps;
}

/** One quiet line under the lead that already informs: "2 options · affects live Neyvia · 1 thing not checked". */
export function contextSummary(context) {
  if (!context) return "";
  const parts = [];
  if (context.options.length) parts.push(`${context.options.length} ${context.options.length === 1 ? "option" : "options"}`);
  if (context.affects.length) parts.push(`affects ${context.affects[0]}${context.affects.length > 1 ? ` +${context.affects.length - 1}` : ""}`);
  if (context.unknown?.length) parts.push(`${context.unknown.length} ${context.unknown.length === 1 ? "thing" : "things"} not checked`);
  else if (context.unknown) parts.push("nothing left unchecked");
  return parts.join(" · ");
}

const RECOMMENDED = /\s*\((recommended|suggested|default)\)\s*$/i;

/** The option label without "(Recommended)", and whether it carried that mark. */
export function recommendedMark(label) {
  const text = clean(label, 200);
  return { label: text.replace(RECOMMENDED, ""), recommended: RECOMMENDED.test(text) };
}

/** First two sentences of a long report, so "why it came up" stays a glance; the full text stays one tap away. */
export function firstSentences(text, count = 2, limit = 320) {
  // Markdown marks go (code fences, *, `, headings, quotes); underscores stay, they are part of file names.
  const value = clean(String(text || "").replace(/```[\s\S]*?```/g, " ").replace(/[*`]/g, "").replace(/(^|\n)\s*(#+|>)\s*/g, "$1"), 4000);
  // A sentence ends at . ! ? followed by a space or the end, so "agent_cleanup.py" or "v0.2" stays inside one.
  const sentences = value.match(/.+?[.!?]+(?=\s|$)/g) || (value ? [value] : []);
  const out = sentences.slice(0, count).join("").trim();
  return out.length > limit ? `${out.slice(0, limit - 1).replace(/\s+\S*$/, "")}…` : out;
}

/**
 * Context for a live question or approval from an outside app (Claude Code's AskUserQuestion, Codex approvals,
 * OpenCode permissions), which carry no context field: why = what the agent said just before it asked; options = the
 * offered answers with their descriptions as effects; recommended = the option marked "(Recommended)"; affects = the
 * chat and its folder. An explicit `request.context` (a harness that sends one) wins. Never invents a recommendation:
 * approvals stay "your call".
 */
export function pendingContext(request, { items = [], title = "", cwd = "" } = {}) {
  if (!request) return null;
  const given = normalizeContext(request.context);
  // A stop Neyvia raised itself (the browser's Send / Pay card) explains itself in its detail line; the agent's last
  // words are often its own working notes (11 Dec: "The reviewer is right that I wrote it loosely..." as the why).
  const said = request.askedBy === "neyvia" ? null
    : [...(Array.isArray(items) ? items : [])].reverse().find(item => item?.kind === "assistant" && clean(item.data?.text));
  const question = (request.questions || [])[0];
  const approval = request.kind === "approval" || (!request.kind && !(request.questions || []).length);
  const options = question?.options?.length
    ? question.options.map(option => {
      const mark = recommendedMark(option?.label ?? option?.value ?? option);
      return { label: mark.label, effect: clean(option?.description, 300), recommended: mark.recommended };
    })
    : approval && request.category === "folder_trust" ? [
      { label: "Approve", effect: "The agent may read, change and run files in this folder, and the chat starts." },
      { label: "Deny", effect: "The chat does not start." },
    ] : approval ? [
      { label: "Approve", effect: request.command ? "The agent runs the command shown above." : clean(request.title, 200) && !/\?$/.test(clean(request.title, 200)) ? `The agent goes ahead: ${clean(request.title, 200)}` : "The agent goes ahead with this action." },
      { label: "Deny", effect: "The agent is told no and continues without it, or stops to ask you." },
    ] : [];
  const pick = options.find(option => option.recommended);
  const affects = [title && `the chat "${clean(title, 80)}"`, (request.cwd || cwd) && `files in ${clean(request.cwd || cwd, 160)}`].filter(Boolean);
  const derived = {
    why: firstSentences(said?.data?.text), whyFull: clean(said?.data?.text, 4000), options: options.map(({ label, effect }) => ({ label, effect })),
    recommended: pick ? { choice: pick.label, why: "The agent marked it as its recommendation." } : { choice: "", why: "" },
    affects, unknown: null, derived: true,
  };
  if (!given) return derived;
  return { ...derived, ...given, whyFull: derived.whyFull, options: given.options.length ? given.options : derived.options,
    recommended: given.recommended.choice ? given.recommended : derived.recommended, affects: given.affects.length ? given.affects : derived.affects, derived: false };
}
