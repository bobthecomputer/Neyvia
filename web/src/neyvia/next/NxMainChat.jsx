import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, ArrowUpRight, Infinity as Endless, Repeat } from "lucide-react";

import "./nxMainChat.css";
import { callNx } from "./nxApi.js";
import { Button, Icon, Spinner, local } from "./nxPrimitives.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { useNx, getNx, subscribeNx } from "./nxStore.js";
import { refreshClock, subscribeSummaryChanges } from './nxSummaryCadence.js';
import { os, useOs } from "./nxOsStore.js";
import { feedLine, turnOutcome } from './nxMainChatModel.js';
import { MainChatDayCards } from "./NxTodayCard.jsx";
import { Leaf, MainChatStart } from "./NxSidebarParts.jsx";
export { feedLine } from './nxMainChatModel.js';

// The main chat (src/grant_agent/main_chat.py): one chat that never ends. Every run your other chats finish lands
// in its feed, one line each, and it reads that feed before each reply, so you can ask it what happened anywhere,
// have it open, steer or start chats, and spot the same failure twice. New chat still splits work as before.
// A failure that came back with a similar error shows as "Same failure twice"; one click asks the main chat to work
// out the fix and save it for every chat (neyvia.memory.remember). Nothing is saved unless you click.

const FIRST = "Catch me up: what did my chats do, what failed, and what needs me now?";
const MARK = { Codex: "codex", "Claude Code": "claude", OpenCode: "opencode", Neyvia: "neyvia" };

let cache = null;
let stopWatching = null;
const listeners = new Set();

async function refresh() {
  try {
    cache = await callNx("connected_main_chat_command", { action: "get", limit: 40 });
  } catch (error) {
    cache = cache || { exists: false, error: error?.message || "The main chat could not be read." };
  }
  for (const listener of listeners) listener(cache);
  return cache;
}

/** The main chat's id and its newest feed lines, shared by the sidebar and the side panel. */
export function useMainChat() {
  const [data, setData] = useState(cache);
  useEffect(() => {
    listeners.add(setData);
    if (!cache) void refresh();
    if (!stopWatching) {
      const clock = refreshClock(refresh);
      let sessions, runs;
      const active = () => {
        const current = getNx();
        if (sessions === current.sessions && runs === current.runs) return;
        sessions = current.sessions; runs = current.runs;
        clock.setActive(Object.values(sessions).some(row => row?.status === 'working') || Object.values(runs).some(row => ['running', 'queued'].includes(row?.state)));
      };
      active();
      const unsubscribe = subscribeNx(active);
      const unwatch = subscribeSummaryChanges((_id, event) => {
        if (['digest.updated', 'run.state'].includes(event.type)) clock.nudge();
      });
      const visible = () => { if (!document.hidden) clock.nudge(); };
      document.addEventListener('visibilitychange', visible);
      stopWatching = () => { clock.stop(); unsubscribe(); unwatch(); document.removeEventListener('visibilitychange', visible); };
    }
    return () => {
      listeners.delete(setData);
      if (!listeners.size && stopWatching) { stopWatching(); stopWatching = null; }
    };
  }, []);
  return data;
}

