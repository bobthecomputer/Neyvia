import { useEffect, useState } from "react";
import { X } from "lucide-react";

import { callNx } from "./nxApi.js";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { Setting, SettingError } from "./NxSettingsKit.jsx";
import { IconButton } from "./nxPrimitives.jsx";

// The folders the owner trusts once (neyvia_trusted_folders_command: {} reads, {action: "add"|"remove", path} changes;
// only the owner in the app may change it). A Claude Code chat started inside one never waits at the trust question.

const folderName = path => String(path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || String(path || "");

export function TrustedFoldersSetting() {
  const [folders, setFolders] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    callNx("neyvia_trusted_folders_command", {}).then(result => { if (live) setFolders(result.folders || []); }, failure => { if (live) setError(failure.message); });
    return () => { live = false; };
  }, []);
  const change = async (action, path) => {
    setBusy(true); setError("");
    try { setFolders((await callNx("neyvia_trusted_folders_command", { action, path })).folders || []); }
    catch (failure) { setError(failure.message || "That didn't save. Try again."); }
    finally { setBusy(false); }
  };
  if (!folders && !error) return null; // not read yet, or an older service without the list
  return (
    <Setting id="nx-set-trusted-folders" title="Folders that never ask for trust"
      line="A Claude Code chat started inside one doesn't stop to ask whether you trust it, so it runs while you're away. A project that brings its own commands still asks."
      aria-busy={busy}
      below={<>
        {folders?.length ? <ul className="nx-set-lines">
          {folders.map(row => (
            <li key={row.path}>
              <span title={row.path}>{folderName(row.path)}<small>{row.path}</small></span>
              <IconButton icon={X} label={`Stop trusting ${folderName(row.path)}`} disabled={busy} onClick={() => void change("remove", row.path)} />
            </li>
          ))}
        </ul> : null}
        <NxFolderPicker compact value={null} recent={[]} placeholder="Add a folder" title="Trust a folder" hint="And the projects inside it" onChange={next => void change("add", next.path)} />
        <SettingError error={error} />
      </>} />
  );
}
