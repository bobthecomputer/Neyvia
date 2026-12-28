import { backendBase, callNx, desktopService, isDesktopApp } from "./nxApi.js";
import { followMic, micLabel, onOtherMic } from "./nxFollowMic.js";
import { getOs, subscribeOs } from "./nxOsStore.js";
import { createDictation } from "../neyviaDictation.js";
import { normalizeAnswer } from "./nxDictationEdit.js";
import { joinAnswers, splitAtPauses } from "./nxDictationParts.js";
import { takeLength } from "./nxDictationVault.js";

// Prompt dictation with the local Phonon-2 engine (French and mixed speech go to Qwen, chosen by the backend).
// The microphone is resampled to 16 kHz mono 16-bit here and sent in 250 ms pieces while Paul speaks; each answer
// carries the stable words and the grey provisional ones. On release only the last piece is left to decode.
// Browser/phone: /api/ui/dictation/stream. Desktop app: dictation_stream_command through the bridge.

export const RATE = 16000;
const PIECE_MS = 250;
const KEEP_MIC_MS = 20000; // the mic stays open this long after a dictation, so the next one starts at once

// ---------------------------------------------------------------- audio worklet (inline, no extra file)

const WORKLET = `
class NxPcm extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.ratio = sampleRate / ${RATE};
    this.acc = 0; this.sum = 0; this.n = 0;
    this.out = new Int16Array(320); this.len = 0; this.level = 0;  /* 20 ms per message: little is left to flush on release */
    this.port.onmessage = event => { if (event.data === "flush") this.flush(true); };
  }
  push(value) {
    const clipped = Math.max(-1, Math.min(1, value));
    this.out[this.len++] = clipped < 0 ? clipped * 32768 : clipped * 32767;
    this.level = Math.max(this.level, Math.abs(clipped));
    if (this.len === this.out.length) this.flush(false);
  }
  flush(final) {
    const pcm = this.out.slice(0, this.len);
    this.port.postMessage({ pcm, level: this.level, final }, [pcm.buffer]);
    this.len = 0; this.level = 0;
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    if (this.ratio === 1) { for (let i = 0; i < channel.length; i++) this.push(channel[i]); return true; }
    // Box-filter decimation: average each output period (good enough for speech at 48 -> 16 kHz).
    for (let i = 0; i < channel.length; i++) {
      this.sum += channel[i]; this.n += 1; this.acc += 1;
      if (this.acc >= this.ratio) { this.acc -= this.ratio; this.push(this.sum / this.n); this.sum = 0; this.n = 0; }
    }
    return true;
  }
}
registerProcessor("nx-pcm", NxPcm);
`;

let shared = null; // { context, stream, source, releaseTimer }
let prepared = null; // Promise<AudioContext> with the worklet loaded, made ahead of the first press

async function makeContext(rate) {
  const context = rate ? new AudioContext({ sampleRate: rate, latencyHint: "interactive" }) : new AudioContext({ latencyHint: "interactive" });
  const url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
  try { await context.audioWorklet.addModule(url); }
  catch (error) { void context.close().catch(() => {}); throw error; }
  finally { URL.revokeObjectURL(url); }
  return context;
}

/** Create the 16 kHz audio context and load the worklet before the press (hover, focus): ~100-200 ms saved. */
export function prepareAudio() {
  if (!prepared && typeof AudioContext !== "undefined") {
    prepared = makeContext(RATE).catch(() => makeContext(0));
    prepared.catch(() => { prepared = null; });
  }
  return prepared;
}

const MIC = { audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } };

/** The microphone macOS uses now, by name; "" when there is nobody to ask (a phone or browser has its own). */
async function currentMic() {
  if (!isDesktopApp() || !desktopService()) return "";
  const response = await fetch(`${serviceBase()}/api/ui/dictation/microphone`, { credentials: credentials(), signal: AbortSignal.timeout(1500) });
  return response.ok ? (await response.json())?.data?.name || "" : "";
}

async function openMic(user) {
  // Kept open from the last dictation, but the Mac may have changed microphone since.
  if (shared?.stream?.active && onOtherMic(micLabel(shared.stream), await currentMic().catch(() => ""))) releaseMicNow();
  if (shared?.stream?.active) {
    clearTimeout(shared.releaseTimer);
    shared.user = user;
    if (shared.context.state !== "running") await shared.context.resume();
    return shared;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    throw Object.assign(new Error(isDesktopApp() ? "Neyvia can't reach the microphone. Restart Neyvia, then try again." : window.isSecureContext ? "This browser has no microphone access." : "The microphone needs a secure page: open Neyvia with its https address."), { code: "no_mic" });
  }
  // The mic and graph start together. The graph can fail before permission
  // resolves. Release that stream even if it arrives after the error.
  const request = navigator.mediaDevices.getUserMedia(MIC);
  try {
    const [stream, ready] = await Promise.all([request, prepareAudio()]);
    return await connectMic(user, stream, ready);
  } catch (error) {
    void request.then(stream => stream.getTracks().forEach(track => track.stop()), () => {});
    throw error;
  }
}

