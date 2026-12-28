import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { scrollRecorder, scrollSnapshot, restoreScroll } from './nxRecoveryPosition.js';
import { reducedMotion } from './nxMorph.js';

// A shorter viewport or shrinking content can clamp scrollTop without input.
// Growing content must not disguise a simultaneous upward scroll.
export function readerScrolledUp(previous, current) {
  return current.viewport === previous.viewport && current.height >= previous.height
    && current.top < previous.top - 1;
}

// A phone's keyboard opening takes a third of the screen at once; a suggestion bar or a growing draft takes a line.
const KEYBOARD_PX = 120;
export const keyboardOpened = (before, now) => before - now > KEYBOARD_PX;

// Older messages added above push the rows on screen down by their height. A browser that keeps its place by itself has
// already moved by about that much; WebKit often has not, and the reader was thrown to messages far above (24 Dec).
export function heldPlace({ before, top, now, height }) {
  const added = before ? height - before : 0;
  return added > 0 && now - top < added / 2 ? now + added : now;
}

/** Put `element` in the middle of the thread and keep it there while the rows around it take their real height: rows off
 *  screen only have a guessed one, so a single scroll ended on another message. Stops at the reader's first touch. */
export function holdInView(scroller, element, { frames = 40 } = {}) {
  if (!scroller || !element) return;
  let still = 0, last = null, over = false;
  const stop = () => { over = true; for (const type of ['wheel', 'touchstart', 'pointerdown', 'keydown']) scroller.removeEventListener(type, stop, true); };
  for (const type of ['wheel', 'touchstart', 'pointerdown', 'keydown']) scroller.addEventListener(type, stop, true);
  const step = () => {
    if (over || !element.isConnected) { stop(); return; }
    element.scrollIntoView({ block: 'center', behavior: 'instant' });
    const top = Math.round(element.getBoundingClientRect().top);
    still = top === last ? still + 1 : 0; last = top;
    if (still < 4 && (frames -= 1) > 0) requestAnimationFrame(step); else stop();
  };
  step();
}

/** Scroll that sticks to the newest message unless the reader scrolled up. `news` changes only when something new is
 *  there to read (null: not known yet); `sentId` is the message the person just sent from this page; `hold` while notices
 *  take room above the message box: they would cover the last line, which says what is wrong. */
