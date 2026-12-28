import { useRef, useState } from "react";
import { Compass, CornerDownLeft } from "lucide-react";
import { Button, Icon, Popover } from "./nxPrimitives.jsx";
import { correctionText, needsOf } from "./nxNeedsModel.js";
import { isRunActive, sendMessage, steerRun, useNx } from "./nxStore.js";
import { noticeWords } from "./nxErrorModel.js";
import "./nxNeedsChips.css";

/** Plan 41 R4: what the agent said it needs this turn, as small chips at the top of the turn. Tapping one shows how
 *  Neyvia read it and lets Paul say what he meant; the correction reaches the model mid-turn, or as the next message
 *  once the turn has ended. */
export function NxNeedsChips({ item, sessionId }) {
  const needs = needsOf(item);
  if (!needs.length) return null;
  return (
    <div className="nx-needs" role="group" aria-label="What the agent said it needs for this turn" data-item-id={item.id}>
      <span className="nx-needs-label"><Icon as={Compass} size={12} />Needs</span>
      {needs.map(row => <NeedChip key={row.need} row={row} sessionId={sessionId} />)}
    </div>
  );
}

function NeedChip({ row, sessionId }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [meant, setMeant] = useState("");
  const [state, setState] = useState({ busy: false, error: "", sent: false });
  const active = useNx(s => isRunActive(s.runs[sessionId]));

  const send = async event => {
    event.preventDefault();
    if (!meant.trim() || !sessionId) return;
    setState({ busy: true, error: "", sent: false });
    try {
      const text = correctionText(row.need, meant);
      if (active) await steerRun(sessionId, text);
      else await sendMessage(sessionId, text);
      setState({ busy: false, error: "", sent: true });
      setOpen(false);
    } catch (error) {
      setState({ busy: false, error: String(error?.message || error), sent: false });
    }
  };

  return (
    <>
      <button ref={anchor} type="button" className={`nx-need-chip${state.sent ? " is-corrected" : ""}`} title={row.need}
        aria-expanded={open} aria-haspopup="dialog" aria-label={`Need: ${row.need}. Tap to see how Neyvia read it or correct it`}
        onClick={() => setOpen(value => !value)}>
        {row.word}
      </button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} width={340} placement="bottom-start" label="This need">
        <form className="nx-need-pop" onSubmit={send}>
          <p className="nx-need-said">“{row.need}”</p>
          {row.matches.length ? (
            <>
              <p className="nx-need-caption">Neyvia pointed the agent to</p>
              <ul className="nx-need-matches">
                {row.matches.map(match => <li key={match.id}><code>{match.id.split(":").slice(1).join(":")}</code> {match.line.split(" Not this one:")[0]}</li>)}
              </ul>
            </>
          ) : <p className="nx-need-caption">Nothing matched this need, so the agent looks for a tool itself.</p>}
          <label className="nx-need-caption" htmlFor={`need-${row.need}`}>Not right? Say what you meant</label>
          <input id={`need-${row.need}`} data-autofocus className="nx-need-input" value={meant} maxLength={300}
            placeholder={row.word === "research" ? "e.g. just a quick search" : "e.g. ask me with buttons"}
            onChange={event => setMeant(event.target.value)} />
          {state.error ? <p className="nx-need-error" role="alert">{noticeWords(state.error)}</p> : null}
          <div className="nx-need-actions">
            <span className="nx-need-hint">{active ? "Goes to the agent now, mid-turn." : "Sent as your next message."}</span>
            <Button type="submit" size="sm" variant="primary" icon={CornerDownLeft} loading={state.busy} disabled={!meant.trim()}>Correct</Button>
          </div>
        </form>
      </Popover>
    </>
  );
}