/** Feed stamps are UTC minutes ("2026-10-19T10:05"); show them in local time. */
function clock(at) {
  const when = new Date(/Z|[+-]\d\d:?\d\d$/.test(String(at || "")) ? at : `${at}Z`);
  return Number.isNaN(when.getTime()) ? "" : when.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

function repeatWhere(row) {
  const chats = row.chats || [];
  const one = chats[0]?.title || "a chat";
  if (row.family === "LAYA") return row.sameChat ? `A LAYA step in ${one}` : `A LAYA step in ${chats.length} chats`;
  return row.sameChat ? `${row.app} · ${one}` : `${row.app} · ${chats.length} chats`;
}

/** Repeated failures: one click asks the main chat to write the fix down; dismiss hides it until it fails again. */
function MainChatRepeats({ rows }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [all, setAll] = useState(false);
  if (!rows?.length) return null;
  const act = async (key, op) => {
    setBusy(`${key}:${op}`); setError("");
    try {
      await callNx("connected_main_chat_command", { action: "lesson", key, op, requestId: `lesson-${key}-${Date.now()}` });
      await refresh();
    } catch (failure) {
      setError(failure?.message || "That did not go through.");
    } finally {
      setBusy("");
    }
  };
  return (
    <section className="nx-mc-repeats" aria-label="Same failure twice">
      {(all ? rows : rows.slice(0, 2)).map(row => (
        <div className={`nx-mc-repeat${row.asked ? " is-asked" : ""}`} key={row.key}>
          <span className="nx-mc-repeat-mark"><Icon as={Repeat} size={13} /></span>
          <div className="nx-mc-repeat-body">
            <span className="nx-mc-repeat-head"><strong>Same failure twice</strong><i>{repeatWhere(row)} · {row.count}×</i></span>
            <span className="nx-mc-repeat-error" title={row.error}>{(<ErrorNotice error={row.error} />)}</span>
            {(row.chats || []).length > 1 ? (
              <span className="nx-mc-repeat-chats">
                {row.chats.slice(0, 3).map(chat => <button type="button" key={chat.id} onClick={() => goTo(chat.id)} title="Open this chat">{chat.title}</button>)}
              </span>
            ) : null}
            <span className="nx-mc-repeat-actions">
              {row.asked ? (
                <span className="nx-mc-asked" title="The main chat was asked to find the fix and save it for every chat">Asked the main chat{row.askedAt ? ` at ${clock(row.askedAt)}` : ""}</span>
              ) : (
                <button type="button" className="is-primary" disabled={!!busy} onClick={() => void act(row.key, "ask")}
                  title="Sends this failure to the main chat and asks it to find the fix and save it for every chat">
                  {busy === `${row.key}:ask` ? <Spinner size={10} /> : null}Ask it to write the fix down
                </button>
              )}
              <button type="button" disabled={!!busy} onClick={() => void act(row.key, "dismiss")} title="Hide this until it fails again">Dismiss</button>
            </span>
          </div>
        </div>
      ))}
      {rows.length > 2 ? <button type="button" className="nx-mc-more" onClick={() => setAll(!all)}>{all ? "Show fewer" : `${rows.length - 2} more failures came back more than once`}</button> : null}
      {error ? <p className="nx-mc-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
    </section>
  );
}

function goTo(id) {
  const params = new URLSearchParams(window.location.search);
  params.set("chat", id); params.delete("view");
  window.history.pushState(null, "", `${window.location.pathname}?${params}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** At the end of the main chat's thread: this morning's summary card (and this evening's after 18:00). */
export function MainChatDays({ sessionId }) {
  const data = useMainChat();
  // After an app start the main chat's id is read again. The one seen last time lets its day cards hold their room from
  // the first picture, so they come in without moving the words (NxTodayCard.jsx).
  useEffect(() => { if (data && !data.error) local.set("chat.mainId", data.exists ? data.sessionId : null); }, [data]);
  const mainId = data ? (data.exists ? data.sessionId : null) : local.get("chat.mainId", null);
  return <MainChatDayCards sessionId={sessionId} mainSessionId={mainId} onOpenChat={goTo} />;
}

/** The list's first row: the main chat as a chat like any other, or, before it exists, the page that says what it is for. */
export function MainChatRow({ rows, activeId, onSelect, now }) {
  const data = useMainChat();
  const stage = useOs(state => state.stage);
  const row = data?.sessionId ? rows.find(item => item.id === data.sessionId) : null;
  const leaf = useMemo(() => (data?.sessionId ? { session: row || { id: data.sessionId, title: "Main chat", category: "native" }, agents: row?.sidebar?.agents || [] } : null), [row, data?.sessionId]);
  if (leaf) return <Leaf leaf={leaf} main active={activeId === data.sessionId} activeId={activeId} onSelect={onSelect} now={now} />;
  return <MainChatStart loading={!data} current={stage?.type === "pane" && stage.kind === "main-chat"} onOpen={() => os.showPane("main-chat", "")} />;
}

/** Before the main chat exists: what it is for, and a box for the first message. Nothing is sent until the person sends
 *  it: the row used to start it at a press, with a question they never wrote. */
export function MainChatFirst({ onOpenChat }) {
  const data = useMainChat();
  const chats = useNx(state => state.order.length);
  const [text, setText] = useState(() => local.get("draft.main-chat", "")), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const asked = useRef({ message: "", requestId: "" });
  const open = id => { os.closeWindow("pane:main-chat:"); onOpenChat(id); };
  const write = value => { setText(value); local.set("draft.main-chat", value || null); };
  const start = async message => {
    if (!message || busy) return;
    if (asked.current.message !== message) asked.current = { message, requestId: `main-${Date.now()}` }; // the same words again are the same request
    setBusy(true); setError("");
    try {
      const result = await callNx("connected_main_chat_command", { action: "start", ...asked.current });
      write("");
      await refresh();
      open(result.sessionId);
    } catch (failure) {
      setError(failure?.message || "The PC did not answer.");
      setBusy(false);
      void refresh(); // it may have started all the same
    }
  };
  return (
    <div className="nx-mc-first nx-scroll">
      <span className="nx-mc-mark"><Icon as={Endless} size={18} /></span>
      <h2>One chat that knows the others</h2>
      <p>It reads what your other chats did before each reply. Ask it what happened, what failed or what needs you, or have it open, steer and start chats for you.</p>
      {data?.exists ? <Button variant="primary" onClick={() => open(data.sessionId)}>Open Main chat</Button> : <>
        <form className="nx-composer nx-mini-form" onSubmit={event => { event.preventDefault(); void start(text.trim()); }}>
          <textarea rows={3} value={text} placeholder="Ask about your chats, or say what to start" aria-label="First message to Main chat" onChange={event => write(event.target.value)}
            onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void start(text.trim()); } }} />
          <div className="nx-composer-bar"><div className="nx-composer-setup">
            {chats ? <Button size="sm" disabled={busy} title={`Sends: ${FIRST}`} onClick={() => void start(FIRST)}>Catch me up</Button> : null}
          </div><div className="nx-composer-right">
            <button type="submit" className="nx-send" aria-label="Send" disabled={busy || !text.trim()}>{busy ? <Spinner size={13} /> : <Icon as={ArrowUp} size={16} />}</button>
          </div></div>
        </form>
        {error ? <p className="nx-mini-error" role="alert"><ErrorNotice error={error} /></p> : null}
      </>}
    </div>
  );
}

/** One entry per chat from the feed lines, newest first: its latest outcome, how many ended turns were read. */
export function chatsFromFeed(rows) {
  const byChat = new Map();
  for (const row of rows) {
    const key = row.chat || row.title;
    const entry = byChat.get(key);
    if (entry) { entry.turns += 1; continue; }
    byChat.set(key, { ...row, turns: 1 });
  }
  return [...byChat.values()];
}

function KnowsRow({ row }) {
  const [word, tone] = turnOutcome(row.ended, row.said);
  return (
    <li>
      <button type="button" disabled={!row.chat} onClick={() => row.chat && goTo(row.chat)} title={row.chat ? "Open this chat" : row.text}>
        <span className="nx-mc-app">{MARK[row.app] ? <ProviderMark id={MARK[row.app]} size={13} /> : null}</span>
        <span className="nx-mc-line">
          <span className="nx-mc-title"><strong>{row.title}</strong><i className={`is-${tone}`}>{word}{row.took ? ` · ${row.took}` : ""}</i></span>
          {row.said && !/^(?:stopped|finished|done)\.?$/i.test(row.said.trim()) ? <span className="nx-mc-said">{row.said}</span> : null}
        </span>
        <span className="nx-mc-at">{clock(row.at)}{row.turns > 1 ? <small>{row.turns} turns</small> : null}</span>
        {row.chat ? <Icon as={ArrowUpRight} size={12} className="nx-mc-go" /> : null}
      </button>
    </li>
  );
}

/** In the main chat's side panel: where each chat stands, from the feed the main chat reads before each reply.
 *  Chats whose latest turn failed or stopped come first ("Needs a look"), then the latest word from every other
 *  chat; the raw list of ended turns stays one click away. */
export function MainChatKnows({ session }) {
  const data = useMainChat();
  const sessions = useNx(state => state.sessions);
  if (!data?.exists || !session?.id || session.id !== data.sessionId) return null;
  const rows = (data.recent || []).map(row => ({ ...row, ...feedLine(row.text) }));
  const chats = chatsFromFeed(rows).map(row => (row.chat && sessions[row.chat]?.status === "working" ? { ...row, ended: "working", said: "" } : row));
  const look = chats.filter(row => ["red", "gold"].includes(turnOutcome(row.ended, row.said)[1]));
  const rest = chats.filter(row => !look.includes(row));
  return (
    <section className="nx-mc-knows" aria-label="What the main chat knows">
      <header>
        <span className="nx-mc-mark"><Icon as={Endless} size={15} /></span>
        <span>
          <strong>Where your chats stand</strong>
          <em>From {data.runs} ended turns the main chat has read. A turn ending is not the task being done.</em>
        </span>
      </header>
      <MainChatRepeats rows={data.repeats} />
      {look.length ? (
        <div className="nx-mc-group is-look">
          <h5>Needs a look <b>{look.length}</b></h5>
          <ol>{look.map(row => <KnowsRow key={row.id} row={row} />)}</ol>
        </div>
      ) : null}
      {rest.length ? (
        <div className="nx-mc-group">
          <h5>Latest from each chat</h5>
          <ol>{rest.map(row => <KnowsRow key={row.id} row={row} />)}</ol>
        </div>
      ) : null}
      {rows.length ? (
        <details className="nx-mc-raw">
          <DisclosureSummary>Every ended turn ({rows.length} newest)</DisclosureSummary>
          <ol>{rows.map(row => <KnowsRow key={row.id} row={{ ...row, turns: 1 }} />)}</ol>
        </details>
      ) : <p className="nx-mc-empty">Nothing yet. When another chat ends a turn, it shows here and the main chat knows it.</p>}
    </section>
  );
}
