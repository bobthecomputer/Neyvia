// Explicit message semantics; old provider transcripts keep their existing presentation.
export function messageKind(item) {
  const kind = item?.data?.messageKind || item?.data?.phase;
  if (kind === "mid_report" || kind === "commentary") return "mid_report";
  if (kind === "final_answer" || kind === "final") return "final_answer";
  return null;
}

// A host brief can arrive before its user row. It is never an assistant answer.
export const isFinalAnswer = item => item?.kind === "assistant" && !item.data?.intentReport && messageKind(item) !== "mid_report";

const optionsBlock = /```neyvia-options\s*\n([\s\S]*?)\n```/;

export function optionsFromText(text) {
  try { return JSON.parse(String(text || "").match(optionsBlock)?.[1] || "null"); } catch { return null; }
}

// Keep the card, copy button and final-answer meter on the same text.
// The transport retains the full options record, including partial streams.
export function answerBody(data, candidate = data?.options || optionsFromText(data?.text)) {
  const text = typeof data?.text === "string" ? data.text : "";
  return text.replace(optionsBlock, "").replace(/```neyvia-options[\s\S]*$/, "")
    .replace(candidate ? /^A better way may be available:[^\n]*(?:\n|$)/m : /$^/, "").trim();
}

export function answerToCopy(item) {
  const { data } = item || {};
  const text = typeof data?.text === "string" ? data.text : "";
  // Source replies and parallel drafts render verbatim, including leading indentation.
  if (messageKind(item) === "final_answer" && (data?.usage?.sourceReply === true ||
      data?.usage?.parallelDrafts?.delivered === true)) return text;
  return data?.options || text.includes("```neyvia-options") ? answerBody(data) : text;
}
