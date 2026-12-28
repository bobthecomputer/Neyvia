import { Check, Copy, FileText, MessageSquare, Terminal } from "lucide-react";

import "./nxNightShift.css";
import { Icon, StatusDot } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { evidenceView } from "./nxNightShiftModel.js";
import { plainReason } from "./nxTogetherModel.js";

// Pieces of the list for while you're away (NxNightShift.jsx) that also show elsewhere: what proves a task is done,
// last night in a few lines for the widget on Home, and the limits (NxNightLimits.jsx).

export { BudgetPanel } from "./NxNightLimits.jsx";

/** Opens what a piece of evidence points at: the file, the agent's chat, or copies a commit. */
export function EvidenceLink({ evidence, onOpenChat }) {
  const view = evidenceView(evidence);
  if (!view) return null;
  const copy = async () => {
    try { await navigator.clipboard.writeText(view.hash || view.detail || ""); os.notify({ level: "success", message: "Commit copied" }); }
    catch { os.notify({ level: "warning", message: "Couldn't copy. Select the text instead." }); }
  };
  if (view.kind === "file") return <button type="button" className="nx-ns-ev" title={view.detail} onClick={() => os.showPane("file", view.path)}><Icon as={FileText} size={12} />{view.label}</button>;
  if (view.kind === "run" && view.sessionId && onOpenChat) return <button type="button" className="nx-ns-ev" title={view.detail} onClick={() => onOpenChat(view.sessionId)}><Icon as={MessageSquare} size={12} />Open the agent's chat</button>;
  if (view.kind === "commit") return <button type="button" className="nx-ns-ev is-mono" title={`${view.detail}, press to copy`} onClick={copy}><Icon as={Copy} size={12} />{view.label}</button>;
  if (view.kind === "command") return <span className="nx-ns-ev is-static" title={view.detail}><Icon as={Terminal} size={12} />{view.label}<em>your word</em></span>;
  return <span className="nx-ns-ev is-static" title={view.detail}><Icon as={Check} size={12} />{view.label}</span>;
}

const SHOWN = 4;
const counted = (count, word) => (count ? `${count} ${word}` : "");

/** Last night in a few lines: what needs you first (what you stopped or put on hold yourself does not), then what finished. Counts and times are in the list itself. */
export function MorningCard({ data, onOpenChat }) {
  if (!data) return null;
  const needs = [...data.blocked.filter(task => !/^stopped by/i.test(task.reason || "")).map(task => [task, "red", plainReason(task.reason) || "Stuck"]), ...(data.needsReview || []).map(task => [task, "gold", "Look at what it made"]), ...data.waitingOnPerson.map(task => [task, "gold", "Yours to do"])];
  const done = data.done.map(({ task, evidence }) => [task, "green", <EvidenceLink key="made" evidence={evidence} onOpenChat={onOpenChat} />]).reverse();
  const said = [counted(data.done.length, "finished"), counted(needs.length, needs.length === 1 ? "needs you" : "need you"), counted(data.running?.length, "being done")].filter(Boolean).join(", ");
  return (
    <section className="nx-ns-night" aria-label="Last night">
      <strong>{said || "Nothing came out yet"}</strong>
      {needs.length || done.length ? <ul>{[...needs, ...done].slice(0, SHOWN).map(([task, tone, line]) => <li key={task.id}><StatusDot tone={tone} /><span title={task.title}>{task.title || task.id}</span><span>{line}</span></li>)}</ul> : null}
    </section>
  );
}