async function connectMic(user, stream, ready) {
  let context = ready;
  let source;
  try { source = context.createMediaStreamSource(stream); } catch {
    // Firefox refuses a 16 kHz context with a 48 kHz mic: use the device rate and decimate in the worklet.
    prepared = null;
    void context.close();
    context = await makeContext(0);
    prepared = Promise.resolve(context);
    source = context.createMediaStreamSource(stream);
  }
  if (context.state !== "running") {
    // Audio only runs after a click or key press on the page; never wait forever for it.
    await Promise.race([context.resume(), new Promise(resolve => setTimeout(resolve, 3000))]);
    if (context.state !== "running") {
      throw Object.assign(new Error(`${isDesktopApp() ? "Audio is" : "The browser kept audio"} paused. Click the mic to start.`), { code: "audio_paused" });
    }
  }
  shared = { context, stream, source, releaseTimer: 0, user };
  return shared;
}

function closeMic(mic) {
  mic.stream.getTracks().forEach(track => track.stop());
  try { mic.source.disconnect(); } catch { /* already */ }
  void mic.context.suspend();  // kept (with its worklet) for the next dictation
  if (shared === mic) shared = null;
}

/** `user` is done with the microphone. warm: it stays open a little, so the next words start at once. A dictation that
 *  began meanwhile has it now, and keeps it. */
function releaseMic(user, warm) {
  if (!shared || shared.user !== user) return;
  clearTimeout(shared.releaseTimer);
  const mic = shared;
  mic.user = null;
  if (warm && !document.hidden) mic.releaseTimer = setTimeout(() => closeMic(mic), KEEP_MIC_MS);
  else closeMic(mic);
}
// Nobody is speaking and the page is out of sight: the microphone's light goes off too.
globalThis.document?.addEventListener("visibilitychange", () => { if (document.hidden && shared && !shared.user) releaseMicNow(); });

export function releaseMicNow() {
  if (!shared) return;
  clearTimeout(shared.releaseTimer);
  closeMic(shared);
}

// ---------------------------------------------------------------- transport

function concat(chunks, total) {
  const out = new Int16Array(total);
  let at = 0;
  for (const chunk of chunks) { out.set(chunk, at); at += chunk.length; }
  return out;
}

function base64(int16) {
  const bytes = new Uint8Array(int16.buffer, int16.byteOffset, int16.byteLength);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

// The desktop app streams to its PC service over HTTP like a browser (its per-call bridge can't hold a stream);
// the bridge is used only while the desktop page runs its built-in copy without a service.
const viaBridge = () => isDesktopApp() && !desktopService();
const serviceBase = () => backendBase() || (isDesktopApp() ? desktopService() : "");
const credentials = () => (isDesktopApp() ? "omit" : "include");

async function postAudio(url, body, { signal } = {}) {
  let response;
  try {
    response = await fetch(url, { method: "POST", body, signal, credentials: credentials(), headers: { "Content-Type": "application/octet-stream" } });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw Object.assign(new Error("The speech engine can't be reached."), { code: "engine_off" });
  }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok || answer.ok === false) {
    const message = answer.error || (response.status >= 500 ? "Neyvia didn't answer (it may be restarting)." : `Dictation failed (HTTP ${response.status}).`);
    throw Object.assign(new Error(message), { code: answer.code || (response.status === 503 ? "engine_busy" : ""), httpStatus: response.status });
  }
  return answer.data ?? answer;
}

/** Engine state; start=true starts it when it is off. Desktop answers include the engine URL. */
export async function engineStatus({ start = false, probe = false, retry = false } = {}) {
  const signal = AbortSignal.timeout(10000);
  if (viaBridge()) return callNx("dictation_status_command", { start, probe, retry }, { signal });
  const query = [start && "start=1", probe && "probe=1", retry && "retry=1"].filter(Boolean).join("&");
  const response = await fetch(`${serviceBase()}/api/ui/dictation/status${query ? `?${query}` : ""}`, { credentials: credentials(), signal });
  const answer = await response.json();
  if (!response.ok || answer.ok === false) {
    const message = answer.loginRequired ? "You're signed out of Neyvia. Sign in again to dictate." : answer.error || "Dictation status failed";
    throw Object.assign(new Error(message), { code: answer.loginRequired ? "login_required" : answer.code || "", httpStatus: response.status });
  }
  const status = answer.data ?? answer;
  if (typeof status?.state !== "string") throw new Error("Dictation status couldn't be read.");
  return status;
}

