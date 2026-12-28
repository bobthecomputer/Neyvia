import { CloudSessions } from "./NxCloudSessions.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { NxSearchCoverage } from "./NxSearchCoverage.jsx";
import { NxChatNameSuggestion } from './NxChatNameSuggestion.jsx';
import { chatMatches, nameSuggestions } from './nxChatNames.js';
import { announce } from "./nxAnnounce.js";
import { keys } from "./nxMachine.js";
import { searchCoverageView, searchSpoken } from "./nxSearchCoverageModel.js";
import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { connectionSnapshot, subscribeConnection } from "./nxServiceFetch.js";
import {
  Activity, ArrowLeft, ArrowRight, AudioLines, BookOpen, Check, FilePlus2, Home, Keyboard, LayoutDashboard, LayoutGrid, Leaf as LeafIcon, ListFilter, LogOut, Monitor, MonitorSmartphone, Moon, MoreHorizontal, Move, PanelLeftClose,
  PenLine, RefreshCw, Search, Settings, SquarePen, TriangleAlert, UsersRound, X,
} from "lucide-react";

import "./nxSidebar.css";
import { ProviderMark } from "./ProviderMark.jsx";
import { Icon, IconButton, Popover, local, useMedia, useRovingKeys, useTick, withModifier } from "./nxPrimitives.jsx";
import { loadList, loadNetworkChats, useNx } from "./nxStore.js";
import { canObserveHistory } from "./nxListCache.js";
import { os, useOs } from "./nxOsStore.js";
import { DEFAULT_CLEANUP, buildTree, placeSession, shouldOfferTidy, staleCandidates } from "./nxSidebarModel.js";
import { withoutChat } from "./nxCalmSidebarModel.js";
import { goBack, goForward, useTrail } from "./nxTrail.js";
import { observeRows, refreshObserved } from "./nxSidebarObserve.js";
import { appLabel, markFor } from "./NxSidebarParts.jsx";
import { TidyChip, TidyPreview, useTidy } from "./NxTidy.jsx";
import { CHAT_SCOPES, scopeLabel } from "./nxChatCardsModel.js";
import { startVoiceCommand } from "./NxVoice.jsx";
import { canSignOutHere } from "./nxOwner.js";
import { MainChatRow, useMainChat } from "./NxMainChat.jsx";
import { useGuest } from "./NxOwnerOnly.jsx";
import { NxNotificationBell } from "./NxNotifications.jsx";
import { SidebarLanes } from "./NxSidebarLanes.jsx";
import { useSidebarRows } from './nxSidebarRows.js';
import { SUMMARY_INTERVAL_MS } from './nxSummaryCadence.js';

export { appLabel, markFor };


/** More: what has no other place. The collapsed rail shows the same menu, opening to its right. */
export function MoreMenu({ onAction, onHide = null, placement = "top-end" }) {
  const guest = useGuest();
  const arranging = useOs(state => state.arranging);
  const anchor = useRef(null);
  const list = useRef(null);
  const [open, setOpen] = useState(false);
  const onKeyDown = useRovingKeys(list);
  const item = (label, icon, run, note = "") => (
    <button type="button" role="menuitem" key={label} className="nx-menu-item" onClick={() => { setOpen(false); run(); }}>
      <Icon as={icon} size={15} /><span>{label}</span>{note ? <small className="nx-menu-note">{note}</small> : null}
    </button>
  );
  return (
    <>
      <IconButton ref={anchor} icon={MoreHorizontal} label="More" aria-haspopup="menu" aria-expanded={open} data-nx-tour="more" onClick={() => setOpen(!open)} active={open} />
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement={placement} width={288} role={null}>
        <div role="menu" aria-label="More" ref={list} onKeyDown={onKeyDown} className="nx-menu">
          {item("Interactive guide", BookOpen, () => os.openGuide())}
          {guest ? null : item("File starters", FilePlus2, () => os.openOnboarding("done", "starters"))}
          {item("Keyboard and voice", Keyboard, () => os.setHelp(true), keys("Ctrl /"))}
          {item("Say a command", AudioLines, startVoiceCommand, keys("Ctrl Alt Space", { control: true }))}
          <div className="nx-menu-sep" role="separator" />
          {onHide ? item("Hide the sidebar", PanelLeftClose, onHide) : null}
          {item(arranging ? "Finish arranging" : "Arrange the layout", Move, () => os.arrange())}
          {item("Projects", LayoutDashboard, () => onAction("builder"))}
          {item("Watch agent screens", MonitorSmartphone, () => onAction("agent-view"))}
          <div className="nx-menu-sep" role="separator" />
          {item("Accounts", UsersRound, () => onAction("accounts"))}
          {canSignOutHere() ? item("Sign out", LogOut, () => onAction("sign-out")) : null}
        </div>
      </Popover>
    </>
  );
}

