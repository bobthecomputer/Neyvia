import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { AppWindow, ArrowDownToLine, ArrowUpFromLine, Bot, Check, ChevronRight, Columns2, Copy, File, FileImage, FileText, Folder, FolderOpen, FolderSync, Inbox, Laptop, Link2, Monitor, NotebookPen, Pause, Play, Plus, RefreshCw, Search, Smartphone, Unlink } from "lucide-react";

import "./nxOtherPcs.css";
import { ago, Button, CloseButton, Icon, IconButton, Popover, Spinner, StatusDot } from "./nxPrimitives.jsx";
import { os, useOs } from "./nxOsStore.js";
import { PhoneInstall } from "./NxPhoneInstall.jsx";
import { invoke } from "@tauri-apps/api/core";
import { isDesktopApp } from "./nxApi.js";
import { Confirm } from "./details/nxDetails.jsx";
import { Menu, Row, Section } from "./NxPage.jsx";
import { Setting, SettingError, SettingLink, SettingMore } from "./NxSettingsKit.jsx";
import { devicesCall, deviceRawUrl, filesCall, formatSize, nameOf, parentOf } from "./nxDocsApi.js";
import { ServiceImg } from "./NxServiceImg.jsx";
import {
  LOCAL_DRAG, REMOTE_DRAG, deviceStatusText, dragSource, dropIntent, hasDrag, isActive, pcTarget, sendTarget, shareSummary, transferFraction, transferLine,
} from "./nxDevicesModel.js";

// Other PCs (cross-pc): reach the files of another PC running Neyvia on the
// tailnet. Paul's side lives in Files ("Other PCs" under Places, Take / Send,
// side by side) and Settings > Other PCs and phones (link, approve, what each PC shares). The bot side
// is neyvia.devices.*; both call the same backend (POST /api/ui/devices).

// ---- one shared, polled view of the devices and transfers --------------------------------------

const store = { data: null, status: "loading", error: "", listeners: new Set(), timer: null, inflight: null, users: 0 };
const emit = () => { for (const listener of store.listeners) listener(); };

export async function refreshDevices(op = "list") {
  if (op === "list" && store.inflight) return store.inflight;
  const run = devicesCall(op, {}).then(data => {
    store.data = data; store.status = "ready"; store.error = "";
    return data;
  }).catch(error => {
    store.status = store.data ? "ready" : "error"; store.error = error.message;
    throw error;
  }).finally(() => { if (op === "list") store.inflight = null; emit(); schedule(); });
  if (op === "list") store.inflight = run;
  return run;
}

function busy(data) {
  return Boolean(data?.transfers?.some(isActive) || data?.devices?.some(device => device.status === "waiting") || data?.requests?.length);
}

function schedule() {
  clearTimeout(store.timer);
  if (!store.users) return;
  store.timer = setTimeout(() => void refreshDevices().catch(() => {}), busy(store.data) ? 1000 : 12000);
}

function subscribe(listener) {
  store.listeners.add(listener);
  store.users += 1;
  if (store.users === 1) void refreshDevices().catch(() => {});
  return () => {
    store.listeners.delete(listener);
    store.users -= 1;
    if (!store.users) clearTimeout(store.timer);
  };
}

const snapshot = () => store.data;

/** The devices list (polled faster while something moves) plus a refresh. */
export function useDevices() {
  const data = useSyncExternalStore(subscribe, snapshot);
  const signal = useOs(state => state.appSignals?.devices?.seq);
  useEffect(() => { if (signal) void refreshDevices().catch(() => {}); }, [signal]);
  return { data, status: store.status, error: store.error, refresh: refreshDevices };
}

export const pairedDevices = data => (data?.devices || []).filter(device => device.status === "paired" && device.role !== "phone-entry");

// ---- take and send --------------------------------------------------------------------------------

export async function takeFrom(device, from, to = undefined) {
  try {
    const result = await devicesCall("files.fetch", { device: device.id, from, ...(to ? { to } : {}) });
    os.notify({ level: "info", message: `Taking “${nameOf(from)}” from ${device.name}` });
    void refreshDevices().catch(() => {});
    return result;
  } catch (error) {
    os.notify({ level: "error", message: error.message });
    return null;
  }
}

export async function sendTo(device, from, to = null) {
  try {
    const result = await devicesCall("files.send", { device: device.id, from, ...(to ? { to } : {}) });
    os.notify({ level: "info", message: `Sending “${nameOf(from)}” to ${device.name}${to ? "" : "’s inbox"}` });
    void refreshDevices().catch(() => {});
    return result;
  } catch (error) {
    os.notify({ level: "error", message: error.message });
    return null;
  }
}