// Every client streams through the backend, so the prompt policy (stable words, commands, language, names)
// is the same everywhere and the backend keeps the audio for a French re-decode.
async function postStream(sid, op, seq, body, signal) {
  if (viaBridge()) return callNx("dictation_stream_command", { sid, op, seq, pcm: body.length ? base64(body) : "" }, { signal });
  return postAudio(`${serviceBase()}/api/ui/dictation/stream/${sid}/${op}?seq=${seq}`, body, { signal });
}

/** One-shot decode of a whole recording (the engine cuts long audio at pauses). Same finish-shaped answer, no sid. */
async function postWhole(pcm, signal) {
  if (viaBridge()) return callNx("dictation_transcribe_command", { pcm: base64(pcm) }, { signal });
  return postAudio(`${serviceBase()}/api/ui/dictation/transcribe`, pcm, { signal });
}

/** Decode a finished dictation again with the engine the backend chose (French / mixed → Qwen). */
export function redecodeDictation(sid) {
  return callNx("dictation_redecode_command", { sid });
}

/** Choose where speech is turned into words (local | openai | codex | browser). Returns {settings, status}. */
export async function saveDictationSettings(settings) {
  if (viaBridge()) return callNx("dictation_settings_command", { settings });
  const response = await fetch(`${serviceBase()}/api/ui/dictation/settings`, {
    method: "POST", credentials: credentials(), headers: { "Content-Type": "application/json" }, body: JSON.stringify({ settings }),
  });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok || answer.ok === false) throw Object.assign(new Error(answer.error || "Dictation settings couldn't be saved."), { httpStatus: response.status });
  return answer.data;
}

/** The same prompt policy for text that didn't come from the engine (the browser's speech input). */
export function processSpoken(text, engine = "browser") {
  return callNx("dictation_process_command", { text, final: true, engine });
}

/** Paul's names list (sound-alike fixes). action: list | add | remove. */
export function dictationNames(payload = { action: "list" }) {
  return callNx("dictation_names_command", payload);
}

// ---------------------------------------------------------------- one dictation

const WHOLE_MAX_S = 28;  // a recording held while the engine loaded: up to this, one finish call; longer, the one-shot path
const COLD_MESSAGE = "The speech model is starting. Keep talking: your words are kept and written when it's ready.";
const LISTENING = "Listening… Press Stop to insert, Esc to cancel.";
const MIC_ASLEEP = "The microphone is paused. Neyvia is waking it…";
const MIC_GONE_MS = 2500;    // a phone mutes the microphone for a moment and gives it back; longer than this, it is gone
const KEPT_MESSAGE = "Keep talking: your words are kept and written when you stop.";
const micWait = () => `Waiting for the microphone. Allow it if your ${isDesktopApp() ? "computer" : "browser"} asks.`;
const MIC_WAIT_MS = 400;     // a microphone usually opens faster than this; slower means it is asking for permission
const LOST_CODES = new Set(["engine_off", "engine_busy"]);
// The service takes 20 minutes of sound in one stream and in one recording. A longer dictation goes on in a fresh
// stream at the first pause after TURN_S (at TURN_BY_S without one), and a kept recording is written in parts.
const TURN_S = 15 * 60, TURN_BY_S = 19 * 60, QUIET = 0.02;
const PART_S = 10 * 60, PART_LOOK_S = 60;
const SPARE_S = 5;           // more speech than this is never thrown away by one key: it stays on this device
const newSid = () => (crypto.randomUUID?.() || `${Date.now()}${Math.random()}`).replace(/[^A-Za-z0-9]/g, "").slice(0, 24);

