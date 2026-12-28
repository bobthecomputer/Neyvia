import { matchesShortcut, readShortcut } from "./nxDictationShortcut.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { BookA, Mic, Send, Square, Undo2 } from "lucide-react";

import "./nxDictation.css";
import { createReveal } from "./nxDictationReveal.js";
import { isDesktopApp } from "./nxApi.js";
import { claimTake, deleteTake, keepTake, keptUntil, leaveTake, onTakesChanged, readTake, takeLength, unfinishedTake } from "./nxDictationVault.js";
import { ConfirmInPlace } from "./details/nxDetails.jsx";
import { keys } from "./nxMachine.js";
import { os } from "./nxOsStore.js";
import { notSetUpWords, setUpSpeech } from "./nxSpeechSetup.js";
import { engineLabel, getEngineStatus, getShownEngineStatus, readEngineStatus as readStatus, useEngineStatus, waitForEngine as waitReady } from "./nxDictationEngine.js";
import { Button, CloseButton, Icon, Popover, Spinner, local } from "./nxPrimitives.jsx";
import {
  dictationNames, micMessage, prepareAudio, processSpoken, redecodeDictation, startBrowserDictation, startDictation,
} from "./nxDictation.js";
import {
  COMMAND_LABELS, LANGUAGE_LABELS, applySegments, liveCommands, normalizeAnswer, previewParts, shiftAnchor,
} from "./nxDictationEdit.js";

// Prompt dictation for the composer, the new-chat box and Notes.
// Click the mic: talk, click again to insert. Hold (button or Ctrl+Shift+Space): talk while held, release to insert.
// Esc cancels, unless a menu or dialog is open: that closes first. While talking, the words appear in the text box itself: settled words in the normal colour, the
// newest ones grey until the engine is sure of them. Spoken commands ("new paragraph", "scratch that", "undo that",
// "delete the last sentence", "send it", "cancel") are done, not typed. Every insert can be undone with one tap.

const HOLD_MS = 350;
const LOG_KEY = "neyvia.dictation.log";
const SEND_PREVIEW_MS = 2000;
const NOTICE_MS = 12000;
const targets = []; // mounted dictation targets, most recently used last
let wokeAt = 0;
function wakeSoon() {
  if (Date.now() - wokeAt < 20000) return;
  wokeAt = Date.now();
  void readStatus({ start: true });
}
function remember(entry) {
  try {
    const log = JSON.parse(localStorage.getItem(LOG_KEY) || "[]");
    log.push(entry);
    localStorage.setItem(LOG_KEY, JSON.stringify(log.slice(-50)));
  } catch { /* the log is only for measuring */ }
  (globalThis.__nxDictationLog ||= []).push(entry);
}

/** The box being spoken into closed, or has nowhere to show an offer: say where the words are, unless a box now on screen offers them. */
const tellKept = why => void setTimeout(() => {
  if ([...document.querySelectorAll(".nx-dictation-note.is-unfinished")].some(note => onScreen(note) && !covered(note))) return;
  os.notify({ id: "nx-dictation-kept", level: "info", message: `${why} Your recording is saved. Any chat's message box can write it.`,
    action: { label: "New chat", run: () => window.dispatchEvent(new Event("nx:new-chat")) } });
}, 700);
const notPlaced = info => { if (info?.engine !== "browser") tellKept("The box you were dictating into closed."); };
/** Words that are already text (the browser's speech input keeps no recording) go to the new chat's box. */
function keepWords(text, why = "The box you were dictating into closed.") {
  const draft = String(local.get("draft.new", "") || "").trimEnd();
  local.set("draft.new", draft ? `${draft}\n\n${text}` : text);
  os.notify({ id: "nx-dictation-kept", level: "info", message: `${why} Your words are in a new chat's box.`,
    action: { label: "Open it", run: () => window.dispatchEvent(new Event("nx:new-chat")) } });
}

/** The language note after a dictation, in plain words: what was heard, and what's missing to write it properly. */
function explainRoute(final) {
  if (!final.route_note || final.route !== "qwen") return final.route_note || "";
  const heard = final.language === "mixed" ? "That sounded partly French." : "That sounded French.";
  const missing = getEngineStatus()?.qwen
    ? "The French engine here can't take live speech yet,"
    : "Neyvia has no French speech engine on this PC yet,";
  return `${heard} ${missing} so the English engine wrote its best guess. Check it, or Undo.`;
}

/** The live words with the grey tail written out word by word (nxDictationReveal) rather than in engine-sized batches. */
function useRevealedLive(live) {
  const reveal = useRef(null);
  const [, tick] = useState(0);
  const frame = useRef(0);
  if (!reveal.current) reveal.current = createReveal();
  const seen = useRef(null);
  if (!live) { reveal.current.reset(); seen.current = null; }
  else if (seen.current !== live) {
    seen.current = live;
    reveal.current.push(live.stable, live.provisional, performance.now());
  }
  const view = live ? reveal.current.visible(performance.now()) : null;
  useEffect(() => {
    if (!view?.pending) return undefined;
    frame.current = requestAnimationFrame(() => tick(count => count + 1));
    return () => cancelAnimationFrame(frame.current);
  });
  if (!live) return live;
  return view.provisionalWords >= live.provisional.split(/\s+/).filter(Boolean).length ? live : { ...live, provisional: view.words.join(" ") };
}

/**
 * Dictation core: mic, engine, live words. onBegin() runs on press; onFinal(answer, info) gets the normalised final
 * answer (segments, language, route, redecode, fixes) and returns false when the words had nowhere to go: the recording
 * then stays on this device. live = {stable, provisional, commands, revision} while talking.
 */
