import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, ArrowUpRight, TriangleAlert } from "lucide-react";

import "./nxSubAgents.css";
import { ProviderMark } from "./ProviderMark.jsx";
import { Icon, Spinner, StatusDot, compactTokens, local, useTick } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { followThread, isRunActive, sendMessage, steerRun, useNx } from "./nxStore.js";
import { planProgress } from "./nxPlanModel.js";
import { TaskProgress } from "./NxRunProgress.jsx";
import { UNSUPPORTED, useChildChat, useSidechain } from "./nxSubAgentThreads.js";
import { cardRow } from "./nxRunViewModel.js";
import { useRunView } from "./nxRunViewApi.js";
import { os } from "./nxOsStore.js";
import { clock, deliveryWords, isLive, lastLine, modelLabel, selfStartedFacts, statusOf, subAgentRow } from "./nxSubAgentModel.js";

// Sub-agents inside the chat that started them (orchestration lives in the chat): one row per agent with its name, what
// it is doing and for how long. Open a row for its app and model, its checklist, its result, its own thread (thinking,
// commands, replies) and a box to write to it. Nothing here is a separate screen.

const MARK = { "Claude Code": "claude", Codex: "codex", Neyvia: "neyvia", OpenCode: "opencode" };
/** Seen on screen at least once (cards far up the chat don't read anything until scrolled to). */
function useSeen(ref) {
  const [seen, setSeen] = useState(false);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof IntersectionObserver === "undefined") { setSeen(true); setVisible(true); return undefined; }
    const observer = new IntersectionObserver(([entry]) => { setVisible(entry.isIntersecting); if (entry.isIntersecting) setSeen(true); }, { rootMargin: "200px" });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return { seen, visible };
}

function SubAgentComposer({ row, parentId, lead, child, onSend }) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [notes, setNotes] = useState(() => local.get(`subagent.sent.${row.id}`, []));
  const remember = note => setNotes(current => { const next = [...current, note].slice(-6); local.set(`subagent.sent.${row.id}`, next); return next; });
  const send = async () => {
    const message = text.trim();
    if (!message || sending) return;
    setSending(true);
    try {
      let delivery;
      if (onSend) {
        delivery = await onSend(message);
      } else if (row.childId && isRunActive(child.run) && child.run?.canSteer) {
        await steerRun(row.childId, message, {});
        delivery = "steered";
      } else if (row.childId && !isRunActive(child.run) && !isLive(row)) {
        await sendMessage(row.childId, message);  // an idle chat of its own takes it as its next turn
        delivery = "new turn";
      } else {
        const result = await callNx("connected_subagent_message_command", row.childId
          ? { id: parentId, childId: row.childId, text: message }
          : { id: parentId, toolId: row.id, agentId: row.agentId, title: row.title, text: message });
        delivery = result?.delivery;
      }
      remember({ text: message, words: deliveryWords(delivery, lead), at: new Date().toISOString() });
      setText("");
    } catch (error) {
      remember({ text: message, words: UNSUPPORTED.test(error?.message || "") ? "Not sent: this PC's Neyvia can't write to sub-agents until its next update." : `Not sent: ${error?.message || "the agent didn't take it."}`, failed: true, at: new Date().toISOString() });
    } finally { setSending(false); }
  };
  return (
    <div className="nx-subagent-write">
      {notes.length ? (
        <ol className="nx-subagent-sent" aria-label={`Your messages to ${row.title}`}>
          {notes.map(note => (
            <li key={note.at} className={note.failed ? "is-failed" : ""}>
              <span className="nx-subagent-sent-text">{note.text}</span>
              <span className="nx-subagent-sent-how">{note.words}</span>
            </li>
          ))}
        </ol>
      ) : null}
      <div className="nx-subagent-compose">
        <textarea className="nx-subagent-input" rows={1} value={text} disabled={sending} aria-label={`Write to ${row.title}`}
          placeholder={isLive(row) ? `Steer ${row.title}…` : `Write to ${row.title}…`}
          onChange={event => setText(event.target.value)}
          onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void send(); } }} />
        <button type="button" className="nx-subagent-send" disabled={!text.trim() || sending} onClick={() => void send()} aria-label="Send to this agent">
          {sending ? <Spinner size={12} /> : <Icon as={ArrowUp} size={14} />}
        </button>
      </div>
      {!row.childId ? <p className="nx-subagent-hint">Goes to {lead}, addressed to this agent, to pass on.</p> : null}
    </div>
  );
}

