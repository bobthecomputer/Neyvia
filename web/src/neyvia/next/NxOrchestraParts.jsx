import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Bot, Copy, Gauge, GripVertical, ListChecks, MessageSquare, Plus, StickyNote, Target, Trash2, Workflow } from "lucide-react";

import { Icon, Popover, StatusDot, useRovingKeys } from "./nxPrimitives.jsx";
import { runtimeMatrix } from "./nxAgentsApi.js";
import { matchBlockTypes } from "./nxOrchestraModel.js";

// Pieces of the orchestration document (NxOrchestra): the growing text field
// every block writes in, the "/" menu, the block gutter (drag, menu, insert)
// and the task status chip.

export const BLOCK_ICONS = { goal: Target, agent: Bot, task: Workflow, budget: Gauge, checks: ListChecks, note: StickyNote };

/**
 * A borderless text field that grows with its text, like a line on a page.
 * "/" in an empty field asks for a new block; Enter can be claimed by the block.
 */
export const AutoText = forwardRef(function AutoText({ value, onChange, onSlash, onEnter, onEmptyBackspace, className = "", single = false, first = false, ...rest }, ref) {
  const input = useRef(null);
  useImperativeHandle(ref, () => input.current);
  useLayoutEffect(() => {
    const element = input.current;
    if (!element) return;
    element.style.height = "0px";
    element.style.height = `${element.scrollHeight}px`;
  }, [value]);
  const onKeyDown = event => {
    if (event.key === "/" && !value && onSlash) { event.preventDefault(); onSlash(input.current); return; }
    if (event.key === "Enter" && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && (single || onEnter)) {
      event.preventDefault();
      onEnter?.(event);
      return;
    }
    if (event.key === "Backspace" && !value && onEmptyBackspace) { event.preventDefault(); onEmptyBackspace(); }
  };
  return (
    <textarea ref={input} rows={1} spellCheck={!single} value={value} className={`nx-or-text ${className}`}
      data-orch-first={first || undefined} onKeyDown={onKeyDown} onChange={event => onChange(single ? event.target.value.replace(/\n/g, " ") : event.target.value)} {...rest} />
  );
});

