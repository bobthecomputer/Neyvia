import { DisclosureSummary } from "./NxDisclosure.jsx";
import { PersistentClock, PersistentResult } from "./NxPersistentLimit.jsx";
import { useEffect, useRef, useState } from "react";

import { CloseButton, visibleArea, watchVisibleArea } from "./nxPrimitives.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { useDangerMode } from "./NxDangerMode.jsx";
import { accessWord, activeRunSummary, agentName, whoAnswers } from "./nxRunChipModel.js";
import "./nxRunChip.css";
import { useWorkStatus } from "./NxWorkStatus.jsx";
import { MODEL_UNKNOWN } from "./nxLiveWorkModel.js";

// A fixed menu is placed against the window, unless an ancestor makes itself the containing block (glass
// backdrop-filter on the message box when a background picture is set, a transform, containment). Then its
// left/top count from that ancestor's padding box, so the menu landed far off screen; this is the offset to take off.
export function fixedOrigin(element) {
  for (let node = element?.parentElement; node && node !== document.documentElement; node = node.parentElement) {
    const style = getComputedStyle(node);
    const contains = style.transform !== "none" || style.filter !== "none" || (style.backdropFilter && style.backdropFilter !== "none")
      || (style.webkitBackdropFilter && style.webkitBackdropFilter !== "none") || (style.perspective && style.perspective !== "none")
      || /paint|layout|strict|content/.test(style.contain || "")
      || /transform|filter|perspective/.test(style.willChange || "");
    if (contains) { const r = node.getBoundingClientRect(); return { x: r.left + node.clientLeft, y: r.top + node.clientTop }; }
  }
  return { x: 0, y: 0 };
}

// The existing model, prompt, permissions and folder controls keep their own actions.
// This is their shared door, in both the first-message box and an existing chat.
export function NxRunChip({ app, models = [], model, effort, persistentMinutes, modes = [], permission, folder, session = {}, run = null, children }) {
  const details = useRef(null), anchor = useRef(null);
  const [position, setPosition] = useState({});
  const danger = useDangerMode() && !session.pc && !session.id?.startsWith("pc:");
  const summary = activeRunSummary({ app, models, model, effort, modes, permission, folder, danger }, run);
  const work = useWorkStatus(session, { model, effort });
  const known = session.id && work.active && work.current !== MODEL_UNKNOWN;
  const who = whoAnswers(session.id ? known ? work.current : work.next : summary.label, app);
  const waits = known && work.next !== MODEL_UNKNOWN && whoAnswers(work.next, app) !== who;
  const access = summary.active && !run?.permissionMode ? "" : accessWord(summary.active ? run.permissionMode : permission, summary.wide, modes);
  const place = () => {
    const r = anchor.current?.getBoundingClientRect(); if (!r) return;
    const area = visibleArea(); // what a phone's keyboard leaves
    const width = Math.min(340, innerWidth - 24), above = r.top - area.top - 20, below = area.top + area.height - r.bottom - 20;
    const up = above >= 420 || above >= below; // it hangs from the button, so opening a part of it grows away from the box
    const left = Math.max(12, Math.min(r.right - width, innerWidth - width - 12));
    const origin = fixedOrigin(anchor.current);
    setPosition({ width, maxHeight: Math.min(640, up ? above : below), left: Math.round(left - origin.x), top: Math.round((up ? r.top - 8 : r.bottom + 8) - origin.y), translate: up ? "0 -100%" : "none" });
  };
  useEffect(() => {
    const close = event => {
      if (!details.current?.open || details.current.contains(event.target) || event.target.closest?.(".nx-pop, .nx-portal-host, [role=dialog]")) return;
      details.current.open = false;
    };
    const key = event => { if (event.key === "Escape" && !document.querySelector(".nx-pop")) { const panel = details.current; if (panel?.open) { const inside = panel.contains(document.activeElement); panel.open = false; if (inside) anchor.current?.focus(); } } };
    const unwatch = watchVisibleArea(() => { if (details.current?.open) place(); });
    document.addEventListener("pointerdown", close); document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", key); unwatch(); };
  }, []);
  // Tab past its last control closes it, so it does not stay open over the page. A menu opened from inside it is still part of it.
  const leave = event => {
    if (event.key === "Tab") setTimeout(() => {
      const now = document.activeElement;
      if (details.current?.open && !details.current.contains(now) && !now?.closest(".nx-pop, .nx-portal-host, [role=dialog]")) details.current.open = false;
    });
  };
  return <details ref={details} className="nx-run-chip" onToggle={place} onKeyDown={leave}>
    <DisclosureSummary ref={anchor} data-nx-tour="chat-settings" title={session.id ? work.detail : summary.detail}>
      <ProviderMark id={app === "claude-code" ? "claude" : app || "neyvia"} size={16} />
      <span className="nx-run-words"><span className="nx-run-name">{who}{/* A new choice waits for the next turn: say both while they differ. */}
        {waits ? <span className="nx-run-next"> then {whoAnswers(work.next, app)}</span> : null}</span>
        {access ? <span className="nx-run-access-word" title={access === "Full access" ? "It may read, change and run anything on this PC" : "It may read, and change nothing"}>{access}</span> : null}</span>
      <span className="nx-visually-hidden">, chat settings</span>
      {["codex", "neyvia"].includes(app) ? <PersistentClock active={summary.active} run={run}
        minutes={effort === "persistent" ? persistentMinutes : null} /> : null}
    </DisclosureSummary>
    <div className="nx-run-menu nx-scroll" style={position} role="group" aria-label="Chat settings">
      <header><strong>{agentName(app)}</strong><CloseButton size="md" label="Close chat settings" onClick={() => { details.current.open = false; anchor.current.focus(); }} /></header>
      {work.active ? <p className="nx-run-access-next">{waits ? `This turn runs on ${who}. ` : ""}A change here starts with the next turn.</p> : null}
      <PersistentResult run={run} />
      {children}
    </div>
  </details>;
}
/** One yes or no in the chat's settings: what it does, and a switch. */
export function RunSwitch({ label, hint, on, onChange }) {
  return <button type="button" role="switch" aria-checked={on} className="nx-picker-row nx-run-switch" title={hint} onClick={() => onChange(!on)}>
    <span className="nx-picker-main"><strong>{label}</strong></span><span className={`nx-picker-switch${on ? " is-on" : ""}`} aria-hidden="true" /></button>;
}
export function RunSetting({ name, children }) { return <section className="nx-run-setting"><h3>{name}</h3><div>{children}</div></section>; }