/**
 * Start one dictation. The mic opens at once; `status` (an engine status or a promise of one) decides how the audio
 * travels: "ready" streams it live (grey words while talking); "starting" / "loading" / "off" keeps every sample
 * and decodes it once the engine is up (waitReady); anything else calls onUnavailable(status) and stops quietly.
 * If the engine goes away mid-dictation (it idled out, or restarted), the audio is kept the same way.
 * Callbacks: onState({status, message, cold?, waiting?}), onLevel(0..1), onPartial(answer), onFinal(answer, info).
 * info.cut: it stopped by itself, so the words can be half a sentence: show them, never send or run them.
 * onFinal returns false when the words had nowhere to go: the recording then stays on this device.
 * answer is normalised (nxDictationEdit.normalizeAnswer): {stable, provisional, revision, segments, text, language, route,
 * redecode, route_note, fixes}. take (nxDictationVault.keepTake) keeps the audio on this device until its words are written;
 * recorded is such a kept recording: no mic opens, retry() writes it out. Returns { sid, stop(), cancel() }. status: starting | listening | finishing | idle | error.
 */
export function startDictation({ status, waitReady, wakeEngine, onUnavailable, explain, onState, onLevel, onPartial, onFinal, log, take = null, recorded = null }) {
  const pressed = performance.now();
  let sid = newSid();
  const chunks = [];
  let total = 0;
  let pending = [];
  let pendingLength = 0;
  let seq = 0;
  let queue = Promise.resolve();
  let failed = null;
  let done = false;
  let firstAudio = 0;
  let mic = null;
  let node = null;
  let stopping = false;
  let mode = "deciding";  // deciding | live | held (engine not up: keep everything) | unavailable
  let heldSince = 0;      // when the audio started being held, for the log
  let streamed = false;   // some audio already went to the engine under this sid
  let cold = true;        // held because the engine is not up; false: it refused a piece, and only the live words stop
  let sent = 0;           // samples that went out under this sid
  let loudest = 0;        // in the piece being filled, to find a pause
  const written = [];     // answers for a long dictation's earlier streams, already final
  const replayed = [];    // parts of a kept recording already written, so Try again goes on where it stopped
  let troubled = false;   // it failed once and said so: the recording stays whatever is pressed next
  let settled = false;    // its words were handed over: nothing is left to keep or drop
  let sawWords = false;   // words showed while talking
  let lost = false;       // the microphone went away: what was heard is written, and it says so
  let lastHeard = 0, watching = 0;
  const me = {};          // who has the microphone
  const abort = new AbortController();
  if (recorded) { chunks.push(recorded); total = recorded.length; done = true; mode = "held"; }
  else onState({ status: "starting", message: "Listening…" });

  const listening = () => onState(mode !== "held" ? { status: "listening", message: LISTENING }
    : cold ? { status: "listening", message: COLD_MESSAGE, cold: true } : { status: "listening", message: KEPT_MESSAGE, kept: true });
  const hold = (lost = true) => {
    if (mode === "held") return;
    mode = "held";
    cold = lost;
    heldSince = performance.now();
    written.length = 0;  // the whole recording is written at the end, so nothing is written twice
    if (lost) wakeEngine?.();
    if (!done && mic) listening();
  };

  const timing = { sentAt: 0 };
  const send = (op, body, going = op === "append") => {  // going: Paul is still talking, more follows
    const number = seq++;
    const id = sid;
    const job = queue.then(() => {
      if (op === "finish") timing.sentAt = performance.now();
      if (failed || (mode === "held" && going)) return null;
      streamed = true;
      return postStream(id, op, number, body, abort.signal);
    });
    queue = job.catch(error => {
      if (error?.name === "AbortError") return;
      // The engine went away (idle exit, restart), is loading again or refused a piece: keep the audio and write the
      // whole recording once Paul stops. Only a sign-in that ended can't be helped by waiting.
      if (going && ![401, 403].includes(error?.httpStatus)) hold(LOST_CODES.has(error?.code));
      else failed = failed || error;
    });
    return job;
  };
  // This stream is nearly full: finish it with this piece and go on under a new sid. What it heard stays in `written`.
  const turnOver = piece => {
    const job = send("finish", piece, true).then(answer => { if (answer && mode === "live") written.push(normalizeAnswer(answer, true)); });
    queue = Promise.all([queue, job.catch(() => {})]);
    sid = newSid(); seq = 0; sent = 0;
    return job;
  };
  // One append in flight at a time: when the engine is slow (CPU, or busy decoding), the audio that arrives meanwhile
  // goes out as one bigger piece instead of a queue of small ones, so release never waits behind a backlog.
  let inFlight = false;
  const flushPiece = () => {
    if (!pendingLength || mode !== "live" || inFlight || done) return;  // deciding / held: everything stays in `chunks`
    const piece = concat(pending, pendingLength);
    const pause = loudest < QUIET;
    pending = []; pendingLength = 0; loudest = 0;
    inFlight = true;
    sent += piece.length;
    void (sent >= TURN_BY_S * RATE || (pause && sent >= TURN_S * RATE) ? turnOver(piece) : send("append", piece))
      .then(answer => {
        if (done || !answer || mode !== "live") return;
        const words = joinAnswers([...written, normalizeAnswer(answer)]);
        if (!sawWords && (words.stable || words.provisional)) {
          sawWords = true;
          take?.heard?.();
        }
        onPartial(words);
      })
      .catch(() => {})
      .finally(() => { inFlight = false; if (pendingLength >= RATE * PIECE_MS / 1000) flushPiece(); });
  };

  let unfollow = null;
  const teardown = (warm = false) => {
    clearInterval(watching);
    unfollow?.();
    take?.flush?.();  // the last part-second too, before anything can go wrong
    try { mic?.source.disconnect(node); } catch { /* already disconnected */ }
    if (node) node.port.onmessage = null;
    releaseMic(me, warm && !lost);
  };
  // A microphone can go away without a word: unplugged, a phone call, a locked phone. It never counts as listening then.
  let asleep = 0;
  const watchMic = () => {
    if (done || !mic) return;
    const track = mic.stream.getAudioTracks()[0];
    if (!track || track.readyState === "ended") { lost = true; void api.stop(); return; }
    const now = performance.now();
    if (!track.muted && now - lastHeard < 1000) { if (asleep) { asleep = 0; listening(); } return; }
    if (document.hidden) { asleep = 0; return; }  // nobody is looking: it gets its chance when the page is back
    if (!asleep) { asleep = now; onState({ status: "listening", message: MIC_ASLEEP, kept: true }); }
    void mic.context.resume().catch(() => {});
    if (now - asleep > MIC_GONE_MS) { lost = true; void api.stop(); }
  };

  let ready = null;
  let flushDone = null;
  const decided = Promise.resolve(status).then(current => current, error => ({ state: "unreachable", error: error?.message })).then(current => {
    if (mode !== "deciding") return;
    if (current?.state === "ready") {
      mode = "live";
      flushPiece();  // what was said while the status came back
    } else if (["checking", "starting", "loading", "warming", "off"].includes(current?.state)) {
      hold();
    } else {
      mode = "unavailable";
      if (done) return;
      done = true;
      abort.abort();
      // Not installed: a recording could never be written. An engine that failed can come back, so what was said stays.
      void (["missing", "disabled", "browser"].includes(current?.state) ? take?.drop() : take?.leave());
      void ready.then(() => teardown(), () => {});
      onUnavailable?.(current || {});
    }
  });

  // "Listening…" shows at once; a microphone that takes longer is asking for permission, and hears nothing until then.
  const asking = recorded ? 0 : setTimeout(() => { if (!mic && !done && !abort.signal.aborted) onState({ status: "starting", message: micWait(), opening: true }); }, MIC_WAIT_MS);
  ready = recorded ? Promise.resolve() : (async () => {
    try { mic = await openMic(me); } finally { clearTimeout(asking); }
    if (done || mode === "unavailable") { teardown(); return; }
    node = new AudioWorkletNode(mic.context, "nx-pcm");
    node.port.onmessage = event => {
      const { pcm, level } = event.data;
      lastHeard = performance.now();
      if (pcm.length) {
        if (!firstAudio) firstAudio = performance.now();
        chunks.push(pcm); total += pcm.length;
        take?.add(pcm);
        pending.push(pcm); pendingLength += pcm.length; loudest = Math.max(loudest, level);
        if (pendingLength >= RATE * PIECE_MS / 1000) flushPiece();
      }
      onLevel(level);
      if (event.data.final) flushDone?.();
    };
    mic.source.connect(node);
    if (isDesktopApp()) unfollow = followMic({ mic, nodes: () => [node], current: currentMic, open: () => navigator.mediaDevices.getUserMedia(MIC) });
    if (done) return;
    lastHeard = performance.now();
    watching = setInterval(watchMic, 500);
    listening();
  })().catch(error => {
    teardown();
    if (!abort.signal.aborted && !done) {
      done = true;
      onState({ status: "error", message: micMessage(error) });
    }
    throw error;
  });
  void ready.catch(() => {}); // failure is reported immediately, not only on release

  // The engine wasn't up while Paul talked: wait for it (cancellable), then decode the whole recording.
  const replay = async () => {
    const audioMs = Math.round(total * 1000 / RATE);
    const waited = performance.now();
    const audio = concat(chunks, total);
    const parts = splitAtPauses(audio, PART_S * RATE, PART_LOOK_S * RATE, RATE);
    written.length = 0;  // all of it is written here, also what an earlier stream already heard
    let readyFailures = 0;  // the engine said ready yet the decode was refused: waiting longer won't help
    for (;;) {
      const asked = performance.now();
      const engine = await waitReady(message => onState({ status: "finishing", message, waiting: true }), {
        signal: abort.signal, audioMs, timeoutMs: Math.max(0, 600000 - (performance.now() - waited)),
      });
      const wasReady = performance.now() - asked < 3000;
      const waitMs = Math.round(performance.now() - waited);
      if (streamed) { postStream(sid, "cancel", 0, new Int16Array(0)).catch(() => {}); sid = newSid(); }
      timing.sentAt = performance.now();
      streamed = true;
      try {
        while (replayed.length < parts.length) {
          onState({ status: "finishing", message: parts.length > 1 ? `Writing… part ${replayed.length + 1} of ${parts.length}` : "Writing…" });
          replayed.push(audio.length <= RATE * WHOLE_MAX_S
            ? await postStream(sid, "finish", 0, audio, abort.signal)
            : { ...(await postWhole(parts[replayed.length], abort.signal)), oneShot: true });
        }
        return { answer: joinAnswers(replayed.map(answer => normalizeAnswer(answer, true))), waitMs, startMs: engine?.startedInMs ?? null };
      } catch (error) {
        // Health can turn ready just before the decoder accepts its first
        // audio, or it can go asleep between the check and this request.
        // Keep the recording and wait again, not a failed first dictation.
        if (!LOST_CODES.has(error?.code) || abort.signal.aborted || performance.now() - waited >= 600000) throw error;
        // Twice refused by an engine that reports ready: stop "waiting" and offer Try again (the audio is kept),
        // instead of looping on "Waiting for the speech model" for up to 10 minutes.
        if (wasReady && ++readyFailures >= 2) throw error;
        onState({ status: "finishing", message: "The speech model is still starting. Your recording is kept and will be written when it's ready.", waiting: true });
        wakeEngine?.();
        await new Promise((resolve, reject) => {
          const cancel = () => { clearTimeout(timer); reject(Object.assign(new Error("Cancelled"), { name: "AbortError" })); };
          const timer = setTimeout(() => { abort.signal.removeEventListener("abort", cancel); resolve(); }, 1500);
          abort.signal.addEventListener("abort", cancel, { once: true });
          if (abort.signal.aborted) cancel();
        });
      }
    }
  };

  const finishWith = async (released, flushed, tail) => {
    try {
      await decided;
      if (mode === "unavailable") return;
      await queue;  // an append failing right now still switches to holding the audio
      let raw;
      let held = null;
      if (mode !== "held") {
        try { raw = await send("finish", tail); } catch (error) {
          if ((!LOST_CODES.has(error?.code) && error?.code !== "too_long") || abort.signal.aborted) throw error;
          failed = null;  // the engine went away right at the end: the whole recording is still here
          hold(error.code !== "too_long");
        }
      }
      if (mode === "held") {
        held = await replay();
        raw = held.answer;
      }
      const answered = performance.now();
      if (abort.signal.aborted) return;
      if (failed) throw failed;
      if (raw == null) throw Object.assign(new Error("The speech engine stopped."), { code: "engine_off" });
      const oneShot = raw.oneShot || written.length > 0;  // no single stream holds it all: nothing for the French check to reread
      const final = joinAnswers([...written, normalizeAnswer(raw, true)]);
      const heard = final.segments.length > 0;
      if (!heard && (sawWords || recorded || troubled)) {
        // Even a short phrase the person saw deserves a retry. An empty
        // replay isn't a completed part to reuse on the next attempt.
        replayed.length = 0;
        throw new Error(sawWords ? "The speech engine returned no words after showing a preview."
          : "The speech engine couldn't write this recording.");
      }
      if (explain) final.route_note = explain(final);
      if (lost) final.route_note = [heard ? "The microphone was disconnected. What you said until then is here."
        : "The microphone was disconnected before anything was heard. Connect it, then press Speak again.", final.route_note].filter(Boolean).join(" ");
      const entry = {
        at: new Date().toISOString(), engine: final.engine || "phonon2", audioMs: Math.round(total * 1000 / RATE),
        startMs: firstAudio ? Math.round(firstAudio - pressed) : null,
        releaseToTextMs: Math.round(performance.now() - released),
        flushMs: Math.round(flushed - released), requestMs: Math.round(answered - (held ? timing.sentAt : flushed)),
        queuedMs: timing.sentAt ? Math.round(timing.sentAt - flushed) : null,
        engineFinishMs: final.timings?.finish_ms ?? final.finish_ms, decodeMs: final.timings?.decode_ms ?? final.decode_ms,
        mode: held ? (oneShot ? "held-whole" : "held") : final.mode, device: final.device, language: final.language || null,
        heldMs: held ? Math.round(released - heldSince) : null, engineWaitMs: held ? held.waitMs : null, engineStartMs: held ? held.startMs : null,
        commands: final.segments.filter(segment => segment.type === "command").map(segment => segment.op),
      };
      const placed = onFinal(final, { ...entry, cut: lost, sid: oneShot ? null : sid }) !== false;
      settled = true;
      void (placed ? take?.drop() : take?.leave());  // its words are in the box now, or the recording stays to write them later
      // Measured once the text is on screen: the frame after it was inserted.
      let logged = false;
      const record = () => { if (logged) return; logged = true; log?.({ ...entry, releaseToTextMs: Math.round(performance.now() - released), hidden: document.hidden }); };
      requestAnimationFrame(record);
      setTimeout(record, 100);  // a hidden page has no frames
      onState(!placed ? { status: "idle", message: "" } : final.route_note ? { status: "idle", message: final.route_note, tone: "warn", noted: true } : { status: "idle", message: heard ? "" : "Nothing was heard. Try again a little closer to the mic." });
    } catch (error) {
      if (error?.name === "AbortError" || abort.signal.aborted) return;  // cancelled while waiting
      troubled = true;
      const message = error?.code === "engine_off" ? "The speech engine stopped." : error?.message || "Dictation failed.";
      // The audio is still here: offer to decode it again rather than asking Paul to say it all again.
      onState(total ? { status: "error", message: `${message}${/[.!?]$/.test(message) ? "" : "."} Your recording is kept (${takeLength({ samples: total })}).`, canRetry: true }
        : { status: "error", message });
    }
  };

  const api = {
    get sid() { return sid; },
    async stop() {
      if (done || stopping) return;  // a click's pointerdown and pointerup can both ask to stop
      stopping = true;
      const released = performance.now();
      try {
        await ready;
      } catch (error) {
        if (abort.signal.aborted) return;
        done = true;
        onState({ status: "error", message: micMessage(error) });
        return;
      }
      // Permission can resolve after Escape (or unmount) canceled this capture.
      // Its graph was never connected; never finish it or revive its UI state.
      if (abort.signal.aborted || mode === "unavailable") return;
      done = true;
      onState({ status: "finishing", message: "Writing…" });
      // The worklet posts every 20 ms; whatever it still holds is the last few ms after release.
      await new Promise(resolve => {
        const timer = setTimeout(resolve, 250);
        flushDone = () => { clearTimeout(timer); resolve(); };
        node.port.postMessage("flush");
      });
      flushDone = null;
      if (abort.signal.aborted) return;
      const flushed = performance.now();
      teardown(true);
      const tail = concat(pending, pendingLength);
      pending = []; pendingLength = 0;
      await finishWith(released, flushed, tail);
    },
    /** After a failed decode: the recording is still in memory, decode it again (waits for the engine if needed). */
    async retry() {
      if (!done || abort.signal.aborted || !total) return;
      failed = null;
      mode = "held";
      streamed = true;  // a fresh sid: the old one may be half-finished on the backend
      onState({ status: "finishing", message: "Trying again…" });
      const now = performance.now();
      await finishWith(now, now, new Int16Array(0));
    },
    /**
     * keep: the page or chat went away, Paul did not cancel. The recording then stays on this device for later, and so
     * does one that was saved before, failed once or holds more than a few seconds. drop: nobody spoke, nothing stays.
     * Returns whether it stays.
     */
    cancel({ keep = false, drop = false } = {}) {
      if (abort.signal.aborted || settled) return false;
      const stays = Boolean(take) && !drop && (keep || Boolean(recorded) || troubled || total > SPARE_S * RATE);
      void (stays ? take.leave() : take?.drop());
      done = true;
      abort.abort();
      void ready.then(() => teardown(), () => {});
      if (streamed) postStream(sid, "cancel", 0, new Int16Array(0)).catch(() => {});
      onState({ status: "idle", message: "" });
      return stays;
    },
  };
  return api;
}

