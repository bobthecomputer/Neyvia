import { useId } from "react";
import "./nxPendingCard.css";

/** One answer to a question: its number when a key picks it, its name, what it does and why it is the recommended one. The same row on approvals,
 * questions and the decision cards an agent draws, so every choice reads alike. */
export function AnswerRow({ number = 0, label, effect = "", because = "", recommended = false, on = false, disabled = false, several = false, ringed = true, onPick }) {
  const id = useId();
  return <button type="button" className={`nx-option${on ? " is-on" : ""}${recommended && ringed ? " is-first" : ""}`} aria-pressed={on} disabled={disabled} onClick={onPick}
    aria-labelledby={`${id}n`} aria-describedby={recommended || effect || because ? `${recommended ? `${id}r ` : ""}${effect || because ? `${id}e` : ""}`.trim() : undefined}>
    {several ? <span className={`nx-answer-key nx-answer-tick${on ? "" : " is-empty"}`} aria-hidden="true">✓</span> : null}
    {number ? <kbd className="nx-answer-key" aria-hidden="true">{number}</kbd> : null}
    <strong id={`${id}n`}>{label}</strong>{recommended ? <em id={`${id}r`}>Recommended</em> : null}
    {effect || because ? <small id={`${id}e`}>{effect}{because ? <span>Why: {because}</span> : null}</small> : null}
  </button>;
}
