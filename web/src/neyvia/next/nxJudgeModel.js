import { isCapacityContinue, isRoutedStep, isTurnLoopSendBack } from "./nxTurnControl.js";

export const JUDGE_VERDICTS = { on_track: "on track", drifting: "moving away from what you asked", wrong: "something is wrong", unproven: "not shown to work yet" };

/** Does this judge entry tell the reader anything? A timeout, a spent budget or a bare "on track" does not.
 *  Paul, 12 Nov: "They're just cluttering the vision. It always times out." Quiet entries stay in the run's
 *  record and behind the judge tools; the conversation only shows a judge that found or refused something. */
export function judgeEntryMatters(entry) {
  if (!entry) return false;
  if (entry.findings?.length || entry.refusalReason) return true;
  return Boolean(entry.verdict && entry.verdict !== "on_track");
}

/** The entries worth a line in the conversation, and how many quiet ones were left out. */
export function judgeWorthShowing(entries) {
  const shown = (entries || []).filter(judgeEntryMatters);
  // A contest reads as an exchange: keep the claim entries that belong to a shown verdict's contest.
  const contests = new Set(shown.filter(entry => entry.mode === "contest").map(entry => entry.contestId || entry.id));
  const withContext = (entries || []).filter(entry => judgeEntryMatters(entry) || (entry.mode === "contest" && contests.has(entry.contestId)));
  return { shown: withContext, quiet: (entries || []).length - withContext.length };
}

/** Only an answered model check earns a conversation note. Failures stay in the ledger. */
export const completedJudgements = entries => (entries || []).filter(entry => entry.model && JUDGE_VERDICTS[entry.verdict]);

/** A selected model or an attempted advice call is not a returned advisor answer. */
export const completedAdvice = policy => policy?.schema === "neyvia.model_advice.v2"
  ? (policy.steps || []).filter(step => step.step === "step-up" && step.model && step.outcome === "completed" && !step.error && String(step.advice || "").trim())
  : [];

/** Put returned advice in the thread; ordinary model settings already have their own controls. */
export function withModelPolicy(items, run) {
  const id = `neyvia-model-policy:${run?.runId}`;
  const rest = (items || []).filter(item => item.id !== id);
  const advice = completedAdvice(run?.modelRouting);
  if (!advice.length) return rest;
  const lines = advice.map(step => `Advice from ${step.model}${step.reason ? ` (${step.reason})` : ""}:\n\n${step.advice}\n\nCost: ${typeof step.costUsd === "number" ? `$${step.costUsd.toFixed(6)}` : "not reported by provider"}.`);
  return [...rest, { id, kind: "assistant", seq: Math.max(0, ...rest.map(item => Number(item.seq) || 0)) + 0.01,
    data: { text: lines.join("\n\n"), modelPolicy: true, modelAdvice: true } }];
}

/** Merge the host's bounded ledger; a live revision of an entry wins a racing read. */
export function mergeJudge(previous, incoming) {
  if (!incoming) return previous || null;
  const entries = new Map((previous?.entries || []).map(entry => [entry.id, entry]));
  for (const entry of incoming.entries || []) if (entry?.id) entries.set(entry.id, entry);
  return { ...previous, ...incoming, entries: [...entries.values()].sort((a, b) => (millis(a.at) || 0) - (millis(b.at) || 0)).slice(-160) };
}

const personTurn = item => item.kind === "user" && (!item.data?.author || item.data.author === "person") && !item.data?.steered && !item.data?.brief
  && !/#steer-\d+$/.test(item.id || "") && !isCapacityContinue(item.data) && !isTurnLoopSendBack(item.data)
  && !isRoutedStep(item.data) && !/^<side-sessions-event>/.test(item.data?.text || "");
const millis = value => typeof value === "number" ? value * (value < 1e12 ? 1000 : 1) : Date.parse(value);

/** Each run's complete exchange belongs beneath its turn, including checkpoints made mid-work. */
export function placeJudgements(entries, items, blocks) {
  const placed = new Map();
  if (!entries?.length || !blocks.length) return placed;
  const byRun = new Map();
  const itemPositions = new Map(items.map((item, index) => [item.id, index]));
  const seqPositions = new Map(items.map((item, index) => [String(item.seq), index]));
  for (const entry of completedJudgements(entries)) {
    const key = entry.runId || entry.id;
    if (!byRun.has(key)) byRun.set(key, []);
    byRun.get(key).push(entry);
  }
  for (const rows of byRun.values()) {
    const indices = rows.flatMap(entry => Object.values(entry.stepIndex || {}))
      .map(step => (step.itemId ? itemPositions.get(step.itemId) : seqPositions.get(String(step.seq))) ?? -1)
      .filter(index => index >= 0);
    let position = indices.length ? Math.max(...indices) : items.findLastIndex(item => millis(item.at) <= millis(rows[0].at));
    if (position < 0) position = items.length - 1;
    let end = items.findIndex((item, index) => index > position && personTurn(item));
    if (end < 0) end = items.length;
    const inTurn = items.slice(Math.max(0, position), end);
    const anchor = inTurn.findLast(item => item.kind === "assistant") || inTurn.at(-1) || items[position];
    let block = blocks.findLast(row => (row.items || [row.item]).some(item => item?.id === anchor?.id));
    if (!block) block = blocks.findLast(row => (row.items || [row.item]).some(item => items.indexOf(item) < end)) || blocks.at(-1);
    placed.set(block.key, [...(placed.get(block.key) || []), ...rows]);
  }
  return placed;
}
