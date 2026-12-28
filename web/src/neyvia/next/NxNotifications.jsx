import { ErrorNotice, ErrorSummary } from "./NxErrorNotice.jsx";
import { useEffect, useRef, useState } from "react";
import { Activity, Bell, CheckCheck, CircleAlert, CircleCheck, Clock, Settings, Smartphone, TriangleAlert } from "lucide-react";
import { Button, CloseButton, Icon, Popover, Sheet, shortTime, useMedia, useTick } from "./nxPrimitives.jsx";
import { Fold, Menu } from "./NxPage.jsx";
import { os } from "./nxOsStore.js";
import { attentionInbox, attentionLabel, attentionState, markAttentionRead, openAttention, syncAttention, useNotifications, answerAttentionApproval } from "./nxNotifications.js";
import "./nxNotifications.css";
import { attentionChat, isPendingChoice } from './nxNotificationsModel.js';
import { shouldNotify } from './nxNotificationPolicy.js';
import { standingWords } from './nxOverviewPresentation.js';
import { useSidebarRows, sidebarHidden } from './nxSidebarRows.js';
import { taskAttention } from './nxTaskAttention.js';
import { useNeedsYou } from './nxNeedsYou.js';
import { markChatsSeen } from './nxStore.js';

// The bell answers one question: did anything happen that I should look at? Who needs you first (the same count and
// words as Home and Activity, useNeedsYou), then what finished or failed since you last looked, one line each. What
// was read and the older questions are folded under it; the whole record is Activity.
const STATES = { done: { label: "Done", icon: CircleCheck }, failed: { label: "Failed", icon: CircleAlert }, needs_you: { label: "Needs you", icon: TriangleAlert } };
const NEWS_MS = 3 * 86400000;

function NotificationSurface({ anchor, open, onClose, children }) {
  const phone = useMedia('(max-width: 760px)');
  return phone ? <Sheet open={open} onClose={onClose} label="Notifications"><div className="nx-notifications">{children}</div></Sheet>
    : <Popover anchor={anchor} open={open} onClose={onClose} placement="bottom-end" width={400} className="nx-notifications" label="Notifications">{children}</Popover>;
}

