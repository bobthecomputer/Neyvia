import { DisclosureIcon } from "./NxDisclosure.jsx";
import { lazy, memo, Suspense, useEffect, useRef, useState } from "react";
import { m } from "motion/react";
import { useOs } from "./nxOsStore.js";
import { SPRING } from "./nxSpring.js";
import { ArchiveRestore, Infinity as Endless } from "lucide-react";

import { ProviderMark } from "./ProviderMark.jsx";
import { Icon, local, shortTime, withModifier } from "./nxPrimitives.jsx";
import { sessionAction } from "./nxBus.js";
import { basename, looseFolderName } from "./nxSidebarModel.js";
import { NxChatRowMenu } from "./NxChatRowMenu.jsx";
import { SortChip } from "./NxSidebarSort.jsx";
import { homeActivity } from './nxPhoneOverviewModel.js';
import { openQuestion, overviewActivity } from './nxOverviewPresentation.js';
import { useObserved } from './nxSidebarObserve.js';
import { rowTitleParts } from './nxRowTitle.js';
import { openThread, useNx } from './nxStore.js';
import { providerName, rowIdentity, recognitionStep } from './nxRowRecognition.js';
import { streamLive, useChatEstimate } from './NxTimers.jsx';
import { timerReading } from './nxTimerModel.js';
import { useWorkStatus } from './NxWorkStatus.jsx';
import { activityAt, inlineQuestion, liveWork } from './nxLiveWorkModel.js';
import { needsReason } from './nxNeedsReason.js';
import { folderWords } from './nxFolderWords.js';
import { keepPlace } from './nxRowPlace.js';

// The chat list. Every chat is one line: whose it is, its name, when it last moved. Everything starts on one edge, so
// the names read as one column. What a chat is doing, its folder and its last reply are in the row's tooltip, on Home
// and in the chat; the row itself only says what its heading does not.

const QuestionCard = lazy(() => import("./NxThread.jsx").then(module => ({ default: module.PendingCard })));
const ROWS_PER_BRANCH = 6;

export function markFor(session) {
  if (!session) return "neyvia";
  if (session.category === "native") return "neyvia";
  if (session.category === "hybrid") return session.runtime || "neyvia";
  return session.app === "claude-code" ? "claude" : session.app;
}

export function appLabel(app) {
  return app ? providerName(app) : '';
}

export function statusLine(session, now) {
  const activity = overviewActivity(session);
  if (activity.waiting) return { tone: 'waiting', text: `Waiting on: ${activity.waiting}` };
  const work = liveWork(session, session.run, session.loadedThread, { now });
  return work.active || work.kind === 'error' || work.label === 'Stopped'
    ? { tone: work.tone, text: work.label } : null;
}

/** What a chat is up to, in one word, and the row's own kind of it. "" = nothing to say. */
function stateWord(work, stale) {
  if (stale) return "";
  if (work.kind === "waiting_user") return "Needs you";
  if (work.kind === "error") return "Failed";
  if (work.kind === "waiting") return "Waiting";
  return work.active ? "Working" : work.label === "Stopped" ? "Stopped" : "";
}
// What a heading already says about every row under it.
const SAID = { working: "Working", "needs-you": "Needs you" };

