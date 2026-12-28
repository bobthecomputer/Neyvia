// The desktop app's page (http://tauri.localhost) is another site than the PC service (http://127.0.0.1:47881), so its
// webview never sends the service's SameSite=Lax session cookie and every service call answered 401. In the desktop app
// only, calls to the service carry the same session as a bearer header; event streams, which cannot set headers, carry it
// as ?neyviaSession=. The session comes from the service's local-session bootstrap, which answers this computer only.
// Browsers and phones keep their cookie and are untouched.

// The session lives in this page's memory only, never in localStorage or sessionStorage, where any injected script
// could read it and use it from elsewhere. A new launch asks again, and the service adds one sign-in row for it.
import { phoneScopedUrl } from '../../phoneRouting.js';

let token = "";
let pending = null;

// On a computer that several people share, the service opens without a password only for its owner's own window. Its
// refusal used to be dropped, and every screen then failed with "sign in again" and nowhere to do it.
let refusal = "";
let refusedAt = 0;
const watchers = new Set();
/** Why the service asks this window for a name and password, in its own words; "" when it does not. */
export const serviceRefusal = () => refusal;
export const watchServiceRefusal = listener => { watchers.add(listener); return () => { watchers.delete(listener); }; };
function refuse(words) {
  const changed = refusal !== words;
  refusal = words; refusedAt = words ? Date.now() : 0;
  if (changed) for (const listener of [...watchers]) listener();
}
/** The session a sign-in with name and password gave this window. False when the service sent none. */
export function acceptServiceSession(value) {
  if (!value || typeof value !== "string") return false;
  token = value;
  refuse("");
  return true;
}

export function serviceOrigin() {
  const w = globalThis.window;
  const base = [w?.__NEYVIA_UI_SOURCE__, w?.__NEYVIA_UI_SERVICE__].find(value => typeof value === "string" && value.startsWith("http"));
  try { return base ? new URL(base).origin : ""; } catch { return ""; }
}

function forService(url) {
  const origin = serviceOrigin();
  if (!origin) return false;
  try { return new URL(String(url), globalThis.location?.href).origin === origin; } catch { return false; }
}

export function installServiceAuth() {
  const w = globalThis.window;
  if (!w?.__TAURI_INTERNALS__ || w.__neyviaServiceAuth) return;
  w.__neyviaServiceAuth = true;
  const nativeFetch = w.fetch.bind(w);

  const session = (renew = false) => {
    if (token && !renew) return Promise.resolve(token);
    const origin = serviceOrigin();
    if (!origin) return Promise.resolve("");
    if (refusal && Date.now() - refusedAt < 15000) return Promise.resolve(""); // it has just said no; every call would ask again
    pending ||= nativeFetch(`${origin}/api/auth/local-session`, {
      method: "POST", credentials: "omit", headers: { "Content-Type": "application/json" }, body: "{}",
    })
      .then(async response => ({ status: response.status, result: await response.json().catch(() => ({})) }))
      .then(({ status, result }) => {
        token = String(result?.data?.sessionToken || "");
        if (status === 403) refuse(/password/i.test(result?.error || "") ? result.error : "This Neyvia belongs to another account on this computer. Sign in with your Neyvia username and password.");
        else if (token) refuse("");
        return token;
      })
      .catch(() => "")
      .finally(() => { pending = null; });
    return pending;
  };

  w.fetch = async (input, init) => {
    // A Request object keeps its own headers; every service call here passes a URL string.
    if (input instanceof Request || !forService(input)) return nativeFetch(input, init);
    const logout = new URL(String(input), globalThis.location?.href).pathname === '/api/auth/logout';
    if (String(input).includes("/api/auth/") && !logout) return nativeFetch(input, init);
    const send = value => {
      const headers = new Headers(init?.headers);
      if (value) headers.set("Authorization", `Bearer ${value}`);
      return nativeFetch(input, { ...init, headers });
    };
    if (logout) {
      // Identify the session being ended without bootstrapping a new one.
      const response = await send(token || (pending ? await pending : ''));
      if (response.ok) token = '';
      return response;
    }
    let response = await send(await session());
    if (response.status === 401) {
      const renewed = await session(true); // the service restarted or the session expired
      if (renewed) response = await send(renewed);
    }
    return response;
  };

  const NativeEventSource = w.EventSource;
  if (NativeEventSource) {
    w.EventSource = class extends NativeEventSource {
      constructor(url, config) {
        let target = url;
        if (token && forService(url)) {
          const next = new URL(String(url), globalThis.location?.href);
          next.searchParams.set("neyviaSession", token);
          target = next.toString();
        }
        super(target, config);
      }
    };
  }
  // Fetch the session now, so the first streams (which reconnect on failure) carry it.
  void session();
}

/** An image the service guards (a Preview frame) as a src this page can show. An <img> sends neither the
 *  cookie nor the bearer header across sites, so in the desktop app the bytes come through the authenticated
 *  fetch above as a blob: URL; the caller revokes it when the picture is replaced. Elsewhere the URL is kept. */
export const needsServiceFetch = url => Boolean(globalThis.window?.__neyviaServiceAuth && url && forService(url));

/** Exchange bearer auth for a short-lived capability for exactly one media item.
 * Keep the native HTTP source so playback and seeking issue ranges immediately. */
export async function serviceStreamSrc(url) {
  if (!needsServiceFetch(url)) return phoneScopedUrl(url);
  const source = new URL(url, globalThis.location?.href);
  if (source.pathname !== '/api/connected/media') throw new Error('This media route cannot be streamed.');
  source.searchParams.delete('neyviaSession');
  source.searchParams.delete('mediaToken');
  const ticket = new URL('/api/connected/media-ticket', source.origin);
  for (const key of ['session', 'media']) ticket.searchParams.set(key, source.searchParams.get(key) || '');
  const response = await globalThis.window.fetch(ticket.toString(), { credentials: 'omit', cache: 'no-store' });
  if (!response.ok) throw new Error('The clip could not be opened.');
  const result = await response.json();
  if (!result?.data?.mediaToken) throw new Error('The clip could not be opened.');
  source.searchParams.set('mediaToken', result.data.mediaToken);
  return source.toString();
}

export async function serviceImageSrc(url) {
  if (!needsServiceFetch(url)) return url;
  const response = await globalThis.window.fetch(url, { credentials: "include" });
  if (!response.ok) throw new Error(`Preview image could not be loaded (HTTP ${response.status}).`);
  return URL.createObjectURL(await response.blob());
}
