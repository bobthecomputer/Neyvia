import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { CircleHelp, Pause, Play, Quote, RotateCcw, Send, Sparkles } from "lucide-react";

import "./nxAmplify.css";
import { Button, CloseButton, Icon, local, Segmented, useTick } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { useNx } from "./nxStore.js";
import {
  AUTO_SEND_MS, DEBOUNCE_MS, DEFAULT_MODE, MODES, amplifyPayload, cardPhase, changeLine, composeEdit, fieldsFrom, normalMode,
  openQuestions, receiptLine, secondsLeft, shouldAmplify, wordingChanges, worthShowing,
} from "./nxAmplifyModel.js";

// Rough prompt in, good prompt out (plan 20 C14). The composer's text is checked by the PC
// (prompt_amplify_command) while Paul pauses. Only a real wording fix (a misheard name) or a question
// opens the card on Send; anything else, a pending check or a failed one, sends the words as typed.
// In auto mode the card sends after a short window unless he edits, holds or a question is open.
// Off by default since 10 Nov (nxAmplifyModel.DEFAULT_MODE). Contract: plans/15-handoff.md ## C14.

const newRequestId = prefix => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

export function useAmplifyMode() {
  const [mode, setModeState] = useState(() => normalMode(local.get("amplify.mode", DEFAULT_MODE)));
  useEffect(() => {
    const onChange = event => setModeState(normalMode(event.detail));
    window.addEventListener("nx:amplify-mode", onChange);
    return () => window.removeEventListener("nx:amplify-mode", onChange);
  }, []);
  const setMode = useCallback(next => {
    const value = normalMode(next);
    local.set("amplify.mode", value === DEFAULT_MODE ? null : value);
    window.dispatchEvent(new CustomEvent("nx:amplify-mode", { detail: value }));
  }, []);
  return [mode, setMode];
}

/**
 * The amplification for the composer's current text. `entry` belongs to one exact text;
 * when the text changes the old entry stops counting and a new one is asked for after a pause.
 */
