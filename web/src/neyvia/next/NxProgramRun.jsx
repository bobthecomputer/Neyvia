import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Code, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Icon, Spinner } from "./nxPrimitives.jsx";
import { backendBase } from "./nxApi.js";

function object(value) {
  if (typeof value !== "string") return value || {};
  try { return JSON.parse(value); } catch { return {}; }
}

export function programRun(data = {}) {
  const input = object(data.input || data.args);
  let output = object(data.output || data.result);
  for (let depth = 0; depth < 8; depth++) {
    if (output?.result) output = object(output.result);
    else if (Array.isArray(output?.content) && output.content[0]?.type === "text") output = object(output.content[0].text);
    else break;
  }
  // Search results and rejected invocations can name this tool without being program receipts.
  if (output?.schema !== "neyvia.program-run.v1") return null;
  const args = object(input.arguments_json || input.arguments || input);
  const runId = output.runId || String(data.output || data.result || "").match(/(?:program|anthropic)-[a-f0-9]{32}/)?.[0];
  return { code: data.programCode || args.code || "", ...output, runId };
}

/** One expandable receipt, regardless of how many gateway calls the code made. */
export default function NxProgramRun({ item, data, open, onToggle, run }) {
  const [saved, setSaved] = useState(null);
  const [readError, setReadError] = useState("");
  useEffect(() => {
    if (!open || !run.runId) return;
    const controller = new AbortController();
    fetch(`${backendBase()}/api/ui/program?runId=${encodeURIComponent(run.runId)}`, {credentials: "include", signal: controller.signal})
      .then(async response => { const body = await response.json(); if (!response.ok || !body.ok) throw new Error(body.error || "Saved program unavailable"); return body.data; })
      .then(value => { setSaved(value); setReadError(""); })
      .catch(error => { if (error.name !== "AbortError") setReadError(error.message); });
    return () => controller.abort();
  }, [open, run.runId]);
  run = { ...run, ...saved };
  const running = data.status === "running";
  const failed = !running && run.ok === false;
  const gated = Boolean(run.gate);
  const needsCheck = run.gate?.status === "cl_goal_required";
  const toolCount = run.tools?.length || 0;
  const fields = [
    ["Python program", run.code || (readError ? "Saved code is unavailable." : "Loading the saved program…")],
    ["Tools called", (run.tools || []).map(row => `${row.tool} · ${row.status}${row.durationMs == null ? "" : ` · ${row.durationMs} ms`}`).join("\n") || (running ? "Waiting for tools…" : "No tools called.")],
    ["Result", run.stdout || (running ? "Running…" : "The program printed nothing.")],
    ...(run.error ? [["Error", run.error]] : []),
    ...(gated ? [[needsCheck ? "Action needs a check" : "Permission needed", run.gate.message || run.gate.error || run.gate.status]] : []),
  ];
  return <div className={`nx-tool${failed ? " is-error" : ""}${running ? " is-running" : ""}`} data-program-run>
    <button type="button" className="nx-tool-head" aria-expanded={open} onClick={() => onToggle(item.id)}>
      <Icon as={Code} size={14} className="nx-tool-icon" />
      <span className="nx-tool-title">{needsCheck ? "Program needs an action check" : gated ? "Program needs permission" : failed ? "Program stopped" : running ? "Running a Python program" : "Ran a Python program"}</span>
      <span className="nx-tool-state">{running ? <Spinner size={11} /> : failed ? <Icon as={X} size={13} /> : `${toolCount} ${toolCount === 1 ? "tool" : "tools"}`}
        <DisclosureIcon open={open} /></span>
    </button>
    {open ? <div className="nx-tool-body">{fields.map(([label, text]) => <div className="nx-tool-detail" key={label}>
      <span className="nx-detail-label">{label}</span><pre className="nx-pre" tabIndex={0} aria-label={label}>{text}</pre>
    </div>)}{readError ? <p className="nx-tool-meta">{(<ErrorNotice error={readError} />)}</p> : null}{run.truncated ? <p className="nx-tool-meta">Printed output reached the size limit. Print a smaller summary or increase maxOutputBytes.</p> : null}</div> : null}
  </div>;
}
