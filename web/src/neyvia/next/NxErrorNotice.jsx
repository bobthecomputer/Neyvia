import { useId, useState } from "react";
import { CircleAlert, Info, KeyRound, RefreshCw } from "lucide-react";
import { errorDetails, noticeWords, plainSentence, presentError } from "./nxErrorModel.js";
import { askForSignIn } from "./nxApi.js";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import "./nxErrors.css";

/** Span-based so an inline notice also remains valid inside existing paragraphs and form labels.
 *  `silent`: the caller says it to screen readers itself (nxAnnounce). */
export function ErrorNotice({ error, kind, title = "", variant = "inline", onRetry, onAction, actionLabel, silent = false, children }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState("");
  const id = useId();
  const view = presentError(error, { kind });
  const Glyph = view.kind === "offline" ? RefreshCw : view.tone === "needs" ? KeyRound : view.tone === "quiet" ? Info : CircleAlert;
  const copy = async () => {
    setOpen(true);
    try { await navigator.clipboard.writeText(view.details); setCopied("Copied"); }
    catch { setCopied("Select the details below to copy"); }
  };
  // A generic failure never blindly resends a mutation. Only its caller can supply a safe retry.
  const helps = !["Try again", "Copy details"].includes(view.action); // no way there for what Settings cannot solve
  const connect = helps && ["not_connected", "not_installed"].includes(view.kind);
  const settings = connect || helps && ["signed_out", "quota", "unavailable", "permission"].includes(view.kind);
  const openSettings = () => import("./nxOsStore.js").then(({ os }) => os.showPane("settings", "connections"));
  // Another device owns the chat: open Devices and controls (NxDeviceAccessibility), where control is asked for and handed over.
  const control = view.kind === "device_control";
  const askControl = () => window.dispatchEvent(new CustomEvent("nx:device-controls"));
  // Neyvia's own sign-in ended, not an agent's: the page that asks for it, never Settings.
  const signIn = view.kind === "signed_out" && (error?.code === "login_required" || /^Sign in again to continue\.?$/.test(String(error?.message || error || "")));
  const act = onAction || (signIn ? askForSignIn : control ? askControl : settings ? openSettings : onRetry) || copy;
  const label = actionLabel || (signIn && !onAction ? "Sign in" : onAction || control || connect ? view.action : settings ? "Open settings" : onRetry ? "Try again" : "Copy details");
  return <span className={`nx-error-notice nx-error-${variant} is-${view.tone}`} data-error-kind={view.kind} role={silent ? undefined : view.tone === "failure" ? "alert" : "status"}>
    <Glyph className="nx-error-glyph" aria-hidden="true" size={18} strokeWidth={1.75} />
    <span className="nx-error-body">
      <strong className="nx-error-title">{title || view.title}</strong>
      <span className="nx-error-sentence">{view.sentence}</span>
      <span className="nx-error-actions">
        <button type="button" onClick={act}>{label}</button>
        <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>Details</button>
        {children}
      </span>
      {open ? <span className="nx-error-details" id={id}>
        <code tabIndex={0} aria-label="Technical details">{view.details}</code>
        {label !== "Copy details" ? <button type="button" onClick={copy}>Copy details</button> : null}
        {copied ? <span role="status">{copied}</span> : null}
      </span> : null}
    </span>
  </span>;
}

export const PanelError = props => <ErrorNotice {...props} variant="panel" />;
export const ChatError = props => <ErrorNotice {...props} variant="chat" />;
export const ToastError = props => <ErrorNotice {...props} variant="toast" />;
/** What was really said, folded, under a sentence made by noticeWords; nothing when that sentence is the error itself. */
export function ErrorRaw({ error }) {
  return error && noticeWords(error) !== error ? <details className="nx-error-details nx-error-raw"><DisclosureSummary>Details</DisclosureSummary><code tabIndex={0}>{errorDetails(error)}</code></details> : null;
}
// Compact navigation labels cannot contain nested buttons. Their destination owns the full notice.
export function ErrorSummary({ error }) {
  const view = presentError(error);
  // A message that is already one plain sentence stands alone, without a generic "This could not finish." before it.
  // Where the model wrote its own words for a missing program, the title is what names it.
  const alone = plainSentence(error) && !["not_connected", "not_installed"].includes(view.kind);
  return <span className="nx-error-summary">{alone ? view.sentence : `${view.title}. ${view.sentence}`}</span>;
}
