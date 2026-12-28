import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, AppWindow, ArrowLeft, ArrowUpRight, Box, Brain, Bug, Clapperboard, Code2, Columns3, Command, FileSpreadsheet, FileText, FlaskConical, FolderClosed, FolderOpen, Gamepad2, Globe, House, ImageIcon, Layers, Lightbulb, ListChecks, LogOut, MessageSquarePlus, Monitor, MoonStar, Mountain, NotebookPen, PenLine, Plug, Puzzle, Rotate3d, ScrollText, Search, Settings2, ShieldCheck, Sigma, Smartphone, TextSearch, TrendingUp, ChartColumn, LayoutGrid, Wrench } from "lucide-react";

import "./nxLauncher.css";
import { Button, CloseButton, Icon, shortTime, useFocusTrap } from "./nxPrimitives.jsx";
import { getOs, os, useOs } from "./nxOsStore.js";
import { focusWhereNext } from "./nxStageFocus.js";
import { SHELL_APPS, askOwnerApps, useApps } from "./nxApps.js";
import { useAppUse } from "./nxAppUse.js";
import { isDesktopApp } from "./nxApi.js";
import { launcherGroups, offeredApps, searchLauncher } from "./nxLauncherModel.js";
import { chatState, findPlaces, lastChats, mostUsedApps } from "./nxSwitcherModel.js";
import { understandCommand } from "./nxCommandModel.js";
import { settingsForSwitcher } from "./nxSettingsIndex.js";
import { openSetting } from "./nxSettingsOpen.js";
import { SETTING_ICONS } from "./NxSettingsFind.jsx";
import { MicButton, useDictation } from "./NxDictation.jsx";
import { setUpSpeech } from "./nxSpeechSetup.js";
import { onHandedCommand, takeHandedCommand } from "./nxCommandHandoff.js";
import { openFromUi } from "./nxOutputsApi.js";
import { preloadChat } from "./nxWarmChat.js";
import { ProviderMark } from "./ProviderMark.jsx";
import { markFor } from "./NxSidebarParts.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { folderWords } from "./nxFolderWords.js";

const NxConnections = lazy(() => import("./NxConnections.jsx"));

// The one switcher. Ctrl K (or Ctrl Space, or Ctrl `) opens it on the last chats with the previous one already chosen,
// so Ctrl K, Enter goes back; typing finds chats, apps, screens and settings in one list (nxSwitcherModel). Keep Ctrl
// held and press again to walk down the chats; letting go opens the one you stopped on. "All apps" (also where Apps in
// the sidebar leads) lists every app with a line on what it does.

// A click opens the app on the same frame: the switcher closes and the app shows its own loading state at once. A ready
// app is also announced through the backend's app.open (the model's own path), whose answer lands on the window already
// open. On a busy PC that answer took 8 s, and the switcher sat open with no sign the click was heard.
const openTile = (app, suite) => {
  if (!suite) { os.openApp(app, "", null); return; }
  os.openApp(app, suite);
  void openFromUi(app, { suite, local: () => {} });
};

const APP_ICONS = {
  browser: Globe, pdf: FileText, notes: NotebookPen, files: FolderOpen, "scroll-generator": ScrollText, "doc-editor": PenLine, latex: Sigma, spreadsheets: FileSpreadsheet,
  unity: Box, roblox: Layers, godot: Gamepad2, "asset-checks": Mountain, "3d-studio": Rotate3d, awareness: FlaskConical,
  "image-studio": ImageIcon, "mobile-studio": Smartphone, video: Clapperboard, visualization: ChartColumn, quiz: ListChecks,
  decompile: Code2, "hill-climb": TrendingUp, modding: Puzzle, security: ShieldCheck,
};
const SCREEN_ICONS = { home: House, agents: Activity, nightshift: MoonStar, missions: MoonStar, usage: ChartColumn, connections: Plug, browser: Globe, settings: Settings2, "new-chat": MessageSquarePlus, "sign-out": LogOut };
const SETTINGS = settingsForSwitcher();
const KIND_ICONS = { Action: Command, Project: FolderClosed, Setting: Settings2, Connection: Plug };
const BROWSER = { id: "browser", name: "Browser", description: "Websites, in your tabs and your agents' tabs.", status: "ready", suite: "" };
// In a browser or on a phone no page can be drawn: the list only shows the tabs, and says so before it is opened.
const BROWSER_HERE = isDesktopApp() ? BROWSER : { ...BROWSER, description: "See your tabs. Pages open in the Neyvia desktop app." };
const STUDIO_3D = { id: "3d-studio", name: "3D Studio", description: "Build a small 3D scene here and look around in it.", words: "scene babylon mesh model webgl", status: "ready", suite: "" };
// Neyvia's own screens that open like an app. Typing already finds them as screens, so they only join the full list.
const OWN = { id: "own", name: "Neyvia and your agents", apps: SHELL_APPS.map(app => ({ ...app, suite: "" })) };
const OWN_ICONS = { memory: Brain, sessions: Columns3, "idea-atlas": Lightbulb, "agent-view": Monitor, "tool-friction": Wrench };

