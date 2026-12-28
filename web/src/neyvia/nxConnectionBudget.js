// The PC service speaks HTTP/1.1, so a browser opens at most six connections to it. At boot Neyvia fires about
// twenty-five service calls at once; on a busy PC each takes several seconds, and every lazy screen's code (Settings,
// Files, PDF, Browser) waited behind them in the browser's own queue: 6 s for a 1 KB file was measured on 10 Dec.
//
// This keeps one connection free for code and pictures. Service calls queue here instead, in a few lanes:
// - event streams (EventSource and streamed fetches) open at once and hold their connection while they live;
// - long polls (a backend read that waits up to 20 s for news) count as streams, never as a queued call;
// - what the person is waiting on (the chat being opened, a message or answer being sent) goes first and has one line
//   no other call may take: on 17 Dec a pressed chat waited 2 to 14 s behind side-panel reads that held
//   every line, because each call made within 5 s of a click counted as the person's;
// - the chat list and a call made right after a click or key press come next, then everything else, oldest first;
// - reads that only refresh what is already shown take at most two lines and come last, also right after a click.
// The browser's limit is per host and port, so only calls to the page's own origin or the PC service are counted.

const CONNECTIONS = 6;
const FREE_FOR_CODE = 1;
const MIN_CALLS = 2;
const REFRESH_LINES = 2;
const PERSON = 3, PRESSED = 2, USUAL = 1, REFRESH = 0;
const STREAM_PATH = /\/(?:events|stream|live-stream)(?:[/?]|$)|[?&]stream=1/;
// Backend commands that hold the line open while they wait for news (long polls) take the stream lane.
const LONG_POLL = new Set(["connected_events_poll_command"]);
// Backend commands someone is waiting on: a message, an answer, a stop, and the saved look (the window should not change
// colour once it is already read). First-run choices also have to arrive before the first screen or the next reload.
const URGENT = new Set(["connected_session_steer_command", "connected_session_send_command", "connected_session_new_command",
  "connected_session_answer_command", "connected_session_stop_command", "settings_get_command",
  "onboarding_state_command", "onboarding_save_command"]);
// Home's headline waits on the chat list, so it goes ahead of the crowd. It also asks again by itself all day, and then
// it must not sit on the line of a chat being pressed (0.2 s, 17 Dec).
const AHEAD = new Set(["connected_sessions_list_command"]);
// Reads beside the chat that take seconds on a busy PC; the screen already stands without them.
const REFRESHES = new Set(["connected_session_run_view_command", "sidebar_state_command", "connected_network_chats_command"]);

let streams = 0;
let active = 0;
let refreshing = 0;
const waiting = []; // { rank, start, body }: highest rank first

function serviceOrigins() {
  const w = globalThis.window;
  const origins = new Set([globalThis.location?.origin].filter(Boolean));
  for (const value of [w?.__NEYVIA_UI_SOURCE__, w?.__NEYVIA_UI_SERVICE__]) {
    try { if (typeof value === "string" && value.startsWith("http")) origins.add(new URL(value).origin); } catch { /* not a URL */ }
  }
  return origins;
}

