import { NxPanelAppTabs } from "./NxPanelAppTabs.jsx";
import { NxLiveWorkspace, useChatScreens } from "./NxLiveWorkspace.jsx";
import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Maximize2, PictureInPicture2 } from "lucide-react";
import { NxGoalInfo } from "./NxGoalInfo.jsx";
import { NxChatCards } from "./NxChatCards.jsx";
import { NxCrewPanel } from "./NxCrewPanel.jsx";
import { NxReplay } from "./NxReplay.jsx";
import { NxOutputs, DecidedForYou } from "./NxChatOutputs.jsx";
import { NxWorkspacePanel } from "./NxWorkspacePanel.jsx";
import { NxIdeaAtlas } from "./NxIdeaAtlas.jsx";
import { Button, CloseButton, IconButton, local } from "./nxPrimitives.jsx";
import { useWorkspace } from "./nxWorkspaceHooks.js";
import { useRunView } from "./nxRunViewApi.js";
import { liveNow } from "./nxRunViewModel.js";
import { isLocalDevServer } from "./nxProjectPreviewModel.js";
import { useNx } from "./nxStore.js";
import { os } from "./nxOsStore.js";
import { orderWithPanel } from "./nxPlacementModel.js";
import { chatPanelTabs } from "./nxPanelModel.js";
import { decidedForYou, outputGroups } from "./nxCatchUpModel.js";
import { useChatOutputs } from "./nxChatCardsApi.js";
import "./nxChatPanel.css";

export function NxChatPanel({ session, tab = "details", onTab, onClose, full = false, onFull, onMini, phone = false, floating = false }) {
  const items = useNx(s => s.threads[session?.id]?.items);
  const { view, status: runStatus } = useRunView(session?.id, { working: session?.status === "working" });
  const workspace = useWorkspace(session?.id);
  const { screens, recording } = useChatScreens(session?.id);
  const live = liveNow(view, items || []);
  const published = useChatOutputs(session, true);
  const reading = runStatus === "loading" || runStatus === "idle" || published.status === "loading";
  const git = workspace.data;
  const tabs = chatPanelTabs({
    live: Boolean(live.pick || live.addresses.some(row => row.http?.ok && isLocalDevServer(row.target)) || screens.length || recording.run?.cuaSession),
    outputs: Boolean(outputGroups(view?.assets).made.length || published.items.length),
    // A branch with nothing edited can still hold commits to send or an open pull request.
    changes: Boolean(git?.changes?.length || git?.pullRequest || git?.repo && git.ahead > 0),
    helpers: Boolean(view?.agents?.length || session?.sidebar?.agents?.length), history: Boolean(items?.length), decisions: decidedForYou(items).length > 0,
    // Asked for by name, a tab shows even while it is empty or still being read, so the panel never jumps away from it.
    asked: tab === "atlas" || reading ? tab : "",
  });
  const selected = tabs.some(t => t.id === tab) ? tab : "details";
  const visited = useRef(new Set()); visited.current.add(selected);
  const drag = useRef(null);
  const body = id => id === "outputs" ? <NxOutputs session={session} /> : id === "decisions" ? <DecidedForYou sessionId={session.id} onClose={onClose} /> : id === "live" ? <NxLiveWorkspace session={session} /> : id === "changes" ? <NxWorkspacePanel session={session} /> : id === "helpers" ? <NxCrewPanel session={session} /> : id === "history" ? <NxReplay sessionId={session.id} title={session.title} /> : id === "atlas" ? <NxIdeaAtlas session={session} /> : <NxChatCards session={session} />;
  // The button in the chat's bar and Ctrl \ open and close this panel; Escape inside it closes it too.
  const onKeyDown = event => {
    if (event.key !== "Escape" || event.defaultPrevented || event.target.closest("input, textarea, select, [contenteditable]")) return;
    event.preventDefault(); event.stopPropagation();
    if (full) return onFull();
    onClose();
    document.querySelector(".nx-session-actions [aria-expanded]:last-child")?.focus();
  };
  return <section className={`nx-chat-panel${full ? " is-full" : ""}${phone ? " is-phone-panel" : ""}`} aria-label="Beside the chat" onKeyDown={onKeyDown}>
    <header className="nx-chat-panel-head" onPointerDown={event => { if (event.button !== 0 || event.target.closest("button, select")) return; drag.current = event.clientX; event.currentTarget.setPointerCapture(event.pointerId); }} onPointerUp={event => {
      // Only a deliberate drag to the outer fifth of the window moves the panel (as a window drop does): a small slip
      // on a wide panel moved it, and Preview then opened on the left (19 Nov).
      if (drag.current == null) return; const moved = Math.abs(event.clientX - drag.current) > 120; drag.current = null;
      const side = event.clientX < innerWidth * 0.2 ? "left" : event.clientX > innerWidth * 0.8 ? "right" : null;
      if (moved && side) os.updateLayout(layout => ({ ...layout, order: orderWithPanel(layout.order, side) }));
    }}>
      {phone ? <Button size="sm" icon={ArrowLeft} onClick={onClose}>Chat</Button> : full ? <Button size="sm" icon={ArrowLeft} onClick={onFull}>Back to chat</Button> : null}
      <NxPanelAppTabs nativeTabs={tabs} selected={selected} onTab={onTab} />
      {!phone && onFull && !full ? <IconButton icon={Maximize2} label="Show panel full screen (F)" onClick={onFull} /> : null}
      {!phone && selected === "live" && onMini ? <IconButton icon={PictureInPicture2} label="Keep as a mini player" onClick={onMini} /> : null}
      {/* Over the chat it covers the button that opened it, so it carries its own way out. */}
      {floating && !phone && !full ? <CloseButton size="md" label="Close the side panel" onClick={onClose} /> : null}
    </header>
    <div className="nx-chat-panel-body">{tabs.filter(t => visited.current.has(t.id)).map(t => <div key={t.id} id={`nx-panel-${t.id}`} role="tabpanel" aria-labelledby={`nx-panel-tab-${t.id}`} hidden={selected !== t.id} className="nx-chat-panel-page">{session?.id ? body(t.id) : null}</div>)}</div>
    <NxGoalInfo sessionId={session?.id} working={session?.status === "working"} location="panel" />
  </section>;
}

