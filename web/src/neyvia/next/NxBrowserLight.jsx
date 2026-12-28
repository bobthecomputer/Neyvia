import { useEffect, useRef, useState } from "react";
import { Archive, ChevronDown, ChevronRight, Coffee, Folder, FolderMinus, FolderPlus, Gauge, Link2, Moon, Pin, PinOff, RotateCcw, Volume2, VolumeX, X } from "lucide-react";

import { Button, CloseButton, Icon, Popover, Segmented, Spinner, useRovingKeys } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { act } from "./nxBrowserApi.js";
import { cleanLink, displayUrl, hostOf } from "./nxBrowserModel.js";
import { Monogram, useCover } from "./NxBrowserParts.jsx";
import { formatSize } from "./nxDocsApi.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";

// Paul's own browser, light (browser_lightness.py): sleeping tabs and their last picture, a tab's own menu (mute,
// sleep, folders, copy clean link, keep awake), folders, archived pages and what the engine costs right now.

const frames = new Map();

/** A sleeping tab's last picture, shown in its place while it wakes (Search keeps a snapshot the same way). */
export function useSleepFrame(tab) {
  const wanted = Boolean(tab && !tab.live && tab.asleep?.frame);
  const [frame, setFrame] = useState(() => (tab ? frames.get(tab.id) || "" : ""));
  useEffect(() => {
    if (!wanted) return undefined;
    if (frames.has(tab.id)) { setFrame(frames.get(tab.id)); return undefined; }
    let live = true;
    act("tab.frame", { tabId: tab.id }).then(result => {
      if (!result?.frame) return;
      frames.set(tab.id, result.frame);
      if (frames.size > 12) frames.delete(frames.keys().next().value);
      if (live) setFrame(result.frame);
    }).catch(() => {});
    return () => { live = false; };
  }, [wanted, tab?.id, tab?.asleep?.at]);
  return wanted ? frame : "";
}

const copy = async (text, said) => {
  try { await navigator.clipboard.writeText(text); os.notify({ level: "success", message: said }); }
  catch { os.notify({ level: "warning", message: "The clipboard refused the link." }); }
};

