import { useId, useState } from "react";
import { ChevronRight, Star } from "lucide-react";

import { CONTEXT_SHORT, contextSummary, missingContext, normalizeContext, recapGroups } from "./nxQuestionContext.js";
import "./nxRecap.css";

/**
 * Where a chat stands, readable in seconds: one lead line, then up to four rows (Changed, Proof, Still open, Waiting on
 * you). Each row is one line; a tap opens its full items, details and the moments they came from. Drawn the same in
 * the Story strip, beside the chat and inside a neyvia-ui card (node type "recap").
 */
export function RecapCard({ lead, rows, onSource, note = "" }) {
  const groups = recapGroups(rows);
  const [open, setOpen] = useState(null);
  const baseId = useId();
  if (!lead && !groups.length) return null;
  return <div className="nx-recap">
    {lead ? <p className="nx-recap-lead">{lead}</p> : null}
    {groups.length ? <ul className="nx-recap-rows">
      {groups.map(group => {
        const expanded = open === group.kind;
        const panel = `${baseId}-${group.kind}`;
        return <li key={group.kind} className={`nx-recap-row is-${group.tone}${expanded ? " is-expanded" : ""}`}>
          <button type="button" className="nx-recap-toggle" aria-expanded={expanded} aria-controls={panel} onClick={() => setOpen(expanded ? null : group.kind)}>
            <span className="nx-recap-kind"><i aria-hidden="true" />{group.label}</span>
            <span className="nx-recap-line">{group.line}</span>
            {group.more > 0 ? <span className="nx-recap-more" aria-label={`${group.more} more`}>+{group.more}</span> : null}
            <ChevronRight className="nx-recap-chev" size={14} aria-hidden="true" />
          </button>
          <div id={panel} className="nx-recap-panel" hidden={!expanded}>
            {expanded ? group.items.map((item, index) => <div key={index} className="nx-recap-item">
              {index > 0 || item.text !== group.line ? <p>{item.text}</p> : null}
              {item.detail ? <p className="nx-recap-detail">{item.detail}</p> : null}
              {onSource && item.sources.length ? <div className="nx-recap-sources">{item.sources.map((id, at) =>
                <button type="button" key={id} onClick={() => onSource(id)}>Open moment{item.sources.length > 1 ? ` ${at + 1}` : ""}</button>)}</div> : null}
            </div>) : null}
          </div>
        </li>;
      })}
    </ul> : null}
    {note ? <small className="nx-recap-note" role="status">{note}</small> : null}
  </div>;
}

/**
 * What Paul needs to decide a question without reading the chat. Visible: why it came up and the recommended choice
 * with its reason. One tap: every option with what it changes, what the answer affects and what nobody has checked.
 * `answersBelow`: the answer rows under it already say what each option does and which one is recommended, so it does not.
 */
export function ContextBlock({ context: raw, derived = false, answersBelow = false }) {
  const context = raw?.why !== undefined && Array.isArray(raw?.options) ? raw : normalizeContext(raw);
  const [full, setFull] = useState(false);
  if (!context) return null;
  const choice = context.recommended?.choice || "";
  const summary = contextSummary(context);
  const options = answersBelow ? [] : context.options;
  const more = options.length || context.affects.length || context.unknown?.length;
  return <div className="nx-qctx" aria-label="Context for this question">
    {context.why ? <p className="nx-qctx-why"><span className="nx-qctx-tag">Why</span>
      {full && context.whyFull ? context.whyFull : context.why}
      {context.whyFull && context.whyFull.length > context.why.length + 4
        ? <button type="button" className="nx-link" onClick={() => setFull(!full)}>{full ? "Less" : "All of it"}</button> : null}
    </p> : null}
    {answersBelow ? null : choice ? <p className="nx-qctx-rec"><Star size={13} aria-hidden="true" /><strong>Recommended: {choice}</strong>
      {context.recommended.why ? <span>{context.recommended.why}</span> : null}</p>
      : <p className="nx-qctx-rec is-none">No recommendation{derived ? ": the agent did not give one, so this is your call." : "."}</p>}
    {more ? <details className="nx-qctx-more">
      <summary><span>{answersBelow ? "What it touches, and what is not checked" : "Options, effects and what's untested"}</span>{summary && !answersBelow ? <small>{summary}</small> : null}</summary>
      {options.length ? <section><h4>Options</h4><ul className="nx-qctx-options">{options.map(item =>
        <li key={item.label} className={item.label.toLowerCase() === choice.toLowerCase() ? "is-recommended" : ""}>
          <strong>{item.label}</strong>{item.effect ? <span>{item.effect}</span> : <span className="is-missing">Effect not stated</span>}
        </li>)}</ul></section> : null}
      {context.affects.length ? <section><h4>Affects</h4><ul>{context.affects.map(text => <li key={text}>{text}</li>)}</ul></section> : null}
      <section><h4>Not checked yet</h4>{context.unknown === null
        ? <p className="is-missing">{derived ? "The agent did not say what is untested." : "Not stated."}</p>
        : context.unknown.length ? <ul>{context.unknown.map(text => <li key={text}>{text}</li>)}</ul> : <p>Nothing: the agent says everything was checked.</p>}
      </section>
    </details> : null}
  </div>;
}

/** Shown on a card that asks Paul something without a complete context: the gap is visible, never silent. */
export function ContextGap({ context }) {
  const gaps = missingContext(context);
  if (!gaps.length) return null;
  const words = gaps.map(gap => CONTEXT_SHORT[gap] || gap);
  return <p className="nx-qctx-gap" role="note" title={gaps.join("; ")}>No context came with this question: {words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words.at(-1)}` : words[0]} missing.</p>;
}
