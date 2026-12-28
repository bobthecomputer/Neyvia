import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { Headphones, Square } from "lucide-react";

import "./nxTalk.css";
import { readEngineStatus as readStatus, waitForEngine as waitReady } from "./nxDictationEngine.js";
import { startDictation } from "./nxDictation.js";
import { applySegments } from "./nxDictationEdit.js";
import { keepTake } from "./nxDictationVault.js";
import { getNx, isRunActive } from "./nxStore.js";
import { Button, CloseButton, Icon, local } from "./nxPrimitives.jsx";
import { putInComposer } from "./nxComposerDrafts.js";
import { notSetUpWords, setUpSpeech } from "./nxSpeechSetup.js";
import { createPauseDetector, fetchSpokenReply, finishedReply, heardIntent, lastSeq, recordRound } from "./nxTalk.js";

// Talk mode: press Talk once, then just talk. When you pause, what you said is sent to this chat; the agent's reply
// is read aloud by this PC's own voice, then Neyvia listens again. Say "stop" or press Stop to end. The microphone is
// closed while the reply is spoken, so the voice never hears itself. Off: localStorage nx.talk.off = "1".

const WAIT_REPLY_MS = 15 * 60 * 1000;
const PHASE_TEXT = {
  listening: "Listening. Talk when you're ready; a pause sends it.",
  hearing: "Hearing you…",
  writing: "Writing what you said…",
  sending: "Sending…",
  waiting: "Waiting for the reply…",
  speaking: "Reading the reply aloud. Tap Skip to talk now.",
};

export function talkModeAllowed() {
  try { return localStorage.getItem("nx.talk.off") !== "1"; } catch { return true; }
}

