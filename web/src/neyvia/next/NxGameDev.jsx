import { DisclosureSummary } from "./NxDisclosure.jsx";
import { GamePlan, buildMessage, gameLine, useGames } from "./NxGameShelf.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { NxGameInspection } from "./NxGameInspection.jsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Copy, ExternalLink, FileCheck2, FileCode2, Gamepad2, Hammer, Play, RefreshCw, ScrollText, SlidersHorizontal, CircleStop, TriangleAlert, Wrench } from "lucide-react";

import "./nxGameDev.css";
import { useReceipts } from "./useGameDevReceipts.js";
import { ModPackCard } from "./NxGameModPack.jsx";
import { GameFolderLine, GamePathField } from "./NxGameFolder.jsx";
import { RobloxDesk, UnityDesk } from "./NxEngineDesks.jsx";
import { reportAppState } from "./nxBus.js";
import { backendBase, callNx } from "./nxApi.js";
import { Button, CloseButton, Icon, IconButton, StatusDot, local, useTick } from "./nxPrimitives.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { sendToChat } from "./nxDocsApi.js";
import { when } from "./nxWhen.js";
import { pageAddress } from "./nxPageAddress.js";
import { openPageTab } from "./NxPageAddress.jsx";
import { needsServiceFetch } from "./nxServiceAuth.js";
import { os } from "./nxOsStore.js";
import { useShownTheme } from "./nxSun.js";
import { THEME_SCHEME } from "./nxThemeRegistry.js";
import { ACTION_WORDS, ENGINE_TABS, actionFields, buildArgs, friendlyError, initialValues, isDone, folderName, keepSelection, latestTree, receiptState, sessionLabel, sessionState, shortPath, sortSessions, tabForStage, visibleFields } from "./nxGameDevModel.js";

// Game Studio (07 §8, T12): your games, your projects and the editors on the left, the open one beside them, with what
// state it is in and its next step first. Every button calls the same gamedev_*_command the model reaches through
// neyvia.gamedev.*, against the exact editor session that is picked.

const NO_FORM = new Set(["run", "stop", "console", "reload", "inspect"]);
const seenAt = value => (value ? new Date(Number(value) * 1000).toISOString() : "");
const pretty = value => { try { return JSON.stringify(value, null, 2); } catch { return String(value); } };
const copy = text => navigator.clipboard?.writeText(text).then(() => os.notify({ level: "info", message: "Copied" }), () => {});

// ------------------------------------------------------------ receipts

// ------------------------------------------------------------ app

// What the window is called, so a problem names the app that was opened.
const APP_NAMES = { godot: "Godot", unity: "Unity", roblox: "Roblox", "asset-checks": "Asset checks", playtest: "Playtest runner", "3d-studio": "3D Studio" };

