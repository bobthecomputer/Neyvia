import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, ArrowUpRight, Maximize2, Minimize2, PanelRightOpen, SquarePen } from "lucide-react";

import { ProviderMark } from "./ProviderMark.jsx";
import { NxThread } from "./NxThread.jsx";
import { forgetProviderOptions, NxComposer, useProviderOptions } from "./NxComposer.jsx";
import { ComposerSettings } from "./NxComposerSettings.jsx";
import { useDangerMode } from "./NxDangerMode.jsx";
import { fullMode, pickedMode, turnAccess } from "./nxAccessModel.js";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { NewChatSettings } from "./NxNewChatSettings.jsx";
import { NxRunChip } from "./NxRunChip.jsx";
import { newChatApp, newChatDefaults, offeredDefaults } from "./nxNewChatDefaults.js";
import { recentFolders } from "./nxNewChatFolders.js";
import { timeOptions } from "./nxPersistentTime.js";
import { CommentsStrip } from "./NxComments.jsx";
import { billingNote, preferredTransport } from "./NxRoutePicker.jsx";
import { appLabel } from "./NxSidebar.jsx";
import { markFor } from "./NxSidebarParts.jsx";
import { Menu } from "./NxPage.jsx";
import { CloseButton, Icon, local, Spinner, touchTyping } from "./nxPrimitives.jsx";
import { loadList, openThread, startSession, useNx, waitForRunSession } from "./nxStore.js";
import { withContext } from "./nxContextBlock.js";
import { BUBBLE_HINT, BUBBLE_MIN, bindBubbleSession, closeChatBubble, contextBlock, geometryFor, saveGeometry, setBubbleNewChat, toggleBubbleExpanded, useBubbleChat } from "./nxBubbleChat.js";

// The bubble mini window shares the real thread and composer with the dock.
// Drag it by its title bar, resize it from any edge or corner, expand
// it nearly full, close it. Its place is remembered per app. The chat inside is
// the real one (NxThread + NxComposer), so replies stream here and the full
// chat stays in the sidebar as usual.

const EDGES = ["n", "e", "s", "w", "ne", "nw", "se", "sw"];
const viewportNow = () => ({ width: window.innerWidth, height: window.innerHeight });

function useBubbleChatGeometry(desc, expanded) {
  const [viewport, setViewport] = useState(viewportNow);
  const [geom, setGeom] = useState(() => geometryFor(desc, viewportNow()));
  const key = desc ? `${desc.type}:${desc.app || desc.kind}` : "chat";
  useEffect(() => {
    const onResize = () => setViewport(viewportNow());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  // A different app brings its own remembered place; a resize keeps the place inside the window.
  useEffect(() => { setGeom(geometryFor(desc, viewport)); }, [key, viewport]); // eslint-disable-line react-hooks/exhaustive-deps
  const commit = useCallback(next => { setGeom(next); saveGeometry(desc, next); }, [desc]);
  const shown = expanded ? { x: Math.round(viewport.width * 0.06), y: Math.round(viewport.height * 0.06), w: Math.round(viewport.width * 0.88), h: Math.round(viewport.height * 0.88) } : geom;
  return { geom: shown, setGeom, commit, viewport };
}

function useDragResize({ geom, setGeom, commit, viewport, enabled }) {
  const press = useRef(null);
  const start = (mode, event) => {
    if (!enabled || event.button !== 0) return;
    if (mode === "move" && (!event.currentTarget.contains(event.target) || event.target.closest("button, a, input, textarea, select"))) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    press.current = { mode, x0: event.clientX, y0: event.clientY, from: geom, id: event.pointerId, last: geom };
  };
  const move = event => {
    const current = press.current;
    if (!current || current.id !== event.pointerId) return;
    const dx = event.clientX - current.x0; const dy = event.clientY - current.y0;
    const from = current.from;
    const right = from.x + from.w; const bottom = from.y + from.h;
    const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));
    let { x, y, w, h } = from;
    if (current.mode === "move") {
      // The window stays whole on screen: moving never loses its title bar or its edges.
      x = clamp(from.x + dx, 8, viewport.width - w - 8);
      y = clamp(from.y + dy, 8, viewport.height - h - 8);
    } else {
      if (current.mode.includes("e")) w = clamp(from.w + dx, BUBBLE_MIN.w, viewport.width - 8 - from.x);
      if (current.mode.includes("s")) h = clamp(from.h + dy, BUBBLE_MIN.h, viewport.height - 8 - from.y);
      if (current.mode.includes("w")) { x = clamp(from.x + dx, 8, right - BUBBLE_MIN.w); w = right - x; }
      if (current.mode.includes("n")) { y = clamp(from.y + dy, 8, bottom - BUBBLE_MIN.h); h = bottom - y; }
    }
    current.last = { x, y, w, h };
    setGeom(current.last);
  };
  const end = event => {
    const current = press.current;
    if (!current || current.id !== event.pointerId) return;
    press.current = null;
    commit(current.last);
  };
  return { start, move, end };
}