export function NxNotificationBell({ inline = false }) {
  useTick(true, 60000);
  const feed = useNotifications();
  const rows = useSidebarRows({ includeHidden: true });
  const sessions = Object.fromEntries(rows.map(row => [row.id,row]));
  const inbox = attentionInbox(feed.events);
  const shown = row => !row.archived && !sidebarHidden(row);
  const { view, now: needs, known } = useNeedsYou();
  const standing = known ? standingWords(view).lead : "Checking who needs you";
  const visibleEvent = event => !sessions[attentionChat(event)] || shown(sessions[attentionChat(event)]);
  // What finished, failed or was asked in passing and you have not opened yet: the newest of each chat stands for the rest.
  // After three days it is no longer news: it waits in the fold with what you have seen, and the bell's dot goes out.
  const unopened = onePerChat(inbox.earlier.filter(event => visibleEvent(event) && !event.resolvedAt && !event.read && shouldNotify(event)), event => sessions[attentionChat(event)]?.title);
  const news = unopened.filter(row => Date.now() - Date.parse(row.event.at) < NEWS_MS);
  const isNews = new Set(news.flatMap(row => row.ids));
  const earlier = inbox.earlier.filter(event => visibleEvent(event) && !isNews.has(event.id));
  const [open, setOpen] = useState(false), [error, setError] = useState("");
  const anchor = useRef(null);
  useEffect(() => {
    const show = () => {
      const button = anchor.current;
      const visible = button && (typeof button.checkVisibility === 'function' ? button.checkVisibility() : button.getClientRects().length > 0 && getComputedStyle(button).visibility !== 'hidden');
      if (visible) setOpen(true);
    };
    window.addEventListener("nx:notifications-open", show);
    return () => window.removeEventListener("nx:notifications-open", show);
  }, []);
  useEffect(() => { if (open) void syncAttention({ summary: false }); }, [open]);
  useEffect(() => {
    if (navigator.setAppBadge) {
      void (needs ? navigator.setAppBadge(needs) : navigator.clearAppBadge?.())?.catch(() => {});
    }
  }, [needs]);
  // A failed chat counts until you have looked; it has a chat to mark, not only a notice.
  const failures = view.needs.filter(item => item.error).map(item => item.row.id);
  const readAll = async () => { await markAttentionRead(); await markChatsSeen(failures); };
  const act = async run => { setError(""); try { await run(); } catch (failure) { setError(failure.message); } };
  const go = run => { setOpen(false); run(); };
  const openChat = row => go(() => {
    const url = new URL(location.href); url.searchParams.set('chat', row.id); url.searchParams.delete('view'); history.pushState(null, '', url); window.dispatchEvent(new PopStateEvent('popstate'));
  });
  const named = event => ({ ...event, title: sessions[attentionChat(event)]?.title || event.title });
  const request = item => item.event ? <NotificationRow key={item.id} event={named(item.event)} onOpen={() => go(() => openAttention(item.event))} />
    : <AskingChat key={item.id} row={item.row} onOpen={() => openChat(item.row)} />;
  const failed = error || feed.error;
  return <div className={`nx-notification-chrome${inline ? " is-inline" : ""}`}>
    <button ref={anchor} type="button" className="nx-notification-bell nx-icon-btn" aria-label={`Notifications, ${needs ? standing : news.length ? `${news.length} new ${news.length === 1 ? 'update' : 'updates'}` : standing}`} aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      <Icon as={Bell} size={18} />{needs > 0 ? <span className="nx-notification-count">{needs > 99 ? "99+" : needs}</span> : null}
      {!needs && news.length ? <span className="nx-notification-dot" aria-hidden="true" /> : null}
    </button>
    <NotificationSurface anchor={anchor} open={open} onClose={() => setOpen(false)}>
      <header className="nx-notifications-head"><h2>{!needs && failed && !feed.available ? "Not read yet" : standing}</h2>
        <Menu label="Notification options" width={240} items={[
          { id: "read", label: "Mark all as read", icon: CheckCheck, disabled: !feed.unread && !unopened.length && !failures.length, onSelect: () => void act(readAll) },
          feed.phoneSetup?.needed ? { id: "phone", label: "Get these on your phone", icon: Smartphone, onSelect: () => go(() => os.showPane("settings", "notifications")) } : null,
          { id: "settings", label: "Choose what reaches you", icon: Settings, onSelect: () => go(() => os.showPane("settings", "notifications")) },
        ]} />
        <CloseButton label="Close notifications" onClick={() => setOpen(false)} /></header>
      {failed ? <p className="nx-notice is-error" role="alert"><ErrorNotice error={failed} /><Button size="sm" onClick={() => void syncAttention({ summary: false })}>Try again</Button></p> : null}
      <div className="nx-notifications-list">
        {view.needs.map(request)}
        {news.length ? <h3>New</h3> : null}
        {news.map(({ event, ids }) => <NotificationRow key={event.id} repeat={ids.length} event={named(event)} onOpen={() => go(() => { openAttention(event); if (ids.length > 1) void act(() => markAttentionRead(ids)); })} onDismiss={() => void act(() => markAttentionRead(ids))} />)}
        {!needs && !news.length && !failed ? <p className="nx-notifications-empty">{feed.available ? "Nothing new since you last looked." : "Looking for what is new."}</p> : null}
        {view.olderRequests.length ? <Fold label={`${view.olderRequests.length} older ${view.olderRequests.length === 1 ? "question" : "questions"}`}>{view.olderRequests.map(request)}</Fold> : null}
        {earlier.length ? <Fold label="Earlier">{foldRepeats(earlier).slice(0, 30).map(({ event, count }) => <NotificationRow key={event.id} repeat={count} event={event.interrupt === undefined ? named(event) : event} onOpen={() => go(() => openAttention(event))} />)}</Fold> : null}
      </div>
      <button type="button" className="nx-notifications-all" onClick={() => go(() => os.showPane("agents", ""))}><Icon as={Activity} size={15} /><span>Everything, in Activity</span></button>
    </NotificationSurface>
  </div>;
}

/** A chat that waits for you without a saved request: its name, and what it waits for. */
function AskingChat({ row, onOpen }) {
  // Its own question first. The heading above already says that it needs you.
  const state = taskAttention(row), asked = String(row.attention?.text || '').trim();
  const why = asked || (state && state.kind !== 'needs_you' && state.label) || (row.status === 'failed' ? 'Stopped with an error' : row.status === 'waiting_input' ? 'Asks you something' : 'Wants your approval');
  return <div className="nx-notification-row is-needs_you"><button type="button" className="nx-notification-open" onClick={onOpen}>
    <span className="nx-notification-state"><Icon as={TriangleAlert} size={16} /></span>
    <span className="nx-notification-copy"><span className="nx-notification-title">{row.title}</span><span className="nx-notification-body">{why}</span></span>
    <time>{shortTime(Date.parse(row.updated_at))}</time></button></div>;
}

