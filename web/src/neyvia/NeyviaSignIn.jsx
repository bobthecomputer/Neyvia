import { DisclosureSummary } from "./next/NxDisclosure.jsx";
import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, CircleUserRound, Eye, EyeOff, Plus } from "lucide-react";

import { THEME_REGISTRY } from "./next/nxThemeRegistry.js";
import "./next/nxTokens.css";
import "./next/nxThemes.css";
import "./neyviaSignIn.css";

// The sign-in page looks like setup: one question, one column. It wears the theme the shell saved on this device (the
// startup splash reads the same key), so the page, the splash and the workspace never flash different colours.

const LAST_ACCOUNT = "neyvia.signin.last";
// The first account's default name; a greeting with it would read "Sign in as Account".
const GENERIC_NAMES = new Set(["account", "admin"]);

function read(key) {
  try { return JSON.parse(localStorage.getItem(key) || "null"); } catch { return null; }
}
function write(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* the page works without it */ }
}

function savedTheme() {
  const theme = read("nx.os.theme");
  return THEME_REGISTRY.some(item => item.id === theme) ? theme : "light"; // nothing saved: the theme Neyvia itself opens in
}

function title(step, account) {
  if (step === "choose") return "Who is signing in?";
  const name = account?.displayName || account?.username || "";
  return name && !GENERIC_NAMES.has(name.toLowerCase()) ? `Sign in as ${name}` : "Sign in to Neyvia";
}

/**
 * Sign in to Neyvia with a local account. With several accounts it starts on
 * a chooser; the account used last on this device is ready straight away.
 * `away`: the PC does not answer, so there is nothing to sign in to yet; the page keeps asking (`onRetry` asks now).
 * `note`: the PC's own words for why it asks here.
 */
export function NeyviaSignIn({ accountHints = [], away = false, note = "", onRetry = null, onSignIn }) {
  const accounts = useMemo(() => accountHints
    .map(item => ({ username: String(item?.username || "").trim(), displayName: String(item?.displayName || "").trim() }))
    .filter(item => item.username), [accountHints]);
  const [theme] = useState(savedTheme);
  const [username, setUsername] = useState(() => {
    const last = read(LAST_ACCOUNT);
    if (accounts.some(item => item.username === last)) return last;
    return accounts.length === 1 ? accounts[0].username : "";
  });
  const [typing, setTyping] = useState(accounts.length === 0);
  const [password, setPassword] = useState("");
  const [reveal, setReveal] = useState(false);
  const [caps, setCaps] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [trying, setTrying] = useState(false);
  const passwordRef = useRef(null);
  const userRef = useRef(null);

  const chosen = accounts.find(item => item.username === username);
  const step = typing ? "other" : chosen ? "password" : "choose";

  useEffect(() => {
    if (step === "password") passwordRef.current?.focus();
    if (step === "other") userRef.current?.focus();
  }, [step]);

  const choose = name => { setUsername(name); setTyping(false); setPassword(""); setError(""); };
  const back = () => { setUsername(""); setTyping(false); setPassword(""); setError(""); };
  const other = () => { setUsername(""); setTyping(true); setPassword(""); setError(""); };

  const submit = async event => {
    event.preventDefault();
    if (busy || !username.trim() || !password) return;
    setBusy(true);
    setError("");
    try {
      await onSignIn(username.trim(), password);
      write(LAST_ACCOUNT, username.trim());
    } catch (failure) {
      setError(failure?.message || "That didn't work. Try again.");
      setPassword("");
      passwordRef.current?.focus();
      setBusy(false); // signed in, the button stays as it is until the workspace is here
    }
  };
  const retry = async () => {
    setTrying(true);
    try { await onRetry?.(); } finally { setTrying(false); }
  };
  const onKey = event => setCaps(Boolean(event.getModifierState?.("CapsLock")));

  return (
    <main className="nx ny-si" data-nx-theme={theme}>
      <header className="ny-si-top"><img src="/icons/neyvia-mark.svg" alt="" width="20" height="20" />Neyvia</header>
      <section className="ny-si-card">
        {away ? (
          <>
            <div className="ny-si-ask" role="alert"><h1>Neyvia isn't answering on your PC</h1><p>Check that the PC is on and Neyvia is open on it. This page keeps trying and opens by itself.</p></div>
            <div className="ny-si-buttons"><button type="button" className="ny-si-primary" disabled={trying} onClick={() => void retry()}>{trying ? "Trying…" : "Try now"}</button></div>
          </>
        ) : (
          <>
            <div className="ny-si-ask"><h1>{title(step, chosen)}</h1><p>{note || "Private to this PC. Only accounts made on it can sign in."}</p></div>
            {step === "choose" ? (
              <ul className="ny-si-accounts">
                {accounts.map(account => (
                  <li key={account.username}><button type="button" className="ny-si-account" onClick={() => choose(account.username)}>
                    <CircleUserRound size={18} strokeWidth={1.75} aria-hidden="true" />
                    <span><strong>{account.displayName || account.username}</strong>{account.displayName && account.displayName.toLowerCase() !== account.username.toLowerCase() ? <small>{account.username}</small> : null}</span>
                    <ChevronRight size={16} aria-hidden="true" />
                  </button></li>
                ))}
                <li><button type="button" className="ny-si-account" onClick={other}><Plus size={18} strokeWidth={1.75} aria-hidden="true" /><span><strong>Someone else</strong></span><ChevronRight size={16} aria-hidden="true" /></button></li>
              </ul>
            ) : (
              <form className="ny-si-form" onSubmit={submit} noValidate>
                {step === "other" ? (
                  <label className="ny-si-field"><span>Username</span>
                    <input ref={userRef} autoComplete="username" autoCapitalize="none" spellCheck={false} value={username} onChange={event => setUsername(event.target.value)} /></label>
                ) : <input type="hidden" autoComplete="username" value={username} readOnly />}
                <label className="ny-si-field"><span>Password</span>
                  <span className="ny-si-password">
                    <input ref={passwordRef} type={reveal ? "text" : "password"} autoComplete="current-password" value={password}
                      onChange={event => setPassword(event.target.value)} onKeyDown={onKey} onKeyUp={onKey} aria-invalid={Boolean(error)} aria-describedby={error ? "ny-si-error" : undefined} />
                    <button type="button" className="ny-si-reveal" onClick={() => setReveal(!reveal)} aria-label={reveal ? "Hide password" : "Show password"} aria-pressed={reveal}>{reveal ? <EyeOff size={16} /> : <Eye size={16} />}</button>
                  </span></label>
                {caps ? <p className="ny-si-hint">Caps Lock is on.</p> : null}
                {error ? <p className="ny-si-error" id="ny-si-error" role="alert">{error}</p> : null}
                <div className="ny-si-buttons">
                  <button type="submit" className="ny-si-primary" disabled={busy || !username.trim() || !password}>{busy ? "Signing in…" : "Sign in"}</button>
                  {accounts.length > (step === "other" ? 0 : 1) ? <button type="button" onClick={back}>Choose another account</button> : step === "password" ? <button type="button" onClick={other}>Someone else</button> : null}
                </div>
              </form>
            )}
            <details className="ny-si-help">
              <DisclosureSummary>Can't sign in?</DisclosureSummary>
              <p>The owner of this PC can give you a new password in Settings, Account.{note ? "" : " If that is you, open Neyvia on the PC itself. It lets you in there without one."}</p>
            </details>
          </>
        )}
      </section>
    </main>
  );
}