/** "Send to a PC" for a file or folder on this PC: one PC sends straight away, several open a picker. */
export function SendToPc({ path, devices, size = "sm" }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  if (!devices.length || !path) return null;
  const one = devices.length === 1 ? devices[0] : null;
  return (
    <>
      <Button ref={anchor} size={size} icon={ArrowUpFromLine} onClick={() => (one ? void sendTo(one, path) : setOpen(true))}
        title={one ? `Copy to ${one.name}’s inbox` : "Copy to another PC"}>
        {one ? `Send to ${one.name}` : "Send to a PC"}
      </Button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="top-end" label="Send to a PC">
        <div className="nx-menu">
          {devices.map(device => (
            <button key={device.id} type="button" className="nx-menu-item" disabled={!device.online}
              onClick={() => { setOpen(false); void sendTo(device, path); }}>
              <Icon as={Laptop} size={14} /><span>{device.name}{device.online ? "" : " (offline)"}</span>
            </button>
          ))}
        </div>
      </Popover>
    </>
  );
}

// ---- transfers strip ------------------------------------------------------------------------------

const RECENT_MS = 10 * 60 * 1000;

function TransferRow({ transfer, onShow }) {
  const [working, setWorking] = useState(false);
  const act = async op => {
    setWorking(true);
    try { await devicesCall(`transfer.${op}`, { id: transfer.id }); await refreshDevices(); }
    catch (error) { os.notify({ level: "error", message: error.message }); }
    finally { setWorking(false); }
  };
  const fraction = transferFraction(transfer);
  const take = transfer.direction === "take";
  const where = take ? `from ${transfer.deviceName}` : `to ${transfer.deviceName}`;
  return (
    <li className={`nx-pc-transfer is-${transfer.status}`}>
      <Icon as={take ? ArrowDownToLine : ArrowUpFromLine} size={15} className="nx-pc-transfer-dir" />
      <div className="nx-pc-transfer-text">
        <div className="nx-pc-transfer-name"><strong title={transfer.from}>{transfer.name || nameOf(transfer.from)}</strong><span>{where}</span></div>
        {isActive(transfer) ? (
          <div className="nx-pc-bar" role="progressbar" aria-label={`${transfer.name} progress`} aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={fraction == null ? undefined : Math.round(fraction * 100)}>
            <span className={fraction == null ? "is-unknown" : ""} style={fraction == null ? undefined : { transform: `scaleX(${fraction})` }} />
          </div>
        ) : null}
        <span className="nx-pc-transfer-line">{transferLine(transfer)}</span>
      </div>
      <div className="nx-pc-transfer-actions">
        {transfer.status === "running" || transfer.status === "queued" ? <IconButton size="sm" icon={Pause} label="Pause" disabled={working} onClick={() => void act("pause")} /> : null}
        {transfer.status === "paused" || transfer.status === "failed" ? <IconButton size="sm" icon={Play} label={transfer.status === "failed" ? "Try again from where it stopped" : "Resume"} disabled={working} onClick={() => void act("resume")} /> : null}
        {isActive(transfer) || transfer.status === "failed" ? <CloseButton size="sm" label="Cancel" disabled={working} onClick={() => void act("cancel")} /> : null}
        {transfer.status === "done" && take && onShow ? <Button size="sm" icon={FolderOpen} onClick={() => onShow(transfer.to)}>Show</Button> : null}
      </div>
    </li>
  );
}

/** Running transfers, plus the ones that finished in the last few minutes. */
export function TransfersStrip({ transfers, onShow }) {
  const [hidden, setHidden] = useState(() => new Set());
  const now = Date.now();
  const shown = (transfers || []).filter(transfer => !hidden.has(transfer.id) && (isActive(transfer)
    || now - Date.parse(transfer.finishedAt || transfer.updatedAt || 0) < RECENT_MS));
  if (!shown.length) return null;
  const running = shown.filter(isActive).length;
  return (
    <section className="nx-pc-transfers" aria-label="Copies between PCs">
      <header>
        <span>{running ? `Copying ${running} ${running === 1 ? "item" : "items"} between PCs` : "Copies between PCs"}</span>
        {!running ? <CloseButton size="sm" label="Clear finished" onClick={() => setHidden(new Set(shown.map(transfer => transfer.id)))} /> : null}
      </header>
      <ul>{shown.slice(0, 6).map(transfer => <TransferRow key={transfer.id} transfer={transfer} onShow={onShow} />)}</ul>
    </section>
  );
}

// ---- another PC's folders, inside Files ---------------------------------------------------------

const KIND_ICONS = { folder: Folder, image: FileImage, pdf: FileText, notes: NotebookPen, text: FileText };

