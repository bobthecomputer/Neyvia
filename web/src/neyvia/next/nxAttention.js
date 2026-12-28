import { useEffect, useState } from "react";

// Nobody is looking: the window is hidden or unfocused, or there was no input for a minute. Decorative motion
// (the sunlit background, spinners, the growing tree) then pauses: any endless animation makes the page redraw
// about 60 times a second, and that redraw is most of what Neyvia costs the PC while it sits open.
const QUIET_MS = 60000;

// Only endless animations pause. A one-shot entrance (a chat row sprouting in from opacity 0) always finishes:
// pausing every animation left the chat list invisible on a page opened while nobody was looking (a phone, a
// second window), until the first touch.
const held = new Set();
export function holdEndless(away) {
  if (!away) {
    for (const animation of held) { try { animation.play(); } catch { /* it ended with its element */ } }
    held.clear();
    return;
  }
  for (const animation of document.getAnimations?.() || []) {
    if (animation.playState === "running" && animation.effect?.getComputedTiming?.().iterations === Infinity) {
      animation.pause();
      held.add(animation);
    }
  }
}

export function useAway() {
  const [away, setAway] = useState(false);
  useEffect(() => {
    let lastInput = Date.now();
    const check = () => {
      const now = document.hidden || !document.hasFocus() || Date.now() - lastInput > QUIET_MS;
      holdEndless(now);  // every 10 s too, so endless motion that started meanwhile also stops
      setAway(now);
    };
    const input = () => {
      lastInput = Date.now();
      if (!document.hidden && document.hasFocus()) holdEndless(false);
      setAway(current => (current && !document.hidden && document.hasFocus() ? false : current));
    };
    const events = ["pointermove", "pointerdown", "keydown", "wheel", "touchstart"];
    for (const name of events) window.addEventListener(name, input, { passive: true, capture: true });
    window.addEventListener("focus", check);
    window.addEventListener("blur", check);
    document.addEventListener("visibilitychange", check);
    const timer = setInterval(check, 10000);
    check();
    return () => {
      for (const name of events) window.removeEventListener(name, input, { capture: true });
      window.removeEventListener("focus", check);
      window.removeEventListener("blur", check);
      document.removeEventListener("visibilitychange", check);
      clearInterval(timer);
    };
  }, []);
  return away;
}
