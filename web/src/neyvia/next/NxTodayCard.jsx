import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { usedLeft } from "./nxDashboardModel.js";
import { ArrowUpRight, FileDiff, RotateCcw } from "lucide-react";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Empty, Row, Section } from "./NxPage.jsx";
import { Button, CloseButton, Icon, local } from "./nxPrimitives.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { appLabel } from "./NxSidebarParts.jsx";
import { prettyModel } from "./nxModelLabel.js";
import { markForHarness } from "./nxMissionsModel.js";
import { openRecovery, openUndo, readDaySummary, readToday, useRead } from "./nxChangesApi.js";
import { os } from "./nxOsStore.js";
import { withoutNeeds } from "./nxReports.js";
import { folderWords } from "./nxFolderWords.js";
import { tidyTitle } from "./nxLineWords.js";
import { clockWords as clock } from "./nxWhen.js";
import "./nxToday.css";
import { PaneLoading } from "./NxPaneLoading.jsx";

// "Files changed today" (idea 59), inside Activity: what each chat changed today, with a scoped Undo for one change and
// for a chat's last ten minutes. Below it: the morning and evening cards of the main chat (idea 60), from the chats' runs.
// Off: localStorage nx.chat.summary.off.

const span = seconds => !Number.isFinite(seconds) ? "" : seconds < 90 ? `${Math.round(seconds)} s` : seconds < 5400 ? `${Math.round(seconds / 60)} min` : `${(seconds / 3600).toFixed(1)} h`;
const RECENT_MS = 10 * 60 * 1000;
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const fileName = path => String(path).split(/[\\/]/).pop();

function leftWords(row) {
  const left = row.timeLeft || {};
  return left.kind === "estimate" ? `about ${span(Math.min(left.seconds, left.resetSeconds ?? Infinity))} left${left.limitedBy === "reset" ? ", then it resets" : " at today's pace"}`
    : left.kind === "reset" ? `resets in ${span(left.seconds)}` : "";
}

function ChatChanges({ agent, onOpenChat }) {
  const [open, setOpen] = useState(false);
  const recent = agent.changes.filter(change => change.undoable && Date.now() - (Date.parse(change.at) || 0) <= RECENT_MS);
  return <Row className="nx-today-agent" data-today-agent={agent.sessionId} mark={<ProviderMark id={markForHarness(agent.app)} size={18} />} title={tidyTitle(agent.title)} where={agent.project ? folderWords(agent.project) : ""}
    line={`${count(agent.files.length, "file")}, ${agent.additions} lines added, ${agent.deletions} removed`} meta={agent.activeSeconds ? <span title={agent.activeBasis}>{span(agent.activeSeconds)} of work</span> : null} current={open} onOpen={() => setOpen(!open)}
    actions={recent.length ? <Button size="sm" icon={RotateCcw} title="Shows exactly what would change first" onClick={() => openUndo(agent.sessionId, { minutes: 10 })}>Undo the last 10 min</Button> : null}>
    {open ? <div className="nx-today-opened">
      <ol className="nx-today-changes">{agent.changes.slice(0, 12).map(change => <li key={change.id}>
        <time>{clock(change.at)}</time><code title={change.path}>{fileName(change.path)}</code><span>{`+${change.additions} −${change.deletions}`}</span>
        {change.undoable ? <button type="button" className="nx-today-undo" onClick={() => openUndo(agent.sessionId, { ids: [change.id] })} aria-label={`Undo the ${clock(change.at)} change to ${change.path}`}>Undo</button> : <small title={change.reason}>{change.reason}</small>}
      </li>)}</ol>
      <p className="nx-page-hint">{[agent.changes.length > 12 ? `${agent.changes.length - 12} earlier changes are in the chat` : "", agent.model ? prettyModel(agent.model) : "", agent.chatTokens != null ? `${agent.chatTokens.toLocaleString()} tokens in the whole chat` : ""].filter(Boolean).join(". ")}</p>
      <Button size="sm" icon={ArrowUpRight} onClick={() => onOpenChat?.(agent.sessionId)}>Open chat</Button>
    </div> : null}
  </Row>;
}

// Each undo record's state in plain words. "Did not finish" only when no undo holds the lock (never judged by age).
const UNDO_STATE = { done: "Done", "rolled-back": "Stopped; nothing was changed", "recovery-needed": "Stopped part way; needs your review",
  interrupted: "Did not finish; needs your review", running: "Writing files now" };
const UNDO_ACTION = { undo: "Undo", redo: "Redo", restore: "Redo from saved copy", recover: "Restore" };

function UndoRow({ row }) {
  const restored = (row.recoveredBy || []).flatMap(entry => entry.files), open = row.state === "interrupted" || row.state === "recovery-needed";
  return <Row className="nx-today-undos" data-undo-state={row.state} title={`${UNDO_ACTION[row.action] || row.action}: ${row.files.map(fileName).join(", ")}`} tone={open ? "needs" : ""} meta={clock(row.at)}
    line={[UNDO_STATE[row.state] || row.state, row.redoneBy ? "redone since" : "", restored.length ? `${count(restored.length, "file")} restored` : ""].filter(Boolean).join(", ")}
    actions={row.recoverable && row.session ? <Button size="sm" className="nx-today-undo" onClick={() => openRecovery(row.session, row.id)}
      aria-label={`Review recovery of the ${clock(row.at)} ${UNDO_ACTION[row.action] || row.action}`}>{row.action === "recover" && row.state === "done" ? "Reverse" : "Recover"}</Button> : null} />;
}