// A new chat about this app, for when there is no chat to carry over: the New chat box, with where and who under the words.
const AGENTS = [["neyvia", "neyvia"], ["claude-code", "claude"], ["codex", "codex"], ["opencode", "opencode"]];

// What you were writing in a bubble that has no chat yet: closing it by accident does not lose the words.
const asking = new Map();
function BubbleNewChat({ bubbleId, winId, desc, title, sessions }) {
  const [app, setApp] = useState(newChatApp);
  const sources = useNx(current => current.list.sources);
  const available = useMemo(() => sources?.length
    ? sources.map(source => ({ ...source, available: source.canStart ?? source.available, mark: source.app === "claude-code" ? "claude" : source.app }))
    : AGENTS.map(([id, mark]) => ({ app: id, mark })), [sources]);
  const folders = useMemo(() => recentFolders(sessions), [sessions]);
  // Nothing picked means what it means in the New chat box: no folder (the owner's "When I don't choose a folder" decides
  // on the PC), and the model and access of Settings > Basics. Never the last chat's project or its access.
  const [folder, setFolder] = useState(null);
  const [asked, setAsked] = useState(0);
  const options = useProviderOptions(app, null, asked);
  const dangerOn = useDangerMode();
  const [draft, setDraft] = useState(() => asking.get(bubbleId) || "");
  useEffect(() => { if (draft) asking.set(bubbleId, draft); else asking.delete(bubbleId); }, [bubbleId, draft]);
  const [choice, setChoice] = useState(() => newChatDefaults(app));
  useEffect(() => { if (options) setChoice(current => offeredDefaults(current, options)); }, [options]);
  const [state, setState] = useState({ busy: false, error: "" });
  const input = useRef(null);
  const { pendingRun: pending } = useBubbleChat();
  const transports = app === "claude-code" && options?.transports?.length ? options.transports : null;
  const transport = transports ? (choice.transport || preferredTransport(transports)) : null;
  const modes = options?.permissionModes || [];
  const automatic = dangerOn ? fullMode(modes) : null;
  const permission = pickedMode(choice.permission) || automatic;
  useEffect(() => { input.current?.focus(); }, []);
  useEffect(() => { setBubbleNewChat(bubbleId, { app, cwd: folder?.path, model: choice.model || null, effort: choice.effort || null, transport }); return () => setBubbleNewChat(bubbleId, null); }, [bubbleId, app, folder?.path, choice.model, choice.effort, transport]);
  const pick = next => { setApp(next); setChoice(newChatDefaults(next)); local.set("new.app", next); };
  const start = async () => {
    const message = draft.trim();
    if (!message || state.busy || !options) return; // until its access modes are read, the access shown here is not known
    setState({ busy: true, error: "" });
    try {
      const block = contextBlock({ winId, desc, title });
      const run = await startSession(app, folder?.path || "", withContext(message, block), { model: choice.model || null, effort: choice.effort || null, ...turnAccess(choice.permission, automatic), transport, ...timeOptions(app, choice) });
      const sessionId = run?.sessionId || await waitForRunSession(run?.runId || run?.run?.runId);
      void loadList();
      if (!sessionId) throw new Error("The run started, but its chat has not appeared yet. Check the run before sending again.");
      local.set(`choice.${sessionId}`, { model: choice.model || null, effort: choice.effort || null, permission: choice.permission || null, transport, ...timeOptions(app, choice) }); // not Danger mode's: it ends with that switch
      bindBubbleSession(sessionId, bubbleId);
      asking.delete(bubbleId); setDraft("");
      setState({ busy: false, error: "" });
    } catch (failure) {
      setState({ busy: false, error: failure?.message || "The chat couldn't be started." });
    }
  };
  return (
    <div className="nx-mini-new">
      {desc ? <p className="nx-mini-new-intro">What is open in {title || "this window"} and what you selected there go with your first message.</p> : null}
      {pending ? <p className="nx-mini-pending" role="status"><Spinner size={13} />Comments sent. The chat appears here the moment it starts.</p> : null}
      <CommentsStrip winId={winId} desc={desc} title={title} sessionId={null} onSent={bindBubbleSession} />
      <form className="nx-composer nx-mini-form" onSubmit={event => { event.preventDefault(); void start(); }}>
        <textarea ref={input} rows={3} value={draft} placeholder={BUBBLE_HINT} aria-label="First message" onChange={event => setDraft(event.target.value)}
          onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !touchTyping()) { event.preventDefault(); void start(); } }} />
        <div className="nx-composer-bar">
          <div className="nx-composer-setup" onKeyDown={event => { if (event.key === "Enter" && event.target.matches("input") && event.target.form === event.currentTarget.closest("form")) event.preventDefault(); }}>
            <NxFolderPicker compact value={folder} recent={folders} title="Choose a folder" noneLabel="No folder" hint="Where the agent should work" onChange={setFolder} />
            <NxRunChip app={app} models={options?.models || []} model={choice.model} effort={choice.effort} {...timeOptions(app, choice)} modes={modes} permission={permission}>
              <NewChatSettings available={available} app={app} onApp={pick} />
              <ComposerSettings app={app} models={options?.models || []} loading={!options} unavailable={options?.unavailable} onRetry={() => { forgetProviderOptions(app); setAsked(value => value + 1); }}
                model={choice.model || null} effort={choice.effort || null} {...timeOptions(app, choice)}
                billing={app === "claude-code" ? "agent-sdk-credits" : null} note={billingNote(transports ? options : null, transport)}
                modes={modes} permission={permission} transports={transports} transport={transport} onChange={patch => setChoice(current => ({ ...current, ...patch }))} />
            </NxRunChip>
          </div>
          <div className="nx-composer-right">
            <button type="submit" className="nx-send" aria-label="Start chat" disabled={!draft.trim() || !options || state.busy || Boolean(pending)}>
              {state.busy ? <Spinner size={13} /> : <Icon as={ArrowUp} size={16} />}
            </button>
          </div>
        </div>
      </form>
      {state.error ? <p className="nx-mini-error" role="alert">{(<ErrorNotice error={state.error} />)}</p> : null}
    </div>
  );
}

