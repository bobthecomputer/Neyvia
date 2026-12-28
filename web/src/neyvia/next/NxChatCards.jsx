import { useEffect, useMemo, useState } from "react";
import { Activity, Brain, ExternalLink, GitBranch, Layers, Power, RefreshCw, Smartphone } from "lucide-react";

import "./nxChatCards.css";
import "./nxWorkspace.css";
import { callNx } from "./nxApi.js";
import { chatAccessReason } from "./nxChatNames.js";
import { newCopyPreset } from "./nxNewChatFolders.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { ContextBar } from "./NxContextMeter.jsx";
import { NxReading } from "./NxReading.jsx";
import { useOpenCards } from "./NxChatCard.jsx";
import { Fold } from "./NxPage.jsx";
import { MainChatKnows } from "./NxMainChat.jsx";
import { NxPlayPanel } from "./NxPlayPanel.jsx";
import { NxMemoryPanel } from "./NxMemoryPanel.jsx";
import { RepoSection } from "./NxWorkspacePanel.jsx";
import { appLabel } from "./NxSidebarParts.jsx";
import { useRuntimeReading } from "./NxRuntime.jsx";
import { useAutopilotRuns } from "./NxAutopilot.jsx";
import { useWorkflowRuns } from "./NxWorkflow.jsx";
import { useWorkStatus } from "./NxWorkStatus.jsx";
import { MODEL_UNKNOWN } from "./nxLiveWorkModel.js";
import { ago, Button, Icon, local, Spinner, StatusDot } from "./nxPrimitives.jsx";
import { applyUiAction, os, useOs } from "./nxOsStore.js";
import { isFixtureId, isOtherPc, useNx } from "./nxStore.js";
import { useWorkspace } from "./nxWorkspaceHooks.js";
import { useChatContext } from "./nxChatCardsApi.js";
import { backgroundCard, contextCard, limitFillWords } from "./nxChatCardsModel.js";
import { limitPercent, resetsIn, usedLeft } from "./nxDashboardModel.js";
import { currentLimits, readingState } from "./nxReadingModel.js";
import { pcTarget } from "./nxDevicesModel.js";
import { folderWords } from "./nxFolderWords.js";
import { useSwitchedOn } from "./nxSwitchedOnApi.js";
import { switchedOnView } from "./nxSwitchedOnModel.js";

export { ChatCard } from "./NxChatCard.jsx";

// Details, the panel's one tab that is always there: the facts about this chat in one list (which model, where, how
// full, how much of the plan is left), then what is rarely wanted, folded. What the chat made, changed and started
// has its own tab, only when there is something in it.

function Row({ icon, label, children, title }) {
  return (
    <li className="nx-ccard-row" title={title}>
      {icon ? <Icon as={icon} size={13} /> : <span />}
      <span className="nx-ccard-label">{label}</span>
      <span className="nx-ccard-text">{children}</span>
    </li>
  );
}

function LinkButton({ children, onClick, icon = null }) {
  return <button type="button" className="nx-ccard-link" onClick={onClick}>{icon ? <Icon as={icon} size={12} /> : null}{children}</button>;
}

/* ---------- the facts ---------- */

const PRIVATE_CHAT_FOLDER = /[\\/]\.neyvia[\\/]chats[\\/][a-f0-9]{24}[\\/]?$/i;
const appName = session => session.category === "connected" ? appLabel(session.app)
  : session.category === "hybrid" ? appLabel(session.runtime) || session.runtime : "Neyvia";
const CONNECTION_WORDS = { offline: "offline", connecting: "connecting…", reconnecting: "reconnecting…" };

function Fact({ label, title, children }) {
  return <div title={title}><dt>{label}</dt><dd>{children}</dd></div>;
}

