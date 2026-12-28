// Another person's account may read the chats and projects on this PC; the service refuses it everything else (403). The page learns
// that from the first refusal, so the owner's own start asks nothing extra. From then on a request that was just refused is answered
// here for a minute, instead of being asked again every few seconds and refused every time.
const KEEP_MS = 60000, MARK = "neyvia.guest";
export const OWNER_WORDS = "Only the owner of this PC can do that.";
const SAID = /^(?:Only the PC owner|The PC owner(?:'s)? (?:account )?is required|The PC owner's account)\b/;
// These look at which chat is meant (one on another PC is the owner's), so one refusal says nothing about the next.
const PER_CHAT = /^connected_(?!network_chats|cloud_session|main_chat|folder_route|judge_settings)/;

let guest = false;
const refused = new Map(); // request -> until when the refusal stands
// The service says it in four ways, some without a code; every screen gets the same plain one.
const no = () => new Response(JSON.stringify({ ok: false, code: "owner_required", error: OWNER_WORDS, message: OWNER_WORDS }), { status: 403, headers: { "Content-Type": "application/json" } });
const listeners = new Set();
function set(value) {
  if (guest === value) return;
  guest = value;
  try { if (value) sessionStorage.setItem(MARK, "1"); else sessionStorage.removeItem(MARK); } catch { /* the page works without it */ }
  for (const listener of [...listeners]) listener();
}
let confirm = () => {};
/** The sign-in says who is who before the first screen (ownsThisPc), so no message box comes and goes. The PC is still asked. */
export function takeForGuest() { if (!guest) { set(true); confirm(); } }
/** The PC lists its accounts with the owner's own first (web_backend.py, username). One account, or none listed: the owner's. */
export function ownsThisPc(user, accountHints) {
  const name = value => String(value || "").trim().toLowerCase();
  const first = name(accountHints?.[0]?.username), me = name(user?.username);
  return !first || !me || first === me;
}
/** True when somebody other than this PC's owner is signed in here. */
export const guestSnapshot = () => guest;

// Presentation only. The PC decides who can sign in. Older services don't say
// whether this particular local browser comes straight back after sign-out.
let automaticHere;
export function rememberBrowserSession(automatic) { automaticHere = automatic; }
export function canSignOutHere(host = globalThis.location?.hostname, desktop = Boolean(globalThis.window?.__TAURI_INTERNALS__)) {
  if (desktop) return false;
  if (typeof automaticHere === 'boolean') return !automaticHere;
  return !['localhost', '127.0.0.1', '::1', '[::1]'].includes(host);
}
export const subscribeGuest = listener => { listeners.add(listener); return () => listeners.delete(listener); };

/** The service's own refusal of an owner's request to another account, or what the page made of it. */
export const isOwnerRefusal = answer => { const said = String(answer?.error || answer?.message || ""); return said === OWNER_WORDS || SAID.test(said); };

/** What a request is, for "it was refused a moment ago"; "" for one whose answer depends on what it carries. */
export function requestKey(path, init) {
  if (path !== "/api/backend") return `${String(init?.method || "GET").toUpperCase()} ${path}`;
  const command = /^\{"command":"([a-z0-9_]+)"/.exec(typeof init?.body === "string" ? init.body.slice(0, 120) : "")?.[1] || "";
  return PER_CHAT.test(command) ? "" : command;
}

export function installOwnerMemory(w = globalThis.window, now = Date.now) {
  if (!w?.fetch || w.__neyviaOwnerMemory) return;
  w.__neyviaOwnerMemory = true;
  const send = w.fetch.bind(w);
  let asking = null;
  const ask = base => {
    asking ||= send(`${base}/api/backend`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: '{"command":"accounts_list_command","payload":{}}' })
      .then(response => response.json()).then(answer => { if (typeof answer?.data?.isOwner === "boolean") { set(!answer.data.isOwner); if (!guest) refused.clear(); } })
      .catch(() => {}).finally(() => { asking = null; });
    return asking;
  };
  confirm = () => void ask(w.location.origin);
  w.fetch = async (input, init) => {
    let url = null;
    try { url = typeof input === "string" || input instanceof URL ? new URL(String(input), w.location.href) : null; } catch { /* not ours */ }
    if (!url?.pathname.startsWith("/api/")) return send(input, init);
    if (/^\/api\/auth\/(?:login|logout|local-session)$/.test(url.pathname)) { // somebody else may be signed in from here on
      const response = await send(input, init);
      if (response.ok) { refused.clear(); set(false); }
      return response;
    }
    const key = requestKey(url.pathname, init), known = guest && key ? refused.get(key) : null;
    if (known > now()) return no();
    const response = await send(input, init);
    if (response.status === 403) {
      const answer = await response.clone().json().catch(() => null); // a page, not an answer
      if (isOwnerRefusal(answer)) {
        if (!guest) await ask(url.origin);
        if (guest) { if (key) refused.set(key, now() + KEEP_MS); return no(); }
      }
    } else if (known && response.ok) void ask(url.origin); // allowed again: another tab signed in as the owner
    return response;
  };
  // A reload in the same tab starts as it was, so the message box does not come and go; the PC is asked whether it is still so.
  try { if (sessionStorage.getItem(MARK)) { set(true); void ask(w.location.origin); } } catch { /* asked again at the first refusal */ }
}
