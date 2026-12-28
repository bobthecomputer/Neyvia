import { useVisibleState } from "./nxVisibleState.js";
import { NxAppPanel } from "./NxAppPanel.jsx";
import { Suspense, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useAway } from "./nxAttention.js";
import { NxNotificationBell } from "./NxNotifications.jsx";
import { setShownChat, startNotifications } from "./nxNotifications.js";
import { keepRuntimeAttached } from "./nxBrowserApi.js";
import { useNeedsYou } from './nxNeedsYou.js';
import { LazyMotion, MotionConfig } from "motion/react";

import "./nxTokens.css";
import "./nxThemes.css";
import "./nxShell.css";
import "./nxOs.css";
import "./nxMotion.css";
import "./nxIdentities.css";
import "./nxLook.css";
import "./nxTouch.css";
import { NxBackdrop } from "./NxBackdrop.jsx";
import { NxRain } from "./NxRain.jsx";
import { NxKomorebi } from "./NxKomorebi.jsx";
import { NxThemeAmbient } from "./NxThemeAmbient.jsx";
import { useSunState } from "./nxSun.js";
import { lookAttributes, useLookView } from "./nxLookApi.js";
import { SPRING } from "./nxSpring.js";

const motionFeatures = () => import("./nxMotionFeatures.js").then(module => module.default);
import { sidebarShouldHide } from "./nxPanelModel.js";
import { NxHomeOverview } from './NxHomeOverview.jsx';
import { NxPhoneOverviewNav } from './NxPhoneOverviewNav.jsx';
import { NxPhoneMore } from './NxPhoneMore.jsx';
import { canSwipeBack, swipeBackDistance, phoneDestination, phoneRoute } from './nxPhoneNavigation.js';
import './nxPhoneNavigation.css';
import { useCalmPreferences } from "./nxCalmPreferences.js";
import { NxComposer } from "./NxComposer.jsx";
import { NxNewChat } from "./NxNewChat.jsx";
import { OwnerOnly, useGuest } from "./NxOwnerOnly.jsx";
import { NxSidebar, appLabel, useSidebarRows } from "./NxSidebar.jsx";
import { NxSidebarRail } from "./NxSidebarRail.jsx";
import { NxThread } from "./NxThread.jsx";
import { NxSurfaces, SurfaceSlot } from "./NxPlacement.jsx";
import { stageName } from "./NxStage.jsx";
import { useApps } from "./nxApps.js";
import { NxLauncher } from "./NxLauncher.jsx";
import { NxIndicators } from "./NxIndicators.jsx";
import { NxToasts } from "./NxToasts.jsx";
import { NxUpdateLanded } from "./NxUpdateLanded.jsx";
import { canGoBack, goBack, goForward, keepStep, landedOn, paneKey, paneOf, pushStep, useOpened } from "./nxTrail.js";
import { noteAppOpened } from "./nxAppUse.js";
import { ArrangeBar, Region, Splitter, WIDTH_VARS, useViewportWidth } from "./NxArrange.jsx";
import { NxBubbles } from "./NxBubbles.jsx";
import { DockDragGhost, useDockDrag } from "./NxDockDrag.jsx";
import { NxKeysHelp, NxVoice } from "./NxVoice.jsx";
import { NxBrowserPip } from "./NxBrowserPip.jsx";
import { AnyFieldDictation, startDictationIn } from "./NxDictation.jsx";
import { NxCloudUiBridge } from "./NxCloudUiBridge.jsx";
import { SidePanel, SessionFrame, preloadChatPanel } from "./NxShellParts.jsx";
import { REGION_LABELS, fitLayout, resetWidth, setWidth, sideOf } from "./nxLayoutModel.js";
import { launcherActions, launcherProjects, runInterfaceAction } from "./nxShellLauncher.js";
import { carriedChoice } from "./nxAccessModel.js";
import { keepQueued, queuedFor } from "./nxComposerKept.js";
import { caretKey, local, useMedia, wordsIn } from "./nxPrimitives.jsx";
import { loadList, markSeen, openThread, startLive, startNetworkChats, useNx } from "./nxStore.js";
import { addToNewDraft } from "./nxNewDraft.js";
import { getOs, os, useOs } from "./nxOsStore.js";
import { pageHidden, pageShown } from "./nxLiveWorkModel.js";
import { listenDesktopPanes } from "./nxDesktopEvents.js";
import { startBus } from "./nxBus.js";
import { morph } from "./nxMorph.js";
import { windowKey } from "./nxPlacementModel.js";
import { coversWork, stageAfterPick } from "./nxStageModel.js";
import { useShellObservation } from './nxShellObserve.js';
import { isOpenFor, rememberOpen, useOrchestraRequest } from "./nxOrchestraStore.js";
import { readRoute as recoverRoute, saveRoute } from './nxRecoveryPosition.js';
import { noteChatOpened, startComeBack } from './nxReports.js';
import { tellKeptWords } from "./nxKeptWords.js";
import { preloadScreens } from './nxPreloadScreens.js';
import { preloadChat, warmChats } from './nxWarmChat.js';
import { focusPage, focusWhereNext } from "./nxStageFocus.js";
import "./nxFirstRun.js"; // asks the PC about setup, and listens for a first press, before setup has loaded
import { PaneLoading } from "./NxPaneLoading.jsx";
import { AfterPaint, SurfaceBoundary, lazyScreen } from "./nxLazyScreen.jsx";

const PhoneAgents = lazyScreen(() => import("./NxAgentsOverview.jsx"), "NxAgentsOverview");
const NxMiniPanel = lazyScreen(() => import("./NxChatPanel.jsx"), "NxMiniPanel");
const NxOnboarding = lazyScreen(() => import("./NxOnboarding.jsx"), "NxOnboarding");
const NxGuide = lazyScreen(() => import("./NxGuide.jsx"), "NxGuide");
const NxLiveOffer = lazyScreen(() => import("./NxLiveOffer.jsx"), "NxLiveOffer");
const NxRemote = lazyScreen(() => import("./NxRemote.jsx"), "NxRemote");
const NxRemoteBanner = lazyScreen(() => import("./NxRemoteBanner.jsx"), "NxRemoteBanner");
const NxCanopy = lazyScreen(() => import("./NxCanopy.jsx"), "NxCanopy");
const NxOrchestra = lazyScreen(() => import("./NxOrchestra.jsx"), "NxOrchestra");

function readRoute(recover = false) {
  return recoverRoute(window.location, localStorage, window.history, recover && Boolean(window.__TAURI_INTERNALS__));
}

function writeRoute(next, { replace = false } = {}) {
  const params = new URLSearchParams(window.location.search);
  for (const [key, value] of Object.entries(next)) {
    if (value) params.set(key, value); else params.delete(key);
  }
  const query = params.toString();
  const url = `${window.location.pathname}${query ? `?${query}` : ""}`;
  // Pressing what is already open is not a new step. `nxFresh`: the window over this page joins the same step (below).
  if (replace || window.history.state?.nxPhoneApps) keepStep({}, url); else if (url !== `${window.location.pathname}${window.location.search}`) pushStep({ nxFresh: true }, url);
  saveRoute({ chat: params.get('chat') || '', view: params.get('view') || '' }, localStorage);
}

// The shell redraws whenever anything it reads changes: a screen opening, a chat picked, a window moved. The parts below
// that cost the most redraw only when what they are given changed (17 Dec: opening any screen redrew about 500
// components, the whole chat list among them). Their handlers keep one identity for the life of the shell (useSteady).
const Sidebar = memo(NxSidebar), Rail = memo(NxSidebarRail), Thread = memo(NxThread), Composer = memo(NxComposer);
const Panel = memo(SidePanel), AppPanel = memo(NxAppPanel), Toasts = memo(NxToasts), Bubbles = memo(NxBubbles);
const Launcher = memo(NxLauncher), Surfaces = memo(NxSurfaces), HomeOverview = memo(NxHomeOverview);
// A keyboard on screen would come up with a focused box.
const touchScreen = () => matchMedia("(max-width: 760px), (hover: none) and (pointer: coarse)").matches;
function useSteady(fn) {
  const latest = useRef(fn);
  latest.current = fn;
  return useCallback((...args) => latest.current(...args), []);
}

