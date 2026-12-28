import { useCallback, useEffect, useMemo, useState } from "react";

import { Section } from "./NxPage.jsx";
import { Button } from "./nxPrimitives.jsx";
import { Setting, SettingError, SettingMore, Switch } from "./NxSettingsKit.jsx";
import { FileCleanupSettings } from "./NxFileCleanup.jsx";
import { TidyPreview, saveCleanupPolicy, undoLastTidy, useTidy } from "./NxTidy.jsx";
import { DEFAULT_CLEANUP } from "./nxSidebarModel.js";
import { useOs } from "./nxOsStore.js";
import { callTool } from "./nxBus.js";

/** What the last tidy archived (by hand or automatically), so it can be put back later. */
function useLastArchive(archivedCount) {
  const [last, setLast] = useState(null);
  const refresh = useCallback(() => {
    callTool("neyvia.sidebar.policy", {}).then(receipt => setLast(receipt.result?.lastArchive || null)).catch(() => {});
  }, []);
  useEffect(() => {
    refresh();
    window.addEventListener("nx:tidy-changed", refresh);
    return () => window.removeEventListener("nx:tidy-changed", refresh);
  }, [refresh, archivedCount]); // an automatic tidy shows up as more archived chats
  return last;
}

const RULES = [["noFolderDays", "Chats without a folder", "days without use"], ["projectDays", "Chats in a project", "days without use"], ["tidyThreshold", "Suggest tidying above", "chats"]];

/** Old chats: put away, never deleted. */
function OldChats({ rows, tidyFirst }) {
  const archived = rows.filter(row => row.archived).length;
  const last = useLastArchive(archived);
  const saved = useOs(state => state.cleanup);
  const policy = useMemo(() => (saved ? { ...DEFAULT_CLEANUP, ...saved } : DEFAULT_CLEANUP), [saved]);
  const [previewing, setPreviewing] = useState(Boolean(tidyFirst));
  const [error, setError] = useState("");
  const tidy = useTidy();
  useEffect(() => { if (tidyFirst) setPreviewing(true); }, [tidyFirst]);
  const update = async patch => {
    setError("");
    try { await saveCleanupPolicy({ ...policy, ...patch }); }
    catch (failure) { setError(failure.message || "That didn't save. Try again."); }
  };
  const put = last?.archived?.length || 0;
  return (
    <Section id="nx-set-sec-cleanup" title="Old chats">
      <Setting title="Put old chats away" line={`They move to Archived, at the end of the chat list. Nothing is deleted${archived ? `; ${archived} there now` : ""}.`}
        below={previewing ? <TidyPreview rows={rows} tidy={tidy} onClose={() => { setPreviewing(false); tidy.reset(); }} /> : null}>
        {previewing ? null : <Button variant="outline" onClick={() => setPreviewing(true)}>See which ones…</Button>}
      </Setting>
      <Setting title="Do it on its own" line={policy.autoArchive ? "Checked every minute while Neyvia runs." : "Off. You decide when."}>
        <Switch label="Archive stale chats automatically" checked={policy.autoArchive === true} onChange={autoArchive => void update({ autoArchive })} />
      </Setting>
      {put ? <Setting className="nx-set-last" title={`${put} chat${put === 1 ? "" : "s"} put away last time`} line={[last.automatic ? "On its own" : "By you", last.at ? new Date(last.at * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : ""].filter(Boolean).join(", ")}>
        <Button onClick={() => void undoLastTidy()}>Put them back</Button>
      </Setting> : null}
      <SettingMore title="When a chat counts as old" value={`${policy.noFolderDays} days, ${policy.projectDays} in a project`}>
        {RULES.map(([key, label, unit]) => (
          <label key={key} className="nx-set-line"><span>{label}</span>
            <input className="nx-input nx-set-number" type="number" min={1} max={365} aria-label={`${label}, ${unit}`} value={policy[key]} onChange={event => void update({ [key]: Math.max(1, Math.min(365, Number(event.target.value) || 1)) })} />
            <small>{unit}</small>
          </label>
        ))}
        <p>Pinned chats, chats that need you, unsaved work and running programs are never put away.</p>
        <div className="nx-set-buttons"><Button onClick={() => void update(DEFAULT_CLEANUP)} disabled={Object.keys(DEFAULT_CLEANUP).every(key => policy[key] === DEFAULT_CLEANUP[key])}>Use the usual numbers</Button></div>
      </SettingMore>
      <SettingError error={error} />
    </Section>
  );
}

export function TidyingGroup({ rows, tidyFirst = false }) {
  return <><OldChats rows={rows} tidyFirst={tidyFirst} /><FileCleanupSettings /></>;
}