// An "App" row is an app of the shelf, or one of the shell's own screens that reads as an app (Memory, Lab, Library): that one has no `app`.
const iconOf = row => {
  if (row.app) return APP_ICONS[row.app.id] || OWN_ICONS[row.app.id] || Bug;
  if (row.payload.type === "action") { const id = row.payload.id.replace(/^tool-app:/, ""); return SCREEN_ICONS[id] || APP_ICONS[id] || KIND_ICONS[row.kind] || AppWindow; }
  return row.icon || SETTING_ICONS[row.setting?.icon] || KIND_ICONS[row.kind] || AppWindow;
};

/** The mic in the search box: Neyvia's own dictation (phonon2 over HTTP), and Ctrl+Shift+Space while the box has focus. */
function CommandMic({ boxRef, onWords, onLive }) {
  const dictation = useDictation({ containerRef: boxRef, kind: "launcher", onText: text => onWords(text) });
  const { state, live } = dictation;
  const talking = ["starting", "listening", "finishing"].includes(state.status);
  const words = live ? `${live.stable}${live.stable && live.provisional ? " " : ""}${live.provisional}` : "";
  const note = state.status === "error" ? state.message : talking ? words || state.message || "Listening…" : "";
  useEffect(() => { onLive(note ? { text: note, error: state.status === "error", talking, setUp: Boolean(state.setUp) } : null); }, [note, state.status, state.setUp, talking, onLive]);
  useEffect(() => () => onLive(null), [onLive]);
  return <MicButton dictation={dictation} size={32} />;
}

/** A command run right here: one connection card (and its key field), or every connection. */
function HerePanel({ panel, onBack, onClose }) {
  const title = panel.type === "connections" ? "Connections" : panel.title;
  return (
    <div className="nx-launcher-here" role="region" aria-label={title}>
      <div className="nx-launcher-here-bar">
        <button type="button" className="nx-launcher-back" aria-label="Back to the results" onClick={onBack}><Icon as={ArrowLeft} size={16} /></button>
        <strong>{title}</strong>
        <span className="nx-head-spacer" />
        <Button size="sm" variant="ghost" icon={ArrowUpRight} onClick={() => { onClose(); os.showPane("runtime", ""); }}>Open Connections</Button>
      </div>
      <div className="nx-launcher-here-body">
        <Suspense fallback={<PaneLoading what="Connections" shape="rows" compact />}>
          {panel.type === "connections" ? <NxConnections /> : <NxConnections focus={{ card: panel.card, verb: panel.verb, keys: panel.keys || false }} />}
        </Suspense>
      </div>
    </div>
  );
}

/** The end of a chat's line: "Working" and "Needs you" in their colour, else when it last moved. */
function ChatEnd({ chat }) {
  const state = chatState(chat);
  return <span className="nx-go-end" data-state={state === "Working" ? "working" : state ? "needs" : undefined}>{state || shortTime(Date.parse(chat.updated_at))}</span>;
}

