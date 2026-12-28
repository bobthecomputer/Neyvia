import { continuationItems, visibleUserText } from "./nxChatPresentation.js";
import { checkPresentationAction } from "../neyviaPresentationContracts.js";
import { isNeedsCall } from "./nxNeedsModel.js";
import { MAC_Q6_MODEL, MAC_Q6_ROUTE } from "./nxModelLabel.js";
// Provider-independent presentation of the canonical connected-session items.
export const TRANSPARENCY_LEVELS = ["everything", "summaries", "minimal"];
// What a person picks between, in Settings and in a chat's own settings. Steps are always one folded line, so "summaries"
// (still accepted from agents and older settings) looks the same as "everything" and shows as that.
export const TRANSPARENCY_CHOICES = [
  { value: "everything", label: "Answers and steps", hint: "What an agent did between two answers is one line; press it to read the steps." },
  { value: "minimal", label: "Answers only", hint: "Answers, errors and questions. The steps are left out." },
];
export const transparencyChoice = level => level === "minimal" ? "minimal" : "everything";
// Keep recorded output intact; terminal escapes have no meaning in a <pre>.
export function stripAnsi(value) {
  return String(value ?? "")
    .replace(/(?:\x1b\]|\x9d)[\s\S]*?(?:\x07|\x1b\\|\x9c)/g, "")
    .replace(/(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]/g, "")
    .replace(/\x1b[ -/]*[@-Z\\-_]/g, "")
    // A progress line redraws itself with carriage returns and backspaces: only what was left on it is shown.
    .replace(/\r+\n/g, "\n").replace(/^.*\r(?!$)/gm, "").replace(/\r/g, "")
    .replace(/[^\n\x08]*\x08[^\n]*/g, line => { const kept = []; for (const letter of line) { if (letter === "\x08") kept.pop(); else kept.push(letter); } return kept.join(""); });
}
function normalizeTransparencyUnchecked(value) { return TRANSPARENCY_LEVELS.includes(value) ? value : "everything"; }