export function useDictation({ onBegin, onFinal, onText, containerRef, kind = "field", extra }) {
  const engine = useEngineStatus();
  const [state, setState] = useState({ status: "idle", message: "" });
  const [live, setLive] = useState(null);
  const shown = useRevealedLive(live);
  const levels = useRef(new Array(40).fill(0));
  const capture = useRef(null);
  const kept = useRef(null);
  const pressedAt = useRef(0);
  const latest = useRef({ onBegin, onFinal, onText });
  latest.current = { onBegin, onFinal, onText };
  const active = ["starting", "listening"].includes(state.status);
  const feedback = useRef(null);
  useLayoutEffect(() => {
    if (state.status === "starting" && feedback.current == null) feedback.current = Math.round(performance.now() - pressedAt.current);
  }, [state.status]);
  const busy = active || state.status === "finishing";

  // A dictation cut short (page reloaded or closed, chat switched, phone slept) is offered back once this box is quiet.
  const [unfinished, setUnfinished] = useState(null);
  const recovers = ["composer", "new-chat", "notes"].includes(kind);
  useEffect(() => {
    if (!recovers || state.status !== "idle") return undefined;
    let gone = false;
    const look = () => void unfinishedTake().then(found => { if (!gone) setUnfinished(found); });
    look();
    // The page before a reload may have written a moment ago: look again once that recording counts as left behind.
    const again = setTimeout(look, 9000);
    const quiet = onTakesChanged(look);  // one was just kept or deleted
    return () => { gone = true; clearTimeout(again); quiet(); };
  }, [recovers, state.status]);

  const beginning = useRef(false);
  const generation = useRef(0);
  const endEarly = useRef(false);
  const begin = useCallback(async () => {
    if (capture.current || beginning.current) return;
    beginning.current = true;
    const ownGeneration = ++generation.current;
    endEarly.current = false;
    kept.current?.cancel({ keep: true });  // a new dictation goes first; a failed one's recording is offered again after it
    kept.current = null;
    pressedAt.current = performance.now();
    levels.current.fill(0);
    latest.current.onBegin?.();
    setLive({ stable: "", provisional: "", commands: [], revision: null });
    // An engine already known to be missing or off, or the browser's own input: the microphone stays closed for it.
    const known = getEngineStatus();
    const elsewhere = known?.providerWanted === "browser" || ["missing", "disabled", "browser"].includes(known?.state);
    setState(elsewhere ? { status: "starting", message: "Starting…", opening: true } : { status: "starting", message: "Listening…" });  // feedback first, before any await
    feedback.current = null;  // set when the live strip is committed to the page (the "within 100 ms" check)
    const log = entry => remember({ ...entry, feedbackMs: feedback.current });
    // The mic opens at once; the engine's state only decides how the audio travels. A ready engine seen recently is
    // trusted (if it idled out since, the audio is held and decoded when it's back); otherwise ask, without waiting.
    const status = readStatus({ fresh: true, start: !elsewhere, retry: known?.state === "error" });
    if (generation.current !== ownGeneration) { beginning.current = false; return; }
    const deliver = (final, info) => {
      if (generation.current !== ownGeneration) return false;
      if (latest.current.onFinal) return latest.current.onFinal(final, info);
      return final.text ? latest.current.onText?.(final.text, info) : true;
    };
    const callbacks = {
      onState: next => {
        if (generation.current !== ownGeneration) return;
        setState(next);
        if (["idle", "error"].includes(next.status)) {
          kept.current = next.canRetry ? capture.current : null;  // a failed decode keeps its recording for "Try again"
          capture.current = null;
          setLive(null);
        }
      },
      onLevel: level => { const row = levels.current; row.shift(); row.push(level); },
      onPartial: answer => { if (generation.current !== ownGeneration) return; setLive(current => {
        // Settled words are shown as they will land: line breaks and scratches already applied.
        const stable = answer.segments.length ? applySegments("", 0, answer.segments).value : answer.stable;
        const revision = answer.revision && stable === answer.stable ? { ...answer.revision, key: performance.now() } : null;
        return { stable, provisional: answer.provisional, commands: liveCommands(answer.segments), revision: revision || (current?.revision && performance.now() - current.revision.key < 1000 ? current.revision : null) };
      }); },
      onFinal: deliver,
    };
    const fail = next => { capture.current = null; setLive(null); setState({ status: "error", ...next }); };
    const toBrowser = async current => {
      const missing = current.state === "missing" && !current.chosen;
      const reason = current.chosen ? "You chose the browser's speech input." : missing ? "Speech isn't set up on your PC yet." : "Neyvia's speech engine isn't reachable.";
      // The desktop app's web view has the speech API but no speech service behind it: it only ever fails with
      // "network". Say what is really wrong, and wake the engine for the next try, instead of a fallback that can't work.
      const speech = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (missing && (isDesktopApp() || !speech)) { fail({ message: notSetUpWords(current), setUp: true }); return; }  // nothing to start or wait for
      if (isDesktopApp() && !current.chosen) {
        void readStatus({ start: true });
        fail({ message: `${reason}${current.error ? ` (${current.error})` : ""} Neyvia is starting it; try again in a moment.` });
        return;
      }
      if (!speech) { fail(current.chosen ? { message: `${reason} This browser has none. Choose another in Settings.`, setUp: true } : { message: `${reason} This browser has no speech input either.` }); return; }
      // It asks the Local-only setting before it listens. The browser's words get the same prompt policy (commands, names, cleanup) from the backend.
      capture.current = startBrowserDictation({
        ...callbacks,
        onState: next => callbacks.onState(missing && next.status === "error" ? { ...next, setUp: true } : next),
        note: current.chosen ? "" : `${reason} Using the browser's speech input.`,
        onPartial: text => { if (generation.current === ownGeneration) setLive({ stable: "", provisional: text, commands: [], revision: null }); },
        onFinal: (text, info) => {
          if (!text.trim()) return;
          void processSpoken(text, "browser").then(answer => normalizeAnswer(answer, true), () => normalizeAnswer({ text }, true))
            .then(final => {
              // deliver refuses a replaced target too. Browser recognition has
              // no audio backup if the user left during text processing.
              if (deliver({ ...final, engine: "browser", route_note: info.note || explainRoute(final) }, info) === false) {
                keepWords(final.text || text);
              }
            });
        },
      });
    };
    const unavailable = async current => {
      capture.current = null;
      if (current.state === "disabled") fail({ message: current.error || "The speech engine isn't available. Check Settings, Speech." });
      else await toBrowser({ ...current, chosen: current.providerWanted === "browser" });
    };
    if (elsewhere) await unavailable(known);
    else {
      capture.current = startDictation({
        status, waitReady, explain: explainRoute, ...callbacks, log, take: keepTake(),
        wakeEngine: () => void readStatus({ start: true }),
        onUnavailable: current => void unavailable(current),
      });
    }
    beginning.current = false;
    if (endEarly.current && capture.current) void capture.current.stop();  // released while the mic was opening
  }, []);

  const finish = useCallback(() => { const current = capture.current; if (current) void current.stop(); }, []);
  // Stops without writing. More than a few seconds of speech stays on this device and is offered again, with its own Delete.
  const cancel = useCallback(options => {
    ++generation.current;
    const current = capture.current;
    capture.current = null;
    const stays = current?.cancel({ keep: options?.keep === true });
    if (typeof stays === "string" && stays) keepWords(stays, "Dictation stopped.");
    setLive(null);
    setState({ status: "idle", message: "" });
    if (stays === true && options?.keep !== true && !recovers) tellKept("Dictation stopped.");
  }, [recovers]);
  /** The box being spoken into left the screen. there: it is still under another page, so the words are written into it. */
  const strand = useCallback(there => {
    const current = capture.current;
    if (current && (there || !current.sid)) { void current.stop(); return; }  // browser speech keeps no recording: its words are handed over
    cancel({ keep: true });
    if (current) notPlaced();
  }, [cancel]);
  const clear = useCallback(() => { kept.current?.cancel({ keep: true }); kept.current = null; setState({ status: "idle", message: "" }); }, []);
  const retry = useCallback(() => {
    const again = kept.current;
    if (!again || capture.current) return;
    kept.current = null;
    capture.current = again;
    void readStatus({ start: true, fresh: true, retry: true }).then(() => {
      if (capture.current === again) void again.retry();
    });
  }, []);

  const recover = useCallback(async () => {
    const found = unfinished;
    if (!found || capture.current || beginning.current) return;
    beginning.current = true;
    const ownGeneration = ++generation.current;
    setUnfinished(null);
    kept.current = null;
    latest.current.onBegin?.();
    setState({ status: "finishing", message: "Writing your saved dictation…" });
    if (!await claimTake(found.id)) {
      beginning.current = false;
      if (generation.current === ownGeneration) setState({ status: "idle", message: "Another Neyvia window is writing that dictation." });
      return;
    }
    let recorded = null;
    try { recorded = await readTake(found.id); } catch { /* reported below */ }
    beginning.current = false;
    if (generation.current !== ownGeneration || !recorded?.length) leaveTake(found.id);
    if (generation.current !== ownGeneration) return;
    if (!recorded?.length) { setState({ status: "error", message: "That recording couldn't be read from this device." }); return; }
    const own = () => generation.current === ownGeneration;
    const again = startDictation({
      status: { state: "off" }, waitReady, explain: explainRoute, log: remember, recorded,
      take: { add() {}, drop: () => deleteTake(found.id), leave: async () => leaveTake(found.id) },
      wakeEngine: () => void readStatus({ start: true }), onLevel: () => {}, onPartial: () => {},
      onState: next => {
        if (!own()) return;
        setState(next);
        if (["idle", "error"].includes(next.status)) { kept.current = next.canRetry ? capture.current : null; capture.current = null; setLive(null); }
      },
      onFinal: (final, info) => (own() ? latest.current.onFinal ? latest.current.onFinal(final, info) : latest.current.onText?.(final.text, info) : false),
    });
    capture.current = again;
    void again.retry();
  }, [unfinished]);
  const forget = useCallback(() => { if (unfinished) void deleteTake(unfinished.id); setUnfinished(null); }, [unfinished]);

  // A press that turns out to be a hold ends on release; a short click keeps listening until the next click.
  const press = useCallback(() => {
    if (beginning.current) endEarly.current = true;  // second click while the mic opens: stop once it's open
    else if (capture.current) finish();
    else void begin();
  }, [begin, finish]);
  const release = useCallback(() => {
    if (performance.now() - pressedAt.current < HOLD_MS) return;  // a click: keep listening
    if (beginning.current) endEarly.current = true;
    else if (capture.current) finish();
  }, [finish]);

  useEffect(() => () => {
    ++generation.current;
    const stays = capture.current?.cancel({ keep: true });
    kept.current?.cancel({ keep: true });
    if (typeof stays === "string" && stays) keepWords(stays);
    else if (stays && !["composer", "new-chat"].includes(kind)) tellKept("Dictation stopped.");  // a chat's box offers it by itself
  }, []);
  // Paul dictates most prompts: the first text box on screen starts the engine (~35 s cold), so the
  // first press is usually instant. The engine stays warm; "enabled: false" in settings turns this off.


  // Keyboard: hold Ctrl+Shift+Space in this target (or the last one used), Esc cancels.
  const extraRef = useRef(extra);
  extraRef.current = extra;
  useEffect(() => {
    const target = {
      kind, containerRef, press, release,
      cancel: () => { if (capture.current || beginning.current) cancel(); else extraRef.current?.stopSending?.(); },
      talking: () => Boolean(capture.current || beginning.current),
      busy: () => target.talking() || Boolean(extraRef.current?.sending?.()),
    };
    const unregister = register(target);
    const onFocus = () => {
      const at = targets.indexOf(target);
      if (at >= 0) { targets.splice(at, 1); targets.push(target); }
      wakeSoon();  // clicking into the box is the earliest hint Paul may dictate: start an idle engine now
    };
    const container = containerRef?.current;
    container?.addEventListener("focusin", onFocus);
    return () => {
      container?.removeEventListener("focusin", onFocus);
      unregister();
    };
  }, [containerRef, press, release, cancel, kind]);

  return { engine, state, live: shown, levels, active, busy, press, release, finish, cancel, strand, clear, retry,
    unfinished, recover, forget,
    prewarm: () => { void readStatus({ start: true }); void prepareAudio(); } };
}