/**
 * Every chat the sidebar knows, with the bus's and the user's overrides applied,
 * and what the PC read in its transcript (`sidebar`: lane, agents, preview) once read.
 */
export { useSidebarRows } from './nxSidebarRows.js';

/** Keep the PC reading what the sidebar shows: the open chat first, then No folder chats (their lane), then the rest by recency. */
export function useObserveSidebar(rows, activeId) {
  const live = useMemo(() => rows.filter(canObserveHistory), [rows]);
  useEffect(() => {
    const first = live.filter(row => row.id === activeId);
    const busy = live.filter(row => row.id !== activeId && ['working', 'waiting_input', 'waiting_approval', 'failed'].includes(row.status));
    const others = live.filter(row => row.id !== activeId && !busy.includes(row));
    const unfiled = others.filter(row => placeSession(row).group === "nofolder");
    const rest = others.filter(row => placeSession(row).group !== "nofolder");
    // Rows arrive newest first already.
    const timer = setTimeout(() => observeRows([...first, ...busy, ...unfiled, ...rest]), 100);
    return () => clearTimeout(timer);
  }, [live, activeId]);
  // A long turn keeps the same stamp (updated_at and status), so subagents a chat starts
  // mid-turn would only show after the turn ends. Events wake it sooner; this is reconciliation.
  const working = live.filter(row => row.status === "working").map(row => row.id).join(" ");
  useEffect(() => {
    if (!working) return undefined;
    const ids = working.split(" ");
    const refresh = () => { if (!document.hidden) refreshObserved(ids); };
    const timer = setInterval(refresh, SUMMARY_INTERVAL_MS);
    document.addEventListener('visibilitychange', refresh);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
  }, [working]);
}

/**
 * The filter inside search (15 Oct): which chats the list shows (the old All / Native / Hybrid /
 * Connected tabs) and the stale-chats tidy, one click away instead of a bar that is always there.
 */
const ORDERS = [["stable", "Keep rows where they are"], ["recent", "Latest activity first"], ["name", "A to Z"]];
function SearchFilter({ scope, counts, onScope, order, onOrder, stale, total, policy, rows }) {
  const anchor = useRef(null), list = useRef(null);
  const [open, setOpen] = useState(false);
  const [tidying, setTidying] = useState(false);
  const onKeyDown = useRovingKeys(list);
  const [naming, setNaming] = useState(false);
  const names = useMemo(() => (open ? nameSuggestions(rows).length : 0), [open, rows]);
  const tidy = useTidy();
  const close = () => { setOpen(false); setTidying(false); tidy.reset(); };
  const offered = shouldOfferTidy(total, stale.length, policy);
  return (
    <>
      <IconButton ref={anchor} size="sm" icon={ListFilter} label={scope === "all" ? "Filter and order chats" : `Filter and order chats: ${scopeLabel(scope)}`}
        aria-haspopup="menu" aria-expanded={open} active={open || scope !== "all"} onClick={() => (open ? close() : setOpen(true))} className="nx-search-filter" />
      <Popover anchor={anchor} open={open} onClose={close} placement="bottom-end" width={tidying ? 320 : 264} label="Archive old chats" role={tidying ? "dialog" : null}>
        {tidying ? <TidyPreview rows={rows} tidy={tidy} onClose={close} /> : (
          <div role="menu" aria-label="Filter and order chats" ref={list} onKeyDown={onKeyDown} className="nx-menu">
            <div className="nx-menu-label" aria-hidden="true">Show</div>
            <div role="group" aria-label="Show" className="nx-menu-group">{CHAT_SCOPES.map(option => (
              <button key={option.value} type="button" role="menuitemradio" aria-checked={scope === option.value} className="nx-menu-item"
                onClick={() => { onScope(option.value); close(); }}>
                <span className="nx-menu-tick">{scope === option.value ? <Icon as={Check} size={15} /> : null}</span><span>{option.label}</span>
                <span className="nx-menu-count">{counts[option.value]}</span>
              </button>
            ))}</div>
            <div className="nx-menu-label" aria-hidden="true">Order</div>
            <div role="group" aria-label="Order" className="nx-menu-group">{ORDERS.map(([value, label]) => (
              <button key={value} type="button" role="menuitemradio" aria-checked={order === value} className="nx-menu-item" onClick={() => { onOrder(value); close(); }}>
                <span className="nx-menu-tick">{order === value ? <Icon as={Check} size={15} /> : null}</span><span>{label}</span>
              </button>
            ))}</div>
            <div className="nx-menu-sep" />
            {names ? <button type="button" role="menuitem" className="nx-menu-item" onClick={() => { close(); setNaming(true); }}>
              <Icon as={PenLine} size={15} /><span>Give {names} chat{names === 1 ? "" : "s"} a short name…</span>
            </button> : null}
            <button type="button" role="menuitem" className="nx-menu-item" onClick={() => setTidying(true)}>
              <Icon as={LeafIcon} size={15} /><span>{offered ? `Archive ${stale.length} old chat${stale.length === 1 ? "" : "s"}…` : "Archive old chats…"}</span>
            </button>
            <button type="button" role="menuitem" className="nx-menu-item" onClick={() => { close(); void loadList({ fresh: true }); }}>
              <Icon as={RefreshCw} size={15} /><span>Read the list again</span>
            </button>
          </div>
        )}
      </Popover>
      {naming ? <NxChatNameSuggestion rows={rows} onClose={() => setNaming(false)} /> : null}
    </>
  );
}

