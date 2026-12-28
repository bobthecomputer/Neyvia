import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useState } from "react";
import { AlertTriangle, LifeBuoy, RotateCcw, RotateCw } from "lucide-react";
import { Button, Icon } from "./nxPrimitives.jsx";
import { Page, Section } from "./NxPage.jsx";
import { os } from "./nxOsStore.js";
import { changeAction } from "./nxChangesApi.js";
import { NxTodayCard } from "./NxTodayCard.jsx";
import "./nxToday.css";
import { PaneLoading } from "./NxPaneLoading.jsx";

// Scoped undo (idea 59). Always a dry preview first: which files, the exact result, and every change that cannot be
// reversed safely, with its reason. Undo only runs when nothing is refused, against the very bytes previewed; a file
// edited after the preview stops it. The receipt keeps the bytes it replaced, so Redo is one click.
// Recover: an undo that was interrupted or stopped part way is never repaired on its own. The owner sees each file now
// vs its saved earlier copy, chooses files, and only then restores; that restore has its own record and can be reversed.

function parse(target) {
  try {
    const value = JSON.parse(target || "{}");
    return { session: String(value.s || ""), ids: Array.isArray(value.ids) ? value.ids : null, minutes: Number(value.m) || null, receipt: String(value.r || "") };
  } catch { return { session: "", ids: null, minutes: null, receipt: "" }; }
}

const scopeText = ({ ids, minutes }) => minutes ? `Takes back everything this chat changed in the last ${minutes} minutes.` : ids?.length === 1 ? "Takes back one change of this chat." : `Takes back ${ids?.length || 0} changes of this chat.`;
const filesOf = list => `${list.length} ${list.length === 1 ? "file" : "files"}`;
const failure = result => result.error + (result.unrestored?.length ? ` Not put back: ${result.unrestored.map(row => `${row.path} (${row.reason})`).join("; ")}.` : "")
  + (result.conflicts?.length ? ` (${result.conflicts.map(row => row.path).join(", ")})` : "");

const KIND = {
  writing: "This undo did not finish: it stopped while writing files (the app or PC stopped). Some files may be half changed.",
  "recovery-needed": "This undo stopped part way and could not put every file back, because some were edited meanwhile.",
  "reverse-recovery": "This is an earlier restore. You can put back what it replaced.",
};
const STATUS = { same: "Already as before", written: "As the unfinished undo wrote it", different: "Edited since, or cut off part way" };

