import { ErrorNotice } from "./NxErrorNotice.jsx";
import { SaveHere } from "./NxSaveHere.jsx";
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Copy, ExternalLink, FileDiff, FileText, Fingerprint, FolderOpen, Image as ImageIcon, Inbox, ListFilter, MessageSquare, Plus, Receipt, RefreshCw, ScanText, ScrollText, TriangleAlert } from "lucide-react";

import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { DiffLines, PaneMessage } from "./NxFilePane.jsx";
import { formatSize, parentOf, rawUrl } from "./nxDocsApi.js";
import { KIND_LABELS, KIND_ONE, OUTPUT_KINDS, layerForOutput, openOutput, outputsCall, perceptionTarget } from "./nxOutputsApi.js";
import { backendUrl, panesCall } from "./nxPanesApi.js";
import { Button, Icon, local, Spinner } from "./nxPrimitives.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Find, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { when } from "./nxWhen.js";
import { os, useOs } from "./nxOsStore.js";
import "./nxPanes.css";
import "./nxOutputs.css";
import { NxMediaPreview } from "./NxMediaPreview.jsx";
import { PaneRefused, usePaneObservation } from "./NxPaneObserver.jsx";
import { ServiceImg } from "./NxServiceImg.jsx";

// pane.show {kind: "outputs"} (plan 15 T8): every output an agent or Paul
// published, of every kind, from the durable registry (artifact.list), not
// from whatever chat text happens to be on screen. A row shows the thing
// beside the list; "Open" asks the backend to check the published bytes and
// show the full pane; "See as the agent" (Menu) opens the perception view.

const NxPdfApp = lazy(() => import("./NxPdfApp.jsx").then(module => ({ default: module.NxPdfApp })));
const PAGE = 30;
const KIND_ICON = { file: FileText, diff: FileDiff, image: ImageIcon, report: ScrollText, receipt: Receipt };

