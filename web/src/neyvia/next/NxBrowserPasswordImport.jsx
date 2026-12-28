import { useCallback, useEffect, useRef, useState } from "react";
import { Download, FileUp } from "lucide-react";
import { Button } from "./nxPrimitives.jsx";
import { browserCall } from "./nxBrowserApi.js";
import { noticeWords } from "./nxErrorModel.js";

const ACTIVE = new Set(["choosing", "waiting", "importing", "deleting"]);

/** Only source/entry handles and safe counts cross this interface. File contents stay in the PC service. */
export function BrowserPasswordImport({ profileId, profiles, onImported }) {
  const [expanded, setExpanded] = useState(false);
  const [sources, setSources] = useState(null);
  const [job, setJob] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const live = useRef(true);
  const refreshed = useRef("");
  const onImportedRef = useRef(onImported);
  onImportedRef.current = onImported;
  const accept = useCallback(value => {
    if (!live.current) return;
    const next = value.job;
    setJob(next);
    if (next?.imported && refreshed.current !== next.id && ["done", "cleanup_required"].includes(next.status)) {
      refreshed.current = next.id;
      void onImportedRef.current().catch(() => {
        if (live.current) setError("Sign-ins were imported. Reopen the vault to refresh its saved sign-ins.");
      });
    }
  }, []);
  useEffect(() => {
    live.current = true;
    // Restore the current in-memory job when the owner reopens the vault.
    browserCall("vault.import.status").then(value => {
      if (!live.current) return;
      accept(value);
      if (value.job) setExpanded(true);
    }).catch(() => {}); // The parent vault explains an unavailable Windows service.
    return () => { live.current = false; };
  }, [accept]);
  useEffect(() => {
    if (!expanded) return undefined;
    let current = true;
    browserCall("vault.import.sources").then(value => { if (current) setSources(value.sources); })
      .catch(() => { if (current) { setSources([]); setError("Installed browsers could not be detected. You can still choose an export file on this PC."); } });
    return () => { current = false; };
  }, [expanded]);
  useEffect(() => {
    if (!job || !ACTIVE.has(job.status)) return undefined;
    let current = true;
    let timer;
    const poll = async () => {
      try {
        const value = await browserCall("vault.import.status", {}, { priority: "low" });
        if (current) { accept(value); setError(""); }
      } catch {
        if (current) setError("The PC service could not be reached. Reopen this vault when it reconnects to check the import.");
      }
      if (current) timer = setTimeout(poll, 1000);
    };
    timer = setTimeout(poll, 700);
    return () => { current = false; clearTimeout(timer); };
  }, [job?.id, job?.status, accept]);
  const call = async (op, args) => {
    setBusy(true); setError("");
    try { accept(await browserCall(op, args)); }
    catch (failure) { if (live.current) setError(failure.message || "Password import did not answer."); }
    finally { if (live.current) setBusy(false); }
  };
  const choose = async () => {
    setBusy(true); setError("");
    try {
      if (job?.status === "waiting") await browserCall("vault.import.cancel", { importId: job.id });
      accept(await browserCall("vault.import.pick", { profileId }));
    } catch (failure) { if (live.current) setError(failure.message || "The file picker did not open."); }
    finally { if (live.current) setBusy(false); }
  };
  const active = job && ACTIVE.has(job.status);
  const blocked = busy || active || job?.status === "cleanup_required";
  const profileName = profiles.find(row => row.id === (active ? job.profileId : profileId))?.name || "this profile";
  const origins = new Map();
  for (const entry of job?.entries || []) origins.set(entry.origin, (origins.get(entry.origin) || 0) + 1);
  return <section className="nx-br-import" aria-label="Import saved passwords">
    <Button icon={Download} onClick={() => setExpanded(value => !value)} aria-expanded={expanded}>Import my saved passwords</Button>
    {expanded ? <div className="nx-br-import-body">
      <p>Import into <strong>{profileName}</strong>. Your agents can sign in with them right away; Neyvia fills each password itself and never shows it to the agent.</p>
      <p className="nx-br-menu-note">After import, Neyvia overwrites and deletes the selected export on this PC. Keep other copies only if you need them. File overwrite cannot erase SSD history or backups.</p>
      <div className="nx-br-import-sources">
        {sources?.map(source => <div className="nx-br-import-source" key={source.id}>
          <div><strong>{source.browser}</strong><small>{source.profile}</small></div>
          <Button disabled={blocked} onClick={() => void call("vault.import.start", { profileId, sourceId: source.id })}>Export from {source.browser}</Button>
        </div>)}
        {sources === null ? <p role="status">Looking for installed browsers…</p> : !sources.length ? <p>No supported browsers detected on this PC.</p> : null}
      </div>
      <Button icon={FileUp} disabled={busy || (active && job.status !== "waiting") || job?.status === "cleanup_required"} onClick={() => void choose()}>Choose an export file on this PC</Button>
      <p className="nx-br-menu-note">Browser CSV, Bitwarden CSV or unencrypted JSON, or 1Password CSV or 1PUX (up to 20 MB). The file picker opens on the Windows PC running Neyvia.</p>
      {job ? <div className="nx-br-import-result">
        {job.source ? <p><strong>{job.source.browser} · {job.source.profile}</strong></p> : null}
        <p role={job.status === "error" || job.status === "cleanup_required" ? "alert" : "status"}>{job.message}</p>
        {job.status === "waiting" ? <p className="nx-br-menu-note">Watching Downloads for a new password CSV for up to 10 minutes. Saved elsewhere? Choose the file instead.</p> : null}
        {["waiting", "choosing"].includes(job.status) ? <Button disabled={busy} onClick={() => void call("vault.import.cancel", { importId: job.id })}>Cancel import</Button> : null}
        {job.status === "cleanup_required" ? <Button disabled={busy} onClick={() => void call("vault.import.delete", { importId: job.id })}>Retry file deletion</Button> : null}
        {job.imported ? <>
          <p className="nx-br-menu-note">{job.added} added · {job.updated} updated · {job.unchanged} already saved. {job.skipped || 0} rows skipped (non-login items, missing passwords or unsupported sites). {job.duplicates || 0} duplicate sign-ins combined.</p>
          <ul className="nx-br-import-origins">{[...origins].map(([origin, count]) => <li key={origin}><span>{origin}</span><small>{count} {count === 1 ? "sign-in" : "sign-ins"}</small></li>)}</ul>
          {job.profileId !== profileId ? <p>Switch to {profiles.find(row => row.id === job.profileId)?.name || "the imported profile"} above to review these sign-ins.</p> : null}
        </> : null}
      </div> : null}
      {error ? <p className="nx-br-error" role="alert">{noticeWords(error)}</p> : null}
    </div> : null}
  </section>;
}
