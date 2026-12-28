import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ChevronRight, Copy, Eye, EyeOff, File, FileAudio, FileImage, FileText, FileVideo, Folder, FolderInput, FolderPlus, Home, LayoutGrid, List, MoreHorizontal, NotebookPen, PencilLine, RotateCcw, SearchX, Trash2, Undo2 } from "lucide-react";
import { PREVIEW_OPENABLE, openInPreview, opensInPreview, previewProgram } from "./nxCuaApi.js";

import "./nxDocs.css";
import { Button, CloseButton, Icon, IconButton, local, Spinner, useMedia } from "./nxPrimitives.jsx";
import { innerOf, useInnerStep } from "./nxTrail.js";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Find, Menu, Row, Section } from "./NxPage.jsx";
import { when } from "./nxWhen.js";
import { binName } from "./nxMachine.js";
import { os, useOs } from "./nxOsStore.js";
import { filesCall, formatSize, joinPath, nameOf, parentOf, rawUrl } from "./nxDocsApi.js";
import { LOCAL_DRAG, REMOTE_DRAG, dragSource, dropIntent, hasDrag, parsePcTarget } from "./nxDevicesModel.js";
import { OtherPcsTree, RemotePane, SendToPc, TransfersStrip, pairedDevices, takeFrom, useDevices } from "./NxOtherPcs.jsx";
import { SaveHere } from "./NxSaveHere.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { atOnce, keptNotice } from "./nxAtOnce.js";
import { isHtmlPage } from "./nxFileTargets.js";
import { nameProblem, rowWords, takenAnswer, typedFolder } from "./nxFilesModel.js";
import { plainSentence } from "./nxErrorModel.js";
import { ServiceImg } from "./NxServiceImg.jsx";
import { ServiceMedia } from "./NxPageAddress.jsx";

// The one notice for the last delete (or change) here: what comes next takes its place.
const FILES_CHANGE = "files-change";

// Files (Documents suite): a file explorer over Home, the workspace, Neyvia
// Notes and project folders. Paul and the bot side (neyvia.files.*) change the
// same folders; delete always goes to the Recycle Bin and the last move,
// rename, new folder or delete can be undone from either side.

const PLACE_ICONS = { home: Home, workspace: Folder, notes: NotebookPen, project: Folder };
const KIND_ICONS = { folder: Folder, image: FileImage, audio: FileAudio, video: FileVideo, pdf: FileText, notes: NotebookPen, text: FileText };
const DRAG_TYPE = LOCAL_DRAG;
const PANES = { text: "file", image: "artifact", audio: "file", video: "file" }; // where these are seen whole; text can be changed there
const MOST_FOUND = 60;
const phoneWidth = () => window.matchMedia("(max-width: 760px)").matches;

function TreeNode({ place, path, name, icon, depth, cwd, onGo, onDropPath, refreshKey }) {
  const [open, setOpen] = useState(false);
  const [children, setChildren] = useState(null);
  const [over, setOver] = useState(false);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    filesCall("list", { path }).then(result => { if (!cancelled) setChildren(result.entries.filter(entry => entry.kind === "folder" && !entry.protected)); })
      .catch(() => { if (!cancelled) setChildren([]); });
    return () => { cancelled = true; };
  }, [open, path, refreshKey]);
  const here = cwd && cwd.toLowerCase() === path.toLowerCase();
  return (
    <li>
      <div className={`nx-files-node${here ? " is-on" : ""}${over ? " is-drop" : ""}`} style={{ paddingLeft: `calc(var(--nx-space-4) + ${depth} * var(--nx-space-12))` }}
        onDragOver={event => { if (hasDrag(event.dataTransfer, DRAG_TYPE, REMOTE_DRAG)) { event.preventDefault(); setOver(true); } }}
        onDragLeave={() => setOver(false)}
        onDrop={event => { event.preventDefault(); setOver(false); onDropPath(dragSource(event.dataTransfer), path); }}>
        <button type="button" className={`nx-files-twist${open ? " is-open" : ""}`} aria-expanded={open} aria-label={open ? `Collapse ${name}` : `Expand ${name}`} onClick={() => setOpen(!open)}>
          <DisclosureIcon open={open} />
        </button>
        <button type="button" className="nx-files-nodename" data-openable="" onClick={() => onGo(path)} title={path}
          onKeyDown={event => { if (["ArrowRight", "ArrowLeft"].includes(event.key)) { event.preventDefault(); setOpen(event.key === "ArrowRight"); } }}>
          <Icon as={icon || Folder} size={14} /><span>{name}</span>
        </button>
      </div>
      {open && children?.length ? (
        <ul>{children.map(child => <TreeNode key={child.path} place={place} path={child.path} name={child.name} depth={depth + 1} cwd={cwd} onGo={onGo} onDropPath={onDropPath} refreshKey={refreshKey} />)}</ul>
      ) : null}
    </li>
  );
}

