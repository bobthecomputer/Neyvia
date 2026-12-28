import { forwardRef, useCallback, useEffect, useRef, useState } from "react";

import { useServiceImageSrc } from "./NxServiceImg.jsx";
import "./nxLiveSwap.css";

// Live content that changes in place: a new version of a page or an image takes over only once it is
// ready, so an update never flashes white, blinks empty or remounts what is on screen. Shared by every
// live preview (artifact pane, live output, chat images, App Factory preview, Image Studio, Play panel).
//
//   <LiveFrame src version>   two fixed iframes: the next version loads in the hidden one, then they trade places
//   <SwapImage src>           keeps the current image until the next one has decoded
//   useAdaptivePoll(check)    polls fast right after a change, slower while nothing changes, never while hidden
//   <Clock every>{now => …}   a "12s ago" label that re-renders only itself

const replace = (slots, index, value) => slots.map((slot, at) => (at === index ? value : slot));

/** The page's scroll position, for pages Neyvia may read (same origin); null otherwise. */
function readScroll(frame) {
  try {
    const view = frame?.contentWindow;
    if (!view || view.location.href === "about:blank") return null;
    return { x: view.scrollX, y: view.scrollY };
  } catch { return null; }
}

/** Scroll a page Neyvia may read to `at`; false when it is another origin's (it is asked by message instead). */
function restoreScroll(frame, at) {
  try {
    const view = frame?.contentWindow;
    if (!view) return false;
    void view.location.href; // throws for another origin
    view.scrollTo(at.x, at.y);
    return true;
  } catch { return false; }
}

const RESTORE_WAIT_MS = 150;

/**
 * A page that follows `src` (and `version`, to load the same address again) without flashing. The visible
 * frame is never touched while the next one loads behind it; on load the next one is brought to the front
 * (its scroll set to where the reader was) and the old one leaves. A page Neyvia may read is scrolled
 * directly; a page in an opaque origin that carries the PC's scroll helper (artifact pages served with
 * ?nx-live=1) reports its scroll by message and is asked to scroll there, and is shown once it has (or after
 * RESTORE_WAIT_MS). Any other page starts at the top.
 * `onShow(frame)` runs each time a version is on screen; `loading` shows only until the first one is.
 */
