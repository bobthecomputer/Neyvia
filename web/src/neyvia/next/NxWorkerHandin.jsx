import { DisclosureSummary } from "./NxDisclosure.jsx";
/** A saved report is distinct from a current run and from its lead's acceptance. */
export function NxWorkerHandin({ worker, handin }) {
  if (!handin) return null;
  const current = handin.runId === (worker.effectiveRunId || worker.runId) && (!handin.task || handin.task === worker.task);
  const state = current ? ({ accepted: "Its report, accepted", rejected: "Its report, sent back for changes", needs_review: "Its report, not read yet" }[handin.status] || "Its report") : "Its report on an earlier task";
  const feedback = handin.feedback;
  return <details className="nx-worker-handin" data-handin-state={current ? handin.status : "earlier"}>
    <DisclosureSummary>{state}</DisclosureSummary>
    {handin.reasons?.length ? <ul>{handin.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul> : null}
    {handin.review ? <p>What the lead said: {handin.review.reason || "nothing"}</p> : null}
    {feedback ? <p>Feedback: {feedback.ok === true && feedback.status === "delivered" ? "Delivered" : ({ queued: "Queued", pending: "Waiting for delivery", uncertain: "Not known if it arrived", failed: "Could not deliver" }[feedback.status] || "Not known if it arrived")}{feedback.error ? `. ${feedback.error}` : ""}</p> : null}
    <dl>{[["Done", "done"], ["Checks", "proof"], ["Left to do", "not done"], ["Risks", "risks"]].map(([name, key]) => <div key={key}><dt>{name}</dt><dd>{handin.sections?.[key] || "Not reported"}</dd></div>)}</dl>
    {handin.changedFiles?.length ? <p>Files: {handin.changedFiles.join(", ")}</p> : null}
    <small>{handin.review?.by ? `Read by ${handin.review.by}` : "Not read yet"}{handin.runId ? `, run ${handin.runId}` : ""}</small>
  </details>;
}
