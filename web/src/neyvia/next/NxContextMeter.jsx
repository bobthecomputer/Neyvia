// What fills the context window, drawn three ways from one model (nxChatCardsModel.contextMeter):
//   ContextArcs  the composer's 18 px ring: one arc per reported part, a gap between parts, free space as the
//                track, a notch where the app summarises older messages
//   ContextBar   the same parts as a stacked bar with a legend (tokens and percent per row)
//   SpendBar     a turn's accumulated spend. A different meter on purpose: spend adds up across requests and can
//                exceed the window, so it never shares a bar or a ring with the context in use now.
import { shortTokens } from "./nxChatCardsModel.js";
import "./nxContextMeter.css";

const GAP = 2.6; // percent of the circumference between two arcs (about 1.1 px at 18 px)

/** The ring's arcs, in pathLength units (0-100), starting at twelve o'clock. */
export function ringArcs(meter) {
  if (!meter?.known || !(meter.ratio > 0)) return [];
  const parts = meter.parts.length ? meter.parts : [{ id: "used", tone: 1, ratio: meter.ratio }];
  let start = 0;
  return parts.map((part, index) => {
    const length = part.ratio * 100;
    const gap = parts.length > 1 && index < parts.length - 1 ? GAP : 0;
    const arc = { id: part.id, tone: part.tone, start, length: Math.max(0.9, length - gap) };
    start += length;
    return arc;
  });
}

export function ContextArcs({ meter, size = 18, compacting = false }) {
  const arcs = ringArcs(meter);
  const notch = meter?.triggerRatio != null ? meter.triggerRatio * 2 * Math.PI - Math.PI / 2 : null;
  return (
    <svg className={`nx-ctx-ring is-${meter?.level || "none"}${meter && !meter.known ? " is-unknown" : ""}${compacting ? " is-compacting" : ""}`}
      width={size} height={size} viewBox="0 0 18 18" aria-hidden="true" focusable="false">
      <circle cx="9" cy="9" r="7" pathLength="100" className="nx-ctx-track" />
      {meter?.level === "full" ? <circle cx="9" cy="9" r="8.5" className="nx-ctx-full" /> : null}
      {arcs.map(arc => (
        <circle key={arc.id} cx="9" cy="9" r="7" pathLength="100" className={`nx-ctx-arc nx-part-${arc.tone}`}
          strokeDasharray={`${arc.length} ${100 - arc.length}`} strokeDashoffset={-arc.start} transform="rotate(-90 9 9)" />
      ))}
      {notch != null ? <line className="nx-ctx-notch" x1={9 + 4.6 * Math.cos(notch)} y1={9 + 4.6 * Math.sin(notch)}
        x2={9 + 8.9 * Math.cos(notch)} y2={9 + 8.9 * Math.sin(notch)} /> : null}
    </svg>
  );
}

function Legend({ rows, of }) {
  return (
    <ul className="nx-ctx-legend" aria-label={of}>
      {rows.map(row => (
        <li key={row.id} title={row.hint}>
          <i className={row.id === "free" ? "nx-ctx-swatch is-free" : `nx-ctx-swatch nx-part-${row.tone}`} aria-hidden="true" />
          <span className="nx-ctx-name">{row.label}{row.estimated ? <small> · estimate</small> : null}</span>
          <span className="nx-ctx-num">{row.estimated ? "≈" : ""}{shortTokens(row.tokens)}</span>
          <span className="nx-ctx-pct">{row.percent}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * The parts of what is in context now, as a stacked bar over the window (free space is the track) with a legend.
 * With an unknown window the bar spans what is in context and says so. `parts` overrides meter.parts (the second split).
 */
export function ContextBar({ meter, parts = meter?.parts, title, compact = false, secondary = false }) {
  if (!meter) return null;
  const known = meter.known;
  const shown = parts?.length ? parts : [];
  const bar = shown.length ? shown : [{ id: "used", tone: 1, ratio: meter.ratio, share: 1 }];
  const width = part => `${(known ? part.ratio : part.share) * 100}%`;
  const rows = [...shown, ...(known && meter.free && shown.length ? [{ id: "free", label: "Free space", tokens: meter.free.tokens, percent: meter.free.percent }] : [])];
  return (
    <div className={`nx-ctx-bar-block is-${meter.level}${secondary ? " is-secondary" : ""}`}>
      {title ? <h4>{title}</h4> : null}
      {known || shown.length ? <div className="nx-ctx-bar" role="img" aria-label={`${title || "In context now"}: ${shown.length ? shown.map(part => `${part.label} ${shortTokens(part.tokens)} tokens, ${part.percent}`).join("; ") : meter.unsplit}${known && meter.free ? `; free ${meter.free.percent}` : ""}`}>
        {bar.map(part => <i key={part.id} className={`nx-part-${part.tone}`} style={{ width: width(part) }} />)}
        {known && meter.triggerRatio != null ? <b className="nx-ctx-bar-notch" style={{ left: `${meter.triggerRatio * 100}%` }} title="Where older messages get summarised" /> : null}
      </div> : null}
      {!known && shown.length ? <p className="nx-ctx-note">The window size is not known, so the bar shows shares of what is in context.</p> : null}
      {secondary ? <p className="nx-ctx-note">Striped: the same tokens split another way. The ring shows the solid split.</p> : null}
      {!compact && shown.length ? <Legend rows={rows} of={title || "In context now"} /> : null}
      {!shown.length ? <p className="nx-ctx-note">{meter.unsplit}.</p> : null}
    </div>
  );
}

/** A turn's accumulated spend (nxTurnSummary.turnUsage): its own meter, never the context ring or bar. */
export function SpendBar({ spent }) {
  if (!spent) return null;
  const parts = spent.split ? [
    { id: "cached", label: "Re-read from cache", tone: 3, tokens: spent.cache },
    { id: "cache_write", label: "Written to cache", tone: 2, tokens: spent.write },
    { id: "fresh", label: "Read fresh", tone: 1, tokens: spent.fresh },
    { id: "output", label: "Written out", tone: 4, tokens: spent.output },
  ].filter(part => part.tokens > 0).map(part => ({ ...part, share: part.tokens / spent.total,
    percent: part.tokens / spent.total < 0.01 ? "<1%" : `${Math.round(part.tokens / spent.total * 100)}%` })) : [];
  return (
    <div className="nx-spend-block is-secondary">
      <h4>This turn's spend <small>adds up across requests</small></h4>
      {parts.length ? <>
        <div className="nx-spend-bar" role="img" aria-label={`This turn's spend: ${parts.map(part => `${part.label} ${shortTokens(part.tokens)} tokens, ${part.percent}`).join("; ")}`}>
          {parts.map(part => <i key={part.id} className={`nx-part-${part.tone}`} style={{ width: `${part.share * 100}%` }} />)}
        </div>
        <Legend rows={parts} of="This turn's spend" />
      </> : <p className="nx-ctx-note">The app did not report how this turn's tokens split.</p>}
    </div>
  );
}
