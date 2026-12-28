import { ErrorNotice, PanelError } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Archive, ArrowLeft, ArrowRight, BookOpen, Bot, Columns2, Download, Ellipsis, FolderPlus, Gauge, Globe, History, Layers, Link2, Maximize2, Minimize2, Moon, MonitorPlay, PanelLeft, PanelTop, PictureInPicture2, Pin, PinOff, Plus, Power, RotateCw, ScanText, Search, ShieldAlert, ShieldCheck, TriangleAlert, Undo2, Volume2, VolumeX } from "lucide-react";

import { Button, CloseButton, Icon, IconButton, local, Popover, Sheet, Spinner, StatusDot, useMedia, useRovingKeys } from "./nxPrimitives.jsx";
import { addToNewDraft } from "./nxNewDraft.js";
import { isDesktopApp } from "./nxApi.js";
import { keys } from "./nxMachine.js";
import { os } from "./nxOsStore.js";
import { reportAppState } from "./nxBus.js";
import { act, attachRuntime, recallFrame, refreshBrowser, returnToAgent, runtimeProblem, setPip, setSlot, settled, useAgentRuns, useBrowser, usePip } from "./nxBrowserApi.js";
import { agentIdentity, agentState, cleanLink, displayUrl, groupTabs, hostOf, inlineCompletion, mirrorOf, parseAddress, presenceOf, rectOf, searchQueryOf, suggest } from "./nxBrowserModel.js";
import { ArchivedList, EnginePopover, FolderRow, TabMenu, useSleepFrame } from "./NxBrowserLight.jsx";
import { AgentDrawer, AgentLive, AgentPill, CommandBar, DownloadsPopover, Monogram, PermissionRequests, ReaderView, ShieldPopover, SideLine, SpacesBar, useAgentControls, useCover } from "./NxBrowserParts.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { LayaDriveSteps } from "./NxLayaDrive.jsx";
import "./nxBrowser.css";
import { useSurfaceSize } from "./nxSurfaceSize.js";
import { BrowserSignInOffer, BrowserVault } from "./NxBrowserVault.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";

// The integrated browser (plan 15 T20, Search + Obscura, plan 29): one browser
// look for every tab. Tabs down the left, one field for the address and the
// search, and the page filling the rest. Paul's own tabs are real WebView2
// pages drawn by the desktop app over the measured area; an agent's tab is the
// same page driven in Obscura, shown as a live frame at the area's real size,
// with the agent's presence kept quiet. State and every change go through the
// PC service (plans/15-handoff.md "## T20").

const desktop = isDesktopApp();
const ENGINE_PORTS = { port: 48725, assignedPorts: "48725-48729" };
/** The engine that runs agents' pages is not on this computer at all (not just switched off). */
const engineGone = failure => failure?.code === "engine_missing" && /missing|not on this/i.test(failure.message || "");

/** A measured place on screen where a native tab is drawn (also used by the stage's browser pane). */
export function NativeSlot({ slot, tabId, className = "", children }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    if (!desktop || !tabId) return undefined;
    const element = ref.current;
    // A native page draws above the interface, so a slot inside a hidden window (a pane folded into its bubble while
    // Settings is open, say) gives up its place: otherwise the page would stay on screen over what Paul is doing.
    const shown = () => (element.checkVisibility ? element.checkVisibility({ visibilityProperty: true }) : getComputedStyle(element).visibility !== "hidden");
    const measure = () => setSlot(slot, shown() ? { tabId, rect: rectOf(element.getBoundingClientRect()), node: element } : null);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    window.addEventListener("resize", measure);
    // Folding a window changes its class, not its size: measure again then, and once more after its fade.
    const surface = element.closest(".nx-surface");
    let later = 0;
    const folded = surface ? new MutationObserver(() => { measure(); clearTimeout(later); later = setTimeout(measure, 320); }) : null;
    folded?.observe(surface, { attributes: true, attributeFilter: ["class", "aria-hidden", "data-placement"] });
    surface?.addEventListener("transitionend", measure);
    return () => {
      observer.disconnect(); folded?.disconnect(); clearTimeout(later); surface?.removeEventListener("transitionend", measure);
      window.removeEventListener("resize", measure); setSlot(slot, null);
    };
  }, [slot, tabId]);
  return <div ref={ref} className={`nx-br-native ${className}`} data-tab={tabId}>{children}</div>;
}

function Honest({ icon = Globe, title, children, action }) {
  return (
    <div className="nx-br-center">
      <Icon as={icon} size={22} />
      <strong>{title}</strong>
      {children ? <span>{children}</span> : null}
      {action ? <div className="nx-br-row">{action}</div> : null}
    </div>
  );
}

/**
 * What fills one page area: Paul's live page, reader mode, the agent's page as a
 * live frame, or an honest note. Never an empty box.
 */
function PageArea({ tab, slot, ctx, reader, pip, onCloseReader, onOpenReader }) {
  const { state, tabs, presence, controls, startPreview, noPreview, drawer, toggleDrawer } = ctx;
  const sleepFrame = useSleepFrame(tab);
  const runtime = state.runtime?.connected;
  if (!tab) return null;
  if (tab.engine === "obscura") {
    return <AgentLive tab={tab} sessionId={state.headless?.sessionId} presence={presence(tab)} controls={controls(tab)} bar={false} desktop={desktop} runtimeConnected={runtime}
      drawerOpen={drawer} onDrawer={toggleDrawer} />;
  }
  if (reader) return <ReaderView tab={tab} onClose={onCloseReader} />;
  if (pip === tab.id) {
    return <Honest icon={PictureInPicture2} title="Playing in picture-in-picture" action={<Button size="sm" variant="outline" onClick={() => setPip(null)}>Bring it back here</Button>}>It floats in the corner while you use the rest of Neyvia.</Honest>;
  }
  if (!desktop || !runtime) {
    // No desktop app to draw it: the page is shown through a read-only headless mirror of the same address.
    const mirror = mirrorOf(tabs, tab);
    if (mirror) return <AgentLive tab={mirror} sessionId={state.headless?.sessionId} readOnly bar={false} desktop={desktop} runtimeConnected={runtime} />;
    if (state.headless?.connected) return <div className="nx-br-center" aria-busy="true"><Spinner size={16} /><span>Opening {displayUrl(tab.url)}…</span></div>;
    if (desktop) return <Honest icon={MonitorPlay} title="Starting the page view"><Spinner size={14} /></Honest>;
    return (
      <Honest icon={MonitorPlay} title="This page is drawn by the Neyvia desktop app"
        action={noPreview ? null : <Button size="sm" variant="outline" icon={Power} onClick={startPreview}>Preview it here</Button>}>
        {noPreview ? "The page preview is not installed on this computer. Open this page in the Neyvia desktop app."
          : `${displayUrl(tab.url)} opens on your PC in the desktop app. To see it here, start the agent engine: it shows a read-only picture of the page.`}
      </Honest>
    );
  }
  // A tab that was an agent's, or one that slept, keeps its last picture while the page opens in the same place.
  const last = recallFrame(tab.id) || sleepFrame;
  return (
    <NativeSlot slot={slot} tabId={runtime && tab.live ? tab.id : null}>
      {runtime && tab.status === "error" ? <Honest icon={TriangleAlert} title="This page didn't load" action={<Button size="sm" variant="outline" icon={RotateCw} onClick={() => void act("tab.reload", { tabId: tab.id })}>Try again</Button>}>{displayUrl(tab.url)}</Honest> : null}
      {/* A tab that was an agent's keeps its last picture while the visible page opens in the same place. */}
      {runtime && !tab.live && tab.status !== "error" ? (last
        ? <div className="nx-br-waking"><img className="nx-br-last" src={last} alt="" draggable={false} /><span className="nx-br-waking-chip" role="status"><Spinner size={12} />Waking</span></div>
        : <Honest icon={Globe} title={tab.status === "suspended" ? "Waking this tab" : "Opening"}><Spinner size={14} /></Honest>) : null}
    </NativeSlot>
  );
}