/** What a file or folder offers: the same items on its row's dots, a right-click, Shift+F10, and in its quick look. */
function fileItems(item, { onRename, onMove, onTrash, onLook = null }) {
  return [
    onLook ? { id: "look", label: "Quick look", icon: Eye, note: "Space", onSelect: onLook } : null,
    { id: "rename", label: "Rename", icon: PencilLine, note: "F2", onSelect: onRename },
    { id: "move", label: "Move to another folder", icon: FolderInput, onSelect: onMove },
    { id: "copy", label: "Copy its path", icon: Copy, onSelect: () => void navigator.clipboard?.writeText(item.path) },
    "-",
    { id: "delete", label: "Delete", icon: Trash2, note: binName(), danger: true, onSelect: onTrash },
  ];
}

function QuickPlayer({ item, player }) {
  const [unavailable, setUnavailable] = useState(false);
  if (unavailable) return <p className="nx-files-looknote" role="status">No preview. Open the file to check it again.</p>;
  const src = rawUrl(item.path) + (item.mediaVersion ? `&version=${encodeURIComponent(item.mediaVersion)}` : "");
  return <ServiceMedia as={item.openWith} playerRef={player} src={src} controls playsInline preload="metadata"
    aria-label={`Preview ${item.name}`} onError={() => setUnavailable(true)} />;
}

function QuickLook({ item, info, onOpen, onRename, onMove, onTrash, onClose, player, devices = [] }) {
  if (!item) return null;
  const kind = item.openWith;
  const web = item.kind === "file" && isHtmlPage(item.name);
  const program = item.kind === "file" && opensInPreview(item.path);
  const openLabel = web ? "Open the web page" : kind === "pdf" ? "Open the PDF" : kind === "notes" ? "Open in Notes"
    : kind === "folder" ? "Open the folder" : kind === "audio" ? "Open audio" : kind === "video" ? "Open video"
    : program ? `Open in ${previewProgram(item.name)}` : PANES[kind] ? "Open" : "";
  return (
    <aside className="nx-files-look nx-scroll" aria-label={`Quick look: ${item.name}`} data-nx-comment-target={`files:${String(item.path).replace(/\\/g, "/")}`} data-nx-comment-kind={kind === "image" ? "image" : kind === "text" || kind === "notes" ? "text" : "dom"} data-nx-comment-label={item.name}
      ref={element => { if (element) element.__nxText = () => info?.preview || ""; }}>
      <div className="nx-files-lookhead">
        <strong title={item.name}>{item.name}</strong>
        <Menu label={`More for ${item.name}`} items={fileItems(item, { onRename, onMove, onTrash })} />
        <CloseButton label="Close quick look" onClick={onClose} />
      </div>
      <div className="nx-files-lookbody">
        {kind === "image" ? <ServiceImg src={rawUrl(item.path)} alt={item.name} /> : null}
        {kind === "audio" || kind === "video" ? (
          <QuickPlayer key={JSON.stringify([item.path, item.mediaVersion])} item={item} player={player} />
        ) : null}
        {(kind === "text" || kind === "notes") && info?.preview != null ? (
          <pre>{info.preview}{info.previewTruncated ? "\n…" : ""}</pre>
        ) : null}
        {(kind === "text" || kind === "notes") && !info ? <Spinner size={14} /> : null}
        {kind === "pdf" || kind === "folder" || kind === "none" ? (
          <div className="nx-files-lookicon"><Icon as={KIND_ICONS[kind] || File} size={36} /></div>
        ) : null}
      </div>
      <dl className="nx-files-facts">
        {item.kind === "file" ? <><dt>Size</dt><dd>{formatSize(item.size)}</dd></> : <><dt>Items</dt><dd>{info?.items ?? "…"}</dd></>}
        <dt>Changed</dt><dd>{new Date(item.modified).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })}</dd>
      </dl>
      {!program && !web && item.kind === "file" && PREVIEW_OPENABLE.test(item.name) ? <p className="nx-files-looknote">Neyvia can't show this kind of file here. Open it from its folder on the PC.</p> : null}
      <div className="nx-files-lookactions">
        {openLabel ? <Button variant="outline" onClick={onOpen} title={program && !web ? `${previewProgram(item.name)} runs out of sight and shows here. Nothing opens on your screen.` : undefined}>{openLabel}</Button> : null}
        {item.kind === "file" && !item.hidden && <SaveHere path={item.path} />}
        {!item.protected ? <SendToPc path={item.path} devices={devices} /> : null}
      </div>
    </aside>
  );
}

/** A picture's thumbnail in the grid: it fades in once loaded and quietly gives way to the icon if it can't load. */
function Thumb({ path }) {
  const [state, setState] = useState("loading");
  if (state === "failed") return null;
  return <ServiceImg className={`nx-files-thumb is-${state}`} src={rawUrl(path)} alt="" loading="lazy" decoding="async" onLoad={() => setState("ready")} onError={() => setState("failed")} />;
}

