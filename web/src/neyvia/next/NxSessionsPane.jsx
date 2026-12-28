import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, MessageSquare, MonitorPlay, SquareTerminal } from "lucide-react";

import "./nxSessions.css";
import { callNx } from "./nxApi.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Empty, Menu, Page } from "./NxPage.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { markFor } from "./NxSidebarParts.jsx";
import { DASH_PAGE, mergePages, nowText, watchOrder } from "./nxDashboardModel.js";
import { cutLine, plainLine, tidyTitle, withoutCardCode } from "./nxLineWords.js";
import { exactWords, spanWords } from "./nxWhen.js";
import { isShellActivity, plainText } from "./nxOverviewPresentation.js";
import { cardWords } from "./nxSummarySignals.js";
import { useNeedsYou } from "./nxNeedsYou.js";
import { os } from "./nxOsStore.js";
import { panesCall } from "./nxPanesApi.js";
import { followThread, isWorkingElsewhere, openThread, useNx } from "./nxStore.js";
import { Button, Spinner, StatusDot, compactTokens, useTick } from "./nxPrimitives.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";

// Watch together. Job: follow several running chats as they write, side by side, without opening each one. Each tile is
// one chat: its name opens it, its last lines move as it writes. Which chats those are is Home's own list (useNeedsYou),
// so the two never disagree; a read every few seconds while this is on screen adds each one's checklist and memory.
// The lines come from the chat store, which the event stream keeps live. A chat another app runs sends no events, so it
// is read again with that same tick.

const REFRESH_MS = 5000, TAIL_LINES = 8;

