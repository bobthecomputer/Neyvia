import { PanelError } from "./next/NxErrorNotice.jsx";
import React from "react";

import { neyviaBootReady } from "./neyviaBoot.js";
import { isUnreachableError, showReconnect } from "./neyviaReconnect.js";
import "./neyviaRecovery.css";

/** The look the person chose, read where the shell keeps it; nothing else of the app may be left to ask. */
function savedLook() {
  try { const saved = JSON.parse(localStorage.getItem("nx.os.theme") || "null"); return /^[a-z-]+$/.test(saved) ? saved : "light"; } catch { return "light"; }
}

/** The whole window stopped drawing: what that means for the person, one way back, and the technical part under Details. */
export function RecoveryScreen({ error, at, onRetry, ...context }) {
  neyviaBootReady();
  return (
    <main className="nx neyvia-recovery-screen" data-nx-theme={savedLook()} role="alert">
      <section className="neyvia-recovery-panel">
        <h1>Neyvia stopped drawing this window</h1>
        <PanelError kind="screen" onRetry={onRetry} actionLabel="Open it again"
          error={{ message: "Your chats keep running on your PC, and what you typed is saved.", problem: String(error), stack: error?.stack, capturedAt: at, ...context }} />
      </section>
    </main>
  );
}

/**
 * The browser keeps nothing for this address. Neyvia reads its saved choices from the first drawing on, and such a
 * browser normally blocks the sign-in cookie too, so nothing would work. A storage that is only full is not blocked.
 */
export function siteDataBlocked() {
  try { return !window.localStorage || (window.localStorage.getItem("nx.os.theme"), false); } catch { return true; }
}

export function SiteDataBlocked() {
  neyviaBootReady();
  return (
    <main className="nx neyvia-recovery-screen" data-nx-theme="light">
      <section className="neyvia-recovery-panel">
        <h1>This browser does not let Neyvia keep its sign-in</h1>
        <div className="nx-error-notice nx-error-panel"><div className="nx-error-body">
          <span className="nx-error-sentence">Allow site data for this address in the browser's settings, then open it again.</span>
          <span className="nx-error-actions"><button type="button" onClick={() => window.location.reload()}>Open it again</button></span>
        </div></div>
      </section>
    </main>
  );
}

/**
 * The last line under everything React draws. A crash anywhere above the workspace's own boundary (sign-in, the
 * welcome page, the app frame) used to unmount the whole tree and leave an empty window. It now shows what broke
 * and a way back; code the service could not send goes to "Reconnecting to your PC…" instead.
 */
export class NeyviaRootBoundary extends React.Component {
  state = { error: null, at: "" };

  static getDerivedStateFromError(error) {
    return { error, at: new Date().toISOString() };
  }

  componentDidCatch(error, info) {
    if (isUnreachableError(error)) showReconnect(error);
    console.error("Neyvia UI crashed at the root", { error, info });
  }

  render() {
    const { error, at } = this.state;
    if (!error) return this.props.children;
    if (isUnreachableError(error)) return null;
    return <RecoveryScreen error={error} at={at} onRetry={() => window.location.reload()} />;
  }
}