/** What the tooltip says: the whole name, what it is on, whose it is and where. Nothing a person needs is only here. */
function rowDetail({ session, work, step, last, plan, question }) {
  const { provider, project } = rowIdentity(session);
  const terminal = session.background ? `, started from a terminal${session.cwd ? ` in ${basename(session.cwd)}` : ""}` : "";
  return [
    session.title || "Untitled chat",
    [question ? "Finished with a question" : work.label !== "Idle" ? work.label : "", plan ? `step ${plan.done} of ${plan.total}` : "", step].filter(Boolean).join(" · "),
    `${provider} · ${project}${terminal}`,
    session.pc ? `On ${session.pc.name}${session.pc.online ? "" : ", offline right now"}` : "",
    last > 0 ? `Last activity ${new Date(last).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : "",
  ].filter(Boolean).join("\n");
}

/** The plan a working chat published (neyvia.plan.update, carried on its overview row): steps done, total, current. */
export function planProgress(source) {
  const items = Array.isArray(source?.plan?.items) ? source.plan.items : [];
  if (items.length < 2) return null;
  const done = items.filter(item => item.status === "completed").length;
  const current = items.find(item => item.status === "in_progress");
  return { done, total: items.length, text: String(current?.text || "").trim() };
}

/** A step that is only a tool id ("neyvia.cl", "terminal.exec") reads as what it is doing, in words. */
function toolWords(text) {
  const value = String(text || "").trim();
  if (!/^[\w-]+(?:\.[\w-]+)+$/.test(value)) return value;
  return /terminal|exec|shell|command/i.test(value) ? "Running a command" : /search|grep|find/i.test(value) ? "Searching" : /read|load|describe|observe/i.test(value) ? "Reading" : "Using Neyvia's tools";
}

/** The overview's activity words when they are prose, not a command line or a path. */
function plainActivity(text) {
  const value = String(text || "").trim();
  // A failed read of the step ("Activity unavailable: …") says nothing about the chat; the row keeps its status alone.
  if (/^Activity unavailable:/i.test(value)) return "";
  if (!value || value.length > 160 || /(?:[A-Z]:[\\/]|^\$|^(?:npm|git|python|node|cd|rg|ls|Get-|Set-)\b)/.test(value)) return "";
  return value;
}

/** A row's title; "Project · name" shortens the project, never the '·' or the name after it (nxRowTitle.js). */
function RowTitle({ title }) {
  const parts = rowTitleParts(title);
  return <span className={`nx-row-title${parts ? " is-split" : ""}`}>
    {parts ? <><span className="nx-row-title-head">{parts.head}</span><span className="nx-row-title-tail">· {parts.tail}</span></> : title}
  </span>;
}

/** A working chat's row stays still; a light crosses its foot once when it starts a new step. */
function StepBeat({ step }) {
  const seen = useRef(step);
  const [beat, setBeat] = useState(0);
  useEffect(() => {
    if (step && seen.current && step !== seen.current) setBeat(count => count + 1);
    if (step) seen.current = step;
  }, [step]);
  return beat ? <span key={beat} className="nx-row-beat" aria-hidden="true" /> : null;
}

/** Plain words for an agent count: ["3 helpers", "1 working", "1 failed"]. */
export function agentWords(summary) {
  const parts = [`${summary.total} helper${summary.total === 1 ? "" : "s"}`];
  if (summary.running) parts.push(`${summary.running} working`);
  if (summary.failed) parts.push(`${summary.failed} failed`);
  return parts;
}

const childOf = (nodes, id) => {
  for (const node of nodes || []) { const found = node.sessionId === id ? node : childOf(node.children, id); if (found) return found; }
  return null;
};

/** The question a chat waits on, answered here: the row's menu opens it, the chat is not opened. */
function RowQuestion({ session, onOpen, onClose }) {
  const thread = useNx(state => state.listThreads[session.id]);
  const run = useNx(state => state.runs[session.id]);
  const request = inlineQuestion(session.attention, run?.pendingRequest || thread?.pendingRequest);
  useEffect(() => { void openThread(session.id); }, [session.id, session.attention?.requestId]);
  return <div className="nx-side-answer">
    {request ? <Suspense fallback={<p className="nx-side-answer-note">Reading the question…</p>}>
      <QuestionCard sessionId={session.id} request={request} appName={appLabel(session.app)} compact />
    </Suspense> : <p className="nx-side-answer-note">{thread?.status === "error" ? "Could not read the question." : "Reading the question…"}</p>}
    <span className="nx-side-answer-foot">
      {thread?.status === "error" ? <button type="button" className="nx-link" onClick={onOpen}>Open the chat</button> : null}
      <button type="button" className="nx-link" onClick={onClose}>Close</button>
    </span>
  </div>;
}

export const Leaf = memo(function Leaf({ leaf, active, activeId = "", onSelect, now, lane = "", main = false }) {
  const { session, agents = [] } = leaf;
  const work = useWorkStatus(session);
  const searching = useNx(state => Boolean(state.list.query));
  const thread = useNx(state => state.listThreads[session.id]);
  const run = useNx(state => state.runs[session.id]);
  const source = useObserved(state => state.liveById[session.id]);
  const estimate = useChatEstimate(session.id);
  const [answering, setAnswering] = useState(false);
  const [menu, setMenu] = useState(false);
  const asking = work.kind === "waiting_user" && session.attention?.kind === "question";
  const question = work.active || work.kind === "error" ? "" : openQuestion(session, now); // it ended its turn on one: no request, but not simply done
  useEffect(() => { if (!asking) setAnswering(false); }, [asking]);

  const state = work.moving ? "running" : work.kind === "waiting_user" ? "needs" : work.kind === "error" ? "error" : "ok";
  const plan = work.moving ? planProgress(source) : null;
  // A chat waiting on the person says what for ("Approve: npm run clean", "Answer: Which slot?").
  const step = work.kind === 'waiting_user' ? needsReason(session, { waiting: true, thread, run: run || session.run }) || plainActivity(session.attention?.text)
    : work.moving ? plan?.text || plainActivity(source?.activity) || toolWords(recognitionStep(homeActivity(session, thread, run, source))) : question || plainActivity(session.attention?.reason);
  const last = activityAt({ ...session, run: run || session.run, loadedThread: thread || session.loadedThread });
  const word = stateWord(work, session.inventory_stale) || (question ? "Question" : "");
  const said = word && SAID[lane] === word;
  const reading = estimate && work.moving ? timerReading(estimate.timer, Date.now(), estimate.at, streamLive()) : null;
  const left = reading?.running && reading.remaining > 0 && !reading.overdue ? `${Math.max(1, Math.ceil(reading.remaining / 60))} min left` : "";
  // At the end of the line, the one thing worth a glance: the plan's count, the time left, a state the heading does not
  // give, or else when it last moved. Under "Working" that would be "now" on every row, so the name takes the room.
  const end = plan ? <span className="nx-row-plan">{plan.done}/{plan.total}</span>
    : left ? <span className="nx-row-eta" data-chat-estimate={session.id}>{left}</span>
    : word && !said ? <span className={`nx-row-state is-${question ? "gold" : work.tone}`}>{word}</span>
    : word === "Working" ? null
    : last > 0 ? <time dateTime={new Date(last).toISOString()}>{shortTime(last, now)}</time> : null;
  // Only while searching: the words that matched, because the name alone would not say why the chat is here.
  const line = searching && session.search_excerpt ? session.search_excerpt : "";
  const hit = line ? session.search_item : null;
  const folder = lane === 'loose' && !session.pc && !line ? looseFolderName(session) : '';
  // Bold is for an answer you have not read; a chat still writing one is not bold, or every working row would be.
  const unread = session.unread && !work.moving && !active;
  const child = !active && activeId ? childOf(agents, activeId) : null;
  const title = main ? "Main chat" : session.title || "Untitled chat";
  // A row that changes lane glides to its new place (layoutId); reduced motion makes it a jump.
  return (
    <m.div layout="position" layoutId={`nx-leaf-${session.id}`} transition={SPRING.settle}
      className={`nx-leaf is-${state}`} data-session-id={session.id}>
      <div className="nx-leaf-head" onContextMenu={event => { event.preventDefault(); setMenu(true); }}>
        <button type="button" data-roving data-nx-morph="chat" aria-current={active ? "page" : undefined}
          className={`nx-row${active ? " is-active" : ""}${unread ? " is-unread" : ""}`}
          title={main ? "One chat that reads what your other chats did" : rowDetail({ session, work, step, last, plan, question })}
          /* A mouse press opens the chat as the button goes down, like a mail list: the click that follows picks the
             same chat and changes nothing. Keyboard, touch and pen keep the click (a finger may only be scrolling). */
          onPointerDown={event => { if (!hit && event.pointerType === "mouse" && event.button === 0 && !withModifier(event)) onSelect(session.id); }}
          onClick={() => onSelect(session.id, hit)}>
          {active ? <m.span layoutId="nx-row-active" className="nx-row-bar" transition={SPRING.settle} aria-hidden="true" /> : null}
          <span className="nx-row-mark">{main ? <Icon as={Endless} size={16} /> : <ProviderMark id={markFor(session)} size={16} />}</span>
          <span className="nx-row-main">
            <RowTitle title={title} />
            {folder ? <span className="nx-row-pc"><span>{folderWords(folder, session.cwd)}</span></span> : null}
            {session.pc ? (
              <span className="nx-row-pc">
                <span>{session.pc.name}</span>
                {!session.pc.online ? <span>Offline</span> : null}
              </span>
            ) : null}
            {line ? <span className="nx-row-step">{line}</span> : null}
          </span>
          {unread ? <span className="nx-visually-hidden">Unread</span> : null}
          {said ? <span className="nx-visually-hidden">{word}</span> : null}
          {end ? <span className="nx-row-end">{end}</span> : null}
          <StepBeat step={work.moving ? plan ? `${plan.done}/${plan.total} ${plan.text}` : step : ''} />
        </button>
        <span className="nx-leaf-actions">
          <NxChatRowMenu session={session} open={menu} onOpen={setMenu} onAnswer={asking ? () => setAnswering(true) : null} />
        </span>
      </div>
      {/* A helper's own chat hangs under the chat that started it, so the chat you have open is always in the list. */}
      {child ? <button type="button" data-roving className="nx-row is-child is-active" aria-current="page" onClick={() => onSelect(child.sessionId)}
        title={`${child.title || "Helper"}: started by “${title}”`}><span className="nx-row-main"><RowTitle title={child.title || "Helper"} /></span></button> : null}
      {answering ? <RowQuestion session={session} onOpen={() => onSelect(session.id)} onClose={() => setAnswering(false)} /> : null}
    </m.div>
  );
});

/** The main chat before there is one, and while the PC is still being asked: the same row, so nothing moves later. */
export function MainChatStart({ loading, current, onOpen }) {
  return <div className="nx-leaf"><div className="nx-leaf-head">
    <button type="button" data-roving className={`nx-row${current ? " is-active" : ""}`} disabled={loading} aria-busy={loading || undefined} aria-current={current ? "page" : undefined} onClick={onOpen}
      title="One chat that reads what your other chats did">
      <span className="nx-row-mark"><Icon as={Endless} size={16} /></span>
      <span className="nx-row-main"><span className="nx-row-title">Main chat</span></span>
    </button>
  </div></div>;
}

/**
 * A heading with rows under it. A lane's chevron follows its name and shows when the lane is folded or pointed at; a
 * project's sits where a chat has its mark, so every name starts on the same edge. `reveal` opens it once, when the
 * chat you open is inside; folding it again is up to you.
 */
export function Section({ id, title, tail = "", tone, count, children, defaultOpen = true, action = null, hint = undefined, reveal = false, project = false }) {
  const [open, setOpen] = useState(() => local.get(`side.open.${id}`, defaultOpen));
  useEffect(() => { if (reveal) setOpen(true); }, [reveal]);
  // A project's position can change after a refresh. Keep the person's
  // explicit choice even when it matched the default at the time.
  const turn = value => { setOpen(value); local.set(`side.open.${id}`, value); };
  const onKeyDown = event => {
    if (withModifier(event) || event.key !== (open ? "ArrowLeft" : "ArrowRight")) return;
    event.preventDefault(); turn(!open);
  };
  const name = `${title}${tail ? ` ${tail}` : ""}`;
  return (
    <section className={`nx-side-section${tone ? ` is-${tone}` : ""}${project ? " is-project" : ""}`} role="group" aria-label={name}>
      <div className="nx-side-section-row">
        <button type="button" className="nx-side-section-head" aria-expanded={open} title={hint} data-roving={project || undefined}
          onKeyDown={onKeyDown} onClick={() => turn(!open)}>
          {project ? <DisclosureIcon open={open} /> : null}
          <span className="nx-side-section-title">{tail ? <><span>{title}</span><span>{tail}</span></> : title}</span>
          {project ? null : <DisclosureIcon open={open} />}
          {count && !open ? <span className="nx-side-section-count">{count}</span> : null}
        </button>
        {action}
      </div>
      {open ? <div className="nx-side-section-body">{children}</div> : null}
    </section>
  );
}

/** Some rows and a way to the rest. The chat you have open is always among them. */
export function Leaves({ leaves, limit = ROWS_PER_BRANCH, lane, activeId, onSelect, now }) {
  const [all, setAll] = useState(false);
  const first = all ? leaves : leaves.slice(0, limit);
  const open = leaves.find(leaf => leaf.session.id === activeId);
  const shown = open && !first.includes(open) ? [...first, open] : first;
  return <>
    {/* Only a row with helper chats needs the open chat's id (to show the one open under it): the others keep their drawing. */}
    {shown.map(leaf => <Leaf key={leaf.session.id} leaf={leaf} lane={lane} active={leaf.session.id === activeId} activeId={leaf.agents?.length ? activeId : ""} onSelect={onSelect} now={now} />)}
    {leaves.length > limit ? <button type="button" data-roving className="nx-row-more" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show ${leaves.length - limit} more`}</button> : null}
  </>;
}