export function NxGameDev({ app, target, session = null, nav = null, onShowChat = null }) {
  const [tab, setTab] = useState(() => tabForStage(app, target));
  const games = useGames();
  const [planId, setPlanId] = useState(null);
  const [part, setPart] = useState("check"); // which file tool is open: "check" | "mod"
  const [showing, setShowing] = useState("work");
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState(() => local.get("gamedev.picked", {}));
  const [babylonSeen, setBabylonSeen] = useState(tab === "babylon");
  const receipts = useReceipts();
  useEffect(() => { reportAppState("game-dev", { tab, picked }); }, [tab, picked]);

  useEffect(() => { setTab(tabForStage(app, target)); }, [app, target]);
  useEffect(() => { if (tab === "babylon") setBabylonSeen(true); }, [tab]);

  const seen = useRef("");
  const refresh = useCallback(async () => {
    try {
      // Polled every 2.5 s: the same answer again must not re-render every editor tab.
      const next = await callNx("gamedev_status_command", {});
      const text = JSON.stringify(next);
      if (text !== seen.current) { seen.current = text; setStatus(next); }
      setError("");
    } catch (failure) {
      setError(failure?.message || "Game Dev couldn't read the editors.");
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, 2500);
    return () => clearInterval(timer);
  }, [refresh]);

  const engines = useMemo(() => Object.fromEntries((status?.engines || []).map(row => [row.engine, row])), [status]);
  const sessionsFor = useCallback(engine => sortSessions((status?.sessions || []).filter(row => row.engine === engine)), [status]);

  // The picked session per editor only changes when Paul picks (keepSelection never swaps it).
  useEffect(() => {
    if (!status) return;
    setPicked(current => {
      let changed = false;
      const next = { ...current };
      for (const tabInfo of ENGINE_TABS) {
        if (tabInfo.id === "assets") continue;
        const kept = keepSelection(current[tabInfo.id] || "", sessionsFor(tabInfo.id));
        if (kept !== (current[tabInfo.id] || "")) { next[tabInfo.id] = kept; changed = true; }
      }
      if (changed) local.set("gamedev.picked", next);
      return changed ? next : current;
    });
  }, [status, sessionsFor]);

  const pick = (engine, sessionId) => setPicked(current => {
    const next = { ...current, [engine]: sessionId };
    local.set("gamedev.picked", next);
    return next;
  });

  // Unity and Roblox read their own projects (nxDeskApi): they open at once and do not wait on the editors' status.
  const ownDesk = !planId && (tab === "unity" || tab === "roblox");
  const name = APP_NAMES[app] || "Game Studio";
  if (!status && !error && !ownDesk) return <PaneLoading what={name} shape="rows" onRetry={refresh} />;
  if (!status && !ownDesk) return <Empty icon={TriangleAlert} title={`${name} can't reach this PC`} line={<ErrorNotice error={error} />} action={<Button variant="outline" onClick={refresh}>Try again</Button>} />;

  const meta = ENGINE_TABS.find(row => row.id === tab) || ENGINE_TABS[0];
  const plan = planId ? games?.find(game => game.atlas === planId) : null;
  const go = (id, piece = "check") => { setPlanId(null); setTab(id); setPart(piece); setShowing("work"); };
  const own = tab === "unity" || tab === "roblox"; // these two have a list of projects of their own
  const openSession = own || tab === "babylon" ? null : sessionsFor(tab).find(row => row.sessionId === picked[tab]);
  const openName = openSession ? folderName(openSession.projectPath) || sessionLabel(openSession) : "";
  const on = id => !plan && !own && tab === id && !openName; // an open editor is the marked row, not the tool it runs in
  const others = <>
    {games?.length ? <Section title="Your games">
      {games.map(game => <Row key={game.atlas} title={game.title} line={gameLine(game)} current={plan === game} onOpen={() => { setPlanId(game.atlas); setShowing("work"); }} />)}
    </Section> : null}
    <Section title={own && !plan ? "Other tools" : "Tools"}>
      {ENGINE_TABS.filter(row => row.id !== "assets" && (plan || !own || row.id !== tab)).map(row => <Row key={row.id} title={row.name} line={toolLine(row, engines[row.id])} current={on(row.id)} onOpen={() => go(row.id)} />)}
      <Row title="Check a 3D file" line="Is this .glb safe to load in an engine?" current={on("assets") && part === "check"} onOpen={() => go("assets")} />
      <Row title="Pack a mod" line="A .zip of the files you pick" current={on("assets") && part === "mod"} onOpen={() => go("assets", "mod")} />
    </Section>
  </>;
  const frame = { showing, onBack: () => setShowing("list"), backLabel: "Show your games and tools", listLabel: "Your games and tools", actionOn: "work" };
  const stale = error ? <p className="nx-desk-needs" role="status">Showing the last answer. {<ErrorNotice error={error} />}</p> : null;
  const bridge = engine => !status ? null : (
    <Fold label="Work step by step in an open editor" open={sessionsFor(engine).some(row => row.status === "connected")}>
      <EngineBody meta={ENGINE_TABS.find(row => row.id === engine)} engine={engines[engine]} sessions={sessionsFor(engine)} picked={picked[engine]} onPick={id => pick(engine, id)} receipts={receipts} onChanged={refresh} list />
    </Fold>
  );
  const start = () => {
    const where = sendToChat(buildMessage(plan), { session, onNewChat: nav?.onNewChat, onShowChat, local, request: true });
    os.notify({ level: "success", message: where === "chat" ? "It is in your chat's message box. Send it when you are ready." : "It is in a new chat's message box. Send it when you are ready." });
  };

  return <>
    {babylonSeen ? <Scene3D hidden={Boolean(plan) || tab !== "babylon"} frame={frame} list={others} status={status}
      side={<EngineBody meta={ENGINE_TABS[0]} engine={engines.babylon} sessions={sessionsFor("babylon")} picked={picked.babylon} onPick={id => pick("babylon", id)} receipts={receipts} onChanged={refresh} list />} /> : null}
    {plan ? (
      <AppFrame className="nx-gd" label="Game Studio" {...frame} list={others} title={plan.title} status={plan.playable ? "playable now" : null}
        action={<Button variant="primary" icon={Hammer} onClick={start}>Build the next piece</Button>}>
        <GamePlan game={plan} sessionId={session?.id} />
      </AppFrame>
    ) : tab === "unity" ? <UnityDesk session={session} nav={nav} onShowChat={onShowChat} others={others} bridge={bridge("unity")} />
      : tab === "roblox" ? <RobloxDesk session={session} nav={nav} onShowChat={onShowChat} others={others} bridge={bridge("roblox")} />
        : tab === "assets" ? (
          <AppFrame className="nx-gd" label="Game Studio" {...frame} list={others} title={part === "mod" ? "Pack a mod" : "Check a 3D file"}>
            <div className="nx-desk-page">{stale}{part === "mod" ? <ModPackCard /> : <AssetCheck />}</div>
          </AppFrame>
        ) : tab !== "babylon" ? (
          <AppFrame className="nx-gd" label="Game Studio" {...frame} title={openName || (engines[tab]?.installed ? `Connect a ${meta.name} project` : meta.name)} status={openName ? `open in ${meta.name}` : null}
            list={<><SessionRows meta={meta} sessions={sessionsFor(tab)} picked={picked[tab]} onPick={id => { pick(tab, id); setShowing("work"); }} />{others}</>}>
            <div className="nx-desk-page">{stale}<EngineBody meta={meta} engine={engines[tab]} sessions={sessionsFor(tab)} picked={picked[tab]} onPick={id => pick(tab, id)} receipts={receipts} onChanged={refresh} /></div>
          </AppFrame>
        ) : null}
  </>;
}

