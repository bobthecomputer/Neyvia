import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";

import { Button, CloseButton, Icon } from "./nxPrimitives.jsx";
import { os, useOs } from "./nxOsStore.js";
import { backendBase } from "./nxApi.js";
import { sessionsAction } from "./nxBus.js";
import { ErrorNotice, ToastError } from "./NxErrorNotice.jsx";
import { noticeWords, presentError } from "./nxErrorModel.js";
import { announce } from "./nxAnnounce.js";
import { connectionSnapshot, subscribeConnection, tryConnectionNow } from "./nxServiceFetch.js";
import { placeToasts } from "./nxToastPlace.js";

// Choice notifications come only from the attention feed. Other toasts are local feedback/undo. A notice stands where it
// covers nothing to press (nxToastPlace), and good news leaves with the screen it was about.

const ICONS = { info: Info, success: CircleCheck, warning: TriangleAlert, error: CircleAlert };
const LIFETIME = { info: 5000, success: 5000, warning: 12000, error: 12000 };
// Notices are drawn together with their words, which a screen reader may miss: announce() speaks them from a place it already
// knows, without the names of the buttons. An error is said at once, the rest when the reader has finished its sentence.
const useSpoken = (text, assertive = false) => useEffect(() => { if (text) announce(text, { assertive }); }, [text]); // eslint-disable-line react-hooks/exhaustive-deps

const JUST_SAID_MS = 1200; // said on the way to the next screen ("Note added to a new chat"): it belongs there

function Toast({ notice, onOpenChat }) {
  const sticky = Boolean(notice.sticky);
  useEffect(() => {
    if (sticky) return undefined;
    const timer = setTimeout(() => os.dismiss(notice.id), (LIFETIME[notice.level] || 5000) + (notice.undo || notice.action ? 5000 : 0));
    return () => clearTimeout(timer);
  }, [notice.id, notice.level, notice.undo, notice.action, sticky]);
  const failed = notice.level === "error" ? presentError({ message: notice.message, detail: notice.detail }) : null;
  useSpoken(failed ? `${notice.title || failed.title}. ${failed.sentence}` : [noticeWords(notice.message), notice.detail].filter(Boolean).join(". "), sticky || Boolean(failed));
  return (
    <div className={`nx-toast is-${notice.level || "info"}`} data-notice-id={notice.id}>
      {notice.level !== "error" ? <Icon as={ICONS[notice.level] || Info} size={15} /> : null}
      <div className="nx-toast-text">
        {notice.level === "error" ? <ToastError silent error={{ message: notice.message, detail: notice.detail }} title={notice.title} onAction={notice.action?.run} actionLabel={notice.action?.label} /> : <>
          <span>{noticeWords(notice.message)}</span>
          {notice.detail ? <span className="nx-toast-sub">{notice.detail}</span> : null}
        </>}
      </div>
      {notice.undo ? <Button size="sm" onClick={() => { void sessionsAction(notice.undo.ids, notice.undo.verb, notice.undo.args, notice.undo.patch); os.dismiss(notice.id); }}>Undo</Button> : null}
      {notice.action && notice.level !== "error" ? <Button size="sm" onClick={() => { void notice.action.run(); os.dismiss(notice.id); }}>{notice.action.label}</Button> : null}
      {notice.open ? <Button size="sm" onClick={() => { onOpenChat(notice.open); os.dismiss(notice.id); }}>Open</Button> : null}
      <CloseButton size="sm" label="Dismiss" onClick={() => { notice.onDismiss?.(); os.dismiss(notice.id); }} />
    </div>
  );
}

// An away notice keeps its own lifetime while it sits inside the shared line.
function Expire({ notice }) {
  const sticky = Boolean(notice.approvalId || notice.sticky);
  useEffect(() => {
    if (sticky) return undefined;
    const timer = setTimeout(() => os.dismiss(notice.id), LIFETIME[notice.level] || 5000);
    return () => clearTimeout(timer);
  }, [notice.id, notice.level, sticky]);
  return null;
}

const RANK = { error: 0, warning: 1, success: 2, info: 3 };

/** One line for every notice about another chat: the most urgent one by name, the rest as a count. */
export function awaySummary(notices = []) {
  if (!notices.length) return null;
  const [top] = [...notices].sort((a, b) => (RANK[a.level] ?? 3) - (RANK[b.level] ?? 3));
  const count = notices.length;
  // The general words for a failure do not say which chat failed: its name stands in front ("Fix the tide formula: could not finish").
  const failed = ({ message, about }) => { const { title } = presentError(message); return about ? `${about}: ${title.replace(/^This (?:work |connection )?/, "")}` : title; };
  const human = notice => notice.level === "error" ? failed(notice) : noticeWords(notice.message);
  return { level: top.level || "info", text: count === 1 ? human(top) : `${count} updates from other chats`, title: notices.map(human).join("\n") };
}

