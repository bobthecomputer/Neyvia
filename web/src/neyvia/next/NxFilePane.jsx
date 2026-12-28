import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Suspense, lazy, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, Copy, FileText, Folder, FolderOpen, GitCompare, MonitorPlay, RotateCcw, Save, TriangleAlert } from "lucide-react";
import { openInPreview, opensInPreview, previewProgram } from "./nxCuaApi.js";

import { filesCall, formatSize, nameOf, parentOf, rawUrl } from "./nxDocsApi.js";
import { keys } from "./nxMachine.js";
import { dropDraft, flushDrafts, heldDraft, holdDraft, keepOn, savesUnderWay, settleDraft, startFrom, takeKept } from "./nxFileDrafts.js";
import { keptFor, letGo, lostWords, saysKept, waitsId } from "./nxKeptWords.js";
import { indentUnit, panesCall } from "./nxPanesApi.js";
import { isHtmlPage, splitMediaTime } from "./nxFileTargets.js";
import { Button, Icon, Segmented } from "./nxPrimitives.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Menu, Row } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { os, useOs } from "./nxOsStore.js";
import { parsePatch } from "./nxWorkspaceModel.js";
import { ObserveDom, ObservedImage, PaneRefused, usePaneObservation } from "./NxPaneObserver.jsx";
import { normalizeText } from "./nxPaneObserve.js";
import "./nxWorkspace.css";
import "./nxPanes.css";
import { NxMediaPreview } from "./NxMediaPreview.jsx";

// pane.show {kind: "file"}: open any file under Home, the workspace or a project
// folder, edit it and save (refused when the file changed on disk meanwhile),
// and see it against the last git commit, unsaved edits included. A folder
// target lists the folder. Same backend as the Files app's guard.

const NxPdfApp = lazy(() => import("./NxPdfApp.jsx").then(module => ({ default: module.NxPdfApp })));
const HtmlPreview = lazy(() => import("./NxArtifactPane.jsx").then(module => ({ default: module.NxArtifactPane })));
const SIGNS = { add: "+", del: "−", ctx: "", note: "" };
const GIT_LABEL = { clean: "", M: "changed since the last commit", A: "new since the last commit", D: "deleted", R: "renamed", "??": "not in git yet", MM: "changed since the last commit", AM: "new since the last commit" };

export function PaneMessage({ icon = FileText, title, children, action }) {
  return (
    <div className="nx-pane-honest">
      <Icon as={icon} size={22} />
      <strong>{title}</strong>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  );
}

export const DiffLines = memo(function DiffLines({ patch }) {
  const parsed = useMemo(() => parsePatch(patch), [patch]);
  const rows = [];
  parsed.files.forEach((file, fileIndex) => file.hunks.forEach((hunk, hunkIndex) => {
    rows.push(
      <div key={`h${fileIndex}-${hunkIndex}`} className="nx-dl is-hunk">
        <span className="nx-dl-nums" aria-hidden="true" />
        <span className="nx-dl-code">{hunk.header}</span>
      </div>,
    );
    hunk.lines.forEach((line, lineIndex) => rows.push(
      <div key={`l${fileIndex}-${hunkIndex}-${lineIndex}`} className={`nx-dl is-${line.t}`}>
        <span className="nx-dl-nums" aria-hidden="true"><i>{line.o ?? ""}</i><i>{line.n ?? ""}</i><b>{SIGNS[line.t]}</b></span>
        <span className="nx-dl-code">{line.text}</span>
      </div>,
    ));
  }));
  return (
    <div className="nx-diff nx-scroll nx-fp-diff" tabIndex={0} role="region" aria-label="Changes">
      <div className="nx-diff-body">{rows}</div>
    </div>
  );
});

