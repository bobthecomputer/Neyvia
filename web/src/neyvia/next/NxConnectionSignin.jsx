import { useEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import { invoke } from "@tauri-apps/api/core";
import { isDesktopApp } from "./nxApi.js";

import { Button, Icon } from "./nxPrimitives.jsx";

const ACTIVE = new Set(["starting", "waiting", "pending"]);
const ENDED = new Set(["connected", "completed", "failed", "cancelled", "expired"]);
export const signinActive = card => Boolean(card?.signingIn || ACTIVE.has(card?.signin?.state));

// The backend owns provider selection and URL provenance. The UI still refuses executable URLs.
export function signinUrl(value) {
  try {
    const url = new URL(value);
    if (url.username || url.password) return "";
    return url.protocol === "https:" || (url.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)) ? url.href : "";
  } catch { return ""; }
}

// A webview popup cannot reliably complete a provider's browser sign-in.
const nativeSignin = () => import.meta.env?.VITE_NEYVIA_PRIVATE_MAC && isDesktopApp();
const openSignin = (provider, url) => invoke("open_external_url_command", { provider, url });

/** A login belongs to the click that started it. Reloading Connections never opens another window. */
export function useConnectionSignin({ cards, api, load, fail, onConnected }) {
  const [waiting, setWaiting] = useState({});
  const windows = useRef(new Map());
  const launched = useRef(new Map());
  const seen = useRef(new Set());
  const clicked = useRef(new Set());
  const pending = useRef(new Set());
  const live = useRef(new Set()); // the sign-ins that waited while this list was open: only here is their end news
  const before = useRef(new Map()); // an install that goes on to a sign-in: the older sign-in's id, whose end says nothing about the new one

  const close = id => {
    const popup = windows.current.get(id);
    try { if (popup && !popup.closed) popup.close(); } catch { /* provider tab may be cross-origin */ }
    windows.current.delete(id);
  };
  const route = (id, signin) => {
    const url = signinUrl(signin?.verificationUrl);
    if (!url || !clicked.current.has(id)) return;
    const mark = `${signin.sessionId || ""}:${url}`;
    if (launched.current.get(id) === mark) return;
    launched.current.set(id, mark);
    if (nativeSignin()) {
      void openSignin(id, url).catch(() => {
        if (clicked.current.has(id) && launched.current.get(id) === mark) {
          fail(id, "The browser didn't open. Choose Open sign-in to try again.");
        }
      });
      return;
    }
    try {
      const popup = windows.current.get(id);
      if (popup && !popup.closed) popup.location.replace(url);
      else window.open(url, "_blank", "noopener,noreferrer");
    } catch { /* The visible Open sign-in link remains available if popups were blocked. */ }
  };

  useEffect(() => {
    for (const card of cards) {
      const signin = card.signin;
      if (before.current.has(card.id) && card.install?.state === "failed") { before.current.delete(card.id); clicked.current.delete(card.id); }
      if (!signin || pending.current.has(card.id) || (before.current.has(card.id) && before.current.get(card.id) === signin.sessionId)) continue;
      before.current.delete(card.id);
      if (ACTIVE.has(signin.state)) { live.current.add(signin.sessionId); route(card.id, signin); }
      if (ENDED.has(signin.state)) {
        if (waiting[card.id]) setWaiting(current => ({ ...current, [card.id]: false }));
        close(card.id);
        clicked.current.delete(card.id);
      }
      if (card.state === "connected" && (signin.state === "connected" || signin.state === "completed")) {
        const mark = `${card.id}:${signin.sessionId || signin.at || ""}`;
        if (!seen.current.has(mark)) { seen.current.add(mark); onConnected?.(card); }
      }
    }
  }, [cards, waiting, onConnected]); // Receipt changes drive routing; handlers are scoped to this component.

  const onConnect = async (card, extra = {}) => {
    fail(card.id, "");
    clicked.current.add(card.id);
    before.current.delete(card.id);
    pending.current.add(card.id);
    launched.current.delete(card.id);
    close(card.id);
    // Reserve a tab in the person's click, before waiting for the provider CLI. Clear opener immediately.
    try {
      const popup = nativeSignin() || card.kind === "local" ? null : window.open("about:blank", "_blank");
      if (popup) {
        popup.opener = null;
        popup.document.title = `${card.label} sign-in`;
        popup.document.body.textContent = `Preparing ${card.label}'s sign-in page…`;
        windows.current.set(card.id, popup);
      }
    } catch { /* A blocked popup is recoverable through the card's Open sign-in link. */ }
    setWaiting(current => ({ ...current, [card.id]: true }));
    try {
      const result = await api({ operation: "connect", id: card.id, fromClick: true, callbackBaseUrl: window.location.origin, ...extra });
      pending.current.delete(card.id);
      route(card.id, result.signin);
      if (ENDED.has(result.signin?.state) || result.alreadyConnected) {
        setWaiting(current => ({ ...current, [card.id]: false }));
        close(card.id);
        clicked.current.delete(card.id);
      }
      await load(false);
    } catch (failure) {
      pending.current.delete(card.id);
      close(card.id);
      clicked.current.delete(card.id);
      setWaiting(current => ({ ...current, [card.id]: false }));
      fail(card.id, failure.message);
    }
  };
  const onStopWaiting = async card => {
    try {
      await api({ operation: "cancel-signin", id: card.id });
      close(card.id);
      clicked.current.delete(card.id);
      setWaiting(current => ({ ...current, [card.id]: false }));
      await load(false);
    } catch (failure) { fail(card.id, failure.message); }
  };
  /** The person's Install also asks for the sign-in that follows it, so its page opens like after Connect. */
  const expectSignin = card => { clicked.current.add(card.id); before.current.set(card.id, card.signin?.sessionId); };
  const endedHere = card => live.current.has(card.signin?.sessionId);
  return { waiting, onConnect, onStopWaiting, expectSignin, endedHere };
}

