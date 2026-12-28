import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_LAYOUT, LIMITS, MAIN_COMFORT, MAIN_MIN, addWidget, cycleWidgetSize, fitLayout, hiddenWidgets, keyWidth, moveRegion, moveWidget,
  normalizeLayout, nudgeRegion, nudgeWidget, removeWidget, setWidth, sideOf,
} from "./nxLayoutModel.js";
import { initialOsState, reduceUiAction } from "./nxOsStore.js";
import { DEFAULT_THEME, THEMES } from "./nxThemeRegistry.js";

const DEFAULTS = { sidebar: 276, panel: 400, canopy: 292, dock: 380 };
const ALL = { sidebar: true, panel: true, canopy: true };

test("storage junk becomes a usable layout; every region survives, duplicates and unknowns go", () => {
  const layout = normalizeLayout({ order: ["panel", "bogus", "panel", "main"], widths: { sidebar: 9000, x: 3, panel: "abc" }, canopy: "maybe", dock: "up",
    widgets: [{ id: "usage", size: "xl" }, { id: "usage", size: "s" }, { id: "nope" }, null] });
  assert.deepEqual(layout.order, ["sidebar", "panel", "main", "canopy"]);
  assert.deepEqual(layout.widths, { sidebar: LIMITS.sidebar[1] });
  assert.equal(layout.canopy, "auto");
  assert.equal(layout.dock, "left");
  assert.equal(normalizeLayout({ dock: "right" }).dock, "right", "a side you chose stays");
  assert.deepEqual(layout.widgets, [{ id: "usage", size: "s" }]);
  assert.deepEqual(normalizeLayout(null), { ...DEFAULT_LAYOUT, widths: {}, widgets: DEFAULT_LAYOUT.widgets });
});

test("regions move by drag target or one step, and know which side of the chat they sit on", () => {
  const start = normalizeLayout({});
  const swapped = moveRegion(start, "sidebar", 3);
  assert.deepEqual(swapped.order, ["main", "panel", "canopy", "sidebar"]);
  assert.equal(sideOf(swapped.order, "sidebar"), "end");
  assert.equal(sideOf(start.order, "sidebar"), "start");
  assert.deepEqual(nudgeRegion(start, "canopy", -1).order, ["sidebar", "main", "canopy", "panel"]);
  assert.deepEqual(nudgeRegion(start, "sidebar", -1).order, start.order, "the first region can't move further left");
});

test("widths clamp to each region's limits, by pointer or keyboard", () => {
  assert.equal(setWidth(normalizeLayout({}), "panel", 10).widths.panel, LIMITS.panel[0]);
  assert.equal(keyWidth("sidebar", 276, "ArrowRight"), 292);
  assert.equal(keyWidth("sidebar", 276, "ArrowLeft", true), 228);
  assert.equal(keyWidth("sidebar", 276, "Home"), LIMITS.sidebar[0]);
  assert.equal(keyWidth("sidebar", 276, "End"), LIMITS.sidebar[1]);
  assert.equal(keyWidth("sidebar", 276, "a"), null);
});

test("a wide window keeps the saved layout exactly", () => {
  const layout = setWidth(normalizeLayout({}), "sidebar", 320);
  const fit = fitLayout(layout, { viewport: 1900, present: ALL, defaults: DEFAULTS });
  assert.deepEqual(fit.show, ALL);
  assert.equal(fit.widths.sidebar, 320);
  assert.equal(fit.floatPanel, false);
});

test("a narrower window shrinks regions first, then Canopy goes, then the panel floats; the saved layout is untouched", () => {
  const layout = setWidth(normalizeLayout({}), "panel", 560);
  const roomy = fitLayout(layout, { viewport: 1480, present: ALL, defaults: DEFAULTS });
  assert.deepEqual(roomy.show, ALL);
  assert.ok(roomy.widths.panel < 560 && roomy.widths.panel >= LIMITS.panel[0], "shrunk, not dropped");
  assert.ok(roomy.widths.sidebar + roomy.widths.panel + roomy.widths.canopy + MAIN_COMFORT <= 1480, "the conversation stays comfortable");
  assert.ok(roomy.widths.sidebar < 276 && roomy.widths.canopy < 292, "every side region gives a share, not one region alone");

  const tight = fitLayout(layout, { viewport: 1180, present: ALL, defaults: DEFAULTS });
  assert.deepEqual(tight.dropped, ["canopy"]);
  assert.equal(tight.floatPanel, false);
  assert.ok(tight.widths.sidebar + tight.widths.panel + MAIN_MIN <= 1180);

  const narrow = fitLayout(layout, { viewport: 900, present: ALL, defaults: DEFAULTS });
  assert.equal(narrow.floatPanel, true);
  assert.equal(narrow.show.sidebar, true);
  assert.equal(layout.widths.panel, 560, "fitting never rewrites what the user chose");
});

