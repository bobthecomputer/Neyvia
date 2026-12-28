// Where the keyboard goes when an app comes up over the chat: where the person goes next, the app's writing area or its
// list, else its find field. Never the title bar's Ask, which nobody asked for. An app still loading is waited for, a
// few frames at a time; somebody who has moved the keyboard meanwhile keeps it where they put it.
const NEXT = ["[data-autofocus]", "textarea:not([disabled])", "[role=listbox]", ".nx-files-list", "[role=option][tabindex]", ".nx-page-row-main",
  ".nx-page-empty .nx-btn-primary", ".nx-page-empty button", ".nx-app-findslot input", ".nx-page-find input",
  "input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([disabled])"];
const WAIT_MS = 3000; // an app reading its list from the PC

/** Nothing has the keyboard: only the page, the main area (where WebKit leaves it after a mouse press), or a part that was put away. */
export const keyboardFree = () => { const here = document.activeElement; return !here || here === document.body || here.id === "nx-main" || Boolean(here.closest("[inert]")); };

/**
 * The page on screen takes the keyboard when nothing else has it: its message box, or with `touch` the messages, since a
 * box there would bring up the on-screen keyboard. A chat still being drawn is waited for, two seconds at most.
 */
export function focusPage({ touch = false } = {}, tries = 20) {
  if (!keyboardFree()) return;
  const main = document.getElementById("nx-main");
  const target = main?.querySelector(touch ? ".nx-thread" : ".nx-composer textarea:not([disabled])");
  if (target && !target.closest("[inert]")) {
    target.focus({ preventScroll: true });
    if (target.tagName === "TEXTAREA") target.setSelectionRange(target.value.length, target.value.length);
    if (document.activeElement === target) return;
  }
  if (tries) setTimeout(() => focusPage({ touch }, tries - 1), 100);
  else main?.focus({ preventScroll: true });
}

/** What a menu opened takes the keyboard once it is there; its code may still be on its way. */
export function focusWhenThere(find, tries = 20) {
  const target = find();
  if (target) target.focus({ preventScroll: true });
  else if (tries) setTimeout(() => focusWhenThere(find, tries - 1), 100);
}

const focusable = element => element && element.getClientRects().length && (element.tabIndex >= 0 || element.matches("input, textarea, button, a[href]"));

export function focusWhereNext(surface) {
  if (!surface) return;
  // The app's body is looked up each time: it is drawn again when the app settles on what it shows. A page of the shell
  // itself (Activity, Outputs) has no app body: the main area is its body.
  const body = () => surface.querySelector(".nx-stage-body") || (surface.id === "nx-main" ? surface : null);
  const free = () => { const here = document.activeElement; return !here || here === document.body || here.matches(".nx-stage-body, #nx-main"); };
  const hold = () => { const now = body(); if (!now) return; if (!now.hasAttribute("tabindex")) now.setAttribute("tabindex", "-1"); if (document.activeElement !== now) now.focus({ preventScroll: true }); };
  // What it put the keyboard on is looked at again each time the app draws, for a while: an app that finishes loading can
  // take that field away, or show a better place. Once the person moves the keyboard elsewhere, it is theirs.
  let placed = null;
  const step = () => {
    const here = document.activeElement;
    if (!free() && here !== placed) return true;
    const target = body() && NEXT.map(selector => body().querySelector(selector)).find(focusable);
    if (target && target !== here) { placed = target; target.focus({ preventScroll: true }); }
    else if (!target) hold();
    return false;
  };
  if (step()) return;
  const watch = new MutationObserver(() => { if (step()) stop(); });
  const timer = setTimeout(() => stop(), WAIT_MS);
  const stop = () => { watch.disconnect(); clearTimeout(timer); window.removeEventListener("keydown", stop, true); window.removeEventListener("pointerdown", stop, true); };
  window.addEventListener("keydown", stop, true); window.addEventListener("pointerdown", stop, true); // a key or a press: theirs from now
  watch.observe(surface, { childList: true, subtree: true });
}
