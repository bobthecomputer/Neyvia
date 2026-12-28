import { useEffect, useState } from "react";
import "./nxChatFolders.css";
import { useOs } from "./nxOsStore.js";
import { Button } from "./nxPrimitives.jsx";
import { Pick, Setting, SettingError } from "./NxSettingsKit.jsx";
import { explainSettingsError, refreshSettings, saveSettings } from "./nxSettingsApi.js";
import { noticeWords } from "./nxErrorModel.js";

export const FOLDER_CHOICES = [
  { value: "none", label: "No folder", hint: "The chat gets its own private place for files." },
  { value: "match", label: "Best matching folder", hint: "A project that clearly fits your first message, or no folder." },
  { value: "new", label: "New folder", hint: "A dated folder named from your message, inside this one." },
];

/** Where a new chat works when no folder was picked: the saved choice, and a way to change it. */
function useFolderChoice(onSaved) {
  const prefs = useOs(state => state.prefs?.settings?.newChatFolder);
  const [root, setRoot] = useState(prefs?.root || "");
  const [state, setState] = useState({ busy: false, error: "" });
  useEffect(() => { if (!prefs) void refreshSettings().catch(() => {}); }, [prefs]);
  useEffect(() => { setRoot(prefs?.root || ""); }, [prefs?.root]);
  const save = async patch => {
    setState({ busy: true, error: "" });
    try { await saveSettings({ newChatFolder: patch }); onSaved?.(); setState({ busy: false, error: "" }); }
    catch (error) { setState({ busy: false, error: explainSettingsError(error).message }); }
  };
  return { prefs, root, setRoot, ...state, save, mode: prefs?.mode || "none", hint: FOLDER_CHOICES.find(choice => choice.value === (prefs?.mode || "none"))?.hint };
}

/** In Settings > Agents. */
export function FolderSetting() {
  const { prefs, root, setRoot, busy, error, save, mode, hint } = useFolderChoice();
  return (
    <Setting id="nx-set-sec-folders" title="When I don't choose a folder" line={hint} below={mode === "new" || error ? <>
      {mode === "new" ? <form className="nx-set-add" onSubmitCapture={event => { event.preventDefault(); void save({ root }); }}>
        <input className="nx-input" aria-label="Parent folder for new chats" value={root} disabled={busy} onChange={event => setRoot(event.target.value)} />
        {root !== prefs?.root ? <Button variant="outline" type="submit" disabled={busy || !root.trim()}>Save this folder</Button> : null}
      </form> : null}
      <SettingError error={error} />
    </> : null}>
      <Pick label="When I don't choose a folder" disabled={!prefs || busy} value={mode} onChange={next => void save({ mode: next })} options={FOLDER_CHOICES} />
    </Setting>
  );
}

/** The same saved choice, in the new-chat run menu. */
export function FolderSettings({ onSaved = null }) {
  const { prefs, root, setRoot, busy, error, save, mode, hint } = useFolderChoice(onSaved);
  return <section className="nx-folder-settings">
    <h3>When I don't choose a folder</h3>
    <label>
      <select className="nx-input" aria-label="When I don't choose a folder" disabled={!prefs || busy} value={mode}
        onChange={event => void save({ mode: event.target.value })}>
        {FOLDER_CHOICES.map(choice => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
      </select>
    </label>
    <p className="nx-new-agent-note">{hint}</p>
    <label>New folders go inside
      <input className="nx-input" aria-label="Parent folder for new chats" value={root} disabled={busy} onChange={event => setRoot(event.target.value)} />
    </label>
    {root !== prefs?.root ? <Button size="sm" disabled={busy || !root.trim()} onClick={() => void save({ root })}>Save parent folder</Button> : null}
    {error ? <p role="alert">{noticeWords(error)}</p> : null}
  </section>;
}