export function useAmplifier({ sessionId, draft, enabled, items, project, mode }) {
  const [entry, setEntry] = useState(null); // {text, requestId, status: pending|ready|error, amplification, error}
  const [open, setOpen] = useState(null); // null | "staged" (Send pressed) | "peek" (opened to look)
  const live = useRef(null);
  const controller = useRef(null);
  const dismissed = useRef(null);
  live.current = entry;
  // Streaming turns change `items` often; read them at request time so the pause timer isn't restarted.
  const context = useRef(null);
  context.current = { items, project, mode };
  const text = String(draft || "").trim();
  const current = entry && entry.text === text ? entry : null;
  const event = useNx(state => state.amplify?.[sessionId]);

  const cancel = useCallback(() => { controller.current?.abort(); controller.current = null; dismissed.current = text; live.current = null; setEntry(null); setOpen(null); }, [text]);

  const request = useCallback(async value => {
    controller.current?.abort();
    const requestController = new AbortController();
    controller.current = requestController;
    dismissed.current = null;
    const requestId = newRequestId("amp");
    live.current = { text: value, requestId, status: "pending", startedAt: Date.now() };
    setEntry(live.current);
    try {
      const result = await callNx("prompt_amplify_command", amplifyPayload({ text: value, requestId, sessionId, ...context.current }), { signal: requestController.signal });
      const amplification = result?.amplification || result;
      if (!amplification?.id) throw new Error("The PC answered without an amplified prompt.");
      if (live.current?.requestId !== requestId) return;
      setEntry({ text: value, requestId, status: "ready", amplification });
      if (sessionId) local.set(`amplify.${sessionId}`, { id: amplification.id, text: value });
    } catch (error) {
      if (live.current?.requestId !== requestId) return;
      setEntry({ text: value, requestId, status: "error", error: { code: error?.code || "", message: error?.message || "The PC service did not answer." } });
    }
  }, [sessionId]);

  useEffect(() => { if (!enabled) { controller.current?.abort(); live.current = null; setEntry(null); setOpen(null); } }, [enabled]);
  useEffect(() => () => controller.current?.abort(), [sessionId]);

  // Another chat: its own draft, its own amplification.
  useEffect(() => { setEntry(null); setOpen(null); }, [sessionId]);

  // Ask once Paul pauses; a new text replaces the old entry.
  useEffect(() => {
    if (!enabled || dismissed.current === text || !shouldAmplify({ mode, message: text })) return undefined;
    if (live.current?.text === text) return undefined;
    const timer = setTimeout(() => void request(text), DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [enabled, mode, text, request]);

  // Typing on closes the card; the next pause asks again.
  useEffect(() => {
    if (entry && entry.text !== text) setOpen(null);
  }, [entry, text]);

  // After a reload, the saved draft finds its amplification again (prompt_amplification_get_command).
  useEffect(() => {
    if (!enabled || !sessionId) return;
    const saved = local.get(`amplify.${sessionId}`, null);
    if (!saved?.id || saved.text !== String(local.get(`draft.${sessionId}`, "")).trim()) return;
    let alive = true;
    callNx("prompt_amplification_get_command", { id: saved.id })
      .then(result => {
        const amplification = result?.amplification;
        if (alive && amplification?.id && !live.current && dismissed.current !== saved.text && amplification.original?.trim() === saved.text) {
          setEntry({ text: saved.text, requestId: amplification.requestId, status: "ready", amplification });
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [enabled, sessionId]);

  // Another device sent or edited this amplification.
  useEffect(() => {
    const ours = live.current?.amplification;
    if (!event || !ours || event.amplificationId !== ours.id) return;
    if (event.type === "prompt.consumed") { setEntry(null); setOpen(null); }
    else if (event.type === "prompt.edited" && event.revision > ours.revision) {
      void callNx("prompt_amplification_get_command", { id: ours.id }).then(result => {
        if (result?.amplification && live.current?.amplification?.id === ours.id) setEntry(row => ({ ...row, amplification: result.amplification }));
      }).catch(() => {});
    }
  }, [event]);

  const stage = useCallback(() => {
    if (!live.current || live.current.text !== text || live.current.status === "error") void request(text);
    setOpen("staged");
  }, [text, request]);

  const reset = useCallback(() => {
    controller.current?.abort(); live.current = null; dismissed.current = text;
    setEntry(null);
    setOpen(null);
    if (sessionId) local.set(`amplify.${sessionId}`, null);
  }, [sessionId]);

  const replace = useCallback(amplification => setEntry(row => (row ? { ...row, amplification } : row)), []);

  return {
    entry: enabled ? current : null,
    // A ready check of exactly these words that changes something or asks something; Send opens the card only then.
    worth: Boolean(enabled && current?.status === "ready" && worthShowing(current.amplification)),
    open: enabled && current ? open : null,
    stage,
    peek: () => setOpen("peek"),
    close: () => setOpen(null),
    retry: () => void request(text),
    reset,
    cancel,
    replace,
  };
}

/** A field that reads as a line of text and grows with its words (CSS only: a hidden copy sets the height). */
function AmpText({ className = "", value, ...rest }) {
  const field = useRef(null);
  useLayoutEffect(() => {
    // Native Obscura can retain initial textarea children without populating
    // its value property. Keep the same controlled value before first paint.
    const text = String(value ?? "");
    if (field.current && field.current.value !== text) field.current.value = text;
  }, [value]);
  return (
    <span className={`nx-amp-grow ${className}`} data-value={value}>
      <textarea ref={field} rows={1} className={`nx-amp-input ${className}`} value={value} {...rest} />
    </span>
  );
}

/**
 * The card. `onSend(amplification)` sends the original message with the amplification's id and
 * revision; `onSendOriginal()` sends the words as typed, without the card.
 */
export function NxAmplifyCard({ amplifier, appName, mode, onModeChange, onSend, onSendOriginal, sending }) {
  const { entry, open } = amplifier;
  const amplification = entry?.status === "ready" ? entry.amplification : null;
  const [fields, setFields] = useState(() => fieldsFrom(amplification));
  const [held, setHeld] = useState(false);
  const [original, setOriginal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [deadline, setDeadline] = useState(0);
  const firing = useRef(false);
  const ownEdit = useRef(""); // the revision Paul's own edit created: the card keeps his fields for it
  const before = useRef(null); // the record as amplified, before any of Paul's edits: what an edit is composed on
  const key = amplification ? `${amplification.id}:${amplification.revision}` : "";

  useEffect(() => {
    if (key && key === ownEdit.current) return;
    before.current = amplification;
    setFields(fieldsFrom(amplification));
    setError("");
    firing.current = false;
    // `key` names the record; the object itself changes identity on every store update.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    setHeld(open === "peek");
    setOriginal(false);
  }, [open, entry?.requestId]);

  const phase = open ? cardPhase({ amplification, fields, mode, held }) : "closed";
  // The window only runs for a card that is on screen: a real fix or question.
  const counting = phase === "count" && !busy && !sending && worthShowing(amplification);
  useTick(counting, 250);

  const send = useCallback(async ({ edited }) => {
    if (!amplification || busy || firing.current) return;
    firing.current = true;
    setBusy(true);
    setError("");
    try {
      let target = amplification;
      const text = edited ? composeEdit(before.current || amplification, fields) : "";
      // A retry after a failed send reuses the revision that already holds this exact edit.
      if (edited && !(amplification.status === "edited" && amplification.agentPrompt === text)) {
        const result = await callNx("prompt_amplification_edit_command", {
          id: amplification.id, revision: amplification.revision, requestId: newRequestId("amp-edit"), text,
        });
        target = { ...(result?.amplification || amplification), learning: result?.learning || result?.amplification?.learning || null };
        ownEdit.current = `${target.id}:${target.revision}`;
        amplifier.replace(target);
      }
      await onSend(target);
    } catch (failure) {
      firing.current = false;
      setError(failure?.code === "stale_amplification"
        ? "This prompt changed on another device. Close the card and send again."
        : failure?.message || "The PC service did not answer.");
    } finally {
      setBusy(false);
    }
  }, [amplification, amplifier, busy, fields, onSend]);

  // One timer per window: it starts when the card starts counting and is cleared by Hold, an edit,
  // a question, closing or sending. The seconds shown are display only.
  const sendRef = useRef(send);
  sendRef.current = send;
  useEffect(() => {
    if (!counting) { setDeadline(0); return undefined; }
    setDeadline(Date.now() + AUTO_SEND_MS);
    const timer = setTimeout(() => void sendRef.current({ edited: false }), AUTO_SEND_MS);
    return () => clearTimeout(timer);
  }, [counting, key]);

  if (!entry) return null;
  const update = patch => setFields(current => ({ ...current, ...patch }));
  const waiting = busy || sending;

  // Nothing to fix, still checking, or the check failed: no card at all. The words go as typed.
  if (!amplification || !worthShowing(amplification)) return null;

  if (!open) {
    // Collapsed: one quiet line naming the actual fix, so the card never jumps in on Send.
    const line = changeLine(amplification);
    return (
      <div className="nx-amp-peek-wrap"><button type="button" className="nx-amp-peek" onClick={amplifier.peek} aria-expanded={false}
        aria-label={`Wording fix: ${line}`}>
        <Icon as={Sparkles} size={13} />
        <span className="nx-amp-peek-text">{line}</span>
        <DisclosureIcon open={false} />
      </button><CloseButton size="sm" label="Keep my wording" onClick={amplifier.cancel} /></div>
    );
  }

  const questions = (amplification.questions || []).map(row => (typeof row === "string" ? row : row?.text || "")).filter(Boolean);
  const unanswered = openQuestions(amplification, fields);
  const changes = wordingChanges(amplification);
  const receipt = receiptLine(amplification);
  const left = deadline ? secondsLeft(deadline) : Math.round(AUTO_SEND_MS / 1000);  // the first frame, before the clock starts

  return (
    <section className={`nx-amp is-open is-${phase}`} aria-label="Rewritten prompt"
      onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); if (phase === "count") setHeld(true); else amplifier.close(); } }}>
      <div className="nx-amp-head">
        <Icon as={Sparkles} size={14} className="nx-amp-glyph" />
        <span className="nx-amp-title">Wording fix for {appName}</span>
        {receipt ? <span className="nx-amp-receipt" title="Route and time the PC took">{receipt}</span> : null}
        <Button size="sm" icon={Quote} aria-pressed={original} onClick={() => setOriginal(on => !on)}>Original</Button>
        <CloseButton size="sm" label="Close without sending" onClick={amplifier.close} />
      </div>

      {original ? <blockquote className="nx-amp-original">{amplification.original}</blockquote> : null}

      <div className="nx-amp-body nx-scroll" onFocus={event => { if (event.target.matches("textarea, input")) setHeld(true); }}>
        {changes.length ? (
          <div className="nx-amp-group">
            <span className="nx-amp-label">Fixes</span>
            <ul className="nx-amp-list">
              {changes.map((change, index) => (
                <li key={index} className="nx-amp-item"><span className="nx-amp-mark is-check" aria-hidden="true" />
                  <span>"{change.before}" → "{change.after}"</span></li>
              ))}
            </ul>
          </div>
        ) : null}
        {questions.map((question, index) => (
          <label key={index} className="nx-amp-group is-question">
            <span className="nx-amp-label"><Icon as={CircleHelp} size={12} /> Question</span>
            <span className="nx-amp-ask">{question}</span>
            <AmpText className="is-answer" value={fields.answers[index] || ""} disabled={waiting} placeholder="Your answer"
              onChange={event => update({ answers: fields.answers.map((row, at) => (at === index ? event.target.value : row)) })} />
          </label>
        ))}
        {changes.length ? (
          <div className="nx-amp-group">
            <span className="nx-amp-label">What {appName} gets</span>
            <blockquote className="nx-amp-original">{amplification.agentPrompt}</blockquote>
          </div>
        ) : null}
      </div>

      {error ? <p className="nx-amp-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}

      <div className="nx-amp-foot">
        {phase === "count" ? (
          <>
            <span className="nx-amp-clock" aria-hidden="true"><span key={deadline} className="nx-amp-clock-fill" style={{ "--amp-ms": `${AUTO_SEND_MS}ms` }} /></span>
            <span className="nx-amp-status" role="status">{waiting ? "Sending…" : `Sends in ${left} s`}</span>
            <Button size="sm" icon={Pause} disabled={waiting} onClick={() => setHeld(true)}>Hold</Button>
          </>
        ) : (
          <span className="nx-amp-status" role="status">
            {phase === "ask" ? (unanswered.length > 1 ? `Answer the ${unanswered.length} questions to send` : "Answer the question to send") : phase === "edited" ? "Edited. Sends when you choose." : waiting ? "Sending…" : "Waiting for you"}
          </span>
        )}
        {phase === "review" && mode === "auto" && held ? (
          <Button size="sm" icon={Play} disabled={waiting} onClick={() => setHeld(false)}>Resume</Button>
        ) : null}
        {phase === "edited" ? (
          <Button size="sm" icon={RotateCcw} disabled={waiting} onClick={() => setFields(fieldsFrom(amplification))}>Undo edits</Button>
        ) : null}
        <Button size="sm" variant="primary" icon={Send} disabled={waiting || unanswered.length > 0}
          onClick={() => void send({ edited: phase === "edited" })}>
          {phase === "edited" ? "Send edited" : "Send now"}
        </Button>
      </div>
      <div className="nx-amp-mode">
        <Segmented size="sm" label="When the prompt is ready" value={mode} options={MODES.filter(row => row.value !== "off")} onChange={onModeChange} />
        <button type="button" className="nx-amp-link" disabled={waiting} onClick={onSendOriginal}>Send as typed</button>
      </div>
    </section>
  );
}
