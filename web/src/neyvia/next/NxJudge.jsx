import { useEffect, useState } from "react";
import { Check, ChevronRight, Scale } from "lucide-react";
import { Icon } from "./nxPrimitives.jsx";
import { getNx, loadEarlier } from "./nxStore.js";
import { JUDGE_VERDICTS, judgeWorthShowing } from "./nxJudgeModel.js";
import { noticeWords } from "./nxErrorModel.js";
import "./nxJudge.css";

function StepCitations({ ids, entry, onReveal }) {
  const [error, setError] = useState("");
  return <span className="nx-judge-citations">
    {(ids || []).map(id => <button key={id} type="button" className="nx-judge-step" title={`Show recorded ${id}`}
      onClick={() => { setError(""); void onReveal(id, entry).catch(failure => setError(failure.message)); }}>
      {String(id).replace(/^step-/, "step ")}
    </button>)}
    {error ? <span role="status" className="nx-judge-citation-error">{noticeWords(error)}</span> : null}
  </span>;
}

function JudgeEntry({ entry, onReveal }) {
  const label = entry.mode === "contest" ? entry.refusalReason ? "The agent's answer wasn't accepted" : `The agent answered${entry.round > 1 ? `, round ${entry.round}` : ""}` : entry.mode === "side" ? "While it worked" : "At the end";
  return <div className="nx-judge-entry" data-judge-entry={entry.id}>
    <div className="nx-judge-entry-head"><strong>{label}{entry.verdict ? `: ${JUDGE_VERDICTS[entry.verdict] || entry.verdict}` : ""}</strong>
      {entry.model ? <span>{typeof entry.model === "string" ? entry.model : entry.model.id || entry.model.model || ""}</span> : null}
    </div>
    {entry.claim ? <p><span className="nx-judge-label">It said</span> {entry.claim}</p> : null}
    {entry.mode === "contest" && entry.citedStepIds?.length ? <p><span className="nx-judge-label">It pointed to</span> <StepCitations ids={entry.citedStepIds} entry={entry} onReveal={onReveal} /></p> : null}
    {entry.mode === "contest" && entry.newStepIds?.length ? <p><span className="nx-judge-label">Done since</span> <StepCitations ids={entry.newStepIds} entry={entry} onReveal={onReveal} /></p> : null}
    {entry.unavailableReason ? <p>No answer: {entry.unavailableReason}</p> : null}
    {entry.refusalReason ? <p>{entry.refusalReason}</p> : null}
    {entry.mode === "budget" ? <p>{entry.message || "No more checks in this run. The agent keeps working."}</p> : null}
    {entry.findings?.map((finding, index) => <div key={index} className="nx-judge-finding">
      <p>{finding.message} <StepCitations ids={finding.stepIds} entry={entry} onReveal={onReveal} /></p>
      <p className="nx-judge-next"><span className="nx-judge-label">What to do</span> {finding.nextAction}</p>
    </div>)}
    {entry.verdict === "on_track" && !entry.findings?.length ? <p>What it did matches what it says.</p> : null}
  </div>;
}

/** A receipt in the conversation only when the judge found or refused something; it never controls the run.
 *  Timeouts, a spent budget and a bare "on track" are not drawn (they stay in the run's record). */
export function NxJudge({ entries: all, onReveal }) {
  const { shown: entries, quiet } = judgeWorthShowing(all);
  if (!entries.length) return null;
  const latest = entries.findLast(entry => entry.verdict || entry.refusalReason) || entries.at(-1);
  const finding = latest.findings?.[0];
  const summary = latest.refusalReason ? latest.refusalReason : latest.unavailableReason ? `no answer, ${latest.unavailableReason}`
    : latest.mode === "budget" ? "no more checks in this run"
    : `${JUDGE_VERDICTS[latest.verdict] || latest.verdict || "checked"}${finding ? `: ${finding.message}${finding.stepIds?.length ? ` (${finding.stepIds.map(id => String(id).replace(/^step-/, "step ")).join(", ")})` : ""}` : ""}`;
  return <details className="nx-judge" data-judge-verdict={latest.verdict || (latest.refusalReason ? "refused" : "unavailable")}>
    <summary><Icon as={latest.verdict === "on_track" ? Check : Scale} size={13} /><span>A second agent checked: {summary}</span><Icon as={ChevronRight} size={12} className="nx-chev" /></summary>
    <div className="nx-judge-body">
      <p className="nx-judge-explanation">It reads what the agent did and never stops it.{quiet ? ` ${quiet} more check${quiet > 1 ? "s" : ""} found nothing.` : ""}</p>
      {entries.map(entry => <JudgeEntry key={entry.id} entry={entry} onReveal={onReveal} />)}
    </div>
  </details>;
}

/** Reveal the actual transcript row, including an older or folded row, without changing chat preferences. */
export function useJudgeCitation({ sessionId, target, setTarget, blocks, reveal, scroller, leaveBottom }) {
  useEffect(() => setTarget(null), [sessionId]);
  const showStep = async (id, entry) => {
    const step = entry.stepIndex?.[id];
    if (!step) throw new Error("This step can't be shown in the chat.");
    leaveBottom();
    const find = () => getNx().threads[sessionId]?.items?.find(item => step.itemId ? item.id === step.itemId : step.seq != null && String(item.seq) === String(step.seq));
    const foldedAnchor = () => step.turnId && getNx().threads[sessionId]?.items?.find(item => item.data?.more?.turnId === step.turnId);
    let found = find();
    while (!found && !foldedAnchor() && getNx().threads[sessionId]?.hasEarlier) {
      const first = getNx().threads[sessionId]?.items?.[0]?.id;
      await loadEarlier(sessionId);
      found = find();
      if (getNx().threads[sessionId]?.items?.[0]?.id === first) break;
    }
    if (!found && foldedAnchor()) {
      setTarget({ itemId: foldedAnchor().id, request: performance.now() });
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      document.dispatchEvent(new CustomEvent("nx:judge-citation", { detail: { ...step, sessionId } }));
      return;
    }
    if (!found) throw new Error("This step is further back than this chat goes.");
    setTarget({ itemId: found.id, request: performance.now() });
  };
  useEffect(() => {
    if (!target) return undefined;
    const block = blocks.find(row => (row.items || [row.item]).some(item => item?.id === target.itemId));
    if (!block) return undefined;
    reveal([`g:quiet:${block.key}`, `activity.${target.itemId}`, `reasoning.${block.key}`, `reasoning.${target.itemId}`]);
    let next;
    const frame = requestAnimationFrame(() => { next = requestAnimationFrame(() => {
      const root = scroller.current;
      const row = [...(root?.querySelectorAll("[data-item-id]") || [])].find(node => node.dataset.itemId === target.itemId)
        || [...(root?.querySelectorAll("[data-thread-block]") || [])].find(node => node.dataset.threadBlock === block.key);
      if (!row) return;
      const reduced = row.closest('[data-nx-motion="reduce"]') || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      row.scrollIntoView({ behavior: reduced ? "instant" : "smooth", block: "center" });
      row.tabIndex = -1;
      row.focus({ preventScroll: true });
    }); });
    return () => { cancelAnimationFrame(frame); if (next) cancelAnimationFrame(next); };
  }, [target, blocks, reveal, scroller]);
  return { showStep, citedItemId: target?.itemId || null };
}
