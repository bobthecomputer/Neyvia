import { DisclosureSummary } from "./NxDisclosure.jsx";
import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, RotateCcw } from "lucide-react";
import { Button, IconButton } from "./nxPrimitives.jsx";
import { ServiceImg } from "./NxServiceImg.jsx";
import { keyframeUrl } from "./agentview/nxAgentViewApi.js";
import { openUndo } from "./nxChangesApi.js";
import { isStep, stepPicture } from "./nxReplayStepModel.js";
import "./nxToday.css";

// Step through what an agent did (idea 58): one action at a time — commands, edits with their recorded diff, errors,
// questions, screen actions — each with the recorded picture that belongs to it (nxReplayStepModel: exact, labelled
// approximate, or none with the reason). Nothing is generated.

// The folder and file name read better than a full Windows path; the whole path stays in the tooltip.
const shortPath = path => String(path || "").split(/[\\/]/).filter(Boolean).slice(-2).join("/");

const clock = ms => (ms ? new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");

function Body({ item }) {
  const data = item.data || {};
  if (item.kind === "diff") {
    const files = (data.files || []).map(file => typeof file === "string" ? file : file.path).filter(Boolean);
    return <>
      <p className="nx-rp-line" title={files.join("\n")}><strong>Changed {files.length === 1 ? shortPath(files[0]) : `${files.length} files`}</strong></p>
      {data.patch ? <pre className="nx-undo-diff">{data.patch}</pre> : <p className="nx-rp-line is-faint">No diff text was recorded for this change.</p>}
      {data.truncated ? <p className="nx-rp-line is-faint">The recorded diff was cut short.</p> : null}
    </>;
  }
  if (item.kind === "tool") {
    const failed = ["error", "failed"].includes(data.status);
    return <>
      <p className={`nx-rp-line${failed ? " is-error" : ""}`}><strong>{data.title || data.name || "Used a tool"}</strong>{failed ? " · failed" : data.status === "running" ? " · still running" : ""}</p>
      {data.command || data.input ? <pre className="nx-undo-diff">{String(data.command || data.input).slice(0, 4000)}</pre> : null}
      {data.output ? <details><DisclosureSummary>Output</DisclosureSummary><pre className="nx-undo-diff">{String(data.output).slice(0, 6000)}</pre></details> : null}
    </>;
  }
  if (item.kind === "screen-action") return <p className="nx-rp-line"><strong>{data.summary || data.tool || "Screen action"}</strong>{data.by ? ` · by ${data.by}` : ""}{data.status && data.status !== "ok" ? ` · ${data.status}` : ""}</p>;
  return <p className="nx-rp-line is-needs"><strong>{data.title || (item.kind === "approval" ? "Asked for approval" : "Asked a question")}</strong></p>;
}

export function NxReplayStep({ entries, recording, sessionId, pos, onSeek }) {
  const steps = useMemo(() => entries.filter(({ item }) => isStep(item)), [entries]);
  const [index, setIndex] = useState(() => Math.max(0, steps.findLastIndex(row => row.rt <= pos)));
  useEffect(() => { if (index >= steps.length) setIndex(Math.max(0, steps.length - 1)); }, [steps.length, index]);
  if (!steps.length) return <p className="nx-rp-line is-faint">No actions were recorded in this chat yet.</p>;
  const step = steps[Math.min(index, steps.length - 1)];
  const go = next => { const bounded = Math.min(steps.length - 1, Math.max(0, next)); setIndex(bounded); onSeek?.(steps[bounded].rt); };
  const next = steps[Math.min(index, steps.length - 1) + 1];
  const picture = stepPicture({ run: recording?.run, keyframes: recording?.data?.keyframes || [], step, nextAt: next?.at ?? null });
  return <section className="nx-rp-step" aria-label="Step through actions" onKeyDown={event => { if (event.key === "ArrowLeft") go(index - 1); if (event.key === "ArrowRight") go(index + 1); }}>
    <header className="nx-rp-step-bar">
      <IconButton icon={ChevronLeft} label="Previous action" disabled={index <= 0} onClick={() => go(index - 1)} />
      <span aria-live="polite">Action {index + 1} of {steps.length} · {clock(step.at)}</span>
      <IconButton icon={ChevronRight} label="Next action" disabled={index >= steps.length - 1} onClick={() => go(index + 1)} />
      {step.item.kind === "diff" ? <Button size="sm" icon={RotateCcw} onClick={() => openUndo(sessionId, { ids: [step.item.id] })}>Undo this change…</Button> : null}
    </header>
    <Body item={step.item} />
    {picture.frame ? <figure className={`nx-rp-step-picture is-${picture.kind}`} data-picture-match={picture.kind}>
      <div className="nx-history-picture" style={{ aspectRatio: `${picture.frame.w || 16} / ${picture.frame.h || 9}` }}>
        <ServiceImg src={keyframeUrl(recording.run.key, picture.frame.id)} alt={`Recorded screen ${picture.kind === "exact" ? "for" : "during"} this action`} />
      </div>
      <figcaption>{picture.kind === "exact" ? "Matching picture" : "Approximate picture"}, {clock(picture.frame.t * 1000)}. {picture.why}</figcaption>
    </figure> : <p className="nx-rp-line is-faint" data-picture-match="none">{picture.why}</p>}
  </section>;
}
