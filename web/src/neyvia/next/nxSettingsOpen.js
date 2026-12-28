import { getOs, os } from "./nxOsStore.js";
import { SETTINGS_BY_ID, readTarget, settingAway } from "./nxSettingsIndex.js";

// Going to a setting. openSetting(id) is the one call other screens and Ctrl+K need: it opens Settings at the right
// group (or the screen that holds the setting), scrolls to the control and lights it up for a moment.

const reduced = () => getOs().motion === "reduce" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** Wait (up to ~4 s) for something to render, e.g. a group that is opening or a pane that is loading. */
export function whenReady(find, timeout = 4000) {
  return new Promise(resolve => {
    const started = performance.now();
    const tick = () => {
      const found = find();
      if (found || performance.now() - started > timeout) resolve(found || null);
      else requestAnimationFrame(tick);
    };
    tick();
  });
}

export const FOCUSABLE = "[role=radio][aria-checked=true], [role=switch], select, input:not([type=hidden]), summary, button:not([disabled]), [tabindex='0']";

/** Give a control the keyboard and keep it there while the screen around it settles (up to `within` ms), unless the
 * person presses or clicks something first. Opened from Ctrl+K, Settings is still coming into view when the control is
 * found: a single focus() then lands on a hidden page and does nothing, and Ctrl+K puts the keyboard back where it was
 * as it closes, so the keyboard ended up nowhere (18 Dec). */
export function holdFocus(target, within = 1500) {
  if (!target) return;
  const started = performance.now();
  let touched = false;
  const touch = () => { touched = true; };
  window.addEventListener("pointerdown", touch, true);
  window.addEventListener("keydown", touch, true);
  const step = () => {
    if (touched || !target.isConnected || performance.now() - started > within) {
      window.removeEventListener("pointerdown", touch, true);
      window.removeEventListener("keydown", touch, true);
      return;
    }
    if (document.activeElement !== target) target.focus({ preventScroll: true });
    requestAnimationFrame(step);
  };
  step();
}

/** The control that takes the keyboard in here: of a set of choices the one that is on, so Space never changes it by surprise. */
function firstControl(element) {
  const first = element.matches(FOCUSABLE) ? element : element.querySelector(FOCUSABLE);
  return (first?.matches("[role=radio]") && first.closest("[role=radiogroup]")?.querySelector("[role=radio][aria-checked=true]")) || first;
}

/** Scroll a control into view, give it focus, and light it up briefly so the eye finds it. */
export function spotlight(element, { focus = true } = {}) {
  if (!element) return;
  // A setting can sit inside a closed row: open it and everything around it.
  for (let parent = element; parent; parent = parent.parentElement) if (parent.tagName === "DETAILS") parent.open = true;
  const row = element.closest(".nx-page-row, .nx-set-more") || element;
  row.scrollIntoView({ block: "center", behavior: reduced() ? "auto" : "smooth" });
  if (focus) holdFocus(firstControl(element));
  row.classList.remove("nx-spot");
  void row.offsetWidth; // restart the glow when the same control is found twice
  row.classList.add("nx-spot");
  window.setTimeout(() => row.classList.remove("nx-spot"), 1900);
}

/** Where an index entry's control is in Settings right now, if it is rendered. */
export function findInSettings(entry, root = document, { exact = false } = {}) {
  const card = entry.card ? root.querySelector(`#nx-set-sec-${entry.card}`) : null;
  if (entry.anchor) {
    const control = (card || root).querySelector(entry.anchor) || root.querySelector(entry.anchor);
    if (control || exact) return control;
  }
  return card;
}

/** A setting that lives on another screen: open that screen. */
function openElsewhere(entry) {
  if (entry.action === "help") { os.setHelp(true); return; }
  if (entry.open.app) os.openApp(entry.open.app, entry.open.suite || "", null);
  else os.showPane(entry.open.pane, entry.open.target);
}

/** Light up a setting inside an open Settings page. `reveal(group)` shows its group first. */
export async function goToSetting(entry, { reveal, root } = {}) {
  if (!entry) return;
  if (entry.open || entry.action) { openElsewhere(entry); return; }
  if (!reveal) { openSetting(entry.id); return; }
  const away = settingAway(entry, { theme: getOs().theme, background: getOs().look?.background?.kind });
  if (away) { os.notify({ level: "info", message: away.why }); entry = SETTINGS_BY_ID[away.go]; }
  reveal(entry.group);
  if (entry.whole) return;
  const scope = () => root?.current || document;
  // Wait for the control itself (its group may still be loading); settle for its section.
  const control = await whenReady(() => findInSettings(entry, scope(), { exact: true }), entry.anchor ? 2500 : 0);
  spotlight(control || await whenReady(() => findInSettings(entry, scope())));
}

/** Open Settings at a group or a setting, from anywhere. `id` is an id from settingsForSwitcher() or an older name. */
export function openSetting(id) {
  const { entry } = readTarget(id);
  if (entry && (entry.open || entry.action)) { void openElsewhere(entry); return; }
  os.showPane("settings", SETTINGS_BY_ID[id] || entry ? id : "");
  // Already open at this very place: nothing mounts again, so say it once more.
  window.dispatchEvent(new CustomEvent("nx:go-setting", { detail: id }));
}
