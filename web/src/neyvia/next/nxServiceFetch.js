// Connection recovery only. A lost response to a write is uncertain, never an invitation to replay it.
// "" while the PC answers; "lost" when a request was refused; "silent" when the PC takes requests and answers none
// (asleep, frozen, far too busy): nothing fails then, so without this Send only kept spinning.
let state = "";
let timer = 0; // the next check while the connection is down
let checking = null; // the check under way
let doubting = false, aliveAt = 0;
const listeners = new Set();
const publish = value => {
  if (state === value) return;
  state = value;
  for (const listener of [...listeners]) listener();
};
export const connectionSnapshot = () => state;
export const subscribeConnection = listener => { listeners.add(listener); return () => listeners.delete(listener); };

const SLOW_MS = 10000; // a request this old without an answer raises the question whether the PC answers at all
const CHECK_MS = 4000;
const LINES = 6; // a browser opens at most six connections to one address
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

/** Does the PC answer? /health passes the service worker and the queue of nxConnectionBudget, so it never waits behind the calls it
 *  is about; "no-cors" because only the fact of an answer counts, also from the desktop app's page. */
async function answers(origin) {
  const lines = globalThis.window?.__neyviaConnectionBudget?.();
  const controller = new AbortController();
  // With every connection taken the browser itself holds the check back, so its time cannot be only the usual four seconds.
  const limit = setTimeout(() => controller.abort(), lines && lines.streams + lines.active >= LINES ? CHECK_MS * 3 : CHECK_MS);
  try {
    const response = await fetch(`${origin}/health`, { mode: "no-cors", credentials: "omit", cache: "no-store", signal: controller.signal });
    if (response.status < 500) aliveAt = Date.now();
    return response.status < 500; // any answer proves the way there, sign-in included; a relay in front says 502 for a PC that is gone
  } catch { return false; } finally { clearTimeout(limit); }
}

let origin = "", delay = 800;
function recovered() {
  aliveAt = Date.now();
  clearTimeout(timer); timer = 0;
  publish("");
}

function check() {
  clearTimeout(timer); timer = 0;
  checking ||= answers(origin).then(ok => {
    checking = null;
    if (!state) return true; // an ordinary call was answered meanwhile
    if (ok) { recovered(); return true; }
    delay = Math.min(delay * 2, 12000);
    timer = setTimeout(check, delay);
    return false;
  });
  return checking;
}

/** The person pressed "Try now": ask at once instead of at the next turn. Resolves with whether the PC answered. */
export const tryConnectionNow = () => { delay = 800; return state ? check() : Promise.resolve(true); };

const originOf = input => { try { return new URL(input, globalThis.location?.href).origin; } catch { return ""; } };

function lost(input, kind = "lost") {
  const at = originOf(input);
  if (!at) { publish(kind); return; }
  origin = at;
  publish(kind);
  if (timer || checking) return;
  delay = 800;
  timer = setTimeout(check, delay);
}

/** A request has waited long. Two checks in a row must fail before anything is said, so a PC that is only busy stays quiet. */
async function doubt(input) {
  const at = originOf(input);
  if (doubting || state || !at || globalThis.document?.hidden || Date.now() - aliveAt < SLOW_MS - 1000) return;
  doubting = true;
  try {
    if (await answers(at) || state) return;
    await pause(1000);
    if (!state && !await answers(at) && !state) lost(input, "silent");
  } finally { doubting = false; }
}

/** Waits `ms`, or until the connection is back, or until the caller gives up. */
const untilBack = (ms, signal) => new Promise((resolve, reject) => {
  const done = finish => value => { clearTimeout(wait); stop(); signal?.removeEventListener("abort", abort); finish(value); };
  const wake = done(resolve), abort = () => done(reject)(signal.reason);
  const wait = setTimeout(wake, ms);
  const stop = subscribeConnection(() => { if (!state) wake(); });
  signal?.addEventListener("abort", abort, { once: true });
});

export async function serviceFetch(input, options = {}, { retryRead = !options.method || options.method === "GET" } = {}) {
  for (let attempt = 0; ; attempt++) {
    const slow = setInterval(() => void doubt(input), SLOW_MS); // the request itself is never cancelled or sent again for this
    try {
      const response = await fetch(input, options);
      if (response.status < 500) recovered();
      return response;
    } catch (error) {
      if (options.signal?.aborted || error?.name === "AbortError") throw error;
      lost(input);
      if (!retryRead || attempt >= 3) throw error;
      await untilBack(800 * 2 ** attempt, options.signal);
      options.signal?.throwIfAborted();
    } finally { clearInterval(slow); }
  }
}

export const isReadCommand = command => /_(?:list|get|read|status|observe|state|snapshot|options|catalog|timeline|frame|poll)_command$/.test(command);