function RemoteLook({ device, item, info, onTake, takeLabel, onClose }) {
  if (!item) return null;
  const kind = item.kind === "folder" ? "folder" : item.openWith;
  return (
    <aside className="nx-files-look nx-scroll" aria-label={`Quick look: ${item.name}`}>
      <div className="nx-files-lookhead">
        <strong title={item.name}>{item.name}</strong>
        <CloseButton size="sm" label="Close quick look" onClick={onClose} />
      </div>
      <div className="nx-files-lookbody">
        {kind === "image" ? <ServiceImg src={deviceRawUrl(device.id, item.path)} alt={item.name} /> : null}
        {(kind === "text" || kind === "notes") && info?.preview != null ? <pre>{info.preview}{info.previewTruncated ? "\n…" : ""}</pre> : null}
        {(kind === "text" || kind === "notes") && !info ? <Spinner size={14} /> : null}
        {!["image", "text", "notes"].includes(kind) ? <div className="nx-files-lookicon"><Icon as={KIND_ICONS[kind] || File} size={36} /></div> : null}
      </div>
      <dl className="nx-files-facts">
        {item.kind === "file" ? <><dt>Size</dt><dd>{formatSize(item.size)}</dd></> : <><dt>Items</dt><dd>{info?.items ?? "…"}</dd></>}
        <dt>Changed</dt><dd>{item.modified ? new Date(item.modified).toLocaleString("en-GB") : "—"}</dd>
        <dt>On</dt><dd>{device.name}</dd>
        <dt>Where</dt><dd className="nx-files-where" title={item.path}>{parentOf(item.path)}
          <button type="button" aria-label="Copy path" title="Copy path" onClick={() => void navigator.clipboard?.writeText(item.path)}><Icon as={Copy} size={12} /></button>
        </dd>
      </dl>
      <div className="nx-files-lookactions">
        <Button size="sm" variant="outline" icon={ArrowDownToLine} onClick={onTake}>{takeLabel}</Button>
      </div>
    </aside>
  );
}

/**
 * One pane showing a paired PC's shared folders. Rows drag out (Take) and
 * this PC's files drop in (Send). `localFolder` is where Take lands when the
 * two PCs are side by side; otherwise Take uses this PC's Downloads.
 */
