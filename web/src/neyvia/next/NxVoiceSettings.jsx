import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

import { isDesktopApp } from "./nxApi.js";
import { Button } from "./nxPrimitives.jsx";
import { Pick, Setting, SettingError, SettingMore } from "./NxSettingsKit.jsx";
import { readShortcut, saveShortcut, shortcuts } from "./nxDictationShortcut.js";
import { saveDictationSettings } from "./nxDictation.js";
import { engineLabel, publishEngineStatus, readEngineStatus, useEngineStatus } from "./nxDictationEngine.js";
import { providerChoices, providerSummary } from "./nxDictationProviders.js";
import { getSpeech, speechDownload } from "./nxSpeechSetup.js";
import { os } from "./nxOsStore.js";

// Talking instead of typing: the keys to hold, and what turns the speech into words. Local is the default and works
// offline; OpenAI (API key) and the Codex sign-in route are offered when this PC can use them; the browser's speech input
// is the last resort. An unavailable choice says why, and one that fails while talking falls back to the local engine.

export function VoiceSettings() {
  const status = useEngineStatus();
  const [shortcut, setShortcut] = useState(readShortcut);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const refresh = useCallback(async probe => {
    try {
      const next = await readEngineStatus({ probe, fresh: true });
      setError(next.state === "unreachable" ? next.error : "");
    }
    catch (failure) { setError(failure?.message || "Dictation status couldn't be read."); }
  }, []);
  useEffect(() => { void refresh(false); }, [refresh]);
  const choose = async id => {
    setBusy(id);
    try {
      const saved = await saveDictationSettings({ provider: id });
      if (saved?.status) publishEngineStatus(saved.status);
      setError("");
    } catch (failure) { setError(failure?.message || "That choice couldn't be saved."); }
    finally { setBusy(""); }
  };
  const setKeys = value => {
    try { saveShortcut(value); setShortcut(value); }
    catch { setError("The dictation shortcut could not be saved on this device."); }
  };
  // No engine on the PC: offer the download where there is one, and say so where there is none.
  const missing = (status?.localState || status?.state) === "missing";
  const stopped = status?.state === "error" && !error;
  const startAgain = async () => {
    setBusy("start");
    try { await readEngineStatus({ start: true, retry: true, fresh: true }); } catch (failure) { setError(failure?.message || "The speech engine didn't start."); }
    finally { setBusy(""); }
  };
  const [download, setDownload] = useState(null); // null while the PC is asked
  useEffect(() => {
    if (!missing) return undefined;
    let gone = false;
    void speechDownload().then(found => { if (!gone) setDownload(found); });
    return () => { gone = true; };
  }, [missing]);
  const noKey = status?.providers?.some(row => row.id === "openai" && row.available === false && /API key/.test(row.reason || ""));
  // The desktop app's window has the browser's speech input in name only: nothing answers it.
  const rows = providerChoices(status, { browserSpeech: !isDesktopApp() && Boolean(window.SpeechRecognition || window.webkitSpeechRecognition) });
  const summary = providerSummary(status);
  const codexChecked = status?.providers?.find(row => row.id === "codex")?.checked;
  return (
    <div id="nx-set-sec-voice" aria-busy={Boolean(busy)}>
      <Setting title="Hold to talk" line="Hold the keys, speak, let go.">
        <Pick label="Hold to talk" value={shortcut} onChange={setKeys} options={shortcuts.map(value => ({ value, label: value.replace(/\+/g, " ") }))} />
      </Setting>
      {missing && status.state === "missing" && download != null ? (
        <Setting title="Speech isn't set up on your PC yet" line={download ? "Add Neyvia's own speech engine. It works offline, and nothing you say leaves your PC."
          : "Neyvia's own speech engine can't be downloaded for this PC yet. Choose another one below, or use your computer's own dictation."}>
          {download ? <Button variant="outline" onClick={() => { void getSpeech(); os.openOnboarding("downloads"); }}>Get the speech engine</Button> : null}
        </Setting>
      ) : null}
      {stopped ? (
        <Setting title="The speech engine stopped" line="Starting it again takes up to a minute.">
          <Button variant="outline" disabled={Boolean(busy)} onClick={() => void startAgain()}>{busy === "start" ? "Starting…" : "Start it again"}</Button>
        </Setting>
      ) : null}
      {stopped && status.error ? <SettingMore title="What the engine said"><p>{status.error}</p></SettingMore> : null}
      <SettingMore title="Speech to text" eager open={status?.state === "missing"} value={rows.find(row => row.selected)?.label || ""}>
        <div role="radiogroup" aria-label="Speech to text" className="nx-set-options">
          {rows.map(row => (
            <label key={row.id} className={row.available ? undefined : "is-unavailable"}>
              <input type="radio" name="nx-dictation-provider" checked={row.selected} disabled={Boolean(busy) || (!row.available && !row.selected)} onChange={() => void choose(row.id)} />
              <span><strong>{row.label}</strong><small>{row.hint}</small>{row.reason ? <small className="nx-set-why">{row.reason}</small> : null}</span>
            </label>
          ))}
        </div>
        {status ? <p role="status" data-engine-state={status.state}>{engineLabel(status)}{status.device ? `, on ${status.device.toUpperCase()}` : ""}.{status.state === "starting" ? " You can speak now; it catches up." : ""}</p> : null}
        {summary ? <p role="status">{summary}</p> : null}
        <div className="nx-set-buttons">{noKey ? <Button variant="outline" onClick={() => os.showPane("settings", "connections")}>Add an OpenAI key</Button> : null}<Button id="nx-set-voice-check" icon={RefreshCw} variant="outline" onClick={() => void refresh(true)}>{codexChecked ? "Check again" : "Check the Codex sign-in"}</Button></div>
      </SettingMore>
      <SettingError error={error} />
    </div>
  );
}