/** The nearest row in the direction of an arrow key, by where the rows are drawn (two columns, and a grid inside one). */
function nextInDirection(options, from, key) {
  const here = options[from]?.getBoundingClientRect();
  if (!here) return 0;
  const x = here.left + here.width / 2, y = here.top + here.height / 2;
  let best = from, far = Infinity;
  options.forEach((option, index) => {
    if (index === from) return;
    const box = option.getBoundingClientRect();
    const dx = box.left + box.width / 2 - x, dy = box.top + box.height / 2 - y;
    const sideways = key === "ArrowLeft" || key === "ArrowRight";
    if (key === "ArrowDown" ? dy < 8 : key === "ArrowUp" ? dy > -8 : key === "ArrowRight" ? box.left < here.right - 8 : box.right > here.left + 8) return;
    const distance = sideways ? Math.abs(dx) + 3 * Math.abs(dy) : Math.abs(dy) + 4 * Math.max(0, Math.abs(dx) - Math.min(box.width, here.width) / 2);
    if (distance < far) { far = distance; best = index; }
  });
  return best;
}

const MOST_CHATS = 10, MOST_APPS = 6;

/**
 * `chats` are the sidebar's rows, `opened` the chats you had open (newest first), `onScreen` the one you are looking at.
 * `demo` ({ query, cursor }) shows a scripted, look-only switcher (the tour): always open, no keys or focus.
 */