export function micMessage(error) {
  if (error?.name === "NotAllowedError") return isDesktopApp()
    ? "Neyvia isn't allowed to use the microphone. Turn it on in your computer's privacy settings, under Microphone, then try again."
    : "Microphone access was denied. Allow it in the browser's site settings, then try again.";
  if (error?.name === "NotFoundError") return "No microphone found. Connect one and try again.";
  // Neyvia's own reasons carry a code; the browser's own words ("Could not start audio source") say nothing useful.
  return error?.code && typeof error.code === "string" ? error.message : "Neyvia couldn't use the microphone. Another app may be using it: close that app, then try again.";
}

export const BROWSER_LOCAL_ONLY = "Local-only is on. Dictation requires the local speech engine; browser speech sends audio to its vendor.";
const localOnly = prefs => prefs?.network?.localOnly ?? prefs?.settings?.localOnly;

/** Always ask the PC policy, even if the speech engine's cached state says ready. Unknown refuses. */
export async function assertBrowserSpeechAllowed() {
  const prefs = await callNx("settings_get_command", {});
  if (localOnly(prefs) !== false || localOnly(getOs().prefs) === true) {
    throw new Error(localOnly(prefs) === true || localOnly(getOs().prefs) === true ? BROWSER_LOCAL_ONLY
      : "Local-only policy could not be read. Browser speech was not started; use the local speech engine.");
  }
}