const holds = (leaves, id) => Boolean(id) && leaves.some(leaf => leaf.session.id === id || childOf(leaf.agents, id));

export function Branch({ branch, ...list }) {
  const [first, ...rest] = branch.family || [branch.name];
  return (
    <Section id={`p.${branch.name}`} project title={folderWords(first)} tail={rest.length ? `and ${rest.length} more` : ""} count={branch.sessions.length}
      defaultOpen={Boolean(branch.defaultOpen)} reveal={holds(branch.sessions, list.activeId)}
      hint={branch.family ? `${branch.family.length} folders whose names start the same: ${branch.family.map(name => folderWords(name)).join(", ")}`
        : branch.subject ? "Sorted by subject. Nothing was moved on disk."
        : branch.background ? "Started from the command line, whatever their folder" : branch.path || undefined}>
      <Leaves leaves={branch.sessions} {...list} />
    </Section>
  );
}

export function NoFolder({ groups, rows, order = "", ...list }) {
  const sort = useOs(state => state.prefs?.settings?.sidebarSort === true); // only where the model that sorts is here
  const leaves = [...groups.images, ...groups.quick, ...groups.other].sort((a, b) => order === "name" ? (a.session.title || "").localeCompare(b.session.title || "") : activityAt(b.session) - activityAt(a.session));
  if (!leaves.length) return null;
  return (
    <Section id="nofolder" project title="Other chats" count={leaves.length} reveal={holds(leaves, list.activeId)} action={sort ? <SortChip leaves={leaves} rows={rows} /> : null}
      hint="Chats outside a project, including chats in ordinary folders.">
      <Leaves leaves={leaves} lane="loose" {...list} />
    </Section>
  );
}

