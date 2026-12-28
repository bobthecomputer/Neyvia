// The chat's compaction mark (NxThread "compaction" items, every app). While the agent summarises older messages
// the mark is live: two lines drawing in toward the words, a squeezing glyph and a clock. When it finishes, a
// small meter shrinks from the old size to the new one, once and only if this window saw it running (a chat
// opened later shows the words; the two sizes are on hover). Reduced motion keeps every state and drops the movement.
import { useEffect, useRef, useState } from "react";
import { compactTokens, useTick } from "./nxPrimitives.jsx";
import "./nxCompaction.css";

function startedAt(item) {
  const since = item.data?.since;
  if (Number.isFinite(since)) return since * 1000;
  const at = Date.parse(item.at || "");
  return Number.isFinite(at) ? at : null;
}

function elapsedWords(ms) {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, "0")} s`;
}

function Glyph({ live }) {
  return <span className={`nx-compact-glyph${live ? " is-live" : ""}`} aria-hidden="true"><i /><i /><i /></span>;
}

export function CompactionMark({ item }) {
  const data = item.data || {};
  const state = data.state || "completed";
  const live = state === "started";
  const sawRunning = useRef(live);
  const [fresh, setFresh] = useState(false);
  const opened = useRef(Date.now());
  useTick(live);
  useEffect(() => {
    if (live) sawRunning.current = true;
    else if (state === "completed" && sawRunning.current) { sawRunning.current = false; setFresh(true); }
  }, [live, state]);
  const before = data.beforeTokens, after = data.afterTokens;
  if (state === "failed") {
    return <div className="nx-compact is-failed" role="separator">
      <span className="nx-compact-line" /><span className="nx-compact-body">{data.text?.startsWith("Earlier messages could not be summarized") ? data.text : "Earlier messages could not be summarized. Check the chat before continuing."}</span><span className="nx-compact-line" />
    </div>;
  }
  if (live) {
    const since = startedAt(item) ?? opened.current;
    return <div className="nx-compact is-started" role="status" aria-label="Making room: summarizing earlier messages">
      <span className="nx-compact-line" />
      <span className="nx-compact-body">
        <Glyph live /><b>Making room</b>
        <span>summarizing earlier messages{before ? ` · ${compactTokens(before)} tokens` : ""}</span>
        <span className="nx-compact-time">{elapsedWords(Date.now() - since)}</span>
      </span>
      <span className="nx-compact-line" />
    </div>;
  }
  const measured = before > 0 && after > 0 && after < before;
  const sizes = measured ? `From ${compactTokens(before)} to ${compactTokens(after)} tokens` : before > 0 && !after ? `From ${compactTokens(before)} tokens` : "";
  return <div className={`nx-compact is-completed${fresh ? " is-fresh" : ""}`} role="separator" title={sizes || undefined}
    aria-label={`Earlier messages summarized to make room${measured ? `, ${compactTokens(before)} to ${compactTokens(after)} tokens` : ""}`}>
    <span className="nx-compact-line" />
    <span className="nx-compact-body">
      {fresh && measured ? <span className="nx-compact-meter" aria-hidden="true"><i style={{ "--nx-compact-to": `${Math.max(4, (after / before) * 100)}%` }} /></span> : null}
      <span>Earlier messages summarized</span>
    </span>
    <span className="nx-compact-line" />
  </div>;
}