export function NxBubbleWindow({ rows, onOpenChat, onDock }) {
  const { bubbleId, winId, desc, title, sessionId, expanded } = useBubbleChat();
  const sessions = useNx(state => state.sessions);
  const session = sessionId ? (rows.find(row => row.id === sessionId) || sessions[sessionId]) : null;
  const appName = session ? (session.category === "connected" ? appLabel(session.app) : "Neyvia") : "Neyvia";
  const { geom, setGeom, commit, viewport } = useBubbleChatGeometry(desc, expanded);
  const { start, move, end } = useDragResize({ geom, setGeom, commit, viewport, enabled: !expanded });
  const frame = useRef(null);
  const getBlock = useCallback(() => contextBlock({ winId, desc, title }), [winId, desc, title]);
  useEffect(() => { if (sessionId) void openThread(sessionId); }, [sessionId]);
  // Focus goes to the message box when it opens and returns to where it was when it closes.
  // Read before the box inside takes the keyboard for itself, or "where it was" would be that box.
  const previous = useRef(null);
  useLayoutEffect(() => { previous.current = document.activeElement; }, []);
  useEffect(() => {
    requestAnimationFrame(() => frame.current?.querySelector("textarea")?.focus());
    return () => { if (previous.current?.isConnected) previous.current.focus?.(); };
  }, []);
  const label = session?.title || (sessionId ? "Chat" : "New chat");
  return (
    <section ref={frame} className={`nx-mini${expanded ? " is-expanded" : ""}`} role="dialog" aria-label={`Chat about ${title || "this"}`}
      style={{ left: geom.x, top: geom.y, width: geom.w, height: geom.h }} data-chat-bubble-for={winId || undefined} data-session-id={sessionId || undefined}
      onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented && !event.target.closest?.("[role=listbox], [role=menu], .nx-portal-host")) { event.stopPropagation(); closeChatBubble(); } }}>
      <header className={`nx-mini-head${expanded ? "" : " is-handle"}`} onPointerDown={event => start("move", event)} onPointerMove={move} onPointerUp={end} onPointerCancel={end}>
        <ProviderMark id={session ? markFor(session) : "neyvia"} size={16} />
        <div className="nx-mini-title">
          <strong title={label}>{label}</strong>
          {desc && title ? <span title={`About ${title}`}>about {title}</span> : null}
        </div>
        <Menu label="Menu for this chat" size="sm" items={[
          sessionId && onDock ? { id: "dock", label: "Keep it beside the app", icon: PanelRightOpen, onSelect: () => onDock(sessionId) } : null,
          sessionId ? { id: "open", label: "Open it as the main chat", icon: ArrowUpRight, onSelect: () => { closeChatBubble(); onOpenChat(sessionId); } } : null,
          { id: "size", label: expanded ? "Make it smaller" : "Make it larger", icon: expanded ? Minimize2 : Maximize2, onSelect: toggleBubbleExpanded },
          sessionId ? { id: "new", label: "New chat about this", icon: SquarePen, onSelect: () => bindBubbleSession(null) } : null,
        ].filter(Boolean)} />
        <CloseButton size="sm" label="Close the chat" onClick={closeChatBubble} />
      </header>
      {sessionId ? (
        <>
          <div className="nx-mini-thread"><NxThread sessionId={sessionId} appName={appName} /></div>
          <CommentsStrip winId={winId} desc={desc} title={title} sessionId={sessionId} onSent={bindBubbleSession} />
          <NxComposer key={sessionId} className="nx-mini-composer" sessionId={sessionId} session={session} appName={appName} onOpenChat={onOpenChat}
            placeholder={BUBBLE_HINT} contextBlock={getBlock} />
        </>
      ) : <BubbleNewChat key={`${bubbleId}:${winId}`} bubbleId={bubbleId} winId={winId} desc={desc} title={title} sessions={sessions} />}
      {expanded ? null : EDGES.map(edge => (
        <span key={edge} className={`nx-mini-edge is-${edge}`} aria-hidden="true"
          onPointerDown={event => start(edge, event)} onPointerMove={move} onPointerUp={end} onPointerCancel={end} />
      ))}
    </section>
  );
}

