import { useEffect, useState } from "react";
import { RotateCcw } from "lucide-react";

import { Button } from "./nxPrimitives.jsx";
import "./nxPaneLoading.css";

// One loading state for every screen: a quiet sketch shaped like what is coming, and one line of words saying what.
// It stays invisible for the first 160 ms, so a fast screen never flashes. After 6 s it says the PC is busy and, when
// the screen can ask again, offers Try again. The chat thread's own "Still opening this chat…" works the same way.
const SLOW_MS = 6000;

// Each shape is a list of bars: [width %, height px, gap-before px]. Rows lead with a round mark, like a list of chats.
const SHAPES = {
  page: [[34, 18, 0], [92, 10, 22], [86, 10, 10], [64, 10, 10], [78, 10, 28], [52, 10, 10]],
  form: [[28, 16, 0], [40, 9, 24], [100, 30, 8], [36, 9, 20], [100, 30, 8], [44, 9, 20], [100, 30, 8]],
  rows: [[30, 14, 0], ...Array.from({ length: 6 }, () => ["row"])],
  board: [[30, 16, 0], ["cards"]],
  frame: [[100, 30, 0], ["fill"]],
};

function Sketch({ shape }) {
  const bars = SHAPES[shape] || SHAPES.page;
  return <div className="nx-pl-sketch" aria-hidden="true">{bars.map((bar, index) => {
    if (bar[0] === "row") return <span key={index} className="nx-pl-row"><i className="is-mark" /><i style={{ width: `${48 + ((index * 17) % 36)}%` }} /></span>;
    if (bar[0] === "cards") return <span key={index} className="nx-pl-cards"><i /><i /><i /></span>;
    if (bar[0] === "fill") return <i key={index} className="nx-pl-fill" />;
    const [width, height, gap] = bar;
    return <i key={index} style={{ width: `${width}%`, height, marginTop: gap }} />;
  })}</div>;
}

/**
 * `what` names the destination in a sentence ("Settings", "the browser"). `shape` is page, form, rows, board or frame.
 * `onRetry`, when the screen can ask the PC again, appears with the slow line.
 */
export function PaneLoading({ what, shape = "page", onRetry, className = "", compact = false }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, []);
  return <div className={`nx-pl is-${shape}${compact ? " is-compact" : ""}${slow ? " is-slow" : ""} ${className}`} role="status" aria-live="polite" aria-busy="true">
    <p className="nx-pl-words">
      <span>{slow ? `Still opening ${what}` : `Opening ${what}`}<span className="nx-pl-dots" aria-hidden="true" /></span>
      {slow ? <small>Your PC is busy, so this takes longer. Neyvia keeps asking.</small> : null}
      {slow && onRetry ? <Button size="sm" icon={RotateCcw} onClick={onRetry}>Try again</Button> : null}
    </p>
    <Sketch shape={shape} />
  </div>;
}
