import { useRef, useState } from "react";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { Button, useFocusTrap } from "./nxPrimitives.jsx";
import { messageOverviewAgent, stopOverviewAgent } from "./nxAgentsOverviewApi.js";
import { os } from "./nxOsStore.js";
import "./nxAgentAction.css";

/** Write to a chat, or stop it, without opening it. */
export function AgentAction({ action, onClose, onDone }) {
  const dialog = useRef(null);
  useFocusTrap(dialog, true);
  const [text, setText] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const stop = action.kind === "stop";
  const all = action.kind === "stop-all";
  const [left, setLeft] = useState(action.rows || []); // after a refusal, Stop again asks only the ones still running
  const submit = async event => {
    event?.preventDefault(); setBusy(true); setError("");
    if (all) {
      // Each one is asked to stop at once; the ones that refuse are named, the rest are stopping.
      const answers = await Promise.allSettled(left.map(row => stopOverviewAgent(row.actions.stop)));
      const refused = left.filter((row, index) => answers[index].status === "rejected" || answers[index].value?.ok === false || answers[index].value?.result?.ok === false);
      setBusy(false);
      if (refused.length) {
        const why = answers.find(answer => answer.status === "rejected")?.reason?.message || "";
        setLeft(refused); setError(`${refused.length === 1 ? "This one" : `${refused.length} of them`} did not stop: ${refused.map(row => row.title).join(", ")}.${why ? ` ${why}` : ""}`); return;
      }
      os.notify({ level: "success", message: left.length === 1 ? "Stopping" : `Stopping all ${left.length}` }); onDone();
      return;
    }
    try {
      const reply = stop ? await stopOverviewAgent(action.row.actions.stop) : await messageOverviewAgent(action.row, text.trim());
      if (reply?.ok === false || reply?.result?.ok === false) throw new Error(reply.error || reply.result?.error || (stop ? "It did not stop" : "It was not sent"));
      os.notify({ level: "success", message: stop ? "Stopping" : "Sent" }); onDone();
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  };
  return <div className="nx-am-action-scrim" onKeyDown={event => { if (event.key === "Escape" && !busy) onClose(); }}>
    {all ? <div ref={dialog} className="nx-am-action">
      <Confirm bare question={left.length === 1 ? `Stop ${left[0].title}?` : `Stop all ${left.length} that run?`} yes={error ? "Try again" : left.length === 1 ? "Stop it" : "Stop them all"} keep={left.length === 1 ? "Let it work" : "Let them work"} busy={busy} error={error} onYes={() => void submit()} onKeep={onClose}>
        {left.length > 1 ? `${left.slice(0, 3).map(row => row.title).join(", ")}${left.length > 3 ? ` and ${left.length - 3} more` : ""}. ` : ""}{left.length === 1 ? "It stops now. Its files and what it already did are kept." : "They stop now. Their files and what they already did are kept."}</Confirm>
    </div> : stop ? <div ref={dialog} className="nx-am-action">
      <Confirm bare question={`Stop ${action.row.title}?`} yes="Stop it" keep="Let it work" busy={busy} error={error} onYes={() => void submit()} onKeep={onClose}>It stops now. Its files and what it already did are kept.</Confirm>
    </div> : <form ref={dialog} className="nx-am-action" data-nx-tour="message-agent" role="dialog" aria-modal="true" aria-labelledby="nx-am-action-title" onSubmit={submit}>
      <h3 id="nx-am-action-title">Reply to {action.row.title}</h3>
      <p>It reads this at its next step.</p>
      <textarea className="nx-input" autoFocus rows={3} aria-label="Your message" value={text} onChange={e => setText(e.target.value)} />
      {error ? <p role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      <footer><Button size="sm" disabled={busy} onClick={onClose}>Cancel</Button>
        <Button size="sm" variant="primary" type="submit" disabled={busy || !text.trim()}>{busy ? "One moment" : "Send"}</Button></footer>
    </form>}
  </div>;
}