/** The "/" menu: block types filtered as you type, arrows and Enter to pick. */
export function SlashMenu({ anchor, open, onClose, onPick }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const anchorRef = useRef(null);
  anchorRef.current = anchor;
  useEffect(() => { if (open) { setQuery(""); setIndex(0); } }, [open]);
  const options = matchBlockTypes(query);
  const pick = entry => { if (entry) { onPick(entry.type); onClose(); } };
  const onKeyDown = event => {
    if (event.key === "ArrowDown") { event.preventDefault(); setIndex(current => (current + 1) % Math.max(1, options.length)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setIndex(current => (current - 1 + options.length) % Math.max(1, options.length)); }
    else if (event.key === "Enter") { event.preventDefault(); pick(options[Math.min(index, options.length - 1)]); }
    else if (event.key === "Backspace" && !query) { event.preventDefault(); onClose(); anchor?.focus(); }
  };
  return (
    <Popover anchor={anchorRef} open={open} onClose={onClose} placement="bottom-start" width={300} label="Add a block" className="nx-or-slash">
      <div className="nx-or-slash-search">
        <span aria-hidden="true">/</span>
        <input data-autofocus value={query} onChange={event => { setQuery(event.target.value); setIndex(0); }} onKeyDown={onKeyDown}
          placeholder="Goal, agent, task, budget, checks, note" aria-label="Block type" role="combobox" aria-expanded="true" aria-controls="nx-or-slash-list" />
      </div>
      <div id="nx-or-slash-list" role="listbox" aria-label="Block types" className="nx-or-slash-list">
        {options.map((entry, position) => (
          <button key={entry.type} type="button" role="option" aria-selected={position === index} className={`nx-or-slash-item${position === index ? " is-on" : ""}`}
            onMouseEnter={() => setIndex(position)} onClick={() => pick(entry)}>
            <Icon as={BLOCK_ICONS[entry.type]} size={15} />
            <span><strong>{entry.label}</strong><small>{entry.hint}</small></span>
          </button>
        ))}
        {!options.length ? <p className="nx-or-slash-none">No block called “{query}”.</p> : null}
      </div>
    </Popover>
  );
}

/** One block on the page: the gutter (drag to move, click for its menu, + to insert below) and the drop line. */
export function BlockShell({ block, index, count, label, drop, onDragStart, onDragOver, onDrop, onDragEnd, onMove, onDuplicate, onRemove, onInsert, children, tone = "" }) {
  const handle = useRef(null);
  const menuList = useRef(null);
  const [menu, setMenu] = useState(false);
  const [slash, setSlash] = useState(false);
  const onKeyDown = useRovingKeys(menuList);
  const onBlockKeys = event => {
    if (event.altKey && !event.shiftKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
      event.preventDefault();
      onMove(event.key === "ArrowUp" ? index - 1 : index + 1);
    } else if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      onInsert(block.type === "goal" ? "task" : block.type);
    } else if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key === "Backspace") {
      event.preventDefault();
      onRemove();
    }
  };
  const item = (text, glyph, run, { keys = "", disabled = false } = {}) => (
    <button type="button" role="menuitem" className="nx-menu-item" disabled={disabled} onClick={() => { setMenu(false); run(); }}><Icon as={glyph} size={14} />{text}{keys ? <span className="nx-menu-note">{keys}</span> : null}</button>
  );
  return (
    <section className={`nx-or-block is-${block.type}${tone ? ` is-${tone}` : ""}${drop === "before" ? " is-drop-before" : drop === "after" ? " is-drop-after" : ""}`}
      data-block={block.id} aria-label={label} onKeyDown={onBlockKeys}
      onDragOver={event => onDragOver(event, block.id)} onDrop={event => onDrop(event, block.id)}>
      <div className="nx-or-gutter">
        <button ref={handle} type="button" className="nx-or-gutter-btn is-handle" draggable aria-label={`${label}: move, add below or delete`} aria-haspopup="menu" aria-expanded={menu}
          title="Drag to move it, press for more" onClick={() => setMenu(open => !open)}
          onDragStart={event => onDragStart(event, block.id)} onDragEnd={onDragEnd}><Icon as={GripVertical} size={14} /></button>
      </div>
      <div className="nx-or-block-body">{children}</div>
      <Popover anchor={handle} open={menu} onClose={() => setMenu(false)} placement="bottom-start" width={248} role={null}>
        <div role="menu" aria-label={`${label} options`} ref={menuList} onKeyDown={onKeyDown} className="nx-menu">
          {item("Add something below", Plus, () => setSlash(true), { keys: "/" })}
          {item("Duplicate", Copy, onDuplicate)}
          {item("Move up", ArrowUp, () => onMove(index - 1), { keys: "Alt ↑", disabled: index === 0 })}
          {item("Move down", ArrowDown, () => onMove(index + 1), { keys: "Alt ↓", disabled: index >= count - 1 })}
          <div className="nx-menu-sep" />
          {item("Delete", Trash2, onRemove)}
        </div>
      </Popover>
      <SlashMenu anchor={handle.current} open={slash} onClose={() => setSlash(false)} onPick={type => onInsert(type)} />
    </section>
  );
}

/** A task's state as the backend reports it, with its reason. */
export function StatusChip({ status }) {
  if (!status) return null;
  return (
    <span className={`nx-or-chip is-${status.status}`} title={status.reason || status.label}>
      <StatusDot tone={status.tone} pulse={status.status === "running"} />{status.label}
    </span>
  );
}

export function LiveLink({ sessionId, onOpenChat, label = "Open live activity" }) {
  if (!sessionId || !onOpenChat) return null;
  return <button type="button" className="nx-or-live" onClick={() => onOpenChat(sessionId)}><Icon as={MessageSquare} size={12} />{label}</button>;
}

let hints = null;
/** Model ids each harness offers on this PC (the runtime matrix), for the model field's suggestions. */
export function useModelHints() {
  const [value, setValue] = useState(hints || {});
  useEffect(() => {
    if (hints) return undefined;
    let alive = true;
    runtimeMatrix().then(result => {
      const next = {};
      for (const row of result?.runtimes || []) {
        const id = row.id === "claude" ? "claude-code" : row.id;
        const models = (row.options?.models || []).map(model => model.id || model.value).filter(Boolean);
        next[id] = models.length ? models : row.defaultModels || [];
      }
      hints = next;
      if (alive) setValue(next);
    }).catch(() => {});
    return () => { alive = false; };
  }, []);
  return value;
}
