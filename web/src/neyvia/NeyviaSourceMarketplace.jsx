import { useCallback, useEffect, useMemo, useState } from "react";
import { AppWindow, Check, Download, ExternalLink, Package, Plus, Puzzle, RefreshCw, Trash2, Undo2 } from "lucide-react";

import { callNx } from "./next/nxApi.js";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Loading, Problem } from "./next/NxDesk.jsx";
import { Empty, Find, Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { getOs, os } from "./next/nxOsStore.js";
import { Button, Icon, local } from "./next/nxPrimitives.jsx";
import { Confirm } from "./next/details/nxDetails.jsx";
import { APP_RIGHTS, filterItems, listedItems, shownError, shortSource, shortVersion, sourceLabel, storeState, packageEvidence } from "./neyviaSourceStoreModel.js";
import "./neyviaSourceStore.css";

// Apps and mods: everything that can be added to Neyvia on the left, the chosen one beside it with one thing to press.

const call = (operation, args = {}) => callNx(`source_marketplace_${operation}_command`, args);
const installed = item => !["available", "unavailable", "removed"].includes(item.state);
const isOn = item => item.enabled === true || item.state === "active";
const NEW = "new"; // the page where a person adds their own
const GROUPS = [["update", "An update is ready"], ["installed", "On this PC"], ["available", "You can add"], ["removed", "Removed, still kept"], ["blocked", "Can't run here"]];
const USES = { "provider-routing": "Your connected AI models", memory: "Neyvia's memory", tools: "Neyvia's tools", sessions: "Chats", events: "What happens in apps" };

const mark = item => item.icon ? <img className="nx-store-icon" alt="" src={item.icon} /> : <Icon as={item.kind === "app" ? AppWindow : Puzzle} size={18} />;

function AddYourOwn({ busy, onInstall }) {
  const [source, setSource] = useState("");
  const [ref, setRef] = useState("");
  const [hash, setHash] = useState("");
  return <form className="nx-desk-form" aria-label="Add your own" onSubmit={event => {
    event.preventDefault();
    if (source.trim()) onInstall({ source: source.trim(), ref: ref.trim() || "HEAD", ...(hash.trim() ? { sha256: hash.trim() } : {}) });
  }}>
    <p className="nx-desk-muted">Only add code you trust. It arrives switched off. {APP_RIGHTS}</p>
    <label className="nx-desk-field"><span>GitHub address, or a folder on this PC</span>
      <input className="nx-input" aria-label="App or mod source" value={source} onChange={event => setSource(event.target.value)} required spellCheck={false} placeholder="https://github.com/owner/repo" /></label>
    <Fold label="A certain version, or a hash to check">
      <label className="nx-desk-field"><span>Branch, tag or commit</span><input className="nx-input" aria-label="Source revision" value={ref} onChange={event => setRef(event.target.value)} placeholder="The default branch" spellCheck={false} /></label>
      <label className="nx-desk-field"><span>SHA-256 of the files</span><input className="nx-input" aria-label="Expected SHA-256" value={hash} onChange={event => setHash(event.target.value)} pattern="[a-fA-F0-9]{64}" spellCheck={false} /></label>
    </Fold>
    <div className="nx-desk-buttons"><Button type="submit" variant="primary" icon={Download} disabled={!source.trim() || Boolean(busy)} loading={busy === "install"}>Install</Button></div>
  </form>;
}

function UpdateReview({ review, busy, onApply, onCancel }) {
  const count = Object.values(review.diff).reduce((total, files) => total + files.length, 0);
  return <Section title="What the update changes" count={count} hint="The version you have now is kept, so you can go back." data-store-update-review="true">
    <Fold label="See the files">{Object.entries(review.diff).map(([kind, files]) => files.length
      ? <div className="nx-store-files" key={kind}><strong>{({ added: "New", removed: "Gone", changed: "Changed" })[kind]}</strong><ul>{files.map(path => <li key={path}><code>{path}</code></li>)}</ul></div> : null)}</Fold>
    <div className="nx-desk-buttons"><Button variant="primary" disabled={Boolean(busy)} loading={busy.startsWith("apply:")} onClick={onApply}>Apply update</Button><Button disabled={Boolean(busy)} onClick={onCancel}>Keep current version</Button></div>
  </Section>;
}

/** What it is, what switching it on means, and where it came from. Its buttons are in the line above. */
function About({ item, updates }) {
  const [read, setRead] = useState(null);
  const [readError, setReadError] = useState("");
  const has = installed(item);
  const signed = item.origin === "signed";
  const said = item.unavailableReason ? ""
    : has && !isOn(item) ? (item.kind === "app" ? "It is switched off. Opening it switches it on." : "It is switched off. Turn it on when you want it.") : "";
  const versions = async () => {
    try { setRead(await call("read", { id: item.id })); }
    catch (error) { setReadError(shownError(error)); }
  };
  return <>
    {item.unavailableReason ? <p className="nx-desk-problem" data-store-unavailable="true"><span>{item.unavailableReason}</span></p> : null}
    <p className="nx-desk-copy">{item.summary}</p>
    {item.kind === "app" ? <p className="nx-desk-copy" data-store-rights="true">{APP_RIGHTS}</p> : null}
    {said ? <p className="nx-desk-muted">{said}</p> : null}
    {item.hasRemovedCopy ? <p className="nx-desk-muted">{item.restoreUnavailableReason || `Version ${shortVersion(item.removedVersion)} is still kept on this PC. It comes back switched off.`}</p> : null}
    {updates[item.id]?.available === null ? <p className="nx-desk-muted">{updates[item.id].reason}</p> : null}
    <Facts rows={[
      ["Kind", item.kind === "app" ? "App, with a window of its own" : "Mod, which agents use while it is on"],
      ["From", item.sourceRepository ? <a className="nx-desk-link" href={item.sourceRepository} target="_blank" rel="noreferrer noopener">{shortSource(item.sourceRepository)}</a> : shortSource(item.source) || sourceLabel(item)],
      ["Version", shortVersion(item.version)],
      ["May use", has && !signed ? (item.services || []).map(value => USES[value] || value).join(", ") : ""],
    ]} />
    {has && !signed ? <Fold label="Saved versions" onToggle={event => { if (event.currentTarget.open && !read && !readError) void versions(); }}>
      {readError ? <Problem text={readError} /> : <p className="nx-desk-muted">{!read ? "Looking for saved versions" : !read.versions?.length ? "Only the version in use is on this PC." : `${read.versions.length} ${read.versions.length === 1 ? "version is" : "versions are"} kept.`}</p>}
    </Fold> : null}
    {signed ? <Fold label="Who signed it, and what was checked"><Facts rows={packageEvidence(item).map(row => [row.label, row.value])} /></Fold> : null}
  </>;
}

export function NeyviaSourceMarketplace({ refreshKey = 0 }) {
  const [catalog, setCatalog] = useState({ status: "loading", items: [], available: [], publicAvailability: "" });
  const [updates, setUpdates] = useState({});
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState(() => local.get("store.open", ""));
  const [showing, setShowing] = useState("list");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState(null);
  const [asking, setAsking] = useState(""); // "rollback" or "remove": the question on screen
  const refresh = useCallback(async () => {
    const result = await call("list");
    setCatalog({ status: "ready", items: result.items || [], available: result.available || [], publicAvailability: result.publicAvailability || "" });
    call("updates").then(next => setUpdates(next.updates || {})).catch(() => setError("The check for updates did not work. Look again from the menu."));
  }, []);
  const load = useCallback(() => refresh().catch(failure => { setCatalog(current => ({ ...current, status: "error" })); setError(shownError(failure)); }), [refresh]);
  useEffect(() => { void load(); }, [load, refreshKey]);

  const all = useMemo(() => listedItems(catalog.items, catalog.available).sort((a, b) => Number(Boolean(b.featured)) - Number(Boolean(a.featured)) || Number(b.kind === "app") - Number(a.kind === "app") || a.name.localeCompare(b.name)), [catalog]);
  const shown = useMemo(() => filterItems(all, { query }), [all, query]);
  const groups = GROUPS.map(([id, title]) => ({ id, title, rows: shown.filter(item => storeState(item, updates).id === id) })).filter(group => group.rows.length);
  const adding = selectedId === NEW;
  const item = adding ? null : all.find(row => row.id === selectedId) || groups[0]?.rows[0] || all[0] || null;
  const pick = id => { setSelectedId(id); setShowing("work"); setReview(null); setAsking(""); setError(""); setNotice(""); if (id !== NEW) local.set("store.open", id); };

  const run = async (key, work) => {
    setBusy(key); setError(""); setNotice("");
    try { const message = await work(); await refresh(); if (message) setNotice(message); }
    catch (failure) { setError(shownError(failure)); await refresh().catch(() => {}); }
    finally { setBusy(""); }
  };
  const act = (verb, work) => void run(`${verb}:${item.id}`, work);
  const install = source => void run(source.id ? `install:${source.id}` : "install", async () => {
    const result = await call("install", source.catalogId ? { catalogId: source.catalogId } : { source: source.source, ref: source.ref, sha256: source.sha256 });
    setSelectedId(result.item.id); local.set("store.open", result.item.id);
    return `${result.item.name} installed. Its files were checked.`;
  });
  const open = () => act("open", async () => {
    if (item.state !== "active") await call("set", { id: item.id, enabled: true });
    const result = await call("get", { id: item.id });
    if (!result.item.canOpen) throw new Error(result.item.unavailableReason || "This app can't open here yet.");
    const storeWindow = getOs().windows.find(window => window.id === "app:marketplace");
    os.openApp(item.id, "", { sourceApplication: item.id, label: item.name, query: result.item.launchQuery || "" });
    os.peekWindow("app:marketplace", false);
    if (storeWindow?.placement === "full") os.placeWindow(`app:${item.id}`, "full");
  });
  const toggle = enabled => act("set", async () => { await call("set", { id: item.id, enabled }); return `${item.name} is ${enabled ? "on" : "off"}.`; });
  const reinstall = () => act("reinstall", async () => { await call("reinstall", { id: item.id }); return `${item.name} restored from its checked source.`; });
  const restore = () => act("restore", async () => { await call("restore", { id: item.id }); return `${item.name} restored. It is switched off.`; });
  const preview = () => act("preview", async () => {
    const result = await call("update", { id: item.id, preview: true });
    setReview(result.available ? result : null);
    return result.available ? "" : `${item.name} is up to date.`;
  });
  const apply = () => act("apply", async () => { await call("update", review.apply); setReview(null); return `${item.name} updated. Your previous version is saved.`; });
  const rollback = () => act("rollback", async () => { await call("rollback", { id: item.id }); setReview(null); return `${item.name}: previous version restored.`; });
  const remove = () => act("remove", async () => {
    if (isOn(item)) await call("set", { id: item.id, enabled: false });
    await call("remove", { id: item.id }); setReview(null); return `${item.name} removed. Its files are kept, so it can come back.`;
  });

  const state = item ? storeState(item, updates) : null;
  const has = Boolean(item && installed(item));
  const blocked = Boolean(item?.unavailableReason);
  const main = !item || review ? null
    : item.canRestore ? { label: "Restore removed copy", key: "restore", icon: Undo2, run: restore }
      : item.canReinstall ? { label: "Reinstall from the pinned source", key: "reinstall", icon: Download, run: reinstall }
        : !has && !blocked && item.state !== "removed" ? { label: "Install", key: "install", icon: Download, run: () => install(item) }
          : has && item.kind === "app" && !blocked ? { label: "Open app", key: "open", icon: ExternalLink, run: open } : null;
  const tools = item ? <>
    {has && isOn(item) && blocked ? <Button disabled={Boolean(busy)} onClick={() => toggle(false)}>Turn off</Button> : null}
    {has && !blocked && item.canToggle !== false ? <label className="nx-desk-check"><input type="checkbox" role="switch" aria-label={`${item.name} enabled`} checked={isOn(item)} disabled={Boolean(busy)} onChange={event => toggle(event.target.checked)} />{isOn(item) ? "On" : "Off"}</label> : null}
    {has && state.id === "update" && !review && !item.canReinstall ? <Button icon={RefreshCw} loading={busy === `preview:${item.id}`} disabled={Boolean(busy)} onClick={preview}>Review update</Button> : null}
    {!has && item.canRestore && item.state !== "removed" && !blocked ? <Button disabled={Boolean(busy)} onClick={() => install(item)}>Install</Button> : null}
  </> : null;
  const menu = <Menu label="More for apps and mods" items={[
    has && state.id !== "update" && item.canUpdate !== false && !item.canReinstall ? { id: "update", label: "Check for an update", icon: RefreshCw, disabled: Boolean(busy), onSelect: preview } : null,
    has && item.previousVersion && item.canRollback !== false ? { id: "rollback", label: "Go back a version", icon: Undo2, disabled: Boolean(busy), onSelect: () => setAsking("rollback") } : null,
    has && item.canRemove !== false ? { id: "remove", label: `Remove ${item.name}`, icon: Trash2, disabled: Boolean(busy), onSelect: () => setAsking("remove") } : null,
    "-",
    { id: "again", label: "Look again", icon: RefreshCw, disabled: Boolean(busy), onSelect: () => void run("refresh", async () => {}) },
  ]} />;

  const add = <Button size="sm" icon={Plus} aria-current={adding || undefined} disabled={Boolean(busy)} onClick={() => pick(NEW)}>Add your own</Button>;
  const addAt = groups.find(group => group.id === "available") || groups.find(group => group.id === "installed") || groups[0];
  const list = catalog.status === "ready" && all.length ? <>
    {groups.map(group => <Section key={group.id} title={group.title} count={group.rows.length} action={group === addAt ? add : null}>
      {group.rows.map(row => <Row key={row.id} data-store-item={row.id} data-store-state={group.id} mark={mark(row)} title={row.name} line={row.unavailableReason || row.line || row.summary}
        meta={installed(row) && !isOn(row) && group.id !== "blocked" ? "off" : null} current={!adding && row.id === item?.id} onOpen={() => pick(row.id)} />)}
    </Section>)}
    {!groups.length ? <Empty title="Nothing by that name" action={add} /> : null}
    {catalog.publicAvailability && groups.length ? <p className="nx-desk-muted">{catalog.publicAvailability}</p> : null}
  </> : null;

  return <AppFrame label="Apps and mods" id="neyvia-marketplace-sources" data-neyvia-panel="marketplace" data-store-status={catalog.status} data-store-detail={item && catalog.status === "ready" ? item.id : undefined}
    showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="All apps and mods" listLabel="Apps and mods" list={list}
    find={all.length ? <Find role="searchbox" label="Search apps and mods" value={query} onChange={setQuery} /> : null}
    title={adding ? "Add your own" : item?.name || ""} status={adding || !item ? null : has && state.id === "installed" ? null : state.id === "available" ? null : state.label}
    tools={adding || catalog.status !== "ready" ? null : tools} menu={catalog.status === "ready" ? menu : null}
    action={!adding && main && catalog.status === "ready" ? <Button variant="primary" icon={main.icon} loading={busy === `${main.key}:${item.id}`} disabled={Boolean(busy)} onClick={main.run}>{main.label}</Button> : null}>
    {catalog.status !== "ready" ? <Loading what="apps and mods" error={catalog.status === "error" ? error : ""} reload={() => { setCatalog(current => ({ ...current, status: "loading" })); void load(); }} /> : (
      <div className="nx-desk-page">
        <Problem text={error} />
        {notice ? <p className="nx-desk-muted" role="status"><Icon as={Check} size={14} /> {notice}</p> : null}
        {adding ? <AddYourOwn busy={busy} onInstall={install} /> : null}
        {item && asking === "rollback" ? <Confirm key={`back-${item.id}`} question="Go back to the version before?" yes="Go back" keep="Keep current version" onYes={() => { setAsking(""); rollback(); }} onKeep={() => setAsking("")} /> : null}
        {item && asking === "remove" ? <Confirm key={`remove-${item.id}`} question={`Remove ${item.name}?`} yes="Remove" onYes={() => { setAsking(""); remove(); }} onKeep={() => setAsking("")}>Its files will be kept for recovery.</Confirm> : null}
        {item && review?.id === item.id ? <UpdateReview review={review} busy={busy} onApply={apply} onCancel={() => setReview(null)} /> : null}
        {item ? <About key={`${item.id}:${item.version}`} item={item} updates={updates} /> : !adding ? <Empty icon={Package} title="Nothing to add yet" line="Add an app or a mod from GitHub, or from a folder on this PC." action={<Button variant="primary" icon={Plus} onClick={() => pick(NEW)}>Add your own</Button>} /> : null}
      </div>
    )}
  </AppFrame>;
}