function Recovery({ session, receipt, onOpen }) {
  const [preview, setPreview] = useState(null);
  const [chosen, setChosen] = useState(() => new Set());
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const look = async () => {
    setBusy(true); setError(""); setDone(null);
    try {
      const result = await changeAction({ op: "recovery", session, receipt });
      if (result.code) throw new Error(result.error);
      setPreview(result);
      setChosen(new Set((result.files || []).filter(file => file.suggested).map(file => file.path)));
    } catch (problem) { setError(problem.message); setPreview(null); }
    finally { setBusy(false); }
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { void look(); }, [receipt]);
  const restore = async () => {
    setBusy(true); setError("");
    try {
      const result = await changeAction({ op: "recover", session, receipt, token: preview.token, files: [...chosen] });
      if (result.ok === false) setError(failure(result) + (result.code === "changed_since_preview" ? " Press Look again to see them now." : ""));
      else { setDone(result); os.notify({ level: "success", message: `Restored ${result.restored.length} ${result.restored.length === 1 ? "file" : "files"}` }); }
    } catch (problem) { setError(problem.message); }
    finally { setBusy(false); }
  };
  const toggle = path => setChosen(current => { const next = new Set(current); if (next.has(path)) next.delete(path); else next.add(path); return next; });
  const files = preview?.files || [];
  const risky = files.filter(file => chosen.has(file.path) && file.status === "different");
  return <div className="nx-undo nx-scroll" data-undo-recovery={receipt}><Page tools={<>
      <p data-grow>{KIND[preview?.kind] || "Reading the undo record."} Nothing changes until you press Restore.</p>
      {done ? <>
        <Button disabled={busy} onClick={look}>Look again</Button>
        <Button icon={RotateCcw} disabled={busy} onClick={() => onOpen(done.receipt.id)}>Reverse this restore</Button>
      </> : <>
        <Button disabled={busy} onClick={look}>Look again</Button>
        <Button variant="primary" icon={LifeBuoy} disabled={busy || !preview?.token || !chosen.size || preview.hostSupported === false} onClick={restore}>
          {busy && preview ? "Restoring…" : chosen.size ? `Restore ${chosen.size} ${chosen.size === 1 ? "file" : "files"}` : "Restore"}</Button>
      </>}
    </>}>
    {busy && !preview ? <PaneLoading what="the saved copies" shape="rows" compact /> : null}
    {error ? <p role="alert" className="nx-page-hint"><ErrorNotice error={error} /></p> : null}
    {done ? <p className="nx-page-hint" role="status">Restored {done.restored.join(", ")}.{done.left.length ? ` Left as they are: ${done.left.join(", ")}.` : ""}</p> : null}
    {preview?.message ? <p className="nx-page-hint">{preview.message}</p> : null}
    {preview && preview.hostSupported === false ? <p className="nx-page-hint">This computer cannot restore safely yet. The saved copies are kept.</p> : null}
    {preview?.recoveredBy?.length ? <p className="nx-page-hint">Already restored from here: {preview.recoveredBy.flatMap(row => row.files).join(", ")}.</p> : null}
    {files.length ? <Section title={filesOf(files)}>
      {files.map(file => <div key={file.path} className="nx-undo-file nx-undo-pick" data-recovery-status={file.status}>
        <label>
          <input type="checkbox" checked={chosen.has(file.path)} disabled={file.status === "same" || busy || Boolean(done)} onChange={() => toggle(file.path)} />
          <code>{file.path}</code><span>{STATUS[file.status]}</span>
        </label>
        {file.note ? <p className="nx-page-hint">{file.note}</p> : null}
        {file.status !== "same" ? <details open={files.length <= 3}>
          <DisclosureSummary>Now and before</DisclosureSummary>
          {file.diff ? <pre className="nx-undo-diff">{file.diff}</pre> : <p className="nx-undo-note">{file.exists ? "No text difference." : "The file is missing now."}</p>}
        </details> : null}
      </div>)}
    </Section> : null}
    {risky.length && !done ? <p role="note" className="nx-undo-warn"><Icon as={AlertTriangle} size={14} />{risky.length === 1 ? `${risky[0].path} was` : `${risky.length} of the chosen files were`} changed after the undo stopped. Restoring replaces those changes; they are saved first, so you can reverse it.</p> : null}
  </Page></div>;
}