/** Chat sources that can't be listed right now, as one calm line: who, and a Retry.
 * An app that isn't installed is not a problem and stays out of the list; the raw
 * error is only in the tooltip. */
export function SourceStatus({ sources }) {
  const rows = (sources || []).filter(source => source.available === false && source.reason && source.state !== "missing");
  if (!rows.length) return null;
  const loading = rows.every(source => source.state === "loading");
  const names = rows.map(source => appLabel(source.app));
  const who = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
  const text = loading ? `Loading ${who} chats…` : rows.length === 1 ? rows[0].reason : `${who} aren't responding right now.`;
  const details = rows.map(source => `${appLabel(source.app)}: ${source.detail || source.reason}`).join("\n");
  return (
    <div className={`nx-side-sources${loading ? " is-loading" : ""}`} role="status" title={details}>
      <span className="nx-side-sources-marks" aria-hidden="true">{rows.map(source => <ProviderMark key={source.app} id={markFor({ app: source.app })} size={12} />)}</span>
      <span className="nx-side-sources-text">{text}</span>
      {loading || rows.every(source => source.state === "off") ? null : <button type="button" className="nx-link" onClick={() => void loadList({ fresh: true })}>Retry</button>}
    </div>
  );
}

/** Where you were: the two arrows walk back and forward through chats, screens and apps alike. */
function TrailArrows() {
  const trail = useTrail();
  return <span className="nx-side-trail">
    <IconButton icon={ArrowLeft} label={`Back (${keys("Alt ←")})`} disabled={!trail.back} onClick={goBack} />
    <IconButton icon={ArrowRight} label={`Forward (${keys("Alt →")})`} disabled={!trail.forward} onClick={goForward} />
  </span>;
}

const NOW_STEP_MS = 15000;
const Lanes = memo(SidebarLanes);