export function useStickToBottom(dependency, { resetKey = null, firstId = null, onNearTop = null, news = dependency, sentId = null, hold = false } = {}) {
  const scroller = useRef(null);
  const stuck = useRef(true);
  const returning = useRef(false);
  const pendingUpwardIntent = useRef(false);
  const touchY = useRef(null);
  const anchor = useRef({ height: 0, top: 0, viewport: 0 });
  const nearTop = useRef(onNearTop);
  nearTop.current = onNearTop;
  const [away, setAway] = useState(false);
  // "New below" only when something arrived after the reader left the bottom; scrolling up alone shows a plain jump
  // arrow (12 Dec: the pill said "New below" over a finished chat with nothing new in it).
  const [fresh, setFresh] = useState(false);
  const leftAt = useRef(null);
  useEffect(() => {
    if (!away || news === null) { leftAt.current = null; setFresh(false); return; }
    if (leftAt.current === null) leftAt.current = news;
    else if (news !== leftAt.current) setFresh(true);
  }, [away, news]);
  const restoring = useRef(null);
  const restoreAttempts = useRef(0);
  // A draft/suggestion-bar resize is not new conversation content. Both the
  // message effect and ResizeObserver must agree not to follow that change.
  // The keyboard itself is followed: it would otherwise cover the end of the answer the reader is replying to.
  const holding = useRef(hold);
  holding.current = hold;
  // Desktop focuses the empty composer before its controls have finished
  // loading. Keep the end visible until there is actually a draft.
  const shouldFollow = element => stuck.current && (holding.current || !document.activeElement?.matches('textarea:not(:placeholder-shown),input,[contenteditable="true"]')
    || element.scrollHeight !== anchor.current.height || keyboardOpened(anchor.current.viewport, element.clientHeight));
  const remember = useCallback(() => {
    if (!scroller.current || restoring.current) return;
    try { sessionStorage.setItem('nx.recovery.scroll.' + resetKey, JSON.stringify(scrollSnapshot(scroller.current, stuck.current))); } catch {}
  }, [resetKey]);
  const recorder = useMemo(() => scrollRecorder(remember), [remember]);
  const restore = () => {
    if (!restoring.current || !scroller.current) return false;
    if (restoreScroll(scroller.current, restoring.current)) {
      stuck.current = Boolean(restoring.current.pinned);
      // Cached pages are replaced by the PC's page, and skipped blocks acquire
      // their real sizes afterwards. Keep a reader's anchor through those
      // passive updates; the first gesture below releases it immediately.
      if (restoring.current.pinned) restoring.current = null;
      setAway(!stuck.current && scroller.current.scrollHeight - scroller.current.scrollTop - scroller.current.clientHeight > 3);
    } else if (restoreAttempts.current++ < 30) nearTop.current?.();
    else restoring.current = null;
    return true;
  };
  // The smooth way back has stopped: go the rest of the way and hold the newest message. Rows met on the way grow to
  // their real height, so the end it aimed at has usually moved.
  const landing = useRef(null);
  const arrived = useCallback(() => {
    clearTimeout(landing.current);
    const element = scroller.current;
    if (!element || !returning.current) return;
    returning.current = false;
    stuck.current = true;
    element.scrollTop = element.scrollHeight;
    anchor.current = { height: element.scrollHeight, top: element.scrollTop, viewport: element.clientHeight };
    setAway(false);
    recorder.schedule();
  }, [recorder]);
  useEffect(() => () => clearTimeout(landing.current), []);
  const onScroll = useCallback(() => {
    const element = scroller.current;
    if (!element) return;
    if (restoring.current) return;
    const distance = element.scrollHeight - element.scrollTop - element.clientHeight;
    if (returning.current) {
      if (distance < 3) { returning.current = false; stuck.current = true; recorder.schedule(); }
      // Older Safari never says that a scroll has ended: it has once no scroll event came for a moment.
      else { clearTimeout(landing.current); landing.current = setTimeout(arrived, 180); }
      anchor.current = { height: element.scrollHeight, top: element.scrollTop, viewport: element.clientHeight };
      return; // Do not turn a native smooth return into an instant follow.
    }
    // Growth can emit scroll events without the reader moving upward. Only
    // an upward move releases an existing bottom pin.
    if (readerScrolledUp(anchor.current, { viewport: element.clientHeight, height: element.scrollHeight, top: element.scrollTop })) {
      stuck.current = false;
      pendingUpwardIntent.current = false;
    } else if (distance < 3 && !pendingUpwardIntent.current) stuck.current = true;
    // A native caret/visual-viewport scroll is an observation, not a request
    // to jump to the latest message. Actual content/layout growth is followed
    // by the layout effects and ResizeObserver below.
    setAway(!stuck.current && distance > 3);
    anchor.current = { height: element.scrollHeight, top: element.scrollTop, viewport: element.clientHeight };
    recorder.schedule();
    // Earlier messages load by themselves a screen before the top is reached.
    if (element.scrollTop < Math.max(400, element.clientHeight)) nearTop.current?.();
  }, [recorder, arrived]);
  // Capture intent before a streamed render or ResizeObserver can follow the
  // bottom in the same frame. Native scrolling still owns the gesture.
  const intentHandlers = {
    onPointerDownCapture: () => {
      restoring.current = null;
      if (!returning.current) return;
      returning.current = false;
      stuck.current = false;
      const element = scroller.current;
      if (element) element.scrollTo({ top: element.scrollTop, behavior: 'instant' });
    },
    onWheelCapture: event => {
      restoring.current = null;
      returning.current = false;
      if (event.deltaY) pendingUpwardIntent.current = event.deltaY < 0;
      if (event.deltaY < 0) stuck.current = false;
    },
    onTouchStartCapture: event => { restoring.current = null; returning.current = false; touchY.current = event.touches[0]?.clientY ?? null; },
    onTouchMoveCapture: event => {
      const y = event.touches[0]?.clientY;
      if (touchY.current !== null && y !== undefined && y !== touchY.current) {
        pendingUpwardIntent.current = y > touchY.current;
        if (pendingUpwardIntent.current) stuck.current = false;
      }
      touchY.current = y ?? null;
    },
    onKeyDownCapture: event => {
      if (event.target.closest('input,textarea,select,[contenteditable="true"]')) return;
      restoring.current = null;
      returning.current = false;
      if (['ArrowUp', 'PageUp', 'Home'].includes(event.key) || (event.key === ' ' && event.shiftKey)) {
        pendingUpwardIntent.current = true;
        stuck.current = false;
      } else if (['ArrowDown', 'PageDown', 'End', ' '].includes(event.key)) pendingUpwardIntent.current = false;
    },
    onScrollEnd: event => { if (event.target === event.currentTarget) arrived(); },
    // Tab reached a control further up than the last screenful: holding the bottom would pull it out of sight again.
    onFocusCapture: event => {
      const element = scroller.current, target = event.target;
      if (!element || !target.matches(':focus-visible')) return;
      const box = element.getBoundingClientRect(), at = target.getBoundingClientRect();
      if (stuck.current && element.scrollHeight - element.scrollTop - (at.top - box.top) > element.clientHeight) leaveBottom();
      requestAnimationFrame(() => {
        if (document.activeElement !== target || stuck.current) return;
        const view = element.getBoundingClientRect(), now = target.getBoundingClientRect();
        if (now.bottom < view.top + 8 || now.top > view.bottom - 8) target.scrollIntoView({ block: 'nearest', behavior: 'instant' });
      });
    },
  };
  // Another chat opens at its newest message, wherever the previous one was scrolled to.
  useLayoutEffect(() => {
    stuck.current = true;
    returning.current = false;
    try { restoring.current = JSON.parse(sessionStorage.getItem('nx.recovery.scroll.' + resetKey)); } catch { restoring.current = null; }
    restoreAttempts.current = 0;
    if (restoring.current) stuck.current = Boolean(restoring.current.pinned);
    pendingUpwardIntent.current = false;
    setAway(false);
  }, [resetKey]);
  // Earlier messages added above keep what is on screen exactly where it was (no jump).
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return;
    if (restore()) return;
    if (!stuck.current) {
      const now = element.scrollTop, held = heldPlace({ before: anchor.current.height, top: anchor.current.top, now, height: element.scrollHeight });
      if (held !== now) element.scrollTop = held;
    }
    anchor.current = { height: element.scrollHeight, top: element.scrollTop, viewport: element.clientHeight };
  }, [firstId]);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (restore()) return;
    if (element && shouldFollow(element)) element.scrollTop = element.scrollHeight;
    if (element) anchor.current = { height: element.scrollHeight, top: element.scrollTop, viewport: element.clientHeight };
  }, [dependency, hold]);
  // Streamed markdown, images, Story and the keyboard can resize after the
  // message render. Follow that layout too, until the reader scrolls away.
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element || typeof ResizeObserver === 'undefined') return undefined;
    let frame = 0;
    const update = () => {
      frame = 0;
      if (restore()) return;
      // Typing can resize the composer or Safari's suggestion bar without a
      // new message. Keep the reader's position through that viewport-only
      // change; following content growth is still the normal bottom pin.
      if (shouldFollow(element)) element.scrollTop = element.scrollHeight;
      setAway(!stuck.current && !returning.current && element.scrollHeight - element.scrollTop - element.clientHeight > 3);
      anchor.current = { height: element.scrollHeight, top: element.scrollTop, viewport: element.clientHeight };
    };
    // Scrolling can lay out previously skipped rows and resize the column
    // again. Apply it outside the observer's delivery cycle.
    const observer = new ResizeObserver(() => { if (!frame) frame = requestAnimationFrame(update); });
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, [resetKey, dependency]);
  useEffect(() => {
    window.addEventListener('neyvia-before-reload', recorder.flush);
    window.addEventListener('pagehide', recorder.flush);
    return () => { window.removeEventListener('neyvia-before-reload', recorder.flush); window.removeEventListener('pagehide', recorder.flush); recorder.cancel(); };
  }, [recorder]);
  const toBottom = useCallback(() => {
    const element = scroller.current;
    if (!element) return;
    restoring.current = null;
    pendingUpwardIntent.current = false;
    setAway(false);
    // Without motion the bottom is simply held again: the rows it lands on grow, and the pin follows them.
    const instant = reducedMotion();
    stuck.current = instant;
    returning.current = !instant;
    if (instant) element.scrollTop = element.scrollHeight;
    else element.scrollTo({ top: element.scrollHeight, behavior: "smooth" });
  }, []);
  // The person's own message is what they want to see next, wherever they had scrolled to.
  const sent = useRef({ resetKey, sentId });
  useLayoutEffect(() => {
    const before = sent.current;
    sent.current = { resetKey, sentId };
    const element = scroller.current;
    if (!element || !sentId || before.resetKey !== resetKey || before.sentId === sentId) return;
    restoring.current = null;
    returning.current = false;
    pendingUpwardIntent.current = false;
    stuck.current = true;
    element.scrollTop = element.scrollHeight;
    setAway(false);
  }, [resetKey, sentId]);
  // A citation is explicit reading intent, just like scrolling upward: later layout growth must not pull it away.
  const leaveBottom = useCallback(() => {
    restoring.current = null;
    returning.current = false;
    stuck.current = false;
    pendingUpwardIntent.current = true;
    setAway(true);
  }, []);
  return { scroller, onScroll, intentHandlers, away, fresh, toBottom, leaveBottom };
}
