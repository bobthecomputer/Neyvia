import { useState } from "react";
import { commandText } from "./nxCommandText.js";
import { Check, X } from "lucide-react";
import { Button, Icon } from "./nxPrimitives.jsx";
import { useQuestionTarget } from "./nxQuestionTarget.js";
import "./nxAnsweredRequest.css";

export function answerSummary(data = {}) {
  const secret = new Set((data.questions || []).filter(q => q.isSecret).map(q => q.id));
  const values = Object.entries(data.answers || {}).map(([id, value]) => secret.has(id) ? "Private answer saved" : Array.isArray(value) ? value.join(", ") : typeof value === "object" ? (value?.answers || []).join(", ") : String(value || "")).filter(Boolean);
  if (data.answeredBy === "neyvia") return values.length ? `Neyvia chose ${values.join(" · ")}` : "Neyvia answered automatically";
  if (data.answeredBy === "unknown") return values.length ? `Answer recorded: ${values.join(" · ")}` : "Answer recorded";
  return values.length ? `You chose ${values.join(" · ")}` : ({ deny: "You denied this", cancel: "You cancelled this", approve: "You allowed this" }[data.decision] || "Your answer was saved");
}

export function NxAnsweredRequest({ item, changeable = true }) {
  const requestId = item.requestId || item.data?.requestId || item.id?.replace(/^(question|approval):/, "");
  const target = useQuestionTarget(requestId);
  const [open, setOpen] = useState(false);
  const data = item.data || {};
  const approval = item.kind === "approval";
  return <section ref={target} tabIndex={-1} data-request-id={requestId} className="nx-answered-request" aria-label={approval ? "Answered approval" : "Answered question"}>
    <div className="nx-answered-line"><Icon as={data.decision === "deny" ? X : Check} size={14} /><span>{answerSummary(data)}</span>{changeable ? <Button size="sm" aria-expanded={open} onClick={() => setOpen(value => !value)}>Details</Button> : null}</div>
    {open ? <div className="nx-answered-detail"><strong>{data.title || (approval ? "Approval" : "Question")}</strong>{data.answeredBy === "neyvia" ? <p>{data.settledBecause || "Neyvia selected this automatically under the current settings."}</p> : null}{data.command ? <pre className="nx-pre">{commandText(data.command)}</pre> : null}<p>{approval ? "This approval has already been sent. It cannot be changed, and a command may already have run. Tell the agent in the chat what you want to do next." : "The agent has already received this answer. This app cannot replace it. Write your correction in the chat so the agent can act on it."}</p><Button size="sm" onClick={() => setOpen(false)}>Close</Button></div> : null}
  </section>;
}