export function LiveFrame({ src, version = 0, title, className = "", frameClassName = "", style, frameStyle, loading = null, onShow, keepScroll = true, ...frameProps }) {
  const ids = useRef(1);
  const [state, setState] = useState(() => ({ front: 0, slots: [src ? { id: 0, src, version, ready: false } : null, null] }));
  const current = useRef(state);
  current.current = state;
  const frames = useRef([null, null]);
  const scroll = useRef(null);
  const posted = useRef(new Map()); // slot id -> the scroll its page last reported by message
  const restored = useRef(new Map()); // slot id -> called when its page says it has scrolled
  const onShowRef = useRef(onShow);
  onShowRef.current = onShow;

  useEffect(() => {
    const onMessage = event => {
      const data = event.data;
      if (!data || typeof data !== "object" || (!data.neyviaScroll && !data.neyviaScrolled)) return;
      const index = frames.current.findIndex(frame => frame && frame.contentWindow === event.source);
      const slot = index >= 0 ? current.current.slots[index] : null;
      if (!slot) return;
      const at = data.neyviaScroll || data.neyviaScrolled;
      if (Number.isFinite(at?.x) && Number.isFinite(at?.y)) posted.current.set(slot.id, { x: at.x, y: at.y });
      if (data.neyviaScrolled) restored.current.get(slot.id)?.();
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  useEffect(() => {
    const now = current.current;
    const front = now.slots[now.front];
    const back = now.slots[1 - now.front];
    if (!src) { if (front || back) setState({ front: 0, slots: [null, null] }); return; }
    if (front && front.src === src && front.version === version) {
      if (back) setState({ ...now, slots: replace(now.slots, 1 - now.front, null) }); // the change was undone before it loaded
      return;
    }
    if (back && back.src === src && back.version === version) return; // already loading
    const next = { id: ids.current++, src, version, ready: false };
    if (!front) { setState({ ...now, slots: replace(now.slots, now.front, next) }); return; }
    scroll.current = keepScroll ? readScroll(frames.current[now.front]) || posted.current.get(front.id) || null : null;
    setState({ ...now, slots: replace(now.slots, 1 - now.front, next) });
  }, [src, version, keepScroll]);

  // The old page leaves once the new one has been on screen for a moment (no frame shows neither).
  useEffect(() => {
    const back = state.slots[1 - state.front];
    if (!back?.ready) return undefined;
    const timer = setTimeout(() => setState(now => (now.slots[1 - now.front]?.id === back.id ? { ...now, slots: replace(now.slots, 1 - now.front, null) } : now)), 250);
    return () => clearTimeout(timer);
  }, [state]);

  const loaded = useCallback((index, id) => {
    const now = current.current;
    const slot = now.slots[index];
    if (!slot || slot.id !== id) return;
    const frame = frames.current[index];
    if (index === now.front) {
      // The first version, or the page navigated inside itself.
      if (!slot.ready) setState(value => (value.slots[index]?.id === id ? { ...value, slots: replace(value.slots, index, { ...slot, ready: true }) } : value));
      onShowRef.current?.(frame);
      return;
    }
    // One more frame so the new page has painted before it is shown.
    const swap = () => requestAnimationFrame(() => {
      setState(value => {
        if (value.slots[index]?.id !== id) return value;
        const old = value.slots[value.front];
        if (old) { posted.current.delete(old.id); restored.current.delete(old.id); }
        return { front: index, slots: replace(replace(value.slots, index, { ...slot, ready: true }), value.front, old ? { ...old, ready: true } : null) };
      });
      onShowRef.current?.(frame);
    });
    const at = scroll.current;
    if (!at || (!at.x && !at.y) || restoreScroll(frame, at)) { swap(); return; }
    // Another origin: ask the page to scroll (the PC's helper answers) and show it once it has, or soon anyway.
    let done = false;
    const finish = () => { if (done) return; done = true; restored.current.delete(id); swap(); };
    restored.current.set(id, finish);
    try { frame?.contentWindow?.postMessage({ neyviaRestoreScroll: at }, "*"); } catch { /* it starts at the top */ }
    setTimeout(finish, RESTORE_WAIT_MS);
  }, []);

  const shown = state.slots[state.front];
  return (
    <div className={`nx-live-frame ${className}`.trim()} style={style} data-live-state={shown?.ready ? (state.slots[1 - state.front] && !state.slots[1 - state.front].ready ? "updating" : "shown") : "loading"}>
      {state.slots.map((slot, index) => (slot ? (
        <iframe key={slot.id} ref={element => { frames.current[index] = element; }} src={slot.src}
          className={`${frameClassName} ${index === state.front ? "is-front" : "is-back"}`.trim()} style={frameStyle}
          title={index === state.front ? title : `${title} (next version loading)`} data-live={index === state.front ? "front" : "back"}
          aria-hidden={index === state.front ? undefined : "true"} tabIndex={index === state.front ? undefined : -1}
          onLoad={() => loaded(index, slot.id)} {...frameProps} />
      ) : null))}
      {loading && !shown?.ready ? loading : null}
    </div>
  );
}

/**
 * The image to show for `src`: the first one at once, every later one only after it has decoded, so the
 * old picture stays until the new one can replace it in a single frame. Frames that arrive faster than they
 * decode still advance (the newest decoded one wins). `failed` is the address that could not be decoded.
 */
export function useSwapSource(src) {
  const [state, setState] = useState(() => ({ shown: src || null, seq: 0, pending: false, failed: null }));
  const requested = useRef({ src: src || null, seq: 0 });
  useEffect(() => {
    if (!src) { requested.current = { src: null, seq: requested.current.seq + 1 }; setState(value => ({ ...value, shown: null, pending: false })); return; }
    if (src === requested.current.src) return;
    const seq = requested.current.seq + 1;
    requested.current = { src, seq };
    setState(value => (value.shown ? { ...value, pending: true } : { shown: src, seq, pending: false, failed: null }));
    if (!state.shown) return; // nothing on screen yet: show it straight away, it paints as it loads
    const image = new Image();
    image.decoding = "async";
    image.src = src;
    const done = ok => setState(value => {
      if (seq < value.seq) return value; // a newer image is already on screen
      const pending = requested.current.seq !== seq;
      return ok ? { shown: src, seq, pending, failed: null } : { ...value, pending, failed: src };
    });
    (image.decode ? image.decode() : new Promise((resolve, reject) => { image.onload = resolve; image.onerror = reject; })).then(() => done(true), () => done(false));
  }, [src]); // eslint-disable-line react-hooks/exhaustive-deps
  return state;
}

/**
 * An <img> that swaps to a new `src` only once it has decoded (see useSwapSource). Other props go to the
 * visible image, so onLoad fires when a new version is on screen. `onSwapError(src)` reports a next
 * version that could not be shown (the previous one stays).
 */
export const SwapImage = forwardRef(function SwapImage({ src, alt = "", className = "", onSwapError, ...imageProps }, ref) {
  const address = useServiceImageSrc(src), last = useRef("");
  if (address) last.current = address;
  const { shown, pending, failed } = useSwapSource(src ? address || last.current : ""); // while the next one is fetched, the last one stays
  const reported = useRef(null);
  useEffect(() => {
    if (failed && reported.current !== failed) { reported.current = failed; onSwapError?.(failed); }
  }, [failed, onSwapError]);
  if (!shown) return null;
  return <img ref={ref} src={shown} alt={alt} className={className || undefined} data-swap={pending ? "next-loading" : undefined} {...imageProps} />;
});

/** Is this element on screen (in a visible page, scrolled into view, not display:none)? */
export function useOnScreen(ref) {
  const [visible, setVisible] = useState(() => typeof document === "undefined" || !document.hidden);
  useEffect(() => {
    const element = ref?.current;
    let inView = true;
    const update = () => setVisible(!document.hidden && inView);
    let observer = null;
    if (element && typeof IntersectionObserver === "function") {
      observer = new IntersectionObserver(entries => { inView = entries.some(entry => entry.isIntersecting); update(); });
      observer.observe(element);
    }
    document.addEventListener("visibilitychange", update);
    update();
    return () => { observer?.disconnect(); document.removeEventListener("visibilitychange", update); };
  }, [ref]);
  return visible;
}

/**
 * Poll `check()` (resolves true when something changed) while `active`: every `fastMs` for `hotMs` after a
 * change, then slower and slower up to `slowMs` while nothing changes, and not at all while the page or the
 * element (`ref`) is hidden; it checks at once when it comes back. Returns kick(), which makes it fast again.
 */
export function useAdaptivePoll(check, { active = true, ref = null, fastMs = 300, slowMs = 4000, hotMs = 20000 } = {}) {
  const onScreen = useOnScreen(ref);
  const checkRef = useRef(check);
  checkRef.current = check;
  const lastChange = useRef(Date.now());
  const wake = useRef(() => {});
  const kick = useCallback(() => { lastChange.current = Date.now(); wake.current(); }, []);
  useEffect(() => {
    if (!active || !onScreen) return undefined;
    let alive = true;
    let timer = 0;
    let delay = fastMs;
    const run = async () => {
      timer = 0;
      let changed = false;
      try { changed = Boolean(await checkRef.current()); } catch { /* the next check tries again */ }
      if (!alive) return;
      if (changed) lastChange.current = Date.now();
      delay = Date.now() - lastChange.current < hotMs ? fastMs : Math.min(slowMs, Math.round(delay * 1.6));
      timer = setTimeout(run, delay);
    };
    wake.current = () => { if (alive) { clearTimeout(timer); delay = fastMs; timer = setTimeout(run, 0); } };
    timer = setTimeout(run, 0);
    return () => { alive = false; clearTimeout(timer); wake.current = () => {}; };
  }, [active, onScreen, fastMs, slowMs, hotMs]);
  return kick;
}

/** The current time, refreshed every `every` ms while the page is visible: only this hook's owner re-renders. */
export function useNow(every = 1000, active = true) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => { if (!document.hidden) setNow(Date.now()); }, every);
    return () => clearInterval(timer);
  }, [every, active]);
  return now;
}

/** A label that depends on the time ("12s ago"), re-rendered alone: <Clock>{now => ago(at, now)}</Clock>. */
export function Clock({ every = 1000, active = true, children }) {
  const now = useNow(every, active);
  return children(now);
}

/** Re-render once at the earliest of these future moments (ms since epoch), for state that expires by time. */
export function useWakeAt(moments) {
  const [, setTick] = useState(0);
  const next = Math.min(...(moments || []).filter(moment => Number.isFinite(moment) && moment > Date.now()), Infinity);
  useEffect(() => {
    if (!Number.isFinite(next)) return undefined;
    const timer = setTimeout(() => setTick(value => value + 1), Math.min(2 ** 31 - 1, Math.max(0, next - Date.now() + 20)));
    return () => clearTimeout(timer);
  }, [next]);
}