// The backend command a /api/backend call carries, read from the start of its JSON body ({"command":"…", …}).
function commandOf(init) {
  const body = typeof init?.body === "string" ? init.body.slice(0, 120) : "";
  return /^\{"command":"([a-z0-9_]+)"/.exec(body)?.[1] || "";
}

function classify(input, init) {
  if (typeof input !== "string" && !(input instanceof URL)) return null;
  let url;
  try { url = new URL(String(input), globalThis.location?.href); } catch { return null; }
  if (!url.pathname.startsWith("/api/") || !serviceOrigins().has(url.origin)) return null;
  if (STREAM_PATH.test(url.pathname + url.search)) return "stream";
  const command = url.pathname === "/api/backend" ? commandOf(init) : "";
  if (LONG_POLL.has(command)) return "stream";
  if (URGENT.has(command) || init?.priority === "high") return PERSON;
  if (REFRESHES.has(command) || init?.priority === "low") return REFRESH;
  return AHEAD.has(command) || fromPerson() ? PRESSED : USUAL;
}

const room = () => Math.max(MIN_CALLS, CONNECTIONS - FREE_FOR_CODE - streams);
// A press may also borrow the line kept for code, so a second chat pressed while the first still loads does not wait for it.
const fits = rank => active < (rank === PERSON ? room() + FREE_FOR_CODE : Math.max(1, room() - 1)) && (rank !== REFRESH || refreshing < REFRESH_LINES);

function take(rank) {
  active += 1;
  if (rank === REFRESH) refreshing += 1;
}

function pump() {
  for (let index = 0; index < waiting.length;) {
    if (!fits(waiting[index].rank)) { index += 1; continue; }
    const [next] = waiting.splice(index, 1);
    take(next.rank);
    next.start();
  }
}

function release(rank) {
  active = Math.max(0, active - 1);
  if (rank === REFRESH) refreshing = Math.max(0, refreshing - 1);
  pump();
}

function closeStream() {
  streams = Math.max(0, streams - 1);
  pump();
}

// A click or key press marks the page as just used: calls made then answer the person, so they skip the queue.
const fromPerson = () => Boolean(globalThis.navigator?.userActivation?.isActive);

/** This chat was just pressed: a read of it still waiting here (asked for while only hovered) takes the person's line. */
export function hurryChat(id) {
  const named = JSON.stringify(id), index = waiting.findIndex(entry => entry.rank < PERSON && entry.body.includes('"connected_session_read_command"') && entry.body.includes(named));
  if (index < 0) return;
  const [entry] = waiting.splice(index, 1);
  waiting.unshift(entry);
  entry.rank = PERSON;
  pump();
}

function slot(rank, signal, body = "") {
  if (fits(rank)) { take(rank); return Promise.resolve(); }
  return new Promise((resolve, reject) => {
    const entry = { rank, body, start: () => { signal?.removeEventListener?.("abort", cancel); resolve(); } };
    const cancel = () => {
      const index = waiting.indexOf(entry);
      if (index >= 0) waiting.splice(index, 1);
      reject(signal.reason || new DOMException("Aborted", "AbortError"));
    };
    // The newest press answers first (the person moved on from the one before); refreshes keep their order.
    const at = waiting.findIndex(other => rank >= PRESSED ? other.rank <= rank : other.rank < rank);
    if (at < 0) waiting.push(entry); else waiting.splice(at, 0, entry);
    signal?.addEventListener?.("abort", cancel, { once: true });
  });
}

// A streamed answer holds its connection until the body ends, is cancelled or fails.
function trackBody(response) {
  if (!response.body) { closeStream(); return response; }
  const reader = response.body.getReader();
  let open = true;
  const end = () => { if (open) { open = false; closeStream(); } };
  const body = new ReadableStream({
    async pull(controller) {
      try {
        const { value, done } = await reader.read();
        if (done) { end(); controller.close(); } else controller.enqueue(value);
      } catch (error) { end(); controller.error(error); }
    },
    cancel(reason) { end(); return reader.cancel(reason); },
  });
  return new Response(body, { status: response.status, statusText: response.statusText, headers: response.headers });
}

export function connectionBudget() {
  return { streams, active, refreshing, waiting: waiting.length, room: room() };
}

export function installConnectionBudget() {
  const w = globalThis.window;
  if (!w?.fetch || w.__neyviaConnectionBudget) return;
  w.__neyviaConnectionBudget = connectionBudget;
  const innerFetch = w.fetch.bind(w);

  w.fetch = async (input, init) => {
    const lane = classify(input, init);
    if (lane === null) return innerFetch(input, init);
    if (lane === "stream") {
      streams += 1;
      let response;
      try { response = await innerFetch(input, init); } catch (error) { closeStream(); throw error; }
      return trackBody(response);
    }
    await slot(lane, init?.signal, typeof init?.body === "string" ? init.body : "");
    try { return await innerFetch(input, init); } finally { release(lane); }
  };

  const NativeEventSource = w.EventSource;
  if (NativeEventSource) {
    w.EventSource = class extends NativeEventSource {
      constructor(url, config) {
        super(url, config);
        this.__counted = classify(url) !== null;
        if (this.__counted) {
          streams += 1;
          // A stream the browser gave up on (readyState CLOSED after an error) frees its connection too.
          this.addEventListener("error", () => { if (this.readyState === NativeEventSource.CLOSED) this.__end(); });
        }
      }
      __end() { if (this.__counted) { this.__counted = false; closeStream(); } }
      close() { this.__end(); super.close(); }
    };
  }
}