/** What a tool in the list is, and what it waits for. */
function toolLine(row, engine) {
  if (row.id === "babylon") return "A scene you edit right here";
  if (!engine) return "Looking for it";
  if (engine.status === "connected") return "Open and connected";
  return engine.installed ? "On this PC" : "Not on this PC";
}

// ------------------------------------------------------------ browser 3D

/** The browser's own 3D editor. Its page stays loaded while another tool is open. */
function Scene3D({ status, hidden, frame: place, list, side }) {
  const [key, setKey] = useState(0);
  const [panel, setPanel] = useState(false);
  const [problem, setProblem] = useState("");
  const [address, setAddress] = useState(""); // of the page in the frame, once the PC has it
  // The studio is light in Morning and graphite otherwise. The first look rides in the address;
  // later theme changes are posted to the page, so the scene never reloads for a theme.
  const tone = THEME_SCHEME[useShownTheme()] === "light" ? "light" : "dark";
  const firstTone = useRef(tone).current;
  const frame = useRef(null);
  const path = status.browserUrl || "/api/gamedev/browser";
  const src = `${backendBase()}${path}${path.includes("?") ? "&" : "?"}look=${firstTone}`;
  const standalone = needsServiceFetch(src) ? src : status.browserStandaloneUrl || src;
  useEffect(() => {
    let alive = true; const controller = new AbortController();
    setAddress(""); setProblem("");
    fetch(src, { credentials: "include", signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error(response.status === 400 ? "The 3D editor is missing from this running service release. Its repair is included in Apply update; the service will switch when working chats finish." : `The 3D editor could not open (HTTP ${response.status}).`);
      const page = await pageAddress(src);
      if (alive) setAddress(page);
    }).catch(error => { if (alive && error.name !== "AbortError") setProblem(error.message); });
    return () => { alive = false; controller.abort(); };
  }, [src, key]);

  const tell = useCallback(() => {
    try { frame.current?.contentWindow?.postMessage({ type: "neyvia:look", tone }, new URL(src, window.location.href).origin); } catch { /* the page asks again on load */ }
  }, [tone, src]);
  useEffect(() => { tell(); }, [tell]);
  return (
    <AppFrame className="nx-gd nx-gd-scene" label="Browser 3D" hidden={hidden} {...place} list={list} title="Your scene"
      tools={panel ? null : <Button icon={SlidersHorizontal} onClick={() => setPanel(true)}>Change the scene</Button>}
      menu={<Menu label="More for the scene" items={[
        { id: "tab", label: "Open in a browser tab", icon: ExternalLink, onSelect: () => void openPageTab(standalone) },
        { id: "reload", label: "Load it again", icon: RefreshCw, onSelect: () => setKey(value => value + 1) }]} />}>
      <div className="nx-gd-babylon">
        {problem ? <Empty icon={TriangleAlert} title="The 3D editor could not open" line={<ErrorNotice error={problem} />} action={<Button variant="outline" onClick={() => setKey(value => value + 1)}>Try again</Button>} />
          : address ? <div className="nx-gd-plate nx-app-plate"><iframe key={key} ref={frame} className="nx-gd-frame" src={address} title="Browser 3D scene editor" onLoad={tell} /></div>
            : <PaneLoading what="the scene" shape="frame" />}
        {panel ? <aside className="nx-gd-side nx-scroll" aria-label="Change the scene" onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setPanel(false); } }}>
          <header><strong>Change the scene</strong><CloseButton label="Close this panel" onClick={() => setPanel(false)} /></header>{side}</aside> : null}
      </div>
    </AppFrame>
  );
}

// ------------------------------------------------------------ one editor