// What a label adds to the mark and the heading above it: a mission that waits for a review, a run that stopped short.
const PLAIN_LABELS = new Set(["Done", "Failed", "Needs you", "Result ready", "Resolved", "Unknown"]);
function NotificationRow({ event, onOpen, onDismiss, compact = false, repeat = 1 }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const approval = (event.ref?.startsWith("approval:") || event.ref?.startsWith("request:cua:")) && !event.resolvedAt;
  const answer = async decision => {
    setBusy(true); setError("");
    try { await answerAttentionApproval(event, decision); }
    catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  };
  const visibleState = event.resolvedAt ? "done" : attentionState(event);
  // Only a question that waits for your choice wears the "needs you" mark; a chat that stopped and said so is news.
  const endedRun = (event.kind === "run" && visibleState === "done" && !shouldNotify(event)) || (visibleState === "needs_you" && !isPendingChoice(event));
  const status = endedRun ? { icon: Clock, label: "Ended" } : STATES[visibleState] || { label: "Unknown", icon: CircleAlert };
  const label = attentionLabel(event);
  return <div className={`nx-notification-row is-${endedRun ? "ended" : visibleState}${event.read || event.readAt || event.read_at ? " is-read" : ""}`}>
    <button type="button" className="nx-notification-open" onClick={onOpen}>
      <span className="nx-notification-state" title={status.label}><Icon as={status.icon} size={16} /></span>
      <span className="nx-notification-copy"><span className="nx-notification-title">{event.title}</span>
        <span className="nx-notification-body">{PLAIN_LABELS.has(label) ? null : <b>{label}</b>}{visibleState === "failed" ? <ErrorSummary error={event.body} /> : String(event.body || "").replace(/^Needs you:\s*/i, "")}</span></span>
      <time dateTime={event.at} title={repeat > 1 ? `${repeat} notices like this from this chat; the newest is shown` : undefined}>{shortTime(Date.parse(event.at))}</time>
    </button>
    {approval && !compact ? <div className="nx-notification-answer"><Button size="sm" variant="primary" disabled={busy} onClick={() => void answer("approve")}>Approve</Button><Button size="sm" disabled={busy} onClick={() => void answer("decline")}>Decline</Button>{error ? <p role="alert"><ErrorNotice error={error} /></p> : null}</div> : null}
    {onDismiss ? <CloseButton size="sm" className="nx-notification-dismiss" label={`Mark as read: ${event.title}`} onClick={onDismiss} /> : null}
  </div>;
}

/** The questions under the sidebar's one "Needs you" heading that have no chat row there: asked by a pinned or helper
 *  chat, or by something that is not a chat. Only fresh ones: older ones wait in the bell and at the foot of Home.
 *  One of them is a row with its own words; more are one row that opens the bell. */
export function useNeedsYouQuestions(rowIds, live = true) {
  const needs = useNeedsYou();
  if (!live || !needs.known) return { count: 0, node: null };
  const shown = new Set(rowIds);
  const rest = needs.view.needs.filter(item => !shown.has(item.row?.id));
  if (!rest.length) return { count: 0, node: null };
  const event = rest.length === 1 ? rest[0].event : null;
  const text = event ? event.title || event.body : `${rest.length} more ${rest.length === 1 ? "question" : "questions"}`;
  return { count: rest.length, node: <button type="button" data-roving className="nx-row is-question" title={event?.body || undefined}
    onClick={() => (event ? openAttention(event) : window.dispatchEvent(new Event("nx:notifications-open")))}>
    <span className="nx-row-mark"><Icon as={Bell} size={16} /></span><span className="nx-row-main"><span className="nx-row-title">{text}</span></span>
  </button> };
}

/**
 * One row for notices that say the same thing about the same chat ("Claude Code turn: work stopped" four times at
 * 17:29): the newest stands for the rest, with how many there were. Events arrive newest first.
 */
function foldRepeats(events) {
  const rows = new Map();
  for (const event of events) {
    const key = [attentionChat(event) || event.id, event.kind, event.title, String(event.body || "").slice(0, 80)].join("\u0000");
    const row = rows.get(key);
    if (row) row.count += 1; else rows.set(key, { event, count: 1 });
  }
  return [...rows.values()];
}

/** The newest notice of each chat, with the ids of all it stands for, so one press marks them all as read. Two chats
 *  with one name read as the same line twice, so a name counts once too. */
function onePerChat(events, nameOf = () => "") {
  const rows = [], byKey = new Map();
  for (const event of events) {
    const keys = [attentionChat(event), nameOf(event)].filter(Boolean);
    let row = keys.map(key => byKey.get(key)).find(Boolean);
    if (row) row.ids.push(event.id); else rows.push(row = { event, ids: [event.id] });
    for (const key of keys) if (!byKey.has(key)) byKey.set(key, row);
  }
  return rows;
}