/**
 * Prompt dictation into a textarea (value in React state). Words show in the box while talking, the final text
 * goes in at the cursor, spoken commands run in order, and every change can be undone with one tap.
 * onSend() is called after a short visible preview when Paul says "send it", and by finishAndSend() (Enter or Send while
 * talking) once the spoken words are really in the box. onBegin() runs before the mic opens.
 * getText() gives the text while the box is not on screen (a note open to read): without it nothing is written then.
 */
export function useTextareaDictation({ inputRef, setText, getText, containerRef, onSend, onBegin, targetId, kind = "composer" }) {
  const anchor = useRef({ at: 0, value: "" });
  const lastCaret = useRef(null);
  // [{before, after, base, caretBefore, at, start, end, sid, label}]: base is the text the words went into, which is not
  // `before` when they began with "scratch that". landed: the box has shown `after`.
  const history = useRef([]);
  const [notice, setNotice] = useState(null); // {text, tone, undo, redo, fixes, language, busy}
  const [sending, setSending] = useState(null); // {until}
  const [shimmer, setShimmer] = useState(null); // {start, end, key}: a late revision, in value coordinates
  const sendTimer = useRef(0);
  const noticeTimer = useRef(0);
  const latest = useRef({ setText, getText, onSend, onBegin });
  latest.current = { setText, getText, onSend, onBegin };
  // Enter or Send while talking: "asked" until the words are written, then "landed". A dictation that fails, hears
  // nothing or is cancelled ends it: the box stays as it is and nothing goes.
  const [sendNext, setSendNext] = useState("");
  const landed = ok => setSendNext(current => (current && ok ? "landed" : ""));
  const asked = useRef(false);
  asked.current = Boolean(sendNext);
  const currentTarget = useRef(targetId);
  currentTarget.current = targetId;

  const valueNow = () => inputRef.current?.value ?? latest.current.getText?.() ?? "";
  const write = (value, caret, { focus = true } = {}) => {
    latest.current.setText(value);
    requestAnimationFrame(() => {
      const element = inputRef.current;
      if (!element || caret == null) return;
      if (focus) element.focus();
      if (focus || document.activeElement === element) element.setSelectionRange(caret, caret);
    });
  };
  const say = (next, ms = NOTICE_MS) => {
    clearTimeout(noticeTimer.current);
    setNotice(next);
    if (next && ms) noticeTimer.current = setTimeout(() => setNotice(null), ms);
  };

  // Words that went out cannot be undone any more: "Inserted. Undo" goes with them. A warning stays.
  const sendOff = () => { setNotice(current => (current?.tone === "warn" ? current : null)); latest.current.onSend?.(); };
  const sendingNow = useRef(false);
  sendingNow.current = Boolean(sending);
  const stopSending = (why = "") => {
    clearTimeout(sendTimer.current);
    if (sendingNow.current && why) say({ text: why, tone: "info" }, 4000);
    sendingNow.current = false;
    setSending(null);
  };
  const startSending = () => {
    clearTimeout(sendTimer.current);
    if (!latest.current.onSend) { say({ text: "“Send it” was heard, but there's nothing to send from here.", tone: "warn" }); return; }
    const until = Date.now() + SEND_PREVIEW_MS;
    sendingNow.current = true;
    setSending({ until });
    sendTimer.current = setTimeout(() => { sendingNow.current = false; setSending(null); sendOff(); }, SEND_PREVIEW_MS);
  };
  const sendNow = () => { clearTimeout(sendTimer.current); sendingNow.current = false; setSending(null); sendOff(); };

  const undoLast = (why = "Undone.") => {
    const entry = history.current.pop();
    if (!entry) { say({ text: "Nothing dictated to undo.", tone: "info" }, 4000); return false; }
    if (valueNow() !== entry.after) {
      say({ text: "Can't undo that: the text changed since.", tone: "warn" });
      return false;
    }
    write(entry.before, entry.caretBefore);
    setShimmer(null);
    say({ text: why, tone: "info", redo: entry }, 0);  // until the text changes: this is the only copy
    return true;
  };
  // Undo and Redo belong to the text they were offered for: once the message is sent or edited, they go.
  const matched = useRef(null);
  useLayoutEffect(() => {
    const now = valueNow(), last = history.current.at(-1);
    if (last && now === last.after) last.landed = true;
    else if (last?.landed && !now) history.current = [];  // sent, or emptied: nothing dictated is left to take back
    if (!notice?.undo && !notice?.redo) return;
    if (now === (notice.redo ? notice.redo.before : last?.after)) { matched.current = notice; return; }
    if (matched.current !== notice) return;  // its text is not in the box yet
    const says = notice.busy || notice.fixes?.length || notice.language || notice.done?.length || (notice.text && !notice.redo);
    setNotice(says ? { ...notice, undo: false, redo: null } : null);
  });
  const redo = entry => {
    if (valueNow() !== entry.before) return;
    history.current.push(entry);
    write(entry.after, entry.end);
    say(null);
  };

  /** The second engine's answer; false when the text in the box is no longer the one it is about. */
  const revise = (sid, answer) => {
    const entry = [...history.current].reverse().find(item => item.sid === sid);
    if (!entry) return false;
    const final = normalizeAnswer(answer, true);
    const result = applySegments(entry.base ?? entry.before, entry.at, final.segments);
    const current = valueNow();
    const language = LANGUAGE_LABELS[final.language] || "";
    if (current !== entry.after) {
      say({ text: `The second engine read it as: “${final.text}”. Not applied: the text changed since.`, tone: "warn" }, 0);
      return false;
    }
    if (result.value === current) { say({ text: `Checked again with the second engine${language ? ` (${language})` : ""}: no change.`, tone: "info" }, 5000); return true; }
    // Keep the caret where Paul left it: behind the change it stays put, after it moves with the text.
    const element = inputRef.current;
    const caret = element ? element.selectionStart : null;
    const shifted = caret == null ? null : caret >= entry.end ? caret + (result.end - entry.end) : Math.min(caret, result.end);
    history.current.push({ before: current, after: result.value, caretBefore: caret ?? entry.end, at: entry.at, start: result.start, end: result.end, sid, label: "qwen" });
    write(result.value, shifted, { focus: false });
    setShimmer({ start: result.start, end: result.end, key: performance.now() });
    say({ text: `Rewritten by the second engine${language ? ` (${language})` : ""}.`, tone: "info", undo: true, fixes: final.fixes });
    if (!asked.current && final.segments.some(segment => segment.op === "send")) startSending();
    return true;
  };

  const onFinal = (final, info) => {
    if (!inputRef.current && !latest.current.getText) { landed(false); notPlaced(info); return false; }
    const current = valueNow();
    let at = shiftAnchor(anchor.current.value, current, anchor.current.at);
    let result = applySegments(current, at, final.segments);
    const language = final.language && final.language !== "en" ? LANGUAGE_LABELS[final.language] : "";
    const done = result.done.filter(op => !["undo", "send", "cancel", "scratch"].includes(op) || (op === "scratch" && !result.actions.scratchPrevious));
    if (result.actions.cancel) {
      const long = info?.audioMs > 5000;  // like the X: a long one stays on this device
      landed(false);
      say({ text: long ? "Stopped. Nothing was written." : "Dropped that dictation.", tone: "info" }, 4000);
      return !long;
    }
    let base = current, took = "";
    if (result.actions.undo || result.actions.scratchPrevious) {
      if (result.value === current) { landed(false); undoLast(result.actions.undo ? "Undone." : "Scratched the last dictation."); return true; }
      // "Scratch that", and then more words: the last dictation goes, the new words take its place, in one step to undo.
      const last = history.current.at(-1);
      if (last && last.after === current) {
        const first = last.sid ? history.current.find(entry => entry.sid === last.sid) : last;  // before the French check rewrote it
        base = first.before; at = first.caretBefore; took = "Scratched the last dictation.";
        result = applySegments(base, at, final.segments);
      } else if (last) took = "The text changed since the last dictation, so it stays. The new words are added.";
    }
    if (result.value !== current) {
      history.current.push({ before: current, after: result.value, base, caretBefore: at, at, start: result.start, end: result.end, sid: info?.sid, label: "dictation" });
      if (history.current.length > 30) history.current.shift();
      write(result.value, result.caret);
    }
    if (final.redecode && info?.sid) {
      const origin = currentTarget.current;
      say({ text: "That sounded French: checking it with the French engine…", tone: "info", busy: true, undo: result.value !== current }, 0);
      void redecodeDictation(info.sid).then(answer => { if (currentTarget.current === origin) landed(revise(info.sid, answer)); }, error => { if (currentTarget.current !== origin) return; landed(false); say({ text: error?.code === "qwen_pcm_unavailable"
        ? "The French engine here can't check live speech yet, so the English engine's guess stays. Check it, or Undo."
        : `The French check didn't answer (${error.message}). Check the text.`, tone: "warn", undo: true }, 0); });
      return true;
    }
    if (info?.cut) landed(false);  // it stopped by itself: half a sentence is never sent
    else if (asked.current) landed(result.value !== current || result.actions.send);
    else if (result.actions.send) startSending();
    if (result.value !== current || final.fixes.length || final.route_note) {
      say({ text: final.route_note || took, tone: final.route_note ? "warn" : "info", undo: result.value !== current, fixes: final.fixes, language, done });
    }
    return true;
  };

  const dictation = useDictation({
    containerRef, kind, onFinal,
    onBegin: () => {
      const element = inputRef.current;
      const value = valueNow();
      const caret = !element ? null : document.activeElement === element ? element.selectionStart : lastCaret.current;
      anchor.current = { at: caret ?? value.length, value };
      stopSending();
      landed(false);
      setShimmer(null);
      say(null);
      latest.current.onBegin?.();
    },
    extra: { sending: () => sendingNow.current, stopSending: () => stopSending("Send stopped.") },
  });

  const finishAndSend = () => {
    if (!dictation.busy) return false;
    setSendNext(current => current || "asked");
    if (dictation.active) dictation.press(); // a second press ends it, also while the mic is still opening
    return true;
  };
  const speech = dictation.state.status;
  useEffect(() => {
    if (!sendNext || dictation.busy) return undefined;
    if (sendNext === "landed") { setSendNext(""); sendOff(); return undefined; }
    if (speech === "error") { setSendNext(""); return undefined; }
    if (notice?.busy) return undefined; // a second engine is reading it again
    // Quiet without words: nothing was heard, or it was cancelled. The browser's own speech answers a moment later.
    const timer = setTimeout(() => setSendNext(""), 3000);
    return () => clearTimeout(timer);
  }, [sendNext, dictation.busy, speech, notice?.busy]);

  // Late audio and spoken sends must never land in another conversation.
  const previousTarget = useRef(targetId);
  useLayoutEffect(() => {
    if (previousTarget.current === targetId) return;
    previousTarget.current = targetId;
    dictation.cancel({ keep: true });
    stopSending();
    setSendNext("");
    history.current = [];
    lastCaret.current = null;
    anchor.current = { at: valueNow().length, value: valueNow() };
    setShimmer(null);
    say(null);
  }, [targetId, dictation.cancel]);

  // Where the caret was, for a mic click that took the focus; editing stops a pending send.
  useEffect(() => {
    const element = inputRef.current;
    if (!element) return undefined;
    const track = () => { lastCaret.current = element.selectionStart; };
    const edited = () => { track(); stopSending("Send stopped: you edited the text."); };
    element.addEventListener("select", track);
    element.addEventListener("keyup", track);
    element.addEventListener("pointerup", track);
    element.addEventListener("input", edited);
    return () => {
      element.removeEventListener("select", track);
      element.removeEventListener("keyup", track);
      element.removeEventListener("pointerup", track);
      element.removeEventListener("input", edited);
    };
  });
  useEffect(() => () => { clearTimeout(sendTimer.current); clearTimeout(noticeTimer.current); }, []);
  useEffect(() => {
    if (!shimmer) return undefined;
    const timer = setTimeout(() => setShimmer(null), 900);
    return () => clearTimeout(timer);
  }, [shimmer]);

  return {
    ...dictation,
    // The note about the words goes with their Undo (notice); it does not come back once that one is gone.
    state: dictation.state.noted ? { ...dictation.state, message: "" } : dictation.state,
    field: { inputRef, anchor, shimmer },
    notice, sending,
    undo: () => undoLast(),
    redo,
    dismiss: () => say(null),
    keepNotice: () => clearTimeout(noticeTimer.current),
    stopSending: () => stopSending("Send stopped."),
    sendNow, finishAndSend, sendsNext: Boolean(sendNext),
  };
}

