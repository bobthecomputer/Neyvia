import { DisclosureIcon, DisclosureSummary } from "./NxDisclosure.jsx";
import { usedLeft } from "./nxDashboardModel.js";
import { NxWorkerHandin } from "./NxWorkerHandin.jsx";
import { Users } from "lucide-react";
import { Icon } from "./nxPrimitives.jsx";

function object(value) {
  if (typeof value !== "string") return value || {};
  try { return JSON.parse(value); } catch { return {}; }
}

export function chatWork(data = {}) {
  let value = object(data.output || data.result);
  for (let depth = 0; depth < 6 && value?.result; depth++) value = object(value.result);
  return value?.schema === "neyvia.chat-work.v1" ? value : null;
}

const WORKER_STATES = { pending: "Waiting to start", dispatched: "Starting", queued: "Queued", running: "Working",
  resume_pending: "Waiting to resume", needs_attention: "Needs attention", waiting_approval: "Needs permission",
  waiting_input: "Needs input", completed: "Reported", failed: "Stopped with an error", cancelled: "Stopped", interrupted: "Interrupted" };

/** A receipt in the ordinary thread. Workers keep their own full conversations. */
export default function NxChatWork({ item, open, onToggle, work }) {
  const workers = work.workers || [];
  const title = work.status === "blocked" ? "Waiting before sharing work" : work.status === "not_started" ? "No workers started"
    : work.status === "planned" ? "Choose how to share this work" : workers.some(worker => worker.runId) ? "Work shared with other chats" : "Work queued for other chats";
  return <section className="nx-tool" data-chat-work aria-label="Work shared with other chats">
    <button type="button" className="nx-tool-head" aria-expanded={open} onClick={() => onToggle(item.id)}>
      <Icon as={Users} size={14} className="nx-tool-icon" />
      <span className="nx-tool-title">{title}</span>
      <span className="nx-tool-state">{workers.filter(w => w.status === "completed").length}/{workers.length} reported <DisclosureIcon open={open} /></span>
    </button>
    <p className="nx-tool-meta">{work.message}</p>
    {open ? <div className="nx-tool-body">
      <p>{work.goal}</p>
      {work.approach ? <p>Chosen approach: {work.approach.title}. {work.approach.gain}</p> : null}
      {work.options?.packet ? <details><DisclosureSummary>Approaches considered</DisclosureSummary>
        {[work.options.packet.original, ...work.options.packet.alternatives].map((option, i) => <p key={i}>{option.title}: {option.gain}. Tradeoff: {option.cost}.</p>)}
      </details> : null}
      {workers.map(worker => <div className="nx-tool-detail" key={worker.id}>
        <span className="nx-detail-label">Worker {worker.id} · {worker.model} · Last reported: {WORKER_STATES[worker.status] || "no status yet"}</span>
        <p>{worker.task}</p><p>{worker.summary ? `Last report: ${worker.summary}` : "Waiting for its short report."}</p>
        <NxWorkerHandin worker={worker} handin={work.handins?.[worker.id]} />
        {worker.resumes ? <p>Resumed with saved context after no output.</p> : null}
      </div>)}
      <details><DisclosureSummary>Memory and capacity</DisclosureSummary>
        <p>{work.memoryNote}</p><p>{work.memoryIds?.length ? `Memory references: ${work.memoryIds.join(", ")}` : "No matching memory references."}</p>
        {work.resources ? <><p>{work.resources.freeMemoryGb ?? "Unknown"} GB free physical memory.</p>
          {work.resources.limits?.map((row, i) => <p key={i}>{row.app} {row.window}: {usedLeft(row.usedPercent)} · read {new Date(row.readAt).toLocaleString("en-GB")}{row.stale ? " · may be out of date" : ""}</p>)}</> : null}
      </details>
      <p>Worker reports need verification against the actual result.</p>
    </div> : null}
  </section>;
}