/** One editor: what it waits for and the next step, or, once a project is open in it, what can be done there. */
function EngineBody({ meta, engine, sessions, picked, onPick, receipts, onChanged, list = false }) {
  const session = sessions.find(row => row.sessionId === picked) || null;
  const native = meta.id !== "babylon";
  const installed = Boolean(engine?.installed);
  if (native && !installed && !session) {
    return <Empty icon={Gamepad2} title={`${meta.name} is not on this PC`} line={`Install it, then open your project in it here. Neyvia connects to it by itself.`} action={<div className="nx-desk-buttons">
      {EDITOR_DOWNLOADS[meta.id] ? <a className="nx-btn nx-btn-primary" href={EDITOR_DOWNLOADS[meta.id]} target="_blank" rel="noreferrer"><Icon as={ExternalLink} size={15} /><span className="nx-btn-label">Get {meta.name}</span></a> : null}
      <Button icon={RefreshCw} onClick={onChanged}>Look again</Button></div>} />;
  }
  return (
    <div className="nx-gd-column">
      {list ? <SessionRows meta={meta} sessions={sessions} picked={picked} onPick={onPick} /> : null}
      {picked && !session ? <p className="nx-desk-muted" role="status">The editor you had open has closed. Pick another one when it is back.</p> : null}
      {session ? <SessionView engineId={meta.id} session={session} receipts={receipts} /> : null}
      {native ? (session ? <Fold label="Connect another project"><SetupForm meta={meta} onChanged={onChanged} /></Fold> : <SetupForm meta={meta} onChanged={onChanged} first={!list} />)
        : !session ? <p className="nx-desk-muted">The scene connects when it has finished loading.</p> : null}
    </div>
  );
}

/** Put Neyvia's small bridge in a project; the editor connects when the project is opened. */
function SetupForm({ meta, onChanged, first = false }) {
  const [project, setProject] = useState(() => local.get(`gamedev.project.${meta.id}`, ""));
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [problem, setProblem] = useState("");
  const setup = async () => {
    setBusy(true); setProblem(""); setResult(null);
    local.set(`gamedev.project.${meta.id}`, project.trim());
    try {
      setResult(await callNx("gamedev_setup_command", { engine: meta.id, projectPath: project.trim() }));
      onChanged();
    } catch (failure) {
      setProblem(friendlyError(failure?.message));
    } finally { setBusy(false); }
  };
  return (
    <section className="nx-gd-card" aria-label={`Connect ${meta.name}`}>
      {first ? <p className="nx-desk-muted">Neyvia adds one small file to it. Then open the project in {meta.editor} and it connects by itself.</p> : null}
      <form className="nx-gd-setup" onSubmit={event => { event.preventDefault(); if (project.trim()) void setup(); }}>
        <GamePathField label="Its folder" value={project} onChange={setProject} placeholder="my-game" />
        <Button type="submit" variant={first ? "primary" : "outline"} icon={Wrench} loading={busy} disabled={busy || !project.trim()}>Connect</Button>
      </form>
      <GameFolderLine what="The project" />
      {problem ? <p className="nx-gd-error" role="alert"><Icon as={TriangleAlert} size={14} />{(<ErrorNotice error={problem} />)}</p> : null}
      {result ? (
        <div className="nx-gd-setup-done" role="status">
          <p><strong>{result.files?.length ? `Added ${result.files.length} file${result.files.length === 1 ? "" : "s"}` : "It was already set up"}</strong> in <code title={result.projectPath}>{shortPath(result.projectPath)}</code></p>
          <ol>{(result.instructions || []).map(line => <li key={line}>{line}</li>)}</ol>
        </div>
      ) : null}
    </section>
  );
}

/** The editors that are open now: each is one thing to work in. */
function SessionRows({ meta, sessions, picked, onPick }) {
  const live = sessions.filter(row => row.status !== "disconnected");
  const ended = sessions.filter(row => row.status === "disconnected");
  useTick(sessions.length > 0, 5000);
  const row = item => <Row key={item.sessionId} title={folderName(item.projectPath) || sessionLabel(item)} line={[sessionState(item).word, sessionLabel(item), item.lastSeen ? when(seenAt(item.lastSeen)) : ""].filter(Boolean).join(", ")} current={picked === item.sessionId} onOpen={() => onPick(item.sessionId)} />;
  if (!live.length && !ended.length) return null;
  return <>
    {live.length ? <Section title={`Open in ${meta.name}`}>{live.map(row)}</Section> : null}
    {ended.length ? <Fold label={`${ended.length} closed`}><div className="nx-page-rows">{ended.map(row)}</div></Fold> : null}
  </>;
}

/** Official download pages, opened in the browser; Neyvia never downloads an editor itself. */
const EDITOR_DOWNLOADS = {
  godot: "https://godotengine.org/download/", unity: "https://unity.com/download",
  roblox: "https://create.roblox.com/", blender: "https://www.blender.org/download/",
};

// ------------------------------------------------------------ the picked session

const DAILY = ["run", "stop", "edit", "console", "test", "render", "export", "inspect"];