function PublishForm({ session, onDone, onCancel }) {
  const [path, setPath] = useState("");
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef(null);
  useEffect(() => { input.current?.focus(); }, []);
  const submit = async event => {
    event.preventDefault();
    if (!path.trim() || busy) return;
    setBusy(true); setError("");
    try {
      const data = await outputsCall("publish", {
        path: path.trim(), ...(kind ? { kind } : {}), ...(title.trim() ? { title: title.trim() } : {}),
        ...(session?.id ? { sessionId: session.id } : {}), requestId: `ui-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
      });
      onDone(data.artifact, data.replayed);
    } catch (failure) {
      setError(failure.status === 404 ? "That file doesn't exist. Check the path." : failure.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="nx-out-publish" onSubmit={submit} aria-label="Add an output">
      <label className="nx-out-field is-wide">
        <span>File</span>
        <input ref={input} className="nx-input is-mono" value={path} onChange={event => setPath(event.target.value)} placeholder="outputs/report.md or a full path" />
      </label>
      <label className="nx-out-field">
        <span>Kind</span>
        <select className="nx-input" value={kind} onChange={event => setKind(event.target.value)}>
          <option value="">Guess from the file</option>
          {OUTPUT_KINDS.map(option => <option key={option} value={option}>{KIND_ONE[option]}</option>)}
        </select>
      </label>
      <label className="nx-out-field">
        <span>Title</span>
        <input className="nx-input" value={title} onChange={event => setTitle(event.target.value)} placeholder="Optional" />
      </label>
      <div className="nx-out-publish-actions">
        <Button variant="primary" size="sm" type="submit" disabled={!path.trim() || busy}>{busy ? <Spinner size={12} /> : null}Add</Button>
        <Button size="sm" onClick={onCancel}>Cancel</Button>
      </div>
      {error ? <p className="nx-out-error" role="alert"><Icon as={TriangleAlert} size={14} />{(<ErrorNotice error={error} />)}</p> : null}
    </form>
  );
}

function Thumb({ row }) {
  const [failed, setFailed] = useState(false);
  if (row.kind === "image" && !failed) return <ServiceImg className="nx-out-thumb" src={rawUrl(row.path)} alt="" loading="lazy" onError={() => setFailed(true)} />;
  return <span className={`nx-out-glyph is-${row.kind}`}><Icon as={KIND_ICON[row.kind] || FileText} size={16} /></span>;
}

const said = row => [when(row.createdAt), KIND_ONE[row.kind] || row.kind, row.previousId ? (row.changeVerdict?.heldFor === "owner" ? "new version, held for you" : "new version") : ""].filter(Boolean).join(", ");

const prettyJson = text => { try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; } };

/** The current bytes at the published path, rendered by type. */
export function OutputPreview({ row, availability }) {
  const [state, setState] = useState({ status: "loading" });
  const observation = usePaneObservation();
  useEffect(() => { if (state.status === "ready" && !["image", "video", "audio"].includes(state.kind)) observation.dom(true); return () => observation.dom(false); }, [state.status, state.kind, observation]);
  useEffect(() => {
    if (availability === "missing") return undefined;
    let live = true;
    setState({ status: "loading" });
    panesCall("artifact.open", { path: row.path })
      .then(data => { if (live) setState({ status: "ready", ...data }); })
      .catch(error => { if (live) setState({ status: "error", error: error.message }); });
    return () => { live = false; };
  }, [row.path, row.sha256, availability]);
  if (availability === "missing") return <><PaneRefused reason="The output file is missing" /><PaneMessage icon={TriangleAlert} title="The file is gone">It was moved or deleted after it was published. The record stays here.</PaneMessage></>;
  if (state.status === "loading") return <div className="nx-stage-loading"><Spinner size={16} /></div>;
  if (state.status === "error") return <><PaneRefused reason={state.error} /><PaneMessage icon={TriangleAlert} title="This output can't be shown">{(<ErrorNotice error={state.error} />)}</PaneMessage></>;
  const isDiff = row.kind === "diff" || /\.(diff|patch)$/i.test(row.name);
  if (state.kind === "html") return <iframe className="nx-ap-frame" title={row.title} src={backendUrl(state.url)} referrerPolicy="no-referrer" />;
  if (state.kind === "markdown") return <div className="nx-ap-doc nx-scroll"><div className="nx-ap-prose"><NeyviaMessageBody text={state.text} /></div></div>;
  if (state.kind === "image" || state.kind === "video" || state.kind === "audio") return <NxMediaPreview file={state} />;
  if (state.kind === "pdf") return <Suspense fallback={<div className="nx-stage-loading"><Spinner size={16} /></div>}><NxPdfApp target={row.path} embedded /></Suspense>;
  if (state.kind === "text" && isDiff) return <DiffLines patch={state.text} />;
  if (state.kind === "text") return <pre className="nx-ap-text nx-scroll">{/\.json$/i.test(row.name) ? prettyJson(state.text) : state.text}</pre>;
  return <PaneMessage title={row.name}>{state.reason || "This kind of file has no preview. Open it to see it in the file pane."}</PaneMessage>;
}

/** Is the file still the one that was published? "available", "changed", "missing" or "unknown"; empty while asking. */
function useAvailability(row) {
  const [check, setCheck] = useState({ id: "", availability: "" });
  useEffect(() => {
    if (!row) return undefined;
    let live = true;
    setCheck({ id: row.id, availability: "" });
    outputsCall("get", { id: row.id })
      .then(data => { if (live) setCheck({ id: row.id, availability: data.availability }); })
      .catch(failure => { if (live) setCheck({ id: row.id, availability: failure.status === 404 ? "gone" : "unknown" }); });
    return () => { live = false; };
  }, [row?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  return row && check.id === row.id ? check.availability : "";
}

function Detail({ row, availability, error }) {
  return (
    <section className="nx-out-detail nx-app-plate" aria-label={row.title || row.name}>
      {availability === "changed" ? <div className="nx-fp-banner is-warn"><Icon as={TriangleAlert} size={15} /><span>The file changed after it was published. This is the file as it is now.</span></div> : null}
      {row.changeVerdict?.heldFor === "owner" ? (
        // LAYA compared this version with the one before and did not keep it on its own: the owner decides.
        <div className="nx-fp-banner is-warn" role="status"><Icon as={TriangleAlert} size={15} /><span>A changed version of an earlier output, waiting for you: {row.changeVerdict.reason}.</span></div>
      ) : null}
      {error ? <div className="nx-fp-banner is-warn" role="alert"><Icon as={TriangleAlert} size={15} /><span>{(<ErrorNotice error={error} />)}</span></div> : null}
      <div className="nx-out-preview"><OutputPreview row={row} availability={availability} /></div>
    </section>
  );
}

export function NxOutputs({ target, session }) {
  const signal = useOs(state => state.appSignals.outputs);
  const busState = useOs(state => state.bus.state);
  const [kind, setKind] = useState(() => (OUTPUT_KINDS.includes(target) ? target : target ? "" : local.get("outputs.kind", "")));
  const [mine, setMine] = useState(false);
  const [list, setList] = useState({ status: "loading", rows: [], total: 0 });
  const [counts, setCounts] = useState({});
  const [selected, setSelected] = useState(() => (target && !OUTPUT_KINDS.includes(target) ? target : local.get("outputs.last", "")));
  const [showing, setShowing] = useState(target && !OUTPUT_KINDS.includes(target) ? "work" : "list"); // in a narrow window: the list, or the output
  const [find, setFind] = useState("");
  const [openError, setOpenError] = useState("");
  const [targetRow, setTargetRow] = useState(null);
  const [targetError, setTargetError] = useState("");
  useEffect(() => {
    setTargetRow(null); setTargetError("");
    if (!selected || OUTPUT_KINDS.includes(selected) || selected === "all") return;
    let live = true;
    const args = /[\\/]|^[A-Za-z]:/.test(selected) ? { path: selected } : { id: selected };
    outputsCall("get", args).then(data => { if (live) setTargetRow(data.artifact); }).catch(error => { if (live && selected === target) setTargetError(error.message); });
    return () => { live = false; };
  }, [selected]);
  const [adding, setAdding] = useState(false);
  const [more, setMore] = useState(false);
  const sessionId = mine && session?.id ? session.id : "";

  const filters = useMemo(() => ({ ...(kind ? { kind } : {}), ...(sessionId ? { sessionId } : {}) }), [kind, sessionId]);
  const load = useCallback(async ({ quiet = false } = {}) => {
    if (!quiet) setList(current => ({ ...current, status: current.rows.length ? "refreshing" : "loading" }));
    try {
      const data = await outputsCall("list", { ...filters, limit: PAGE, offset: 0 });
      setList({ status: "ready", rows: data.artifacts || [], total: data.total || 0 });
    } catch (error) {
      setList(current => ({ ...current, status: "error", error: error.message }));
    }
    // The chips' counts: one small read per kind, in parallel.
    const scope = sessionId ? { sessionId } : {};
    const totals = await Promise.all(["", ...OUTPUT_KINDS].map(item => outputsCall("list", { ...scope, ...(item ? { kind: item } : {}), limit: 1 }).then(data => data.total).catch(() => null)));
    setCounts(Object.fromEntries(["all", ...OUTPUT_KINDS].map((item, index) => [item, totals[index]])));
  }, [filters, sessionId]);

  useEffect(() => { void load(); }, [load]);
  // A new publication (artifact.published on the bus) or a reconnect: read the registry again.
  const lastSignal = useRef(signal?.seq || 0);
  useEffect(() => {
    if (!signal || signal.seq === lastSignal.current) return;
    lastSignal.current = signal.seq;
    void load({ quiet: true });
  }, [signal, load]);
  const wasLive = useRef(busState === "live");
  useEffect(() => {
    if (busState === "live" && !wasLive.current) void load({ quiet: true });
    wasLive.current = busState === "live";
  }, [busState, load]);

  const loadMore = async () => {
    setMore(true);
    try {
      const data = await outputsCall("list", { ...filters, limit: PAGE, offset: list.rows.length });
      setList(current => ({ ...current, rows: [...current.rows, ...(data.artifacts || []).filter(row => !current.rows.some(known => known.id === row.id))], total: data.total || current.total }));
    } catch (error) {
      os.notify({ level: "error", message: `More outputs couldn't be read: ${error.message}` });
    } finally { setMore(false); }
  };

  const chooseKind = value => { setKind(value); local.set("outputs.kind", value || null); };
  const row = list.rows.find(item => item.id === selected || item.path === selected) || targetRow || null;
  // Nothing chosen yet: the newest one is the work to look at.
  const shown = row || (selected && selected === target ? null : list.rows[0]) || null;
  const availability = useAvailability(shown);
  const words = find.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rows = words.length ? list.rows.filter(item => words.every(word => `${item.title} ${item.name}`.toLowerCase().includes(word))) : list.rows;
  const select = id => { setSelected(id); setTargetError(""); setOpenError(""); setShowing("work"); local.set("outputs.last", id); };
  const open = async () => {
    setOpenError("");
    try { await openOutput(shown.id); } catch (failure) {
      setOpenError(failure.status === 409 ? "It changed after it was published, so it can't be opened as that version." : failure.status === 404 ? "The file is gone." : failure.message);
    }
  };
  const empty = list.status === "ready" && !list.rows.length;
  const filtered = Boolean(kind || sessionId);

  return (
    <AppFrame className="nx-out" label="Outputs" showing={showing} onBack={() => setShowing("list")} backLabel="Show all outputs" listLabel="Outputs"
      find={<Find value={find} onChange={setFind} label="Find an output" />}
      title={shown ? shown.title || shown.name : ""} titleHint={shown?.path}
      status={shown ? availability === "changed" ? "Changed since" : ["missing", "gone"].includes(availability) ? "File gone" : when(shown.createdAt) : null}
      tools={shown ? <span className="nx-out-actions">
        {availability === "available" ? <SaveHere path={shown.path} sha256={shown.sha256} /> : null}
        {["missing", "gone", "changed"].includes(availability) ? null : <Button variant="primary" icon={ExternalLink} onClick={() => void open()}>Open</Button>}
      </span> : null}
      menu={<Menu label="More for Outputs" items={[
        shown && { id: "agent", label: "See it as the agent does", icon: ScanText, onSelect: () => os.showPane("perception", perceptionTarget(layerForOutput(shown), shown.path)) },
        shown && { id: "files", label: "Show in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", parentOf(shown.path)) },
        shown && { id: "path", label: "Copy its path", icon: Copy, onSelect: () => void navigator.clipboard?.writeText(shown.path) },
        shown?.sha256 && { id: "sha", label: "Copy its fingerprint", icon: Fingerprint, hint: `sha256 ${shown.sha256}`, note: formatSize(shown.size), onSelect: () => void navigator.clipboard?.writeText(shown.sha256) },
        "-",
        { id: "add", label: "Add a file", icon: Plus, onSelect: () => setAdding(true) },
        { id: "refresh", label: "Read the list again", icon: RefreshCw, onSelect: () => void load() },
      ]} />}
      list={empty && !filtered ? null : <>
        <div className="nx-out-filters">
          <Menu text={kind ? KIND_LABELS[kind] : mine ? "This chat's outputs" : "Every kind"} label="Show" icon={ListFilter} placement="bottom-start" items={[
            { id: "all", label: "Every kind", checked: !kind, note: counts.all ?? "", onSelect: () => chooseKind("") },
            ...OUTPUT_KINDS.map(item => ({ id: item, label: KIND_LABELS[item], icon: KIND_ICON[item], checked: kind === item, note: counts[item] ?? "", onSelect: () => chooseKind(item) })),
            "-",
            session?.id && { id: "mine", label: "Only from this chat", icon: MessageSquare, checked: mine, onSelect: () => setMine(value => !value) },
          ]} />
        </div>
        {list.status === "loading" ? <PaneLoading what="outputs" shape="rows" compact /> : null}
        {list.status === "error" ? <div className="nx-out-error" role="alert"><ErrorNotice error={list.error} /><Button onClick={() => void load()}>Try again</Button></div> : null}
        {rows.length ? (
          <Section title="" className="nx-out-rows" aria-label="Outputs">
            {rows.map(item => <Row key={item.id} className="nx-out-row" mark={<Thumb row={item} />} title={item.title || item.name} line={said(item)} current={item.id === shown?.id} onOpen={() => select(item.id)} />)}
          </Section>
        ) : list.status === "ready" ? (
          <Empty title={words.length ? `Nothing is called “${find.trim()}”` : "Nothing of this kind yet"} action={<Button variant="outline" onClick={() => { chooseKind(""); setMine(false); setFind(""); }}>Show everything</Button>} />
        ) : null}
        {list.rows.length < list.total ? <Button className="nx-out-more" onClick={() => void loadMore()} disabled={more}>{more ? <Spinner size={12} /> : null}Show {Math.min(PAGE, list.total - list.rows.length)} older</Button> : null}
      </>}>
      {adding ? (
        <PublishForm session={session} onCancel={() => setAdding(false)} onDone={(artifact, replayed) => {
          setAdding(false);
          os.notify({ level: "success", message: replayed ? `${artifact.title} was already published` : `${artifact.title} added to Outputs` });
          select(artifact.id);
          void load({ quiet: true });
        }} />
      ) : null}
      {targetError && !row ? <><PaneRefused reason={targetError} /><p role="alert" className="nx-out-error">{(<ErrorNotice error={targetError} />)}</p></> : null}
      {shown ? <Detail key={shown.id} row={shown} availability={availability} error={openError} />
        : empty && !filtered && !adding ? <Empty icon={Inbox} title="Nothing made yet" line="Files, pictures, reports and changes your agents finish appear here." action={<Button variant="outline" icon={Plus} onClick={() => setAdding(true)}>Add a file</Button>} />
          : list.status === "loading" ? <div className="nx-app-plate" aria-hidden="true" /> : null}
    </AppFrame>
  );
}
