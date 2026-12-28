import { DisclosureSummary } from "./NxDisclosure.jsx";
import { Check, Circle, CircleDot } from "lucide-react";
import { Icon, local } from "./nxPrimitives.jsx";
import { useState } from "react";
import "./nxAgentPlan.css";

// The agent's own current checklist beneath it (idea 58), with its helpers nested under it. Steps and states are
// exactly what the agent recorded (TodoWrite, Codex plan, Neyvia plan); counts only, never a percentage. The list has
// a fixed height with its own scroll and no scroll anchoring, so a plan update or a new helper never moves the page.
// Off: localStorage nx.agentPlan.off = true (Settings → it simply stops rendering).

const STEP = { completed: { icon: Check, word: "Done" }, in_progress: { icon: CircleDot, word: "Doing now" }, pending: { icon: Circle, word: "Not started" } };

export function planCount(plan) {
  const items = plan?.items || [];
  return { done: items.filter(step => step.status === "completed").length, total: items.length + (plan?.more || 0),
    current: items.find(step => step.status === "in_progress")?.text || "" };
}

function Steps({ plan }) {
  return <ol className="nx-ap-steps">{plan.items.map((step, index) => {
    const kind = STEP[step.status] || STEP.pending;
    return <li key={index} className={`is-${step.status}`}><Icon as={kind.icon} size={12} aria-hidden="true" /><span>{step.text}</span><small className="nx-visually-hidden">{kind.word}</small></li>;
  })}{plan.more ? <li className="is-more">{plan.more} more steps</li> : null}</ol>;
}

export function NxAgentPlan({ row }) {
  const key = `agentPlan.open.${row.id}`;
  const [open, setOpen] = useState(() => Boolean(local.get(key, false)));
  if (local.get("agentPlan.off", false)) return null;
  const helpers = row.helpers || [];
  if (!row.plan && !helpers.length) return null;
  const count = row.plan ? planCount(row.plan) : null;
  const failed = row.state === "failed", stopped = row.state === "stopped";
  const summary = [count ? `Plan: ${count.done} of ${count.total} steps done` : "No plan recorded",
    helpers.length ? `${helpers.length} ${helpers.length === 1 ? "helper" : "helpers"}` : ""].filter(Boolean).join(" · ");
  return <details className={`nx-ap${failed ? " is-failed" : stopped ? " is-stopped" : ""}`} open={open}
    onToggle={event => { const next = event.currentTarget.open; setOpen(next); local.set(key, next || null); }} data-agent-plan={row.id}>
    <DisclosureSummary><span>{summary}</span>{count?.current && row.state === "working" ? <span className="nx-ap-now">Now: {count.current}</span> : null}
      {failed ? <span className="nx-ap-end">Ended with an error{count && count.done < count.total ? ` at step ${count.done + 1}` : ""}</span> : stopped ? <span className="nx-ap-end">Stopped{count && count.done < count.total ? ` with ${count.total - count.done} steps not done` : ""}</span> : null}</DisclosureSummary>
    <div className="nx-ap-body">
      {row.plan ? <Steps plan={row.plan} /> : <p className="nx-ap-none">This agent has not written a plan.</p>}
      {helpers.length ? <ul className="nx-ap-helpers" aria-label="Helpers">{helpers.map(helper => {
        const sub = helper.plan ? planCount(helper.plan) : null;
        return <li key={helper.id} className={`is-${helper.state}`}><strong>{helper.title}</strong>
          <span>{helper.state === "failed" ? "Failed" : helper.state === "working" ? "Working" : helper.state === "done" ? "Done" : helper.state === "stopped" ? "Stopped" : helper.state}{helper.activity ? ` · ${helper.activity}` : ""}</span>
          {helper.plan ? <><small>{sub.done} of {sub.total} steps done</small><Steps plan={helper.plan} /></> : <small>No plan recorded for this helper</small>}
        </li>;
      })}</ul> : null}
    </div>
  </details>;
}
