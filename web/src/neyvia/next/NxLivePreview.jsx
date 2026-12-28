import { ErrorNotice } from "./NxErrorNotice.jsx";
import { NxReading } from "./NxReading.jsx";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Globe, Image as ImageIcon, MonitorPlay, SquareTerminal, Users } from "lucide-react";

import "./nxRunDeck.css";
import "./nxLivePreview.css";
import { NxArtifactPane } from "./NxArtifactPane.jsx";
import { NxProjectPreview } from "./NxProjectPreview.jsx";
import { isLocalDevServer } from "./nxProjectPreviewModel.js";
import { openBoard } from "./NxCrewPanel.jsx";
import { PaneMessage } from "./NxFilePane.jsx";
import { useSource } from "./NxMedia.jsx";
import { Clock, SwapImage, useWakeAt } from "./NxLiveSwap.jsx";
import { Icon, Spinner } from "./nxPrimitives.jsx";
import { SideLine, SideStated } from "./NxSideLine.jsx";
import { commandText } from "./nxCommandText.js";
import { useNx } from "./nxStore.js";
import { useRunView } from "./nxRunViewApi.js";
import { stripAnsi } from "./nxTransparencyModel.js";
import { FRESH_MS, ago, liveNow } from "./nxRunViewModel.js";

// Live output beside a chat (pane kind "live", target = chat id): only what is happening now. The command running
// this moment with its output streaming in, a local server the run started (still answering), a frame or page
// written in the last few minutes, and each working agent's current step. Old images are not live output; they
// stay on the run board's Images tab.
//
// Smooth by construction: only the parts that show a time re-render as it passes (Clock), a new frame replaces
// the old one once decoded (SwapImage), and the automatic choice of what to show holds still for a few seconds
// before it moves, so short commands between frames don't make the stage flip back and forth.

const span = ms => {
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m ${String(seconds % 60).padStart(2, "0")}s` : `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
};

function Terminal({ terminal }) {
  const body = useRef(null);
  const stick = useRef(true);
  const output = stripAnsi(terminal.output || "").replace(/\s+$/, "");
  useLayoutEffect(() => {
    if (stick.current && body.current) body.current.scrollTop = body.current.scrollHeight;
  }, [output, terminal.id]);
  const state = now => (terminal.live ? `Running · ${terminal.at ? span(now - terminal.at) : "just started"}`
    : terminal.failed ? `Failed${terminal.exitCode != null ? ` · exit ${terminal.exitCode}` : ""}${terminal.at ? ` · ${ago(terminal.at, now)}` : ""}`
    : !["ok", "completed", "success"].includes(terminal.status) ? (terminal.status === "unknown" ? "Was still running" : terminal.status === "interrupted" ? "Stopped" : "Ended")
    : `Finished${terminal.durationMs ? ` in ${span(terminal.durationMs)}` : ""}${terminal.at ? ` · ${ago(terminal.at, now)}` : ""}`);
  return (
    <section className={`nx-lo-term${terminal.live ? " is-live" : terminal.failed ? " is-red" : ""}`} aria-label="Command output">
      <header className="nx-lo-term-head">
        <Icon as={SquareTerminal} size={15} />
        <strong>{commandText(terminal.words)}</strong>
        <span className="nx-lo-term-state">{terminal.live ? <Spinner size={10} /> : null}<Clock active={Boolean(terminal.at)}>{state}</Clock></span>
      </header>
      {terminal.others ? <p className="nx-lo-note">{terminal.others} more {terminal.others === 1 ? "command is" : "commands are"} running at the same time; this is the newest.</p> : null}
      <code className="nx-lo-cmd" title={commandText(terminal.command)}>{commandText(terminal.command)}</code>
      <pre ref={body} className="nx-lo-out nx-scroll" tabIndex={0}
        onScroll={event => { const el = event.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24; }}>
        {output || (terminal.live ? "No output yet. It prints here as it comes." : "The command printed nothing.")}
        {terminal.live ? <span className="nx-lo-caret" aria-hidden="true" /> : null}
      </pre>
    </section>
  );
}

function Fresh({ row, sessionId }) {
  // keepPrevious + SwapImage: the frame on screen stays until the next one has decoded, so new frames never blink.
  const src = useSource(sessionId, row.kind === "image" ? { id: row.mediaRef, mediaRef: row.mediaRef, kind: "image" } : null, { keepPrevious: true });
  if (row.kind !== "image") return <NxArtifactPane key={row.target} target={row.target} />;
  return (
    <figure className="nx-lo-frame">
      {src ? <SwapImage src={src} alt={row.label} /> : <Spinner size={16} />}
      <figcaption><strong>{row.label}</strong><span><Clock>{now => `written ${ago(row.modified, now)}`}</Clock></span></figcaption>
    </figure>
  );
}

