import { useEffect, useState } from "react";

import { callNx } from "./nxApi.js";
import { Pick, Setting, SettingError } from "./NxSettingsKit.jsx";
import "./nxPacks.css";

// The owner's switch for agents starting sessions, one per app (neyvia_agent_starts_command: {} reads, {app, choice}
// sets; only the owner in the app may set it). "Ask each time" is how Neyvia has always behaved.

const APPS = [["claude-code", "Claude Code"], ["codex", "Codex"], ["opencode", "OpenCode"], ["neyvia", "Neyvia"]];
const CHOICES = [{ value: "ask", label: "Ask me" }, { value: "always", label: "Always" }];

export function AgentStartsSetting() {
  const [choices, setChoices] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let live = true;
    callNx("neyvia_agent_starts_command", {}).then(result => { if (live) setChoices(result.apps); }, failure => { if (live) setError(failure.message); });
    return () => { live = false; };
  }, []);
  const change = async (apps, choice) => {
    setSaving(true); setError("");
    try {
      let result;
      for (const app of apps) result = await callNx("neyvia_agent_starts_command", { app, choice });
      setChoices(result.apps);
    } catch (failure) { setError(failure.message); }
    finally { setSaving(false); }
  };
  const all = !choices ? "ask" : APPS.every(([app]) => choices[app] === choices["claude-code"]) ? choices["claude-code"] : "mixed";
  return (
    <Setting id="nx-set-agent-starts" title="Agents may start sessions"
      line="To run several at once, just ask in a chat: you get one card with the choices filled in, and you press Start."
      below={<>
        <div className="nx-packs-choice">
          <span>Without a card</span>
          <Pick label="Agents may start sessions without asking" value={all} options={all === "mixed" ? [...CHOICES, { value: "mixed", label: "Different per app" }] : CHOICES}
            disabled={!choices || saving} onChange={choice => { if (choice !== "mixed") void change(APPS.map(([app]) => app), choice); }} />
        </div>
        <p className="nx-packs-note">Always: no card for a session that reads or edits in the chat&apos;s own folder. Full access, another folder and paid credits still ask.</p>
        <details className="nx-page-fold">
          <summary>Choose per app</summary>
          {APPS.map(([app, name]) => (
            <div className="nx-packs-choice" key={app}>
              <span>{name}</span>
              <Pick label={`Agents in ${name} may start sessions`} value={choices?.[app] || "ask"} options={CHOICES} disabled={!choices || saving} onChange={choice => void change([app], choice)} />
            </div>
          ))}
        </details>
        <SettingError error={error} />
      </>} />
  );
}