/** The code Claude's page ends with, handed to the sign-in that waits for it. Not a <form>, for the reason NxKeyField gives. */
function SigninCode({ card, api }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = async event => {
    event.preventDefault();
    event.stopPropagation();
    if (!code.trim() || busy) return;
    setBusy(true); setError("");
    try {
      await api({ operation: "signin-code", id: card.id, sessionId: card.signin.sessionId, code: code.trim(), fromClick: true });
      setCode("");
    } catch (failure) { setError(failure.message); } finally { setBusy(false); }
  };
  return (
    <div className="nx-cn-keyfield" role="group" aria-label="Code from Claude's page">
      <div className="nx-set-add">
        <input className="nx-input" type="text" autoComplete="off" autoCapitalize="off" spellCheck={false} placeholder="Code from Claude's page" aria-label="Code from Claude's page"
          value={code} onChange={event => { setCode(event.target.value); setError(""); }} onKeyDown={event => { if (event.key === "Enter" && !event.nativeEvent.isComposing) void send(event); }} />
        <Button variant="outline" onClick={send} loading={busy} disabled={!code.trim()}>Use this code</Button>
      </div>
      {error ? <p className="nx-notice is-error" role="alert">{error}</p> : null}
    </div>
  );
}

const ENDED_WORDS = { cancelled: "Sign-in cancelled.", expired: "This sign-in expired.", failed: "This sign-in did not finish." };
export function NxConnectionSignin({ card, api }) {
  const [failedSession, setFailedSession] = useState(null);
  const signin = card.signin;
  if (!signin || !signin.state || ["connected", "completed"].includes(signin.state)) return null;
  const active = ACTIVE.has(signin.state);
  const url = active ? signinUrl(signin.verificationUrl) : "";
  const asksCode = signin.state === "waiting" && Boolean(signin.acceptsCode && api);
  // The PC's sentence, except where it names something this row does not have: a key row has no Connect, and here is the code's own field.
  const said = asksCode && !/^Checking/.test(signin.message || "") ? "Finish on Claude's own page. If it ends with a code, paste it here."
    : card.kind === "key" && ENDED_WORDS[signin.state] && /\bconnect\b/i.test(signin.message || "Connect") ? `${ENDED_WORDS[signin.state]} Try again, or paste a key instead.` : signin.message;
  const message = said || {
    starting: "Preparing the provider's sign-in page…",
    waiting: "Finish on the provider's own page. This card updates automatically.",
    cancelled: "Sign-in cancelled. Connect again when you are ready.",
    expired: "This sign-in expired. Press Connect to start again.",
    failed: "Sign-in did not finish. Press Connect to try again.",
  }[signin.state];
  return (
    <div className={`nx-cn-signin${signin.state === "failed" ? " is-failed" : ""}`} data-signin-state={signin.state} role={signin.state === "failed" ? "alert" : "status"}>
      {message && message !== "Finish on the provider's own page. This card updates automatically." ? <p>{message}</p> : null}
      {url && nativeSignin() ? <>
        <button type="button" className="nx-cn-link" onClick={() => {
          setFailedSession(null);
          void openSignin(card.id, url).catch(() => setFailedSession(signin.sessionId));
        }}>Open sign-in <Icon as={ExternalLink} size={12} /></button>
        {failedSession && failedSession === signin.sessionId ? <p role="alert">Could not open this provider's page. Cancel and reconnect to get a new link.</p> : null}
      </> : url ? <a className="nx-cn-link" href={url} target="_blank" rel="noopener noreferrer">Open sign-in <Icon as={ExternalLink} size={12} /></a> : null}
      {asksCode ? <SigninCode key={signin.sessionId} card={card} api={api} /> : null}
      {active && signin.userCode ? <p>Enter this code on the provider's page: <strong className="nx-cn-device-code">{signin.userCode}</strong></p> : null}
      {active && signin.expiresAt ? <p>Available until {new Date(signin.expiresAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.</p> : null}
    </div>
  );
}