/** The menu a tab row opens (right click, or its ⋯): everything one tab can do, in Paul's words. */
export function TabMenu({ anchor, tab, groups = [], keepAwake = [], onClose, onCloseTab }) {
  useCover(Boolean(tab));
  const list = useRef(null), onKeyDown = useRovingKeys(list);
  if (!tab) return null;
  const host = hostOf(tab.url);
  const awake = keepAwake.includes(host);
  const mine = groups.filter(group => group.spaceId === (tab.spaceId || "default"));
  const run = work => async () => {
    onClose();
    try { await work(); } catch (failure) { os.notify({ level: "warning", message: failure.message || "The browser refused that." }); }
  };
  const visible = tab.engine !== "obscura";
  const items = [
    visible && { icon: tab.pinned ? PinOff : Pin, label: tab.pinned ? "Unpin" : "Pin", run: () => act("tab.update", { tabId: tab.id, pinned: !tab.pinned }) },
    visible && tab.live && { icon: tab.muted ? Volume2 : VolumeX, label: tab.muted ? "Unmute" : "Mute", run: () => act("tab.mute", { tabId: tab.id, muted: !tab.muted }) },
    visible && tab.live && !tab.private && { icon: Moon, label: "Sleep now", run: async () => { await act("tab.sleep", { tabId: tab.id }); } },
    visible && !tab.private && host && { icon: Coffee, label: awake ? `Let ${host} sleep` : `Keep ${host} awake`, run: () => act("settings.update", { keepAwake: { host, enabled: !awake } }) },
    { icon: Link2, label: "Copy clean link", run: () => copy(cleanLink(tab.url), "Link copied without its tracking parts.") },
    visible && !tab.private && { icon: FolderPlus, label: "New folder with this tab", run: () => act("group.create", { name: host || "Folder", spaceId: tab.spaceId || "default", tabIds: [tab.id] }) },
    ...(visible && !tab.private ? mine.filter(group => group.id !== tab.groupId).map(group => ({ icon: Folder, label: `Move to ${group.name}`, run: () => act("tab.update", { tabId: tab.id, groupId: group.id }) })) : []),
    visible && tab.groupId && { icon: FolderMinus, label: "Take out of the folder", run: () => act("tab.update", { tabId: tab.id, groupId: null }) },
    { icon: X, label: "Close", run: () => onCloseTab(tab) },
  ].filter(Boolean);
  return (
    <Popover anchor={anchor} open onClose={onClose} placement="bottom-start" width={250} role={null}>
      <div className="nx-menu" role="menu" aria-label={`${tab.title || displayUrl(tab.url)} menu`} ref={list} onKeyDown={onKeyDown}>
        {items.map(item => (
          <button key={item.label} type="button" role="menuitem" className="nx-menu-item" onClick={run(item.run)}>
            <Icon as={item.icon} size={15} /><span>{item.label}</span>
          </button>
        ))}
        {tab.sleepRefused ? <p className="nx-br-menu-note">Didn't sleep last time: {tab.sleepRefused === "unsaved_input" ? "it holds text you typed and haven't sent." : tab.sleepRefused}</p> : null}
      </div>
    </Popover>
  );
}

/** A folder's header row in the tab column (Search's tab groups; Vivaldi's stacks): fold, rename, ungroup. */
export function FolderRow({ group, count, children }) {
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(group.name);
  useEffect(() => setName(group.name), [group.name]);
  const save = () => { setRenaming(false); if (name.trim() && name.trim() !== group.name) void act("group.update", { groupId: group.id, name: name.trim() }).catch(() => {}); };
  return (
    <li className={`nx-br-folder${group.collapsed ? " is-folded" : ""}`}>
      <div className="nx-br-folder-head">
        <button type="button" className="nx-br-folder-main" aria-expanded={!group.collapsed} onClick={() => void act("group.update", { groupId: group.id, collapsed: !group.collapsed }).catch(() => {})}
          onDoubleClick={() => setRenaming(true)} title="Click to fold, double-click to rename">
          <Icon as={group.collapsed ? ChevronRight : ChevronDown} size={13} />
          <Icon as={Folder} size={14} />
          {renaming ? null : <span className="nx-br-tab-title">{group.name}</span>}
          {renaming ? null : <span className="nx-br-tab-state">{count}</span>}
        </button>
        {renaming ? <input className="nx-input nx-br-folder-name" autoFocus value={name} maxLength={80} aria-label="Folder name" onChange={event => setName(event.target.value)}
          onBlur={save} onKeyDown={event => { if (event.key === "Enter") save(); if (event.key === "Escape") { setName(group.name); setRenaming(false); } }} /> : null}
        <CloseButton size="sm" label={`Ungroup ${group.name}`} className="nx-br-tab-x" onClick={() => void act("group.delete", { groupId: group.id }).catch(() => {})} />
      </div>
      {group.collapsed ? null : <ul className="nx-br-tabs nx-br-folder-tabs">{children}</ul>}
    </li>
  );
}

/** Archived pages (Arc): tabs left asleep and untouched leave the list; each is one click from coming back. */
export function ArchivedList({ archived = [], spaceId, onRestore }) {
  const [open, setOpen] = useState(false);
  const mine = archived.filter(row => (row.spaceId || "default") === spaceId).reverse();
  if (!mine.length) return null;
  return (
    <div className="nx-br-archived">
      <button type="button" className="nx-br-archived-head" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        <Icon as={open ? ChevronDown : ChevronRight} size={13} /><Icon as={Archive} size={14} /><span>Archived</span><span className="nx-br-tab-state">{mine.length}</span>
      </button>
      {open ? (
        <ul className="nx-br-tabs">
          {mine.slice(0, 30).map(row => (
            <li key={row.id} className="nx-br-tab is-archived">
              <button type="button" className="nx-br-tab-main" title={`${row.title || displayUrl(row.url)}\nBring it back`} onClick={() => onRestore(row)}>
                <Monogram url={row.url} favicon={row.favicon} /><span className="nx-br-tab-title">{row.title || displayUrl(row.url)}</span>
              </button>
              <CloseButton size="sm" label={`Forget ${row.title || "page"}`} className="nx-br-tab-x" onClick={() => void act("archive.remove", { archivedId: row.id }).catch(() => {})} />
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

const MB = bytes => (bytes ? formatSize(bytes) : "0 B");
const SLEEP_OPTIONS = [{ value: 10, label: "10 min" }, { value: 30, label: "30 min" }, { value: 120, label: "2 h" }, { value: 0, label: "Never" }];
const ARCHIVE_OPTIONS = [{ value: 12, label: "12 h" }, { value: 24, label: "1 day" }, { value: 168, label: "1 week" }, { value: 0, label: "Never" }];

/** What Neyvia's own browser engine costs right now, measured by the app, and the settings that keep it light. */
export function EnginePopover({ anchor, open, onClose, state, desktop }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useCover(open);
  const measure = async () => {
    setBusy(true); setError("");
    try { await act("footprint", {}, { wait: true }); }
    catch (failure) { setError(failure.message || "The engine couldn't be measured."); }
    finally { setBusy(false); }
  };
  useEffect(() => { if (open && desktop && state?.runtime?.connected) void measure(); }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const footprint = state?.footprint;
  const settings = state?.settings || { sleepAfterMinutes: 30, archiveAfterHours: 24 };
  const own = (state?.profiles || []).filter(profile => profile.engine === "own");
  const tabs = (state?.tabs || []).filter(tab => tab.engine !== "obscura" && !tab.mirrorOf);
  const counts = { awake: tabs.filter(tab => tab.live && !tab.frozen).length, frozen: tabs.filter(tab => tab.live && tab.frozen).length, asleep: tabs.filter(tab => !tab.live).length };
  const set = async args => { try { await act("settings.update", args); } catch (failure) { setError(failure.message); } };
  return (
    <Popover anchor={anchor} open={open} onClose={onClose} placement="top-start" width={340} label="Engine use">
      <div className="nx-br-pop nx-br-engine">
        <header><Icon as={Gauge} size={16} /><strong>Engine use</strong>{busy ? <Spinner size={12} /> : null}</header>
        {footprint ? (
          <>
            <p className="nx-br-engine-big"><output aria-label="Private memory">{MB(footprint.privateBytes)}</output><span>{footprint.engines} {footprint.engines === 1 ? "engine" : "engines"} · {footprint.processes} processes</span></p>
            <ul className="nx-br-engine-kinds">
              {Object.entries(footprint.byKind || {}).map(([kind, row]) => <li key={kind}><span>{kind}</span><span>{row.processes}</span><span>{MB(row.privateBytes)}</span></li>)}
            </ul>
            <p className="nx-br-menu-note">Measured {new Date(footprint.at * 1000).toLocaleTimeString()} from WebView2's own process list (private memory), the Neyvia window included.</p>
          </>
        ) : <p>{desktop ? (state?.runtime?.connected ? "Measuring…" : "Open a page to start the engine, then measure.") : "The engine runs in the desktop app; open Neyvia there to measure it."}</p>}
        <p className="nx-br-engine-tabs"><span>{counts.awake} awake</span><span>{counts.frozen} frozen</span><span>{counts.asleep} asleep</span></p>
        <div className="nx-br-row">
          <Button size="sm" variant="outline" icon={Moon} onClick={async () => { const result = await act("tabs.sleep", {}).catch(failure => { setError(failure.message); return null; }); if (result) os.notify({ level: "info", message: result.sleeping.length ? `${result.sleeping.length} tab${result.sleeping.length === 1 ? "" : "s"} going to sleep.` : result.awake.length ? `Nothing to put to sleep: ${result.awake[0].title || "a tab"} is ${result.awake[0].reason}.` : "Nothing to put to sleep." }); }}>Sleep tabs out of sight</Button>
          {desktop ? <Button size="sm" variant="ghost" icon={RotateCcw} disabled={busy} onClick={() => void measure()}>Measure again</Button> : null}
        </div>
        <div className="nx-br-field"><span>Sleep a tab out of sight after</span>
          <Segmented size="sm" label="Sleep after" value={settings.sleepAfterMinutes} options={SLEEP_OPTIONS} onChange={value => void set({ sleepAfterMinutes: value })} /></div>
        <div className="nx-br-field"><span>Archive a sleeping tab left alone for</span>
          <Segmented size="sm" label="Archive after" value={settings.archiveAfterHours} options={ARCHIVE_OPTIONS} onChange={value => void set({ archiveAfterHours: value })} /></div>
        <p className="nx-br-menu-note">A tab out of sight for a minute is frozen; after the time above it sleeps (its address, scroll and last picture are kept and it wakes when you click it). Pinned, private, playing, downloading and busy tabs stay awake.</p>
        {own.length ? (
          <div className="nx-br-engine-own">
            <p>{own.length === 1 ? "One profile still runs" : `${own.length} profiles still run`} its own engine (it had sign-ins before the shared engine):</p>
            {own.map(profile => (
              <div key={profile.id} className="nx-br-row"><span>{profile.name}</span>
                <Button size="sm" variant="outline" onClick={async () => { try { const result = await act("profile.share_engine", { profileId: profile.id }); os.notify({ level: "info", message: result.notice || "Moved to the shared engine." }); } catch (failure) { setError(failure.message); } }}>Move to the shared engine</Button></div>
            ))}
            <p className="nx-br-menu-note">Moving keeps its site storage; you sign in again on its sites (cookies are locked to the old engine folder, which is kept).</p>
          </div>
        ) : null}
        {error ? <p className="nx-br-error" role="alert"><ErrorNotice error={error} /></p> : null}
      </div>
    </Popover>
  );
}
