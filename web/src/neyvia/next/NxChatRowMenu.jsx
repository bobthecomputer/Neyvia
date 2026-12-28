import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useRef, useState } from "react";
import { Archive, AppWindow, GitBranch, Image, MessageCircleQuestion, MoreHorizontal, MonitorPlay, Pencil, Pin, PinOff } from "lucide-react";
import { archiveSessions, sessionAction } from "./nxBus.js";
import { applyUiAction, os } from "./nxOsStore.js";
import { Button, Icon, Popover, local, useRovingKeys } from "./nxPrimitives.jsx";
import { LatestFrame } from "./NxChatOutputs.jsx";
import { newCopyPreset } from "./nxNewChatFolders.js";
import { chatAsks } from "./nxOverviewPresentation.js";
import { keepPlace } from "./nxRowPlace.js";

/** Everything a chat's row can do besides opening it. The row's own right click opens it too (`open`, `onOpen`). */
export function NxChatRowMenu({ session, open = false, onOpen, onAnswer = null }) {
  const anchor = useRef(null), list = useRef(null);
  const [renaming, setRenaming] = useState(false), [title, setTitle] = useState(session.title || ""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [picture, setPicture] = useState(false);
  const onKeyDown = useRovingKeys(list);
  const show = value => { if (value) { setRenaming(false); setError(""); setTitle(session.title || ""); } onOpen(value); };
  const rename = async event => {
    event.preventDefault(); if (!title.trim()) return; setBusy(true); setError("");
    try { const accepted = await sessionAction(session.id, "rename", { title: title.trim() }, { title: title.trim() }); if (accepted.length) onOpen(false); else setError("The name was not saved. Try again."); }
    catch (failure) { setError(failure.message); } finally { setBusy(false); }
  };
  const item = (label, icon, run) => <button type="button" role="menuitem" className="nx-menu-item" onClick={() => { onOpen(false); run(); }}><Icon as={icon} size={15} /><span>{label}</span></button>;
  return <><button ref={anchor} type="button" className="nx-leaf-act" aria-label={`More for ${session.title || "this chat"}`} aria-haspopup="menu" aria-expanded={open} onClick={() => show(!open)}><Icon as={MoreHorizontal} size={15} /></button>
    <Popover anchor={anchor} open={open} onClose={() => onOpen(false)} placement="bottom-end" width={260} label="Chat name" role={renaming ? "dialog" : null}>
      {renaming ? <form className="nx-row-rename" onSubmit={rename}><label>Chat name<input autoFocus className="nx-input" value={title} onFocus={event => event.target.select()} onChange={event => setTitle(event.target.value)} /></label>{error ? <p role="alert">{(<ErrorNotice error={error} />)}</p> : null}<footer><Button type="submit" size="sm" variant="outline" loading={busy} disabled={!title.trim()}>Save name</Button><Button size="sm" onClick={() => setRenaming(false)}>Back</Button></footer></form> : <div className="nx-menu" role="menu" aria-label="Chat actions" ref={list} onKeyDown={onKeyDown}>
        {onAnswer ? <>
          {item("Answer here", MessageCircleQuestion, onAnswer)}
          {item("Keep its question in a window", AppWindow, () => os.detachQuestion(session.id, session.attention.requestId))}
          <div className="nx-menu-sep" role="separator" />
        </> : null}
        {item(session.pinned ? "Unpin" : "Pin", session.pinned ? PinOff : Pin, () => { keepPlace(anchor.current, session.id); void sessionAction(session.id, "pin", { pinned: !session.pinned }, { pinned: !session.pinned }); })}
        <button type="button" role="menuitem" className="nx-menu-item" onClick={() => setRenaming(true)}><Icon as={Pencil} size={15} /><span>Rename</span></button>
        {session.sidebar?.kind === "images" ? item("Latest picture", Image, () => setPicture(true)) : null}
        {/* That page holds only the chats at work or waiting for you. */}
        {["working", "waiting", "blocked"].includes(session.status) || chatAsks(session) === "now" ? item("Watch with others", MonitorPlay, () => os.showPane("sessions", session.id)) : null}
        {session.cwd && (session.git_branch || session.project_root) ? item("New chat on a copy of this project", GitBranch,
          () => applyUiAction("newchat.open", newCopyPreset(session, local))) : null}
        {item("Archive", Archive, () => { keepPlace(anchor.current); void archiveSessions([session.id], `Archived “${session.title || "chat"}”`); })}
      </div>}
    </Popover>
    {picture ? <LatestFrame sessionId={session.id} title={session.title || "this chat"} compact shown onDone={() => setPicture(false)} /> : null}</>;
}