/** What the PC adds about the chats running now, a page at a time; every refresh reads the pages that are open. */
function useRunningChats(shown) {
  const [data, setData] = useState(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const pages = useRef(1), load = useRef(() => {});
  useEffect(() => {
    let alive = true, flight = false;
    load.current = async () => {
      if (flight) return;
      flight = true; setBusy(true);
      try {
        const read = [];
        for (let page = 0; page < pages.current; page += 1) {
          const result = await callNx("connected_agents_dashboard_command", { limit: DASH_PAGE, offset: page * DASH_PAGE });
          read.push(result);
          if (result?.nextOffset == null) break;
        }
        if (alive) { setData(mergePages(read)); setError(""); }
      } catch (failure) { if (alive) setError(failure?.message || "The running chats could not be read."); }
      finally { flight = false; if (alive) setBusy(false); }
    };
    void load.current();
    // Each tile opens its transcript once. Only the later ticks should ask
    // again, including for chats on another computer that have no event stream.
    const timer = setInterval(() => {
      if (document.hidden) return;
      void load.current();
      for (const row of shown.current) {
        if (isWorkingElsewhere({ ...row, live_owner: row.liveOwner }, null)) void followThread(row.id);
      }
    }, REFRESH_MS);
    return () => { alive = false; clearInterval(timer); };
  }, []);
  return { data, busy, error, reload: () => void load.current(), more: () => { pages.current += 1; void load.current(); }, open: () => pages.current * DASH_PAGE };
}

/** What a tool did, in words: never the command itself, and never a tool's own name with its punctuation. */
function toolLine(title) {
  if (isShellActivity(title) || /^ran command$/i.test(title)) return "Ran a command";
  const [, tool] = /^[\w-]+ · ([\w-]+)$/.exec(title) || [];
  return tool ? tool[0].toUpperCase() + tool.slice(1).replace(/[_-]+/g, " ") : title.replace(/[*`]/g, "").replace(/\s+/g, " ").trim();
}

/** The last few readable lines of a transcript, newest last: what was said, and what was done in between (muted). */
export function tailLines(items, count = TAIL_LINES) {
  const out = [];
  // Three commands in a row say no more than one.
  const add = (text, kind) => { if (text && !(kind === "did" && out.at(-1)?.text === text)) out.push({ text: cutLine(text, 220), kind }); };
  for (let index = (items || []).length - 1; index >= 0 && out.length < count; index -= 1) {
    const item = items[index];
    const data = item?.data || {};
    if (item.kind === "assistant") for (const line of cardWords(data.text).split(/\r?\n/).reverse()) { if (out.length < count) add(withoutCardCode(plainText(line)), "said"); }
    else if (item.kind === "user") add(`You: ${plainText(data.text)}`, "you");
    else if (item.kind === "tool" && data.title) add(toolLine(data.title), "did");
    else if (item.kind === "approval" || item.kind === "question") add(plainText(data.title) || "Waiting for your answer", "said");
  }
  return out.reverse();
}

function Tail({ lines, live, known }) {
  const box = useRef(null), stuck = useRef(true);
  const text = lines.map(line => line.text).join("\n");
  // Follows new lines unless the person scrolled up.
  useEffect(() => { if (box.current && stuck.current) box.current.scrollTop = box.current.scrollHeight; }, [text]);
  return <div ref={box} className="nx-ss-tail nx-scroll" role="log" aria-live="off" tabIndex={0} aria-label="What it wrote last"
    onScroll={({ currentTarget: at }) => { stuck.current = at.scrollTop + at.clientHeight >= at.scrollHeight - 8; }}>
    {lines.length ? lines.map((line, index) => <p key={`${index}:${line.text.slice(0, 24)}`} data-kind={line.kind}>{line.text}</p>) : <p>{!known ? "Reading its last lines…" : live ? "Nothing written yet." : "Nothing to show."}</p>}
  </div>;
}

/** What Neyvia's own checks and messages did in a Claude Code chat, when there is something to say. */
function modWords(mod) {
  if (!mod) return "";
  const gate = mod.gate;
  return [mod.blocks ? `Checks sent it back ${mod.blocks} ${mod.blocks === 1 ? "time" : "times"}.${gate ? ` The last one ${gate.passed ? "passed" : `failed: ${(gate.failing || []).join(", ") || gate.note || "no reason given"}`}.` : ""}` : "",
    mod.queued ? `${mod.queued} ${mod.queued === 1 ? "message waits" : "messages wait"} for its next turn.` : "", mod.held ? "You have it open in a terminal window." : ""].filter(Boolean).join(" ");
}

function Tile({ row, nav, clock }) {
  const thread = useNx(state => state.threads[row.id]);
  const [writing, setWriting] = useState(false), [text, setText] = useState(""), [note, setNote] = useState("");
  useEffect(() => { void openThread(row.id); }, [row.id]);
  const lines = useMemo(() => tailLines(thread?.items), [thread?.items]);
  const asks = row.asks || row.status === "waiting_approval" || row.status === "waiting_input", live = row.status === "working", claude = row.app === "claude-code";
  const since = Date.parse(row.since || ""), title = tidyTitle(row.title);
  const facts = [row.plan?.total ? `${row.plan.done} of ${row.plan.total} steps` : "", row.tokens != null ? `${compactTokens(row.tokens)} tokens in its memory` : ""].filter(Boolean).join(", ");
  // What it waits for or works on, unless its last lines already say so.
  const said = plainLine(plainText(nowText(row))) || (row.failed ? "It stopped with an error." : asks ? "Waiting for your answer." : ""), now = lines.some(line => line.text.includes(said)) ? "" : said;
  const send = async event => {
    event.preventDefault();
    if (!text.trim()) return;
    try {
      const result = await panesCall("claude.message", { session: row.id, text });
      setNote(result.delivery === "steered" ? "Sent. It reads it in this turn." : "Sent. It reads it at its next turn."); setText(""); setWriting(false);
    } catch (failure) { setNote(failure.message || "It could not be sent."); }
  };
  const terminal = async () => {
    setNote("");
    try {
      const result = await panesCall("claude.open", { session: row.id });
      if (result.mode === "view") os.showPane("terminal", result.target); else setNote("Opened in a terminal window.");
    } catch (failure) { setNote(failure.message || "It could not be opened."); }
  };
  return <li className={`nx-ss-tile${asks ? " is-asking" : ""}`} data-session-tile={row.id}>
    <header>
      <button type="button" className="nx-ss-open" onClick={() => nav?.onOpenChat?.(row.id)} title={`Open ${title}`}><ProviderMark id={markFor(row)} size={18} /><strong>{title}</strong></button>
      <span className="nx-ss-when" title={exactWords(row.since)}>{asks ? <><StatusDot tone="gold" />Needs you</> : live && Number.isFinite(since) ? `for ${spanWords(clock - since)}` : live ? "Working" : "Not running"}</span>
      <Menu size="sm" label={`More for ${title}`} items={[
        { id: "open", label: "Open chat", icon: ArrowUpRight, onSelect: () => nav?.onOpenChat?.(row.id) },
        claude && { id: "message", label: "Send a message", icon: MessageSquare, hint: row.mod && !row.mod.loaded ? "It only listens once Neyvia's add-on has loaded in it" : "", onSelect: () => { setNote(""); setWriting(true); } },
        claude && { id: "terminal", label: "Show its terminal", icon: SquareTerminal, hint: "To read only, until you take over", onSelect: () => void terminal() },
      ]} />
    </header>
    {now ? <p className="nx-ss-now">{now}</p> : null}
    <Tail lines={lines} live={live} known={thread?.status === "ready" && !thread.fromCache} />
    {facts || modWords(row.mod) ? <p className="nx-ss-facts">{[facts, modWords(row.mod)].filter(Boolean).join(". ")}</p> : null}
    {writing ? <form onSubmit={send}>
      <input autoFocus value={text} onChange={event => setText(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); setWriting(false); } }} placeholder="Write to this chat" aria-label={`Message to ${title}`} maxLength={2000} />
      <Button type="submit" size="sm" variant="primary" disabled={!text.trim()}>Send</Button>
    </form> : null}
    {note ? <p className="nx-ss-facts" role="status">{note}</p> : null}
  </li>;
}

export function NxSessionsPane({ nav, target = "" }) {
  const shown = useRef([]);
  const { data, busy, error, reload, more, open } = useRunningChats(shown);
  const { view, known } = useNeedsYou();
  const all = useMemo(() => {
    const read = data?.sessions || [], extra = new Map(read.map(row => [row.id, row]));
    const one = (row, asks, failed = false) => ({ since: row.status_since, liveOwner: row.live_owner, ...extra.get(row.id), id: row.id, app: row.app, title: row.title, status: row.status, asks, failed });
    // Before the chat list has been read there is only what the PC says is running.
    const live = view.visible.length || view.needs.length ? [...view.needs.flatMap(item => item.row ? [one(item.row, !item.error, Boolean(item.error))] : []), ...view.working.map(row => one(row, false))] : read;
    return watchOrder(live, target);
  }, [data, view, target]);
  const rows = all.slice(0, open());
  shown.current = rows;
  useTick(rows.length > 0, 15000);
  const rest = Math.max(0, Math.max(all.length, view.visible.length ? 0 : data?.total || 0) - rows.length);
  return <section className="nx-ss nx-scroll" aria-label="Watch together"><Page width="full">
    {target && known && !error && rows[0]?.id !== target ? <p className="nx-page-hint" role="status">The chat you chose isn’t on the running list now.</p> : null}
    {error && !rows.length ? <p className="nx-page-hint" role="alert"><ErrorNotice error={error} onRetry={reload} /></p> : null}
    {rows.length ? <ul className="nx-ss-grid">{rows.map(row => <Tile key={row.id} row={row} nav={nav} clock={Date.now()} />)}</ul>
      : data || known ? <Empty icon={MonitorPlay} title="Nothing is running" line="Chats show up here side by side while they work." action={<Button onClick={() => os.showPane("agents", "")}>See what happened</Button>} />
      : error ? null : <PaneLoading what="the running chats" shape="rows" compact />}
    {rest ? <Button className="nx-ss-more" disabled={busy} onClick={more}>{busy ? <Spinner size={14} /> : null}Show {Math.min(DASH_PAGE, rest)} more</Button> : null}
  </Page></section>;
}