/** `found`: the archived chats a search matched, open under the other results, each with the words that matched. */
export function ArchivedChats({ sessions, activeId = "", onSelect, now, found = false }) {
  const [all, setAll] = useState(false);
  if (!sessions.length) return null;
  const rows = [...sessions].sort((a, b) => activityAt(b) - activityAt(a)), limit = found ? 30 : ROWS_PER_BRANCH;
  const first = all ? rows : rows.slice(0, limit), open = rows.find(session => session.id === activeId), shown = open && !first.includes(open) ? [...first, open] : first;
  const restore = (event, id) => { keepPlace(event.currentTarget); void sessionAction(id, "archive", { archived: false }, { archived: false }); };
  return (
    <Section key={found ? "found" : "all"} id={found ? "fallen-found" : "fallen"} project title="Archived" count={sessions.length} defaultOpen={found} reveal={Boolean(open)}
      hint="Nothing is deleted. Restore puts a chat back in the list.">
      {shown.map(session => (
        <div key={session.id} className="nx-leaf"><div className="nx-leaf-head">
          <button type="button" data-roving aria-current={session.id === activeId ? "page" : undefined} className={`nx-row is-archived${session.id === activeId ? " is-active" : ""}`}
            onClick={() => onSelect(session.id, found && session.search_excerpt ? session.search_item : null)} title={session.title}>
            {session.id === activeId ? <m.span layoutId="nx-row-active" className="nx-row-bar" transition={SPRING.settle} aria-hidden="true" /> : null}
            <span className="nx-row-mark"><ProviderMark id={markFor(session)} size={16} /></span>
            <span className="nx-row-main"><RowTitle title={session.title || "Untitled chat"} />{found && session.search_excerpt ? <span className="nx-row-step">{session.search_excerpt}</span> : null}</span>
            <span className="nx-row-end"><time>{shortTime(Date.parse(session.updated_at || ""), now)}</time></span>
          </button>
          <span className="nx-leaf-actions"><button type="button" className="nx-leaf-act" aria-label={`Restore ${session.title || "this chat"}`} title="Restore"
            onClick={event => restore(event, session.id)}><Icon as={ArchiveRestore} size={15} /></button></span>
        </div></div>
      ))}
      {rows.length > limit ? <button type="button" data-roving className="nx-row-more" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show ${rows.length - limit} more`}</button> : null}
    </Section>
  );
}
