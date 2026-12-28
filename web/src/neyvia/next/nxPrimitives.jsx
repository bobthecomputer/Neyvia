import { forwardRef, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { m } from "motion/react";
import { X } from "lucide-react";

import { appleKeyboard } from "./nxMachine.js";
import { SPRING } from "./nxSpring.js";
import { drafts, draftStorage, isDraftKey } from "./nxWindowDrafts.js";

// Portals render outside the shell, so they copy its theme and look attributes.
export function portalTheme() {
  return document.querySelector(".nx-root")?.getAttribute("data-nx-theme") || "dark";
}
export function portalLook() {
  const root = document.querySelector(".nx-root");
  return { "data-nx-font": root?.getAttribute("data-nx-font") || undefined, "data-nx-text": root?.getAttribute("data-nx-text") || undefined,
    "data-nx-motion": root?.getAttribute("data-nx-motion") || undefined };
}

/** A touch screen types on a soft keyboard: its return key makes a new line, and only the Send button sends. */
export function touchTyping() {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(pointer: coarse)").matches || window.matchMedia("(hover: none)").matches;
}
/** The part of the page a person can see. A phone's keyboard covers the rest, and the window does not get smaller for it. */
export function visibleArea() {
  const seen = window.visualViewport, width = window.innerWidth;
  if (!seen) return { width, top: 0, height: window.innerHeight };
  return { width, top: seen.scale > 1.01 ? 0 : Math.max(0, seen.offsetTop), height: Math.min(window.innerHeight, seen.height * (seen.scale || 1)) }; // pinch zoom is not a keyboard
}
/** Calls `place` when that part changes, and once more when a phone's keyboard has finished sliding: Safari's last event can come too early. */
export function watchVisibleArea(place) {
  const seen = window.visualViewport;
  let settled = 0;
  const follow = () => { place(); clearTimeout(settled); settled = setTimeout(place, 400); };
  window.addEventListener("resize", place);
  seen?.addEventListener("resize", follow); seen?.addEventListener("scroll", follow);
  return () => { clearTimeout(settled); window.removeEventListener("resize", place); seen?.removeEventListener("resize", follow); seen?.removeEventListener("scroll", follow); };
}

const TABBABLE = ":is(a[href], button:not([disabled]), input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea:not([disabled]), summary, [contenteditable=true], [tabindex]):not([tabindex='-1'])";
const shown = element => (element.checkVisibility ? element.checkVisibility() && element.getClientRects().length > 0 : element.offsetParent !== null);

const WRITING = "textarea, [contenteditable]:not([contenteditable=false]), input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=button]):not([type=submit]):not([type=file]):not([type=color])";
/** The field being written in, or null: the caret keys are its own. */
export const writingIn = target => target?.closest?.(WRITING) || null;
/** The same, only while it holds words: an empty field has nothing for the caret to do. */
export const wordsIn = target => { const field = writingIn(target); return field && String(field.value ?? field.textContent ?? "").trim() ? field : null; };
/** Option with an arrow moves the caret by word or by paragraph on an Apple keyboard, so there it belongs to the words, not to the window. */
export const caretKey = event => event.altKey && event.key.startsWith("Arrow") && appleKeyboard() && Boolean(wordsIn(event.target));

/**
 * Keep Tab inside a modal while it is open, and give focus back to what had it when it closes.
 * `ref` is the dialog element. Focus that starts outside (a click on the scrim) is pulled back in.
 */
export function useFocusTrap(ref, open) {
  useEffect(() => {
    if (!open) return undefined;
    const previous = document.activeElement;
    const onKey = event => {
      const box = ref.current;
      if (event.key !== "Tab" || !box) return;
      const items = [...box.querySelectorAll(TABBABLE)].filter(element => element.offsetParent !== null || element === document.activeElement);
      if (!items.length) { event.preventDefault(); box.focus?.(); return; }
      const first = items[0];
      const last = items[items.length - 1];
      const inside = box.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || !inside)) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (previous && typeof previous.focus === "function" && document.contains(previous)) previous.focus();
    };
  }, [ref, open]);
}

// One icon family (lucide) at one weight everywhere in the new shell.
export function Icon({ as: Glyph, size = 16, className = "", ...rest }) {
  return <Glyph aria-hidden="true" className={`nx-icon ${className}`} size={size} strokeWidth={1.75} {...rest} />;
}

