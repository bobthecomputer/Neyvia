import { useRef, useState } from "react";
import { MoreHorizontal, Search } from "lucide-react";

import { Button, CloseButton, Icon, IconButton, Popover, useRovingKeys } from "./nxPrimitives.jsx";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import "./nxPage.css";

// The one way a screen is put together, so every screen reads the same: the title bar (NxStage) names it, then one
// tool line, then sections of rows on a single left edge. Anything rarer than daily goes in a Menu or a Fold.

/** A screen's body. `width`: "read" for lists and text, "work" for tables and boards, "full" for a canvas. */
export function Page({ width = "read", tools = null, label, className = "", children, ...rest }) {
  return (
    <div className={`nx-page is-${width} ${className}`} aria-label={label} role={label ? "region" : undefined} {...rest}>
      {tools ? <div className="nx-page-tools">{tools}</div> : null}
      {children}
    </div>
  );
}

/** The find box of a screen: one look everywhere. Esc empties it, then belongs to the screen again. */
export function Find({ value, onChange, label, placeholder = label, inputRef, className = "", ...rest }) {
  const own = useRef(null), field = inputRef || own;
  return (
    <label className={`nx-page-find ${className}`}>
      <Icon as={Search} size={15} />
      <input ref={field} type="text" value={value} placeholder={placeholder} aria-label={label} autoComplete="off" spellCheck={false} onChange={event => onChange(event.target.value)}
        onKeyDown={event => { if (event.key === "Escape" && value) { event.stopPropagation(); onChange(""); } }} {...rest} />
      {value ? <CloseButton size="sm" label="Clear the search" onClick={() => { onChange(""); field.current?.focus(); }} /> : null}
    </label>
  );
}

/** A titled group. `count` sits beside the title, `action` (one quiet button) at the end of the line. */
export function Section({ title, count, action = null, hint = "", className = "", children, ...rest }) {
  return (
    <section className={`nx-page-section ${className}`} aria-label={title} {...rest}>
      {title ? <header><h2>{title}</h2>{count ? <span className="nx-page-count">{count}</span> : null}{action ? <div className="nx-page-section-end">{action}</div> : null}</header> : null}
      {hint ? <p className="nx-page-hint">{hint}</p> : null}
      <div className="nx-page-rows">{children}</div>
    </section>
  );
}

/**
 * One thing in a list: a mark, its name, where it belongs, one line about it, and one fact at the end.
 * The whole row opens it; `actions` (at most one button and a Menu) stay outside that click.
 */
/** One rule for every row with a menu: its dots, a right-click on it and Shift+F10 (or the menu key) open the same menu, by the row. */
export function useRowMenu() {
  const [open, setOpen] = useState(false);
  return {
    open, setOpen,
    rowProps: {
      onContextMenu: event => { if (event.target.closest("input, textarea, [contenteditable=true]")) return; event.preventDefault(); setOpen(true); },
      onKeyDown: event => { if ((event.shiftKey && event.key === "F10") || event.key === "ContextMenu") { event.preventDefault(); setOpen(true); } },
    },
  };
}

/** A list row. `menu` (items, as Menu takes them) puts the row's own menu at its end, reached by useRowMenu's three ways. */
export function Row({ mark = null, title, where = "", line = "", meta = null, tone = "", actions = null, menu = null, menuLabel = "", onOpen, current = false, className = "", children = null, ...rest }) {
  const rowMenu = useRowMenu();
  const body = (
    <>
      {mark ? <span className="nx-page-row-mark" aria-hidden="true">{mark}</span> : null}
      <span className="nx-page-row-text">
        <span className="nx-page-row-title"><strong title={typeof title === "string" ? title : undefined}>{title}</strong>{where ? <small title={where}>{where}</small> : null}</span>
        {line ? <span className="nx-page-row-line" title={typeof line === "string" ? line : undefined}>{line}</span> : null}
      </span>
      {meta ? <span className="nx-page-row-meta">{meta}</span> : null}
    </>
  );
  return (
    <div className={`nx-page-row ${className}`} data-tone={tone || undefined} {...(menu ? rowMenu.rowProps : {})} {...rest}>
      <div className="nx-page-row-head">
        {onOpen ? <button type="button" className="nx-page-row-main" aria-current={current || undefined} onClick={onOpen}>{body}</button> : <div className="nx-page-row-main">{body}</div>}
        {actions || menu ? <div className="nx-page-row-actions">{actions}{menu ? <Menu size="sm" label={menuLabel || `More for ${typeof title === "string" ? title : "this"}`} items={menu} open={rowMenu.open} onOpen={rowMenu.setOpen} /> : null}</div> : null}
      </div>
      {children}
    </div>
  );
}

/** More of the same, closed until asked for. The label says what is inside and how much of it. */
export function Fold({ label, open = false, className = "", children, ...rest }) {
  return <details className={`nx-page-fold ${className}`} open={open || undefined} {...rest}><DisclosureSummary>{label}</DisclosureSummary><div>{children}</div></details>;
}

/** Nothing here yet: what will be here, and the one thing to press. */
export function Empty({ icon, title, line = "", action = null }) {
  return <div className="nx-page-empty">{icon ? <Icon as={icon} size={22} /> : null}<strong>{title}</strong>{line ? <p>{line}</p> : null}{action}</div>;
}

/**
 * The "…" button: every action a row or screen has beyond its main one, each with its full name.
 * items: { id, label, icon?, hint?, note?, danger?, disabled?, checked?, onSelect } or "-" for a line between groups.
 */
/** A menu behind one button. `open` and `onOpen` let a row open it too (useRowMenu); without them it keeps its own state. */
export function Menu({ items, label = "More", icon = MoreHorizontal, placement = "bottom-end", size = "md", width = 248, text = "", open: asked, onOpen, ...rest }) {
  const anchor = useRef(null);
  const list = useRef(null);
  const [own, setOwn] = useState(false);
  const open = asked ?? own;
  const setOpen = value => (onOpen ? onOpen(value) : setOwn(value));
  const onKeyDown = useRovingKeys(list);
  const shown = items.filter(Boolean).filter((item, index, all) => item !== "-" || (index > 0 && index < all.length - 1 && all[index - 1] !== "-"));
  if (!shown.some(item => item !== "-")) return null;
  const trigger = { ref: anchor, "aria-haspopup": "menu", "aria-expanded": open, onClick: event => { event.stopPropagation(); setOpen(!open); }, ...rest };
  return (
    <>
      {text ? <Button size={size} icon={icon} {...trigger}>{text}</Button> : <IconButton icon={icon} label={label} size={size} active={open} {...trigger} />}
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement={placement} width={width} role={null}>
        <div role="menu" aria-label={label} ref={list} onKeyDown={onKeyDown} className="nx-menu">
          {shown.map((item, index) => item === "-" ? <div key={`line-${index}`} className="nx-menu-sep" role="separator" /> : (
            <button key={item.id || item.label} type="button" role={item.checked === undefined ? "menuitem" : "menuitemcheckbox"} aria-checked={item.checked} disabled={item.disabled} data-nx-tour={item.tour}
              className={`nx-menu-item${item.danger ? " is-danger" : ""}`} title={item.hint || undefined} onClick={() => { setOpen(false); anchor.current?.focus(); item.onSelect?.(); }}>
              {item.icon ? <Icon as={item.icon} size={15} /> : null}<span>{item.label}</span>{item.note ? <small className="nx-menu-note">{item.note}</small> : null}
            </button>
          ))}
        </div>
      </Popover>
    </>
  );
}
