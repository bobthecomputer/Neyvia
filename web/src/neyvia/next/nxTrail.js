import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { local } from "./nxPrimitives.jsx";
import { windowKey } from "./nxPlacementModel.js";

// Where you were. Every chat, screen and app that fills the main area is one step in the browser's own history, so
// Back and Forward (Alt Left, Alt Right, the arrows above the list, a mouse's side buttons) walk through them alike.
// `nxAt` counts the steps made in Neyvia: Back stops at the first one instead of leaving the app.

const TOP = "nx.trail.top";
const listeners = new Set();
const here = () => Number(globalThis.history?.state?.nxAt) || 0;
let at = here();
let top = at;
try { top = Math.max(at, Number(sessionStorage.getItem(TOP)) || 0); } catch { /* Forward simply starts empty */ }
let view = { back: at > 0, forward: at < top };

function say() {
  try { sessionStorage.setItem(TOP, String(top)); } catch { /* the arrows still work in this page */ }
  const next = { back: at > 0, forward: at < top };
  if (next.back === view.back && next.forward === view.forward) return;
  view = next;
  for (const listener of listeners) listener();
}

/** A new step. `state` is merged into the history entry; the address may stay the same (an app over a chat). */
export function pushStep(state, url = globalThis.location.href) {
  at = here() + 1; top = at;
  globalThis.history.pushState({ nxShellNavigation: true, ...state, nxAt: at }, "", url);
  say();
}

/** The same step, changed: another file in the same app, a window moved beside the chat. */
export function keepStep(state, url = globalThis.location.href) {
  at = here();
  globalThis.history.replaceState({ nxShellNavigation: true, ...state, nxAt: at }, "", url);
  say();
}

/** After a Back or Forward landed. A link that wrote the address itself (the bell, a helper's card) left no number: it
 *  is a new step like any other, so Back still knows the way. */
export function landedOn() {
  if (globalThis.history?.state?.nxAt === undefined) { at += 1; top = at; globalThis.history.replaceState({ nxShellNavigation: true, nxFresh: true, nxAt: at }, "", globalThis.location.href); }
  else { at = here(); top = Math.max(top, at); }
  say();
}

export const goBack = () => { if (here() > 0) globalThis.history.back(); };
export const goForward = () => { if (here() < top) globalThis.history.forward(); };
export const canGoBack = () => here() > 0;
export const useTrail = () => useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, () => view);

// The page this step shows: a Back or Forward to another page is none of the page's business.
const pageNow = () => `${globalThis.location.search} ${JSON.stringify(globalThis.history?.state?.nxPhonePane || null)}`;
/** What this step remembers as open inside page `name`; "" for the page itself. */
export const innerOf = name => { const inner = globalThis.history?.state?.nxInner; return inner?.name === name ? inner.at : ""; };

/**
 * One level inside a page, on a phone: a group of Settings, one chat's steps in Activity, a folder in Files. It is a step
 * of its own over the page's, so Back goes up to the page first and leaves it only then. `at` says what is open inside
 * ("" for the page itself) and `show(at)` opens it. One step, however far you walk inside; closing the page from there
 * goes back over both (NxShell).
 */
export function useInnerStep(name, at, show, phone) {
  const latest = useRef(show), page = useRef("");
  latest.current = show;
  useEffect(() => {
    if (!phone) return undefined;
    // After the shell has written the page's own step, which it does in the same round of effects.
    const timer = setTimeout(() => {
      const was = innerOf(name), step = { ...globalThis.history.state, nxInner: { name, at } };
      page.current = pageNow();
      if (at && !was) pushStep(step); else if (at && at !== was) keepStep(step); else if (!at && was) goBack();
    }, 0);
    return () => clearTimeout(timer);
  }, [name, at, phone]);
  useEffect(() => {
    if (!phone) return undefined;
    const onPop = () => { if (pageNow() === page.current) latest.current(innerOf(name)); };
    globalThis.addEventListener("popstate", onPop);
    return () => globalThis.removeEventListener("popstate", onPop);
  }, [name, phone]);
}

/** What a step remembers of an open window. */
export const paneOf = stage => (stage ? { type: stage.type, kind: stage.kind, app: stage.app, suite: stage.suite, target: stage.target } : null);
export const paneKey = pane => (pane ? windowKey(pane) || "" : "");

const MOST = 12;
/** The chats you opened, newest first, in this browser. */
export function useOpened(activeId) {
  const [opened, setOpened] = useState(() => local.get("layers", []));
  useEffect(() => {
    if (!activeId) return;
    setOpened(current => {
      const next = [activeId, ...current.filter(id => id !== activeId)].slice(0, MOST);
      local.set("layers", next);
      return next;
    });
  }, [activeId]);
  return opened;
}