// How far the message box reaches up from the bottom of the window, so a corner there stays above it.
function useBoxHeight(place) {
  const [height, setHeight] = useState(0);
  useEffect(() => {
    const measure = () => {
      const box = document.querySelector(".nx-main .nx-composer:not(.is-hero)")?.getBoundingClientRect();
      setHeight(box?.height && box.bottom > innerHeight - 120 ? Math.round(innerHeight - box.top) : 0);
    };
    const observer = new ResizeObserver(measure), timers = [0, 400, 1500].map(wait => setTimeout(() => {
      const box = document.querySelector(".nx-main .nx-composer"); if (box) observer.observe(box);
      measure();
    }, wait));
    window.addEventListener("resize", measure);
    return () => { timers.forEach(clearTimeout); observer.disconnect(); window.removeEventListener("resize", measure); };
  }, [place]);
  return height;
}

export function NxMiniPanel({ session, place = "", onRestore, onClose }) {
  const boxHeight = useBoxHeight(place);
  const [corner, setCorner] = useState(() => local.get("panel.miniCorner", "bottom-right"));
  const drag = useRef(null), suppressClick = useRef(false);
  return <section className={`nx-mini-player is-${corner}`} style={{ "--nx-mini-floor": `${boxHeight}px` }} aria-label={`Mini player: ${session.title || "Live chat"}`}>
    <header onPointerDown={event => {
      if (event.button !== 0 || event.target.closest('[aria-label="Close mini player"]')) return;
      drag.current = { x: event.clientX, y: event.clientY }; event.currentTarget.setPointerCapture(event.pointerId);
    }} onPointerUp={event => {
      const from = drag.current; drag.current = null;
      if (!from || Math.hypot(event.clientX - from.x, event.clientY - from.y) < 6) return;
      suppressClick.current = true;
      const next = `${event.clientY < innerHeight / 2 ? "top" : "bottom"}-${event.clientX < innerWidth / 2 ? "left" : "right"}`;
      setCorner(next); local.set("panel.miniCorner", next);
    }} onClickCapture={event => { if (suppressClick.current) { suppressClick.current = false; event.preventDefault(); event.stopPropagation(); } }}>
      <button type="button" onClick={onRestore}>{session.title || "Back to live chat"}</button><CloseButton label="Close mini player" onClick={onClose} />
    </header><div className="nx-mini-player-body"><NxLiveWorkspace session={session} mini /></div>
  </section>;
}
