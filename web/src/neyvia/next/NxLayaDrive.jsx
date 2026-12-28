import { useEffect, useId, useState } from "react";
import { formatTokens } from "./nxLayaModel.js";
import "./nxLayaDrive.css";

/** Live task receipts supplied by the driver, never inferred from advisory hits. */
export function LayaDriveChip({ drive }) {
  const id = useId();
  useEffect(() => {
    if (!drive?.totalSteps) return undefined;
    const publish = drive => window.dispatchEvent(new CustomEvent("neyvia:laya-drive", { detail: { id, drive } }));
    publish(drive);
    return () => publish(null);
  }, [id, drive]);
  if (!drive?.totalSteps) return null;
  return <span className="nx-br-drive-chip" role="status" title="Tokens in the pages LAYA acted on instead of your model, counted with the o200k tokenizer">
    LAYA drove {drive.layaSteps} of {drive.totalSteps} steps · {formatTokens(drive.tokensKeptOut)} tokens kept out
  </span>;
}

export function LayaDriveSteps({ drive }) {
  const [open, setOpen] = useState(false);
  if (!drive?.steps?.length) return null;
  return <div className="nx-br-drive">
    <button type="button" aria-label="LAYA driver steps" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      {drive.totalSteps ? <LayaDriveChip drive={drive} /> : "LAYA needs the agent"}
    </button>
    {open ? <ol aria-label="LAYA driver steps">{drive.steps.map((row, index) => <li key={`${row.taskId}-${index}`}>
      <span>{row.decidedBy === "laya" ? "LAYA" : row.decidedBy === "agent" ? "Agent" : "Handed to agent"} · {driveActionText(row)}</span>
      <small>{row.latencyMs} ms · {row.tokens == null ? "tokens unknown" : `${row.tokens.total ?? row.tokens} tokens`}{row.dispatched ? row.verified ? " · checked" : " · check failed" : " · no action"}</small>
    </li>)}</ol> : null}
  </div>;
}

function driveActionText(row) {
  const action = row.action || {};
  const verb = action.action || action.verb;
  const target = String(action.target?.name || action.target?.label || action.target?.role || "the control").replace(/&&|&([^&])/g, (_, letter) => letter || "&");
  if (["fill", "set_value", "type_text"].includes(verb)) return `Typed '${action.value ?? action.args?.value ?? action.args?.text ?? ""}' in ${target}`;
  if (verb === "click") return `Clicked ${target}`;
  return [verb?.replaceAll("_", " "), target].filter(Boolean).join(" ") || row.detail;
}