export const Button = forwardRef(function Button({ variant = "ghost", size = "md", icon, children, busy = false, loading = busy, disabled = false, className = "", ...rest }, ref) { // busy: the tool screens' word for loading
  return (
    <button ref={ref} type="button" className={`nx-btn nx-btn-${variant} nx-btn-${size} ${className}`} {...rest} disabled={disabled || loading} aria-busy={loading || rest["aria-busy"]}>
      {loading ? <Spinner size={size === "sm" ? 12 : 14} /> : icon ? <Icon as={icon} size={size === "sm" ? 14 : 16} /> : null}
      {children != null ? <span className="nx-btn-label">{children}</span> : null}
    </button>
  );
});

export const IconButton = forwardRef(function IconButton({ icon, label, size = "md", active = false, loading = false, disabled = false, className = "", children, ...rest }, ref) {
  return (
    // A button that opens something says so with aria-expanded; "pressed" beside it would be a second, different state.
    <button ref={ref} type="button" aria-label={label} title={label} aria-pressed={rest["aria-expanded"] === undefined && active || undefined}
      className={`nx-iconbtn nx-iconbtn-${size}${active ? " is-active" : ""} ${className}`} {...rest} disabled={disabled || loading} aria-busy={loading || rest["aria-busy"]}>
      {loading ? <Spinner size={size === "sm" ? 12 : 14} /> : icon ? <Icon as={icon} size={size === "sm" ? 14 : 16} /> : null}
      {children}
    </button>
  );
});

// Close, dismiss and remove buttons share one shape: an even glyph in an even square, so the X sits on whole
// pixels in the exact middle; the same hover, press and focus ring everywhere. chip is for the x inside a chip.
const CLOSE_GLYPH = { chip: 10, xs: 12, sm: 14, md: 16, lg: 20 };
export const CloseButton = forwardRef(function CloseButton({ label = "Close", size = "md", loading = false, disabled = false, className = "", title, ...rest }, ref) {
  const glyph = CLOSE_GLYPH[size] || 16;
  return (
    <button ref={ref} type="button" aria-label={label} title={title === undefined ? label : title || undefined}
      className={`nx-close nx-close-${size} ${className}`} {...rest} disabled={disabled || loading} aria-busy={loading || rest["aria-busy"]}>
      {loading ? <Spinner size={Math.max(10, glyph - 2)} /> : <Icon as={X} size={glyph} />}
    </button>
  );
});

export function Spinner({ size = 12, className = "" }) {
  return <span aria-hidden="true" className={`nx-spinner ${className}`} style={{ width: size, height: size }} />;
}

export function StatusDot({ tone = "idle", pulse = false }) {
  return <span aria-hidden="true" className={`nx-dot nx-dot-${tone}${pulse ? " is-pulse" : ""}`} />;
}

export function Kbd({ children }) {
  return <kbd className="nx-kbd">{children}</kbd>;
}

/** Alt, Ctrl or Cmd with an arrow belongs to the window (back, next chat), never to the list that has the focus. */
export const withModifier = event => event.altKey || event.ctrlKey || event.metaKey;