/** Start dictating in a mounted target by kind ("composer", "new-chat", "notes"); for voice control. */
export function startDictationIn(kind = "composer") {
  const target = [...targets].reverse().find(item => item.containerRef?.current?.isConnected && (!kind || item.kind === kind));
  if (!target || target.busy()) return false;
  target.press();
  return true;
}

function pickTarget() {
  const focused = document.activeElement;
  return targets.find(target => target.busy()) ||
    [...targets].reverse().find(target => target.containerRef?.current?.contains(focused)) ||
    [...targets].reverse().find(target => target.containerRef?.current?.isConnected && target.containerRef !== anyFieldRef);
}

// What is open on top gets Esc first: a menu, a popover or a dialog that does not hold the box being spoken into.
const ON_TOP = '[aria-modal="true"], [role="menu"], [role="alertdialog"], .nx-pop, .nx-run-chip[open]';
const openOver = field => [...document.querySelectorAll(ON_TOP)].some(node => !node.contains(field || null) && (node.checkVisibility?.() ?? true));

let keyHeld = null;
const onKeyDown = event => {
  if (matchesShortcut(event)) {
    event.preventDefault();
    if (event.repeat || keyHeld) return;
    keyHeld = pickTarget();
    keyHeld?.press();
  } else if (event.key === "Escape") {
    const target = targets.find(item => item.busy());
    if (target && !(target.talking() && openOver(target.containerRef?.current))) { event.preventDefault(); event.stopPropagation(); target.cancel(); }
  }
};
const onKeyUp = event => {
  if (keyHeld && (event.code === "Space" || event.key === "Control" || event.key === "Alt" || event.key === "Shift")) {
    const target = keyHeld;
    keyHeld = null;
    target.release();
  }
};
const onBlur = () => { if (keyHeld) { const target = keyHeld; keyHeld = null; target.release(); } };