function detailTextUnchecked(value) {
  if (value == null) return "";
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

export function toolFailed(data = {}) {
  return data.status === "error" || (data.exitCode != null && Number(data.exitCode) !== 0);
}

export function toolSucceeded(data = {}) {
  return data.status === "ok" && data.resultAvailability !== "not_reported" && !toolFailed(data);
}

/** Provider availability belongs to a turn, not to every streamed message fragment. */
/** The closing line of the end-of-turn feelings step (tool_feelings.FELT_MARK): kept out of the chat, also while it streams. */
export const FELT_MARK = "Tools noted.";
const feltMark = item => {
  const text = item.kind === "assistant" ? String(item.data?.text || "").trim() : "";
  return Boolean(text) && text.length <= FELT_MARK.length && FELT_MARK.startsWith(text);
};

export function visibleTranscriptItems(items, level) {
  const turns = [[]];
  for (const item of continuationItems(items)) {
    if (feltMark(item)) continue;
    if (item.kind === "user") {
      const text = visibleUserText(item.data?.text);
      if (!text && !item.data?.attachments?.length) continue;
      turns.push([]);
      turns.at(-1).push(text === item.data?.text ? item : { ...item, data: { ...item.data, text } });
    } else turns.at(-1).push(item);
  }
  return turns.flatMap(turn => {
    const visible = turn.filter(item => itemVisible(item, level));
    const hasTools = visible.some(item => item.kind === "tool");
    // Q6 sometimes gives the answer just before reporting tool use and repeats
    // it verbatim afterwards. Fold only that copy in this turn’s presentation.
    const answer = visible.findLast(item => item.kind === "assistant" && !item.streaming &&
      item.data?.messageKind === "final_answer" && [MAC_Q6_MODEL, MAC_Q6_ROUTE].includes(item.data.model));
    const repeated = answer && !answer.data.attachments?.length && String(answer.data.text || "").trim();
    // Minimal may hide summaries, but available reasoning is still available.
    const hasReasoning = turn.some(item => item.kind === "reasoning" && String(item.data?.summary || "").trim());
    let shown = false;
    return visible.filter(item => {
      if (repeated && item.kind === "assistant" && !item.streaming && item.data?.messageKind === "mid_report" &&
          !item.data.attachments?.length && !item.data.options && !item.data.ui && String(item.data.text || "").trim() === repeated) return false;
      if (hasReasoning && item.kind === "reasoning" && !item.data?.summary && item.data?.hidden) return false;
      if (item.kind !== "reasoning" || item.data?.exposure !== "not_reported" || item.data?.summary) return true;
      if (hasTools || hasReasoning || shown) return false;
      shown = true;
      return true;
    });
  });
}

function itemVisibleUnchecked(item, level) {
  if (normalizeTransparency(level) !== "minimal") return true;
  if (isNeedsCall(item)) return true; // the turn's needs chips (plan 41 R4) stay at every detail level
  if (item.kind === "tool") return toolFailed(item.data);
  if (item.kind === "diff") return false;
  if (item.kind === "reasoning") return Boolean(item.data?.hidden || item.data?.notice);
  return true;
}

// In Show everything the saved set records collapsed items; in Summaries it
// records expanded items. Preferences use separate sets for each level.
function detailExpandedUnchecked(id, level, toggled, failed = false) {
  return normalizeTransparency(level) === "everything" || failed ? !toggled.has(id) : toggled.has(id);
}

/** A thought the provider kept to itself: there is nothing to read in it, so it is only named among the opened steps. */
export const keptToItself = item => item?.kind === "reasoning" && Boolean(item.data?.hidden || item.data?.notice)
  && !String(item.data.summary || item.data.text || item.data.content || item.data.reasoningSummary || "").trim();

function reasoningNoticeUnchecked(data = {}, provider = "The provider") {
  return data.notice || `${data.provider || provider} didn’t share its reasoning for this step`;
}

function toolDetailsUnchecked(data = {}) {
  const input = detailText(data.input);
  const command = detailText(data.command || (data.category === "command" ? input : ""));
  const args = detailText(data.args);
  const fields = [];
  if (command) fields.push({ label: "Command", text: command });
  if (args && args !== command) fields.push({ label: "Arguments", text: args });
  if (input && input !== command && input !== args) fields.push({ label: "Input", text: input });
  const output = detailText(data.output);
  if (output || data.output === "") fields.push({ label: "Output", text: output || "(empty output)" });
  const result = detailText(data.result);
  if (result && result !== output) fields.push({ label: "Result", text: result });
  return fields;
}

function toolMetadataUnchecked(data = {}) {
  const parts = [];
  // A fact the provider did not give is left out, not announced: "Exit not reported" on a finished row was noise (wave 42).
  if (data.exitCode != null) parts.push(`Exit ${data.exitCode}`);
  if (Number.isFinite(data.durationMs)) parts.push(`${["transcript-timestamps", "transport-observed"].includes(data.durationSource) ? "Observed " : ""}${(data.durationMs / 1000).toFixed(data.durationMs < 1000 ? 3 : 2)} s`);
  if (data.status === "running") parts.push("Running");
  return parts.join(" · ");
}

function diffTextUnchecked(data = {}) {
  if (data.patch != null) return detailText(data.patch);
  return (data.files || []).map(file => detailText(file.patch ?? file.diff ?? "")).filter(Boolean).join("\n\n");
}

export function normalizeTransparency(...args) { return checkPresentationAction("transparency.normalize", args, normalizeTransparencyUnchecked(...args)); }

export function detailText(...args) { return checkPresentationAction("transparency.text", args, detailTextUnchecked(...args)); }

export function itemVisible(...args) { return checkPresentationAction("transparency.visible", args, itemVisibleUnchecked(...args)); }

export function detailExpanded(...args) { return checkPresentationAction("transparency.expanded", args, detailExpandedUnchecked(...args)); }

export function reasoningNotice(...args) { return checkPresentationAction("transparency.notice", args, reasoningNoticeUnchecked(...args)); }

export function toolDetails(...args) { return checkPresentationAction("transparency.details", args, toolDetailsUnchecked(...args)); }

export function toolMetadata(...args) { return checkPresentationAction("transparency.metadata", args, toolMetadataUnchecked(...args)); }

export function diffText(...args) { return checkPresentationAction("transparency.patch", args, diffTextUnchecked(...args)); }