/** Radio groups have one Tab stop; arrows select and focus the next enabled choice. */
export function radioGroupKeys(event) {
  if (withModifier(event) || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
  const items = [...event.currentTarget.querySelectorAll("[role=radio]:not([disabled]):not([aria-disabled=true])")];
  const index = items.indexOf(event.target);
  if (index < 0 || !items.length) return;
  event.preventDefault();
  const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
    : (index + (["ArrowRight", "ArrowDown"].includes(event.key) ? 1 : -1) + items.length) % items.length;
  items[next].focus();
  items[next].click();
}

export function Segmented({ value, options, onChange, label, size = "md", disabled = false }) {
  const enabled = options.filter(option => !option.disabled);
  const tabValue = enabled.some(option => option.value === value) ? value : enabled[0]?.value;
  const group = useId();
  return (
    <div role="radiogroup" aria-label={label} className={`nx-seg nx-seg-${size}`} onKeyDown={radioGroupKeys}>
      {options.map(option => (
        <button key={option.value} type="button" role="radio" aria-checked={value === option.value} disabled={disabled || option.disabled} tabIndex={!disabled && tabValue === option.value ? 0 : -1}
          className={value === option.value ? "is-on" : ""} onClick={() => onChange(option.value)} title={option.title || undefined}>
          {/* The selection slides to the new choice on a spring (none with reduced motion). */}
          {value === option.value ? <m.span layoutId={`nx-seg-${group}`} className="nx-seg-pill" transition={SPRING.snappy} aria-hidden="true" /> : null}
          <span className="nx-seg-label">{option.label}</span>{option.count ? <span className="nx-seg-count">{option.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

// Open popovers, oldest first, each with the button it hangs from. A menu inside a panel belongs to that panel: pressing
// it leaves the panel open, and Esc closes only the newest.
const openPops = [];
const belongsTo = (panel, target) => {
  for (let pop = target.closest?.(".nx-pop"); pop; pop = openPops.find(row => row.panel === pop)?.anchor?.closest?.(".nx-pop")) if (pop === panel) return true;
  return false;
};

/**
 * Anchored popover: a press outside, Escape or Tab past its end closes it, and the keyboard goes back to its button.
 * `role={null}` when it holds a menu, which has a role and a name of its own.
 */
export function Popover({ anchor, open, onClose, placement = "top-start", width, className = "", children, label, role = "dialog" }) {
  const panel = useRef(null);
  const focused = useRef(false);
  const close = useRef(onClose);
  close.current = onClose;
  const [position, setPosition] = useState(null);

  useLayoutEffect(() => {
    if (!open) { focused.current = false; return; }
    // A hidden panel cannot receive focus. Wait for its measured placement.
    if (!position || focused.current) return;
    // Content that is still loading has nothing to focus yet: the panel itself takes the keyboard, so it is announced and Tab goes on inside.
    (panel.current?.querySelector(":is([data-autofocus], [role=menuitem], [role=option], button, input):not(:disabled)") || panel.current)?.focus();
    focused.current = true;
  }, [open, position]);

  useLayoutEffect(() => {
    if (!open || !anchor?.current) return;
    const place = () => {
      const rect = anchor.current.getBoundingClientRect();
      const panelRect = panel.current?.getBoundingClientRect();
      const margin = 8;
      const area = visibleArea();
      // A keyboard over the page leaves less room than the window: the panel gets that much and scrolls inside it.
      panel.current?.style.setProperty("--nx-visible-height", `${Math.round(area.height)}px`);
      const height = panel.current?.offsetHeight || 0;
      const panelWidth = Math.min(width || panelRect?.width || 260, area.width - margin * 2);
      let left = placement.endsWith("end") ? rect.right - panelWidth : rect.left;
      left = Math.max(margin, Math.min(left, area.width - panelWidth - margin));
      const above = rect.top - height - 6;
      const below = rect.bottom + 6;
      const preferTop = placement.startsWith("top");
      const bottom = area.top + area.height - margin;
      let top = preferTop ? (above >= area.top + margin ? above : below) : (below + height <= bottom ? below : above);
      top = Math.max(area.top + margin, Math.min(top, bottom - height));
      setPosition({ left: Math.round(left), top: Math.round(top) });  // whole pixels, so icons inside stay crisp
    };
    place();
    const unwatch = watchVisibleArea(place);
    window.addEventListener("scroll", place, true);
    // Content that loads after opening (a dashboard, a list) changes the height: keep it in view. When it replaced the
    // control that had the keyboard, the panel takes the keyboard back.
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
      place();
      if (focused.current && document.activeElement === document.body) panel.current?.focus({ preventScroll: true });
    }) : null;
    if (observer && panel.current) observer.observe(panel.current);
    return () => {
      unwatch();
      window.removeEventListener("scroll", place, true);
      observer?.disconnect();
    };
  }, [open, anchor, placement, width]);

  useEffect(() => {
    if (!open) return undefined;
    const me = { panel: panel.current, anchor: anchor?.current };
    openPops.push(me);
    const onKey = event => { if (event.key === "Escape" && openPops.at(-1) === me) { event.stopPropagation(); close.current(); anchor?.current?.focus(); } };
    const onDown = event => {
      if (belongsTo(panel.current, event.target) || anchor?.current?.contains(event.target)) return;
      close.current();
    };
    // The panel is drawn at the end of the page: Tab past its last control goes on after the button it hangs from, and
    // Shift+Tab before its first lands on that button. Either way the panel does not stay open over the page.
    const onTab = event => {
      if (event.key !== "Tab" || event.defaultPrevented || openPops.at(-1) !== me || !panel.current?.contains(document.activeElement)) return;
      const items = [...panel.current.querySelectorAll(TABBABLE)].filter(shown), here = document.activeElement;
      if (!items.length && panel.current.querySelector(".nx-spinner")) { event.preventDefault(); return; } // its buttons are still coming
      const leaves = event.shiftKey ? !items.length || here === panel.current || here === items[0] : !items.length || here === items.at(-1);
      if (leaves) {
        close.current(); anchor?.current?.focus();
        if (event.shiftKey) event.preventDefault();
        return;
      }
      // Safari's Tab passes over buttons unless its setting says otherwise, so it can leave from the middle too.
      setTimeout(() => {
        const now = document.activeElement;
        if (openPops.at(-1) !== me || belongsTo(me.panel, now || document.body)) return;
        close.current(); if (!now || now === document.body) anchor?.current?.focus();
      });
    };
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("keydown", onTab);
    document.addEventListener("pointerdown", onDown, true);
    return () => {
      openPops.splice(openPops.indexOf(me), 1);
      document.removeEventListener("keydown", onTab);
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("pointerdown", onDown, true);
    };
  }, [open, anchor]);

  if (!open) return null;
  return createPortal(
    <div className="nx nx-portal-host" data-nx-theme={portalTheme()} {...portalLook()}>
      <div ref={panel} role={role || undefined} aria-label={role ? label : undefined} tabIndex={-1} className={`nx-pop ${className}`}
        style={{ width, left: position?.left ?? -9999, top: position?.top ?? -9999, visibility: position ? "visible" : "hidden" }}>
        {children}
      </div>
    </div>,
    document.body,
  );
}

/** Arrow-key navigation for a list of role=option / menuitem buttons. A key from a menu opened over the list is that menu's own. */
export function useRovingKeys(containerRef) {
  return useCallback(event => {
    if (event.defaultPrevented || withModifier(event) || !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) || !containerRef.current?.contains(event.target)) return;
    const field = writingIn(event.target); // Down leaves a one-line search for the list under it; every other caret key stays in the field
    if (field && (event.key !== "ArrowDown" || field.tagName !== "INPUT")) return;
    const items = [...containerRef.current.querySelectorAll(":is([role=option], [role=menuitem], [role=menuitemradio], [role=menuitemcheckbox], [data-roving]):not([aria-disabled=true], :disabled)")];
    if (!items.length) return;
    event.preventDefault();
    const index = items.indexOf(document.activeElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
      : event.key === "ArrowDown" ? (index + 1) % items.length : (index - 1 + items.length) % items.length;
    items[next].focus();
  }, [containerRef]);
}

/** Bottom sheet for phone-sized screens. */
export function Sheet({ open, onClose, title, label, children }) {
  const box = useRef(null);
  useFocusTrap(box, open);
  useEffect(() => { if (open) requestAnimationFrame(() => box.current?.querySelector(TABBABLE)?.focus()); }, [open]);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => { if (event.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return createPortal(
    <div className="nx nx-portal-host" data-nx-theme={portalTheme()} {...portalLook()}>
      <div className="nx-sheet-backdrop" onClick={onClose} />
      <div ref={box} role="dialog" aria-modal="true" aria-label={title || label} className="nx-sheet">
        <div className="nx-sheet-grip" aria-hidden="true" />
        {title ? <header className="nx-sheet-head"><strong>{title}</strong></header> : null}
        <div className="nx-sheet-body nx-scroll">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

export function useMedia(query) {
  const get = () => typeof window !== "undefined" && window.matchMedia(query).matches;
  const [matches, setMatches] = useState(get);
  useEffect(() => {
    const media = window.matchMedia(query);
    const onChange = () => setMatches(media.matches);
    media.addEventListener("change", onChange);
    onChange();
    return () => media.removeEventListener("change", onChange);
  }, [query]);
  return matches;
}

// How long ago, in words that also read before "ago": "now", "5 min", "2 h", "3 days", "1 month".
const UNITS = [["year", 31536000], ["month", 2592000], ["day", 86400], ["h", 3600], ["min", 60]];
export function ago(value, now = Date.now()) {
  const time = value ? Date.parse(value) : NaN;
  if (!Number.isFinite(time)) return "";
  const seconds = Math.max(0, Math.round((now - time) / 1000));
  if (seconds < 45) return "now";
  for (const [unit, size] of UNITS) {
    if (seconds < size) continue;
    const count = Math.floor(seconds / size);
    return `${count} ${unit}${count > 1 && size >= 86400 ? "s" : ""}`;
  }
  return "1 min";
}

/** When, in the least room a list can give it: "now", "5 min", "2 h" today, "yesterday", "Tue" this week, then "12 Dec". */
export function shortTime(at, now = Date.now()) {
  if (!Number.isFinite(at) || at <= 0) return "";
  const seconds = Math.max(0, (now - at) / 1000);
  if (seconds < 45) return "now";
  if (seconds < 3600) return `${Math.max(1, Math.floor(seconds / 60))} min`;
  const then = new Date(at), today = new Date(now);
  if (seconds < 43200 || then.toDateString() === today.toDateString()) return `${Math.floor(seconds / 3600)} h`;
  const before = new Date(now); before.setDate(before.getDate() - 1);
  if (then.toDateString() === before.toDateString()) return "yesterday";
  if (seconds < 6 * 86400) return then.toLocaleDateString("en-GB", { weekday: "short" });
  return then.toLocaleDateString("en-GB", then.getFullYear() === today.getFullYear() ? { day: "numeric", month: "short" } : { month: "short", year: "numeric" });
}

// While the shared clock runs, every caller reads its tick, so two views of one turn never differ by a second.
export function elapsed(since, now = clockTimer ? clockNow : Date.now()) {
  const time = since ? Date.parse(since) : NaN;
  if (!Number.isFinite(time)) return "";
  const seconds = Math.max(0, Math.round((now - time) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

// One clock for every live duration on screen: a single timer on the second boundary, so the
// sidebar, Home and the chat show the same number and change it at the same moment.
const clockListeners = new Set();
let clockNow = Date.now();
let clockTimer = null;
function clockTick() {
  clockNow = Date.now();
  if (!document.hidden) for (const listener of clockListeners) listener();
  clockTimer = setTimeout(clockTick, 1000 - (clockNow % 1000));
}
function subscribeClock(listener) {
  clockListeners.add(listener);
  if (!clockTimer) { clockNow = Date.now(); clockTimer = setTimeout(clockTick, 1000 - (clockNow % 1000)); }
  return () => {
    clockListeners.delete(listener);
    if (!clockListeners.size && clockTimer) { clearTimeout(clockTimer); clockTimer = null; }
  };
}
const noClock = () => () => {};

/** The shared clock's time; while `active` it changes once a second, together everywhere. */
export function useNow(active = true) {
  return useSyncExternalStore(active ? subscribeClock : noClock, () => (active ? clockNow : 0)) || Date.now();
}

/** "3m" since `since`, ticking on the shared clock. Every view of a chat's turn uses this. */
export function LiveElapsed({ since, prefix = "" }) {
  const now = useNow(Boolean(since));
  const text = elapsed(since, now);
  return text ? <time dateTime={since}>{prefix}{text}</time> : null;
}

/** Re-render every `ms` while `active`, for live "Working 3m" clocks. */
export function useTick(active, ms = 1000) {
  // Once-a-second clocks share one timer, so every live duration changes at the same moment.
  useNow(Boolean(active) && ms === 1000);
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!active || ms === 1000) return undefined;
    const timer = setInterval(() => { if (!document.hidden) setTick(value => value + 1); }, ms);
    return () => clearInterval(timer);
  }, [active, ms]);
}

export function compactTokens(value) {
  if (value == null || !Number.isFinite(Number(value))) return "";
  const number = Number(value);
  if (number >= 1_000_000) return `${(number / 1_000_000).toFixed(number >= 10_000_000 ? 0 : 1).replace(/\.0$/, "")}M`;
  if (number >= 1000) return `${Math.round(number / 1000)}k`;
  return String(number);
}

/** Per-viewer UI memory (drafts, collapsed sections). Never required state. The words of a message box are also kept per window. */
if (globalThis.window?.__neyviaDesktopRecovery) window.__neyviaDesktopRecovery.draftStorage = draftStorage;
globalThis.window?.addEventListener?.("storage", event => {
  if (isDraftKey(event.key)) try { drafts.changed(event.key, event.oldValue, event.newValue); } catch { /* best effort */ }
});
export const local = {
  get(key, fallback) {
    try { const raw = isDraftKey(`nx.${key}`) ? drafts.get(`nx.${key}`) : localStorage.getItem(`nx.${key}`); return raw == null ? fallback : JSON.parse(raw); } catch { return fallback; }
  },
  /** False when this browser had no room (or no permission) to keep it. */
  set(key, value) {
    try {
      const raw = value == null || value === "" ? null : JSON.stringify(value);
      if (isDraftKey(`nx.${key}`)) drafts.set(`nx.${key}`, raw);
      else if (raw == null) localStorage.removeItem(`nx.${key}`); else localStorage.setItem(`nx.${key}`, raw);
      return true;
    } catch { return false; }
  },
};

/** Keeps the words of a message box for the next visit, and says so by the box when this device has no room for them. */
export function DraftKeeper({ at, draft }) {
  const [lost, setLost] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setLost(!local.set(at, draft || null)), 250);
    return () => clearTimeout(timer);
  }, [at, draft]);
  return lost ? <div className="nx-composer-error is-warn" role="status"><span>This device is out of space. Text here is lost if you reload.</span></div> : null;
}