// Listening only while some dictation target is on screen.
function register(target) {
  targets.push(target);
  if (targets.length === 1) {
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("keyup", onKeyUp, true);
    window.addEventListener("blur", onBlur);
  }
  return () => {
    const at = targets.indexOf(target);
    if (at >= 0) targets.splice(at, 1);
    if (!targets.length) {
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("keyup", onKeyUp, true);
      window.removeEventListener("blur", onBlur);
    }
  };
}

/** The mic button. */
export function MicButton({ dictation, disabled = false, size = 32, words = false }) {
  const { state, engine, busy, press, release, prewarm } = dictation;
  const cachedStatus = engine && engine.state !== "checking" ? engine : getShownEngineStatus();
  const healthLabel = engineLabel(cachedStatus);
  const listening = ["starting", "listening"].includes(state.status);
  const englishOnly = cachedStatus && cachedStatus.state !== "missing" && !(cachedStatus.languages || []).includes("fr");
  const touch = useMemo(() => Boolean(globalThis.matchMedia?.("(pointer: coarse)").matches), []);
  const shortcut = touch || readShortcut() === "Off" ? "" : `, or hold ${keys(readShortcut().replaceAll("+", " "), { control: true })}`;  // it answers to the Control key on a Mac too
  const label = listening ? (state.opening ? "Stop" : "Stop and insert (or release)") : state.status === "finishing" ? (state.waiting ? "Waiting for the speech model" : "Writing…")
    : `${healthLabel}. Dictate (${touch ? "tap" : "click"}${shortcut})${englishOnly ? ". English only for now: no French speech engine yet" : ""}`;
  // Its name is the word it shows, so voice control finds it by what is on screen; the whole sentence is its description.
  const word = listening ? (state.opening ? "Starting…" : "Listening…") : /^Voice( ready)?$|^Browser/.test(healthLabel) ? "Speak" : healthLabel;
  const name = words ? word : listening ? "Stop and insert" : state.status === "finishing" ? "Writing…" : "Speak";
  return (
    <button type="button" className={`nx-mic${words ? " has-words" : ""}${listening ? " is-live" : ""}${state.status === "finishing" ? " is-busy" : ""}`}
      style={{ "--nx-mic-size": `${size}px` }} aria-label={name} title={label} aria-pressed={listening || undefined} data-engine-state={cachedStatus?.state || "checking"}
      disabled={disabled || state.status === "finishing"}
      onPointerEnter={prewarm} onFocus={prewarm}
      onPointerDown={event => {
        if (event.button !== 0) return;
        event.preventDefault();
        try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* released already */ }  // letting go beside the button counts too
        press();
      }}
      onPointerUp={() => release()} onPointerCancel={() => release()}
      onClick={event => {
        // Voice Control and screen readers can activate a button without
        // pointer or key events. A pointer press has already toggled it.
        if (event.detail === 0 && !event.nativeEvent.pointerType) press();
      }}
      onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); if (!event.repeat) press(); } }}
      onKeyUp={event => { if (event.key === "Enter" || event.key === " ") release(); }}>
      {state.status === "finishing" ? <Spinner size={14} /> : <Icon as={busy ? Square : Mic} size={busy ? 12 : 16} />}{words ? <span>{word}</span> : null}
    </button>
  );
}

const MIRRORED = ["fontFamily", "fontSize", "fontWeight", "fontStyle", "lineHeight", "letterSpacing", "wordSpacing", "textTransform",
  "textIndent", "tabSize", "paddingTop", "paddingRight", "paddingBottom", "paddingLeft", "borderTopWidth", "borderRightWidth",
  "borderBottomWidth", "borderLeftWidth", "borderTopLeftRadius", "borderTopRightRadius", "borderBottomLeftRadius", "borderBottomRightRadius"];

/**
 * The words while talking, drawn in the text box itself: an overlay with the box's exact font and wrapping shows
 * the text around the dictation point, the settled words, and the grey provisional ones. Also shows a late
 * revision's brief shimmer. Place it right after the textarea.
 */