export function RemotePane({ device, path, onPath, split, onToggleSplit, onClose, localFolder }) {
  const [listing, setListing] = useState({ status: "loading", entries: [], crumbs: [] });
  const [selected, setSelected] = useState(null);
  const [info, setInfo] = useState(null);
  const [look, setLook] = useState(false);
  const [filter, setFilter] = useState("");
  const [over, setOver] = useState(null); // folder path (or "" for this pane) under a drag
  const ticket = useRef(0);

  const load = useCallback(async () => {
    const mine = ++ticket.current;
    setListing(current => ({ ...current, status: "loading" }));
    try {
      const result = await devicesCall("files.list", { device: device.id, ...(path ? { path } : {}) });
      if (mine === ticket.current) setListing({ status: "ready", ...result });
    } catch (error) {
      if (mine === ticket.current) setListing({ status: "error", error: error.message, code: error.status, entries: [], crumbs: [] });
    }
  }, [device.id, path]);
  useEffect(() => { setSelected(null); setFilter(""); void load(); }, [load]);
  // A Send to this PC that just finished shows up without a manual refresh.
  const { data } = useDevices();
  const sent = (data?.transfers || []).filter(transfer => transfer.device === device.id && transfer.direction === "send" && transfer.status === "done").length;
  useEffect(() => { if (sent) void load(); }, [sent]); // eslint-disable-line react-hooks/exhaustive-deps

  const rows = useMemo(() => {
    if (!path) return (listing.places || []).map(place => ({ name: place.name, path: place.path, kind: "folder", place: place.kind, write: place.write }));
    const needle = filter.trim().toLowerCase();
    return needle ? listing.entries.filter(entry => entry.name.toLowerCase().includes(needle)) : listing.entries;
  }, [listing, path, filter]);
  const item = rows.find(row => row.path === selected) || null;

  useEffect(() => {
    if (!item || item.kind === "folder" && !look) { setInfo(null); return undefined; }
    let cancelled = false;
    setInfo(null);
    const timer = setTimeout(() => {
      devicesCall("files.stat", { device: device.id, path: item.path, preview: item.openWith === "text" || item.openWith === "notes" })
        .then(result => { if (!cancelled) setInfo(result); }).catch(() => {});
    }, 140);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [item, look, device.id]);

  const place = listing.place || null;
  const inbox = device.theyShare?.inbox;
  const landing = sendTarget(device, place, path);
  const landingText = landing ? `into ${nameOf(landing) || landing}` : `into ${device.name}’s inbox`;
  const take = entry => void takeFrom(device, entry.path, split ? localFolder : undefined);
  const takeLabel = split && localFolder ? `Take to ${nameOf(localFolder) || localFolder}` : "Take to this PC";

  const dropOn = (event, folder) => {
    event.preventDefault();
    setOver(null);
    const source = dragSource(event.dataTransfer);
    if (dropIntent(source, { device: device.id, path: folder || path || inbox }) !== "send") return;
    const target = folder ? sendTarget(device, folder === path ? place : { kind: "shared", write: place?.write }, folder) : landing;
    void sendTo(device, source.path, target).then(result => { if (result) setTimeout(() => void load(), 600); });
  };
  const dragOver = (event, key) => {
    if (!hasDrag(event.dataTransfer, LOCAL_DRAG)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    setOver(key);
  };

  const offline = !device.online;
  const crumbs = [{ name: device.name, path: null }, ...(path ? listing.crumbs || [] : [])];

  return (
    <section className={`nx-files-main nx-pc-pane${over === "" ? " is-dropping" : ""}`} aria-label={`${device.name}’s files`}
      onDragOver={event => dragOver(event, "")} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOver(null); }}
      onDrop={event => dropOn(event, null)}>
      <div className="nx-docs-bar">
        <span className="nx-pc-badge" title={deviceStatusText(device)}><StatusDot tone={device.online ? "green" : "idle"} /><Icon as={Laptop} size={14} /></span>
        <ol className="nx-files-crumbs" aria-label="Folder path">
          {crumbs.map((crumb, index) => (
            <li key={crumb.path || "root"}>
              {index ? <Icon as={ChevronRight} size={12} /> : null}
              <button type="button" onClick={() => onPath(crumb.path)} aria-current={(crumb.path || null) === (path || null) ? "page" : undefined} title={crumb.path || device.name}>{crumb.name}</button>
            </li>
          ))}
        </ol>
        <span className="nx-docs-spacer" />
        {path ? (
          <label className="nx-docs-search is-small">
            <Icon as={Search} size={13} />
            <input value={filter} onChange={event => setFilter(event.target.value)} placeholder="Filter" aria-label={`Filter this folder on ${device.name}`} />
          </label>
        ) : null}
        <IconButton icon={RefreshCw} label="Refresh" onClick={() => void load()} />
        <IconButton icon={Columns2} label={split ? "Show only this PC’s folders" : "Side by side with this PC"} active={split} onClick={onToggleSplit} />
        <CloseButton label={`Close ${device.name}`} onClick={onClose} />
      </div>

      <div className="nx-files-body">
        <div className="nx-files-list nx-scroll" role="listbox" aria-label={`${device.name}: ${path || "shared folders"}`} tabIndex={0}>
          {listing.status === "loading" && !rows.length ? <div className="nx-docs-empty"><Spinner size={14} /><p>Asking {device.name}…</p></div> : null}
          {listing.status === "error" ? (
            <div className="nx-docs-empty">
              <Icon as={Laptop} size={22} />
              <strong>{offline ? `${device.name} is offline right now` : `${device.name} didn't answer`}</strong>
              <p>{(offline ? "Turn it on and open Neyvia there; its folders show up here again." : (<ErrorNotice error={listing.error} />))}</p>
              <div className="nx-set-buttons">
                <Button size="sm" variant="outline" icon={RefreshCw} onClick={() => void load()}>Try again</Button>
                {listing.code === 401 || listing.code === 403 ? <Button size="sm" icon={Link2} onClick={() => os.showPane("accounts", "other-pcs")}>Pair again</Button> : null}
              </div>
            </div>
          ) : null}
          {listing.status === "ready" && !rows.length ? (
            <div className="nx-docs-empty"><Icon as={Folder} size={22} />
              <strong>{path ? (filter ? "Nothing matches" : "This folder is empty") : `${device.name} shares no folders yet`}</strong>
              {!path ? <p>On {device.name}, open Settings, Other PCs and phones, and choose what this PC can see.</p> : null}
            </div>
          ) : null}
          {rows.map(entry => {
            const glyph = entry.place === "inbox" ? Inbox : entry.kind === "folder" ? Folder : KIND_ICONS[entry.openWith] || File;
            return (
              <div key={entry.path} role="option" aria-selected={selected === entry.path} data-path={entry.path}
                className={`nx-files-row${selected === entry.path ? " is-on" : ""}${entry.hidden ? " is-hidden" : ""}${over === entry.path ? " is-drop" : ""}`}
                draggable
                onDragStart={event => {
                  event.dataTransfer.setData(REMOTE_DRAG, JSON.stringify({ device: device.id, path: entry.path, name: entry.name }));
                  event.dataTransfer.effectAllowed = "copy";
                }}
                {...(entry.kind === "folder" ? {
                  onDragOver: event => { event.stopPropagation(); dragOver(event, entry.path); },
                  onDrop: event => { event.stopPropagation(); dropOn(event, entry.path); },
                } : {})}
                onClick={() => setSelected(entry.path)}
                onDoubleClick={() => (entry.kind === "folder" ? onPath(entry.path) : (setSelected(entry.path), setLook(true)))}
                onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); if (entry.kind === "folder") onPath(entry.path); else setLook(true); } }}
                tabIndex={-1} title={entry.path}>
                <Icon as={glyph} size={15} className={`nx-files-glyph is-${entry.kind === "folder" ? "folder" : entry.openWith}`} />
                <span className="nx-files-name">{entry.name}{entry.place === "inbox" ? <span className="nx-pc-tag" title={"Files sent from your other PCs land here"}>Inbox</span> : entry.write ? <span className="nx-pc-tag" title={"That PC lets you save files into this folder, not only take them"}>Can save</span> : null}</span>
                <span className="nx-files-time">{entry.modified ? ago(entry.modified) : ""}</span>
                <span className="nx-files-size">{entry.kind === "file" ? formatSize(entry.size) : ""}</span>
              </div>
            );
          })}
          {listing.truncated ? <p className="nx-files-more">Showing the first 2,000 items.</p> : null}
          {over === "" ? <div className="nx-pc-dropnote" aria-hidden="true"><Icon as={ArrowUpFromLine} size={16} />Drop to send {landingText}</div> : null}
        </div>
        {look && item ? (
          <RemoteLook device={device} item={item} info={info} onTake={() => take(item)} takeLabel={takeLabel} onClose={() => setLook(false)} />
        ) : null}
      </div>

      {item && !look ? (
        <div className="nx-files-selbar">
          <span title={item.path}>{item.name}</span>
          <span className="nx-docs-spacer" />
          {item.kind === "file" ? <Button size="sm" icon={FileText} onClick={() => setLook(true)}>Quick look</Button> : null}
          <Button size="sm" variant="outline" icon={ArrowDownToLine} onClick={() => take(item)}>{takeLabel}</Button>
        </div>
      ) : (
        <p className="nx-pc-hint">
          {split ? "Drag between the two sides to copy. Nothing is moved or deleted on either PC." : `Drag files here from this PC to send them ${landingText}.`}
          {inbox && !landing ? <> Its inbox is <code title={inbox}>{nameOf(inbox) || inbox}</code>.</> : null}
        </p>
      )}
    </section>
  );
}