// The dashboard reports each plan's windows. This PC's plan is never shown for a chat on another PC.
function PlanLimits({ app }) {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    if (!app) return undefined;
    let active = true, timer = 0;
    const read = async () => {
      if (!document.hidden) {
        try { const result = await callNx("connected_agents_dashboard_command", { limit: 1, offset: 0 }); if (active) setRows((result?.limits || []).filter(row => row.app === app)); }
        catch { /* the last reading stays; its age is on it */ }
      }
      if (active) timer = setTimeout(read, 60000);
    };
    void read();
    return () => { active = false; clearTimeout(timer); };
  }, [app]);
  return currentLimits(rows).map(row => {
    const used = limitPercent(row), reset = resetsIn(row.resetsAt), age = readingState(row);
    return used == null ? null : <Fact key={row.window} label={`${row.label || row.window} limit`} title={age.text}>{usedLeft(used)}{reset ? `, resets ${reset}` : ""}{age.stale && age.at ? <small>{age.text}</small> : null}</Fact>;
  });
}

function Facts({ session, ws, context }) {
  const work = useWorkStatus(session);
  const connection = useNx(state => state.connection);
  const hostName = useNx(state => state.host?.deviceName);
  const remote = isOtherPc(session);
  const folder = session.cwd && !session.noProject && !PRIVATE_CHAT_FOLDER.test(session.cwd) ? session.cwd : "";
  const target = remote ? session.pc?.id && pcTarget(session.pc.id, folder) : folder;
  const branch = ws.data?.branch || session.git_branch;
  const offline = remote ? session.pc?.online === false && "offline" : CONNECTION_WORDS[connection];
  const same = work.current === work.next;
  return (
    <dl className="nx-facts">
      <Fact label="Agent">{appName(session)}</Fact>
      <Fact label={same ? "Model" : work.active ? "Model now" : "Last model"}>{work.current === MODEL_UNKNOWN ? "Not reported" : work.current}</Fact>
      {same ? null : <Fact label="Next turn">{work.next}</Fact>}
      <Fact label="Folder" title={folder || undefined}>{folder ? folderWords(session.project || folder.split(/[\\/]/).filter(Boolean).pop(), folder) : "No folder"}
        {folder && target && session.pc?.online !== false ? <button type="button" className="nx-link" aria-label={`Open folder ${folder.split(/[\\/]/).filter(Boolean).pop()}`} onClick={() => os.openApp("files", "documents", target)}>Open</button> : null}</Fact>
      {folder && branch && branch !== "HEAD" ? <Fact label="Branch">{branch}</Fact> : null}
      {ws.error ? <Fact label="Changes">{ws.error.kind === "offline" ? "Can't reach the PC" : <ErrorNotice error={ws.error.message} />}</Fact> : null}
      <Fact label="Runs on">{session.pc?.name || session.host_device_name || (remote ? "Another PC" : hostName || "This PC")}{offline ? `, ${offline}` : ""}</Fact>
      <Fact label="Context" title={context.meter?.title}>{context.meter ? context.meter.known ? `${context.headline} full` : context.headline : "Not reported yet"}</Fact>
      <PlanLimits app={remote ? "" : session.category === "hybrid" ? session.runtime : session.app} />
    </dl>
  );
}

function RepositoryBody({ session, data }) {
  // A new chat in its own copy of this folder: the new-chat screen, already set.
  const newWorktree = () => applyUiAction("newchat.open", newCopyPreset(session, local));
  return <>
    <RepoSection data={data} />
    <div className="nx-ccard-actions"><Button size="sm" icon={Layers} title="Starts a chat in its own copy of this folder, on its own branch" onClick={newWorktree}>New chat on its own branch</Button></div>
  </>;
}

/* ---------- this PC ---------- */

