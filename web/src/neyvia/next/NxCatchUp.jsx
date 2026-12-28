import { useEffect, useRef } from "react";
import { local } from "./nxPrimitives.jsx";
import { messageAuthor, unreadBoundary } from "./nxCatchUpModel.js";
import "./nxCatchUp.css";

/** Who sent it, where that is not plain from its place: your own messages sit on the right and the agent's on the left,
 *  so only someone else's name is written. The time of your own message shows when you point at it. */
export function MessageMeta({ item }) {
  const at = Date.parse(item?.at);
  const who = messageAuthor(item);
  const own = item?.kind === "user" && ["You", "Sent message"].includes(who);
  if (item?.kind === "assistant" && who === "Agent") return null;
  return <div className={`nx-message-meta${own ? " is-own" : ""}`}><span>{who}</span>{Number.isFinite(at) ? <time dateTime={item.at} title={new Date(at).toLocaleString("en-GB")}>{new Date(at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}</time> : null}</div>;
}

// Freeze the return boundary for this visit. Incoming items must not move the divider.
// Only local browser memory is written; never send a seen mutation to the service.
export function useCatchUpSeen(sessionId, items, status) {
  const visit = useRef(null);
  if (visit.current?.sessionId !== sessionId) visit.current = { sessionId, seen: local.get(`catchup.seen.${sessionId}`, null) };
  const seen = visit.current.seen;
  useEffect(() => {
    if (status !== "ready") return undefined;
    const remember = () => {
      if (document.hidden) return;
      const latest = items.filter(item => !item.optimistic && Number.isFinite(Date.parse(item.at))).at(-1);
      if (latest) local.set(`catchup.seen.${sessionId}`, { at: latest.at });
    };
    remember();
    document.addEventListener("visibilitychange", remember);
    return () => document.removeEventListener("visibilitychange", remember);
  }, [sessionId, items, status]);
  return { id: unreadBoundary(items, seen), at: seen?.at };
}
export function NewSince({ block, unread }) {
  if (!unread?.id || !(block.items || [block.item]).some(item => item?.id === unread.id)) return null;
  return <div className="nx-new-since" role="separator"><span>New since you looked · {new Date(unread.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}</span></div>;
}