/** One row in the tab column: a page, or an agent's page with its coin. */
function TabRow({ tab, alt, active, onSelect, onClose, onMenu, presence }) {
  const agent = tab.engine === "obscura";
  const state = agentState(tab, presence);
  const identity = agentIdentity(tab, presence);
  const word = agent ? (state === "waiting" ? "Waiting" : state === "asleep" ? "Engine off" : "") : tab.private ? (tab.agentOpened ? "Private (agent)" : "Private") : tab.status === "suspended" ? "Asleep" : tab.status === "runtime_needed" ? "" : tab.loading ? "Loading" : "";
  return (
    <li className={`nx-br-tab${active ? " is-on" : ""}${agent ? ` is-agent is-${state}` : ""}${tab.status === "suspended" ? " is-asleep" : ""}${tab.frozen ? " is-frozen" : ""}`}
      onContextMenu={event => { if (!onMenu) return; event.preventDefault(); onMenu(tab, event.currentTarget); }}>
      <button type="button" className="nx-br-tab-main" aria-current={active || undefined} onClick={() => onSelect(tab)} title={`${tab.title || displayUrl(tab.url)}\n${displayUrl(tab.url)}${agent ? `\n${identity.name} is driving this tab` : ""}`}>
        {agent
          ? <span className="nx-br-coin" aria-hidden="true"><ProviderMark id={identity.id} size={13} /></span>
          : <Monogram url={tab.url} favicon={tab.favicon} />}
        <span className="nx-br-tab-title">{(tab.title && tab.title !== hostOf(tab.url) ? tab.title : alt) || tab.title || displayUrl(tab.url)}</span>
        {word === "Asleep"
          ? <span className="nx-br-tab-state is-asleep" role="img" aria-label="Asleep" title="Asleep: it wakes where you left it when you open it"><Icon as={Moon} size={12} /></span>
          : word ? <span className="nx-br-tab-state">{word}</span> : null}
      </button>
      {!agent && (tab.audible || tab.muted) ? (
        <button type="button" className={`nx-br-tab-sound${tab.muted ? " is-muted" : ""}`} aria-label={tab.muted ? "Unmute this tab" : "Mute this tab"} title={tab.muted ? "Unmute" : "Playing sound: mute"}
          onClick={() => void act("tab.mute", { tabId: tab.id, muted: !tab.muted }).catch(() => {})}><Icon as={tab.muted ? VolumeX : Volume2} size={13} /></button>
      ) : null}
      <CloseButton size="sm" label={`Close ${tab.title || "tab"}`} className="nx-br-tab-x" onClick={() => onClose(tab)} />
    </li>
  );
}