function ComputerBody({ session }) {
  const gpu = useOs(state => state.indicators.gpu);
  const usage = useOs(state => state.indicators.usage);
  const bus = useOs(state => state.bus);
  const runtimes = useRuntimeReading();
  return (
    <>
      <dl className="nx-facts">
        {gpu ? <Fact label="Graphics card" title={gpu.at ? `Read ${ago(new Date(gpu.at).toISOString())}` : undefined}><NxReading reading={gpu} source="health">{gpu.busy ? `Busy${Number.isFinite(gpu.percent) ? `, ${gpu.percent}%` : ""}` : "Idle"}</NxReading></Fact> : null}
        {usage && Number.isFinite(usage.used) && Number.isFinite(usage.limit) && usage.limit > 0
          ? <Fact label={usage.label || "Plan usage"} title={limitFillWords(appName(session))}><NxReading reading={usage} source="usage">{usage.used}{usage.unit || ""} of {usage.limit}{usage.unit || ""}</NxReading></Fact> : null}
        <Fact label="Agents"><NxReading reading={runtimes?.reading || {}} source="health"><button type="button" className="nx-link" onClick={() => os.showPane("runtime", "")}>{runtimes ? `${runtimes.ready} ready on this PC` : "See which are on this PC"}</button></NxReading></Fact>
        {session.capabilities?.billing === "agent-sdk-credits" ? <Fact label="Billing">Agent SDK credit or plan limits, chosen in the chat's settings</Fact> : null}
        {bus.state === "live" ? null : <Fact label="Screen control" title="How the agent moves this window">{bus.state === "off" ? "Off" : bus.state === "offline" ? "Offline" : "Connecting…"}</Fact>}
      </dl>
      {session.capabilities?.reason ? <p className="nx-ccard-note">{chatAccessReason(session)}</p> : null}
      <div className="nx-ccard-actions"><Button size="sm" icon={Smartphone} onClick={() => os.showPane("accounts", "pcs")}>Other PCs and phones</Button></div>
    </>
  );
}

/* ---------- context ---------- */

function ContextBody({ view, facts, sessionId }) {
  return (
    <>
      {view.meter ? <ContextBar meter={view.meter} title={view.meter.known ? `${view.percentText} of the context window` : "In context now"} /> : null}
      {view.meter ? <p className={`nx-ccard-note nx-ctx-next is-${view.meter.level}`}>{view.meter.next}</p> : null}
      {view.rows.length ? (
        <ul className="nx-ccard-rows is-plain">
          {view.rows.map(row => <Row key={row.id} label={row.label} title={row.hint}>{row.value}</Row>)}
        </ul>
      ) : <p className="nx-ccard-note">{facts.status === "loading" ? "Reading this chat's usage…" : "The app hasn't reported this chat's context or token use yet."}</p>}
      {facts.error ? <p className="nx-ccard-note is-warn">{(<ErrorNotice error={facts.error} />)}</p> : null}
      <div className="nx-ccard-actions">
        <LinkButton icon={ExternalLink} onClick={() => os.showPane("usage", "")}>Usage across chats</LinkButton>
        {sessionId ? <LinkButton icon={RefreshCw} onClick={facts.refresh}>Refresh</LinkButton> : null}
      </div>
    </>
  );
}

/* ---------- in the background ---------- */

const KIND_ICON = { helper: Brain, autopilot: Activity, workflow: Layers, branch: GitBranch };
const KIND_WORD = { helper: "Helper", autopilot: "Autopilot", workflow: "Routine", branch: "Branch" };
// The run's recorded status, said plainly (the record keeps its own word).
const STATE_WORD = { running: "working", in_progress: "working", planning: "planning", queued: "starting", completed: "done", done: "done",
  blocked: "stuck", failed: "a step failed", error: "failed", stopped: "turned off", cancelled: "cancelled", waiting_approval: "waiting for you",
  waiting_input: "waiting for you", waiting_capacity: "waiting for capacity", stopping: "stopping", not_running: "not running" };
const stateWord = status => STATE_WORD[status] || String(status || "").replace(/_/g, " ");

function BackgroundBody({ view, errors }) {
  // How many things Neyvia keeps switched on (speech engine, schedules, the Claude Code add-on…), read while this card is open.
  const switched = useSwitchedOn();
  const on = switched.data ? switchedOnView(switched.data).on : null;
  return (
    <>
      {view.rows.length ? (
        <ul className="nx-ccard-tasks">
          {view.rows.slice(0, 16).map(row => (
            <li key={`${row.kind}:${row.id}`} style={{ paddingLeft: `${row.depth * 12}px` }}>
              {row.live ? <Spinner size={10} /> : <StatusDot tone={/fail|error|cancel|stopp/i.test(row.status) ? "red" : "green"} />}
              <Icon as={KIND_ICON[row.kind]} size={12} />
              <span className="nx-ccard-taskname" title={row.title}>{row.title}</span>
              <span className="nx-ccard-taskstate">{KIND_WORD[row.kind]}{row.status ? ` · ${stateWord(row.status)}` : ""}</span>
            </li>
          ))}
        </ul>
      ) : <p className="nx-ccard-note">No helpers, Autopilot or routine runs in this chat.</p>}
      {errors.filter(Boolean).map(error => <p key={error} className="nx-ccard-note is-warn">{(<ErrorNotice error={error} />)}</p>)}
      <div className="nx-ccard-actions">
        <LinkButton icon={Activity} onClick={() => os.showPane("agents", "")}>Activity</LinkButton>
        <LinkButton icon={Power} onClick={() => os.showPane("agents", "Switched on")}>
          {on == null ? "What's switched on" : on ? `${on} ${on === 1 ? "thing" : "things"} switched on` : "Nothing extra switched on"}
        </LinkButton>
      </div>
    </>
  );
}

/* ---------- the tab ---------- */

/** Details for one chat. A fold's body is only built once it is opened: several of them ask the PC something. */
export function NxChatCards({ session }) {
  const sessionId = session.id;
  const [open, toggle] = useOpenCards();
  const ws = useWorkspace(sessionId);
  const context = useNx(state => state.threads[sessionId]?.context);
  const items = useNx(state => state.threads[sessionId]?.items);
  const facts = useChatContext(sessionId, open.has("context"));
  const fixture = isFixtureId(sessionId);
  const autopilot = useAutopilotRuns(session.category === "native" && !fixture ? sessionId : null);
  const workflows = useWorkflowRuns(!fixture ? sessionId : null);
  const compactions = useMemo(() => {
    const done = (items || []).filter(item => item.kind === "compaction" && item.data?.state !== "started" && item.data?.state !== "failed");
    return done.length ? { count: done.length, last: done.at(-1).data } : null;
  }, [items]);
  const contextView = contextCard({ context, usage: facts.data?.usage, compactions, fading: facts.data?.fading, compactor: facts.data?.compactor });
  const background = backgroundCard({ helpers: session.sidebar?.agents || [], autopilot: autopilot.runs, workflows: workflows.runs });
  const problems = [autopilot.error, workflows.error].filter(Boolean);
  const fold = (id, label, body) => <Fold data-card={id} label={label} open={open.has(id)}
    onToggle={event => { if (event.currentTarget.open !== open.has(id)) toggle(id); }}>{open.has(id) ? body() : null}</Fold>;

  return (
    <div className="nx-chat-details nx-scroll">
      <MainChatKnows session={session} />
      <NxPlayPanel session={session} />
      <Facts session={session} ws={ws} context={contextView} />
      <div className="nx-chat-details-more">
        {background.rows.length || problems.length ? fold("background", `In the background, ${background.headline.toLowerCase()}`, () => <BackgroundBody view={background} errors={problems} />) : null}
        {fold("context", "What fills the context", () => <ContextBody view={contextView} facts={facts} sessionId={sessionId} />)}
        {ws.data?.repo ? fold("repository", "Repository", () => <RepositoryBody session={session} data={ws.data} />) : null}
        {fold("memory", "What Neyvia remembers here", () => <div className="nx-ccard-memory"><NxMemoryPanel key={sessionId} session={session} titled /></div>)}
        {fold("computer", "This PC", () => <ComputerBody session={session} />)}
      </div>
    </div>
  );
}
