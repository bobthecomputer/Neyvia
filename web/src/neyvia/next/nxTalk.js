import { backendBase, desktopService, isDesktopApp } from "./nxApi.js";
import { isFinalAnswer } from './nxTurnMessages.js';

// Talk mode (plan 40 idea 60): talk to a chat hands-free. Neyvia listens through the local speech engine, sends
// what you said when you pause, waits for the agent's reply and reads it aloud with the PC's own voice, then
// listens again. This file holds the parts with no React: when speech ended, which reply to read, and the calls.

const serviceBase = () => backendBase() || (isDesktopApp() ? desktopService() : "");
const credentials = () => (isDesktopApp() ? "omit" : "include");

// The worklet reports the peak level of each 20 ms of audio (0..1).
export const SPEECH_LEVEL = 0.06;     // above: someone is talking
export const QUIET_LEVEL = 0.03;      // below: quiet
export const SPEECH_MIN_MS = 160;     // this much talking before a pause can end the turn
export const PAUSE_MS = 1100;         // a pause this long after talking ends what you said
export const LONGEST_MS = 60000;      // one turn of speech at most

/** End-of-speech detector fed with level readings. push() returns "speech" once, then "ended" once. */
export function createPauseDetector({ speechLevel = SPEECH_LEVEL, quietLevel = QUIET_LEVEL, speechMinMs = SPEECH_MIN_MS, pauseMs = PAUSE_MS, longestMs = LONGEST_MS } = {}) {
  let talked = 0;
  let heardAt = 0;
  let quietSince = 0;
  let lastAt = 0;
  let said = false;
  let ended = false;
  return {
    get heard() { return said; },
    get speechStartedAt() { return heardAt; },
    push(level, now) {
      if (ended) return null;
      const step = lastAt ? Math.min(100, now - lastAt) : 20;
      lastAt = now;
      if (level >= speechLevel) {
        talked += step;
        quietSince = 0;
        if (!said && talked >= speechMinMs) { said = true; heardAt = now - talked; return "speech"; }
        return null;
      }
      if (!said) { if (level < quietLevel) talked = Math.max(0, talked - step); return null; }
      if (level < quietLevel) {
        if (!quietSince) quietSince = now;
        if (now - quietSince >= pauseMs) { ended = true; return "ended"; }
      } else quietSince = 0;
      if (now - heardAt >= longestMs) { ended = true; return "ended"; }
      return null;
    },
  };
}

const STOP_WORDS = /^(stop|stop talking|stop listening|that's all|that is all|goodbye|arrête|arrête-toi|stop la conversation|c'est tout)[.!]?$/i;

/** What a finished piece of speech means in Talk mode: send it, ignore it (nothing or a cancel), or stop talking. */
export function heardIntent(text, segments = []) {
  const words = String(text || "").trim();
  if (segments.some(segment => segment?.type === "command" && ["cancel", "scratch"].includes(segment.op)) && !words) return { kind: "ignore" };
  if (!words) return { kind: "ignore" };
  if (STOP_WORDS.test(words)) return { kind: "stop" };
  return { kind: "send", text: words };
}

const replyText = item => {
  const data = item?.data || {};
  return String(data.text ?? data.content ?? item?.text ?? "").trim();
};

/** The reply to read: the last finished agent message after `afterSeq`, once the turn is over. */
export function finishedReply(items = [], afterSeq = 0, running = false) {
  if (running) return null;
  const replies = items.filter(item => isFinalAnswer(item) && !item.streaming && Number(item.seq || 0) > afterSeq && replyText(item));
  const last = replies[replies.length - 1];
  return last ? { id: last.id, seq: Number(last.seq || 0), text: replyText(last) } : null;
}

export const lastSeq = (items = []) => items.reduce((top, item) => Math.max(top, Number(item?.seq || 0)), 0);

/** The reply as audio from this PC's own voice. Returns {url, info, ms}; throws with the service's plain reason. */
export async function fetchSpokenReply(text, { signal } = {}) {
  const started = performance.now();
  const response = await fetch(`${serviceBase()}/api/ui/voice/speak`, {
    method: "POST", credentials: credentials(), signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
  });
  if (!response.ok) {
    const answer = await response.json().catch(() => ({}));
    throw Object.assign(new Error(answer.error || `The reply couldn't be read aloud (HTTP ${response.status}).`), { code: answer.code || "" });
  }
  let info = {};
  try { info = JSON.parse(response.headers.get("X-Neyvia-Voice") || "{}"); } catch { /* the audio is what matters */ }
  const blob = await response.blob();
  return { url: URL.createObjectURL(blob), info, ms: Math.round(performance.now() - started) };
}

/** Keep one round's timings next to the chat's state, so a round trip can be recounted later. */
export function recordRound(row) {
  (globalThis.__nxTalkRounds ||= []).push(row);
  return fetch(`${serviceBase()}/api/ui/voice/round`, {
    method: "POST", credentials: credentials(), headers: { "Content-Type": "application/json" }, body: JSON.stringify(row),
  }).catch(() => null);
}
