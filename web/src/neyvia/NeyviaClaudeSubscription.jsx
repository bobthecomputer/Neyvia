import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { useState } from "react";
import { ShieldAlert } from "lucide-react";

import { Button } from "./next/nxPrimitives.jsx";

export function NeyviaClaudeSubscription({ callBackend }) {
  const [status, setStatus] = useState(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  async function run(action) {
    setBusy(action || "check");
    setMessage("");
    try {
      if (action) {
        const result = await callBackend("setup_hermes_subscription_command", { action, acknowledged });
        setMessage(result.message);
      }
      setStatus(await callBackend("get_hermes_subscription_status_command", {}));
    } catch (error) {
      setMessage(<ErrorNotice error={String(error?.message || error)} />);
    } finally { setBusy(""); }
  }
  const act = (action, words, blocked) => <Button variant="outline" loading={busy === (action || "check")} disabled={Boolean(busy || blocked)} onClick={() => void run(action)}>{words}</Button>;
  return <section className="neyvia-provider-auth" aria-label="Claude subscription through Hermes">
    <header><strong>Claude subscription through Hermes</strong><span>Experimental</span></header>
    <p>Hermes does the work, and Anthropic's own Claude Code gives it the model with the account it is signed in to.</p>
    <p className="neyvia-provider-auth__warning"><ShieldAlert size={14} aria-hidden="true" /><span>Anthropic has not approved this. It can restrict your account or bill you by its own rules, and nobody can promise it will not. Turn off extra usage in your Claude account to avoid extra charges.</span></p>
    <p><a href="https://support.claude.com/en/articles/13189465-log-in-to-your-claude-account" target="_blank" rel="noreferrer">What Anthropic says about accounts</a>{" · "}<a href="https://hermes-agent.nousresearch.com/docs/plugins/claude-subscription-directsdk" target="_blank" rel="noreferrer">About the plugin</a></p>
    <label><input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} /><span>I understand this is experimental and made by someone other than Anthropic.</span></label>
    <div className="neyvia-provider-auth__actions">
      {act("", "Check if it is ready")}
      {act("install", "Install the plugin", !acknowledged || !status?.compatible)}
      {act("login", "Sign in with Claude Code", !acknowledged || !status?.compatible || !status?.claudeInstalled)}
      {status?.acknowledged ? act("disable", "Turn it off") : act("acknowledge", "Use it in this project", !acknowledged || !status?.ready)}
    </div>
    <p role="status">{busy ? "Looking at this PC…" : message || status?.message || "Check this PC first. Chats you already have keep the model they use."}</p>
    {status?.acknowledged ? <p>In a chat, choose "Claude subscription · Hermes (experimental)" as the model. Hermes then does the work, not Neyvia's own agent.</p> : null}
  </section>;
}