/** The sub-agent's own thread, scrolled to its newest step; earlier steps on request. */
function SubThread({ sub, row, ThreadItems, appName }) {
  const scroller = useRef(null);
  const stuck = useRef(true);
  const last = sub.items.at(-1);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && stuck.current) element.scrollTop = element.scrollHeight;
  }, [sub.items.length, last?.id, String(last?.data?.text || last?.data?.summary || last?.data?.output || "").length]);
  return (
    <div className="nx-subagent-thread nx-scroll" ref={scroller} tabIndex={0} aria-label={`${row.title}: its own thread`}
      onScroll={event => { const element = event.currentTarget; stuck.current = element.scrollHeight - element.scrollTop - element.clientHeight < 60; }}>
      {sub.hasEarlier && sub.loadEarlier ? <button type="button" className="nx-earlier" onClick={() => void sub.loadEarlier()}>Show earlier steps</button> : null}
      {sub.items.length ? <ThreadItems items={sub.items} scope={`sub.${row.id}`} appName={appName} live={isLive(row)} />
        : sub.status === "ready" ? <p className="nx-notice">Nothing written yet.</p>
        : sub.error ? null : <p className="nx-subagent-loading"><Spinner size={11} /> Reading its thread…</p>}
    </div>
  );
}

function openChat(id) {
  const params = new URLSearchParams(window.location.search);
  params.set("chat", id); params.delete("view");
  window.history.pushState(null, "", `${window.location.pathname}?${params}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** True for about a second after a live card ends: the card settles once, where it is (no replay on a reload). */
function useSettling(live) {
  const was = useRef(live);
  const [settling, setSettling] = useState(false);
  useEffect(() => {
    if (was.current && !live) {
      setSettling(true);
      const timer = setTimeout(() => setSettling(false), 1100);
      was.current = live;
      return () => clearTimeout(timer);
    }
    was.current = live;
    return undefined;
  }, [live]);
  return settling;
}

const firstResultLine = text => String(text || "").split(/\n+/).map(line => line.replace(/^[#>*\-\s]+|\*+$/g, "").trim()).find(Boolean) || "";

/** `peek`: shown under the row (the run deck's last output and images). A row the run view already
 *  summarised (`row.summarised`) reads its own transcript only once opened, so a long roster stays cheap. */
export function SubAgentCard({ row, parentId, lead, now, ThreadItems, appName, peek = null }) {
  const ref = useRef(null);
  const { seen, visible } = useSeen(ref);
  const [open, setOpen] = useState(() => Boolean(local.get(`subagent.open.${row.id}`, false)));
  const live = isLive(row);
  const peeks = !row.summarised;
  const sidechain = useSidechain(row, parentId, { enabled: !row.childId && row.readable && (open || (seen && peeks)), live: live && (open || (visible && peeks)), open });
  const child = useChildChat(row.childId, { enabled: Boolean(row.childId) && (open || (seen && peeks)), live: live && (open || (visible && peeks)) });
  const sub = row.childId ? child : sidechain;
  const observed = row.now ? { kind: "step", text: row.summarised && !row.lastActionRunning ? `Last step: ${row.now}` : row.now, running: row.summarised ? live && row.lastActionRunning === true : live } : null;
  const settling = useSettling(live);
  // Finished: its result takes the same one-line slot (no height change), one click from the whole of it.
  const result = !live && (row.status === "ok" || row.status === "error") && row.result ? { kind: row.status === "ok" ? "done" : "failed", text: firstResultLine(row.result) } : null;
  const blocker = live && row.blocker ? { kind: "failed", text: row.blocker } : null;
  const line = blocker || result || (row.summarised ? observed || lastLine(sub.items) : lastLine(sub.items) || observed)
    || (row.terminalId ? { kind: "step", text: "Running in a Neyvia terminal" } : null);
  const reportedPlan = row.plan || (row.progress?.kind === "plan" ? { items: row.progress.points } : null);
  const progress = planProgress(sub.plan || reportedPlan);
  const { tone, word } = statusOf(row.status);
  const toggle = () => { setOpen(!open); local.set(`subagent.open.${row.id}`, open ? null : true); };
  return (
    <article ref={ref} data-nx-subagent={row.id} data-nx-helper={row.helperId || undefined}
      className={`nx-subagent is-${row.status}${open ? " is-open" : ""}${live ? " is-live" : ""}${settling ? " is-settling" : ""}${row.helperId || row.where ? " is-helper" : ""}`}>
      <button type="button" className="nx-subagent-head" aria-expanded={open} onClick={toggle}
        title={open ? "Fold" : result ? "Open result" : "Open what it is doing"}>
        <span className="nx-subagent-mark"><ProviderMark id={MARK[row.harness] || "neyvia"} size={16} /></span>
        <span className="nx-subagent-title">{row.title}</span>
        <span className={`nx-subagent-line is-${line?.kind || "none"}${line?.running ? " is-running" : ""}`} aria-live={live ? "polite" : undefined}>
          {line ? <span key={line.text} className="nx-subagent-line-text">{line.text}</span> : null}
        </span>
        <span className={`nx-subagent-state is-${tone}`}>{live ? <Spinner size={10} /> : row.status === "error" ? <StatusDot tone={tone} /> : null}<span>{word}</span></span>
        <span className="nx-subagent-clock" aria-label="Elapsed">{clock(row, now)}</span>
        <DisclosureIcon open={open} />
      </button>
      {peek}
      {open ? <SubAgentBody sub={sub} row={row} parentId={parentId} lead={lead} child={child} ThreadItems={ThreadItems} appName={appName}
        facts={<SubAgentFacts row={row} sub={sub} progress={progress} live={live} now={now} />} /> : null}
    </article>
  );
}

/** An open row's first lines: which app and model, how far along its own checklist is, and its terminal. */
function SubAgentFacts({ row, sub, progress, live, now }) {
  const ratio = progress.total ? progress.done / progress.total : row.status === "ok" ? 1 : 0;
  const meta = [row.harness + (row.type && row.type !== "general-purpose" ? ` · ${row.type}` : ""), row.model ? modelLabel(row.model) : null, row.effort,
    row.parentTitle ? `Under ${row.parentTitle}` : null,
    row.toolCount != null ? `${row.toolCount} ${row.toolCount === 1 ? "step" : "steps"}` : null,
    row.tokens != null ? `${compactTokens(row.tokens)} tokens` : null].filter(Boolean).join(" · ");
  return (
    <div className="nx-subagent-facts">
      <p className="nx-subagent-meta">
        <span title="Tokens: its context at its last call plus everything it wrote, as the app reported">{meta}</span>
        {row.terminalId ? <button type="button" className="nx-link" onClick={() => os.showPane("terminal", `terminal:${row.terminalId}`)}>Watch its terminal</button> : null}
      </p>
      {progress.total || live ? (
        <span className={`nx-subagent-bar${live && !progress.total ? " is-sweep" : ""}${row.status === "ok" ? " is-done" : row.status === "error" ? " is-error" : ""}`}
          role="progressbar" aria-label={`${row.title} progress`} aria-valuemin={0} aria-valuemax={100}
          aria-valuenow={progress.total || !live ? Math.round(ratio * 100) : undefined} aria-valuetext={!progress.total && live ? "Working" : undefined}>
          <i style={{ "--nx-sub-ratio": ratio }} />
        </span>
      ) : null}
      <TaskProgress row={{ ...row, status: row.status === "ok" ? "done" : row.status, progress: { kind: "plan", points: progress.items }, lastActiveAt: sub.items.at(-1)?.at || row.lastActiveAt }} now={now} />
    </div>
  );
}

function SubAgentBody({ sub, row, parentId, lead, child, ThreadItems, appName, className = "", onSend, facts = null }) {
  return (
    <div className={`nx-subagent-body ${className}`}>
      {facts}
      {sub.error ? <p className="nx-notice is-error"><Icon as={TriangleAlert} size={13} />{(<ErrorNotice error={sub.error} />)}</p> : null}
      {row.result && !isLive(row) ? (
        <section className={`nx-subagent-result is-${row.status}`} aria-label={`${row.title}: its result`}>
          <h4>{row.status === "error" ? "What went wrong" : "Its result"}</h4>
          <div className="nx-subagent-result-text">{row.result}</div>
        </section>
      ) : null}
      {row.readable ? <SubThread sub={sub} row={row} ThreadItems={ThreadItems} appName={row.harness} />
        : <p className="nx-notice">{row.mission ? "Its chat opens here once its run starts." : `${appName} doesn't keep this agent's own thread; its result shows in the chat when it finishes.`}</p>}
      {row.childId ? (
        <button type="button" className="nx-tool-open" onClick={() => openChat(row.childId)}><Icon as={ArrowUpRight} size={12} />Open its chat</button>
      ) : null}
      {row.readable ? <SubAgentComposer row={row} parentId={parentId} lead={lead} child={child} onSend={onSend} /> : null}
    </div>
  );
}

/** An opened card on the run board: the agent's own thread, followed while it works, and a box to write to it. */
export function SubAgentDetail({ row, parentId, lead, ThreadItems, appName, onSend }) {
  const live = isLive(row);
  const sidechain = useSidechain(row, parentId, { enabled: !row.childId && row.readable, live, open: true });
  const child = useChildChat(row.childId, { enabled: Boolean(row.childId), live });
  const sub = row.childId ? child : sidechain;
  return <SubAgentBody sub={sub} row={row} parentId={parentId} lead={lead} child={child} ThreadItems={ThreadItems} appName={appName} className="is-board" onSend={onSend} />;
}

export { openChat };

/** Every sub-agent one stretch of the chat started, as live cards. `following`: the chat is already re-read. */
export function NxSubAgents({ items, all, sessionId, appName, following, ThreadItems }) {
  const session = useNx(state => state.sessions[sessionId]);
  const sessions = useNx(state => state.sessions);
  const parentApp = session?.app || (String(sessionId).split(":")[1]) || "neyvia";
  const { view } = useRunView(sessionId, { working: following });
  const rows = useMemo(() => { const claimed = new Set(); return items.flatMap(item => {
    const agents = view?.agents || [];
    const helper = item.data?.agent?.helper ? item.data.agent : null;
    let direct = agents.filter(agent => !agent.parentAgent && (agent.toolId === item.id || (helper?.helperId && agent.helperId === helper.helperId)
      || (/work_start$/.test(item.data?.name || "") && agent.source === "main-chat-work")));
    // A codex exec the agent ran itself: the CLI chat that reported in under this chat by lineage, started at that step.
    if (!direct.length && helper?.selfStarted) {
      const at = Date.parse(item.at || "") || 0;
      const linked = agents.filter(agent => agent.source === "linked" && !claimed.has(agent.id) && (Date.parse(agent.startedAt || "") || 0) >= at - 10000);
      direct = linked.slice(0, 1);
    }
    for (const agent of direct) claimed.add(agent.id);
    if (direct.length) {
      const ids = new Set(direct.map(agent => agent.id));
      for (let added = true; added;) {
        added = false;
        for (const agent of agents) if (ids.has(agent.parentAgent) && !ids.has(agent.id)) { ids.add(agent.id); added = true; }
      }
      return agents.filter(agent => ids.has(agent.id)).map(agent => ({ ...cardRow(agent), parentTitle: agents.find(parent => parent.id === agent.parentAgent)?.title,
        ...(helper?.selfStarted ? selfStartedFacts(item.data) : {}) }));
    }
    return [subAgentRow(item, { parentId: sessionId, parentApp, items: all, sessions })];
  }); }, [items, all, sessionId, parentApp, sessions, view]);
  const live = rows.filter(isLive).length;
  useTick(live > 0, 1000);
  // Sub-agents outlive the parent's turn: keep its record fresh while any of them works and nothing else re-reads it.
  useEffect(() => {
    if (!live || following) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void followThread(sessionId); }, 4000);
    return () => clearInterval(timer);
  }, [live, following, sessionId]);
  const now = Date.now();
  const done = rows.filter(row => row.status === "ok").length;
  const failed = rows.filter(row => row.status === "error").length;
  return (
    <section className="nx-subagents" aria-label="Sub-agents">
      {rows.length > 1 ? (
        <header className="nx-subagents-head">
          <span>{[`${rows.length} agents`, live ? `${live} working` : "", done ? `${done} done` : ""].filter(Boolean).join(" · ")}</span>
          {failed ? <span className="is-red">{failed} failed</span> : null}
        </header>
      ) : null}
      {rows.map(row => <SubAgentCard key={row.id} row={row} parentId={sessionId} lead={appName} now={now} ThreadItems={ThreadItems} appName={appName} />)}
    </section>
  );
}
