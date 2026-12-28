import { Suspense, useEffect, useLayoutEffect, useRef, useState } from "react";
import { BookOpen, ChevronDown, ChevronLeft, CornerLeftUp, GitBranch, History, Map as MapIcon, Minimize2, MonitorSmartphone, PanelRight, Pause, Pencil, PictureInPicture2, Play, RotateCw } from "lucide-react";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Menu } from "./NxPage.jsx";
import { storyOpen, storyWaiting, toggleStory } from "./NxStory.jsx";
import { WorkStatus, useWorkStatus } from "./NxWorkStatus.jsx";
import { sessionAction } from "./nxBus.js";
import { shortTitle } from "./nxChatTitle.js";
import { keys } from "./nxMachine.js";
import { os } from "./nxOsStore.js";
import { fullChatName } from "./nxOverviewPresentation.js";
import { Button, Icon, IconButton, Popover, local } from "./nxPrimitives.jsx";
import { useCachedRunView } from "./nxRunViewApi.js";
import { focusWhenThere } from "./nxStageFocus.js";
import { canRestart, isRunActive, restartRun, resumeRun, stopRun, useNx } from "./nxStore.js";
import "./nxCatchUp.css";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { SurfaceBoundary, lazyScreen } from "./nxLazyScreen.jsx";
import "./nxSessionBar.css";

const NxChatPanel = lazyScreen(() => import("./NxChatPanel.jsx"), "NxChatPanel");
export const preloadChatPanel = NxChatPanel.preload;
export function SidePanel(props) {
  return <SurfaceBoundary name="The panel beside the chat"><Suspense fallback={<section className={`nx-chat-panel${props.full ? " is-full" : ""}${props.phone ? " is-phone-panel" : ""}`} aria-label="Beside the chat" aria-busy="true"><div className="nx-chat-panel-head" /><PaneLoading what="the panel" shape="form" compact /></section>}><NxChatPanel {...props} /></Suspense></SurfaceBoundary>;
}

// The header, then the conversation with its message box. Neither is ever remounted while the side panel opens or closes.
export function SessionFrame({ children, ...props }) {
  const { session, phone } = props;
  const body = useRef(null);
  const [narrow, setNarrow] = useState(phone);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setNarrow(entry.contentRect.width < 560));
    observer.observe(body.current);
    return () => observer.disconnect();
  }, []);
  return <>
    <ThreadHeader key={session.id || "loading"} {...props} compact={phone || narrow} />
    <div className="nx-session-body" ref={body}><div className="nx-main-body">{children}</div></div>
  </>;
}

function ChatHeading({ title, shown }) {
  const heading = useRef(null), words = useRef(null), anchor = useRef(null);
  const [clipped, setClipped] = useState(false);
  const [open, setOpen] = useState(false);
  // A short name can still be cut by the available space. Measure against the
  // whole heading so adding a chevron doesn't permanently count as clipping.
  useLayoutEffect(() => {
    if (shown !== title) return;
    const measure = () => setClipped(words.current.scrollWidth > heading.current.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(heading.current);
    return () => observer.disconnect();
  }, [shown, title]);
  const reveal = shown !== title || clipped;
  return <>
    <h1 className="nx-session-title" ref={heading} title={title} aria-label={title}>
      {reveal ? <button className="nx-session-reveal" ref={anchor} type="button" aria-label="Show full chat name"
        aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span ref={words}>{shown}</span><Icon as={ChevronDown} size={14} />
      </button> : <span ref={words}>{shown}</span>}
    </h1>
    <Popover anchor={anchor} open={open && reveal} onClose={() => setOpen(false)} placement="bottom-start" width={420} label="Chat name">
      <div className="nx-session-full-name"><span>{title}</span><Button size="sm" onClick={() => setOpen(false)}>Done</Button></div>
    </Popover>
  </>;
}

/** The name in the bar. Rename turns it into a field in the same place: Enter saves, Esc leaves it as it was. */
function ChatName({ session, editing, onDone }) {
  const title = fullChatName(session);
  const field = useRef(null);
  const [error, setError] = useState("");
  useEffect(() => { if (editing) field.current?.select(); }, [editing]);
  if (!editing) return <ChatHeading key={session.id} title={title} shown={shortTitle(session.title || title)} />;
  const save = async event => {
    event.preventDefault();
    const name = field.current.value.trim();
    if (!name || name === title) return onDone();
    try {
      const accepted = await sessionAction(session.id, "rename", { title: name }, { title: name });
      if (accepted.length) onDone(); else setError("The name was not saved. Try again.");
    } catch (failure) { setError(failure?.message || "The name was not saved. Try again."); }
  };
  return <form className="nx-session-rename" onSubmit={save}>
    <input ref={field} className="nx-input" aria-label="Chat name" defaultValue={title} aria-invalid={Boolean(error)} title={error || undefined}
      onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onDone(); } }} onBlur={event => { if (!event.currentTarget.form.contains(event.relatedTarget)) onDone(); }} />
    <Button type="submit" size="sm">Save name</Button>
    {error ? <span role="alert">{error}</span> : null}
  </form>;
}