const SPARE_WORDS = 12;  // like SPARE_S for a recording: more words than this are never thrown away by one key

/**
 * Browser speech: policy before construction/start, and cancellation on policy changes or lost policy.
 * It keeps no recording, so its words are handed over however it ends: onFinal(text, {engine, note, cut}). note says why it is
 * used at all, "" when the person chose it. cancel() returns the words nobody has yet, "" when there are none to keep.
 */
export function startBrowserDictation({ onState, onPartial, onFinal, note }) {
  let language = navigator.language || "en-US";
  try { language = localStorage.getItem("neyvia.dictation.language") || language; } catch { /* default */ }
  let words = [], unfinished = "";
  const text = () => [...words, unfinished].join(" ").trim();
  const handOver = (why, cut = false) => {
    const heard = text();
    words = []; unfinished = "";
    if (heard) onFinal(heard, { engine: "browser", note: why, cut });
    return Boolean(heard);
  };
  const failed = message => (handOver(`${message}${/[.!?]$/.test(message) ? "" : "."} What you said until then is here.`, true)
    ? onState({ status: "idle", message: "" }) : onState({ status: "error", message }));
  let capture = null;
  let cancelled = false;
  let timer;
  let stopping = false;
  const cleanup = () => { cancelled = true; clearInterval(timer); unsubscribe(); };
  const refuse = error => {
    if (cancelled) return;
    cancelled = true;
    capture?.dispose();
    cleanup();
    failed(error.message);
  };
  const checkAllowed = () => {
    if (cancelled || localOnly(getOs().prefs) === true) throw new Error(BROWSER_LOCAL_ONLY);
  };
  const unsubscribe = subscribeOs(() => { if (localOnly(getOs().prefs) === true) refuse(new Error(BROWSER_LOCAL_ONLY)); });
  const ready = (async () => {
    await assertBrowserSpeechAllowed();
    if (cancelled) return;
    capture = createDictation(window.SpeechRecognition || window.webkitSpeechRecognition, {
      language, checkAllowed,
      onText: said => { words.push(said); unfinished = ""; onPartial(text()); },
      onInterim: said => { unfinished = said; onPartial(text()); },
      onState: state => {
        if (state.status === "listening") onState({ status: "listening", message: `${note} Listening…`.trim(), flat: true });
        else if (state.status === "idle") { cleanup(); const heard = handOver(note); onState({ status: "idle", message: heard ? "" : "Nothing was heard. Try again a little closer to the mic." }); }
        // The fallback's own failure ("could not connect") keeps the reason it was used, so the real cause stays visible.
        else if (state.status === "error") { cleanup(); failed(note && !text() ? `${note.replace(/ Using the browser's speech input\.$/, "")} The browser's speech input failed too: ${state.message}` : state.message); }
      },
    });
    capture.start();
    if (!cancelled) timer = setInterval(() => { void assertBrowserSpeechAllowed().catch(refuse); }, 1000);
  })().catch(refuse);
  return {
    ready,
    async stop() {
      if (stopping || cancelled) return;
      stopping = true;
      await ready;
      if (cancelled) return;
      onState({ status: "finishing", message: "Writing…", flat: true });
      capture?.stop();
    },
    cancel({ keep = false } = {}) {
      const heard = cancelled ? "" : text();
      cancelled = true; cleanup(); capture?.dispose();
      onState({ status: "idle", message: "" });
      return keep || heard.split(/\s+/).length > SPARE_WORDS ? heard : "";
    },
  };
}