export function DictationGhost({ dictation }) {
  const ghost = useRef(null);
  const field = dictation.field;
  const element = field?.inputRef.current;
  const live = dictation.live;
  const talking = Boolean(live && ["starting", "listening", "finishing"].includes(dictation.state.status) && (live.stable || live.provisional || live.commands.length));
  const shimmer = field?.shimmer;
  const shown = Boolean(element && (talking || shimmer));
  const [, rerender] = useState(0);
  const grown = useRef(null); // {before, height}: how tall the box was before the spoken words made it taller

  // Typing while talking re-draws the overlay.
  useEffect(() => {
    if (!element || !talking) return undefined;
    const onInput = () => rerender(value => value + 1);
    element.addEventListener("input", onInput);
    return () => element.removeEventListener("input", onInput);
  }, [element, talking]);

  useLayoutEffect(() => {
    const box = ghost.current;
    if (!element) return undefined;
    element.classList.toggle("nx-dict-masked", shown);
    element.classList.toggle("is-talking", talking);
    // The words are gone and the text did not change (cancelled, failed): back to the height the text needs.
    if (!talking && grown.current) {
      if (element.style.height === grown.current.height) element.style.height = grown.current.before;
      grown.current = null;
    }
    if (!shown || !box) return undefined;
    const style = getComputedStyle(element);
    for (const name of MIRRORED) box.style[name] = style[name];
    const scrollbar = element.offsetWidth - element.clientWidth - parseFloat(style.borderLeftWidth) - parseFloat(style.borderRightWidth);
    box.style.paddingRight = `${parseFloat(style.paddingRight) + Math.max(0, scrollbar)}px`;
    box.style.left = `${element.offsetLeft}px`;
    box.style.top = `${element.offsetTop}px`;
    box.style.width = `${element.offsetWidth}px`;
    // The composer grows with its text: let it grow with the spoken words too.
    const max = parseFloat(style.maxHeight) || Infinity;
    box.style.height = "auto";
    const needed = Math.min(box.scrollHeight, max);
    if (element.style.height && needed > element.offsetHeight) {
      const before = grown.current?.height === element.style.height ? grown.current.before : element.style.height;
      element.style.height = `${needed}px`;
      grown.current = { before, height: element.style.height };
    }
    box.style.height = `${element.offsetHeight}px`;
    // Keep the newest words in view.
    const end = box.querySelector(".nx-ghost-end");
    if (talking && end && end.offsetTop + end.offsetHeight > element.scrollTop + element.clientHeight) {
      element.scrollTop = end.offsetTop + end.offsetHeight - element.clientHeight;
    }
    // The box itself doesn't hold the spoken words yet, so it can't scroll as far as they go: the overlay does.
    const follow = () => (talking && end ? Math.max(element.scrollTop, end.offsetTop + end.offsetHeight - box.clientHeight) : element.scrollTop);
    box.scrollTop = follow();
    const sync = () => { box.scrollTop = follow(); };
    element.addEventListener("scroll", sync);
    return () => element.removeEventListener("scroll", sync);
  });
  useEffect(() => () => element?.classList.remove("nx-dict-masked", "is-talking"), [element]);

  if (!shown) return null;
  const value = element.value;
  if (talking) {
    const at = shiftAnchor(field.anchor.current.value, value, field.anchor.current.at);
    const parts = previewParts(value, at, live.stable, live.provisional);
    const revision = live.revision;
    let stable = parts.stable;
    let flash = null;
    if (revision && typeof revision.at === "number" && revision.to) {
      // Offsets are in the stable text; the joined copy may start with one space.
      const lead = stable.length - live.stable.length;
      const from = Math.max(0, revision.at + lead);
      const to = Math.min(stable.length, from + revision.to.length);
      if (to > from) { flash = stable.slice(from, to); stable = [stable.slice(0, from), stable.slice(to)]; }
    }
    return (
      <div ref={ghost} className="nx-dict-ghost" aria-hidden="true">
        <span>{parts.before}</span>
        {Array.isArray(stable) ? <span className="nx-ghost-stable">{stable[0]}<span key={revision.key} className="nx-ghost-revised">{flash}</span>{stable[1]}</span>
          : <span className="nx-ghost-stable">{stable}</span>}
        <span className="nx-ghost-provisional">{parts.provisional}</span>
        <span className="nx-ghost-end">{"​"}</span>
        <span>{parts.after}</span>
        {"\n"}
      </div>
    );
  }
  const start = Math.min(shimmer.start, value.length);
  const end = Math.min(shimmer.end, value.length);
  return (
    <div ref={ghost} className="nx-dict-ghost is-settled" aria-hidden="true">
      <span>{value.slice(0, start)}</span>
      <span key={shimmer.key} className="nx-ghost-revised">{value.slice(start, end)}</span>
      <span>{value.slice(end)}</span>
      {"\n"}
    </div>
  );
}

const LIVE_LABEL = { starting: "Listening…", listening: "Listening…", finishing: "Writing…" };