/** What chats changed today, with undo. It reads while it is on screen, never before. */
export function NxTodayCard({ onOpenChat }) {
  const { data, error, busy, reload } = useRead(readToday, { every: 60000 });
  // The service reads every chat of the day in the background; while it does, ask again shortly.
  useEffect(() => {
    if (!data?.refreshing) return undefined;
    const timer = setTimeout(reload, 3000);
    return () => clearTimeout(timer);
  }, [data, reload]);
  const agents = data?.agents || [], missed = [...(data?.unread || []), ...(data?.notScanned || [])];
  const names = rows => rows.map(row => tidyTitle(row.title) || row.sessionId).join(", ");
  return <>
    {error ? <p role="alert" className="nx-page-hint">Today's changes could not be read. <ErrorNotice error={error} onRetry={reload} /></p> : null}
    {data?.refreshing ? <p className="nx-page-hint" role="status">Reading today's chats{data.progress?.total ? `, ${data.progress.read} of ${data.progress.total}` : ""}</p> : null}
    {!agents.length && (data ? data.refreshing || data.pending : busy) ? <PaneLoading what="today's chats" shape="rows" compact /> : null}
    {agents.length ? <Section className="nx-today-agents">{agents.map(agent => <ChatChanges key={agent.sessionId} agent={agent} onOpenChat={onOpenChat} />)}</Section>
      : data && !data.pending ? <Empty icon={FileDiff} title="No chat changed a file today" /> : null}
    {missed.length || data?.buildError ? <p className="nx-page-hint">{data?.buildError ? `The last read stopped: ${data.buildError}. ` : ""}{missed.length ? `Not read this time: ${names(missed)}. ` : ""}<button type="button" className="nx-link" onClick={reload}>Read again</button></p> : null}
    {data?.partlyScanned?.length ? <p className="nx-page-hint">Only the newest part of today was read for {names(data.partlyScanned)}.</p> : null}
    {data?.recentUndos?.length ? <Section title="Undone">{data.recentUndos.map(row => <UndoRow key={row.id} row={row} />)}</Section> : null}
    {data?.limits?.some(leftWords) ? <Section title="Plan limits at today's pace">{data.limits.filter(leftWords).map(row => <Row key={`${row.app}:${row.window}`} title={`${appLabel(row.app)}, ${row.label}`}
      line={[row.usedPercent == null ? "" : usedLeft(row.usedPercent), row.usedToday != null ? `${row.usedToday}% of it today` : ""].filter(Boolean).join(", ")} meta={<span title={[row.timeLeft?.basis, row.timeLeft?.uncertainty].filter(Boolean).join(" ")}>{leftWords(row)}</span>} />)}</Section> : null}
    {data && data.undoEnabled === false ? <p className="nx-page-hint">Undo is switched off on this PC (NEYVIA_CHANGE_UNDO=0).</p> : null}
  </>;
}

const OUTCOME = { checked: "Checked", unproven: "Says done, not checked", "finished, no check recorded": "Finished, no check recorded", "partly checked": "Partly checked", failed: "Failed", stopped: "Stopped", working: "Still working", waiting: "Waiting for you" };

/** One morning or evening summary, read every 5 minutes; the first reader on any device claims its one notification. */
function useDaySummary({ period, off }) {
  const notified = useRef(false);
  const { data, error } = useRead(() => readDaySummary({ period, notify: !notified.current }), { every: off ? 0 : 300000 });
  useEffect(() => {
    if (data?.notify && !notified.current) { notified.current = true; os.notify({ level: "info", message: withoutNeeds(data.title) }); }
    else if (data) notified.current = true;
  }, [data]);
  return { data, error };
}

const emptyNote = data => (data.empty ? data.period === "morning" ? " · nothing ran overnight" : " · nothing ran today" : "");

// An idle summary is removable in one click, for that morning or evening only; an empty one ("nothing ran
// overnight") is not shown at all (12 Nov).
function useDayHidden(data) {
  const key = data ? `day.hidden.${data.period}.${String(data.window?.from || data.title || "").slice(0, 16)}` : "";
  const [hidden, setHidden] = useState(false);
  return [hidden || Boolean(key && local.get(key, false)), () => { if (key) local.set(key, true); setHidden(true); }];
}

/** The morning or evening summary as a card at the end of the main chat (the chat is home): this morning's, and this evening's
 *  once the day is over. Built from the same runs and Night Shift recap; nothing is written into the chat itself.
 *  Off: localStorage nx.chat.summary.off. */
// What each summary said in the last 10 minutes: going back to the main chat draws it with the words. Read again on every
// visit, it came in later and pushed the words up.
const lastSummary = new Map(), LAST_SUMMARY_MS = 600000;
function ChatDayCard({ period, onOpenChat }) {
  const { data: read, error } = useDaySummary({ period });
  useEffect(() => { if (read) lastSummary.set(period, { read, at: Date.now() }); }, [read, period]);
  const last = lastSummary.get(period);
  const data = read || (last && Date.now() - last.at < LAST_SUMMARY_MS ? last.read : null);
  const [hidden, hide] = useDayHidden(data);
  // The card comes in under the last message after the summary is read. After the app starts that read is not kept, so
  // the card took its room late and the words went up (17 Dec: 157 px). Its height last time is kept and held until it
  // arrives; a card that is off, hidden or empty keeps no room.
  const card = useRef(null), room = `chat.dayRoom.${period}`;
  useLayoutEffect(() => {
    if (!data) return;
    const height = card.current ? Math.round(card.current.getBoundingClientRect().height) : 0;
    if (height !== (local.get(room, 0) || 0)) local.set(room, height || null);
  }, [data, hidden, room]);
  if (data?.off || hidden) return null;
  if (!data) {
    if (error) return <p className="nx-chat-day-card is-quiet" role="status">Summary unavailable: {(<ErrorNotice error={error} />)}</p>;
    const held = Number(local.get(room, 0)) || 0;
    return held ? <div className="nx-chat-day-room" aria-hidden="true" style={{ "--nx-day-room": `${held}px` }} /> : null;
  }
  if (data.empty) return null;
  return <div ref={card} className="nx-day-dismissable">
    <details className="nx-chat-day-card" data-chat-card={`summary-${data.period}`} open>
      <DisclosureSummary><strong>{withoutNeeds(data.title)}</strong>{emptyNote(data)}</DisclosureSummary>
      <DaySummaryBody data={data} onOpenChat={onOpenChat} />
    </details>
    <CloseButton size="xs" className="nx-day-dismiss" label={`Hide ${period === "morning" ? "this morning's" : "this evening's"} summary`} onClick={hide} />
  </div>;
}

export function MainChatDayCards({ sessionId, mainSessionId, onOpenChat }) {
  if (!sessionId || sessionId !== mainSessionId || local.get("chat.summary.off", false)) return null;
  const hour = new Date().getHours();
  const evening = hour >= 18 || hour < 5;
  return <div className="nx-chat-day-cards" aria-label="Day summaries">
    <ChatDayCard period={evening ? "evening" : "morning"} onOpenChat={onOpenChat} />
  </div>;
}

function DaySummaryBody({ data, onOpenChat }) {
  const night = data.night?.available ? data.night : null;
  return <div className="nx-today-body">
      <p className="nx-today-note">{data.period === "morning" ? "Overnight" : "Today"}, {clock(data.window.from)}–{clock(data.window.to)}</p>
      {data.unfinished.length ? <><h3>Not finished or not checked</h3><ul className="nx-day-list">{data.unfinished.map(row => <li key={row.sessionId}>
        <button type="button" onClick={() => onOpenChat?.(row.sessionId)}>{row.title}<Icon as={ArrowUpRight} size={13} /></button><span>{OUTCOME[row.outcome] || row.outcome}{row.why ? ` · ${row.why}` : ""}</span></li>)}</ul></> : null}
      {data.chats.length ? <><h3>Chats</h3><ul className="nx-day-list">{data.chats.map(row => <li key={row.sessionId}>
        <button type="button" onClick={() => onOpenChat?.(row.sessionId)}>{row.title}<Icon as={ArrowUpRight} size={13} /></button>
        <span>{OUTCOME[row.outcome] || row.outcome} · {row.turns} {row.turns === 1 ? "turn" : "turns"}{row.files.length ? ` · ${row.files.length} files changed` : row.filesUnknown ? " · files not read this time" : ""}{row.tokens != null ? ` · ${row.tokens.toLocaleString()} tokens` : ""}</span>
        {row.proof.checked.length ? <small>{row.proof.seen ? "Neyvia saw" : "Reported"}: {row.proof.checked[0]}</small> : null}</li>)}</ul></> : null}
      {night ? <><h3>Background work</h3>
        <p className="nx-today-note">{night.done.length} done · {night.notDone.length} not done{night.risks.length ? ` · ${night.risks.length} risks` : ""}</p>
        {[...night.notDone, ...night.done].length ? <ul className="nx-day-list">{[...night.notDone, ...night.done].map(row => <li key={row.id}>
          {row.sessionId ? <button type="button" onClick={() => onOpenChat?.(row.sessionId)}>{row.title}<Icon as={ArrowUpRight} size={13} /></button> : <span>{row.title}</span>}
          <small>{row.why ? `Not done · ${row.why}` : `Done · ${row.proof || "no proof recorded"}`}</small></li>)}</ul> : null}
        {night.risks.length ? <p className="nx-today-note">Risks: {night.risks.join(" · ")}</p> : null}
        {night.limitsUsed.length ? <p className="nx-today-note">Plan limits used: {night.limitsUsed.join(" · ")}</p> : null}</> : data.period === "morning" && data.night?.error ? <p className="nx-today-note">Background work report unavailable: {(<ErrorNotice error={data.night.error} />)}</p> : null}
    </div>;
}
