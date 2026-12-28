import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useRef, useState } from "react";
import { ThumbsDown, ThumbsUp } from "lucide-react";

import { DictationGhost, DictationStrip, MicButton, useTextareaDictation } from "./NxDictation.jsx";
import { Button, IconButton, Segmented } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { setFeedback, useNx } from "./nxStore.js";
import { MAX_REASON, VERDICTS, lessonSummary, submitPayload, verdictLabel } from "./nxFeedbackModel.js";
import "./nxFeedback.css";

const BAD = VERDICTS.filter(row => row.id !== "good").map(row => ({ value: row.id, label: row.label }));
/** Words not saved yet, by run: the thread goes away when another chat is opened, and they must not go with it. */
const unsaved = new Map();
const newRequestId = () => `fb-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

/**
 * Two thumbs on an answer's finished line. Up saves at once; down asks Not quite or Wrong, with an optional typed or
 * dictated reason. A thumb already given opens its reason again. The backend turns the reason into quarantined
 * lessons (plans/15-handoff.md ## C9); this only saves and shows state.
 */
export function NxTaskFeedback({ sessionId, run }) {
  const saved = useNx(state => state.feedback[run.runId]);
  const known = (saved?.verdict ? saved : run.feedback)?.verdict || "";
  const [choice, setChoice] = useState(() => unsaved.get(run.runId)?.choice || ""); // the verdict whose reason box is open
  const [reason, setReason] = useState(() => unsaved.get(run.runId)?.reason || "");
  const [status, setStatus] = useState({ busy: false, error: "" });
  const dictated = useRef(Boolean(unsaved.get(run.runId)?.dictated));
  const inputRef = useRef(null);
  const boxRef = useRef(null);
  const dictation = useTextareaDictation({ inputRef, setText: setReason, containerRef: boxRef, kind: "feedback", onSend: () => void send(choice, true) });
  const open = Boolean(choice);
  const wasOpen = useRef(open); // a box that comes back with the chat does not take the cursor

  useEffect(() => {
    if (["starting", "listening"].includes(dictation.state.status)) dictated.current = true;
  }, [dictation.state.status]);
  useEffect(() => {
    if (open && !wasOpen.current) requestAnimationFrame(() => inputRef.current?.focus());
    wasOpen.current = open;
  }, [open]);
  useEffect(() => {
    if (open) unsaved.set(run.runId, { choice, reason, dictated: dictated.current });
    else unsaved.delete(run.runId);
  }, [run.runId, open, choice, reason]);

  async function send(verdict, withReason) {
    if (!verdict || status.busy) return;
    setStatus({ busy: true, error: "" });
    try {
      const result = await callNx("task_feedback_submit_command", submitPayload({
        run, sessionId, verdict, reason: withReason ? reason : "", reasonSource: dictated.current ? "dictated" : "typed", requestId: newRequestId(),
      }));
      const lessons = Object.fromEntries((result?.lessons || []).map(row => [row.id, { state: row.state, title: row.title || "" }]));
      setFeedback(run.runId, { verdict, at: result?.feedback?.at || new Date().toISOString(), reason: withReason ? reason.trim() : "", lessons });
      close();
      setStatus({ busy: false, error: "" });
    } catch (error) {
      setStatus({ busy: false, error: error?.message || "The PC service did not answer." });
    }
  }

  function close() {
    if (dictation.busy) dictation.cancel(); // the box goes, so the microphone goes too
    setChoice("");
    setReason("");
    dictated.current = false;
  }

  function press(good) {
    if (open) return close();
    if (known && good === (known === "good")) { setReason(saved?.reason || ""); setChoice(known); }
    else if (good) void send("good", false);
    else setChoice("not_quite");
  }

  const learned = lessonSummary(saved?.lessons);
  const said = `You rated this ${verdictLabel(known).toLowerCase()}${learned ? `, ${learned}` : ""}. Press to change it`;
  return (
    <>
      <div className="nx-rate" role="group" aria-label="Rate this answer">
        <IconButton size="sm" icon={ThumbsUp} label={known === "good" ? said : "Good answer"} active={known === "good"} disabled={status.busy} onClick={() => press(true)} />
        <IconButton size="sm" icon={ThumbsDown} label={known && known !== "good" ? said : "Something is off"} active={Boolean(known) && known !== "good"} aria-expanded={open && choice !== "good"}
          disabled={status.busy} onClick={() => press(false)} />
      </div>
      {open ? (
        <section className="nx-rate-why" ref={boxRef} aria-label="What was wrong with this answer"
          onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); } }}>
          <div className="nx-rate-why-field">
            <textarea ref={inputRef} rows={2} maxLength={MAX_REASON} value={reason} aria-label="What should change (optional)"
              placeholder="What should change? Optional" onChange={event => setReason(event.target.value)}
              onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void send(choice, true); } }} />
            <DictationGhost dictation={dictation} />
            <MicButton dictation={dictation} size={28} />
          </div>
          <DictationStrip dictation={dictation} />
          <div className="nx-rate-why-foot">
            {choice === "good" ? <span>Rated good</span> : <Segmented label="How far off" value={choice} options={BAD} onChange={setChoice} />}
            <Button size="sm" disabled={status.busy} onClick={close}>Cancel</Button>
            <Button size="sm" variant="outline" disabled={status.busy} onClick={() => void send(choice, true)}>{status.busy ? "Saving\u2026" : "Save rating"}</Button>
          </div>
        </section>
      ) : null}
      {status.error ? <p className="nx-rate-error" role="alert">Couldn't save the rating. <ErrorNotice error={status.error} /></p> : null}
    </>
  );
}