function Crew({ crew, sessionId }) {
  if (!crew.length) return null;
  return (
    <section className="nx-lo-crew" aria-label="What each working agent is doing">
      <h3><Icon as={Users} size={13} />Crew right now <span>{crew.length} working</span></h3>
      <ul>
        {crew.map(agent => (
          <li key={agent.id}>
            <button type="button" onClick={() => openBoard(sessionId, agent.id)} title={`${agent.title}: open its thread on the run board`}>
              <i className="nx-lo-pulse" aria-hidden="true" />
              <strong>{agent.name}</strong>
              <span>{agent.step}</span>
              {agent.at ? <em><Clock>{now => ago(agent.at, now)}</Clock></em> : null}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** How long a new automatic choice must hold before the stage moves to it (a new local server moves it at once). */
const SETTLE_PICK_MS = 4000;

/** The automatic choice, held still for a moment so the stage doesn't flip on every short command. */
function useSettledPick(auto, available) {
  const [held, setHeld] = useState(auto);
  const present = held != null && available.includes(held);
  useEffect(() => {
    if (auto === held) return undefined;
    // A project page on show stays while it answers: the chat's commands change that page, so the page is what to
    // watch (and leaving it would drop a point-and-ask waiting for its change). Commands are a tab away.
    if (present && String(held).startsWith("server:") && !String(auto ?? "").startsWith("server:")) return undefined;
    if (!present || auto == null || String(auto).startsWith("server:")) { setHeld(auto); return undefined; }
    const timer = setTimeout(() => setHeld(auto), SETTLE_PICK_MS);
    return () => clearTimeout(timer);
  }, [auto, held, present]);
  return present ? held : auto;
}

const epoch = stamp => (typeof stamp === "number" ? stamp * (stamp < 1e12 ? 1000 : 1) : Date.parse(stamp || ""));

/** The plain line over a project page: it is the real app, and who is using it (plan 41 L4). */
function appSide(target, working) {
  let where = target;
  try { where = new URL(target).host; } catch { /* keep the address as written */ }
  return {
    side: "user", driver: working ? "both" : "you", what: "Your app, the real page",
    says: `Running on this PC at ${where}; it updates as it is rebuilt. You can use it here.${working ? " The agent checks its own hidden copy (Agent's view shows it)." : ""}`,
  };
}

export function NxLivePreview({ sessionId, prefer = "" }) {
  const session = useNx(state => state.sessions[sessionId]);
  const run = useNx(state => state.runs[sessionId]);
  const items = useNx(state => state.threads[sessionId]?.items);
  const working = Boolean(run && ["running", "starting", "waiting"].includes(run.state)) || session?.status === "working";
  const { view, status, error, stale, lastSuccessAt } = useRunView(sessionId, { working });
  // A page an agent asked to show (preview.show_user) is chosen first, even before the run's own reading lists it.
  const [choice, setChoice] = useState(prefer && isLocalDevServer(prefer) ? `server:${prefer}` : null);
  const now = Date.now();
  const live = liveNow(view, items, now);
  // Re-render when a fresh frame stops counting as live output (no once-a-second re-render of the whole pane).
  useWakeAt(live.fresh.map(row => epoch(row.modified) + FRESH_MS));
  // One chip per server: the same dev server mentioned as "http://127.0.0.1:5191/", "…:5191" or "127.0.0.1:5191/"
  // showed three identical chips and pushed the preview out of a phone-height pane.
  const shownServers = new Set(live.servers.map(row => row.label));
  const sources = [
    ...(live.terminal ? [{ key: "terminal", icon: SquareTerminal, label: live.terminal.live ? "Running command" : "Last command", live: live.terminal.live }] : []),
    ...live.servers.map(row => ({ key: `server:${row.target}`, icon: Globe, label: row.label, live: !stale, row })),
    // A local dev page that answers but was not launched by this run's own receipt: previewable, labelled as such.
    // While the reading is stale the preview stays (same key, so it is not remounted and keeps its pick and page):
    // its frame shows the page or says the dev server is not answering, and the label says the address was last seen.
    ...live.addresses.filter(row => (stale || !row.confirmed) && row.http?.ok && isLocalDevServer(row.target))
      .filter(row => !shownServers.has(row.label) && Boolean(shownServers.add(row.label)))
      .map(row => ({ key: `server:${row.target}`, icon: Globe, label: `${row.label} (${stale ? "last seen" : "answering"})`, live: false, row })),
    ...(prefer && isLocalDevServer(prefer) && !live.servers.some(row => row.target === prefer) && !live.addresses.some(row => row.target === prefer)
      ? [{ key: `server:${prefer}`, icon: Globe, label: `${prefer.replace(/^https?:\/\//i, "").replace(/\/$/, "")} (shown for you)`, live: false, row: { target: prefer } }] : []),
    ...(live.fresh.length ? [{ key: "fresh", icon: ImageIcon, label: live.fresh.length === 1 ? "New frame" : `${live.fresh.length} new frames`, live: true }] : []),
  ];
  const answering = sources.find(source => source.key.startsWith("server:") && !source.live && !live.servers.length);
  const auto = useSettledPick(live.pick === "server" ? `server:${live.servers[0].target}` : answering && !live.terminal?.live ? answering.key : live.pick, sources.map(source => source.key));
  if (!sessionId) return <PaneMessage icon={MonitorPlay} title="No chat chosen">Open a chat; its live output shows here while it works.</PaneMessage>;
  if (!view && status === "error") return <PaneMessage icon={MonitorPlay} title="Live output can't read this run">{(<ErrorNotice error={error} />)}</PaneMessage>;
  const shown = sources.find(source => source.key === choice) || sources.find(source => source.key === auto) || null;
  return (
    <NxReading as="div" reading={{ readAt: lastSuccessAt, stale, staleAfterSeconds: Infinity }} source="preview" className={`nx-lo${live.working ? " is-live" : ""}`}>
      <header className="nx-lo-bar">
        <span className="nx-lo-mark"><Icon as={MonitorPlay} size={15} /></span>
        <span className="nx-lo-title">
          <strong>Live output</strong>
          <span>{stale ? "Reading it again" : live.working ? "Updating as the chat works" : "Nothing is running"}</span>
        </span>
        {!view ? <Spinner size={12} /> : null}
      </header>
      {shown?.key?.startsWith("server:") && isLocalDevServer(shown.row.target) ? <SideLine icon="app_page" side={appSide(shown.row.target, live.working)} /> : null}
      {sources.length > 1 ? (
        <div className="nx-lo-tabs" role="tablist" aria-label="What to watch">
          {sources.map(source => (
            <button key={source.key} type="button" role="tab" aria-selected={shown?.key === source.key} className={shown?.key === source.key ? "is-on" : ""}
              onClick={() => setChoice(source.key === auto ? null : source.key)}>
              {source.live ? <i className="nx-lo-pulse" aria-hidden="true" /> : <Icon as={source.icon} size={12} />}{source.label}
            </button>
          ))}
        </div>
      ) : null}
      {stale ? <p className="nx-lo-note">Last read <Clock>{at => ago(lastSuccessAt, at)}</Clock>. {status === "error" ? "Reading it again failed. Neyvia keeps trying." : "It may have moved on since."} {error ? <ErrorNotice error={error} /> : null}</p> : null}
      {live.addresses.filter(row => (!row.confirmed && !(row.http?.ok && isLocalDevServer(row.target))) || stale).map(row => <p className="nx-lo-note" key={row.target}><a href={row.target} target="_blank" rel="noreferrer">{row.target}</a> · {stale ? "Seen earlier. It may not answer now." : row.http?.ok ? "It answers, but this chat did not start it." : "Mentioned in this chat. It did not answer."}</p>)}
      <div className="nx-lo-stage">
        {!shown ? (
          <PaneMessage icon={MonitorPlay} title={stale ? "Reading it again" : "Nothing live yet"}>
            When the chat runs a command, starts a local server or writes a frame, it shows here as it happens. Older images stay on the run board.
          </PaneMessage>
        ) : shown.key === "terminal" ? <Terminal terminal={live.terminal} />
          : shown.key === "fresh" ? <Fresh row={live.fresh[0]} sessionId={sessionId} />
          // A dev server on this PC: the project preview (desktop + phone, point and ask, feel, before/after, clips).
          : isLocalDevServer(shown.row.target) ? <SideStated.Provider value><NxProjectPreview key={shown.row.target} url={shown.row.target} sessionId={sessionId} /></SideStated.Provider>
          : <NxArtifactPane key={shown.row.target} target={shown.row.target} />}
      </div>
      <Crew crew={live.crew} sessionId={sessionId} />
    </NxReading>
  );
}