function SessionView({ engineId, session, receipts }) {
  const [form, setForm] = useState("");
  const rows = receipts.log[session.sessionId] || [];
  const live = session.status === "connected";
  const caps = session.capabilities || [];
  const tree = latestTree(rows);
  const consoleRows = rows.find(row => row.action === "console" && row.status === "succeeded")?.result?.messages;
  const press = action => (actionFields(engineId, action).length > 0 && !NO_FORM.has(action) ? setForm(current => (current === action ? "" : action)) : receipts.send(session, action, {}));
  const daily = DAILY.filter(action => caps.includes(action)).slice(0, 4); // what is pressed every time; the rest is behind More
  const scriptable = engineId === "godot" && session.context === "Edit" && ["inspect", "edit", "validate"].every(cap => caps.includes(cap));

  return (
    <>
      <section className="nx-gd-card" aria-label="Actions">
        {!live ? <p className="nx-desk-muted">{session.status === "needs_inspection" ? "An action ran out of time. Look at the editor, then connect it again before sending more." : "This editor has closed, so nothing can be sent to it. Pick one that is open."}</p> : <div className="nx-gd-actions">
          {daily.map(action => {
            const needsForm = actionFields(engineId, action).length > 0 && !NO_FORM.has(action);
            const icon = action === "run" ? Play : action === "stop" ? CircleStop : undefined;
            return (
              <Button key={action} variant={action === "run" && !form ? "primary" : "outline"} icon={icon} className={form === action ? "is-on" : ""}
                aria-expanded={needsForm ? form === action : undefined} onClick={() => press(action)}>
                {ACTION_WORDS[action] || action}
              </Button>
            );
          })}
          <Menu text="More" label="More to do in the editor" placement="bottom-start" items={caps.filter(action => !daily.includes(action)).map(action => ({ id: action, label: ACTION_WORDS[action] || action, onSelect: () => press(action) }))} />
        </div>}
        {form && live ? <ActionForm key={form} engineId={engineId} action={form} onSend={args => receipts.send(session, form, args)} onClose={() => setForm("")} /> : null}
      </section>
      {scriptable ? <ScriptCard session={session} send={receipts.send} /> : null}
      {caps.includes("export") ? <PipelineCard session={session} send={receipts.send} /> : null}
      {tree ? <NxGameInspection receipt={tree} running={session.context !== "Edit"} /> : null}
      {consoleRows ? <ConsoleView messages={consoleRows} /> : null}
      {rows.length ? <ReceiptLog rows={rows} onClear={() => receipts.clear(session.sessionId)} /> : null}
    </>
  );
}

function ActionForm({ engineId, action, onSend, onClose }) {
  const fields = actionFields(engineId, action);
  const [values, setValues] = useState(() => initialValues(fields));
  const [text, setText] = useState(() => Object.fromEntries(fields.filter(field => field.kind === "json").map(field => [field.key, pretty(field.initial)])));
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const change = (key, value) => setValues(current => {
    const next = { ...current, [key]: value };
    // A field that only now appears (Godot's Visible after picking that property) starts from its own default.
    for (const field of fields) if (field.when && field.when(next) && !(field.when(current))) next[field.key] = field.initial;
    return next;
  });

  const submit = async event => {
    event.preventDefault();
    setProblem("");
    let args;
    try { args = buildArgs(fields, { ...values, ...text }); } catch (failure) { setProblem(failure.message); return; }
    setBusy(true);
    const receipt = await onSend(args);
    setBusy(false);
    if (receipt?.status === "succeeded") onClose();
  };

  return (
    <form className="nx-gd-form" onSubmit={submit} aria-label={ACTION_WORDS[action] || action}>
      {visibleFields(fields, values).map(field => (
        <Field key={`${field.key}-${field.kind}`} field={field} value={field.kind === "json" ? text[field.key] : values[field.key]}
          onChange={value => (field.kind === "json" ? setText(current => ({ ...current, [field.key]: value })) : change(field.key, value))} />
      ))}
      {problem ? <p className="nx-gd-error" role="alert"><Icon as={TriangleAlert} size={14} />{(<ErrorNotice error={problem} />)}</p> : null}
      <div className="nx-gd-form-foot">
        <Button type="button" onClick={onClose}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={busy}>{busy ? "Working" : ACTION_WORDS[action] || action}</Button>
      </div>
    </form>
  );
}

