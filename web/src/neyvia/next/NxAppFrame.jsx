import { useRef } from "react";
import { ArrowLeft } from "lucide-react";

import { IconButton, withModifier } from "./nxPrimitives.jsx";
import { Menu } from "./NxPage.jsx";
import { useOfferMenu } from "./nxStageMenuSlot.js";
import "./nxPage.css";
import "./nxAppFrame.css";

// The inside of every app, the same way around: what you can open on the left, the thing itself beside it, and one line
// above both. The line starts with the find box, names what is open, and ends with the daily tools and the one main action.
// The app's Menu items join the title bar's one Menu (nxStageMenuSlot.js); only outside a window does the line draw them. Beside a chat there is room for one at a time: the list, or the thing with a way back (Esc too).
// Keys: down from the find box into the list, up and down through it, right into the open thing, Esc back to the list.
// The frame wears the theme. Content that has a look of its own (note paper, code, a PDF desk, a photo, a phone) lies on
// it as a plate: give that element the class nx-app-plate and it draws with the app's own colours (nxAppSkinModel.js).

/** Narrower than this, the list and the work take turns. The same number is in nxAppFrame.css. */
export const APP_SPLIT_PX = 720;
const OPENABLE = ".nx-page-row-main, [role=option], [role=treeitem], [data-openable]";

/** The place in the open thing where keys are useful: its writing box, else what scrolls, else its first control. */
function workTarget(work) {
  const scrolls = [work, ...work.querySelectorAll("*")].find(element => element.scrollHeight > element.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(element).overflowY));
  const target = work.querySelector("[contenteditable=true], textarea") || scrolls || work.querySelector("button, a[href], input, select") || work;
  if (!target.matches("button, a[href], input, select, textarea, [contenteditable=true], [tabindex]")) { target.setAttribute("tabindex", "-1"); target.dataset.keys = ""; }
  return target;
}

/**
 * `list`: what can be opened. `showing`: "list" or "work", which one a narrow window shows. `title` and `status` name the
 * open thing; leave `title` out when the thing names itself on its first line. `tools` act on it, `action` is the app's
 * one main button, `menu` the rest. `actionOn`: which of the two a narrow window keeps the main button with; on "both" it
 * is an icon beside the open thing.
 */
export function AppFrame({ label, find = null, list = null, listLabel = "What you can open", title = "", titleHint = "", status = null, tools = null, action = null, menu = null, showing = "work", actionOn = "list", onBack = null, backLabel = "Back to the list", className = "", children, ...rest }) {
  const grid = useRef(null);
  // Its Menu's items go to the title bar's Menu: one Menu per screen. Anything else given as `menu` stays where it is.
  const inBar = useOfferMenu(menu?.type === Menu ? menu.props.items : []) && menu?.type === Menu;
  const toList = () => {
    onBack?.();
    requestAnimationFrame(() => (grid.current?.querySelector(".nx-app-side [aria-current]") || grid.current?.querySelector(`.nx-app-side :is(${OPENABLE})`))?.focus());
  };
  const onKeyDown = event => {
    if (event.defaultPrevented || withModifier(event) || !list) return;
    const side = event.target.closest?.(".nx-app-side");
    if (event.key === "Escape" && !side && event.target.closest?.(".nx-app-work") && !event.target.matches("input:not([type=checkbox], [type=range])")) { event.preventDefault(); event.stopPropagation(); toList(); return; }
    if (event.key === "ArrowRight" && side && event.target.matches(OPENABLE)) { event.preventDefault(); workTarget(grid.current.querySelector(".nx-app-work")).focus(); return; }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const fromFind = event.key === "ArrowDown" && event.target.closest?.(".nx-page-find");
    if (!fromFind && (!side || !event.target.matches(OPENABLE))) return;
    const rows = [...grid.current.querySelectorAll(`.nx-app-side :is(${OPENABLE})`)].filter(row => row.offsetParent);
    const at = rows.indexOf(event.target);
    const next = fromFind || event.key === "Home" ? 0 : event.key === "End" ? rows.length - 1 : Math.min(rows.length - 1, Math.max(0, at + (event.key === "ArrowDown" ? 1 : -1)));
    if (rows[next]) { event.preventDefault(); rows[next].focus(); }
  };
  return (
    <div className={`nx-app ${className}`} data-showing={list ? showing : "work"} data-action={actionOn} data-list={list ? "" : undefined} data-find={find ? "" : undefined} {...rest}>
      <div className="nx-app-grid" ref={grid} onKeyDown={onKeyDown}>
        <div className="nx-app-line" role="group" aria-label={`${label} tools`}>
          {find ? <div className="nx-app-findslot">{find}</div> : null}
          {list ? <IconButton className="nx-app-back" icon={ArrowLeft} label={backLabel} onClick={toList} /> : null}
          <div className="nx-app-title">{title ? <strong title={titleHint || (typeof title === "string" ? title : undefined)}>{title}</strong> : null}{status ? <span role="status" className="nx-app-status">{status}</span> : null}</div>
          {tools ? <div className="nx-app-tools">{tools}</div> : null}
          {action ? <div className="nx-app-action">{action}</div> : null}
          {inBar ? null : menu}
        </div>
        {list ? <aside className="nx-app-side nx-scroll" aria-label={listLabel}>{list}</aside> : null}
        <section className="nx-app-work" aria-label={typeof title === "string" && title ? title : label}>{children}</section>
      </div>
    </div>
  );
}