function FolderList({ path }) {
  const [state, setState] = useState({ status: "loading", entries: [] });
  const observation = usePaneObservation();
  useEffect(() => {
    if (state.status !== "ready") return;
    // What the folder pane shows: its path and the visible entries, in order.
    const shown = state.entries.filter(entry => !entry.hidden).map(entry => `${entry.kind === "folder" ? "d" : "f"} ${entry.name}`);
    void observation.report({ runtimeId: `folder:${path}`.slice(0, 128), content: [path, ...shown].join("\n") });
  }, [observation, state, path]);
  useEffect(() => {
    let live = true;
    filesCall("list", { path })
      .then(data => { if (live) setState({ status: "ready", entries: data.entries || [] }); })
      .catch(error => { if (live) setState({ status: "error", error: error.message, entries: [] }); });
    return () => { live = false; };
  }, [path]);
  if (state.status === "loading") return <PaneLoading what="this folder" shape="rows" />;
  if (state.status === "error") return <PaneMessage icon={TriangleAlert} title="This folder can't be opened"><PaneRefused reason={state.error} />{(<ErrorNotice error={state.error} />)}</PaneMessage>;
  return (
    <AppFrame className="nx-fp-folder" label={nameOf(path) || path} status={`${state.entries.length} ${state.entries.length === 1 ? "item" : "items"}`}
      tools={parentOf(path) !== path ? <Button icon={ArrowUp} onClick={() => os.showPane("file", parentOf(path))}>Up</Button> : null}
      action={<Button variant="outline" icon={FolderOpen} onClick={() => os.openApp("files", "documents", path)}>Open in Files</Button>}>
      <div className="nx-page-rows nx-fp-entries">
        {state.entries.filter(entry => !entry.hidden).map(entry => <Row key={entry.path} mark={<Icon as={entry.kind === "folder" ? Folder : FileText} size={15} />} title={entry.name} meta={entry.kind === "folder" ? "" : formatSize(entry.size)}
          onOpen={() => os.showPane(entry.kind === "file" && (isHtmlPage(entry.name) || entry.openWith === "image" || entry.openWith === "pdf") ? "artifact" : "file", entry.path)} />)}
      </div>
    </AppFrame>
  );
}

let editorSeq = 0;

function Editor({ value, onChange, onSave, unit, readOnly }) {
  const area = useRef(null);
  const gutter = useRef(null);
  const observation = usePaneObservation();
  const runtime = useMemo(() => `file-editor:${Date.now().toString(36)}-${(editorSeq += 1)}`, []);
  // The textarea must display the loaded text. React keeps a controlled textarea in sync, but some
  // embedded engines leave a freshly mounted one empty; put the text in place where that happened.
  useLayoutEffect(() => {
    const element = area.current;
    if (element && element.value !== value) element.value = value;
  }, [value]);
  // The observation is the text the editor really displays (its textarea), LF and no BOM, reported
  // once the textarea shows the loaded text (some engines fill it a moment after mount; after ~5 s
  // whatever it shows is reported as is). When the editor leaves (Changes view), it isn't shown any more.
  useEffect(() => {
    let tries = 0;
    let timer = 0;
    const read = () => {
      const shown = area.current ? normalizeText(area.current.value) : null;
      if (shown === null || (shown !== normalizeText(value) && tries < 25)) { tries += 1; timer = setTimeout(read, 200); return; }
      void observation.report({ runtimeId: runtime, content: shown, allowEmpty: true });
    };
    read(); // React's committed textarea is already the content witness.
    return () => clearTimeout(timer);
  }, [observation, runtime, value]);
  useEffect(() => () => observation.withdraw(), [observation]);
  const lines = useMemo(() => value.split("\n").length, [value]);
  const numbers = useMemo(() => Array.from({ length: lines }, (_, index) => index + 1).join("\n"), [lines]);
  const onKeyDown = event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); onSave(); return; }
    if (event.key === "Tab" && !event.ctrlKey && !event.altKey && !readOnly) {
      event.preventDefault();
      const element = event.currentTarget;
      const { selectionStart: start, selectionEnd: end } = element;
      const before = value.slice(0, start);
      const lineStart = before.lastIndexOf("\n") + 1;
      if (event.shiftKey) {
        const line = value.slice(lineStart);
        const remove = line.startsWith(unit) ? unit.length : line.startsWith("\t") ? 1 : (/^ +/.exec(line)?.[0].length || 0) && Math.min(unit.length, /^ +/.exec(line)[0].length);
        if (!remove) return;
        onChange(value.slice(0, lineStart) + value.slice(lineStart + remove));
        requestAnimationFrame(() => element.setSelectionRange(Math.max(lineStart, start - remove), Math.max(lineStart, end - remove)));
        return;
      }
      onChange(before + unit + value.slice(end));
      requestAnimationFrame(() => element.setSelectionRange(start + unit.length, start + unit.length));
    }
  };
  return (
    <div className="nx-fp-editor nx-app-plate">
      <pre ref={gutter} className="nx-fp-gutter" aria-hidden="true">{numbers}</pre>
      <textarea ref={area} className="nx-fp-text" value={value} spellCheck={false} readOnly={readOnly} aria-label="File text"
        wrap="off" autoCapitalize="off" autoComplete="off" autoCorrect="off"
        onChange={event => onChange(event.target.value)} onKeyDown={onKeyDown}
        onScroll={event => { if (gutter.current) gutter.current.scrollTop = event.currentTarget.scrollTop; }} />
    </div>
  );
}