/** Above the box: waveform, state, spoken commands as chips; afterwards Undo, name fixes, language, send preview. */
export function DictationStrip({ dictation }) {
  const { state, live, levels, cancel, clear, notice, sending } = dictation;
  const canvas = useRef(null);
  const talking = ["starting", "listening", "finishing"].includes(state.status);
  const inBox = Boolean(dictation.field?.inputRef.current?.isConnected);
  useEffect(() => {
    if (!talking) return undefined;
    let frame = 0;
    const draw = () => {
      const element = canvas.current;
      if (element) {
        // Drawn at the screen's pixel density, each bar on whole pixels and centred on the middle line, so the
        // wave is crisp and sits in the exact middle of the strip.
        const scale = Math.max(1, Math.round(window.devicePixelRatio || 1));
        const cssWidth = element.clientWidth || 96;
        const cssHeight = element.clientHeight || 24;
        if (element.width !== cssWidth * scale || element.height !== cssHeight * scale) { element.width = cssWidth * scale; element.height = cssHeight * scale; }
        const context = element.getContext("2d");
        context.setTransform(scale, 0, 0, scale, 0, 0);
        context.clearRect(0, 0, cssWidth, cssHeight);
        context.fillStyle = getComputedStyle(element).color;
        const row = levels.current;
        const step = cssWidth / Math.max(1, row.length);
        const barWidth = Math.max(1, Math.round(step * 0.55));
        row.forEach((level, index) => {
          const h = Math.max(2, Math.round(Math.min(1, Math.sqrt(level) * 1.4) * cssHeight / 2) * 2);
          const x = Math.round(index * step + (step - barWidth) / 2);
          const y = (cssHeight - h) / 2;
          if (context.roundRect) { context.beginPath(); context.roundRect(x, y, barWidth, h, Math.min(barWidth / 2, h / 2)); context.fill(); }
          else context.fillRect(x, y, barWidth, h);
        });
      }
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [talking, levels]);

  if (sending) return <SendPreview dictation={dictation} />;
  if (talking) {
    const words = live ? `${live.stable}${live.stable && live.provisional ? " " : ""}${live.provisional}` : "";
    const hint = state.status === "finishing" || state.kept || state.cold ? state.message : words && inBox ? LIVE_LABEL[state.status] : words ? "" : state.message;
    return (
      <div className={`nx-dictation-strip is-${state.status}${state.cold || state.waiting ? " is-cold" : ""}`} role="status" aria-live="polite">
        {state.flat ? <Icon as={Mic} size={13} /> : <canvas ref={canvas} width={96} height={24} aria-hidden="true" />}
        <span className={`nx-dictation-text${inBox || !words ? " is-hint" : ""}`}>
          {inBox || !words ? hint : <><span>{live.stable}</span> <span className="nx-ghost-provisional">{live.provisional}</span></>}
        </span>
        {live?.commands?.length ? (
          <span className="nx-dictation-chips">{live.commands.map((op, index) => <span key={`${op}${index}`} className="nx-dictation-chip">{COMMAND_LABELS[op] || op}</span>)}</span>
        ) : null}
        <CloseButton size="xs" className="nx-dictation-cancel" onClick={cancel} title={state.waiting ? "Stop (Esc). The recording is kept." : state.status === "finishing" ? "Stop writing (Esc)" : "Cancel (Esc)"} label="Cancel dictation" />
      </div>
    );
  }
  if (notice) return <DictationNotice dictation={dictation} />;
  if (!state.message && dictation.unfinished) return (
    <div className="nx-dictation-note is-unfinished" role="status">
      <Icon as={Mic} size={13} /><span>A dictation wasn't written ({takeLength(dictation.unfinished)}). It's saved on this device until {keptUntil(dictation.unfinished)}.</span>
      <Button size="sm" variant="outline" onClick={() => void dictation.recover()}>Write it here</Button>
      <ConfirmInPlace key={dictation.unfinished.id} question="Delete this recording?" confirmLabel="Delete" doneText="Recording deleted" onConfirm={dictation.forget}>
        {ask => <Button size="sm" variant="ghost" onClick={ask}>Delete</Button>}
      </ConfirmInPlace>
    </div>
  );
  if (!state.message) return null;
  return (
    <div className={`nx-dictation-note${state.status === "error" ? " is-error" : state.tone === "warn" ? " is-warn" : ""}`} role={state.status === "error" ? "alert" : "status"}>
      <Icon as={Mic} size={13} /><span>{state.message}</span>
      {state.canRetry ? <Button size="sm" variant="ghost" onClick={dictation.retry}>Try again</Button> : null}
      {state.setUp ? <Button size="sm" variant="outline" onClick={() => void setUpSpeech()}>Set up speech</Button> : null}
      <CloseButton size="xs" label="Dismiss" onClick={clear} />
    </div>
  );
}

function DictationNotice({ dictation }) {
  const { notice, undo, redo, dismiss } = dictation;
  const [namesOpen, setNamesOpen] = useState(false);
  const namesButton = useRef(null);
  const closeNames = useCallback(() => setNamesOpen(false), []);
  const fixes = (notice.fixes || []).filter(fix => fix.kind === "name");
  const done = notice.done || [];
  return (
    <div className={`nx-dictation-note is-after${notice.tone === "warn" ? " is-warn" : ""}`} role="status" aria-live="polite">
      {notice.busy ? <Spinner size={12} /> : <Icon as={Mic} size={13} />}
      <span className="nx-dictation-after">
        {notice.text ? <span className="nx-dictation-msg">{notice.text}</span> : null}
        {done.map((op, index) => <span key={`${op}${index}`} className="nx-dictation-chip is-done">{COMMAND_LABELS[op] || op}</span>)}
        {fixes.map(fix => <span key={`${fix.from}${fix.to}`} className="nx-dictation-fix" title="Name fixed from what was heard">{fix.from} → <strong>{fix.to}</strong></span>)}
        {notice.language ? <span className="nx-dictation-lang">{notice.language}</span> : null}
        {!notice.text && !done.length && !fixes.length && !notice.language ? <span>Inserted.</span> : null}
      </span>
      {notice.undo ? <Button size="sm" variant="ghost" icon={Undo2} onClick={undo}>Undo</Button> : null}
      {notice.redo ? <Button size="sm" variant="ghost" onClick={() => redo(notice.redo)}>Redo</Button> : null}
      <button ref={namesButton} type="button" className="nx-dictation-names-btn" aria-label="Names Neyvia should write correctly" title="Names" onClick={() => { dictation.keepNotice?.(); setNamesOpen(open => !open); }}>
        <Icon as={BookA} size={13} />
      </button>
      <CloseButton size="xs" label="Dismiss" onClick={dismiss} />
      <NamesPopover anchor={namesButton} open={namesOpen} onClose={closeNames} />
    </div>
  );
}

function SendPreview({ dictation }) {
  const { sending, stopSending, sendNow } = dictation;
  const [left, setLeft] = useState(() => Math.max(0, sending.until - Date.now()));
  useEffect(() => {
    const timer = setInterval(() => setLeft(Math.max(0, sending.until - Date.now())), 100);
    return () => clearInterval(timer);
  }, [sending.until]);
  return (
    <div className="nx-dictation-note is-sending" role="status" aria-live="assertive" style={{ "--nx-send-ms": `${SEND_PREVIEW_MS}ms` }}>
      <Icon as={Send} size={13} />
      <span>Sending in {Math.ceil(left / 1000)} s. Check the text, or stop.</span>
      <Button size="sm" variant="outline" onClick={stopSending}>Stop (Esc)</Button>
      <Button size="sm" variant="primary" onClick={sendNow}>Send now</Button>
      <i className="nx-send-progress" aria-hidden="true" />
    </div>
  );
}

/** Names Neyvia writes correctly: built-ins and Paul's own "when I say X, write Y". */
function NamesPopover({ anchor, open, onClose }) {
  const [names, setNames] = useState(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ from: "", to: "" });
  useEffect(() => {
    if (!open) return;
    setError("");
    dictationNames({ action: "list" }).then(answer => setNames(answer?.names || []), failure => setError(failure.message));
  }, [open]);
  const change = async payload => {
    setError("");
    try { const answer = await dictationNames(payload); setNames(answer?.names || []); return true; }
    catch (failure) { setError(failure.message); return false; }
  };
  const add = async event => {
    // The popover renders in a portal, but React still bubbles its submit to the composer's <form>: without this,
    // Enter here also sent the prompt.
    event.preventDefault();
    event.stopPropagation();
    if (!form.from.trim() || !form.to.trim()) return;
    if (await change({ action: "add", from: form.from.trim(), to: form.to.trim() })) setForm({ from: "", to: "" });
  };
  return (
    <Popover anchor={anchor} open={open} onClose={onClose} placement="top-end" width={340} label="Names" className="nx-names-pop">
      <div className="nx-names" onKeyDown={event => { if (event.key !== "Escape") event.stopPropagation(); }}>
        <strong>Names Neyvia writes correctly</strong>
        <p>When dictation hears a sound-alike, it writes the name.</p>
        <ul className="nx-names-list nx-scroll">
          {names == null && !error ? <li className="is-muted"><Spinner size={11} /> Loading…</li> : null}
          {(names || []).map(name => (
            <li key={name.to}>
              <span className="nx-names-to">{name.to}</span>
              <span className="nx-names-from">{(name.from || []).join(", ")}</span>
              {!name.builtin ? (
                <CloseButton size="xs" label={`Remove ${name.to}`} onClick={() => void change({ action: "remove", to: name.to })} />
              ) : null}
            </li>
          ))}
        </ul>
        <form className="nx-names-add" onSubmit={add}>
          <input className="nx-input" placeholder="When I say…" aria-label="Heard as" value={form.from} onChange={event => setForm(current => ({ ...current, from: event.target.value }))} />
          <input className="nx-input" placeholder="write" aria-label="Write" value={form.to} onChange={event => setForm(current => ({ ...current, to: event.target.value }))} />
          <Button size="sm" type="submit" disabled={!form.from.trim() || !form.to.trim()}>Add</Button>
        </form>
        {error ? <p className="nx-names-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      </div>
    </Popover>
  );
}

export { micMessage };



// ---------------------------------------------------------------- any text field

let anyFieldRef = null; // the shared field target's ref, so the keyboard never picks it with no field focused
const TYPED = new Set(["", "text", "search", "url", "email", "tel"]);
function editable(element) {
  if (!element || element.disabled || element.readOnly) return false;
  if (element.isContentEditable) return true;
  if (element.tagName === "TEXTAREA") return true;
  return element.tagName === "INPUT" && TYPED.has((element.getAttribute("type") || "").toLowerCase());
}
const ownedByTarget = element => targets.some(target => target.containerRef !== anyFieldRef && target.containerRef?.current?.contains(element));

/** Put dictated text at the field's caret the way typing would, so React and plain inputs both see it. False: the field is gone. */
function insertInto(element, text, caret) {
  if (!text) return true;
  if (!element?.isConnected) return false;
  element.focus({ preventScroll: true });
  if (element.isContentEditable) {
    if (!element.contains(document.activeElement)) return false;  // it can't be typed into now, and another box must not get the words
    document.execCommand("insertText", false, text);
    return true;
  }
  const value = element.value || "";
  const start = Math.min(caret?.start ?? value.length, value.length);
  const end = Math.min(caret?.end ?? start, value.length);
  const before = value.slice(0, start);
  const spaced = (before && !/\s$/.test(before) ? " " : "") + text;
  const next = before + spaced + value.slice(end);
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value")?.set;
  if (setter) setter.call(element, next); else element.value = next;
  element.dispatchEvent(new Event("input", { bubbles: true }));
  const at = start + spaced.length;
  try { element.setSelectionRange(at, at); } catch { /* email/url inputs have no selection */ }
  return true;
}

// Following a field: each frame while it moves (a page sliding in), then a few times a second.
const SETTLE_MS = 400, FOLLOW_MS = 200;
const BUBBLE_WIDTH = 420; // its widest, in nxDictation.css
const onScreen = element => element.isConnected && (element.checkVisibility?.() ?? true);
const covered = element => Boolean(element.closest("[inert]"));  // still there, with another page over it
const samePlace = (a, b) => a === b || Boolean(a && b) && ["top", "left", "right", "bottom"].every(side => a[side] === b[side]);

/**
 * Dictation in every other text field (search, settings, rename boxes, editors): a small mic appears beside the
 * focused field, and Ctrl+Shift+Space works there too. Boxes with their own dictation keep theirs.
 */
export function AnyFieldDictation() {
  const field = useRef(null);
  const caret = useRef(null);
  const [rect, setRect] = useState(null);
  const dictation = useDictation({
    containerRef: field, kind: "field",
    onText: (text, info) => { const placed = insertInto(field.current, text, caret.current); if (!placed) notPlaced(info); return placed; },
  });
  const { state, live, cancel } = dictation;
  const stranded = useRef(null);
  stranded.current = dictation.strand;
  const talking = ["starting", "listening", "finishing"].includes(state.status);

  useEffect(() => {
    anyFieldRef = field;
    const self = () => targets.find(item => item.containerRef === field);
    let shown = null, timer = 0, frame = 0, moving = 0, gone = 0;
    const show = next => { if (samePlace(shown, next)) return false; shown = next; setRect(next); return true; };
    const place = () => {
      const element = field.current;
      if (!element || !onScreen(element)) return show(null);
      const box = element.getBoundingClientRect();
      if (box.width <= 40 || box.height <= 12) return show(null);
      // Scrolled away under a bar, or behind a dialog: no button there. While someone talks it stays: it is how to stop.
      const x = box.left + box.width / 2, y = box.top + box.height / 2;
      const over = self()?.busy() ? null : document.elementFromPoint(x, y);
      if (over && !element.contains(over) && !over.contains(element) && !over.closest(".nx-anyfield")) return show(null);
      return show({ top: box.top, left: box.left, right: box.right, bottom: box.bottom, height: box.height });
    };
    const rest = () => { clearTimeout(timer); cancelAnimationFrame(frame); timer = frame = 0; };
    const release = () => { rest(); leave(field.current); field.current = null; show(null); };
    // A field moves when its page slides in or loads, shrinks when a clear button appears, and can leave without an
    // event: while one is held, look where it is.
    const follow = () => {
      rest();
      const element = field.current;
      if (!element) return;
      if (place()) moving = performance.now() + SETTLE_MS;
      // Twice in a row, so a field drawn again in the same place is not taken for gone.
      const there = onScreen(element);
      gone = there && !covered(element) ? 0 : gone + 1;
      if (gone > 1 && !there) {
        if (self()?.talking()) stranded.current();
        release();
        return;
      }
      if (gone > 1 && !self()?.busy()) { release(); return; }
      if (gone === 2) stranded.current(true);
      if (performance.now() < moving) frame = requestAnimationFrame(follow);
      else timer = setTimeout(follow, FOLLOW_MS);
    };
    const remember = () => {
      const element = field.current;
      if (element && !element.isContentEditable) caret.current = { start: element.selectionStart, end: element.selectionEnd };
    };
    const onFocusIn = event => {
      const element = event.target;
      if (!editable(element) || ownedByTarget(element) || element.closest("[data-nx-no-dictation]")) return;
      if (self()?.busy()) return;  // words already on their way to this field
      leave(field.current);
      field.current = element;
      // The mic sits inside the field's right edge: the field makes room for it, so typed words and a search box's
      // own clear button stay beside the mic instead of under it.
      element.setAttribute("data-nx-mic", "");
      remember();
      gone = 0; moving = performance.now() + SETTLE_MS;
      follow();
    };
    const onFocusOut = event => {
      if (event.target !== field.current) return;
      remember();
      // Leave the mic in place a moment: clicking it, or a dictation still being written, keeps the field.
      setTimeout(() => {
        if (document.activeElement !== field.current && !self()?.busy()) release();
      }, 200);
    };
    const onSelect = () => { if (document.activeElement === field.current) remember(); };
    const leave = element => element?.removeAttribute?.("data-nx-mic");
    document.addEventListener("focusin", onFocusIn, true);
    document.addEventListener("focusout", onFocusOut, true);
    document.addEventListener("selectionchange", onSelect);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      document.removeEventListener("focusin", onFocusIn, true);
      document.removeEventListener("focusout", onFocusOut, true);
      document.removeEventListener("selectionchange", onSelect);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      rest();
    };
  }, []);

  const message = state.status === "error" || (state.message && !talking && state.tone === "warn") ? state.message : "";
  if (!rect && !talking && !message) return null;
  const size = Math.max(20, Math.min(26, Math.floor(((rect?.height || 26) - 6) / 2) * 2));  // even, so the icon lands on whole pixels
  const words = live ? `${live.stable}${live.stable && live.provisional ? " " : ""}${live.provisional}` : "";
  // A field near the left edge (the sidebar's search): its bubble opens to the right, from the edge.
  const intoView = rect && rect.right < BUBBLE_WIDTH + 12 ? { right: "auto", left: `calc(100% - ${Math.round(rect.right) - 12}px)` } : null;
  return (
    <div className="nx-anyfield" style={rect ? { top: Math.round(rect.top + rect.height / 2), left: Math.round(rect.right) - 4 } : { display: "none" }}>
      <MicButton dictation={dictation} size={size} />
      {talking || message ? (
        <div className={`nx-anyfield-bubble${message ? " is-error" : ""}`} role="status" aria-live="polite"
          style={rect ? { top: `calc(50% + ${Math.round(rect.height / 2) + 6}px)`, ...intoView } : undefined}>
          <span>{message || words || state.message || LIVE_LABEL[state.status]}</span>
          {state.setUp ? <Button size="sm" variant="outline" onPointerDown={event => event.preventDefault()} onClick={() => void setUpSpeech()}>Set up speech</Button> : null}
          <CloseButton size="chip" label={talking ? "Cancel dictation" : "Dismiss"} onPointerDown={event => event.preventDefault()} onClick={() => (talking ? cancel() : dictation.clear())} />
        </div>
      ) : null}
    </div>
  );
}