function AwayLine({ notices }) {
  const summary = awaySummary(notices);
  useSpoken(summary.text);
  const clear = markRead => notices.forEach(notice => { if (markRead) notice.onDismiss?.(); os.dismiss(notice.id); });
  return (
    <div className={`nx-toast-away is-${summary.level}`} data-nx-away-line>
      {notices.map(notice => <Expire key={notice.id} notice={notice} />)}
      <button type="button" className="nx-toast-away-open" title={summary.title}
        onClick={() => { if (notices.length === 1 && notices[0].action) void notices[0].action.run(); else window.dispatchEvent(new Event("nx:notifications-open")); clear(false); }}>
        <span className="nx-dot" aria-hidden="true" />
        <span className="nx-toast-away-text">{summary.text}</span>
      </button>
      <CloseButton size="sm" label="Dismiss" onClick={() => clear(true)} />
    </div>
  );
}

/** The PC refused the connection, or takes requests and answers none. It is asked again by itself; Try now does not wait for that. */
function Reconnecting({ state }) {
  const [trying, setTrying] = useState(false);
  const [since] = useState(() => new Date().toLocaleTimeString("en-GB"));
  const silent = state === "silent";
  const title = silent ? "Your PC is not answering" : "Reconnecting\u2026";
  const line = silent ? "It may be asleep or very busy. Neyvia goes on by itself when it answers." : "The connection to your PC was interrupted. Your work stays here.";
  useSpoken(silent ? `${title}. ${line}` : `Reconnecting. ${line}`);
  useEffect(() => () => announce("Connected to your PC again."), []);
  const now = async () => { setTrying(true); await Promise.all([tryConnectionNow(), new Promise(resolve => setTimeout(resolve, 600))]); setTrying(false); };
  return (
    <div className="nx-toast is-info">
      <div className="nx-toast-text"><ErrorNotice silent kind="offline" variant="toast" title={title} error={{ message: line, detail: `${silent ? "Requests get no answer" : "Requests are refused"} at ${backendBase() || location.origin} since ${since}.` }} onRetry={() => { if (!trying) void now(); }} actionLabel={trying ? "Trying\u2026" : "Try now"} /></div>
    </div>
  );
}

export function NxToasts({ onOpenChat, screen = "" }) {
  const reconnecting = useSyncExternalStore(subscribeConnection, connectionSnapshot, () => "");
  const all = useOs(state => state.notices);
  const notices = all.filter(notice => !notice.approvalId);
  const host = useRef(null);
  const stage = useOs(state => (state.stage ? `${state.stage.type}:${state.stage.kind || state.stage.app}` : ""));
  const here = `${screen}|${stage}`, was = useRef(here);
  useLayoutEffect(() => {
    if (was.current !== here) {
      was.current = here;
      for (const notice of all) if (!notice.sticky && !notice.approvalId && !notice.away && ["info", "success", undefined].includes(notice.level) && Date.now() - notice.at > JUST_SAID_MS) os.dismiss(notice.id);
    }
    if (!host.current) return;
    const place = () => placeToasts(host.current, host.current?.closest(".nx-root"));
    place();
    const settled = setTimeout(place, 250); // a new screen draws its buttons a moment later
    let frame;
    const resize = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(place); };
    window.addEventListener("resize", resize);
    return () => { clearTimeout(settled); cancelAnimationFrame(frame); window.removeEventListener("resize", resize); };
  }, [here, all, reconnecting]);
  useLayoutEffect(() => {
    const element = host.current;
    const root = element?.closest(".nx-root") || document.querySelector(".nx-root");
    const measure = () => root?.style.setProperty("--nx-phone-notice-space", element ? `${Math.ceil(element.getBoundingClientRect().height)}px` : "0px");
    measure();
    const observer = element ? new ResizeObserver(measure) : null;
    if (element) observer.observe(element);
    return () => { observer?.disconnect(); root?.style.removeProperty("--nx-phone-notice-space"); };
  }, [notices.length, Boolean(reconnecting)]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!notices.length && !reconnecting) return null;
  const away = notices.filter(notice => notice.away && !notice.approvalId);
  return (
    <div ref={host} className="nx-toasts" data-sticky={notices.some(notice => notice.sticky) || undefined}>
      {reconnecting ? <Reconnecting state={reconnecting} /> : null}
      {notices.filter(notice => !away.includes(notice)).map(notice => <Toast key={notice.id} notice={notice} onOpenChat={onOpenChat} />)}
      {away.length ? <AwayLine notices={away} /> : null}
    </div>
  );
}