test("home widgets reorder, resize through their own sizes, and come back from the add list", () => {
  let layout = normalizeLayout({ widgets: ["continue", "needs", "running", "nightshift", "usage", "projects"].map(id => ({ id })) });
  layout = moveWidget(layout, "usage", "continue");
  assert.equal(layout.widgets[0].id, "usage");
  layout = nudgeWidget(layout, "usage", 1);
  assert.equal(layout.widgets[1].id, "usage");
  assert.equal(cycleWidgetSize(layout, "nightshift").widgets.find(w => w.id === "nightshift").size, "m");
  assert.equal(cycleWidgetSize(cycleWidgetSize(layout, "nightshift"), "nightshift").widgets.find(w => w.id === "nightshift").size, "s", "Night Shift has no large size");
  layout = removeWidget(layout, "projects");
  assert.deepEqual(hiddenWidgets(layout), ["projects"]);
  layout = addWidget(layout, "projects");
  assert.equal(layout.widgets.at(-1).id, "projects");
  assert.equal(addWidget(layout, "projects"), layout, "no duplicates");
});

test("the model can rearrange the interface over the bus, validated like stored layouts", () => {
  const state = initialOsState({});
  const next = reduceUiAction(state, "view.arrange", { order: ["main", "sidebar"], dock: "left", widgets: [{ id: "needs", size: "l" }] });
  assert.deepEqual(next.layout.order, ["main", "sidebar", "panel", "canopy"]);
  assert.equal(next.layout.dock, "left");
  assert.deepEqual(next.layout.widgets, [{ id: "needs", size: "l" }]);
  assert.equal(next.layout.canopy, state.layout.canopy, "fields left out keep their value");
  assert.throws(() => reduceUiAction(state, "view.arrange", "nope"), /object/);
});

test("scenes switch the whole setup in one step, and saved scenes keep the user's arrangement", () => {
  let state = initialOsState({});
  state = reduceUiAction(state, "view.scene", { name: "Focus" });
  assert.equal(state.density, "calm");
  assert.equal(state.layout.sidebarHidden, true);
  state = reduceUiAction(state, "view.scene", { name: "cockpit" });
  assert.equal(state.density, "grove");
  assert.equal(state.layout.canopy, "on");
  assert.equal(state.layout.sidebarHidden, false);
  state = reduceUiAction(state, "view.arrange", { dock: "left" });
  state = reduceUiAction(state, "view.scene", { save: "Night review" });
  assert.equal(state.scenes["night-review"].layout.dock, "left");
  state = reduceUiAction(state, "view.scene", { name: "Focus" });
  state = reduceUiAction(state, "view.scene", { name: "night review" });
  assert.equal(state.layout.dock, "left");
  assert.equal(state.density, "grove");
  assert.throws(() => reduceUiAction(state, "view.scene", { save: "Focus" }), /built-in/);
  assert.throws(() => reduceUiAction(state, "view.scene", { name: "nowhere" }), /Unknown scene/);
});

test("bubbles: a chat floats once, opens, lines up on the right, and comes back", () => {
  let state = initialOsState({});
  state = reduceUiAction(state, "view.float", { id: "a" });
  state = reduceUiAction(state, "view.float", { id: "b" });
  state = reduceUiAction(state, "view.float", { id: "a" });
  assert.deepEqual(state.bubbles.map(bubble => [bubble.id, bubble.x]), [["a", 1], ["b", 1]]);
  assert.ok(state.bubbles[1].y > state.bubbles[0].y);
  assert.equal(state.bubbleOpen, "a", "floating an already floating chat opens it");
  state = reduceUiAction(state, "view.float", { id: "a", floating: false });
  assert.deepEqual(state.bubbles.map(bubble => bubble.id), ["b"]);
  assert.equal(state.bubbleOpen, null);
  assert.deepEqual(initialOsState({ bubbles: [{ id: "x", x: 7, y: -1 }, { id: "x" }, null] }).bubbles, [{ id: "x", x: 1, y: 0 }]);
});

test("themes: every theme in the registry and nothing else; an unknown saved one opens in Morning", () => {
  const state = initialOsState({ theme: "neon" });
  assert.deepEqual([state.theme, DEFAULT_THEME], ["light", "light"]);
  for (const theme of THEMES) assert.equal(reduceUiAction(state, "view.theme", { theme }).theme, theme);
  assert.throws(() => reduceUiAction(state, "view.theme", { theme: "neon" }), /Unknown theme/);
});