function TextFile({ file, onReload }) {
  // Words left in this file earlier come back with it, still not saved.
  const [start] = useState(() => startFrom(file));
  const [text, setText] = useState(start.text);
  const [base, setBase] = useState({ hash: start.hash, text: start.base, git: file.git || {} });
  const [view, setView] = useState("edit");
  const [save, setSave] = useState({ status: "idle" });
  const [conflict, setConflict] = useState(null);
  const [diff, setDiff] = useState({ status: "idle" });
  const [external, setExternal] = useState(start.changedSince);
  const signal = useOs(state => state.appSignals?.files);
  const dirty = text !== base.text;
  const unit = useMemo(() => indentUnit(file.text), [file.text]);
  const current = useRef({ base, text });
  current.current = { base, text };
  const saving = useRef(false);
  const saveVersion = useRef(0);
  const open = useRef(true);
  // Until they are saved or undone, the words are kept outside this editor too, here and on the PC: every way out of it is safe.
  useEffect(() => {
    if (text !== base.text) holdDraft(file.path, { text, base: base.text, hash: base.hash, eol: file.eol, bom: file.bom }); else dropDraft(file.path);
  }, [file.path, file.eol, file.bom, text, base]);
  // A screen that fades out is drawn once more while it goes (inert): only the editor you can reach has something to say.
  const spot = useRef(null);
  useLayoutEffect(() => {
    const reachable = () => Boolean(spot.current) && !spot.current.closest("[inert]");
    open.current = true;
    if (reachable()) os.dismiss(waitsId(file.path));
    return () => { open.current = false; flushDrafts(file.path); if (reachable() && heldDraft(file.path) && !savesUnderWay.has(file.path)) saysKept(file); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const loadTheirs = () => { dropDraft(file.path); onReload(); };

  const doSave = useCallback(async (overwrite = false) => {
    if (!dirty && !overwrite) return;
    saving.current = true;
    savesUnderWay.add(file.path);
    saveVersion.current += 1;
    setSave({ status: "saving" });
    try {
      await settleDraft(file.path);
      const result = await panesCall("file.write", { path: file.path, text, baseHash: overwrite ? conflict?.currentHash : base.hash, eol: file.eol, bom: file.bom });
      if (!open.current) { // closed while it was saving; words written after that are still kept
        const held = heldDraft(file.path);
        if (held?.text === text) { dropDraft(file.path); os.dismiss(waitsId(file.path)); }
        else if (held) { holdDraft(file.path, { ...held, base: text, hash: result.hash }); saysKept(file); }
        return;
      }
      setBase({ hash: result.hash, text, git: result.git || base.git });
      setConflict(null);
      setExternal(false);
      setSave({ status: "saved", at: Date.now() });
    } catch (error) {
      if (!open.current) saysKept(file);
      if (error.status === 409) { setConflict(error.data || { error: error.message }); setSave({ status: "idle" }); }
      else setSave({ status: "error", error: error.message });
    } finally {
      saving.current = false;
      savesUnderWay.delete(file.path);
      keepOn(file.path);
    }
  }, [base, conflict, dirty, file, text]);

  // An agent or another window changed the file: reload quietly when nothing is unsaved, else say so.
  const check = useCallback(async () => {
    if (saving.current) return;
    const version = saveVersion.current;
    try {
      const fresh = await panesCall("file.read", { path: file.path });
      // Ignore reads overlapping our save and compare with the current editor,
      // not the state captured before this request finished.
      if (saving.current || version !== saveVersion.current) return;
      const { base, text } = current.current;
      if (!fresh.hash || fresh.hash === base.hash) return;
      if ((text === base.text || text === fresh.text) && fresh.editable) { setText(fresh.text); setBase({ hash: fresh.hash, text: fresh.text, git: fresh.git || {} }); setExternal(false); }
      else setExternal(true);
    } catch { /* the next focus checks again */ }
  }, [base, file.path, text]);
  const seen = useRef(signal?.seq || 0);
  useEffect(() => {
    if (!signal || signal.seq === seen.current) return;
    seen.current = signal.seq;
    void check();
  }, [signal, check]);
  useEffect(() => {
    const onFocus = () => void check();
    window.addEventListener("focus", onFocus);
    const timer = setInterval(() => { if (document.visibilityState === "visible") void check(); }, 1500);
    return () => { window.removeEventListener("focus", onFocus); clearInterval(timer); };
  }, [check]);

  useEffect(() => {
    if (view !== "diff") return undefined;
    let live = true;
    setDiff(current => ({ ...current, status: "loading" }));
    const timer = setTimeout(() => {
      panesCall("file.diff", { path: file.path, ...(dirty ? { text } : {}) })
        .then(data => { if (live) setDiff({ status: "ready", ...data }); })
        .catch(error => { if (live) setDiff({ status: "error", error: error.message }); });
    }, 150);
    return () => { live = false; clearTimeout(timer); };
  }, [view, dirty, text, file.path, base.hash]);

  const git = base.git || {};
  const changed = git.repo ? GIT_LABEL[git.status] ?? git.status ?? "" : "";
  const lines = text.split("\n").length;
  const state = save.status === "saving" ? "saving…" : dirty ? "not saved yet" : save.status === "saved" ? `saved ${new Date(save.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : changed;
  return (
    <AppFrame className="nx-fp" label={file.name}
      status={<span ref={spot} title={[file.path, `${formatSize(file.size)}, ${lines} lines, ${file.eol === "crlf" ? "Windows" : "Unix"} line ends`, git.repo ? `In ${git.repo}` : "Not in a git repository"].join("\n")}>{state}</span>}
      tools={git.repo ? <Segmented label="View" value={view} onChange={setView} options={[{ value: "edit", label: "Edit" }, { value: "diff", label: "Changes" }]} /> : null}
      action={dirty || save.status === "saving" ? <Button variant="primary" icon={Save} loading={save.status === "saving"} onClick={() => void doSave()} title={`Save (${keys("Ctrl S")})`}>Save</Button> : null}
      menu={<Menu label="More for this file" items={[
        isHtmlPage(file.name) && { id: "page", label: "See it as a page", icon: MonitorPlay, hint: dirty ? "Save first: the page shows what is saved" : "", disabled: dirty || save.status === "saving", onSelect: () => os.showPane("artifact", file.path) },
        dirty && { id: "undo", label: "Undo everything not saved", icon: RotateCcw, danger: true, onSelect: () => setText(base.text) },
        "-",
        { id: "files", label: "Show it in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", parentOf(file.path)) },
        { id: "path", label: "Copy its path", icon: Copy, onSelect: () => navigator.clipboard?.writeText(file.path) }]} />}>
      {conflict ? (
        <div className="nx-fp-banner is-needs" role="alert">
          <Icon as={TriangleAlert} size={15} />
          <span>This file changed on disk since you opened it. Your edits are still here.</span>
          <Button icon={Copy} onClick={() => void navigator.clipboard?.writeText(text)}>Copy mine</Button>
          <Button variant="outline" onClick={loadTheirs}>Load the new version</Button>
          {conflict.currentHash ? <Button variant="outline" onClick={() => void doSave(true)}>Save mine over it</Button> : null}
        </div>
      ) : external ? (
        <div className="nx-fp-banner" role="status">
          <Icon as={TriangleAlert} size={15} />
          <span>Someone else changed this file. Saving will ask before replacing their version.</span>
          <Button variant="outline" onClick={loadTheirs}>Load their version</Button>
        </div>
      ) : save.status === "error" ? (
        <div className="nx-fp-banner is-warn" role="alert"><Icon as={TriangleAlert} size={15} /><span>Not saved: {(<ErrorNotice error={save.error} />)}</span></div>
      ) : null}
      {view === "edit" ? (
        <Editor value={text} onChange={setText} onSave={() => void doSave()} unit={unit} readOnly={false} />
      ) : diff.status === "loading" && !diff.patch ? (
        <PaneLoading what="the changes" shape="rows" compact />
      ) : diff.status === "error" ? (
        <PaneMessage icon={TriangleAlert} title="Changes can't be shown">{(<ErrorNotice error={diff.error} />)}</PaneMessage>
      ) : !diff.git?.repo ? (
        <PaneMessage icon={GitCompare} title="Not in a git repository">{diff.reason || "There is no last commit to compare with."}</PaneMessage>
      ) : !diff.patch ? (
        <PaneMessage icon={GitCompare} title="No changes">This file is the same as in the last commit.</PaneMessage>
      ) : (
        <>
          <p className="nx-fp-note">Compared with {diff.against}{diff.unsaved ? ", including your unsaved edits" : ""}.</p>
          <div className="nx-app-plate"><DiffLines patch={diff.patch} /></div>
        </>
      )}
    </AppFrame>
  );
}

/** A Word/Excel document or a program: it opens for real in its program on Neyvia's hidden desktop, shown live in
 * the Preview pane (never a picture of the file, never a window on Paul's screen). */
function OpenInPreview({ file }) {
  const [state, setState] = useState({ status: "idle" });
  const program = previewProgram(file.name);
  const start = async () => {
    setState({ status: "opening" });
    try {
      const session = await openInPreview(file.path);
      setState({ status: "idle" });
      os.showPane("preview", String(session.id));
    } catch (error) { setState({ status: "error", error: error?.message || String(error) }); }
  };
  return (
    <PaneMessage icon={MonitorPlay} title={file.name}
      action={<Button variant="primary" icon={MonitorPlay} disabled={state.status === "opening"} onClick={start}>{state.status === "opening" ? `Starting ${program}…` : "Open in Preview"}</Button>}>
      {program === "the program" ? "Runs this program" : `Opens it in ${program}`} on Neyvia's hidden desktop and shows the real window live in Preview, where you and the agent can use it. Nothing opens on your screen. {formatSize(file.size)}.
      {state.status === "error" ? <ErrorNotice error={state.error} /> : null}
    </PaneMessage>
  );
}

/** The file was moved, deleted or closed to Neyvia, and words typed in it were never saved: here they are, with every way on. */
function KeptWithoutFile({ path, words, file, onAgain }) {
  const [state, setState] = useState({ busy: false, error: "" });
  const name = nameOf(path) || path;
  const done = () => { dropDraft(path); void letGo(path); os.dismiss(waitsId(path)); };
  const saveNew = async () => {
    setState({ busy: true, error: "" });
    try { await panesCall("file.write", { path, text: words.text, eol: words.eol, bom: words.bom }); done(); onAgain(); }
    catch (error) { setState({ busy: false, error: error.message }); }
  };
  return (
    <AppFrame className="nx-fp" label={name} status="not saved yet"
      action={file.missing ? <Button variant="primary" icon={Save} loading={state.busy} onClick={() => void saveNew()}>Save as a new file</Button> : null}
      menu={<Menu label="More for this file" items={[{ id: "again", label: "Try to open it again", icon: RotateCcw, onSelect: onAgain }]} />}>
      <PaneRefused reason={file.error} />
      <div className="nx-fp-banner is-needs" role="alert">
        <Icon as={TriangleAlert} size={15} />
        <span>{file.missing ? "This file was moved or deleted. What you typed in it is still here." : "This file can't be opened now. What you typed in it is still here."}</span>
        <Button icon={Copy} onClick={() => void navigator.clipboard?.writeText(words.text)}>Copy it</Button>
        <Button variant="outline" onClick={() => { done(); os.closeStage?.(); }}>Throw it away</Button>
      </div>
      {state.error ? <div className="nx-fp-banner is-warn" role="alert"><Icon as={TriangleAlert} size={15} /><span>Not saved: <ErrorNotice error={state.error} /></span></div> : null}
      <Editor value={words.text} onChange={() => {}} onSave={() => {}} unit="  " readOnly />
    </AppFrame>
  );
}

export function NxFilePane({ target }) {
  const [file, setFile] = useState({ status: "loading" });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!target) return undefined;
    let live = true;
    setFile({ status: "loading" });
    const { path, time } = splitMediaTime(target);
    (async () => {
      const data = await panesCall("file.read", { path });
      if (data.editable && !heldDraft(data.path)) {
        const kept = await keptFor(data.path);
        if (kept?.held) takeKept(data.path, kept);
        else if (kept) { os.notify({ id: `file-not-kept:${data.path}`, level: "warning", message: lostWords(kept) }); void letGo(data.path); }
      }
      if (live) setFile({ status: "ready", ...data, time });
    })().catch(async error => {
      const kept = heldDraft(path) || await keptFor(path).catch(() => null); // the file is gone or closed to Neyvia: its words are not
      if (live) setFile({ status: "error", error: error.message, missing: error.status === 404, kept });
    });
    return () => { live = false; };
  }, [target, version]);

  if (!target) return <PaneMessage title="No file chosen"><PaneRefused reason="No file chosen" />Ask for a file by its path, or open one from Files.</PaneMessage>;
  if (file.status === "loading") return <PaneLoading what="this file" shape="page" />;
  if (file.status === "error") {
    const { path } = splitMediaTime(target);
    const mine = typeof file.kept?.text === "string" ? file.kept : null;
    if (mine) return <KeptWithoutFile path={path} words={mine} file={file} onAgain={() => setVersion(value => value + 1)} />;
    return (
      <PaneMessage icon={TriangleAlert} title={file.missing ? "File not found" : "This file can't be opened"}
        action={<Button variant="outline" onClick={() => setVersion(value => value + 1)}>Try again</Button>}>
        <PaneRefused reason={file.error} />{(<ErrorNotice error={file.error} />)}
      </PaneMessage>
    );
  }
  if (file.kind === "folder") return <FolderList path={file.path} />;
  if (file.media) return <NxMediaPreview key={file.path + file.time} file={file} time={file.time} />;
  if (file.editable) return <TextFile key={`${file.path}:${version}`} file={file} onReload={() => setVersion(value => value + 1)} />;
  // The text editor has a size limit. HTML still has the guarded, sandboxed page viewer.
  if (!file.binary && isHtmlPage(file.name)) {
    return <Suspense fallback={<PaneLoading what="this file" shape="page" />}><HtmlPreview key={file.path} target={file.path} /></Suspense>;
  }
  if (file.openWith === "image") return <div className="nx-pane-image"><ObservedImage src={rawUrl(file.path)} alt={file.name} runtime={`image:${file.path}`.slice(0, 128)} /></div>;
  if (file.openWith === "pdf") return <Suspense fallback={<PaneLoading what="this file" shape="page" />}><ObserveDom /><NxPdfApp target={file.path} embedded /></Suspense>;
  if (opensInPreview(file.path)) return <OpenInPreview file={file} />;
  return (
    <PaneMessage title={file.name} action={<Button variant="outline" icon={FolderOpen} onClick={() => os.openApp("files", "documents", parentOf(file.path))}>Show in Files</Button>}>
      <PaneRefused reason={file.reason || "Neyvia can't show this kind of file"} />{file.reason || "Neyvia can't show this kind of file."} {formatSize(file.size)}, last changed {new Date(file.modified * 1000).toLocaleString("en-GB")}.
    </PaneMessage>
  );
}