function MoreLinkedChats() {
  const members = useNx(state => state.network);
  const [reading, setReading] = useState(null);
  const [failed, setFailed] = useState(null);
  const earlier = async id => {
    setReading(id);
    setFailed(null);
    if (!await loadNetworkChats(id)) setFailed(id);
    setReading(null);
  };
  return members?.map(({ id, name, online, total, loaded, more }) => {
    if (!(total > loaded)) return null;
    if (!online || !more) return (
      <p className="nx-side-sources" key={id}>
        {online ? `Showing ${loaded} of ${total} chats from ${name}. Open that computer for older chats.`
          : `${name} is offline. ${loaded} of ${total} chats are available.`}
      </p>
    );
    return <div key={id}>
      <button type="button" className="nx-row-more nx-linked-more" data-roving disabled={Boolean(reading)}
        onClick={() => void earlier(id)}>
        {reading === id ? `Loading chats from ${name}…` : `Show more chats from ${name} (${total - loaded} left)`}
      </button>
      {failed === id ? <p role="status" className="nx-side-sources">Couldn't load older chats. Try again.</p> : null}
    </div>;
  });
}

export function NxSidebar({ activeId, onSelect, onNewChat, onAction, onHide = null, onHome, home = false, view = "" }) {
  const phone = useMedia('(max-width: 760px)');
  const guest = useGuest(); // another person's account: no buttons for what only the owner can do
  const list = useNx(state => state.list);
  const away = useSyncExternalStore(subscribeConnection, connectionSnapshot, () => "");
  const unloaded = useNx(state => state.network?.some(pc => pc.total > pc.loaded));
  const connection = useNx(state => state.connection);
  const savedPolicy = useOs(state => state.cleanup);
  const projects = useOs(state => state.projects);
  const launcher = useOs(state => state.launcher);
  // Which nav row is the open screen: it gets aria-current and the selected tint, like Home.
  const stage = useOs(state => state.stage);
  const here = test => (stage?.type === "pane" && test(stage) ? "page" : undefined);
  const allRows = useSidebarRows();
  const mainId = useMainChat()?.sessionId || "";
  useObserveSidebar(allRows, activeId);
  const [scope, setScope] = useState(() => local.get("side.scope", "all"));
  const [query, setQuery] = useState("");
  const [order, setOrder] = useState(() => { const saved = local.get("side.order", "stable"); return ['stable', 'recent', 'name'].includes(saved) ? saved : 'stable'; });
  const search = useRef(null);
  const listRef = useRef(null);
  const onListKeys = useRovingKeys(listRef);
  // The filter sits inside search and names itself there, so every density honours it.
  const effectiveScope = CHAT_SCOPES.some(option => option.value === scope) ? scope : "all";
  const policy = useMemo(() => (savedPolicy ? { ...DEFAULT_CLEANUP, ...savedPolicy } : DEFAULT_CLEANUP), [savedPolicy]);
  useTick(allRows.some(row => row.status === "working"), 15000);
  // "now" moves in steps, so the rows (memoised) do not all redraw because the clock moved a millisecond.
  const now = Math.floor(Date.now() / NOW_STEP_MS) * NOW_STEP_MS;
  const words = query.trim();

  useEffect(() => {
    const timer = setTimeout(() => void loadList({ query: words }), query ? 220 : 0);
    return () => clearTimeout(timer);
  }, [query]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!words || list.query !== words || !list.searchCoverage?.pending) return undefined;
    const timer = setTimeout(() => void loadList({ query: words }), 2000);
    return () => clearTimeout(timer);
  }, [words, list.query, list.searchCoverage]);

  // The switcher's "Search messages for …" and the collapsed rail's search land here, with the words when there are any.
  useEffect(() => {
    const onFocusSearch = event => {
      const wanted = event?.detail?.query;
      if (typeof wanted === "string") setQuery(wanted);
      local.set("side.focusSearch", null);
      search.current?.focus(); search.current?.select();
    };
    window.addEventListener("nx:focus-search", onFocusSearch);
    const waiting = local.get("side.focusSearch", null);
    if (waiting) requestAnimationFrame(() => onFocusSearch({ detail: { query: typeof waiting === "string" ? waiting : undefined } }));
    return () => window.removeEventListener("nx:focus-search", onFocusSearch);
  }, []);

  // The chat you have open is always on screen in the list, however it was opened.
  useEffect(() => {
    if (!activeId) return undefined;
    const frame = requestAnimationFrame(() => listRef.current?.querySelector('.nx-row[aria-current="page"]')?.scrollIntoView({ block: "nearest" }));
    return () => cancelAnimationFrame(frame);
  }, [activeId, words, list.status === "ready"]); // eslint-disable-line react-hooks/exhaustive-deps

  const chooseScope = value => { setScope(value); local.set("side.scope", value === "all" ? null : value); };
  const counts = useMemo(() => {
    const result = { all: 0, native: 0, hybrid: 0, connected: 0 };
    for (const row of allRows) { if (row.archived) continue; result.all += 1; result[row.category || "connected"] += 1; }
    return result;
  }, [allRows]);

  const { tree, stale, archived } = useMemo(() => {
    const term = words.toLowerCase();
    const matches = list.query === words && list.matches ? new Set(list.matches) : null;
    const scoped = allRows.filter(row => (effectiveScope === "all" || (row.category || "connected") === effectiveScope) &&
      (!term || (matches && !row.pc ? matches.has(row.id) : chatMatches(row, term))));
    // An empty project the model just created still shows as a branch.
    const built = buildTree(scoped, { projects: words ? [] : Object.values(projects), policy, now: Date.now() });
    return { tree: words ? built : withoutChat(built, mainId), stale: staleCandidates(scoped, policy, Date.now()), archived: scoped.filter(row => row.archived) };
  }, [allRows, effectiveScope, projects, policy, words, mainId, list.query, list.matches]);

  const loading = list.status === "loading" && !allRows.length;
  // Also while it refreshes: an empty list stays the same empty list. A project without chats has no row.
  // An archived chat that a search finds is a result too.
  const found = tree.total + (words ? archived.length : 0);
  const empty = ["ready", "refreshing"].includes(list.status) && !found;
  const firstDay = empty && !words && effectiveScope === "all" && !archived.length;
  // Said once the words and the message search have settled; a search that keeps going says what it has after a while.
  const settled = Boolean(words) && list.query === words && ["ready", "refreshing"].includes(list.status);
  const searchState = settled ? searchCoverageView(list.searchCoverage, list.sources).state : "pending";
  const spoken = useRef("");
  spoken.current = settled ? searchSpoken(found, searchState, unloaded) : "";
  const early = searchState === "pending" || searchState === "slow";
  useEffect(() => {
    if (!settled) return undefined;
    const timer = setTimeout(() => announce(spoken.current), early ? 4000 : 600);
    return () => clearTimeout(timer);
  }, [words, settled, early, found, unloaded]);
  const onSearchKey = event => {
    const rows = () => [...(listRef.current?.querySelectorAll("[data-roving]") || [])];
    if (event.key === "Escape" && query) { event.preventDefault(); event.stopPropagation(); setQuery(""); }
    else if (event.key === "ArrowDown" && !withModifier(event)) { event.preventDefault(); rows()[0]?.focus(); }
    else if (event.key === "Enter" && words) { event.preventDefault(); rows()[0]?.click(); }
  };
  const nav = (label, icon, run, { current, shortcut, ...rest } = {}) => (
    <button type="button" className="nx-side-nav-row" aria-current={current} onClick={run} {...rest}><Icon as={icon} size={16} /><span>{label}</span>{shortcut ? <kbd className="nx-side-keys">{shortcut}</kbd> : null}</button>
  );

  return (
    <div className="nx-side" data-overview="true">
      <div className="nx-side-top">
        {phone ? <h1 className="nx-phone-chats-title">Chats</h1> : <div className="nx-brand"><ProviderMark id="neyvia" size={24} /><span>Neyvia</span></div>}
        {!phone ? <TrailArrows /> : guest ? null : <IconButton icon={SquarePen} label="New chat" onClick={onNewChat} />}
        {onHide && !phone ? <IconButton icon={PanelLeftClose} label="Hide the sidebar" onClick={onHide} /> : null}
        <NxNotificationBell inline />
      </div>
      <div className="nx-side-nav">
        {guest ? null : nav("New chat", SquarePen, onNewChat, { current: view === "new" ? "page" : undefined })}
        {nav("Home", Home, onHome, { current: home ? "page" : undefined })}
        {nav("Activity", Activity, () => os.showPane("agents", ""), { current: here(pane => ["agents", "task-history"].includes(pane.kind)), "data-nx-tour": "agents" })}
        {nav("Apps", LayoutGrid, () => os.setLauncher(true, "apps"), { shortcut: keys("Ctrl K"), current: stage?.type === "app" ? "page" : undefined, "aria-haspopup": "dialog", "aria-expanded": Boolean(launcher), "data-nx-tour": "search" })}
        {guest ? null : nav("Work on its own", Moon, () => os.showPane("mission", ""), { current: here(pane => ["mission", "parallel"].includes(pane.kind)), "data-nx-tour": "away" })}
      </div>
      {firstDay ? null : <div className="nx-search" onClick={event => { if (event.target === event.currentTarget) search.current?.focus(); }}>
        <Icon as={Search} size={16} />
        {effectiveScope !== "all" ? (
          <button type="button" className="nx-search-scope" onClick={() => chooseScope("all")} title="Show all chats again" aria-label={`Showing ${scopeLabel(effectiveScope)} only. Show all chats`}>
            {scopeLabel(effectiveScope).replace(/^Neyvia /, "")}<Icon as={X} size={11} />
          </button>
        ) : null}
        <input ref={search} type="search" placeholder={effectiveScope === "all" ? "Search chats" : "Search"} value={query}
          onChange={event => setQuery(event.target.value)} onKeyDown={onSearchKey} aria-label="Search chats" />
        <SearchFilter scope={effectiveScope} counts={counts} onScope={chooseScope} order={order} onOrder={value => { setOrder(value); local.set("side.order", value); }}
          stale={stale} total={tree.total} policy={policy} rows={allRows} />
      </div>}

      <nav className="nx-side-list nx-scroll" aria-label="Chat list" ref={listRef} onKeyDown={onListKeys}>
        {words && list.query === words ? <NxSearchCoverage coverage={list.searchCoverage} sources={list.sources} query={query} onQuery={setQuery} /> : null}
        {loading ? (
          <div className="nx-side-skeleton" aria-busy="true" aria-label="Loading chats">
            {Array.from({ length: 8 }, (_, index) => <span key={index} style={{ opacity: 1 - index * 0.11 }} />)}
          </div>
        ) : null}
        {list.status === "error" && (!away || list.code !== "network") && !allRows.length ? (
          <div className="nx-side-note is-error" role="alert">
            <Icon as={TriangleAlert} size={15} />
            <div>
              <strong>{list.code === "network" ? "Can't reach your PC" : "Chats didn't load"}</strong>
              <p>{(list.code === "network" ? "Neyvia on the PC may be closed or offline. Your drafts are kept." : (<ErrorNotice error={list.error} />))}</p>
              <button type="button" className="nx-link" onClick={() => void loadList({ fresh: true })}>Try again</button>
            </div>
          </div>
        ) : null}
        {list.status === "error" && (!away || list.code !== "network") && allRows.length ? (
          <div className="nx-side-sources" role="status"><span className="nx-side-sources-text">{list.code === "network" ? "Can't reach your PC. This is the last list." : "Chats didn't refresh. This is the last list."}</span><button type="button" className="nx-link" onClick={() => void loadList({ fresh: true })}>Try again</button></div>
        ) : null}
        {words || loading || guest ? null : <MainChatRow rows={allRows} activeId={activeId} onSelect={onSelect} now={now} />}
        <CloudSessions />
        <Lanes tree={tree} activeId={activeId} onSelect={onSelect} now={now} rows={allRows} order={order} searching={Boolean(words)} archived={archived} empty={empty} asks />
        <MoreLinkedChats />
        {empty && !loading ? (
          <div className="nx-side-note">
            <strong>{words && list.searchCoverage?.pending ? "Searching chats…" : words ? (unloaded ? "No matches in loaded chats" : "No chats match") : effectiveScope === "all" ? "No chats yet" : "No chats of this kind"}</strong>
            {words || effectiveScope === "all" ? <p>{words && list.searchCoverage?.pending ? "Results appear as chats are checked." : words ? "Try words from a message, a name or a project." : phone ? "Start one here. Chats from Claude Code and Codex on your PC show up here too." : "Press New chat to start one. Chats from Claude Code and Codex on this PC show up here too."}</p> : null}
            {effectiveScope !== "all" ? <button type="button" className="nx-link" onClick={() => chooseScope("all")}>{words ? "Search all chats" : "Show all chats"}</button>
              : phone && !words && !guest ? <button type="button" className="nx-link" onClick={onNewChat}>New chat</button> : null}
          </div>
        ) : null}
        <SourceStatus sources={list.sources} />
        {guest ? null : <TidyChip stale={stale} total={tree.total} policy={policy} rows={allRows} />}
      </nav>

      <div className="nx-side-foot">
        <button type="button" className="nx-side-device" onClick={() => os.showPane("accounts", "pcs")} title="See your other PCs and phones">
          <Icon as={Monitor} size={16} /><span>{connection === "offline" ? "This PC is offline" : "This PC"}</span>
        </button>
        <IconButton icon={Settings} label="Settings" data-nx-open="settings" aria-current={here(pane => pane.kind === "settings")} onClick={() => onAction("settings")} />
        <MoreMenu onAction={onAction} onHide={onHide} />
      </div>
    </div>
  );
}
