import { useState } from "react";
import { Section } from "./NxPage.jsx";
import { Button } from "./nxPrimitives.jsx";
import { Setting, SettingError, SettingMore, Switch } from "./NxSettingsKit.jsx";
import { useOs } from "./nxOsStore.js";
import { binName } from "./nxMachine.js";
import { callTool } from "./nxBus.js";
import { explainSettingsError, refreshSettings, saveSettings } from "./nxSettingsApi.js";

// Settings > Clean-up: the PC-wide clean-up of what finished chats leave behind (agent_cleanup.py). It runs soon
// after a chat or helper finishes and every 6 hours; this says what it removed, how much space came back,
// what it kept and why, and has the off switch.

const KIND = { worktree: "Finished worktree", leftover: "Leftover folder", scratchpad: "Scratch folder", temp: "Temp item",
  "host-log": "Codex host log", build: "Build output" };
const kindOf = row => (row.ref ? "Old worktree, changes saved" : KIND[row.kind] || row.kind);

const size = bytes => {
  const value = Number(bytes) || 0;
  return value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(1)} GB` : `${Math.max(0, Math.round(value / 1024 ** 2))} MB`;
};
const name = path => String(path || "").split(/[\\/]/).filter(Boolean).slice(-2).join("\\");
const when = at => (at ? new Date(at * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "");

function Rows({ rows, reason }) {
  return <ul className="nx-set-lines">
    {rows.map(row => <li key={row.path} title={row.path}><span>{kindOf(row)}: {name(row.path)}<small>{reason(row)}</small></span><small>{size(row.bytes)}</small></li>)}
  </ul>;
}

export function FileCleanupSettings() {
  const settings = useOs(state => state.prefs?.settings?.fileCleanup);
  const report = useOs(state => state.prefs?.fileCleanup);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(null);
  const [preview, setPreview] = useState(null);
  const [patterns, setPatterns] = useState(null);   // the protect list being edited, null while untouched

  async function toggle(enabled) {
    setBusy("switch"); setError(null);
    try { await saveSettings({ fileCleanup: { enabled } }); }
    catch (failure) { setError(explainSettingsError(failure)); }
    finally { setBusy(""); }
  }
  async function saveProtect() {
    setBusy("protect"); setError(null);
    const protect = String(patterns ?? "").split(/[\n,]/).map(item => item.trim()).filter(Boolean);
    try { await saveSettings({ fileCleanup: { protect } }); setPatterns(null); }
    catch (failure) { setError(explainSettingsError(failure)); }
    finally { setBusy(""); }
  }
  async function run(action, oldVersions = false) {
    setBusy(oldVersions ? "versions" : action); setError(null);
    try {
      const result = (await callTool("neyvia.files.cleanup", { action, ...(oldVersions ? { oldVersions } : {}) })).result || {};
      if (action === "preview") setPreview(result);
      else { setPreview(null); await refreshSettings(); }
    } catch (failure) { setError(failure); }
    finally { setBusy(""); }
  }

  const totals = report?.totals || {};
  return <Section id="nx-set-sec-files" title="Files agents leave behind" aria-busy={!settings || Boolean(busy)} data-file-cleanup={settings?.enabled ? "on" : "off"}>
    <Setting title="Remove them once they are no longer needed" line={!settings ? "Reading…" : settings.enabled ? "After a chat finishes, and every 6 hours." : "Off. Nothing goes unless you press Clean up now."}>
      <Switch label="Clean up after agents automatically" checked={settings?.enabled} disabled={!settings || Boolean(busy)} onChange={on => void toggle(on)} />
    </Setting>
    <Setting className="nx-set-last" title={report?.summary ? `Last clean-up${report.at ? `, ${when(report.at)}` : ""}` : "No clean-up has run yet"}
      line={report?.summary ? `${report.summary}${report.freeAfter ? ` ${size(report.freeAfter)} free on this PC now.` : ""}` : "Copies of projects, scratch folders and logs."}
      below={preview ? <div className="nx-set-tidy" role="status">
        <p>{preview.summary}</p>
        {preview.removed?.length ? <Rows rows={preview.removed.slice(0, 15)} reason={row => row.reason} /> : null}
        {preview.protected?.length ? <Rows rows={preview.protected} reason={row => row.reason} /> : null}
        {preview.oldVersions?.count ? <div className="nx-set-line"><span>Earlier versions a better one replaced
          <small>{preview.oldVersions.count} saved, {size(preview.oldVersions.bytes)}. Some may be the only copy; the best, delivered and newest always stay.</small></span>
          <Button variant="outline" disabled={Boolean(busy)} onClick={() => void run("run", true)}>{busy === "versions" ? "Removing…" : "Remove them"}</Button>
        </div> : null}
      </div> : null}>
      <Button data-nx-tour="clean-up-preview" disabled={Boolean(busy)} onClick={() => void run("preview")}>{busy === "preview" ? "Looking…" : "See what would go"}</Button>
      <Button variant="outline" data-nx-tour="clean-up-now" disabled={Boolean(busy)} onClick={() => void run("run")}>{busy === "run" ? "Cleaning…" : "Clean up now"}</Button>
    </Setting>
    {report?.removed?.length ? <SettingMore title="What went last time" value={String(report.removed.length)}>
      <Rows rows={report.removed} reason={row => `${row.how === "recycle bin" ? `In the ${binName()}` : "Deleted"}. ${row.reason || ""}${row.restore ? ` To bring it back: ${row.restore}` : ""}`} />
      {totals.runs ? <p>{size(totals.freedBytes)} freed in {totals.runs} clean-up{totals.runs === 1 ? "" : "s"}{totals.since ? ` since ${when(totals.since)}` : ""}.</p> : null}
    </SettingMore> : null}
    {report?.kept?.length ? <SettingMore title="The biggest things it kept" value={String(report.kept.length)}><Rows rows={report.kept} reason={row => row.reason} /></SettingMore> : null}
    <SettingMore title="Never remove these" line="Names of folders or branches." eager value={settings ? String((settings.protect || []).length || "None") : ""}>
      <label className="nx-set-field"><span>One per line. A star stands for anything, as in test-*.</span>
        <textarea className="nx-input" rows={3} aria-label="Protected name patterns" value={patterns ?? (settings?.protect || []).join("\n")} onChange={event => setPatterns(event.target.value)} disabled={!settings || Boolean(busy)} />
      </label>
      {patterns !== null ? <div className="nx-set-buttons"><Button variant="outline" disabled={Boolean(busy)} onClick={() => void saveProtect()}>{busy === "protect" ? "Saving…" : "Save names"}</Button><Button onClick={() => setPatterns(null)}>Cancel</Button></div> : null}
      {report?.protected?.length ? <Rows rows={report.protected} reason={row => row.reason} /> : null}
      <p>Work that is not saved in git, anything a program is using, the folders of pinned chats and any folder with a .neyvia-keep file always stay.{settings ? ` Project copies go after ${settings.worktreeIdleHours} hours without use, scratch folders after ${settings.tempDays} days. After ${settings.oldDays} days older work goes too, with its changes saved in git first.` : ""}</p>
    </SettingMore>
    <SettingError error={error ? error.message || "That didn't work. Try again." : ""} />
  </Section>;
}