export function useTalkMode({ sessionId }) {
  const [phase, setPhase] = useState("off");
  const [heard, setHeard] = useState("");
  const [note, setNote] = useState("");
  const live = useRef({ on: false });
  const session = useRef(sessionId);

  const clearRound = () => {
    const current = live.current;
    // An error keeps what was said on this device, where the chat's box offers it; a silent round leaves nothing.
    current.capture?.cancel({ drop: !current.round?.speechAt });
    current.capture = null;
    clearInterval(current.poll);
    current.poll = null;
    if (current.audio) { current.audio.onended = null; current.audio.pause(); URL.revokeObjectURL(current.audio.src); current.audio = null; }
  };

  const stop = useCallback((message = "") => {
    live.current.on = false;
    clearRound();
    setPhase("off");
    setHeard("");
    setNote(message);
  }, []);

  const listen = useCallback(() => {
    const current = live.current;
    if (!current.on) return;
    clearRound();
    const round = current.round = { sessionId: session.current, listenAt: performance.now() };
    const detector = createPauseDetector();
    setPhase("listening");
    setHeard("");
    const status = readStatus({ fresh: true, start: true });
    const capture = startDictation({
      status, waitReady, take: keepTake(),
      wakeEngine: () => void readStatus({ start: true }),
      onUnavailable: state => stop(state?.state === "missing"
        ? <span className="nx-talk-setup">{notSetUpWords(state)} <Button size="sm" variant="outline" onClick={() => void setUpSpeech()}>Set up speech</Button></span>
        : state?.error ? `The speech engine isn't available: ${state.error}` : "The speech engine isn't available on this PC, so Talk stopped."),
      onState: state => {
        if (state.status === "error" && live.current.capture === capture) stop(state.message || "Listening stopped.");
      },
      onLevel: level => {
        if (live.current.capture !== capture) return;
        const now = performance.now();
        const event = detector.push(level, now);
        if (event === "speech") { round.speechAt = detector.speechStartedAt; setPhase("hearing"); }
        if (event === "ended") {
          round.speechEndAt = now;
          round.speechMs = Math.round(now - detector.speechStartedAt);
          setPhase("writing");
          void capture.stop();
        }
      },
      onPartial: answer => { if (live.current.capture === capture) setHeard(`${answer.stable || ""} ${answer.provisional || ""}`.trim()); },
      onFinal: (final, info) => { if (live.current.capture === capture) void heardSpeech(final, info, round); },
      log: () => {},
    });
    current.capture = capture;
  }, [stop]);

  const speakReply = useCallback(async (reply, round) => {
    const current = live.current;
    round.replyAt = performance.now();
    round.replyItem = reply.id;
    setPhase("speaking");
    let spoken;
    try {
      spoken = await fetchSpokenReply(reply.text);
    } catch (error) {
      if (!live.current.on) return;
      setNote(<ErrorNotice error={`${error.message} The reply is in the chat.`} />);
      listen();
      return;
    }
    if (!live.current.on || current.round !== round) { URL.revokeObjectURL(spoken.url); return; }
    const audio = new Audio(spoken.url);
    current.audio = audio;
    round.voice = spoken.info;
    const finished = interrupted => {
      if (current.audio !== audio) return;
      round.endedAt = performance.now();
      const row = {
        sessionId: round.sessionId, heardText: round.heardText, speechMs: round.speechMs,
        speechEndToWordsMs: Math.round(round.wordsAt - round.speechEndAt), wordsToSentMs: Math.round(round.sentAt - round.wordsAt),
        sentToReplyMs: Math.round(round.replyAt - round.sentAt), replyToVoiceMs: Math.round(round.playingAt - round.replyAt),
        voiceMs: Math.round((audio.duration || 0) * 1000), roundMs: Math.round(round.endedAt - round.speechAt),
        engine: round.engine, device: round.device, interrupted, replyItem: round.replyItem,
      };
      void recordRound(row);
      listen();
    };
    audio.onended = () => finished(false);
    audio.onplaying = () => { if (!round.playingAt) round.playingAt = performance.now(); };
    current.skip = () => finished(true);
    try {
      await audio.play();
    } catch {
      setNote(<ErrorNotice error={"This browser blocked the spoken reply. Press Talk again to allow sound."} />);
      finished(true);
    }
  }, [listen]);

  const heardSpeech = useCallback(async (final, info, round) => {
    const current = live.current;
    round.wordsAt = performance.now();
    round.engine = info?.engine || final.engine;
    round.device = info?.device || final.device;
    const text = final.segments?.length ? applySegments("", 0, final.segments).value : final.text;
    const intent = heardIntent(text, final.segments);
    if (intent.kind === "stop") { stop("Talk ended: you said stop."); return; }
    if (intent.kind === "ignore") { listen(); return; }
    if (info?.cut) {  // half a sentence is never sent by itself
      const kept = putInComposer(local, round.sessionId, intent.text);
      stop(kept ? "The microphone was disconnected. What you said until then is in the message box."
        : "The microphone was disconnected. Copy these words before leaving. " + intent.text);
      return;
    }
    round.heardText = intent.text;
    setHeard(intent.text);
    setPhase("sending");
    const id = round.sessionId;
    const before = lastSeq(getNx().threads[id]?.items || []);
    const detail = { sessionId: id, text: intent.text, send: true };
    window.dispatchEvent(new CustomEvent("nx:compose", { detail }));
    if (detail.handled !== "sent") {
      const kept = detail.handled === "drafted" || putInComposer(local, id, intent.text);
      stop(kept ? "This chat can't take a message right now. What you said is in its message box."
        : "The draft could not be saved. Copy these words before leaving. " + intent.text);
      return;
    }
    const outcome = await detail.outcome;
    if (!current.on || current.round !== round) return;
    if (outcome && outcome.ok === false) { stop(outcome.message || "The message wasn't sent; it is in the chat's box."); return; }
    round.sentAt = performance.now();
    setPhase("waiting");
    const deadline = Date.now() + WAIT_REPLY_MS;
    current.poll = setInterval(() => {
      if (!current.on || current.round !== round) return;
      const state = getNx();
      const reply = finishedReply(state.threads[id]?.items || [], before, isRunActive(state.runs[id]));
      if (reply) { clearInterval(current.poll); current.poll = null; void speakReply(reply, round); }
      else if (Date.now() > deadline) stop("No reply came within 15 minutes, so Talk stopped. The chat keeps going.");
    }, 250);
  }, [listen, speakReply, stop]);

  const start = useCallback(() => {
    if (live.current.on) return;
    live.current = { on: true };
    setNote("");
    listen();
  }, [listen]);

  const skip = useCallback(() => { live.current.skip?.(); }, []);

  // A different chat on screen, or the composer going away, ends Talk for the old one.
  useEffect(() => { session.current = sessionId; stop(""); }, [sessionId, stop]);
  useEffect(() => () => stop(""), [stop]);
  useEffect(() => {
    if (phase === "off") return undefined;
    const onKey = event => { if (event.key === "Escape") stop("Talk ended."); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [phase, stop]);

  return { phase, heard, note, on: phase !== "off", start, stop, skip, clearNote: () => setNote("") };
}

export function TalkButton({ talk, disabled }) {
  if (!talkModeAllowed()) return null;
  return (
    <button type="button" className={`nx-talk-button${talk.on ? " is-on" : ""}`} disabled={disabled && !talk.on}
      aria-pressed={talk.on} aria-label={talk.on ? "Stop voice chat" : "Start voice chat"}
      title={talk.on ? "Stop voice chat (Esc)" : "Voice chat sends after a pause and reads replies aloud. Speak only writes a draft."}
      onClick={() => (talk.on ? talk.stop("Talk ended.") : talk.start())}>
      <Icon as={talk.on ? Square : Headphones} size={talk.on ? 12 : 16} />
      <span>{talk.on ? "Stop voice chat" : "Voice chat"}</span>
    </button>
  );
}

export function TalkStrip({ talk }) {
  if (!talk.on && !talk.note) return null;
  if (!talk.on) {
    return (
      <div className="nx-talk-strip is-note" role="status" data-talk-phase="off">
        <span className="nx-talk-text">{talk.note}</span>
        <CloseButton size="xs" className="nx-talk-close" label="Dismiss" onClick={talk.clearNote} />
      </div>
    );
  }
  return (
    <div className={`nx-talk-strip is-${talk.phase}`} role="status" aria-live="polite" data-talk-phase={talk.phase}>
      <span className="nx-talk-dot" aria-hidden="true" />
      <span className="nx-talk-text">
        <span className="nx-talk-phase">{PHASE_TEXT[talk.phase] || ""}</span>
        {talk.heard ? <span className="nx-talk-heard">“{talk.heard}”</span> : null}
      </span>
      {talk.phase === "speaking" ? <button type="button" className="nx-talk-skip" onClick={talk.skip}>Skip</button> : null}
      <button type="button" className="nx-talk-skip" onClick={() => talk.stop("Talk ended.")}>Stop</button>
    </div>
  );
}