/** What the folder holds: "3 folders, 12 files". */
function holds(entries, hidden) {
  const folders = entries.filter(entry => entry.kind === "folder").length;
  const files = entries.length - folders;
  return [folders ? `${folders} ${folders === 1 ? "folder" : "folders"}` : "", files ? `${files} ${files === 1 ? "file" : "files"}` : "", hidden ? `${hidden} hidden` : ""].filter(Boolean).join(", ");
}

export function NxFilesApp({ target }) {
  const [places, setPlaces] = useState([]);
  const [cwd, setCwd] = useState(null);
  const [listing, setListing] = useState({ status: "loading", entries: [], crumbs: [] });
  const phone = useMedia("(max-width: 760px)");
  const [history, setHistory] = useState(() => innerOf("files").split("\n").slice(0, 1).filter(Boolean)); // back on a phone: the folder it was opened at
  const [selected, setSelected] = useState(null);
  const [info, setInfo] = useState(null);
  const [look, setLook] = useState(false);
  const [rowMenu, setRowMenu] = useState(""); // the row whose menu is open
  const [filter, setFilter] = useState("");
  const [showHidden, setShowHidden] = useState(() => local.get("files.hidden", false));
  const [renaming, setRenaming] = useState(null); // { path, value } | { path: null, value } for a new folder
  const [moving, setMoving] = useState(null); // { path, value }
  const [dropOver, setDropOver] = useState(null);
  const [treeKey, setTreeKey] = useState(0);
  const [canUndo, setCanUndo] = useState(false);
  // Another PC's folders (cross-pc): { device, path } while one is open; side by side keeps this PC's list beside it.
  const [remote, setRemote] = useState(() => parsePcTarget(target));
  const [split, setSplit] = useState(() => local.get("files.split", false));
  // List or grid (pictures as thumbnails), remembered.
  const [layout, setLayout] = useState(() => (local.get("files.layout", "list") === "grid" ? "grid" : "list"));
  const toggleLayout = () => { const next = layout === "grid" ? "list" : "grid"; setLayout(next); local.set("files.layout", next); };
  const { data: deviceData } = useDevices();
  const paired = useMemo(() => pairedDevices(deviceData), [deviceData]);
  const remoteDevice = remote ? (deviceData?.devices || []).find(device => device.id === remote.device) : null;
  // A Take that just landed in the folder on screen shows up without a refresh.
  const landed = (deviceData?.transfers || []).filter(transfer => transfer.direction === "take" && transfer.status === "done"
    && cwd && parentOf(transfer.to || "").toLowerCase() === cwd.toLowerCase()).length;
  const listRef = useRef(null);
  const previewPlayer = useRef(null);
  const pressed = useRef(null); // the row a double press started on: a folder that opened under the pointer must not open a second thing
  const [placesOpen, setPlacesOpen] = useState(false); // in a narrow window: the places, or the folder
  const request = useRef(0); // only the latest listing request may land (fast clicks)
  const reveal = useRef(null); // a path to select once its folder has loaded (a finished Take's "Show")
  const signal = useOs(state => state.appSignals?.files);
  const now = cwd;
  const here = useRef(null); // the folder on screen, for an answer that comes later
  here.current = cwd;

  const load = useCallback(async (path, { keepSelection = false } = {}) => {
    const ticket = ++request.current;
    setListing(current => ({ ...current, status: "loading" }));
    try {
      const result = await filesCall("list", { path, showHidden });
      if (ticket !== request.current) return;
      setListing({ status: "ready", ...result });
      setCwd(result.path);
      local.set("files.cwd", result.path);
      if (!keepSelection) { setSelected(null); setInfo(null); }
      if (reveal.current && result.entries?.some(entry => entry.path === reveal.current)) setSelected(reveal.current);
      reveal.current = null;
    } catch (error) {
      if (ticket === request.current) setListing(current => ({ ...current, status: "error", error: error.message }));
    }
  }, [showHidden]);

  const go = useCallback(path => {
    if (!path || path === cwd) return;
    if (cwd) setHistory(current => [...current.slice(-30), cwd]);
    setFilter(""); setRenaming(null); setMoving(null); setPlacesOpen(false); setLook(false);
    void load(path);
  }, [cwd, load]);

  useEffect(() => {
    let cancelled = false;
    filesCall("list", {}).then(result => {
      if (cancelled) return;
      const found = result.places || [];
      setPlaces(found);
      const start = innerOf("files").split("\n")[1] || (parsePcTarget(target) ? null : target) || local.get("files.cwd", null) || found[0]?.path;
      if (start) void load(start);
    }).catch(error => !cancelled && setListing({ status: "error", error: error.message, entries: [], crumbs: [] }));
    return () => { cancelled = true; };
    // the first folder only; later targets are handled below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    const pc = parsePcTarget(target);
    if (pc) { setRemote(pc); return; } // Accounts › Other PCs › Open
    if (target && places.length) {
      setRemote(null);
      go(target); /* a model or Notes asked for a folder */
    }
  }, [target]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (cwd) void load(cwd, { keepSelection: true }); }, [showHidden]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (landed && cwd) void load(cwd, { keepSelection: true }); }, [landed]); // eslint-disable-line react-hooks/exhaustive-deps

  // A model changed files: refresh what's on screen.
  useEffect(() => {
    if (!signal || !cwd) return;
    setCanUndo(true);
    void load(cwd, { keepSelection: true });
    setTreeKey(key => key + 1);
  }, [signal?.seq]); // eslint-disable-line react-hooks/exhaustive-deps

  const item = useMemo(() => listing.entries.find(entry => entry.path === selected) || null, [listing.entries, selected]);
  useEffect(() => {
    if (!item) { setInfo(null); return undefined; }
    let cancelled = false;
    setInfo(null);
    const timer = setTimeout(() => {
      filesCall("stat", { path: item.path, preview: item.openWith === "text" || item.openWith === "notes" })
        .then(result => { if (!cancelled) setInfo(result); }).catch(() => {});
    }, 120);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [item]);

  const refresh = () => { void load(cwd, { keepSelection: true }); setTreeKey(key => key + 1); };
  const say = message => os.notify({ id: FILES_CHANGE, level: "warning", message });
  const fail = error => { const taken = takenAnswer(error); if (taken) say(taken); else os.notify({ id: FILES_CHANGE, level: "error", message: error.message }); };
  // One notice for the last change: the next change, its Undo or its refusal takes its place rather than stacking up.
  const undoable = message => {
    setCanUndo(true);
    os.notify({ id: FILES_CHANGE, level: "success", message }); // Undo stands in the line of tools, for as long as there is something to undo
  };

  const deleting = useRef(null); // a delete still on its way: Undo waits for it
  const undo = async () => {
    try {
      if (await deleting.current) { setCanUndo(false); return; } // the delete was refused: nothing left to take back
      const result = await filesCall("undo");
      setCanUndo(false);
      os.notify({ id: FILES_CHANGE, level: "success", message: result.message });
      refresh();
    } catch (error) { setCanUndo(false); fail(error); }
  };

  const open = entry => {
    if (!entry) return;
    if (entry.kind === "folder") { if (!entry.protected) go(entry.path); return; }
    if (isHtmlPage(entry.name)) { os.showPane("artifact", entry.path); return; }
    if (entry.openWith === "pdf") {
      void filesCall("stat", { path: entry.path }).then(result => {
        os.openApp("pdf", "documents", result.pdfApp ? entry.path : rawUrl(entry.path, true));
      }).catch(fail);
      return;
    }
    if (entry.openWith === "notes") { os.openApp("notes", "documents", entry.path); return; }
    if (PANES[entry.openWith]) {
      const player = previewPlayer.current;
      const at = entry.path === item?.path && player && !player.ended ? player.currentTime : 0;
      player?.pause();
      const time = at > 0 && Number.isFinite(at) ? `#t=${at.toFixed(3)}` : "";
      os.showPane(PANES[entry.openWith], entry.path + time);
      return;
    }
    if (opensInPreview(entry.path)) {
      // The real program, hidden: the Preview pane shows its window live and you can use it there.
      os.notify({ level: "info", message: `Opening ${nameOf(entry.path)} in ${previewProgram(entry.path)} on Neyvia's hidden desktop…` });
      void openInPreview(entry.path).then(session => os.showPane("preview", String(session.id))).catch(fail);
      return;
    }
    setSelected(entry.path); setLook(true);
  };

  // `asked`: Enter was pressed. A name that can't be used then stays in its box to be put right; a press elsewhere closes it.
  const commitRename = async ({ asked = false } = {}) => {
    if (!renaming || renaming.path === null && !cwd) return; // the folder it goes in is still being read: the name stays in its box
    const value = renaming.value.trim();
    const current = renaming, folder = cwd;
    const own = current.path === null ? "" : nameOf(current.path);
    const problem = value && value !== own ? nameProblem(value, listing.entries, own) : "";
    if (problem) { say(problem); if (!asked) setRenaming(null); return; }
    setRenaming(null);
    if (!value) return;
    try {
      if (current.path === null) {
        const result = await filesCall("mkdir", { path: joinPath(cwd, value) });
        setSelected(result.entry.path);
        undoable(`Folder “${value}” created`);
      } else {
        if (value === own) return;
        const result = await filesCall("move", { from: current.path, to: joinPath(parentOf(current.path), value) });
        setSelected(result.to);
        undoable(`Renamed to “${value}”`);
      }
      refresh();
    } catch (error) {
      fail(error);
      if (asked && here.current === folder) setRenaming(other => other || current);
    }
  };

  const moveTo = async (from, to) => {
    if (!from || !to || parentOf(from).toLowerCase() === to.toLowerCase() || from.toLowerCase() === to.toLowerCase()) return;
    try {
      const result = await filesCall("move", { from, to });
      setMoving(null);
      undoable(`Moved “${nameOf(from)}” to ${nameOf(parentOf(result.to)) || parentOf(result.to)}`);
      refresh();
    } catch (error) { fail(error); }
  };

  // The move form: the folder that was typed has to be there. Anything else would become the file's new name.
  const moveTyped = async () => {
    const wrong = text => setMoving(current => (current ? { ...current, wrong: text } : current));
    const to = typedFolder(moving.value, cwd, listing.entries);
    if (!to) return;
    try {
      const found = await filesCall("stat", { path: to.path });
      if (found.kind !== "folder") { wrong(to.missing); return; }
      if (parentOf(moving.path).toLowerCase() === found.path.toLowerCase()) { wrong("It is in that folder already."); return; }
      if (moving.path.toLowerCase() === found.path.toLowerCase()) { wrong("A folder can't move inside itself."); return; }
      await moveTo(moving.path, found.path);
    } catch (error) { wrong(/^Nothing is at that path/.test(error.message) ? to.missing : plainSentence(error) || to.missing); }
  };

  // The row leaves at the press; Windows' Recycle Bin can take seconds. A refusal brings it back with the reason.
  const trash = entry => {
    if (!entry) return;
    const done = atOnce({
      show: () => {
        setListing(current => ({ ...current, entries: (current.entries || []).filter(row => row.path !== entry.path) }));
        setSelected(null); setLook(false);
        undoable(`“${entry.name}” is in the ${binName()}`);
        return () => setCanUndo(false);
      },
      send: () => filesCall("trash", { path: entry.path }),
    }).then(error => {
      if (error) os.notify(keptNotice(entry.name, error, FILES_CHANGE));
      if (deleting.current === done) deleting.current = null; // an Undo already waiting holds its own copy
      refresh();
      return error;
    });
    deleting.current = done;
  };

  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return needle ? listing.entries.filter(entry => entry.name.toLowerCase().includes(needle)) : listing.entries;
  }, [listing.entries, filter]);

  // A folder opened with the keys keeps them: the new list takes the focus the old one had.
  const byKeys = useRef(false);
  useEffect(() => { if (byKeys.current && listing.status === "ready") { byKeys.current = false; listRef.current?.focus(); } }, [cwd, listing.status]);
  const onKeyDown = event => {
    if (event.altKey) return;
    if (event.target.closest(".nx-page-find") && shown.length && (event.key === "ArrowDown" || (event.key === "Enter" && filter))) {
      event.preventDefault();
      if (event.key === "Enter") { byKeys.current = true; if (placesOpen) { setPlacesOpen(false); setFilter(""); } open(shown.find(entry => entry.path === selected) || shown[0]); return; }
      const found = placesOpen && event.currentTarget.querySelector(".nx-files-found .nx-page-row-main");
      if (found && found.getClientRects().length) { found.focus(); return; } // narrow: what was found stands under the box
      setSelected(shown[0].path); listRef.current?.focus(); return;
    }
    if (event.target.closest("input, .nx-app-side, [role=menu]")) return;
    // On a button these keys are the button's own; the arrow keys lead back to the list.
    if ([" ", "Delete", "F2"].includes(event.key) && event.target.closest("button, a, textarea, select")) return;
    const index = shown.findIndex(entry => entry.path === selected);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = shown[Math.max(0, Math.min(shown.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)))];
      if (next) { setSelected(next.path); listRef.current?.focus({ preventScroll: true }); listRef.current?.querySelector(`[data-path="${CSS.escape(next.path)}"]`)?.scrollIntoView({ block: "nearest" }); }
    } else if (event.key === "Enter" && item && !event.target.closest("button")) { event.preventDefault(); byKeys.current = true; open(item); }
    else if (event.key === "F2" && item) { event.preventDefault(); setRenaming({ path: item.path, value: item.name }); }
    else if (event.key === "Delete" && item) { event.preventDefault(); void trash(item); }
    else if (event.key === "Backspace") { event.preventDefault(); if (listing.parent) { byKeys.current = true; go(listing.parent); } } // left alone, some browsers would leave Files with it
    else if (event.key === " " && item) { event.preventDefault(); setLook(value => !value); }
    else if (((event.shiftKey && event.key === "F10") || event.key === "ContextMenu") && item) { event.preventDefault(); setRowMenu(item.path); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") { event.preventDefault(); void undo(); }
  };

  // Esc closes the open look first; only then does it lead back to the places on the left (AppFrame).
  const closeLook = event => {
    if (event.key !== "Escape" || !look || event.target.closest("input, [role=menu], .nx-app-side")) return;
    event.preventDefault(); event.stopPropagation();
    setLook(false); listRef.current?.focus();
  };

  const back = () => {
    const previous = history.at(-1);
    if (!previous) return;
    setHistory(current => current.slice(0, -1));
    void load(previous);
  };
  // On a phone the folders you opened are one step inside Files: Back leads to the one it started at, then out.
  useInnerStep("files", history.length && cwd && cwd !== history[0] ? `${history[0]}\n${cwd}` : "", at => {
    const [first, folder] = at.split("\n");
    if (folder) { setHistory([first]); void load(folder); } else if (history.length) { setHistory([]); setPlacesOpen(false); setLook(false); void load(history[0]); }
  }, phone);

  // A drop from this PC moves; a drop from another PC takes a copy into that folder.
  const dropInto = (source, folder) => {
    if (!folder) return;
    const intent = dropIntent(source, { path: folder });
    if (intent === "move") { void moveTo(source.path, folder); return; }
    if (intent !== "take") return;
    const device = (deviceData?.devices || []).find(row => row.id === source.device);
    if (device) void takeFrom(device, source.path, folder);
  };
  const dropProps = path => ({
    onDragOver: event => {
      if (!hasDrag(event.dataTransfer, DRAG_TYPE, REMOTE_DRAG)) return;
      event.preventDefault(); event.stopPropagation();
      event.dataTransfer.dropEffect = hasDrag(event.dataTransfer, REMOTE_DRAG) ? "copy" : "move";
      setDropOver(path);
    },
    onDragLeave: () => setDropOver(null),
    onDrop: event => { event.preventDefault(); event.stopPropagation(); setDropOver(null); dropInto(dragSource(event.dataTransfer), path); },
  });
  // The list itself takes another PC's files into the folder on screen.
  const listDrop = {
    onDragOver: event => { if (cwd && hasDrag(event.dataTransfer, REMOTE_DRAG)) { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; setDropOver(cwd); } },
    onDragLeave: event => { if (!event.currentTarget.contains(event.relatedTarget)) setDropOver(null); },
    onDrop: event => { const source = dragSource(event.dataTransfer); if (source?.device) { event.preventDefault(); setDropOver(null); dropInto(source, cwd); } },
  };
  // Narrow: a press on what was found shows it in its folder, as a press on its row does.
  const showFound = entry => {
    setPlacesOpen(false); setFilter("");
    if (entry.kind === "folder") { open(entry); return; }
    setSelected(entry.path); setLook(true);
  };
  const finding = filter.trim();
  const folderName = (listing.crumbs || []).at(-1)?.name || nameOf(cwd) || "";
  const openRemote = device => { setRemote({ device: device.id, path: null }); setLook(false); };
  const toggleSplit = () => { setSplit(!split); local.set("files.split", !split || null); };

  return (
    <AppFrame className={`nx-files${look && item ? " has-look" : ""}${remoteDevice && split ? " is-split" : ""}`} label="Files" onKeyDown={onKeyDown} onKeyDownCapture={closeLook}
      showing={placesOpen ? "list" : "work"} onBack={() => setPlacesOpen(true)} backLabel="Show all places" listLabel="Places"
      find={<Find value={filter} onChange={setFilter} label="Find in this folder" />}
      title={<>
        {history.length > (phone ? 1 : 0) ? <IconButton className="nx-files-lastfolder" icon={ArrowLeft} label="Back to the last folder" onClick={back} /> : null}
        <ol className="nx-files-crumbs" aria-label="Folder path">
          {(listing.crumbs || []).map((crumb, index) => (
            <li key={crumb.path} className={dropOver === crumb.path ? "is-drop" : ""} {...dropProps(crumb.path)}>
              {index ? <Icon as={ChevronRight} size={12} /> : null}
              <button type="button" onClick={() => go(crumb.path)} aria-current={crumb.path === cwd ? "page" : undefined} title={crumb.path}>{crumb.name}</button>
            </li>
          ))}
        </ol>
      </>}
      status={listing.status === "ready" && !remote ? holds(shown, showHidden ? 0 : listing.hiddenCount) : null}
      tools={canUndo ? <Button icon={Undo2} aria-label="Undo last change" onClick={() => void undo()}>Undo</Button> : null}
      // Pressed again while the new folder waits for its name, it goes on waiting: the press must not take the name box away.
      action={<Button variant="primary" icon={FolderPlus} aria-label="New folder" onMouseDown={event => { if (renaming?.path === null) event.preventDefault(); }}
        onClick={() => { if (renaming?.path === null) return; setPlacesOpen(false); setRenaming({ path: null, value: "New folder" }); }}>New folder</Button>}
      menu={<Menu label="More for Files" items={[
        { id: "layout", label: layout === "grid" ? "Show as a list" : "Show as a grid", icon: layout === "grid" ? List : LayoutGrid, onSelect: toggleLayout },
        { id: "hidden", label: "Show hidden files", icon: showHidden ? Eye : EyeOff, checked: showHidden, note: showHidden ? "on" : listing.hiddenCount ? String(listing.hiddenCount) : "", onSelect: () => { setShowHidden(!showHidden); local.set("files.hidden", !showHidden || null); } },
        "-",
        { id: "refresh", label: "Read the folder again", icon: RotateCcw, onSelect: refresh },
      ]} />}
      list={<>{finding && !remote ? (
        <div className="nx-files-found">
          <Section title={folderName ? `Found in ${folderName}` : "Found here"} count={shown.length}>
            {shown.slice(0, MOST_FOUND).map(entry => <Row key={entry.path} mark={<Icon as={entry.kind === "folder" ? Folder : KIND_ICONS[entry.openWith] || File} size={15} />} title={entry.name} line={[entry.kind === "folder" ? "Folder" : formatSize(entry.size), when(entry.modified)].join(", ")} onOpen={() => showFound(entry)} />)}
          </Section>
          {shown.length > MOST_FOUND ? <p className="nx-files-more">Showing the first {MOST_FOUND}. Type more of the name to find the rest.</p> : null}
          {!shown.length && listing.status === "ready" ? <p className="nx-files-more">Nothing here is called “{finding}”.</p> : null}
        </div>
      ) : null}
      <nav className="nx-files-tree" aria-label="Places">
        <ul>
          {places.map(place => (
            <TreeNode key={place.path} place={place} path={place.path} name={place.name} icon={PLACE_ICONS[place.kind]} depth={0} cwd={now}
              onGo={path => { if (remote && !split) setRemote(null); setPlacesOpen(false); go(path); }} onDropPath={dropInto} refreshKey={treeKey} />
          ))}
        </ul>
        <OtherPcsTree data={deviceData} current={remote?.device} onOpen={openRemote} />
      </nav></>}>
      <div className="nx-files-stack">
      <div className="nx-files-panes">
      <section className={`nx-files-main${remoteDevice && !split ? " is-hidden" : ""}`} aria-label="This PC">
        {moving ? (
          <form className="nx-files-moveform" onSubmit={event => { event.preventDefault(); void moveTyped(); }}>
            <span>Move “{nameOf(moving.path)}” to</span>
            <input className="nx-input" autoFocus value={moving.value} onFocus={event => event.target.select()} onChange={event => setMoving({ path: moving.path, value: event.target.value })} aria-label="Destination folder" aria-invalid={moving.wrong ? true : undefined}
              onKeyDown={event => { if (event.key === "Escape") setMoving(null); }} />
            <Button size="sm" variant="outline" type="submit">Move</Button>
            <Button size="sm" onClick={() => setMoving(null)}>Cancel</Button>
            {moving.wrong ? <span className="nx-files-movewrong" role="alert">{moving.wrong}</span> : <span className="nx-files-movehint">Type the name of a folder here, or a full path.<span className="nx-files-dragtoo"> You can also drag it onto a folder.</span></span>}
          </form>
        ) : null}

        <div className="nx-files-body">
          <div ref={listRef} key={cwd || "places"} className={`nx-files-list nx-scroll is-${layout}${dropOver && dropOver === cwd ? " is-drop" : ""}`} role="listbox" aria-label={folderName ? `Files in ${folderName}` : "Files"} tabIndex={0} {...listDrop}>
            {renaming?.path === null ? (
              <div className="nx-files-row is-new">
                <Icon as={Folder} size={15} />
                <input className="nx-files-rename" autoFocus value={renaming.value} aria-label="New folder name" onFocus={event => event.target.select()}
                  onChange={event => setRenaming({ ...renaming, value: event.target.value })} onBlur={() => void commitRename()}
                  onKeyDown={event => { if (event.key === "Enter") void commitRename({ asked: true }); if (event.key === "Escape") setRenaming(null); }} />
              </div>
            ) : null}
            {listing.status === "error" ? <div className="nx-docs-empty"><strong>This folder didn't open</strong><p>{(<ErrorNotice error={listing.error} />)}</p></div> : null}
            {listing.status === "loading" ? <PaneLoading what="the folder" shape="rows" compact /> : null}
            {listing.status === "ready" && !shown.length && renaming?.path !== null ? (
              <Empty icon={filter ? SearchX : Folder} title={filter ? `Nothing here is called “${filter}”` : "This folder is empty"}
                line={!filter && listing.hiddenCount ? `${listing.hiddenCount} hidden ${listing.hiddenCount === 1 ? "item" : "items"}.` : ""}
                action={filter ? <Button variant="outline" onClick={() => setFilter("")}>Show the whole folder</Button> : null} />
            ) : null}
            {shown.map(entry => {
              const glyph = entry.kind === "folder" ? Folder : KIND_ICONS[entry.openWith] || File;
              const editing = renaming?.path === entry.path;
              return (
                <div key={entry.path} data-path={entry.path} role="option" aria-selected={selected === entry.path} aria-label={editing ? undefined : rowWords(entry, when(entry.modified))}
                  className={`nx-files-row${selected === entry.path ? " is-on" : ""}${entry.hidden ? " is-hidden" : ""}${entry.protected ? " is-locked" : ""}${dropOver === entry.path ? " is-drop" : ""}`}
                  draggable={!editing && !entry.protected}
                  onDragStart={event => { event.dataTransfer.setData(DRAG_TYPE, entry.path); event.dataTransfer.effectAllowed = "copyMove"; }}
                  {...(entry.kind === "folder" && !entry.protected ? dropProps(entry.path) : {})}
                  onClick={event => {
                    if (editing || event.detail > 1) return;
                    pressed.current = entry.path;
                    if (entry.kind === "folder" && !entry.protected) { open(entry); return; }
                    setSelected(entry.path); setLook(true);
                  }}
                  onContextMenu={event => { if (editing) return; event.preventDefault(); setSelected(entry.path); setRowMenu(entry.path); }}
                  onDoubleClick={() => { if (entry.kind !== "folder" && pressed.current === entry.path) open(entry); }}
                  title={entry.protected ? "Protected: the live Neyvia folder" : entry.path}>
                  <span className={`nx-files-tile is-${entry.kind === "folder" ? "folder" : entry.openWith || "file"}`} aria-hidden="true">
                    {layout === "grid" && entry.openWith === "image" ? <Thumb path={entry.path} /> : null}
                    <Icon as={glyph} size={layout === "grid" ? 26 : 15} className={`nx-files-glyph is-${entry.kind === "folder" ? "folder" : entry.openWith}`} />
                  </span>
                  {editing ? (
                    <input className="nx-files-rename" autoFocus value={renaming.value} aria-label={`Rename ${entry.name}`}
                      onFocus={event => { const dot = entry.kind === "file" ? event.target.value.lastIndexOf(".") : -1; event.target.setSelectionRange(0, dot > 0 ? dot : event.target.value.length); }}
                      onChange={event => setRenaming({ ...renaming, value: event.target.value })} onBlur={() => void commitRename()}
                      onKeyDown={event => { if (event.key === "Enter") void commitRename({ asked: true }); if (event.key === "Escape") setRenaming(null); }} />
                  ) : <span className="nx-files-name">{entry.name}</span>}
                  <span className="nx-files-time">{when(entry.modified)}</span>
                  <span className="nx-files-size">{entry.kind === "file" ? formatSize(entry.size) : ""}</span>
                  <span className="nx-files-more-btn" onClick={event => event.stopPropagation()}>
                    <Menu size="sm" label={`More for ${entry.name}`} tabIndex={-1} open={rowMenu === entry.path} onOpen={value => { if (value) setSelected(entry.path); setRowMenu(value ? entry.path : ""); }}
                      items={fileItems(entry, { onLook: () => { setSelected(entry.path); setLook(true); }, onRename: () => setRenaming({ path: entry.path, value: entry.name }),
                        onMove: () => setMoving({ path: entry.path, value: parentOf(entry.path) }), onTrash: () => void trash(entry) })} />
                  </span>
                </div>
              );
            })}
            {listing.truncated ? <p className="nx-files-more">Showing the first 2,000 items.</p> : null}
          </div>
          {look && item ? (
            <QuickLook item={item} info={info} player={previewPlayer} onOpen={() => open(item)} onClose={() => setLook(false)}
              onRename={() => setRenaming({ path: item.path, value: item.name })}
              onMove={() => { setMoving({ path: item.path, value: parentOf(item.path) }); if (phoneWidth()) setLook(false); }} // so the folders to choose from can be seen
              onTrash={() => void trash(item)} devices={paired} />
          ) : null}
        </div>
      </section>
      {remoteDevice ? (
        <RemotePane key={remoteDevice.id} device={remoteDevice} path={remote.path} onPath={path => setRemote({ device: remoteDevice.id, path })}
          split={split} onToggleSplit={toggleSplit} onClose={() => setRemote(null)} localFolder={cwd} />
      ) : null}
      </div>
      <TransfersStrip transfers={deviceData?.transfers} onShow={path => {
        if (!split) setRemote(null);
        reveal.current = path;
        if (parentOf(path).toLowerCase() === String(cwd || "").toLowerCase()) void load(cwd); else go(parentOf(path));
      }} />
      </div>
    </AppFrame>
  );
}
