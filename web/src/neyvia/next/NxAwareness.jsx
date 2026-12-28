import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useState } from "react";
import { FileCode2, RefreshCw, TriangleAlert, Unlock } from "lucide-react";

import "./nxDesk.css";
import "./nxAwareness.css";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Menu, Row, Section } from "./NxPage.jsx";
import { examplePath } from "./nxMachine.js";
import { os } from "./nxOsStore.js";
import { when } from "./nxWhen.js";
import { claimFiles, parsePaths, releaseClaim, useWorkBoard } from "./nxAwareness.js";

// Awareness (Lab): who is changing which files right now, on the left, and the files you say you are in yourself. User side
// of neyvia.work.*. What a change touches (neyvia.impact) only reads Neyvia's own source, so it is not offered here.

const nameOf = claim => (claim.agent === "Owner" ? "You" : claim.agent);

function Claim({ claim }) {
  const files = claim.files || [];
  return <>
    <p className="nx-desk-copy">{claim.intent}</p>
    {claim.chat ? <p className="nx-desk-muted">From the chat "{claim.chat}"</p> : null}
    {claim.stale ? <p className="nx-desk-needs">Nothing has happened here for a while. Let the files go if that work is over.</p> : null}
    <Section title={files.length === 1 ? "The file" : `${files.length} files`}>
      <ul className="nx-aware-files">{files.map(path => <li key={path} title={path}><Icon as={FileCode2} size={15} /><code>{path}</code></li>)}</ul>
    </Section>
  </>;
}

/** The files you are in yourself. `nobody`: there is no claim to list, so this page says so itself. */
function Own({ onClaimed, nobody }) {
  const [text, setText] = useState("");
  const [state, setState] = useState({ busy: false, said: "", error: "" });
  const paths = parsePaths(text);
  const tell = async () => {
    if (!paths.length || state.busy) return;
    setState({ busy: true, said: "", error: "" });
    try {
      const result = await claimFiles(paths, "Editing these by hand");
      const others = [...new Set((result?.overlaps || []).map(nameOf))];
      setState({ busy: false, said: `Agents now see that you are in ${paths.length === 1 ? "this file" : "these files"}.${others.length ? ` Also there: ${others.join(", ")}.` : ""}`, error: "" });
      setText("");
      onClaimed?.();
    } catch (error) { setState({ busy: false, said: "", error: error?.message || "That didn't work." }); }
  };
  return <>
    {nobody ? <p className="nx-desk-copy">No agent is changing files right now. When one is, it shows here with the files it holds.</p> : null}
    <form className="nx-aware-ask" onSubmit={event => { event.preventDefault(); void tell(); }}>
      <label><span>Files you are changing yourself, one on each line</span>
        <textarea className="nx-input nx-aware-input" rows={3} value={text} onChange={event => setText(event.target.value)} spellCheck={false}
          placeholder={examplePath("Projects/harbour-tides/menu.md")}
          onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void tell(); } }} /></label>
      <div className="nx-desk-buttons">
        <Button type="submit" variant="primary" loading={state.busy} disabled={!paths.length}>Tell agents I'm in these</Button>
      </div>
    </form>
    {state.said ? <p className="nx-desk-muted" role="status">{state.said}</p> : null}
    {state.error ? <p className="nx-desk-problem" role="alert"><Icon as={TriangleAlert} size={15} /><span><ErrorNotice error={state.error} /></span></p> : null}
  </>;
}

export function NxAwareness() {
  const board = useWorkBoard();
  const [open, setOpen] = useState(""); // a claim's id, or "" for your own files
  const [showing, setShowing] = useState("work");
  const [busy, setBusy] = useState(false);
  const claim = board.claims.find(row => row.id === open) || null;
  const since = claim ? when(claim.since) : "";
  const go = id => { setOpen(id); setShowing("work"); };
  const release = async () => {
    setBusy(true);
    try { await releaseClaim(claim.id); os.notify({ level: "success", message: claim.files?.length === 1 ? "The file is free again." : "The files are free again." }); setOpen(""); await board.refresh(); }
    catch (error) { os.notify({ level: "warning", message: error?.message || "That didn't work." }); }
    finally { setBusy(false); }
  };
  return (
    <AppFrame className="nx-aware" label="Awareness" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show who is working" listLabel="Who is working"
      title={claim ? nameOf(claim) : "Files you are in"} status={claim ? (since === "now" ? "just now" : since) : board.status === "loading" ? <Spinner size={14} /> : null}
      action={claim ? <Button variant={claim.stale ? "primary" : "outline"} icon={Unlock} loading={busy} onClick={release}>Let the files go</Button> : null}
      menu={<Menu label="More" items={[{ id: "read", label: "Read it again", icon: RefreshCw, onSelect: board.refresh }]} />}
      list={board.claims.length ? <>
        <Section><Row title="Files you are in" line="Tell agents to stay out of them" current={!claim} onOpen={() => go("")} /></Section>
        <Section title="Working now">{board.claims.map(row => <Row key={row.id} title={nameOf(row)} line={`${row.files?.length || 0} ${row.files?.length === 1 ? "file" : "files"}, ${row.stale ? "quiet for a while" : when(row.since)}`} current={row === claim} onOpen={() => go(row.id)} />)}</Section>
      </> : null}>
      <div className="nx-desk-page">
        {board.status === "error" ? <p className="nx-desk-problem" role="alert"><Icon as={TriangleAlert} size={15} /><span><ErrorNotice error={board.error} /></span></p> : null}
        {claim ? <Claim claim={claim} /> : null}
        <div hidden={Boolean(claim)} className="nx-aware-own"><Own onClaimed={board.refresh} nobody={board.status === "ready" && !board.claims.length} /></div>
      </div>
    </AppFrame>
  );
}