export function NxBrowser({ target, nav }) {
  const { status, state, error, code } = useBrowser();
  // A phone, or a narrow window (side panel, bubble): tabs go in a sheet behind one button.
  const narrowScreen = useMedia("(max-width: 760px)");
  const narrowWindow = useSurfaceSize().compact;
  const phone = narrowScreen || narrowWindow;
  const pip = usePip();
  const [space, setSpace] = useState(() => local.get("browser.space", "default"));
  const [placement, setPlacement] = useState(() => local.get("browser.tabs", "vertical"));
  const [sideOpen, setSideOpen] = useState(true);
  const [readers, setReaders] = useState(() => new Set());
  const [drawer, setDrawer] = useState(false);
  const [command, setCommand] = useState(null); // null | "new" | "go"
  const [menu, setMenu] = useState(false);
  const [shield, setShield] = useState(false);
  const [downloads, setDownloads] = useState(false);
  const [vaultOpen, setVaultOpen] = useState(false);
  const [engineOpen, setEngineOpen] = useState(false);
  const [tabMenu, setTabMenu] = useState(null); // {tab, anchor}
  // Zen's compact mode: the tab column (and, outside a pane, the top line) tuck away; the page has the whole pane and
  // they come back while the pointer rests on the pane's edge.
  const [compact, setCompact] = useState(() => local.get("browser.compact", false));
  const [edge, setEdge] = useState("");
  const edgeTimer = useRef(0);
  const [sheet, setSheet] = useState(false);
  const [runtimeError, setRuntimeError] = useState("");
  const [busy, setBusy] = useState("");
  const root = useRef(null);
  const menuRef = useRef(null), menuList = useRef(null);
  const onMenuKeys = useRovingKeys(menuList);
  const shieldRef = useRef(null);
  const downloadsRef = useRef(null);
  const engineRef = useRef(null);
  const addressRef = useRef(null);
  useCover(menu);

  // The desktop app draws visible tabs; attach its runtime when the browser opens.
  useEffect(() => {
    if (!desktop || status !== "ready" || state?.runtime?.connected) return;
    setRuntimeError("");
    attachRuntime().catch(failure => setRuntimeError(failure.message || String(failure)));
  }, [status, state?.runtime?.connected]);

  const allTabs = state?.tabs || [];
  const tabs = useMemo(() => allTabs.filter(tab => !tab.mirrorOf), [allTabs]);
  const spaces = state?.spaces || [];
  const spaceId = spaces.some(row => row.id === space) ? space : spaces[0]?.id || "default";
  // A peeked page floats over the current tab and is not listed until it is opened as a tab.
  const groups = useMemo(() => groupTabs(tabs.filter(tab => tab.id !== state?.peekTabId), spaceId), [tabs, spaceId, state?.peekTabId]);
  const active = tabs.find(tab => tab.id === state?.activeTabId && (tab.spaceId || "default") === spaceId) || null;
  const split = state?.split && tabs.some(tab => tab.id === state.split.left) && tabs.some(tab => tab.id === state.split.right) ? state.split : null;
  const peek = state?.peekTabId ? tabs.find(tab => tab.id === state.peekTabId) : null;
  // History and tab suggestions stay inside the space's profile: a space with separate sign-ins doesn't see the others' pages.
  const profileId = spaces.find(row => row.id === spaceId)?.profileId || "default";
  const scoped = useMemo(() => state && ({ ...state, history: (state.history || []).filter(row => (row.profileId || "default") === profileId), tabs: tabs.filter(tab => (tab.profileId || "default") === profileId) }), [state, tabs, profileId]);
  const runtime = Boolean(state?.runtime?.connected);
  const engineOn = Boolean(state?.headless?.connected);

  useEffect(() => { local.set("browser.space", spaceId); }, [spaceId]);
  useEffect(() => { if (active) local.set(`browser.last.${spaceId}`, active.id); }, [active, spaceId]);
  const sharedView = JSON.stringify({ space: spaceId, activeTabId: active?.id || null,
    reader: active ? readers.has(active.id) : false, split, peek: peek?.id || null,
    tabsPlacement: placement, pip, compact });
  useEffect(() => { if (status === "ready") reportAppState("browser", JSON.parse(sharedView)); }, [status, sharedView]);

  // Who is driving which agent tab (the agent view's runs), only while an agent tab exists: quickly while one works (its
  // highlight follows the element it touches), slowly otherwise. The same runs keep the same array, so nothing re-renders.
  const hasAgentTab = tabs.some(tab => tab.engine === "obscura");
  const [runsEvery, setRunsEvery] = useState(2500);
  const runs = useAgentRuns(hasAgentTab, runsEvery);
  const working = runs.some(row => row.status === "working");
  useEffect(() => { setRunsEvery(working ? 600 : 2500); }, [working]);
  const presenceFor = useCallback(tab => (tab?.engine === "obscura" ? presenceOf(runs, tab) : null), [runs]);

  const run = useCallback(async (label, work) => {
    setBusy(label);
    try { return await work(); }
    catch (failure) { os.notify({ level: "warning", message: engineGone(failure) ? "The browser for agents is not installed on this computer." : failure.message || "The browser refused that." }); return null; }
    finally { setBusy(""); }
  }, []);

  const openUrl = useCallback((url, { engine, private: privateTab = false } = {}) => run("open", () => act("tab.open", { url, spaceId, private: privateTab, ...(engine ? { engine } : {}) })), [run, spaceId]);
  const go = useCallback(url => {
    if (active && active.engine !== "obscura") return run("navigate", () => act("tab.navigate", { tabId: active.id, url }));
    return openUrl(url);
  }, [active, openUrl, run]);
  const select = useCallback(tab => {
    if (!tab) return;
    setSheet(false);
    if ((tab.spaceId || "default") !== spaceId) setSpace(tab.spaceId || "default");
    void run("activate", () => act("tab.activate", { tabId: tab.id }));
  }, [run, spaceId]);
  // Opened for an address (app.open browser <url>, "Open in Browser"): show it, reusing a tab already there.
  const opened = useRef("");
  useEffect(() => {
    if (status !== "ready" || !target || opened.current === target) return;
    opened.current = target;
    // Settings > Browsing > "Open Profiles & passwords" lands here with the vault already open.
    if (target.startsWith("neyvia:passwords")) { setVaultOpen(true); return; }
    // A handoff names the existing tab. Never send its id to a search engine.
    const owned = tabs.find(tab => tab.id === target);
    if (owned) { select(owned); return; }
    if (target.startsWith("neyvia:tab/")) {
      const tab = tabs.find(row => row.id === target.slice("neyvia:tab/".length));
      if (tab) select(tab);
      return;
    }
    const parsed = parseAddress(target);
    if (parsed.kind !== "url" && parsed.kind !== "search") return;
    const existing = tabs.find(tab => tab.url === parsed.url && tab.engine !== "obscura" && !tab.private);
    if (existing) select(existing); else void openUrl(parsed.url);
  }, [status, target, tabs, select, openUrl]);
  const close = useCallback(tab => {
    if (pip === tab.id) setPip(null);
    void run("close", () => act("tab.close", { tabId: tab.id }));
  }, [pip, run]);
  const peekAt = useCallback(url => run("peek", async () => {
    const before = active?.id;
    const opened = await act("tab.open", { url, spaceId });
    await act("peek", { tabId: opened.tabId });
    if (before) await act("tab.activate", { tabId: before });
  }), [active, run, spaceId]);
  const switchSpace = useCallback(id => {
    setSpace(id);
    const remembered = local.get(`browser.last.${id}`, null);
    const target = tabs.find(tab => tab.id === remembered && (tab.spaceId || "default") === id) || tabs.filter(tab => (tab.spaceId || "default") === id).pop();
    if (target) void run("activate", () => act("tab.activate", { tabId: target.id }));
  }, [run, tabs]);
  const promote = useCallback((tab, { keepAgent }) => run("promote", async () => {
    await attachRuntime(); // Search's page view attaches on demand
    await act("promote", { tabId: tab.id }, { wait: true });
    await act("tab.activate", { tabId: tab.id });
    // A page load revokes agent access, so the grant waits until the visible page has finished loading.
    if (keepAgent) {
      await settled(tab.id);
      await act("tab.grant", { tabId: tab.id, enabled: true });
    }
    os.notify({ level: "success", message: keepAgent ? "The agent's tab is visible now; it keeps working here." : "You have the page in Search now; the agent waits. Return it when you're done." });
  }), [run]);
  const toggleReader = useCallback(tab => setReaders(current => {
    const next = new Set(current);
    if (next.has(tab.id)) next.delete(tab.id); else next.add(tab.id);
    return next;
  }), []);
  const startSplit = useCallback(() => run("split", async () => {
    if (split) return act("split", { left: null, right: null });
    const other = [...groups.open, ...groups.pinned].reverse().find(tab => tab.id !== active?.id);
    if (!active || !other) { os.notify({ level: "info", message: "Open a second tab to see two side by side." }); return null; }
    return act("split", { left: active.id, right: other.id });
  }), [active, groups, run, split]);
  const startEngine = useCallback(() => run("engine", () => act(engineOn ? "headless.stop" : "headless.start", ENGINE_PORTS)), [run, engineOn]);
  // Where the engine is not installed the page area says so in place of the button: pressing it again cannot help.
  const [noPreview, setNoPreview] = useState(false);
  const startPreview = useCallback(() => run("engine", async () => {
    try { return await act("headless.start", ENGINE_PORTS); }
    catch (failure) { if (!engineGone(failure)) throw failure; setNoPreview(true); return null; }
  }), [run]);
  const askAgent = useCallback(() => {
    addToNewDraft(local, "In Neyvia's browser, open an agent tab of your own and do this: ", { suggestion: true });
    nav?.onNewChat?.();
  }, [nav]);
  const toggleDrawer = useCallback(() => setDrawer(value => !value), []);
  const toggleCompact = useCallback(() => setCompact(value => { local.set("browser.compact", !value); return !value; }), []);
  const reopen = useCallback(() => run("reopen", () => act("tab.reopen", {})), [run]);
  const sleepIdle = useCallback(() => run("sleep", async () => {
    const result = await act("tabs.sleep", {});
    os.notify({ level: "info", message: result.sleeping.length ? `${result.sleeping.length} tab${result.sleeping.length === 1 ? "" : "s"} going to sleep.` : "Nothing out of sight to put to sleep." });
  }), [run]);
  const restore = useCallback(row => run("restore", () => act("archive.restore", { archivedId: row.id })), [run]);
  const reveal = useCallback(which => { clearTimeout(edgeTimer.current); setEdge(which); }, []);
  const tuck = useCallback(() => { clearTimeout(edgeTimer.current); edgeTimer.current = setTimeout(() => setEdge(current => (root.current?.querySelector(".nx-br-side:focus-within, .nx-br-bar:focus-within") ? current : "")), 450); }, []);

  // The page Paul is looking at: his tab, or the mirror that shows it in the web build.
  const needsMirror = !desktop || !runtime;
  const viewTab = active && active.engine !== "obscura" && needsMirror ? mirrorOf(allTabs, active) || active : active;
  const viewPresence = presenceFor(viewTab);
  const agentControls = useAgentControls(viewTab, viewPresence, { canPromote: desktop, onWatch: () => viewTab && promote(viewTab, { keepAgent: true }), onTakeOver: () => viewTab && promote(viewTab, { keepAgent: false }) });
  const reader = active ? readers.has(active.id) : false;
  const readable = active && active.engine !== "obscura" && desktop && runtime;

  // The web build can't draw Paul's own tabs: each is shown through a read-only headless mirror of its address.
  const mirrorAsked = useRef(new Set());
  useEffect(() => {
    if (status !== "ready" || !engineOn || !needsMirror) return;
    const shown = [active, ...(split ? [tabs.find(tab => tab.id === split.left), tabs.find(tab => tab.id === split.right)] : [])].filter(tab => tab && tab.engine !== "obscura");
    for (const tab of shown) {
      const key = `${tab.id}|${tab.url}`;
      if (mirrorOf(allTabs, tab) || mirrorAsked.current.has(key)) continue;
      mirrorAsked.current.add(key);
      void act("tab.open", { url: tab.url, spaceId: tab.spaceId || "default", engine: "obscura", mirrorOf: tab.id })
        .catch(failure => { mirrorAsked.current.delete(key); if (!/engine_missing|limit/.test(failure.code || "")) os.notify({ level: "info", message: `Can't preview ${displayUrl(tab.url)} here: ${failure.message}` }); });
    }
  }, [status, engineOn, needsMirror, active, split, tabs, allTabs]);
  // A mirror lasts as long as the tab it shows at the address it showed.
  useEffect(() => {
    for (const mirror of allTabs.filter(tab => tab.mirrorOf)) {
      const own = allTabs.find(tab => tab.id === mirror.mirrorOf);
      if (!own || own.url !== mirror.url) { mirrorAsked.current.delete(`${mirror.mirrorOf}|${mirror.url}`); void act("tab.close", { tabId: mirror.id }).catch(() => {}); }
    }
  }, [allTabs]);

  // Keys while the browser is open: Ctrl T new tab, Ctrl K command bar, Ctrl L address, Ctrl W close, Alt arrows back/forward.
  useEffect(() => {
    const onKey = event => {
      const inside = !document.activeElement || document.activeElement === document.body || document.activeElement.closest?.(".nx-br");
      if (!inside) return;
      const key = event.key.toLowerCase();
      if ((event.ctrlKey || event.metaKey) && event.shiftKey && key === "t") { event.preventDefault(); void reopen(); }
      else if ((event.ctrlKey || event.metaKey) && event.altKey && (key === "c" || event.code === "KeyC")) { event.preventDefault(); toggleCompact(); }
      else if ((event.ctrlKey || event.metaKey) && key === "t") { event.preventDefault(); setCommand("new"); }
      else if ((event.ctrlKey || event.metaKey) && key === "k") { event.preventDefault(); setCommand("go"); }
      else if ((event.ctrlKey || event.metaKey) && key === "l") { event.preventDefault(); addressRef.current?.focus(); addressRef.current?.select(); }
      else if ((event.ctrlKey || event.metaKey) && key === "w" && active) { event.preventDefault(); close(active); }
      else if (event.altKey && event.key === "ArrowLeft" && active) { event.preventDefault(); void act("tab.back", { tabId: active.id }); }
      else if (event.altKey && event.key === "ArrowRight" && active) { event.preventDefault(); void act("tab.forward", { tabId: active.id }); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, close, reopen, toggleCompact]);

  // When the browser is the pane's content, its top line IS the pane's title line: the controls move into the
  // pane's own header (which stays the drag handle where nothing is pressed), so no second bar sits above the page.
  const [headHost, setHeadHost] = useState(null);
  useLayoutEffect(() => {
    const head = phone ? null : root.current?.closest(".nx-stage")?.querySelector(":scope > .nx-stage-head");
    if (!head) { setHeadHost(null); return undefined; }
    const host = document.createElement("div");
    host.className = "nx-br-headbar";
    head.insertBefore(host, head.querySelector(".nx-head-spacer"));
    setHeadHost(host);
    return () => { host.remove(); setHeadHost(null); };
  }, [status, phone]);

  if (status === "loading") return <div className="nx-br"><PaneLoading what="the browser" shape="frame" onRetry={() => void refreshBrowser()} /></div>;
  // A browser other than the Neyvia window (a phone, another PC, a plain tab) may not drive web pages: the service refuses
  // with owner_required. Say what that means instead of "This could not finish".
  if (status === "error" && code === "owner_required") return <div className="nx-br"><Honest icon={ShieldCheck} title="Web pages open in the Neyvia window on your PC"
    action={<Button size="sm" variant="ghost" onClick={() => void refreshBrowser()}>Check again</Button>}>
    Only the Neyvia window on your PC can open and steer web pages, so a page here can't take over your sign-ins. Agents' tabs keep working there.
  </Honest></div>;
  if (status === "error") {
    return <div className="nx-br"><PanelError error={error} onRetry={() => void refreshBrowser()} /></div>;
  }

  const actions = [
    { id: "split", icon: Columns2, title: split ? "Close split view" : "Split view with the last tab", hint: "", keywords: ["split", "side"], run: startSplit },
    ...(readable ? [{ id: "reader", icon: BookOpen, title: reader ? "Show the page" : "Reader mode", keywords: ["reader", "read", "article"], run: () => toggleReader(active) }] : []),
    ...(active && desktop && active.engine !== "obscura" ? [{ id: "pip", icon: PictureInPicture2, title: "Picture in picture", keywords: ["pip", "float", "video"], run: () => setPip(active.id) }] : []),
    { id: "tabs", icon: placement === "vertical" ? PanelTop : PanelLeft, title: placement === "vertical" ? "Tabs on top" : "Tabs on the side", keywords: ["tabs", "vertical", "top", "layout"], run: () => { const next = placement === "vertical" ? "top" : "vertical"; setPlacement(next); local.set("browser.tabs", next); } },
    { id: "agent-tab", icon: Bot, title: "Give an agent a task in the browser", keywords: ["agent", "task", "automate", "obscura"], run: askAgent },
    { id: "engine", icon: Power, title: engineOn ? "Stop the agent engine" : "Start the agent engine", keywords: ["engine", "obscura", "headless", "agent"], run: startEngine },
    { id: "sees", icon: ScanText, title: drawer ? "Hide what the agent sees" : "What the agent sees", keywords: ["agent", "text", "perception", "see"], run: toggleDrawer },
    ...(state.closed?.length ? [{ id: "reopen", icon: Undo2, title: "Reopen closed tab", hint: keys("Ctrl Shift T", { control: true }), keywords: ["reopen", "closed", "undo", "restore"], run: reopen }] : []),
    { id: "sleep", icon: Moon, title: "Sleep tabs out of sight", keywords: ["sleep", "memory", "clean", "free", "hibernate"], run: sleepIdle },
    { id: "compact", icon: compact ? Maximize2 : Minimize2, title: compact ? "Leave compact mode" : "Compact mode", hint: keys("Ctrl Alt C"), keywords: ["compact", "zen", "focus", "hide", "sidebar"], run: toggleCompact },
    ...(desktop ? [{ id: "engine", icon: Gauge, title: "Engine use", keywords: ["memory", "processes", "engine", "ram", "performance"], run: () => setEngineOpen(true) }] : []),
    ...(active ? [{ id: "clean-link", icon: Link2, title: "Copy clean link", keywords: ["copy", "link", "url", "clean", "share"], run: async () => { await navigator.clipboard.writeText(cleanLink(active.url)); os.notify({ level: "success", message: "Link copied without its tracking parts." }); } }] : []),
    ...(active && active.engine !== "obscura" && active.live ? [{ id: "mute", icon: active.muted ? Volume2 : VolumeX, title: active.muted ? "Unmute tab" : "Mute tab", keywords: ["mute", "sound", "audio", "silence"], run: () => act("tab.mute", { tabId: active.id, muted: !active.muted }) }] : []),
    ...(active && active.engine !== "obscura" && !active.private ? [{ id: "folder", icon: FolderPlus, title: "New folder with this tab", keywords: ["folder", "group", "stack"], run: () => act("group.create", { name: hostOf(active.url) || "Folder", spaceId, tabIds: [active.id] }) }] : []),
  ];
  // Archived and recently closed pages are found from the command bar too.
  const pages = [
    ...(state.archived || []).filter(row => (row.spaceId || "default") === spaceId).reverse().map(row => ({ id: `archived:${row.id}`, icon: Archive, title: row.title || displayUrl(row.url), url: row.url, sub: `Archived · ${displayUrl(row.url)}`, run: () => restore(row) })),
    ...(state.closed || []).slice().reverse().map(row => ({ id: `closed:${row.id}`, icon: Undo2, title: row.title || displayUrl(row.url), url: row.url, sub: `Closed · ${displayUrl(row.url)}`, run: () => run("reopen", () => act("tab.reopen", { closedId: row.id })) })),
  ];

  const toolbarTab = active;
  const addressValue = toolbarTab ? (searchQueryOf(toolbarTab.url) || displayUrl(toolbarTab.url)) : "";

  // One pill in the address field, for whatever the page is: an agent's tab or the web build's read-only preview.
  const ctx = { state, tabs: allTabs, presence: presenceFor, startPreview, noPreview, drawer, toggleDrawer, controls: tab => (tab && tab.id === viewTab?.id ? agentControls : null) };
  const pill = viewTab?.engine === "obscura" && !viewTab.mirrorOf
    ? <AgentPill tab={viewTab} controls={agentControls} drawerOpen={drawer} onDrawer={toggleDrawer} />
    : viewTab?.mirrorOf
      ? <span className="nx-br-pill is-preview" role="status"><span className="nx-br-pill-mark"><Icon as={MonitorPlay} size={14} /></span><span className="nx-br-pill-say">Read-only preview. Open it in the desktop app to use this page yourself.</span></span>
      : null;

  const folders = (state.groups || []).filter(group => group.spaceId === spaceId);
  const openMenu = (tab, anchor) => setTabMenu({ tab, anchor: { current: anchor } });
  const row = tab => <TabRow key={tab.id} tab={tab} alt={mirrorOf(allTabs, tab)?.title} active={tab.id === active?.id} presence={presenceFor(tab)} onSelect={select} onClose={close} onMenu={openMenu} />;
  const sidebar = (
    <nav className="nx-br-side" aria-label="Tabs" onMouseEnter={compact ? () => reveal("side") : undefined} onMouseLeave={compact ? tuck : undefined}>
      <div className="nx-br-side-head">
        <SpacesBar state={state} space={spaceId} onSpace={switchSpace} />
        {phone ? null : <IconButton size="sm" icon={PanelLeft} label="Hide tabs" onClick={() => setSideOpen(false)} />}
      </div>
      {groups.pinned.length ? (
        <ul className="nx-br-pins" aria-label="Pinned tabs">
          {groups.pinned.map(tab => (
            <li key={tab.id} onContextMenu={event => { event.preventDefault(); openMenu(tab, event.currentTarget); }}>
              <button type="button" className={`nx-br-pin${tab.id === active?.id ? " is-on" : ""}${tab.status === "suspended" ? " is-asleep" : ""}`} title={tab.title || displayUrl(tab.url)} aria-label={tab.title || displayUrl(tab.url)} onClick={() => select(tab)}>
                <Monogram url={tab.url} favicon={tab.favicon} size="lg" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <button type="button" className="nx-br-newtab" onClick={() => setCommand("new")}>
        <Icon as={Plus} size={15} /><span>New tab</span><kbd className="nx-kbd">{keys("Ctrl T", { control: true })}</kbd>
      </button>
      <div className="nx-br-side-scroll nx-scroll">
        <ul className="nx-br-tabs">
          {folders.map(group => {
            const members = groups.list.filter(tab => tab.groupId === group.id);
            return <FolderRow key={group.id} group={group} count={members.length}>{members.map(row)}</FolderRow>;
          })}
          {groups.list.filter(tab => !folders.some(group => group.id === tab.groupId)).map(row)}
        </ul>
        <ArchivedList archived={state.archived} spaceId={spaceId} onRestore={restore} />
      </div>
      <footer className="nx-br-side-foot">
        <span className="nx-head-spacer" />
        <IconButton ref={downloadsRef} size="sm" icon={Download} label="Downloads" onClick={() => setDownloads(value => !value)} />
        {desktop ? <IconButton ref={engineRef} size="sm" icon={Gauge} label="Engine use" onClick={() => setEngineOpen(value => !value)} /> : null}
        <IconButton ref={menuRef} size="sm" icon={Ellipsis} label="More" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(value => !value)} />
      </footer>
    </nav>
  );

  const topTabs = (
    <div className="nx-br-strip" role="tablist" aria-label="Tabs">
      {[...groups.pinned, ...groups.list].map(tab => (
        <div key={tab.id} className={`nx-br-chip${tab.id === active?.id ? " is-on" : ""}`}>
          <button type="button" role="tab" aria-selected={tab.id === active?.id} onClick={() => select(tab)} title={tab.title || displayUrl(tab.url)}>
            {tab.engine === "obscura" ? <span className="nx-br-coin" aria-hidden="true"><ProviderMark id={agentIdentity(tab, presenceFor(tab)).id} size={12} /></span> : <Monogram url={tab.url} favicon={tab.favicon} size="sm" />}
            <span>{tab.pinned ? "" : tab.title || displayUrl(tab.url)}</span>
          </button>
          {tab.pinned ? null : <CloseButton size="sm" label={`Close ${tab.title || "tab"}`} onClick={() => close(tab)} />}
        </div>
      ))}
      <IconButton size="sm" icon={Plus} label={`New tab (${keys("Ctrl T", { control: true })})`} onClick={() => setCommand("new")} />
      <span className="nx-head-spacer" />
      <IconButton size="sm" icon={PanelLeft} label="Tabs on the side" onClick={() => { setPlacement("vertical"); local.set("browser.tabs", "vertical"); }} />
    </div>
  );

  const splitTabs = split ? [tabs.find(tab => tab.id === split.left), tabs.find(tab => tab.id === split.right)] : null;
  const showSide = !phone && placement === "vertical" && sideOpen && (!compact || edge === "side");
  const tuckSide = compact && !phone && placement === "vertical" && sideOpen && edge !== "side";
  const tuckBar = compact && !headHost && !phone && edge !== "bar";

  const barContent = (
    <>
          {phone ? <IconButton icon={Layers} label="Tabs and spaces" onClick={() => setSheet(true)} /> : placement === "vertical" && !sideOpen ? <IconButton icon={PanelLeft} label="Show tabs" onClick={() => setSideOpen(true)} /> : null}
          {phone ? null : (
            <>
              <IconButton icon={ArrowLeft} label={`Back (${keys("Alt ←")})`} disabled={!toolbarTab} onClick={() => void act("tab.back", { tabId: toolbarTab.id })} />
              <IconButton icon={ArrowRight} label={`Forward (${keys("Alt →")})`} disabled={!toolbarTab} onClick={() => void act("tab.forward", { tabId: toolbarTab.id })} />
              <IconButton icon={RotateCw} label="Reload" disabled={!toolbarTab} onClick={() => void act("tab.reload", { tabId: toolbarTab.id })} />
            </>
          )}
          <AddressField key={toolbarTab?.id || "none"} inputRef={addressRef} value={addressValue} state={scoped} tab={toolbarTab} pill={pill}
            onGo={go} onTab={id => select(tabs.find(tab => tab.id === id))} onNewTab={openUrl} />
          {readable ? <IconButton icon={BookOpen} label={reader ? "Show the page" : "Reader mode"} active={reader} onClick={() => toggleReader(toolbarTab)} /> : null}
          {phone ? null : <IconButton icon={Columns2} label={split ? "Close split view" : "Split view"} active={Boolean(split)} onClick={() => void startSplit()} />}
          <IconButton ref={shieldRef} icon={toolbarTab && toolbarTab.engine !== "obscura" && toolbarTab.shield?.enabled === false ? ShieldAlert : ShieldCheck} label="Privacy for this site" disabled={!toolbarTab} onClick={() => setShield(value => !value)} />
          {toolbarTab?.agentGranted && toolbarTab.engine !== "obscura" ? (
            <button type="button" className="nx-br-agentchip" onClick={() => void act("tab.grant", { tabId: toolbarTab.id, enabled: false })} title="An agent can read and act in this tab. Stop ends both."><StatusDot tone="gold" /><span>Agent on</span><strong>Stop</strong></button>
          ) : null}
          {toolbarTab?.fromAgent && toolbarTab.engine !== "obscura" ? (
            // A page an agent handed to Paul: one click gives it back to the agent's engine, signed in, and the agent goes on.
            <button type="button" className={`nx-br-agentchip${toolbarTab.backRequested ? " is-asking" : ""}`} disabled={toolbarTab.status === "returning"} onClick={() => void run("return", () => returnToAgent(toolbarTab))}
              title={toolbarTab.handBackError || "Give this page back to the agent. It continues in its own browser with your sign-in."}>
              <StatusDot tone="gold" pulse={Boolean(toolbarTab.backRequested)} /><span>{toolbarTab.status === "returning" ? "Handing back…" : toolbarTab.backRequested ? "The agent asks for it" : "Your page"}</span><strong>Return to the agent</strong></button>
          ) : null}
          {phone || showSide ? null : <IconButton ref={menuRef} icon={Ellipsis} label="More" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(value => !value)} />}
    </>
  );

  const pageFor = (tab, slot) => (
    <div className="nx-br-native" data-seen-page={tab.url} data-tab-id={tab.id}
      data-interactive={Boolean(desktop && runtime && tab.live && tab.engine !== "obscura" && tab.status !== "error" && !readers.has(tab.id) && pip !== tab.id)}>
    <PageArea tab={tab} slot={slot} ctx={ctx} reader={readers.has(tab.id)} pip={pip}
      onCloseReader={() => toggleReader(tab)} onOpenReader={() => toggleReader(tab)} />
    </div>
  );

  return (
    <div ref={root} className={`nx-br${showSide ? " has-side" : ""}${drawer && viewTab ? " has-drawer" : ""}${compact ? " is-compact" : ""}${tuckSide ? " is-tucked-side" : ""}${tuckBar ? " is-tucked-bar" : ""}`}>
      {showSide ? sidebar : null}
      {tuckSide ? <div className="nx-br-edge is-side" aria-hidden="true" onMouseEnter={() => reveal("side")} /> : null}
      <section className="nx-br-main" aria-label="Browser">
        {tuckBar ? <div className="nx-br-edge is-top" aria-hidden="true" onMouseEnter={() => reveal("bar")} /> : null}
        {!phone && placement === "top" && !tuckBar ? topTabs : null}
        {headHost ? createPortal(barContent, headHost) : tuckBar ? null : <div className="nx-br-bar" onMouseEnter={compact ? () => reveal("bar") : undefined} onMouseLeave={compact ? tuck : undefined}>{barContent}</div>}
        {runtimeError || runtimeProblem ? <p className="nx-br-banner is-error" role="status"><Icon as={TriangleAlert} size={14} />Pages can't be drawn in this window: {(<ErrorNotice error={runtimeError || runtimeProblem} />)}</p> : null}
        {splitTabs || compact ? null : <SideLine tab={viewTab} />}
        <PermissionRequests requests={state.permissions || []} />
        {active && !vaultOpen && !peek ? <BrowserSignInOffer key={`${active.id}:${active.url}`} tab={active} onManage={() => setVaultOpen(true)} /> : null}
        <div className="nx-br-stage">
          {splitTabs ? (
            <div className="nx-br-split">
              {splitTabs.map((tab, index) => (
                <div key={tab.id} className={`nx-br-pane${tab.id === active?.id ? " is-on" : ""}`}>
                  <header className="nx-br-pane-head">
                    <button type="button" onClick={() => select(tab)}><Monogram url={tab.url} size="sm" /><span>{tab.title || displayUrl(tab.url)}</span></button>
                    {index === 1 ? <CloseButton size="sm" label="Close split view" onClick={() => void act("split", { left: null, right: null })} /> : null}
                  </header>
                  {peek ? <div className="nx-br-native" /> : pageFor(tab, `split-${index}`)}
                </div>
              ))}
            </div>
          ) : active ? (peek ? <div className="nx-br-native" /> : pageFor(active, "main")) : (
            <StartPage state={scoped} onGo={openUrl} />
          )}
          {peek ? (
            <div className="nx-br-peek-scrim">
              <div className="nx-br-peek" role="dialog" aria-label={`Peek: ${peek.title || displayUrl(peek.url)}`}>
                <header className="nx-br-pane-head">
                  <Monogram url={peek.url} favicon={peek.favicon} size="sm" /><span className="nx-br-peek-title">{peek.title || displayUrl(peek.url)}</span>
                  <Button size="sm" variant="outline" onClick={() => void run("peek", async () => { await act("peek", { tabId: null }); await act("tab.activate", { tabId: peek.id }); })}>Open as a tab</Button>
                  <CloseButton size="sm" label="Close peek" onClick={() => void run("peek", async () => { await act("peek", { tabId: null }); await act("tab.close", { tabId: peek.id }); })} />
                </header>
                {pageFor(peek, "peek")}
              </div>
            </div>
          ) : null}
          {drawer && viewTab ? <AgentDrawer tab={viewTab} laya={state.laya} onClose={() => setDrawer(false)} /> : null}
        </div>
        {viewTab?.drive && !drawer ? <LayaDriveSteps drive={viewTab.drive} /> : null}
      </section>

      <Popover anchor={menuRef} open={menu} onClose={() => setMenu(false)} placement={showSide || phone ? "top-start" : "bottom-end"} width={260} role={null}>
        <div className="nx-menu" role="menu" aria-label="Browser menu" ref={menuList} onKeyDown={onMenuKeys}>
          {[
            { icon: ShieldCheck, label: "New private tab", run: () => setCommand("private") },
            ...(active && active.engine !== "obscura" ? [
              { icon: active.pinned ? PinOff : Pin, label: active.pinned ? "Unpin tab" : "Pin tab", run: () => act("tab.update", { tabId: active.id, pinned: !active.pinned }) },
              // Stopped: agents cannot read the page either. Paused (you clicked in it, or signed in): they can still read it.
              ...(active.stoppedByOwner || active.pausedByOwner ? [{ icon: Bot, label: active.stoppedByOwner ? "Let agents back into this tab" : "Let agents act in this tab again", run: () => act("tab.grant", { tabId: active.id, enabled: true }) }] : []),
              ...(active.stoppedByOwner ? [] : [{ icon: ShieldCheck, label: "Stop agents in this tab", run: () => act("tab.grant", { tabId: active.id, enabled: false }) }]),
              ...(desktop ? [{ icon: PictureInPicture2, label: "Picture in picture", run: () => setPip(active.id) }] : []),
            ] : []),
            ...(state.closed?.length ? [{ icon: Undo2, label: "Reopen closed tab", run: reopen }] : []),
            { icon: Moon, label: "Sleep tabs out of sight", run: sleepIdle },
            ...(desktop ? [{ icon: Gauge, label: "Engine use", run: () => setEngineOpen(true) }] : []),
            { icon: compact ? Maximize2 : Minimize2, label: compact ? "Leave compact mode" : "Compact mode", run: toggleCompact },
            { icon: History, label: "History", run: () => setCommand("go") },
            { icon: ShieldCheck, label: "Profiles & passwords", run: () => setVaultOpen(true) },
            { icon: History, label: "Clear this profile's history", run: () => run("history", async () => {
              const result = await act("history.clear", { profileId }, { wait: true }), pictures = Number(result.clearedPictures) || 0;
              os.notify({ level: "success", message: ["History cleared for this profile.", pictures === 1 ? "One picture agents took of its pages is gone too." : pictures ? `${pictures} pictures agents took of its pages are gone too.` : "",
                result.status === "native_cleanup_pending" ? "The rest goes when this profile next opens a tab." : ""].filter(Boolean).join(" ") });
            }) },
            { icon: placement === "vertical" ? PanelTop : PanelLeft, label: placement === "vertical" ? "Tabs on top" : "Tabs on the side", run: () => { const next = placement === "vertical" ? "top" : "vertical"; setPlacement(next); local.set("browser.tabs", next); } },
            { icon: Bot, label: "Give an agent a task", run: askAgent },
            { icon: Power, label: engineOn ? "Stop the agent engine" : "Start the agent engine", run: startEngine },
            { icon: Search, label: `Command bar (${keys("Ctrl K")})`, run: () => setCommand("go") },
          ].map(item => (
            <button key={item.label} type="button" role="menuitem" className="nx-menu-item" onClick={() => { setMenu(false); void Promise.resolve(item.run()).catch(failure => os.notify({ level: "warning", message: failure.message })); }}>
              <Icon as={item.icon} size={15} /><span>{item.label}</span>
            </button>
          ))}
          <div className="nx-menu-sep" />
          <p className="nx-br-menu-note">Private tabs are InPrivate and vanish when closed. Taking over a tab keeps the same page open.</p>
        </div>
      </Popover>
      <ShieldPopover anchor={shieldRef} open={shield} onClose={() => setShield(false)} tab={toolbarTab} />
      {vaultOpen ? <BrowserVault open onClose={() => setVaultOpen(false)} state={state} profileId={profileId} tab={active} onSpace={switchSpace} /> : null}
      <DownloadsPopover anchor={downloadsRef} open={downloads} onClose={() => setDownloads(false)} downloads={state.downloads} />
      <EnginePopover anchor={showSide ? engineRef : menuRef} open={engineOpen} onClose={() => setEngineOpen(false)} state={state} desktop={desktop} />
      {tabMenu ? <TabMenu anchor={tabMenu.anchor} tab={tabs.find(tab => tab.id === tabMenu.tab.id) || null} groups={state.groups} keepAwake={state.settings?.keepAwake} onClose={() => setTabMenu(null)} onCloseTab={close} /> : null}
      <CommandBar open={Boolean(command)} onClose={() => setCommand(null)} state={scoped} title={command === "private" ? "New private tab" : command === "new" ? "New tab" : "Command bar"} actions={command === "private" ? [] : actions} pages={command === "private" ? [] : pages}
        onGo={url => (command === "private" ? openUrl(url, { private: true }) : command === "new" ? openUrl(url) : go(url))} onPeek={command === "private" ? url => openUrl(url, { private: true }) : peekAt} onTab={id => select(tabs.find(tab => tab.id === id))} />
      {phone ? <Sheet open={sheet} onClose={() => setSheet(false)} title="Tabs">{sidebar}</Sheet> : null}
    </div>
  );
}

/** The single address and search field, with history autocomplete and, for an agent's page, its pill. */
function AddressField({ inputRef, value, state, tab, pill, onGo, onTab, onNewTab }) {
  const [text, setText] = useState(value);
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(-1);
  // Search's inline completion: the rest of the most popular known address, selected, so typing on replaces it.
  const [completion, setCompletion] = useState("");
  const lastKey = useRef("");
  const wrap = useRef(null);
  useEffect(() => { setText(value); setCompletion(""); }, [value]);
  useLayoutEffect(() => {
    if (completion && inputRef.current && document.activeElement === inputRef.current) inputRef.current.setSelectionRange(text.length, completion.length);
  }, [completion, text, inputRef]);
  // Nothing open: the field is ready for typing, with recent pages listed below it.
  useEffect(() => { if (!tab) inputRef.current?.focus(); }, [tab, inputRef]);
  useCover(open);
  const rows = useMemo(() => (open && (tab || text) ? suggest(text === value ? "" : text, { tabs: state.tabs, history: state.history }, 6) : []), [open, tab, text, value, state.tabs, state.history]);
  const submit = (raw, { newTab = false } = {}) => {
    const parsed = parseAddress(raw);
    if (parsed.kind === "blocked") { os.notify({ level: "info", message: parsed.reason }); return; }
    if (parsed.kind === "empty") return;
    setOpen(false);
    inputRef.current?.blur();
    if (newTab || !tab) void onNewTab(parsed.url); else void onGo(parsed.url);
  };
  const choose = row => {
    setOpen(false);
    if (row.type === "tab") onTab(row.tabId); else submit(row.url);
  };
  const onKey = event => {
    lastKey.current = event.key;
    if (completion && (event.key === "ArrowRight" || event.key === "End" || event.key === "Tab") && index < 0) {
      if (event.key === "Tab") event.preventDefault();
      setText(completion); setCompletion(""); return;
    }
    if (event.key === "Escape") { if (completion) { setCompletion(""); return; } setText(value); setOpen(false); }
    else if (event.key === "ArrowDown") { event.preventDefault(); setOpen(true); setIndex(current => Math.min(rows.length - 1, current + 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setIndex(current => Math.max(-1, current - 1)); }
    else if (event.key === "Enter") { event.preventDefault(); if (index >= 0 && rows[index]) choose(rows[index]); else submit(completion || text, { newTab: event.altKey }); }
  };
  return (
    <div ref={wrap} className={`nx-br-address${pill ? " has-pill" : ""}`}>
      <span className="nx-br-address-mark" aria-hidden="true">{tab ? <Monogram url={tab.url} favicon={tab.favicon} size="sm" /> : <Icon as={Search} size={14} />}</span>
      <input ref={inputRef} value={completion || text} spellCheck={false} placeholder="Search or type an address" aria-label="Address and search"
        role="combobox" aria-expanded={open && rows.length > 0} aria-controls="nx-br-suggest" aria-autocomplete="list"
        aria-activedescendant={index >= 0 ? `nx-br-suggest-${index}` : undefined}
        onFocus={event => { event.target.select(); setOpen(true); setIndex(-1); }} onBlur={() => setTimeout(() => setOpen(false), 120)}
        onChange={event => {
          const typed = event.target.value;
          const erasing = lastKey.current === "Backspace" || lastKey.current === "Delete";
          const done = erasing ? "" : inlineCompletion(typed, state.history);
          setText(typed); setCompletion(done.length > typed.length ? done : ""); setOpen(true); setIndex(-1);
        }} onKeyDown={onKey} />
      {tab?.loading && tab.status !== "runtime_needed" ? <Spinner size={12} /> : null}
      {pill}
      {open && rows.length ? (
        <ul id="nx-br-suggest" className="nx-br-suggest" role="listbox" aria-label="Suggestions">
          {rows.map((row, position) => (
            <li key={`${row.type}:${row.tabId || row.url}`} id={`nx-br-suggest-${position}`} role="option" aria-selected={position === index}
              className={position === index ? "is-on" : ""} onMouseDown={event => { event.preventDefault(); choose(row); }}>
              <Monogram url={row.url} size="sm" />
              <span className="nx-br-suggest-title">{row.title || displayUrl(row.url)}</span>
              <small>{row.type === "tab" ? "Switch to tab" : displayUrl(row.url)}</small>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** No tab open: no start page, only the pages visited before, in one quiet list under the field. */
function StartPage({ state, onGo }) {
  const recent = suggest("", { history: state.history }, 8);
  return (
    <div className="nx-br-start nx-scroll">
      {recent.length ? (
        <ul className="nx-br-start-list" aria-label="Recent pages">
          {recent.map(row => (
            <li key={row.url}><button type="button" onClick={() => void onGo(row.url)}><Monogram url={row.url} size="sm" /><span>{row.title || displayUrl(row.url)}</span><small>{displayUrl(row.url)}</small></button></li>
          ))}
        </ul>
      ) : <p className="nx-br-start-note">Type an address or a search above. Pages you visit appear here.</p>}
    </div>
  );
}

/**
 * Picture in picture, shell-wide: the chosen tab keeps playing in a corner
 * while Paul uses the rest of Neyvia (desktop app only: the page is native).
 */
export function PipFrame({ pip }) {
  const { state } = useBrowser();
  const tab = pip ? state?.tabs?.find(row => row.id === pip) : null;
  useEffect(() => { if (pip && state && !tab) setPip(null); }, [pip, state, tab]);
  if (!tab) return null;
  return (
    <div className="nx-br-pip" role="complementary" aria-label={`Picture in picture: ${tab.title || displayUrl(tab.url)}`}>
      <header>
        <Monogram url={tab.url} size="sm" /><span>{tab.title || displayUrl(tab.url)}</span>
        <IconButton size="sm" icon={Globe} label="Back to the tab" onClick={() => { setPip(null); os.openApp("browser", "", null); void act("tab.activate", { tabId: tab.id }); }} />
        <CloseButton size="sm" label="Close picture in picture" onClick={() => setPip(null)} />
      </header>
      <NativeSlot slot="pip" tabId={state.runtime?.connected && tab.live ? tab.id : null} />
    </div>
  );
}