/** One state, or none. A chat at rest can still hold questions from its story: those count as the state then. */
function HeaderState({ session }) {
  const work = useWorkStatus(session);
  const { view } = useCachedRunView(session.id);
  const waiting = ["Idle", "Done", "Stopped"].includes(work.label) ? storyWaiting(view) : 0;
  // Nothing else on the page says that this chat left the list, or how it comes back.
  if (session.archived && !work.active) return <span className="nx-session-state is-archived" role="status">Archived<button type="button" className="nx-link" title="Put this chat back in the list"
    onClick={() => void sessionAction(session.id, "archive", { archived: false }, { archived: false })}>Restore</button></span>;
  return <span className="nx-session-state" role="status">
    {waiting ? <button type="button" className="nx-work-status is-gold" title="Open the story so far" onClick={() => toggleStory(session.id, true)}>
      <i className="nx-dot" data-tone="gold" aria-hidden="true" />{waiting === 1 ? "1 thing waits on you" : `${waiting} things wait on you`}
    </button> : <WorkStatus session={session} quiet />}
  </span>;
}

export function ThreadHeader({ session, onBack, backLabel = "All chats", panelOpen, panelTab, onPanel, phone, panels, floating, docked = false, dragHandlers, onFloatOut, orchestra, compact = phone }) {
  const run = useNx(state => state.runs[session?.id]);
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [renaming, setRenaming] = useState(false);
  const active = isRunActive(run);
  const control = (label, icon, execute, hint) => ({
    label, icon, hint, disabled: Boolean(pending),
    onSelect: async () => {
      setPending(label);
      setError("");
      try { await execute(session.id); }
      catch (failure) { setError(failure?.message || `${label} did not reach the app.`); }
      finally { setPending(""); }
    },
  });
  const restart = canRestart(run) && control("Restart", RotateCw, restartRun, active ? "Stop the wait and start this turn again" : "Start the interrupted turn again");
  // A chat that stopped halfway shows its way on in the open; while it works, the same thing is in the menu.
  // A turn that failed says so in the chat, with Try again beside the reason, so it is not offered twice.
  const next = !active && run?.paused ? control("Resume", Play, resumeRun, "Go on from where the agent paused") : !active && run?.state !== "failed" && restart;
  const catchUp = () => {
    local.set(`history.catchup.${session.id}`, true);
    window.dispatchEvent(new CustomEvent("nx-catch-up", { detail: { sessionId: session.id } }));
    if (!panelOpen || panelTab !== "history") onPanel("history");
    focusWhenThere(() => document.querySelector("#nx-panel-tab-history[aria-selected=true]"));
  };
  const story = session?.id ? storyOpen(session.id) : false;
  const can = session?.capabilities || {};
  const ask = what => window.dispatchEvent(new CustomEvent("nx:chat-do", { detail: { sessionId: session.id, do: what } }));
  const menu = [
    active && run.canStop !== false && control("Pause", Pause, id => stopRun(id, { pause: true }), "The agent stops here and keeps its place"),
    active && restart,
    "-",
    { label: "Catch me up", icon: History, hint: "What happened here, step by step", onSelect: catchUp },
    { label: story ? "Hide the story so far" : "Story so far", icon: BookOpen, hint: "What you asked, what was done and what is open", onSelect: () => toggleStory(session.id) },
    { label: "Go to my previous message", icon: CornerLeftUp, onSelect: () => window.dispatchEvent(new CustomEvent("nx:find-sent", { detail: { sessionId: session.id } })) },
    "-",
    can.compact && { label: "Summarize this chat", icon: Minimize2, disabled: active, hint: active ? "Wait until this turn finishes" : "Frees room for a longer conversation", onSelect: () => ask("summarize") },
    can.fork && { label: "Continue in a new chat", icon: GitBranch, hint: "Copies this history into a new chat. This one stays as it is.", onSelect: () => ask("branch") },
    { label: "Rename", icon: Pencil, onSelect: () => setRenaming(true) },
    !phone && { label: floating ? "Bring the chat back" : "Float this chat", icon: PictureInPicture2, hint: "Keep it in a small window over your apps", onSelect: () => floating ? os.unfloat(session.id) : docked && onFloatOut ? onFloatOut(session.id) : os.float(session.id) },
    !panels && { label: "Show the side panel", icon: PanelRight, onSelect: () => onPanel(panelTab) },
    "-",
    { label: "Idea Atlas", icon: MapIcon, hint: "Ways forward for this chat, drawn out", onSelect: () => onPanel("atlas") },
    { label: "Devices and controls", icon: MonitorSmartphone, hint: "Which device has this chat, and handing it over", onSelect: () => window.dispatchEvent(new CustomEvent("nx:device-controls")) },
  ];
  const draggable = docked && dragHandlers;
  return <>
    <header className={`nx-head nx-session-bar${draggable ? " is-draggable" : ""}${compact ? " is-compact" : ""}`}
      {...(draggable || {})} title={draggable ? "Drag out of the dock to float this chat" : undefined}>
      {phone ? <IconButton icon={ChevronLeft} label={backLabel} onClick={onBack} /> : null}
      {!session?.id ? <div className="nx-head-title" role="status" aria-label="Opening the chat"><span className="nx-head-skeleton" /></div> : <>
        <div className="nx-session-identity">
          <ChatName session={session} editing={renaming} onDone={() => setRenaming(false)} />
          {renaming ? null : <HeaderState session={session} />}
        </div>
        <div className="nx-session-actions">
          {next ? <Button size="sm" icon={next.icon} title={next.hint} disabled={next.disabled} loading={pending === next.label} onClick={next.onSelect}>{next.label}</Button> : null}
          <Menu label="Chat menu" items={menu} />
          {panels ? <IconButton icon={PanelRight} label={`${panelOpen ? "Hide" : "Show"} the side panel${phone ? "" : ` (${keys("Ctrl \\")})`}`} aria-expanded={panelOpen} active={panelOpen} onClick={() => onPanel(panelTab)} /> : null}
        </div>
      </>}
    </header>
    {error && <div className="nx-session-error" role="alert"><ErrorNotice error={error} /></div>}
  </>;
}
