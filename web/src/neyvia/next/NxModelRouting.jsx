import { useState } from "react";

import { Pick, Setting, SettingError, Switch } from "./NxSettingsKit.jsx";
import { useOs } from "./nxOsStore.js";
import { prettyModel } from "./nxModelLabel.js";
import { explainSettingsError, saveSettings } from "./nxSettingsApi.js";

const APPS = [["claude-code", "Claude Code"], ["codex", "Codex"], ["neyvia", "Neyvia"], ["opencode", "OpenCode"]];
const STUCK = [2, 3, 4, 5].map(value => ({ value: String(value), label: `After ${value} failures` }));

/** Ask another model when stuck: off unless turned on; the chosen model keeps the task and the advice shows in the chat. */
export function ModelRoutingCard() {
  const routing = useOs(state => state.prefs?.settings?.modelRouting);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(null);
  async function save(key, patch) {
    setBusy(key); setError(null);
    try { await saveSettings({ modelRouting: patch }); }
    catch (failure) { setError(explainSettingsError(failure)); }
    finally { setBusy(""); }
  }
  const model = app => routing?.models?.[app]?.strong || (app === "opencode" ? routing?.models?.neyvia?.strong : null);
  return (
    <Setting id="nx-set-sec-routing" title="Ask another model when stuck" line="Your model keeps the task. The advice and its cost show in the chat." aria-busy={!routing || Boolean(busy)} data-model-routing={routing?.enabled ? "on" : "off"}
      below={routing?.enabled || error ? <>
        {routing?.enabled ? <ul className="nx-set-facts" aria-label="Model for each step">{APPS.map(([app, name]) => <li key={app}><span>{name}</span><span>{prettyModel(model(app)) || "No model chosen"}</span></li>)}</ul> : null}
        <SettingError error={error ? error.message || "The change was not saved. Try again." : ""} />
      </> : null}>
      {routing?.enabled ? <Pick label="Failures before asking for advice" value={String(Math.max(2, routing.stuckAfter || 2))} options={STUCK} disabled={Boolean(busy)} onChange={value => void save("stuckAfter", { stuckAfter: Number(value) })} /> : null}
      <Switch label="Allow advice from another model" checked={routing?.enabled} disabled={!routing || Boolean(busy)} onChange={enabled => void save("enabled", { enabled })} />
    </Setting>
  );
}