/** The "Other PCs" part of the Files places tree. */
export function OtherPcsTree({ data, current, onOpen }) {
  const [over, setOver] = useState(null);
  const devices = (data?.devices || []).filter(device => device.role !== "phone-entry" && (device.status === "paired" || device.status === "waiting"));
  return (
    <div className="nx-pc-tree">
      <div className="nx-pc-treehead">Other PCs</div>
      <ul>
        {devices.map(device => {
          const paired = device.status === "paired";
          return (
            <li key={device.id}>
              <button type="button" className={`nx-files-node nx-pc-node${current === device.id ? " is-on" : ""}${over === device.id ? " is-drop" : ""}${paired ? "" : " is-waiting"}`}
                disabled={!paired} title={deviceStatusText(device)} onClick={() => onOpen(device)}
                onDragOver={event => { if (paired && hasDrag(event.dataTransfer, LOCAL_DRAG)) { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; setOver(device.id); } }}
                onDragLeave={() => setOver(null)}
                onDrop={event => { event.preventDefault(); setOver(null); const source = dragSource(event.dataTransfer); if (dropIntent(source, { device: device.id }) === "send") void sendTo(device, source.path); }}>
                <span className="nx-files-nodename"><Icon as={Laptop} size={14} /><span>{device.name}</span></span>
                <StatusDot tone={!paired ? "idle" : device.online ? "green" : "idle"} />
              </button>
            </li>
          );
        })}
      </ul>
      <button type="button" className="nx-pc-add" onClick={() => os.showPane("accounts", "other-pcs")}>
        <Icon as={Link2} size={13} /><span>{devices.length ? "Add or manage PCs" : "Reach another PC"}</span>
      </button>
    </div>
  );
}

// ---- Settings › Other PCs and phones: what is linked, and how to add one ----------------------------

const WORKING = new Set(["working", "waiting", "asking"]);
const AGENT_STATE = { working: "working", waiting: "waiting for you", asking: "waiting for you" };