export function NxLauncher({ actions, projects, chats, opened = [], onScreen = "", phone = false, onRun, demo = null }) {
  const shown = useOs(state => state.launcher);
  const askedQuery = useOs(state => state.launcherQuery);
  const at = useOs(state => state.launcherAt);
  const open = demo ? true : shown;
  const { suites: registry, owned, source, error: registryError } = useApps();
  const used = useAppUse();
  // An app with no screen yet is left out: a tile that cannot be opened does nothing.
  const suites = useMemo(() => offeredApps(registry, owned), [registry, owned]);
  useEffect(() => { if (open && !demo) askOwnerApps(); }, [open, demo]);
  const groups = useMemo(() => launcherGroups(suites, [STUDIO_3D]).map((group, index) => (index ? group : { ...group, apps: [BROWSER_HERE, ...group.apps.filter(app => app.id !== "browser")] })), [suites]);
  const apps = useMemo(() => groups.flatMap(group => group.apps), [groups]);
  const [ownQuery, setQuery] = useState("");
  const [ownCursor, setCursor] = useState(0);
  const [view, setView] = useState(null); // "apps": the full list; "": the opening view; null: wherever it was opened at
  const query = demo ? demo.query || "" : ownQuery;
  const cursor = demo ? demo.cursor || 0 : ownCursor;
  const typed = query.trim();
  const input = useRef(null);
  const body = useRef(null);
  const dialog = useRef(null);
  useFocusTrap(dialog, open && !demo);
  const [panel, setPanel] = useState(null); // a connection handled right here
  const [live, setLive] = useState(null); // words while dictating, or a dictation error
  const taps = useRef(0); // presses while Ctrl is held
  const fromMouse = useRef(false);

  const recent = useMemo(() => (open ? lastChats(chats, opened, onScreen, MOST_CHATS) : []), [open, chats, opened, onScreen]);
  const listing = !demo && (view ?? at) === "apps";
  const most = useMemo(() => mostUsedApps(apps, used, { most: MOST_APPS }), [apps, used]);
  const sources = useMemo(() => ({ suites, actions, projects, chats }), [suites, actions, projects, chats]);

  const rows = useMemo(() => {
    if (!open || !typed) return [];
    const commands = [];
    const understood = understandCommand(typed, { ...sources, connections: [] });
    // "connect OpenCode Go", "renew my key": done right here. A bare name ("codex") is more likely a chat, so it waits its turn.
    if (understood.verb && !["open", "setting"].includes(understood.verb)) {
      for (const intent of understood.intents) if (["connection", "connections"].includes(intent.payload.type)) commands.push({ key: intent.key, kind: "Connection", title: intent.title, sub: intent.subtitle, payload: intent.payload });
    }
    for (const row of searchLauncher(typed, { projects }, 6)) if (row.payload.type === "new-chat") commands.push({ key: row.key, kind: "Action", title: row.title, sub: row.subtitle, disabled: row.disabled, icon: MessageSquarePlus, payload: row.payload });
    const found = findPlaces(typed, { chats, apps, actions, projects, settings: SETTINGS, opened, used }, { limit: 10 });
    const leaving = found.filter(row => row.destructive);
    const more = typed.length < 3 ? [] : [
      { key: "ask", kind: "", title: `Ask “${typed}” in a new chat`, icon: MessageSquarePlus, payload: { type: "new-chat", prompt: typed } },
      { key: "messages", kind: "", title: `Search messages for “${typed}”`, icon: TextSearch, payload: { type: "messages", query: typed } },
    ];
    return [...commands, ...found.filter(row => !row.destructive), ...more, ...leaving];
  }, [open, typed, sources, chats, apps, actions, projects, opened, used]);

  // What the cursor walks over before anything is typed: the chats, the apps used most, the way to all of them; or all of them.
  const everyGroup = useMemo(() => [...groups, OWN], [groups]);
  const home = useMemo(() => {
    const row = app => ({ key: `app:${app.id}`, app, payload: { type: "app", app: app.id, suite: app.suite } });
    return listing ? everyGroup.flatMap(group => group.apps).map(row)
      : [...recent.map(chat => ({ key: `chat:${chat.id}`, chat, payload: { type: "chat", id: chat.id } })), ...most.map(row), { key: "all", payload: { type: "all-apps" } }];
  }, [listing, everyGroup, recent, most]);
  const items = typed ? rows : home;

  useEffect(() => { fromMouse.current = false; setCursor(0); body.current?.scrollTo?.(0, 0); }, [typed, open, listing]);
  // The row the cursor stands on stays in sight, and a chat it rests on starts loading before Enter.
  const current = items[Math.min(cursor, items.length - 1)];
  useEffect(() => {
    if (!open || demo) return undefined;
    if (!fromMouse.current && !(phone && !typed)) body.current?.querySelector("[role=option][aria-selected=true]")?.scrollIntoView({ block: "nearest" });
    preloadChat(current?.payload.type === "chat" ? current.payload.id : "");
    return () => preloadChat("");
  }, [open, demo, current?.key]); // eslint-disable-line react-hooks/exhaustive-deps

  const close = useCallback(() => { if (!demo) os.setLauncher(false); }, [demo]);
  const run = row => {
    if (!row || row.disabled || demo) return;
    const payload = row.payload;
    if (payload.type === "connection") { setPanel({ ...payload, title: row.title }); return; }
    if (payload.type === "connections") { setPanel({ type: "connections" }); return; }
    if (payload.type === "chats") { setQuery(""); return; }
    if (payload.type === "all-apps") { setView("apps"); input.current?.focus(); return; }
    if (payload.type === "launch") { run({ payload: payload.result }); return; }
    if (payload.type === "app") { openTile(payload.app, payload.suite); return; }
    close();
    if (payload.type === "setting") openSetting(payload.id); else onRun(payload);
  };
  const latest = useRef({});
  latest.current = { run, sources, current, recent, open };

  useEffect(() => {
    if (demo) return undefined;
    const onKey = event => {
      const ctrl = event.ctrlKey || event.metaKey;
      if (!ctrl || event.altKey) return;
      const back = event.code === "Backquote";
      // Ctrl+Shift+Space is dictation and Ctrl+Alt+Space is voice control: neither belongs here.
      const asked = back || !event.shiftKey && (event.key.toLowerCase() === "k" || event.code === "Space" || event.key === " ");
      if (!asked || event.defaultPrevented && !back) return;
      event.preventDefault();
      if (event.repeat) return;
      taps.current += 1;
      if (!latest.current.open) { if (back) taps.current = 2; os.setLauncher(true); return; }
      setQuery(""); setPanel(null); setView("");
      const count = latest.current.recent.length;
      fromMouse.current = false;
      if (count) setCursor(index => (index >= count ? 0 : (index + (event.shiftKey ? -1 : 1) + count) % count));
    };
    // Pressed more than once in one hold, like switching windows: letting go of Ctrl opens the chat it stopped on.
    const onUp = event => {
      if (event.key !== "Control" && event.key !== "Meta") return;
      const walked = taps.current >= 2;
      taps.current = 0;
      if (walked && latest.current.open && latest.current.current?.payload.type === "chat") latest.current.run(latest.current.current);
    };
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("keyup", onUp, true);
    return () => { window.removeEventListener("keydown", onKey, true); window.removeEventListener("keyup", onUp, true); };
  }, [demo]);

  useEffect(() => {
    if (demo) return undefined;
    if (!open) { setQuery(""); setPanel(null); setView(null); return undefined; }
    if (askedQuery) setQuery(askedQuery);
    const previous = document.activeElement, stageBefore = getOs().stage;
    input.current?.focus({ preventScroll: true });
    // An app opened from here gets the keyboard where its work starts; anything else gives it back where it was.
    return () => {
      if (document.activeElement !== document.body && document.activeElement) return;
      const opened = getOs().stage !== stageBefore ? document.querySelector(".nx-root .nx-surface.is-main") : null;
      if (opened?.querySelector(".nx-stage-body")) requestAnimationFrame(() => focusWhereNext(opened));
      else if (!previous || previous === document.body) requestAnimationFrame(() => focusWhereNext(document.getElementById("nx-main"))); // a page of the shell
      else previous.focus?.({ preventScroll: true });
    };
  }, [open, demo, askedQuery]);

  // Dictation's words land in the box; a clear reading runs at once (as if Enter was pressed), an unclear one waits for a pick.
  const onWords = useCallback(text => {
    const words = String(text || "").trim();
    if (!words) return;
    setQuery(words);
    setPanel(null);
    const reading = understandCommand(words, { ...latest.current.sources, connections: [] });
    if (reading.confident) latest.current.run(reading.intents[0]);
  }, []);
  // Voice control's unknown words arrive here too (nxCommandHandoff), read the same way as dictation.
  useEffect(() => {
    if (demo) return undefined;
    const take = () => { const words = takeHandedCommand(); if (words) onWords(words); };
    if (open) take();
    return onHandedCommand(() => requestAnimationFrame(take));
  }, [open, demo, onWords]);

  if (!open) return null;
  const back = () => { setPanel(null); requestAnimationFrame(() => input.current?.focus()); };

  const onKeyDown = event => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      if (panel) back(); else if (query) setQuery(""); else if (view === "apps") setView(""); else close();
      return;
    }
    if (panel || event.ctrlKey && event.key !== "Enter") return;
    const arrow = ["ArrowDown", "ArrowUp"].includes(event.key) || !query && ["ArrowLeft", "ArrowRight"].includes(event.key);
    if (arrow && items.length) {
      event.preventDefault();
      fromMouse.current = false;
      if (typed) setCursor(index => (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length);
      else setCursor(index => nextInDirection([...(body.current?.querySelectorAll("[role=option]") || [])], index, event.key));
    } else if (event.key === "Enter" && !event.target.closest?.("button")) {
      event.preventDefault();
      run(current);
    }
  };

  const option = (index, className, label, children, extra = {}) => (
    <div role="option" id={`nx-launch-${index}`} key={items[index]?.key || index} aria-selected={index === cursor} aria-label={label}
      className={`${className}${index === cursor ? " is-on" : ""}`}
      onMouseMove={() => { if (index !== cursor) { fromMouse.current = true; setCursor(index); } }} onClick={() => run(items[index])} {...extra}>{children}</div>
  );
  const chatRow = (chat, index) => option(index, "nx-go-row", undefined, <>
    <span className="nx-go-mark"><ProviderMark id={markFor(chat)} size={16} /></span>
    <span className="nx-go-name">{chat.title || "Untitled chat"}</span>
    <ChatEnd chat={chat} />
  </>, { "data-chat": chat.id, title: folderWords(chat.project, chat.path) || undefined });
  const appRow = (app, index) => option(index, "nx-go-row", undefined, <>
    <span className="nx-go-mark"><Icon as={APP_ICONS[app.id] || AppWindow} size={16} /></span>
    <span className="nx-go-name">{app.name}</span>
  </>, { "data-app": app.id, title: app.description || undefined });
  const appLine = (app, index) => option(index, "nx-go-row is-app", undefined, <>
    <span className="nx-go-mark"><Icon as={iconOf({ app })} size={16} /></span>
    <span className="nx-go-text"><span>{app.name}</span><small>{app.description}</small></span>
  </>, { "data-app": app.id });

  let index = listing ? -1 : recent.length - 1;
  return (
    <div className="nx-launcher-scrim" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
      <div ref={dialog} role="dialog" aria-modal="true" aria-label="Go to a chat, app or setting" data-nx-tour="launcher" className="nx-launcher" onKeyDown={onKeyDown}>
        <header className="nx-launcher-head">
          {listing && !typed && !panel ? <button type="button" className="nx-launcher-back" aria-label="Back to last chats" onClick={() => { setView(""); input.current?.focus(); }}><Icon as={ArrowLeft} size={16} /></button>
            : <Icon as={Search} size={16} className="nx-launcher-glass" />}
          <input ref={input} value={query} onChange={event => { setQuery(event.target.value); if (panel) setPanel(null); }}
            placeholder="Go to a chat, app or setting" aria-label="Search" role="combobox" aria-expanded="true" autoComplete="off" spellCheck="false"
            aria-controls={typed ? "nx-launch-results" : "nx-launch-home"} aria-activedescendant={!panel && current ? `nx-launch-${cursor}` : undefined} />
          {demo ? null : <CommandMic boxRef={dialog} onWords={onWords} onLive={setLive} />}
          <CloseButton label="Close (Esc)" onClick={close} />
        </header>
        {live ? <div className={`nx-launcher-live${live.error ? " is-error" : ""}`} role="status" aria-live="polite">{live.text}{live.setUp ? <Button size="sm" variant="outline" onClick={() => { close(); void setUpSpeech(); }}>Set up speech</Button> : null}</div> : null}

        <div className="nx-launcher-body nx-scroll" ref={body}>
          {panel ? <HerePanel panel={panel} onBack={back} onClose={close} /> : typed ? (
            <div role="listbox" id="nx-launch-results" aria-label="Results" className="nx-results">
              {rows.map((row, at) => option(at, `nx-go-row nx-result${row.destructive ? " is-destructive" : ""}${row.disabled ? " is-disabled" : ""}`, undefined, <>
                <span className="nx-go-mark">{row.chat ? <ProviderMark id={markFor(row.chat)} size={16} /> : <Icon as={iconOf(row)} size={16} />}</span>
                <span className="nx-go-name nx-result-title">{row.title}</span>
                {row.sub ? <span className="nx-result-sub">{row.chat ? folderWords(row.sub, row.chat.path) : row.sub}</span> : null}
                {row.chat ? <ChatEnd chat={row.chat} /> : <span className="nx-go-end">{row.kind}</span>}
              </>, { "aria-disabled": row.disabled || undefined }))}
              {rows.length ? null : <p className="nx-launcher-empty">Nothing found for “{typed}”.</p>}
            </div>
          ) : listing ? (
            <div className="nx-launcher-all" role="listbox" id="nx-launch-home" aria-label="All apps" data-nx-tour="apps">
              {everyGroup.map(group => (
                <div key={group.id} className="nx-go-group" role="group" aria-label={group.name}>
                  <h3>{group.name}</h3>
                  <div>{group.apps.map(app => appLine(app, (index += 1)))}</div>
                </div>
              ))}
              {source === "plan" && registryError ? <p className="nx-launcher-note" role="status">Neyvia could not check which of these apps are ready.</p> : null}
            </div>
          ) : (
            <div className="nx-launcher-home" role="listbox" id="nx-launch-home" aria-label="Last chats and apps">
              <section className="nx-go-chats" role="group" aria-label="Last chats">
                <h3>Last chats</h3>
                {recent.length ? recent.map((chat, at) => chatRow(chat, at)) : <p className="nx-launcher-empty">Your chats will be here.</p>}
              </section>
              <section className="nx-go-apps" role="group" aria-label="Apps" data-nx-tour="apps">
                <h3>{Object.keys(used).length ? "Apps you use most" : "Apps to start with"}</h3>
                {most.map(app => appRow(app, (index += 1)))}
                {option((index += 1), "nx-go-row", undefined, <><span className="nx-go-mark"><Icon as={LayoutGrid} size={16} /></span><span className="nx-go-name">All apps</span></>)}
              </section>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
