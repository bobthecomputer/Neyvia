import { useEffect, useState } from "react";
import { callNx } from "./nxApi.js";
import { RunSetting } from "./NxRunChip.jsx";
import { useNx } from "./nxStore.js";
import { completedJudgements } from "./nxJudgeModel.js";
import { noticeWords } from "./nxErrorModel.js";
import { Pick, Setting, SettingError, Switch } from "./NxSettingsKit.jsx";
import "./nxJudge.css";

function useJudgeSettings(sessionId) {
  const [settings, setSettings] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    setSettings(null); setError("");
    callNx("connected_judge_settings_command", sessionId ? { sessionId } : {})
      .then(value => { if (alive) setSettings(value.settings || value); })
      .catch(failure => { if (alive) setError(failure.message || "Judge settings could not be read."); });
    return () => { alive = false; };
  }, [sessionId]);
  const save = async patch => {
    setBusy(true); setError("");
    try {
      const value = await callNx("connected_judge_settings_command", { ...(sessionId ? { sessionId } : {}), patch });
      setSettings(value.settings || value);
    } catch (failure) { setError(failure.message || "Judge settings could not be saved."); }
    finally { setBusy(false); }
  };
  return { settings, busy, error, save };
}

function JudgeControls({ sessionId }) {
  const { settings, busy, error, save } = useJudgeSettings(sessionId);
  const ledger = useNx(state => state.threads[sessionId]?.judge);
  const sessionSettings = ledger?.settings;
  const completed = completedJudgements(ledger?.entries).at(-1);
  const latest = ledger?.entries?.at(-1);
  const label = "A second agent checks this chat";
  const frequency = settings?.everySteps ?? settings?.everyTools ?? sessionSettings?.everySteps ?? 6;
  return <div className="nx-judge-settings">
    <div className="nx-judge-settings-row">
      <span>{label}</span>
      <button type="button" className="nx-judge-toggle" role="switch" aria-label={label}
        aria-checked={Boolean(settings?.enabled)} disabled={!settings || busy} onClick={() => void save({ enabled: !settings.enabled })}>
        {settings ? settings.enabled ? "On" : "Off" : error ? "Unavailable" : "Loading…"}
      </button>
      <label className="nx-judge-frequency">Every <select aria-label="How often the second agent checks this chat" value={frequency} disabled={!settings || busy}
        onChange={event => void save({ everySteps: Number(event.target.value) })}>
        {[3, 6, 10, 20].map(value => <option key={value} value={value}>{value} steps</option>)}
        {![3, 6, 10, 20].includes(frequency) ? <option value={frequency}>{frequency} steps</option> : null}
      </select></label>
    </div>
    <p>Checks longer turns every {frequency} tool steps and at the end. The agent keeps working.</p>
    <p role="status">{completed ? `Last completed check: ${typeof completed.model === "string" ? completed.model : completed.model.id || completed.model.model}.` : "No completed model check in this chat yet."}
      {latest?.unavailableReason ? ` Latest attempt unavailable: ${latest.unavailableReason}.` : ""}</p>
    {error ? <p role="alert">{noticeWords(error)}</p> : null}
  </div>;
}

export function JudgeChatSetting({ sessionId }) {
  return sessionId ? <RunSetting name="Judge"><JudgeControls sessionId={sessionId} /></RunSetting> : null;
}

/** In Settings > Agents: on or off, and how often it looks. */
export function JudgeSettings() {
  const { settings, busy, error, save } = useJudgeSettings("");
  const every = settings?.everySteps ?? settings?.everyTools ?? 6;
  const steps = [...new Set([3, 6, 10, 20, every])].sort((a, b) => a - b);
  return (
    <Setting id="nx-set-sec-judge" title="A second agent checks long work" line="It reads the recorded steps and never stops the agent." below={error ? <SettingError error={error} /> : null}>
      {settings?.enabled ? <Pick label="How often the second agent checks" value={String(every)} disabled={busy} onChange={value => void save({ everySteps: Number(value) })} options={steps.map(value => ({ value: String(value), label: `Every ${value} steps` }))} /> : null}
      <Switch label="A second agent checks long work" checked={settings?.enabled} disabled={!settings || busy} onChange={enabled => void save({ enabled })} />
    </Setting>
  );
}