function useAction() {
  const [busyFlag, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (work, done) => {
    setBusy(true); setError("");
    try { const result = await work(); done?.(result); await refreshDevices().catch(() => {}); return true; }
    catch (failure) { setError(failure?.message || "That didn't work."); return false; }
    finally { setBusy(false); }
  };
  return { busy: busyFlag, error, run };
}

/** Pick which of this PC's folders another PC can see, which it can save into, and where what it sends lands. */
function ShareForm({ initial, submitLabel, onSubmit, onCancel, busy: working }) {
  const [places, setPlaces] = useState(null);
  const [folders, setFolders] = useState(() => initial?.folders || null);
  const [inbox, setInbox] = useState(initial?.inbox || "");
  const [anywhere, setAnywhere] = useState(Boolean(initial?.writeAnywhere));
  useEffect(() => {
    let cancelled = false;
    filesCall("list", {}).then(result => {
      if (cancelled) return;
      setPlaces(result.places || []);
      setFolders(current => current || (result.places || []).filter(place => place.kind === "home").map(place => ({ path: place.path, name: place.name, write: false })));
    }).catch(() => !cancelled && setPlaces([]));
    return () => { cancelled = true; };
  }, []);
  const chosen = new Map((folders || []).map(folder => [folder.path.toLowerCase(), folder]));
  const options = [...(places || []), ...(folders || []).filter(folder => !(places || []).some(place => place.path.toLowerCase() === folder.path.toLowerCase()))];
  const toggle = (place, on) => setFolders(current => (on ? [...(current || []), { path: place.path, name: place.name, write: false }] : (current || []).filter(folder => folder.path.toLowerCase() !== place.path.toLowerCase())));
  const setWrite = (place, write) => setFolders(current => (current || []).map(folder => (folder.path.toLowerCase() === place.path.toLowerCase() ? { ...folder, write } : folder)));
  return (
    <form className="nx-pc-share" onSubmit={event => { event.preventDefault(); onSubmit({ folders: (folders || []).map(({ path, write }) => ({ path, write: Boolean(write) })), inbox: inbox.trim() || undefined, writeAnywhere: anywhere }); }}>
      <fieldset>
        <legend>Folders it can see</legend>
        {places == null ? <Spinner size={13} /> : options.map(place => {
          const on = chosen.get(place.path.toLowerCase());
          return (
            <div key={place.path} className="nx-pc-share-row">
              <label><input type="checkbox" checked={Boolean(on)} onChange={event => toggle(place, event.target.checked)} /><span title={place.path}>{place.name || nameOf(place.path)}</span></label>
              {on ? <label><input type="checkbox" checked={Boolean(on.write)} onChange={event => setWrite(place, event.target.checked)} /><span>and save into</span></label> : null}
            </div>
          );
        })}
      </fieldset>
      <label className="nx-pc-share-row"><input type="checkbox" checked={anywhere} onChange={event => setAnywhere(event.target.checked)} /><span>Let it save into every folder it can see</span></label>
      <label className="nx-set-field"><span>Files it sends land in</span>
        <input className="nx-input" value={inbox} onChange={event => setInbox(event.target.value)} placeholder="Downloads\Neyvia inbox" spellCheck={false} /></label>
      <div className="nx-set-buttons">
        <Button type="submit" variant="outline" disabled={working}>{submitLabel}</Button>
        {onCancel ? <Button onClick={onCancel}>Cancel</Button> : null}
      </div>
    </form>
  );
}

/** Another PC asks for this PC's files: the code proves it is the one in front of you. */
function RequestRow({ request }) {
  const action = useAction();
  const [choosing, setChoosing] = useState(false);
  return (
    <Setting data-tone="needs" title={`${request.fromName} wants this PC's files`}
      line={<>Allow it only if {request.fromName} shows the code <code>{request.code}</code>{request.expiresAt ? `. It ends at ${new Date(request.expiresAt).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : ""}.</>}
      below={choosing || action.error ? <>
        {choosing ? <ShareForm submitLabel={`Let ${request.fromName} in`} busy={action.busy} onCancel={() => setChoosing(false)}
          onSubmit={share => void action.run(() => devicesCall("approve", { request: request.id, ...share }), () => os.notify({ level: "success", message: `${request.fromName} is linked.` }))} /> : null}
        <SettingError error={action.error} />
      </> : null}>
      {choosing ? null : <><Button disabled={action.busy} onClick={() => void action.run(() => devicesCall("deny", { request: request.id }))}>Refuse</Button>
        <Button variant="primary" disabled={action.busy} onClick={() => setChoosing(true)}>Choose folders…</Button></>}
    </Setting>
  );
}

// The 4-digit code a link request showed, kept so the row can repeat it while waiting.
const pairCodes = new Map();
const remember = result => { if (result?.device?.id && result.code) pairCodes.set(result.device.id, result.code); return result; };

function pcLine({ device, member }, live) {
  const code = device && (device.code || pairCodes.get(device.id));
  if (device?.status === "waiting") return code ? `Waiting for a yes over there. Code ${code}.` : deviceStatusText(device);
  if (device?.status === "available") return "Neyvia is open there. Not linked yet.";
  if (device?.status === "not-neyvia") return "On, but Neyvia isn't open there.";
  if (device?.status === "no-answer") return "On, but it didn't answer. Trying again soon.";
  if (!(member?.online || device?.online)) return member || device?.status === "paired" ? "Off. It comes back when Neyvia opens there." : "Off. It joins by itself when Neyvia opens there.";
  if (member && !member.reached) return "On, but it didn't answer.";
  return live ? `On, ${live} agent${live === 1 ? "" : "s"} working` : "On";
}

/** One PC, once: whether it is on, what runs there, what each side shares, and everything you can do with it. */
function PcRow({ device, member }) {
  const action = useAction();
  const [mode, setMode] = useState("");
  const name = member?.name || device?.name;
  const id = device?.id || member?.id;
  const agents = (member?.agents || []).filter(agent => WORKING.has(agent.state)).slice(0, 6);
  const linked = Boolean(member) || device?.status === "paired";
  const online = Boolean(member?.online || device?.online);
  const mark = <Icon as={(member?.os || device?.os || "").toLowerCase().includes("mac") ? Laptop : Monitor} size={16} />;
  const pair = device && (device.status === "available" || device.status === "no-answer");
  const problem = member?.error || device?.error;
  return (
    <Row className="nx-set-item nx-net-member" mark={mark} title={name} line={pcLine({ device, member }, agents.length)} data-tone={agents.some(agent => agent.state !== "working") ? "needs" : undefined}
      actions={<>
        {linked && online ? <Button variant="outline" onClick={() => os.openApp("files", "documents", pcTarget(id))}>Open its files</Button> : null}
        {pair ? <Button variant="outline" disabled={action.busy} onClick={() => void action.run(() => devicesCall("pair", { device: device.id }).then(remember), result => os.notify({ level: "info", message: `Asked ${name}. Say yes there if it shows ${result.code}.` }))}>Link this PC</Button> : null}
        {device?.status === "waiting" ? <Button disabled={action.busy} onClick={() => void action.run(() => devicesCall("pair.cancel", { device: device.id }))}>Stop waiting</Button> : null}
        <Menu label={`More for ${name}`} items={[
          linked && online ? { id: "apps", icon: AppWindow, label: "Use an app that runs there", onSelect: () => os.showPane("preview", "remote") } : null,
          device?.status === "paired" ? { id: "share", icon: FolderOpen, label: "Choose what it can see…", onSelect: () => setMode("share") } : null,
          agents.length ? { id: "agents", icon: Bot, label: "What is running there", onSelect: () => setMode(mode === "agents" ? "" : "agents") } : null,
          device?.status === "paired" ? { id: "unlink", icon: Unlink, label: `Unlink ${name}…`, danger: true, onSelect: () => setMode("unlink") } : null,
        ]} />
      </>}>
      {mode || problem || action.error ? <div className="nx-set-below">
        {mode === "share" ? <>
          <p>It shares with you: {shareSummary(device.theyShare)}. Paired {ago(device.pairedAt)}.</p>
          <ShareForm initial={device.iShare} submitLabel="Save what it can see" busy={action.busy} onCancel={() => setMode("")}
            onSubmit={share => void action.run(() => devicesCall("shares.set", { device: device.id, ...share }), () => { setMode(""); os.notify({ level: "success", message: `Saved what ${name} can see.` }); })} />
        </> : null}
        {mode === "agents" ? <ul className="nx-set-lines">{agents.map(agent => <li key={agent.id}><span title={agent.project || agent.title}>{agent.title}<small>{[AGENT_STATE[agent.state] || agent.state, agent.activity, agent.lastActivityAt ? ago(agent.lastActivityAt) : ""].filter(Boolean).join(", ")}</small></span></li>)}</ul> : null}
        {mode === "unlink" ? <Confirm question={`Unlink ${name}?`} yes="Unlink it" busy={action.busy} onKeep={() => setMode("")}
          onYes={() => void action.run(() => devicesCall("revoke", { device: device.id }), () => { setMode(""); os.notify({ level: "info", message: `${name} is unlinked.` }); })}>
          {`Neither PC reaches the other's files until you link them again${device.network ? ", and it won't join by itself" : ""}. Files already copied stay.`}</Confirm> : null}
        {problem ? <p><ErrorNotice error={problem} /></p> : null}
        <SettingError error={action.error} />
      </div> : null}
    </Row>
  );
}

function AddPc({ missing, detail, onDone }) {
  const [url, setUrl] = useState("");
  const action = useAction();
  return (
    <SettingMore mark={<Icon as={Plus} size={18} />} title="Add a PC" line={missing ? "Tailscale first: a free app that links your own devices privately." : "Open Neyvia on it, with the same Tailscale account."} open={missing}>
      <ol className="nx-pc-steps">
        <li>Install <a href="https://tailscale.com/download" target="_blank" rel="noreferrer">Tailscale</a> on both PCs and sign in with the same account.</li>
        <li>Open Neyvia on the other PC.</li>
        <li>It appears in this list. Nothing is open to the public internet.</li>
      </ol>
      {detail ? <p>{detail}</p> : null}
      <div className="nx-set-buttons"><Button variant="outline" loading={action.busy && !url} disabled={action.busy} onClick={() => void action.run(async () => { await devicesCall("network.join", {}); await refreshDevices("discover"); }, onDone)}>Look for it now</Button></div>
      <form className="nx-set-add" onSubmit={event => {
        event.preventDefault();
        void action.run(() => devicesCall("pair", { url: url.trim() }).then(remember), result => { setUrl(""); os.notify({ level: "info", message: `Asked ${result.device?.name || "that PC"}. Say yes there if it shows ${result.code}.` }); });
      }}>
        <input className="nx-input" value={url} onChange={event => setUrl(event.target.value)} placeholder="Or type its address: https://other-pc.your-tailnet.ts.net:8443" aria-label="The other PC's Neyvia address" spellCheck={false} />
        <Button type="submit" variant="outline" disabled={action.busy || !url.trim()}>Link by address</Button>
      </form>
      <SettingError error={action.error} />
    </SettingMore>
  );
}

const copyText = text => navigator.clipboard?.writeText(text);

function NasWorkspace({ link }) {
  const action = useAction();
  if (!/^https:\/\/[a-z0-9.-]+\.ts\.net(?::8443)?\/phone\?nas=work$/.test(link || "")) return null;
  const open = async () => {
    try { await invoke("open_nas_workspace_command", { url: link }); }
    catch (error) { throw new Error(error?.message || String(error)); }
  };
  return <>
    <Setting mark={<Icon as={Bot} size={16} />} title="NAS providers"
      line="Use Codex or Claude Code in your private NAS workspace. The sign-ins stay on the NAS.">
      {isDesktopApp()
        ? <Button variant="outline" disabled={action.busy} onClick={() => void action.run(open)}>Open NAS</Button>
        : <a className="nx-btn nx-btn-outline nx-btn-md" href={link} target="_blank" rel="noreferrer">Open NAS</a>}
    </Setting>
    <SettingError error={action.error} />
  </>;
}

function PhoneRow({ address, shared, missing, unreachable }) {
  const [copied, setCopied] = useState(false);
  return (
    <div id="nx-set-sec-phone">
      <Setting className="nx-net-phone" mark={<Icon as={Smartphone} size={16} />} title="Your phone"
        line={address ? <>Open <code>{address}</code> there, with Tailscale on.{shared ? " It reaches all your PCs." : ""}</> : missing ? "Install Tailscale on this PC and on your phone, signed in to the same account." : unreachable ? "Press “Let them reach it” above and the address appears here." : "Neyvia is still asking Tailscale for it."}>
        {address ? <Button variant="outline" icon={copied ? Check : Copy} onClick={() => { void copyText(address); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? "Copied" : "Copy"}</Button> : null}
      </Setting>
      <PhoneInstall entryUrl={shared} />
    </div>
  );
}

const ORDER = { paired: 0, waiting: 1, available: 2, "no-answer": 3, "not-neyvia": 4, offline: 5 };

/** Every PC once: the ones Tailscale joined by itself (`network`) and the ones linked by hand (`list`) are the same list. */
function mergePcs(devices, members) {
  const key = value => String(value || "").toLowerCase();
  const rows = members.map(member => ({ member, device: devices.find(device => device.id === member.id || key(device.name) === key(member.name)) }));
  const taken = new Set(rows.map(row => row.device?.id).filter(Boolean));
  for (const device of devices) if (!taken.has(device.id)) rows.push({ device, member: null });
  return rows.sort((a, b) => Number(Boolean(b.member)) - Number(Boolean(a.member)) || (ORDER[a.device?.status] ?? 9) - (ORDER[b.device?.status] ?? 9) || key(a.member?.name || a.device?.name).localeCompare(key(b.member?.name || b.device?.name)));
}

export function OtherPcsGroup() {
  const { data, status, error } = useDevices();
  const [view, setView] = useState(null);
  const action = useAction();
  const load = useCallback(() => devicesCall("network", {}).then(setView).catch(() => {}), []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15000);
    return () => clearInterval(timer);
  }, [load]);
  const missing = data?.tailnet === "missing";
  const rows = mergePcs((data?.devices || []).filter(device => device.status !== "asked-you" && device.role !== "phone-entry"), view?.members || []);
  const address = data?.phoneEntry || (data?.reachable && data?.address ? data.address : "");
  const here = view?.here;
  return (
    <>
      <Section id="nx-set-sec-other-pcs">
        <div id="your-network">
          {(data?.requests || []).map(request => <RequestRow key={request.id} request={request} />)}
          <Row className="nx-set-item nx-net-member" mark={<Icon as={Monitor} size={16} />} title={here?.name || "This PC"} where={here?.name ? "this PC" : ""}
            line={!data ? (status === "error" ? "" : "Looking for your other PCs…") : missing ? "Not linked to anything yet." : data.reachable === false ? "Your other PCs and phone can't reach it yet." : data.reachable ? "Your other PCs and phone can reach it." : "Whether your other PCs and phone can reach it is not checked yet."}
            actions={!missing && data?.reachable === false ? <Button variant="primary" disabled={action.busy} title="Turns on Tailscale Serve on port 8443, private to your Tailscale account"
              onClick={() => void action.run(() => devicesCall("network.reachable", {}), () => os.notify({ level: "success", message: "Your other PCs can reach this one now." }))}>Let them reach it</Button> : null} />
          {rows.map(row => <PcRow key={row.device?.id || row.member.id} {...row} />)}
          <SettingError error={action.error || (status === "error" && !data ? error : "")} />
        </div>
        <AddPc missing={missing} detail={data?.tailnet && !["ok", "missing"].includes(data.tailnet) ? data.detail : ""} onDone={() => void load()} />
        {data?.removed?.length ? <Setting title={`Kept out: ${data.removed.map(row => row.name || "a PC").join(", ")}`} line="You unlinked them. Link one by its address to bring it back." /> : null}
        {data?.nasWorkspace ? <NasWorkspace link={data.nasWorkspace} /> : null}
        <PhoneRow address={address} shared={data?.phoneEntry} missing={missing} unreachable={data?.reachable === false} />
      </Section>
      <Section>
        <SettingLink mark={<Icon as={AppWindow} size={18} />} title="Use an app that runs on another PC" onOpen={() => os.showPane("preview", "remote")} />
        <SettingLink mark={<Icon as={FolderSync} size={18} />} title="Keep folders the same on two PCs" onOpen={() => os.openApp("personal-mesh", "workshop", null)} />
      </Section>
    </>
  );
}
