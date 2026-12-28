import { useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import "./nxBubbles.css";
import { ProviderMark } from "./ProviderMark.jsx";
import { StatusDot, useTick } from "./nxPrimitives.jsx";
import { useNx } from "./nxStore.js";
import { getOs, os, useOs } from "./nxOsStore.js";
import { chatAsks } from "./nxOverviewPresentation.js";
import { markFor } from "./NxSidebarParts.jsx";
import { NxBubbleWindow } from "./NxBubbleWindow.jsx";
import { getBubbleChat, openChatBubble, closeChatBubble, windowForShortcut, NEW_CHAT_BUBBLE } from "./nxBubbleChat.js";
import { focusedWindowId, trackFocusedWindow } from "./nxComments.js";
import { stageTitle } from "./NxStage.jsx";
import { useApps } from "./nxApps.js";

const SIZE = 52;
const EDGE = 10;
function stateOf(row, now) {
  if (!row) return "idle";
  if (row.status === "working") return "running";
  return chatAsks(row, now) ? "needs" : "idle";
}

function Bubble({ bubble, row, open, onDock }) {
  const drag = useRef(null);
  const dragged = useRef(false);
  const [dragAt, setDragAt] = useState(null); // live position while dragging, in px
  const now = Date.now();
  const tone = stateOf(row, now);
  const place = dragAt || {
    x: bubble.x < 0.5 ? EDGE : window.innerWidth - SIZE - EDGE,
    y: Math.min(window.innerHeight - SIZE - 40, Math.max(EDGE, bubble.y * window.innerHeight - SIZE / 2)),
  };
  const onPointerDown = event => {
    if (event.button !== 0) return;
    dragged.current = false;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { dx: event.clientX - place.x, dy: event.clientY - place.y, moved: false, x0: event.clientX, y0: event.clientY };
  };
  const onPointerMove = event => {
    if (!drag.current) return;
    if (!drag.current.moved && Math.hypot(event.clientX - drag.current.x0, event.clientY - drag.current.y0) < 5) return;
    drag.current.moved = true;
    dragged.current = true;
    setDragAt({ x: event.clientX - drag.current.dx, y: event.clientY - drag.current.dy });
  };
  const onPointerUp = event => {
    const current = drag.current;
    drag.current = null;
    if (!current) return;
    if (!current.moved) return; // the native click also handles Enter and Space
    // Snap to the nearer side; keep the height the user chose.
    const x = event.clientX < window.innerWidth / 2 ? 0 : 1;
    os.moveBubble(bubble.id, x, (event.clientY - current.dy + SIZE / 2) / window.innerHeight);
    setDragAt(null);
  };
  const title = row?.title || "Chat";
  const label = `${title}: ${tone === "running" ? "running" : tone === "needs" ? "needs you" : "idle"}`;
  // A floating chat stays over every screen, so it says what it is and leaves in one click (the × on hover).
  return (
    <div className={`nx-bubble-slot${dragAt ? " is-dragging" : ""}`} style={{ transform: `translate3d(${place.x}px, ${place.y}px, 0)` }}>
      <button type="button" data-session-id={bubble.id} className={`nx-bubble-float is-${tone}${dragAt ? " is-dragging" : ""}${open ? " is-open" : ""}`}
        aria-label={`Floating chat: ${label}`} title={`Floating chat: ${label}. Click to open, drag to move.`} aria-expanded={open}
        onClick={() => { if (!dragged.current) os.openBubble(bubble.id); dragged.current = false; }}
        onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={() => { drag.current = null; setDragAt(null); }}
        onKeyDown={event => { if (event.key === "Delete") os.unfloat(bubble.id); else if (event.key === "d" && onDock) onDock(bubble.id); }}>
        <span className="nx-bubble-ring" aria-hidden="true" />
        <ProviderMark id={row ? markFor(row) : "neyvia"} size={24} />
        {row?.unread ? <span className="nx-bubble-unread" aria-hidden="true" /> : null}
        {tone === "needs" ? <span className="nx-bubble-badge" aria-hidden="true"><StatusDot tone="gold" /></span> : null}
      </button>
      {dragAt ? null : (
        <button type="button" className="nx-bubble-close" aria-label={`Stop floating ${title}`} title="Stop floating (the chat stays in your list)"
          onClick={() => { if (open) closeChatBubble(); os.unfloat(bubble.id); }}>
          <X size={12} strokeWidth={2} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

export function NxBubbles({ session, rows, onOpenChat, onDock = null, phone = false }) {
  const bubbles = useOs(state => state.bubbles);
  const openId = useOs(state => state.bubbleOpen);
  const sessions = useNx(state => state.sessions);
  const byId = useMemo(() => new Map([...Object.values(sessions), ...rows].map(row => [row.id, row])), [rows, sessions]);
  const { suites } = useApps();
  const windows = useOs(state => state.windows);
  useEffect(() => trackFocusedWindow(), []);
  useEffect(() => {
    const context = () => { const win = windowForShortcut(focusedWindowId()); return { winId: win?.id || "", desc: win?.desc || null, title: win ? stageTitle(win.desc, suites) : "Neyvia" }; };
    const onKey = event => {
      if (phone || !((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && (event.code === "KeyJ" || event.key === "j"))) return;
      event.preventDefault();
      if (getOs().bubbleOpen) closeChatBubble();
      else openChatBubble({ ...context(), sessionId: session?.id || undefined });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [session?.id, suites, phone]);
  useEffect(() => {
    if (!openId) return;
    const chat = getBubbleChat();
    if (!getOs().bubbleChats[openId]) {
      const win = windowForShortcut(focusedWindowId());
      os.patchBubbleChat(openId, { winId: win?.id || "", desc: win?.desc || null, title: win ? stageTitle(win.desc, suites) : "Neyvia" });
    } else if (chat.winId && !windows.some(win => win.id === chat.winId)) {
      os.patchBubbleChat(openId, { winId: "", desc: null, title: "Neyvia" });
    }
  }, [openId, windows, suites]);
  useTick(bubbles.some(bubble => byId.get(bubble.id)?.status === "working"), 15000);
  // Re-place bubbles when the window changes size: positions are fractions of it.
  const [, setTick] = useState(0);
  useEffect(() => {
    const onResize = () => setTick(value => value + 1);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  if (!bubbles.length || phone) return null;
  return (
    <div className="nx-bubbles" aria-label="Floating chats">
      {bubbles.map(bubble => (
        <Bubble key={bubble.id} bubble={bubble} row={bubble.id === NEW_CHAT_BUBBLE ? { title: "New chat", category: "native" } : byId.get(bubble.id)} open={openId === bubble.id} onDock={onDock} />
      ))}
      {openId ? <NxBubbleWindow key={openId} rows={rows} onOpenChat={onOpenChat} onDock={onDock} /> : null}
    </div>
  );
}