export function NxShell() {
  const [entryLook, setEntryLook] = useState(() => window.__NEYVIA_PHONE_PC__ && window.parent !== window
    ? localStorage.getItem("neyvia:phone:look") || "star" : null);
  useEffect(() => {
    const pc = window.__NEYVIA_PHONE_PC__;
    if (!pc || window.parent === window) return;
    const open = e => {
      if (e.origin !== location.origin || e.source !== window.parent || e.data?.pc !== pc) return;
      if (e.data.type === "neyvia-entry-files") os.openApp("files", "documents");
      if (e.data.type === "neyvia-entry-connections") os.showPane("settings", "connections");
      if (e.data.type === "neyvia-entry-look" && ["star", "paper", "ember", "dark"].includes(e.data.look)) setEntryLook(e.data.look);
    };
    window.addEventListener("message", open);
    window.parent.postMessage({ type: "neyvia-entry-ready", pc }, location.origin);
    return () => window.removeEventListener("message", open);
  }, []);
  const phone = useMedia("(max-width: 760px)");
  const sessions = useNx(state => state.sessions);
  const density = useOs(state => state.density);
  const calmPrefs = useCalmPreferences();
  const stage = useOs(state => state.stage); // the window beside the chat (nxPlacementModel)
  const sideWindow = useOs(state => state.windows.some(win => win.placement === "side"));
  const fullDesc = useOs(state => state.windows.find(win => win.placement === "full")?.desc || null), fullWindow = Boolean(fullDesc);
  const layout = useOs(state => state.layout);
  const arranging = useOs(state => state.arranging);
  const viewport = useViewportWidth();
  const rootRef = useRef(null);
  useEffect(() => {
    let disposed = false, stop = () => {};
    void import('./nxMotionFeatures.js').then(module => { if (!disposed) stop = module.observeRowMotion(rootRef.current); });
    return () => { disposed = true; stop(); };
  }, []);
  useEffect(() => warmChats(rootRef.current), []);
  // Once Home has painted, fetch the code of the screens a click opens, so the click never waits on a busy PC.
  useEffect(() => { preloadScreens({ phone, first: [preloadChatPanel] }); }, [phone]);
  useEffect(() => {
    if (!phone || !window.visualViewport) return;
    const resize = () => {
      const height = window.visualViewport.height * (window.visualViewport.scale || 1);  // pinch zoom is not a keyboard
      rootRef.current?.style.setProperty('--nx-phone-height', `${height}px`);
      // Safari can also slide the page up under its bars to show the caret: follow it, so the top row is never cut off.
      rootRef.current?.style.setProperty('--nx-phone-top', `${window.visualViewport.scale > 1.01 ? 0 : Math.max(0, window.visualViewport.offsetTop)}px`);
      rootRef.current?.toggleAttribute('data-nx-keyboard', window.innerHeight - height > 150);
    };
    // Safari can send its last event before the keyboard has finished sliding in: read the settled place once more,
    // or the page keeps a gap above its top row.
    let settled = 0;
    const follow = () => { resize(); clearTimeout(settled); settled = setTimeout(resize, 400); };
    resize();
    window.visualViewport.addEventListener('resize', follow);
    window.visualViewport.addEventListener('scroll', follow);
    return () => { clearTimeout(settled); window.visualViewport.removeEventListener('resize', follow); window.visualViewport.removeEventListener('scroll', follow); rootRef.current?.style.removeProperty('--nx-phone-height'); rootRef.current?.style.removeProperty('--nx-phone-top'); rootRef.current?.removeAttribute('data-nx-keyboard'); };
  }, [phone]);
  const setupOpen = useOs(state => Boolean(state.onboarding || state.guide)), guideOpen = useOs(state => Boolean(state.guide));
  useShellObservation(rootRef);
  useVisibleState(rootRef);
  const rows = useSidebarRows();
  const needsCount = useNeedsYou().now;
  const [route, setRoute] = useState(() => readRoute(true));
  const routeRef = useRef(route);
  routeRef.current = route;
  useEffect(() => { saveRoute({ chat: route.chat, view: route.view }, localStorage); }, [route.chat, route.view]);
  const phoneReturn = useRef(null);
  const phoneStage = useRef('');
  const phoneAgentsVisited = useRef(false), phoneActivity = useRef({ target: '', opened: 0 });
  if (phone && route.view === 'agents') phoneAgentsVisited.current = true;
  const phoneHomeScroll = useRef(0);
  const rememberPhoneScroll = useCallback(() => {
    const element = rootRef.current?.querySelector('.nx-home-overview');
    if (element?.getClientRects().length) phoneHomeScroll.current = element.scrollTop;
  }, []);
  useLayoutEffect(() => {
    if (!phone || route.chat || route.view) return;
    // The global tab bar changes the viewport height. Restore after it has
    // returned, rather than reading an already clamped scroll during unmount.
    const frame = requestAnimationFrame(() => {
      const element = rootRef.current?.querySelector('.nx-home-overview');
      if (element) element.scrollTop = phoneHomeScroll.current;
    });
    return () => cancelAnimationFrame(frame);
  }, [phone, route.chat, route.view]);
  const edgePress = useRef(null);
  const swipeTimer = useRef(null);
  const [swipe, setSwipe] = useState({ x: 0, settling: false });
  // Plain reports: opening a chat reads its new results, like opening a mail; coming back after 30 minutes away
  // brings one notice of what finished, failed or needs you, which opens Recent on the unread list.
  useEffect(() => { if (route.chat) noteChatOpened(route.chat); }, [route.chat]);
  const needsNow = useRef(needsCount);
  needsNow.current = needsCount;
  useEffect(() => { void tellKeptWords(); }, []);
  useEffect(() => startComeBack({ openRecent: () => os.showPane("agents", "unread"), needs: () => needsNow.current }), []);
  useEffect(() => {
    edgePress.current = null;
    setSwipe({ x: 0, settling: false });
    return () => clearTimeout(swipeTimer.current);
  }, [route.chat]);
  const [newKey, setNewKey] = useState(0);
  // The chat's cards show by default on a wide screen (15 Oct, after Claude Code); closing them is remembered.
  const [panelOpen, setPanelOpen] = useState(() => local.get("cardsOpen", false));
  const [panelTab, setPanelTab] = useState(() => local.get("panelTab", "details"));
  const [sheetOpen, setSheetOpen] = useState(false);
  const [sidebarPeek, setSidebarPeek] = useState(false);
  useEffect(() => { if (viewport >= 1180) setSidebarPeek(false); }, [viewport]);
  const [panelFull, setPanelFull] = useState(false);
  const [miniSession, setMiniSession] = useState(null);
  const panelOwner = useRef(null);
  const [chatHidden, setChatHidden] = useState(false);
  // The orchestration document, per chat: pinned at the top of the conversation,
  // which stays the screen. `orchReveal` counts the times it was asked for.
  const [orchOpen, setOrchOpen] = useState(() => isOpenFor(readRoute().chat));
  const [orchReveal, setOrchReveal] = useState(0);
  const orchRequest = useOrchestraRequest();
  // The theme on screen: the picked one, or its day/night twin when Follow the sun is on (nxSun.js).
  const sun = useSunState();
  const theme = entryLook || sun.shown;
  // Safari paints the page's own backdrop behind its bars and beside the keyboard: it is the app's colour, never black.
  useLayoutEffect(() => {
    if (!rootRef.current) return undefined;
    const page = document.documentElement, shown = getComputedStyle(rootRef.current), colour = shown.getPropertyValue('--nx-bg').trim();
    page.style.colorScheme = shown.colorScheme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', colour); // the browser's bar, or the installed app's
    if (!phone) return undefined;
    page.style.backgroundColor = colour;
    return () => { page.style.backgroundColor = ''; };
  }, [phone, theme, sun.style?.['--nx-bg']]);
  // Ambient light follows activity: still while idle, the sun while a chat works.
  const ambientOn = useOs(state => state.ambient);
  const away = useAway();
  const motion = useOs(state => state.motion);
  const lookView = useLookView();
  const lookProps = lookAttributes(lookView.look, lookView.background);
  const shellSignal = useOs(state => state.appSignals.shell);
  const session = route.chat ? (rows.find(row => row.id === route.chat) || sessions[route.chat]) : null;
  const appName = session ? (session.category === "connected" ? appLabel(session.app) : "Neyvia") : "";
  const opened = useOpened(route.chat);
  const ambient = !ambientOn ? "off" : rows.some(row => row.status === "working") ? "active" : "still";
  // Night Shift running deepens Forest's night (nxMotion.css); any theme may read it.
  const nightShiftRunning = useOs(state => Object.values(state.nightshift).some(task => task.status === "running" && task.mode !== "autonomous"));

  useEffect(() => {
    // A reloaded phone page starts without the page or the Apps list that lay over it, so its step no longer says one is
    // open. The first page is numbered here (a wide screen does it below), or Back would take it for a later step and leave Neyvia.
    const at = window.history.state;
    if (at?.nxPhonePane || at?.nxPhoneApps || pickContext.current.phone && at?.nxAt === undefined) keepStep({});
    void loadList().then(() => startLive());
    const stopBus = startBus();
    const stopNotifications = startNotifications();
    const stopNetwork = startNetworkChats();  // the chats on the owner's other PCs, in the same list
    const stopPanes = listenDesktopPanes();  // the tray's "Open Night Shift"
    const stopRuntime = keepRuntimeAttached();  // agents' visible tabs work even when no Browser screen is open
    const onPop = event => {
      landedOn();
      const next = readRoute();
      const previous = routeRef.current;
      const { phone: small, stage: current } = pickContext.current;
      if (small) rememberPhoneScroll();
      if (small) {
        if (Boolean(event.state?.nxPhoneApps) !== Boolean(getOs().launcher)) os.setLauncher(Boolean(event.state?.nxPhoneApps), 'apps');
        setSheetOpen(Boolean(event.state?.nxPhonePanel));
        if (event.state?.nxPhonePanel) setPanelTab(event.state.nxPhonePanel);
        const restored = event.state?.nxPhonePane;
        phoneStage.current = restored ? JSON.stringify(restored) : '';
        if (restored?.type === 'pane') os.showPane(restored.kind, restored.target);
        else if (restored?.type === 'app') os.openApp(restored.app, restored.suite, restored.target);
        else os.closeStage();
      } else {
        // The window that filled the main area then, or none: an app steps aside and keeps its state, a screen closes.
        const left = leaving.current; leaving.current = '';
        if (left) os.closeWindow(left);
        const pane = event.state?.nxPane || null, main = getOs().stage;
        if (pane && paneKey(pane) !== paneKey(main)) { if (pane.type === 'pane') os.showPane(pane.kind, pane.target); else os.openAt(pane, 'main'); }
        else if (!pane && main) { if (main.type === 'app') os.parkWindow(windowKey(main)); else os.closeStage(); }
        // Beside a chat: what was open next to it then. Going Home puts it aside by itself.
        const beside = event.state?.nxBeside || null, side = getOs().windows.find(win => win.placement === 'side');
        if (next.chat && !pane && beside && paneKey(beside) !== side?.id) os.openAt(beside, 'side');
        else if (event.state && next.chat && !pane && !beside && side) { if (side.tabbed) os.parkWindow(side.id); else os.closeWindow(side.id); }
        setChatHidden(false);
      }
      if (small && next.chat) {
        if (!previous.chat || current?.kind === 'agents') phoneReturn.current = { route: { chat: '', view: previous.view === 'new' ? '' : previous.view }, agents: current?.kind === 'agents' };
        const step = event.state?.nxPhonePane ? 'keep' : stageAfterPick(current, { phone: true, from: previous.chat, to: next.chat });
        if (step === 'close') os.closeStage();
        else if (step === 'bubble') os.parkWindow(windowKey(current));
        setChatHidden(false);
      } else if (!next.chat) {
        phoneReturn.current = null;
      } else phoneReturn.current = null;
      routeRef.current = next;
      setRoute(next);
      if (pickContext.current.phone && !next.chat) void loadList({ query: '', fresh: true });
    };
    window.addEventListener("popstate", onPop);
    return () => { window.removeEventListener("popstate", onPop); stopBus(); stopPanes(); stopRuntime(); stopNotifications(); stopNetwork(); };
  }, []);

  // Secondary pages occupy their own history entry. Browser Back and the
  // header close control return to the same destination, including standalone.
  useEffect(() => {
    if (!phone) return;
    if (stage?.kind === 'agents') {
      phoneStage.current = '';
      // A page inside Activity, a filter or one chat's steps opens there; plain Activity keeps its place.
      const target = stage.target || '';
      if (target || phoneActivity.current.target) phoneActivity.current = { target, opened: phoneActivity.current.opened + 1 };
      os.closeStage();
      const next = phoneRoute('agents');
      writeRoute(next); routeRef.current = next; setRoute(next);
      return;
    }
    const pane = stage ? { type: stage.type, kind: stage.kind, app: stage.app, suite: stage.suite, target: stage.target } : null;
    const key = pane ? JSON.stringify(pane) : '';
    if (key === phoneStage.current) return;
    const previous = phoneStage.current;
    phoneStage.current = key;
    if (pane) {
      // Outputs covers the whole phone. Keep its history entry for Back,
      // but reveal the artifact the person just opened beneath it.
      if (pane.kind === "artifact") setSheetOpen(false);
      (window.history.state?.nxPhoneApps ? keepStep : pushStep)({ nxPhonePane: pane });
    }
    else if (previous && window.history.state?.nxPhonePane) window.history.go(window.history.state.nxInner ? -2 : -1); // over what was open inside it too (nxTrail)
  }, [phone, stage]);

  // The phone's Apps list fills the screen like a page, so it is a step too: Back closes it. What is picked in it takes
  // that step's place; closed any other way, the step goes, a moment later so that a pick can arrive first.
  const launcherOpen = useOs(state => Boolean(state.launcher));
  useEffect(() => {
    if (!phone) return undefined;
    if (launcherOpen) { if (!window.history.state?.nxPhoneApps) pushStep({ nxPhoneApps: true }); return undefined; }
    if (!window.history.state?.nxPhoneApps) return undefined;
    const timer = setTimeout(() => { if (window.history.state?.nxPhoneApps) window.history.back(); }, 400);
    return () => clearTimeout(timer);
  }, [phone, launcherOpen]);

  // On a desktop the window filling the main area, and the one beside the chat, are part of where you are: one step per
  // press, so Back, Forward and an app's close button all lead to what was there before. Another file in the same app
  // stays the same step, and so does a window that closes or moves.
  const leaving = useRef('');
  const sideKey = useOs(state => state.windows.find(win => win.placement === 'side')?.id || '');
  useEffect(() => {
    if (phone || leaving.current) return;
    const entry = window.history.state, pane = paneOf(stage), was = paneKey(entry?.nxBeside);
    const windows = getOs().windows, side = windows.find(win => win.placement === 'side') || windows.find(win => win.placement === 'full' && win.id === was);
    const step = { nxPane: pane, nxBeside: paneOf(side?.desc) };
    if (!entry?.nxShellNavigation || entry.nxFresh) keepStep(step);
    else if (paneKey(pane) !== paneKey(entry.nxPane)) pushStep(step);
    else if (side && side.id !== was) pushStep({ ...step, nxOpened: side.id });
    else if (JSON.stringify(step) !== JSON.stringify({ nxPane: entry.nxPane || null, nxBeside: entry.nxBeside || null })) keepStep({ ...step, nxOpened: entry.nxOpened });
  }, [phone, stage, sideKey, route.chat, route.view]);
  /** Close a window. The one you opened last gives way to whatever you came from. */
  const leave = useCallback(id => {
    closing.current = true;
    const entry = window.history.state;
    const opened = (paneKey(getOs().stage) === id && paneKey(entry?.nxPane) === id) || (paneKey(entry?.nxBeside) === id && entry.nxOpened === id);
    if (!pickContext.current.phone && opened && canGoBack()) { leaving.current = id; goBack(); }
    else os.closeWindow(id);
  }, []);
  // The window that closed took the keyboard with it: the page behind it gets it, unless another window has it by then.
  const closing = useRef(false), windowsOpen = useOs(state => state.windows.filter(win => win.placement !== 'bubble').length);
  useEffect(() => { if (closing.current) { closing.current = false; focusPage({ touch: touchScreen() }); } }, [windowsOpen]);
  // An app beside a chat belongs to that chat: it steps aside when you go Home and is back when you reopen the chat.
  const besideChat = useRef(null), lastChat = useRef(route.chat);
  useLayoutEffect(() => {
    const from = lastChat.current; lastChat.current = route.chat;
    if (phone) return;
    const side = getOs().windows.find(win => win.placement === 'side'), kept = besideChat.current;
    if (!route.chat && route.view !== 'new') {
      if (from && side) { besideChat.current = { chat: from, desc: side.desc }; if (side.tabbed) os.parkWindow(side.id); else os.closeWindow(side.id); }
    } else if (kept && kept.chat === route.chat) { besideChat.current = null; if (!side) os.openAt(kept.desc, 'side'); }
  }, [route.chat, route.view, phone]);
  const appsOpen = useOs(state => state.windows.filter(win => win.desc.type === 'app' && win.placement !== 'bubble').map(win => win.desc.app).join(' '));
  const appsSeen = useRef('');
  useEffect(() => {
    const before = appsSeen.current.split(' '); appsSeen.current = appsOpen;
    for (const app of appsOpen.split(' ')) if (app && !before.includes(app)) noteAppOpened(app);
  }, [appsOpen]);

  useEffect(() => { if (route.chat) void openThread(route.chat); }, [route.chat]);
  // Nothing was read while the page was out of sight, so the list is read again at once, and until it answers no
  // working chat is called unreadable (nxLiveWorkModel). In a chat a phone shows no list: that chat is read by itself.
  useEffect(() => {
    const refresh = () => {
      if (document.hidden) pageHidden();
      else void pageShown(!phone ? loadList() : readRoute().chat ? null : loadList({ query: '', fresh: true }));
    };
    document.addEventListener('visibilitychange', refresh);
    return () => document.removeEventListener('visibilitychange', refresh);
  }, [phone]);
  useEffect(() => { setOrchOpen(route.chat ? isOpenFor(route.chat) : false); }, [route.chat]);
  const showOrchestra = useCallback(open => {
    const chat = readRoute().chat;
    setOrchOpen(open);
    if (open) setOrchReveal(count => count + 1);
    if (chat) rememberOpen(chat, open);
  }, []);
  // The plan editor, asked for from a chat (Autopilot, the composer): at the top of that chat. With no chat on screen it
  // opens in "Work on its own".
  const orchSeen = useRef(0);
  useEffect(() => {
    if (!orchRequest || orchRequest.seq <= orchSeen.current) return;
    orchSeen.current = orchRequest.seq;
    if (readRoute().chat) showOrchestra(true);
    else os.showPane("mission", orchRequest.target || "plan");
  }, [orchRequest, showOrchestra]);
  // An older link to the plan editor's own page opens "Work on its own". The app icon's "Activity" is a page of its own on
  // a phone only; on a wide screen it opens as it does from the sidebar.
  useEffect(() => {
    const activity = !phone && route.view === "agents";
    if (route.view !== "orchestra" && !activity) return;
    const next = { chat: route.chat, view: "" };
    writeRoute(next, { replace: true }); setRoute(next);
    if (activity) os.showPane("agents", ""); else os.showPane("mission", "together");
  }, [phone, route.view, route.chat]);
  useEffect(() => { setSheetOpen(false); }, [route.chat]);
  // On a phone the stage opens full screen; on a desktop the chat docks beside it.
  useEffect(() => {
    setChatHidden(Boolean(stage) && (phone || !route.chat || coversWork(stage)));
  }, [stage, phone, route.chat]);
  // The same chat leaves the dock while its bubble mini window is open over the app.
  const bubbleFloating = useOs(state => Boolean(route.chat) && state.bubbleOpen === route.chat);
  const dockHidden = useRef(false);
  useEffect(() => {
    if (bubbleFloating && stage && !phone) { dockHidden.current = true; setChatHidden(true); } else if (!bubbleFloating && dockHidden.current) { dockHidden.current = false; setChatHidden(false); }
  }, [bubbleFloating, stage, phone]);
  useLayoutEffect(() => {
    if (!stage || !chatHidden) return;
    const active = document.activeElement;
    if (active === document.body || rootRef.current?.querySelector(".nx-work-chat")?.contains(active)) {
      focusWhereNext(rootRef.current?.querySelector(".nx-surface.is-main"));
    }
  }, [stage, chatHidden]);

  // The page's name, in the window's title and for a screen reader: the window that covers the chat, else the chat, else
  // the page. A window that only sits beside the chat leaves the chat's name.
  const { suites } = useApps();
  const pageName = route.chat ? 'Chat' : { new: 'New chat', chats: 'Chats', agents: 'Activity', more: 'More' }[route.view] || 'Home';
  const covering = fullDesc || (chatHidden ? stage : null);
  const here = covering ? stageName(covering, suites) : session?.title || pageName;
  const shownChat = (phone ? stage || fullWindow || sideWindow || sheetOpen : covering) ? '' : route.chat || '';
  const shownChatRef = useRef('');
  shownChatRef.current = shownChat;
  useEffect(() => {
    setShownChat(shownChat);
    if (shownChat && !route.searchItem) markSeen(shownChat);
  }, [shownChat, route.searchItem]);
  useEffect(() => { document.title = `${needsCount ? `(${needsCount}) ` : ''}${here} · Neyvia`; }, [here, needsCount]);

  // The pressed leaf or card grows into the chat column (nxMorph).
  const pickContext = useRef({ stage, phone });
  pickContext.current = { stage, phone };
  const select = useCallback((id, hit) => {
    const { stage: current, phone: small } = pickContext.current;
    if (small) rememberPhoneScroll();
    if (!small) phoneReturn.current = null;
    if (small && (!readRoute().chat || current?.kind === 'agents')) phoneReturn.current = { route: { chat: '', view: readRoute().view === 'new' ? '' : readRoute().view }, agents: current?.kind === 'agents' };
    const step = stageAfterPick(current, { phone: small, from: readRoute().chat, to: id });
    if (step === "close") os.closeStage();
    else if (step === "bubble") os.parkWindow(windowKey(current));
    setChatHidden(false); // the chat you picked is the one you see
    const go = () => {
      const next = { chat: id, view: '' };
      writeRoute(next);
      // Selecting the same result twice is a new request. Keep its address out of URLs and saved routes.
      if (typeof hit?.id === 'string' && hit.id && Number.isSafeInteger(hit.seq) && hit.seq >= 0 && hit.seq < Number.MAX_SAFE_INTEGER) {
        next.searchItem = { id: hit.id, seq: hit.seq };
      }
      routeRef.current = next;
      setRoute(next);
    };
    if (id && id !== readRoute().chat) morph(go, ".nx-main .nx-work-chat"); else go();
  }, []);

  const finishSearch = useCallback(hit => {
    setRoute(current => current.searchItem === hit ? { chat: current.chat, view: current.view } : current);
  }, []);

  // A chat started here takes the keyboard from the box that is gone, once its own box is on screen.
  const started = useRef(null); // { id, box }: `box`, the person was already writing in it
  const openStarted = useCallback((id, box = false) => { started.current = { id, box }; select(id); }, [select]);
  useEffect(() => {
    const mine = started.current;
    if (route.chat && mine?.id === route.chat) { started.current = null; focusPage({ touch: !mine.box && touchScreen() }); }
  }, [route.chat]);
  useEffect(() => {
    const adopted = event => {
      const { from, to } = event.detail || {}, shown = Boolean(from && to) && readRoute().chat === from;
      // The first message is sent before the permanent chat id exists. What was picked for this chat moves to it, and so do
      // the words typed for the next message, with their mark when they wait for the turn to end.
      const saved = from && carriedChoice(local.get("choice." + from, null));
      if (to && saved && !local.get("choice." + to, null)) local.set("choice." + to, saved);
      // The box saves a moment after the last key, so while it is on screen its own words are the latest.
      const box = shown && document.querySelector('.nx-main .nx-work-chat .nx-composer textarea');
      const words = from && to && (box ? box.value : local.get("draft." + from, "")), waits = words && queuedFor(from);
      if (words && !local.get("draft." + to, "")) {
        local.set("draft." + to, words); local.set("draft." + from, null);
        if (waits) { keepQueued(to, waits.text); keepQueued(from, null); }
      }
      // You went on to a page meanwhile: it stays, and the chat under it gets its new address.
      if (shown && !shownChatRef.current) { const next = { ...readRoute(), chat: to }; writeRoute(next, { replace: true }); routeRef.current = next; setRoute(next); }
      else if (shown) {
        // The chat is drawn anew under its new id: what had the keyboard in it is gone. At once, not a frame later: a key
        // pressed in between would go to the box whose words were already taken.
        const had = document.activeElement?.closest('.nx-main .nx-work-chat') ? document.activeElement : null;
        flushSync(() => { if (had || started.current?.id === from) openStarted(to, Boolean(had?.matches('textarea'))); else select(to); });
      }
      os.adoptChat?.(from, to);
    };
    window.addEventListener("nx-session-adopted", adopted);
    return () => window.removeEventListener("nx-session-adopted", adopted);
  }, [select, openStarted]);

  const newChat = useCallback((preset = null) => {
    if (pickContext.current.phone) rememberPhoneScroll();
    phoneReturn.current = null;
    os.closeStage();
    setChatHidden(false);
    if (preset?.app) local.set("new.app", preset.app);
    if (preset?.folder) { local.set("new.folder", { path: preset.folder.path, name: preset.folder.name }); local.set("new.folderOnce", { path: preset.folder.path, name: preset.folder.name }); }
    setNewKey(key => key + 1);
    writeRoute({ chat: "", view: "new" });
    routeRef.current = { chat: '', view: 'new' };
    setRoute({ chat: "", view: "new" });
  }, []);
  // "/new" in a chat box asks for a new chat (nxSlashPickers screenCommands).
  useEffect(() => {
    const onNew = () => newChat();
    window.addEventListener("nx:new-chat", onNew);
    return () => window.removeEventListener("nx:new-chat", onNew);
  }, [newChat]);

  const back = useCallback(() => {
    if (pickContext.current.phone && canGoBack()) { goBack(); return; }
    const previous = pickContext.current.phone ? phoneReturn.current : null;
    const next = { chat: '', view: previous?.route.view ?? (pickContext.current.phone ? 'chats' : '') };
    phoneReturn.current = null;
    // A directly opened chat has no in-app predecessor. Replace it so the
    // device Back button cannot return to the chat we just left.
    writeRoute(next, { replace: pickContext.current.phone });
    routeRef.current = next;
    setRoute(next);
    if (previous?.agents) os.showPane('agents', '');
    if (pickContext.current.phone) void loadList({ query: '', fresh: true });
  }, []);

  const goHome = () => { phoneReturn.current = null; os.closeStage(); setChatHidden(false); const next = { chat: '', view: '' }; writeRoute(next); routeRef.current = next; setRoute(next); void loadList({ query: '', fresh: true }); };
  const phoneNavigate = destination => {
    if (destination === 'apps') { os.setLauncher(true, 'apps'); return; }
    rememberPhoneScroll();
    const next = phoneRoute(destination);
    phoneReturn.current = null;
    os.closeStage(); setChatHidden(false);
    if (routeRef.current.chat !== next.chat || routeRef.current.view !== next.view) writeRoute(next, { replace: true });
    routeRef.current = next; setRoute(next);
    if (destination === 'home' || destination === 'chats') void loadList({ query: '', fresh: true });
  };

  // Bus actions that need the shell's own state (voice control, plan 15 T3).
  const handled = useRef(0);
  useEffect(() => {
    if (!shellSignal || shellSignal.seq <= handled.current) return;
    handled.current = shellSignal.seq;
    const { action, payload } = shellSignal;
    if (action === "session.open") select(String(payload.id));
    else if (action === "newchat.open") {
      if (payload.prompt) addToNewDraft(local, String(payload.prompt));
      const app = payload.app === "claude" ? "claude-code" : payload.app;
      newChat({ app, folder: payload.folder?.path ? { path: payload.folder.path, name: payload.folder.name || payload.folder.path } : null });
      if (payload.dictate) setTimeout(() => startDictationIn("new-chat"), 350);
    } else if (action === "composer.send") {
      // Only the box of the chat the command was said in: if Paul moved on meanwhile, nothing is sent.
      const now = readRoute();
      const onScreen = now.chat || "new"; // without a chat, the new-chat box is the one on screen
      const form = document.querySelector(".nx-main .nx-composer");
      const box = form?.querySelector("textarea");
      if (payload.sessionId && String(payload.sessionId) !== onScreen) os.notify({ level: "info", message: "Not sent: a different chat is on screen now." });
      else if (!form || !box?.value.trim()) os.notify({ level: "info", message: "There's nothing in the message box to send." });
      else form.requestSubmit();
    } else if (action === "dictation.start") {
      const kind = payload.target === "notes" ? "notes" : readRoute().chat ? "composer" : "new-chat";
      // The app or chat may still be opening: try for a moment.
      let tries = 0;
      const attempt = () => { if (!startDictationIn(kind) && ++tries < 12) setTimeout(attempt, 150); };
      attempt();
    }
  }, [shellSignal, select, newChat]);

  const sidebarHidden = sidebarShouldHide(viewport, layout.sidebarHidden, sidebarPeek);
  const toggleSidebar = () => {
    if (!phone && viewport < 1180) { setSidebarPeek(sidebarHidden); if (layout.sidebarHidden) os.toggleSidebar(); }
    else os.toggleSidebar();
  };
  const scenes = useOs(state => state.scenes);
  const bubbles = useOs(state => state.bubbles);

  const onAction = useCallback(action => {
    if (action === "refresh") void loadList();
    else if (action === "theme") os.cycleTheme();
    else if (action.startsWith("theme:")) os.setTheme(action.slice(6));
    else if (action === "tour") os.openGuide();
    else runInterfaceAction(action);
  }, []);

  // ---- launcher: what it can search and what its results do (nxShellLauncher) ----
  const floating = bubbles.some(bubble => bubble.id === route.chat);
  // The docked chat can be dragged (or, by keyboard, sent) out of the dock to float; its bubble's Dock button brings it back.
  const docked = Boolean(stage) && !chatHidden && !phone && Boolean(route.chat);
  const { drag: dockDrag, handlers: dockHandlers } = useDockDrag({ sessionId: route.chat, enabled: docked, onFloated: () => setChatHidden(true) });
  const floatOut = useCallback(id => { os.float(id); setChatHidden(true); }, []);
  const dockBubble = useCallback(id => {
    os.unfloat(id);
    if (id !== readRoute().chat) select(id);
    setChatHidden(false);
  }, [select]);
  const toggleChat = useCallback(() => { if (chatHidden && floating) os.unfloat(route.chat); setChatHidden(hidden => !hidden); }, [chatHidden, floating, route.chat]);
  const shellNav = useMemo(() => ({ rows, onOpenChat: select, onNewChat: newChat }), [rows, select, newChat]);
  const projects = useMemo(() => launcherProjects(rows), [rows]);
  const chats = useMemo(() => rows.filter(row => !row.archived).map(row => ({ ...row, path: row.cwd })), [rows]);
  const launcherList = useMemo(() => launcherActions({
    density, theme, arranging, scenes, sidebarHidden, stage, chatId: route.chat, floating, hasPrevious: Boolean(opened[1]),
  }), [density, theme, arranging, scenes, sidebarHidden, stage, route.chat, floating, opened]);

  const onLaunch = useCallback(payload => {
    if (payload.type === "chat") select(payload.id);
    else if (payload.type === "new-chat") { if (payload.prompt) addToNewDraft(local, payload.prompt); newChat({ app: payload.app, folder: payload.folder }); }
    else if (payload.type === "messages") findInMessages.current(payload.query);
    else if (payload.type === "project") {
      if (payload.project.latest) select(payload.project.latest); else newChat({ folder: payload.project });
    } else if (payload.type === "action") {
      const id = payload.id;
      if (runInterfaceAction(id, { chatId: route.chat, floating })) return;
      if (id === "new-chat") newChat();
      else if (id === "home") home.current();
      else if (id === "previous-chat" && opened[1]) select(opened[1]);
    }
  }, [select, newChat, opened, route.chat, floating]);
  const home = useRef(goHome); home.current = goHome;
  // Words inside messages are searched by the list's own search: it is brought on screen with the words in it.
  const findInMessages = useRef(null);
  findInMessages.current = query => {
    if (phone) phoneNavigate('chats'); else if (sidebarHidden) toggleSidebar();
    local.set('side.focusSearch', query);
    requestAnimationFrame(() => window.dispatchEvent(new CustomEvent('nx:focus-search', { detail: { query } })));
  };
  // Alt Left and Right: where you were. Alt Up and Down: the chat above or below, in the order of the list.
  const stepChat = useRef(null);
  stepChat.current = step => {
    const seen = [...(rootRef.current?.querySelectorAll('.nx-side [data-session-id]') || [])].filter(row => row.getClientRects().length).map(row => row.dataset.sessionId);
    const list = seen.length > 1 ? [...new Set(seen)] : [...chats].sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || ''))).map(chat => chat.id);
    if (!list.length) return;
    const index = list.indexOf(readRoute().chat);
    const at = index < 0 ? (step > 0 ? 0 : list.length - 1) : (index + step + list.length) % list.length, id = list[at];
    select(id);
    // Its read starts with the key; once its words are here, the chat the next press opens starts loading.
    void openThread(id).then(() => { if (readRoute().chat === id) preloadChat(list[(at + step + list.length) % list.length]); });
  };
  useEffect(() => {
    const onKey = event => {
      if (event.defaultPrevented || caretKey(event) || getOs().launcher || document.querySelector('[aria-modal=true]')) return;
      if (event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
        const go = { ArrowLeft: goBack, ArrowRight: goForward, ArrowUp: () => stepChat.current(-1), ArrowDown: () => stepChat.current(1) }[event.key];
        if (go) { event.preventDefault(); go(); }
      // A field with words in it keeps Escape for itself; an empty one, or a switch, lets it close the page.
      } else if (event.key === 'Escape' && getOs().stage?.type === 'pane' && !pickContext.current.phone && !event.isComposing && !wordsIn(event.target)
        && !event.target.closest?.('select, [contenteditable], [role=menu], [role=dialog], .xterm')) {
        event.preventDefault(); leave(windowKey(getOs().stage));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [leave]);

  const selectTab = useSteady(tab => { setPanelTab(tab); local.set("panelTab", tab); });
  const openPanelTab = useSteady(tab => { selectTab(tab); setPanelOpen(true); setSheetOpen(true); });
  const closePanel = useSteady(() => {
    if (phone && window.history.state?.nxPhonePanel) window.history.back();
    setSheetOpen(false); setPanelOpen(false); setPanelFull(false); local.set("cardsOpen", false);
  });
  // A header button opens its tab, or closes the panel when that tab is already showing.
  const showPanel = tab => {
    panelOwner.current = session;
    if (tab === "live") setPanelFull(calmPrefs.showScreen === "full");
    // A pane beside the chat (Preview, a browser, an app) hides the chat panel, so a header button such as Idea Atlas
    // showed nothing (19 Nov) and, with the panel saved as open, its first click closed it. A click on a hidden panel
    // opens it, and the pane moves to a bubble (not remembered) so the tab shows; the bubble brings it back.
    const hidden = !phone && getOs().windows.some(win => win.placement === "side" || win.placement === "main" || win.placement === "full");
    const closing = (phone ? sheetOpen : panelOpen && !hidden) && panelTab === tab;
    if (hidden && !closing) for (const win of getOs().windows) if (["side", "main", "full"].includes(win.placement)) os.parkWindow(win.id);
    selectTab(tab);
    if (phone) {
      if (closing) closePanel();
      else {
        const entry = { ...window.history.state, nxShellNavigation: true, nxPhonePanel: tab };
        (sheetOpen ? keepStep : pushStep)(entry);
        setSheetOpen(true);
      }
    }
    else { setPanelOpen(!closing); local.set("cardsOpen", !closing); }
  };

  const miniPanel = useSteady(() => { if (session) setMiniSession(session); closePanel(); });
  const fullPanel = useCallback(() => setPanelFull(value => !value), []);
  const steadyHome = useSteady(goHome), steadyToggle = useSteady(toggleSidebar);
  const plainNewChat = useCallback(() => newChat(), [newChat]);
  const orchestrate = useCallback(() => showOrchestra(true), [showOrchestra]);
  const guest = useGuest(); // another person's account: the message boxes give way to one line that says why
  const newChatBox = useMemo(() => guest ? <OwnerOnly>You can read the chats here. Only the owner of this PC can start one.</OwnerOnly> : <NxNewChat compact onStarted={openStarted} />, [openStarted, guest]);
  const surfaceShell = useMemo(() => ({ session, nav: shellNav, chatDocked: !chatHidden, onToggleChat: toggleChat, leave, onPanelTab: openPanelTab }),
    [session, shellNav, chatHidden, toggleChat, leave, openPanelTab]);
  useEffect(() => {
    if (panelOwner.current?.id && panelOwner.current.id !== route.chat && panelOpen && panelTab === "live") { if (calmPrefs.leaveLive === "mini" && sessions[panelOwner.current.id]?.status === "working") setMiniSession(panelOwner.current); closePanel(); }
  }, [route.chat]);
  useEffect(() => {
    const key = event => {
      if (event.defaultPrevented) return;
      const writing = event.target.closest?.("input, textarea, select, [contenteditable]");
      // Ctrl \ also works from the message box. There, AltGr (Ctrl and Alt together) is how many keyboards type a backslash.
      if ((event.ctrlKey || event.metaKey) && (event.key === "\\" || event.code === "Backslash") && session && !(writing && event.altKey)) { event.preventDefault(); showPanel(panelTab); return; }
      if (writing) return;
      if (event.key.toLowerCase() === "f" && !event.ctrlKey && !event.metaKey && !event.altKey && panelOpen && !stage) { event.preventDefault(); setPanelFull(value => !value); }
      else if (event.key === "Escape" && panelFull) { event.preventDefault(); setPanelFull(false); }
    };
    window.addEventListener("keydown", key); return () => window.removeEventListener("keydown", key);
  }, [panelOpen, panelFull, panelTab, session, stage]);
  const showList = phone ? !route.chat && route.view === 'chats' && !stage : !sidebarHidden;
  const showMain = !phone || !showList;
  // Calm keeps chat + sidebar only; with an app open, the side panel waits unless in Grove.
  const panels = !stage;

  // ---- the movable layout: what wants to show, then what fits (nxLayoutModel) ----
  // A window placed in the side panel shows there whatever the density; otherwise the chat's panel as before.
  const panelWanted = !phone && !fullWindow && (sideWindow || (panels && panelOpen && Boolean(route.chat && session)));
  const canopyWanted = !phone && !stage && arranging && layout.canopy !== "off";
  const defaults = { sidebar: density === "grove" ? 280 : 304, panel: sideWindow ? 480 : 500, canopy: 292, dock: Math.max(440, Math.round((viewport - 276) * 0.54)) };
  const fit = fitLayout(layout, { viewport, present: { sidebar: showList && !phone, panel: panelWanted, canopy: canopyWanted }, defaults });
  const widthStyle = phone ? undefined : Object.fromEntries(Object.entries(WIDTH_VARS).map(([id, name]) => [name, `${fit.widths[id]}px`]));
  // While dragging only the CSS variable moves; the width is saved on release.
  const liveWidth = id => px => rootRef.current?.style.setProperty(WIDTH_VARS[id], `${px}px`);
  const commitWidth = id => px => os.updateLayout(current => setWidth(current, id, px));
  const splitter = (id, side) => (phone ? null : (
    <Splitter id={id} label={REGION_LABELS[id] || "Chat"} side={side} width={fit.widths[id]}
      live={liveWidth(id)} onCommit={commitWidth(id)} onReset={() => os.updateLayout(current => resetWidth(current, id))} />
  ));
  const dockSide = layout.dock === "left" ? "start" : "end";

  const docShown = orchOpen && Boolean(route.chat);
  const conversation = (
    <>
      <Thread sessionId={route.chat} searchItem={route.searchItem} onSearchDone={finishSearch} appName={appName} lead={docShown ? (
        <Suspense fallback={<PaneLoading what="the plan" compact />}><NxOrchestra key={route.chat} inline reveal={orchReveal} scope={route.chat} session={session} request={orchRequest} folders={projects}
          onOpenChat={select} phone={phone} onClose={() => showOrchestra(false)} /></Suspense>
      ) : null} />
      {guest ? <div className="nx-composer-wrap"><OwnerOnly>You can read this chat. Only the owner of this PC can write in it.</OwnerOnly></div>
        : <Composer goalBeside={panelOpen && !stage} sessionId={route.chat} session={session} appName={appName} onOpenChat={select} onOrchestrate={orchestrate} />}
    </>
  );
  const chat = phone && !route.chat && route.view === 'more' ? (
    <NxPhoneMore onAction={onAction} />
  ) : phone && !route.chat && route.view === 'agents' ? null : !route.chat && route.view !== 'new' ? (
    <HomeOverview rows={rows} onOpenChat={select} onNewChat={newChat} phone={phone} composer={newChatBox}
      navigation={null} />
  ) : (route.view === "new" || !route.chat) && guest ? (
    <HomeOverview rows={rows} onOpenChat={select} onNewChat={newChat} phone={phone} composer={newChatBox} navigation={null} />
  ) : route.view === "new" || !route.chat ? (
    <NxNewChat key={newKey} phone={phone} onBack={phone ? back : null} onStarted={openStarted} />
  ) : (
      <SessionFrame session={session || { title: "Loading…" }} onBack={back} phone={phone} panels={panels}
        backLabel={phoneReturn.current?.agents || phoneReturn.current?.route.view === 'agents' ? 'Back to Activity' : phoneReturn.current?.route.view === 'chats' ? 'Back to Chats' : phoneReturn.current?.route.view === 'more' ? 'Back to More' : 'Back to overview'}
        panelOpen={phone ? sheetOpen : panelOpen && !stage && !sideWindow && !fullWindow} panelTab={panelTab} onPanel={showPanel}
        floating={bubbles.some(bubble => bubble.id === route.chat)}
        docked={docked} dragHandlers={dockHandlers} onFloatOut={floatOut}
        orchestra={{ open: docShown, onToggle: () => showOrchestra(!docShown) }}>
        {conversation}
      </SessionFrame>
  );

  // Past the lists, to what fills the screen: the window over the chat, else the page, else a phone's chat list.
  const skipToMain = () => {
    const root = rootRef.current;
    const target = root.querySelector('.nx-surface.is-full:not(.is-leaving) .nx-stage-body') || (stage && chatHidden && root.querySelector('.nx-surface.is-main:not(.is-leaving) .nx-stage-body'))
      || document.getElementById('nx-main') || root.querySelector('.nx-region-sidebar');
    if (target && !target.hasAttribute('tabindex')) target.tabIndex = -1;
    target?.focus();
  };

  const order = id => layout.order.indexOf(id);
  const regions = {
    sidebar: [(
      <Region key="sidebar" id="sidebar" order={order("sidebar")} side={sideOf(layout.order, "sidebar")} landmark={{ role: phone && showList ? "main" : "complementary", label: "Chats" }}
        className={showList ? '' : 'is-parked'}
        splitter={fit.show.sidebar ? splitter("sidebar", sideOf(layout.order, "sidebar")) : null}>
        <Sidebar activeId={route.chat} onSelect={select} onNewChat={plainNewChat} onAction={onAction} onHide={phone ? null : steadyToggle}
          onHome={steadyHome} home={!route.chat && !route.view && !stage} view={route.chat || stage ? "" : route.view} />
      </Region>
    ), !showList && !phone ? (
      // Hidden on a wide screen = the icon rail (T7): chats stay one click away, with hover previews.
      <div key="sidebar-rail" className="nx-region nx-region-rail" data-region="sidebar-rail" style={{ order: order("sidebar") }}
        role="complementary" aria-label="Chats (collapsed)">
        <Rail activeId={route.chat} onSelect={select} onNewChat={plainNewChat} onExpand={steadyToggle} onAction={onAction} onHome={steadyHome} home={!route.chat && !route.view && !stage} view={route.chat || stage ? "" : route.view} />
      </div>
    ) : null],
    main: showMain ? (
      <main key="main" id="nx-main" tabIndex={-1} className="nx-main" aria-label={pageName} data-label="Conversation" style={{ order: order("main") }}
        inert={Boolean(stage && chatHidden)}>
        <div className="nx-ambient" aria-hidden="true"><NxKomorebi /><NxRain /><NxThemeAmbient /></div>
        <div className={`nx-work${stage ? " is-docked" : ""}${stage && chatHidden ? " is-chat-hidden" : ""}${dockDrag ? " is-dragging-out" : ""}`} data-dock={layout.dock}>
          <div className="nx-work-app" inert={!stage}>
            {stage ? <SurfaceSlot name="main" /> : null}
          </div>
          <div className="nx-work-chat" inert={phone ? Boolean(stage || fullWindow || sideWindow || sheetOpen) : Boolean(stage && chatHidden)}>
            {phone && phoneAgentsVisited.current ? <div className="nx-phone-agent-page" hidden={Boolean(route.chat || route.view !== 'agents')} inert={Boolean(route.chat || route.view !== 'agents')}>
              <Suspense fallback={<PaneLoading what="Activity" shape="rows" />}><PhoneAgents key={phoneActivity.current.opened} target={phoneActivity.current.target} onOpenChat={select} /></Suspense>
            </div> : null}
            <SurfaceBoundary key={route.chat || route.view || "home"} name="This page">{chat}</SurfaceBoundary>
            {stage && !chatHidden ? splitter("dock", dockSide) : null}
          </div>
        </div>
      </main>
    ) : null,
    panel: fit.show.panel ? (
      fit.floatPanel ? (
        <div key="panel" className="nx-panel-overlay" data-side={sideOf(layout.order, "panel")}>{sideWindow ? <AppPanel session={session} onTab={openPanelTab} /> : <Panel session={session} tab={panelTab} onTab={selectTab} onClose={closePanel} full={panelFull} onFull={fullPanel} onMini={miniPanel} floating />}</div>
      ) : (
        <Region key="panel" id="panel" order={order("panel")} side={sideOf(layout.order, "panel")} splitter={splitter("panel", sideOf(layout.order, "panel"))}
          landmark={sideWindow ? null : { role: "complementary", label: "Chat panel" }}>
          {sideWindow ? <AppPanel session={session} onTab={openPanelTab} /> : <Panel session={session} tab={panelTab} onTab={selectTab} onClose={closePanel} full={panelFull} onFull={fullPanel} onMini={miniPanel} inRegion />}
        </Region>
      )
    ) : null,
    canopy: fit.show.canopy ? (
      <Region key="canopy" id="canopy" order={order("canopy")} side={sideOf(layout.order, "canopy")} splitter={splitter("canopy", sideOf(layout.order, "canopy"))}
        landmark={{ role: "complementary", label: "Canopy" }}>
        <Suspense fallback={null}><NxCanopy activeId={route.chat} onOpenChat={select} /></Suspense>
      </Region>
    ) : null,
  };

  // Remote control on its own (?view=remote): the same screen and backend state as the pane (plan 15 T19).
  if (route.view === "remote") {
    const params = new URLSearchParams(window.location.search);
    const side = params.get("side") === "host" ? "remote:host" : params.get("connection") ? `remote:${params.get("connection")}` : "remote:use";
    return (
      <div className={`nx nx-root${phone ? " is-phone" : ""}`} data-nx-theme={theme} data-nx-density={density} data-nx-motion={motion === "reduce" ? "reduce" : undefined} data-nx-away={away ? "" : undefined} {...lookProps} {...sun.attrs} style={sun.style}>
        <Suspense fallback={<PaneLoading what="your other PC" shape="frame" />}><NxRemote target={side} standalone /><NxRemoteBanner /></Suspense>
        <NxNotificationBell />
        <NxToasts onOpenChat={select} screen={`${route.view || ""}:${route.chat || ""}`} />
      </div>
    );
  }

  return (
    <LazyMotion features={motionFeatures} strict>
    <MotionConfig reducedMotion={motion === "reduce" ? "always" : "user"} transition={SPRING.settle}>
    <div ref={rootRef} className={`nx nx-root${phone ? " is-phone" : ""}${swipe.x ? " is-swiping" : ""}${swipe.settling ? " is-swipe-settling" : ""}${arranging && !phone ? " is-arranging" : ""}${fullWindow ? " has-full" : ""}${(panelFull || fullWindow) && route.chat ? " has-steer-bar" : ""}${setupOpen ? " has-onboarding" : ""}`}
      data-nx-theme={theme} data-phone-screen={phone ? route.chat ? 'conversation' : route.view || 'home' : undefined}
      onTouchStart={phone && route.chat ? event => {
        clearTimeout(swipeTimer.current);
        setSwipe({ x: 0, settling: false });
        const touch = event.touches[0];
        edgePress.current = sheetOpen || stage || fullWindow || event.touches.length !== 1 || event.target.closest('input, textarea, video, [role="slider"], [role="menu"]') ? null : { x: touch.clientX, y: touch.clientY, href: window.location.href };
      } : undefined}
      onTouchMove={phone && route.chat ? event => {
        const start = edgePress.current;
        if (!start) return;
        const touch = event.touches[0];
        if (event.touches.length !== 1 || Math.abs(touch.clientY - start.y) >= 48 || start.href !== window.location.href) {
          edgePress.current = null; setSwipe({ x: 0, settling: true }); return;
        }
        setSwipe({ x: swipeBackDistance(start, { x: touch.clientX, y: touch.clientY }, viewport), settling: false });
      } : undefined}
      onTouchEnd={phone && route.chat ? event => {
        const start = edgePress.current, touch = event.changedTouches[0];
        edgePress.current = null;
        const complete = start?.href === window.location.href && canSwipeBack(start, { x: touch.clientX, y: touch.clientY });
        setSwipe({ x: complete ? viewport : 0, settling: true });
        if (complete) swipeTimer.current = setTimeout(() => { if (start.href === window.location.href) back(); }, motion === 'reduce' || matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 140);
      } : undefined}
      onTouchCancel={() => { edgePress.current = null; setSwipe({ x: 0, settling: true }); }}
      data-nx-density={density} data-nx-ambient={ambient} data-nx-nightshift={nightShiftRunning ? "running" : undefined} data-nx-motion={motion === "reduce" ? "reduce" : undefined} data-nx-away={away ? "" : undefined} {...lookProps} {...sun.attrs} style={{ ...widthStyle, ...sun.style, '--nx-swipe-x': `${swipe.x}px` }}>
      <NxCloudUiBridge rootRef={rootRef} />
      <NxBackdrop background={lookView.background} imageUrl={lookView.image.url} />
      <a className="nx-skip" href="#nx-main" onClick={event => { event.preventDefault(); skipToMain(); }}>Skip to main content</a>
      <div className={`nx-os${phone && sideWindow ? " has-split" : ""}`} inert={setupOpen} aria-hidden={setupOpen || undefined}>
        {layout.order.map(id => regions[id])}
        {phone && sideWindow ? <NxAppPanel session={session} onTab={openPanelTab} /> : null}
        {phone && route.chat && session ? (
          !sideWindow && sheetOpen ? <SidePanel session={session} tab={panelTab} onTab={selectTab} onClose={closePanel} phone /> : null
        ) : null}
        {arranging && !phone ? <ArrangeBar showing={{ ...fit.show, panel: fit.show.panel && !fit.floatPanel }} /> : null}
        <Toasts onOpenChat={select} screen={`${route.view || ""}:${route.chat || ""}`} />
      </div>
      {phone && !route.chat && !stage && !fullWindow && route.view !== 'new' ? <NxPhoneOverviewNav active={phoneDestination(route)} onNavigate={phoneNavigate} needs={needsCount} /> : null}
      <NxIndicators />
      {(phone ? !showList && (!route.chat || stage) : sidebarHidden) ? <NxNotificationBell /> : null}
      <NxUpdateLanded />
      {miniSession ? <Suspense fallback={null}><NxMiniPanel session={miniSession} place={route.chat || route.view || "home"} onClose={() => setMiniSession(null)} onRestore={() => { select(miniSession.id); setPanelTab("live"); setPanelOpen(true); setMiniSession(null); }} /></Suspense> : null}
      <Bubbles session={session} rows={rows} onOpenChat={select} onDock={stage ? dockBubble : null} phone={phone} />
      <DockDragGhost drag={dockDrag} session={session} />
      <Launcher actions={launcherList} projects={projects} chats={chats} opened={opened} onScreen={stage && chatHidden ? "" : route.chat} phone={phone} onRun={onLaunch} />
      <AfterPaint><NxRemoteBanner />
        <NxOnboarding />
        {guideOpen ? <NxGuide /> : null}
        <NxLiveOffer /></AfterPaint>
      <NxVoice />
      <AnyFieldDictation />
      <NxKeysHelp />
      <NxBrowserPip />
      {/* Every open app and pane, wherever it is placed: beside the chat, side, full screen or a bubble. */}
      <Surfaces phone={phone} shell={surfaceShell} />
    </div>
    </MotionConfig>
    </LazyMotion>
  );
}