export function NxUndoPane({ target, onOpenChat }) {
  const scope = parse(target);
  const [recovering, setRecovering] = useState(scope.receipt);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const [redone, setRedone] = useState(null);
  const look = async () => {
    setBusy(true); setError(null); setDone(null); setRedone(null);
    try { setPreview(await changeAction({ op: "preview", session: scope.session, ...(scope.ids ? { ids: scope.ids } : {}), ...(scope.minutes ? { minutes: scope.minutes } : {}) })); }
    catch (problem) { setError({ text: problem.message }); }
    finally { setBusy(false); }
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { setRecovering(scope.receipt); if (!scope.receipt) void look(); }, [target]);
  const run = async () => {
    setBusy(true); setError(null);
    try {
      const result = await changeAction({ op: "undo", session: scope.session, token: preview.token, ...(scope.ids ? { ids: scope.ids } : {}), ...(scope.minutes ? { minutes: scope.minutes } : {}) });
      if (result.ok === false) {
        setError({ text: failure(result), receipt: result.code === "recovery_needed" ? result.receipt : null });
        if (result.refused) setPreview(current => ({ ...current, ok: false, refused: result.refused }));
      }
      else { setDone(result.receipt); os.notify({ level: "success", message: `Undid ${result.receipt.changes.length} ${result.receipt.changes.length === 1 ? "change" : "changes"}` }); }
    } catch (problem) { setError({ text: problem.message }); }
    finally { setBusy(false); }
  };
  const redo = async () => {
    setBusy(true); setError(null);
    try {
      const result = await changeAction({ op: "redo", receipt: done.id, session: scope.session });
      if (result.ok === false) setError({ text: failure(result), receipt: result.code === "recovery_needed" ? result.receipt : null });
      else setRedone(result);
    } catch (problem) { setError({ text: problem.message }); }
    finally { setBusy(false); }
  };
  // Opened without a change in mind: today's changes, each with its own Undo.
  if (!scope.session) return <div className="nx-undo nx-scroll"><Page><NxTodayCard onOpenChat={onOpenChat} /></Page></div>;
  if (recovering) return <Recovery key={recovering} session={scope.session} receipt={recovering} onOpen={setRecovering} />;
  const refused = preview?.refused || [];
  // A refused file has nothing left to reverse; while anything is refused Undo is off, so nothing "will change".
  const files = (preview?.files || []).filter(file => file.removes || file.restores || file.changes?.length || file.diff);
  const count = filesOf(files);
  // Only a conflict is a later edit; the other reasons are about what was recorded, and each row gives its own.
  const editedSince = refused.length > 0 && refused.every(row => row.code === "conflict");
  const filesHeading = done ? `Changed ${count}` : refused.length ? `${count.replace(" ", " other ")} can be undone one at a time` : `Will change ${count}`;
  return <div className="nx-undo nx-scroll" data-undo-pane={scope.session}><Page tools={<>
      <p data-grow>{scopeText(scope)} Your own edits and other chats' work stay.</p>
      {done ? redone ? null : <Button icon={RotateCw} disabled={busy} onClick={redo}>Redo</Button> : <>
        <Button disabled={busy} onClick={look}>Look again</Button>
        <Button variant="primary" icon={RotateCcw} disabled={busy || !preview?.ok} onClick={run}>{busy && preview ? "Undoing…" : "Undo"}</Button>
      </>}
    </>}>
    {busy && !preview ? <PaneLoading what="the files" shape="rows" compact /> : null}
    {error ? <p role="alert" className="nx-page-hint"><ErrorNotice error={error.text} />
      {error.receipt ? <Button size="sm" icon={LifeBuoy} onClick={() => setRecovering(error.receipt)}>Review what it changed</Button> : null}</p> : null}
    {done ? <p className="nx-page-hint nx-undo-done" role="status">{redone ? redone.how === "restored" ? "Put back from the saved copy." : "The chat's edits are in again." : "Undone. What it replaced is saved, so Redo brings it back."}</p> : null}
    {preview?.empty ? <p className="nx-page-hint">{preview.message}</p> : null}
    {refused.length ? <Section title={`${refused.length === 1 ? "One change" : `${refused.length} changes`} cannot be undone`} hint={editedSince ? "This was changed again afterwards, and undoing could overwrite that." : "Neyvia left it as it is. You can change it yourself, or ask the chat to."}>
      {refused.map(row => <div key={row.change} className="nx-undo-file nx-undo-refused"><code>{row.path}</code><span>{row.reason}</span></div>)}
    </Section> : null}
    {files.length ? <Section title={filesHeading}>
      {files.map(file => <details key={file.path} className="nx-undo-file" open={files.length <= 3}>
        <DisclosureSummary><code>{file.path}</code><span>{file.removes ? "removed, the chat had created it" : file.restores ? "put back" : `${file.changes.length} ${file.changes.length === 1 ? "edit" : "edits"} reversed`}</span></DisclosureSummary>
        {file.diff ? <pre className="nx-undo-diff">{file.diff}</pre> : <p className="nx-page-hint">No text difference.</p>}
      </details>)}
    </Section> : null}
  </Page></div>;
}