function Field({ field, value, onChange }) {
  if (field.kind === "choice") {
    return (
      <label className="nx-gd-field">
        <span>{field.label}</span>
        <select className="nx-input" value={value} onChange={event => onChange(event.target.value)}>
          {field.options.map(option => <option key={option} value={option}>{option}</option>)}
        </select>
      </label>
    );
  }
  if (field.kind === "bool") {
    return (
      <label className="nx-gd-check">
        <input type="checkbox" checked={Boolean(value)} onChange={event => onChange(event.target.checked)} />
        <span>{field.label}</span>
      </label>
    );
  }
  if (field.kind === "vec3") {
    const parts = Array.isArray(value) ? value : [0, 0, 0];
    return (
      <fieldset className="nx-gd-field nx-gd-vec">
        <legend>{field.label}</legend>
        {["x", "y", "z"].map((axis, index) => (
          <label key={axis}>
            <span>{axis}</span>
            <input className="nx-input is-mono" inputMode="decimal" value={parts[index]}
              onChange={event => onChange(parts.map((part, at) => (at === index ? event.target.value : part)))} />
          </label>
        ))}
      </fieldset>
    );
  }
  if (field.kind === "json") {
    return (
      <label className="nx-gd-field">
        <span>{field.label}</span>
        <textarea className="nx-input nx-gd-code" rows={4} value={value} spellCheck={false} onChange={event => onChange(event.target.value)} />
      </label>
    );
  }
  return (
    <label className="nx-gd-field">
      <span>{field.label}</span>
      <input className={`nx-input${field.kind === "text" ? " is-mono" : ""}`} inputMode={field.kind === "number" ? "decimal" : undefined}
        value={value ?? ""} placeholder={field.placeholder} spellCheck={false} onChange={event => onChange(event.target.value)} />
    </label>
  );
}

// ------------------------------------------------------------ Godot scripts

function ScriptCard({ session, send }) {
  const [path, setPath] = useState("res://player.gd");
  const [loaded, setLoaded] = useState(null); // { path, source, sha256 }
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState(null); // { tone, text }
  const dirty = loaded && draft !== loaded.source;

  const run = async (label, work) => {
    setBusy(label); setNote(null);
    try { await work(); } finally { setBusy(""); }
  };
  const open = () => run("open", async () => {
    const receipt = await send(session, "inspect", { path: path.trim() });
    if (receipt.status !== "succeeded") { setNote({ tone: "red", text: friendlyError(receipt.error) }); return; }
    setLoaded(receipt.result); setDraft(receipt.result.source || "");
  });
  const save = () => run("save", async () => {
    const receipt = await send(session, "edit", { path: loaded.path, source: draft, expectedSha256: loaded.sha256 });
    if (receipt.status !== "succeeded") { setNote({ tone: "red", text: friendlyError(receipt.error) }); return; }
    setLoaded({ ...loaded, source: draft, sha256: receipt.result.sha256 });
    setNote({ tone: "idle", text: "Saved in the editor. Check it before you run the game." });
  });
  const check = () => run("check", async () => {
    const receipt = await send(session, "validate", { path: loaded?.path || path.trim() });
    setNote(receipt.status === "succeeded"
      ? { tone: "green", text: "Godot compiled it without errors." }
      : { tone: "red", text: `Godot couldn't compile it${receipt.result?.errorCode != null ? ` (code ${receipt.result.errorCode})` : ""}. Fix it, save, and check again.` });
  });

  return (
    <section className="nx-gd-card" aria-label="Script">
      <header className="nx-gd-card-head"><strong><Icon as={FileCode2} size={14} />Script</strong>
        {loaded ? <code className="nx-gd-muted" title={loaded.sha256}>{loaded.sha256.slice(0, 10)}</code> : null}</header>
      <form className="nx-gd-setup" onSubmit={event => { event.preventDefault(); void open(); }}>
        <label className="nx-gd-field"><span>File</span>
          <input className="nx-input is-mono" value={path} onChange={event => setPath(event.target.value)} spellCheck={false} /></label>
        <Button type="submit" variant="outline" disabled={Boolean(busy) || !path.trim().startsWith("res://")}>{busy === "open" ? "Opening" : "Open"}</Button>
      </form>
      {loaded ? (
        <>
          <textarea className="nx-input nx-gd-code nx-gd-source" value={draft} onChange={event => setDraft(event.target.value)}
            spellCheck={false} rows={14} aria-label={`Source of ${loaded.path}`} />
          <div className="nx-gd-form-foot">
            {dirty ? <span className="nx-gd-muted">Not saved</span> : null}
            <Button variant={dirty ? "primary" : "outline"} disabled={Boolean(busy) || !dirty} onClick={save}>{busy === "save" ? "Saving" : "Save"}</Button>
            <Button variant="outline" disabled={Boolean(busy) || dirty} onClick={check}>{busy === "check" ? "Checking" : "Check script"}</Button>
          </div>
        </>
      ) : null}
      {note ? <p className={`nx-gd-result is-${note.tone}`} role="status"><StatusDot tone={note.tone} />{note.text}</p> : null}
    </section>
  );
}

// ------------------------------------------------------------ export → check → load

