// The list that opens above the composer when a message starts with "/". Keyboard: Up/Down choose, Enter or Tab
// runs, Esc closes and leaves the text as typed (it then goes to the agent like any message). Click runs too.
import { useEffect, useRef, useState } from "react";
import { Icon } from "./nxPrimitives.jsx";
import { orderCommands, readUsage, recordUse, slashQuery, typedCommand } from "./nxSlashModel.js";
import "./nxSlashMenu.css";

export function NxSlashMenu({ commands, active, onPick, onHover, used }) {
  const list = useRef(null);
  useEffect(() => {
    list.current?.querySelector(".is-active")?.scrollIntoView({ block: "nearest" });
  }, [active]);
  return (
    <div className="nx-slash" role="listbox" id="nx-slash-list" aria-label="Commands" ref={list}>
      <div className="nx-slash-head">
        <span>{used ? "Commands, most used first" : "Commands"}</span>
        <span className="nx-slash-keys">↑↓ choose · Enter run · Esc close</span>
      </div>
      {commands.length ? commands.map((command, index) => (
        <button key={command.id} id={`nx-slash-${command.id}`} type="button" role="option" aria-selected={index === active}
          aria-disabled={command.disabled || undefined} tabIndex={-1}
          className={`nx-slash-row${index === active ? " is-active" : ""}${command.disabled ? " is-off" : ""}`}
          onMouseDown={event => event.preventDefault()} onMouseEnter={() => onHover(index)}
          onClick={() => onPick(command)}>
          <Icon as={command.icon} size={15} />
          <span className="nx-slash-name">/{command.name}</span>
          <span className="nx-slash-main"><strong>{command.label}</strong><span>{command.disabled ? command.reason || command.description : command.description}</span></span>
        </button>
      )) : <p className="nx-slash-empty">No Neyvia command starts like this. Press Enter to send it to the agent as written.</p>}
    </div>
  );
}

/**
 * The "/" menu's state for a chat box that has no menu logic of its own (the new-chat box). Returns the menu to draw,
 * a key handler to call first in onKeyDown (true = it used the key) and the active row's id for aria-activedescendant.
 */
export function useSlashMenu({ draft, commands, onClear, blocked = false, touch = false, afterPick = null }) {
  const [active, setActive] = useState(0);
  const [closed, setClosed] = useState(null);
  const text = slashQuery(draft);
  const open = !blocked && text !== null && closed !== draft;
  const usage = open ? readUsage() : null;
  const list = open ? orderCommands(commands, text, usage) : [];
  const index = Math.min(active, Math.max(0, list.length - 1));
  const pick = command => {
    if (!command || command.disabled) return;
    recordUse(command.id);
    onClear();
    setActive(0);
    command.run();
    afterPick?.();
  };
  const onKeyDown = event => {
    if (!open || event.isComposing) return false;
    if (list.length && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      setActive((index + (event.key === "ArrowDown" ? 1 : -1) + list.length) % list.length);
      return true;
    }
    if (list.length && (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey && !touch))) { event.preventDefault(); pick(list[index]); return true; }
    if (event.key === "Escape") { event.preventDefault(); setClosed(draft); return true; }
    return false;
  };
  const typed = open ? typedCommand(list, index, text) : null;
  const menu = open ? <NxSlashMenu commands={list} active={index} used={Boolean(usage && Object.keys(usage).length)} onHover={setActive} onPick={pick} /> : null;
  return { open, menu, onKeyDown, typed, runTyped: () => { if (typed) pick(typed); return Boolean(typed); }, activeId: open && list.length ? `nx-slash-${list[index].id}` : undefined };
}