function PipelineCard({ session, send }) {
  const caps = session.capabilities || [];
  const [path, setPath] = useState("exports/scene.glb");
  const [steps, setSteps] = useState({}); // step -> { status, text, receipt? }
  const set = (step, value) => setSteps(current => ({ ...current, [step]: value }));
  const busy = Object.values(steps).some(step => step?.status === "running");
  const exported = steps.export?.status === "done" ? steps.export.file : "";
  const checked = steps.check?.status === "done";

  const doRender = async () => {
    set("render", { status: "running", text: "Rendering in the editor" });
    const receipt = await send(session, "render", { path: path.replace(/\.(glb|gltf)$/i, ".png") });
    set("render", receipt.status === "succeeded" ? { status: "done", text: "Rendered" } : { status: "failed", text: friendlyError(receipt.error) });
  };
  const doExport = async () => {
    set("export", { status: "running", text: "Exporting" }); set("check", null); set("load", null);
    const receipt = await send(session, "export", { path: path.trim() });
    if (receipt.status !== "succeeded") { set("export", { status: "failed", text: friendlyError(receipt.error) }); return; }
    const bytes = receipt.result?.bytes;
    set("export", { status: "done", file: receipt.result?.path || path.trim(), text: `Saved${bytes ? `, ${(bytes / 1024).toFixed(1)} KB` : ""}` });
  };
  const doCheck = async () => {
    set("check", { status: "running", text: "Checking with the glTF validator" });
    try {
      const report = await callNx("gamedev_asset_validate_command", { path: exported });
      set("check", report.valid
        ? { status: "done", text: `It passes, ${report.warnings?.length || 0} warnings`, report }
        : { status: "failed", text: `${report.errors?.length || 0} errors: ${report.errors?.[0]?.message || "see the validator report"}`, report });
    } catch (failure) { set("check", { status: "failed", text: friendlyError(failure?.message) }); }
  };
  const doLoad = async () => {
    set("load", { status: "running", text: "Loading in the engine" });
    const receipt = await send(session, "load_asset", { path: path.trim() });
    set("load", receipt.status === "succeeded"
      ? { status: "done", text: `Loaded ${(receipt.result?.loaded || [receipt.result?.node]).filter(Boolean).length || ""} ${receipt.result?.loaded ? "meshes" : "node"}`.replace("  ", " ") }
      : { status: "failed", text: friendlyError(receipt.error) });
  };

  const rows = [
    ...(caps.includes("render") ? [{ id: "render", title: "Render", run: doRender, ready: true }] : []),
    { id: "export", title: "Export", run: doExport, ready: true },
    { id: "check", title: "Check the file", run: doCheck, ready: Boolean(exported) },
    { id: "load", title: "Load in the engine", run: doLoad, ready: checked && caps.includes("load_asset") },
  ];
  const tone = step => (step?.status === "done" ? "green" : step?.status === "failed" ? "red" : step?.status === "running" ? "live" : "idle");

  return (
    <section className="nx-gd-card" aria-label="Export, check and load">
      <header className="nx-gd-card-head"><strong>Export, check, load</strong></header>
      <label className="nx-gd-field"><span>File</span>
        <input className="nx-input is-mono" value={path} onChange={event => setPath(event.target.value)} spellCheck={false} /></label>
      <ol className="nx-gd-steps">
        {rows.map((row, index) => {
          const step = steps[row.id];
          return (
            <li key={row.id} className="nx-gd-step">
              <span className="nx-gd-step-n">{index + 1}</span>
              <span className="nx-gd-step-main">
                <strong>{row.title}</strong>
                <span className="nx-gd-step-text"><StatusDot tone={tone(step)} pulse={step?.status === "running"} />{step?.text || (row.ready ? "Ready" : "After the step before")}</span>
              </span>
              <Button variant="outline" disabled={busy || !row.ready} onClick={row.run}>{row.title.split(" ")[0]}</Button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

// ------------------------------------------------------------ inspection, console, log

function ConsoleView({ messages }) {
  return (
    <section className="nx-gd-card" aria-label="Console">
      <header className="nx-gd-card-head"><strong><Icon as={ScrollText} size={14} />Console</strong><span className="nx-gd-muted">{messages.length} lines</span></header>
      {messages.length ? (
        <pre className="nx-gd-pre">{messages.map(row => `${row.level ? `${row.level}: ` : ""}${row.message ?? pretty(row)}`).join("\n")}</pre>
      ) : <p className="nx-gd-copy">Nothing logged yet.</p>}
    </section>
  );
}

function ReceiptLog({ rows, onClear }) {
  useTick(rows.some(row => !isDone(row.status)), 1000);
  return (
    <section className="nx-gd-card" aria-label="Action log">
      <header className="nx-gd-card-head">
        <strong>What you sent</strong>
        <span className="nx-head-spacer" />
        {rows.length ? <Button onClick={onClear}>Clear</Button> : null}
      </header>
      {!rows.length ? <p className="nx-gd-copy">Actions you send show here with the editor's answer.</p> : (
        <ul className="nx-gd-log" aria-live="polite">
          {rows.map(row => {
            const state = receiptState(row);
            return (
              <li key={row.requestId}>
                <details>
                  <DisclosureSummary className="nx-gd-log-row">
                    <StatusDot tone={state.tone} pulse={state.pulse} />
                    <span className="nx-gd-log-action">{ACTION_WORDS[row.action] || row.action}</span>
                    <span className="nx-gd-log-state">{state.word}</span>
                    {row.error ? <span className="nx-gd-log-error">{friendlyError(row.error)}</span> : <span className="nx-gd-log-error" />}
                    <span className="nx-gd-log-time">{row.elapsedMs != null && isDone(row.status) ? `${(row.elapsedMs / 1000).toFixed(1)} s, ` : ""}{when(row.createdAt)}</span>
                  </DisclosureSummary>
                  <div className="nx-gd-log-body">
                    {Object.keys(row.args || {}).length ? <><strong>Sent</strong><pre className="nx-gd-pre">{pretty(row.args).slice(0, 4000)}</pre></> : null}
                    {row.result && Object.keys(row.result).length ? <><strong>Answer</strong><pre className="nx-gd-pre">{pretty(row.result).slice(0, 8000)}</pre></> : null}
                    {row.error ? <><strong>The editor said</strong><pre className="nx-gd-pre">{row.error}</pre></> : null}
                    <p className="nx-gd-meta">Receipt <code>{row.requestId}</code>
                      <IconButton icon={Copy} label="Copy receipt id" onClick={() => copy(row.requestId)} /></p>
                  </div>
                </details>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

// ------------------------------------------------------------ asset check tab

function AssetCheck() {
  const [path, setPath] = useState(() => local.get("gamedev.asset", ""));
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState(null);
  const [problem, setProblem] = useState("");

  const check = async () => {
    setBusy(true); setProblem(""); setReport(null);
    local.set("gamedev.asset", path.trim());
    try { setReport(await callNx("gamedev_asset_validate_command", { path: path.trim() })); } catch (failure) { setProblem(friendlyError(failure?.message)); } finally { setBusy(false); }
  };

  const info = report?.summary || {};
  return (
    <>
      <section className="nx-gd-card" aria-label="Asset check">
        <p className="nx-desk-copy">An engine only loads a .glb or .gltf that passes the official Khronos check. It reads the file and everything it points to.</p>
        <form className="nx-gd-setup" onSubmit={event => { event.preventDefault(); if (path.trim()) void check(); }}>
          <GamePathField label="File" value={path} onChange={setPath} placeholder="exports/scene.glb" />
          <Button type="submit" variant="primary" icon={FileCheck2} disabled={busy || !path.trim()}>{busy ? "Checking" : "Check"}</Button>
        </form>
        <GameFolderLine what="The file" />
        {problem ? <p className="nx-gd-error" role="alert"><Icon as={TriangleAlert} size={14} />{(<ErrorNotice error={problem} />)}</p> : null}
      </section>
      {report ? (
        <section className="nx-gd-card" aria-label="Validator report">
          <header className="nx-gd-card-head">
            <strong>{report.valid ? "It passes" : "It does not pass"}</strong>
            <span className="nx-gd-muted">{report.errors?.length || 0} errors, {report.warnings?.length || 0} warnings</span>
          </header>
          <dl className="nx-gd-facts">
            <dt>File</dt><dd><code title={report.path}>{shortPath(report.path)}</code></dd>
            <dt>Format</dt><dd>{String(report.format || "").toUpperCase()}, {(report.bytes / 1024).toFixed(1)} KB</dd>
            {info.generator ? <><dt>Made by</dt><dd>{info.generator}</dd></> : null}
            {info.meshCount != null ? <><dt>Meshes</dt><dd>{info.meshCount}</dd></> : null}
            {info.totalVertexCount != null ? <><dt>Vertices</dt><dd>{info.totalVertexCount}</dd></> : null}
            <dt>Checked by</dt><dd>{report.validator} {report.validatorVersion}</dd>
            <dt>SHA-256</dt><dd><code title={report.sha256}>{String(report.sha256 || "").slice(0, 16)}</code>
              <IconButton icon={Copy} label="Copy SHA-256" onClick={() => copy(report.sha256)} /></dd>
          </dl>
          {[...(report.errors || []), ...(report.warnings || [])].length ? (
            <ul className="nx-gd-issues">
              {[...(report.errors || []).map(row => ({ ...row, bad: true })), ...(report.warnings || [])].slice(0, 30).map((row, index) => (
                <li key={`${row.code}-${index}`} className={row.bad ? "is-bad" : ""}><code>{row.code}</code> {row.message}{row.pointer ? <span className="nx-gd-muted"> at {row.pointer}</span> : null}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}
    </>
  );
}
