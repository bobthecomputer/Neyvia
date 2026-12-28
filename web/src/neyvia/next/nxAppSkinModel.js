import { THEMES, THEME_INK, THEME_REGISTRY, THEME_SCHEME } from "./nxThemeRegistry.js";
import { checkedProofsEModel } from "./nxProofsEContracts.js";
// Frame and content. Paul said both: "having the theme green doesn't mean everything must be green; the apps need real
// themes, real design", and "there's a discrepancy between the theme of the browser and the theme of the UI".
//
//   The frame is the theme's, in every app: window, title bar, tool line, tabs, side lists, menus, buttons, focus ring,
//   empty and loading pages. A skin never sets one of the theme's own names (--nx-bg, --nx-text, --nx-accent…).
//   The content keeps its material. It lies on the frame as a plate (.nx-app-plate, nxAppSkins.css) with the theme's
//   radius, so the edge between the two is meant.
//
//   code      Terminal, files and diffs: an ink screen (clean light in light themes), a cyan mark
//   reader    PDF: a desk a shade under the theme, white paper on it, a reading blue
//   notebook  Notes: warm paper in the light themes, a lighter step of the theme's own surface in the dark ones; terracotta marks
//   finder    Files: all frame; folders are blue, and every kind of file has its colour
//   web       Browser: all frame but the website, no accent of its own
//   monitor   Apps agents are using, LAYA: a dark glass around the picture, agent violet
//   studio    App Factory, Mobile Studio: a design canvas, build indigo
//   graphite  3D and games: a neutral viewport, selection blue
//   darkroom  Image Studio: photo-neutral grey with no hue at all (photos are judged on it), a soft violet
//   scholar   Research, Scroll Study: parchment, a citation blue
//
// Pure functions. NxPlacement puts skinTokens() on the window as --nx-app-* (the accent), --nx-content-* (the plate)
// and --nx-ansi-* (the terminal's sixteen colours); a plate maps --nx-content-* onto the names components draw with.

export const SKINS = ["code", "reader", "notebook", "finder", "web", "monitor", "studio", "graphite", "darkroom", "scholar"];
export const THEME_IDS = THEMES;

// App id (or tool screen) -> skin.
const APP_SKIN = {
  terminal: "code", pdf: "reader", notes: "notebook", files: "finder", browser: "web", preview: "web",
  "3d-studio": "graphite", godot: "graphite", unity: "graphite", roblox: "graphite", "asset-checks": "graphite", playtest: "graphite",
  "image-studio": "darkroom", "image-playground": "darkroom", lumaforge: "darkroom",
  research: "scholar", citecraft: "scholar", notebook: "scholar", "scroll-generator": "scholar",
  "app-factory": "studio", "mobile-studio": "studio", "ios-studio": "studio", frameweave: "studio",
  laya: "monitor", "hill-climb": "graphite", awareness: "code",
};
// Pane kind -> skin (pane.show). The preview pane is the computer-use view unless it is remote control.
const PANE_SKIN = { terminal: "code", file: "code", diff: "code", browser: "web", preview: "monitor", perception: "monitor", outputs: "reader", artifact: "reader" };

// Content, per tone. `lean` is how far the plate's surfaces move toward the theme's own page, so a warm paper or an ink
// screen sits in the same light as the frame around it; text never moves. The darkroom leans nowhere.
const CONTENT = {
  code: { lean: 0.3,
    dark: { bg: "#0b0f13", raised: "#151b21", text: "#e6eaf0", text2: "#c9d0d9", muted: "#a9b3c0" },
    light: { bg: "#fcfdfe", raised: "#ffffff", text: "#1b2128", text2: "#343c46", muted: "#4e5763" } },
  reader: { lean: 0.82,
    dark: { bg: "#08090a", raised: "#2b2b2e", text: "#ececee", text2: "#d6d6da", muted: "#c0c0c6" },
    light: { bg: "#8b877d", raised: "#fdfcfa", text: "#1f1f22", text2: "#38383d", muted: "#47474d" } },
  notebook: { lean: 0.04, dark: "theme",
    light: { bg: "#fffdf7", raised: "#fffefb", text: "#2a241d", text2: "#433b31", muted: "#5a5145" } },
  monitor: { lean: 0.3,
    dark: { bg: "#0c0d11", raised: "#191b22", text: "#ebecf2", text2: "#cfd1dc", muted: "#adb0be" },
    light: { bg: "#f3f3f8", raised: "#ffffff", text: "#1c1d26", text2: "#353746", muted: "#505367" } },
  studio: { lean: 0.55,
    dark: { bg: "#0f1014", raised: "#22242b", text: "#eef0f4", text2: "#d3d6de", muted: "#b4b8c4" },
    light: { bg: "#e6e7ee", raised: "#ffffff", text: "#1b1d24", text2: "#343744", muted: "#4a4d5c" } },
  graphite: { lean: 0.12,
    dark: { bg: "#16181b", raised: "#24272c", text: "#eceef1", text2: "#d0d4da", muted: "#b2b7bf" },
    light: { bg: "#e6e8eb", raised: "#fbfbfc", text: "#1d2025", text2: "#353941", muted: "#4c5159" } },
  darkroom: { lean: 0,
    dark: { bg: "#171717", raised: "#262626", text: "#ededed", text2: "#d2d2d2", muted: "#b0b0b0" },
    light: { bg: "#e4e4e4", raised: "#ffffff", text: "#1e1e1e", text2: "#383838", muted: "#4b4b4b" } },
  scholar: { lean: 0.2,
    dark: { bg: "#1c1b1a", raised: "#272523", text: "#ece9e2", text2: "#d6d2c8", muted: "#b5b1a8" },
    light: { bg: "#fffdf9", raised: "#ffffff", text: "#23211d", text2: "#3b3833", muted: "#54504a" } },
};

// The one accent an app keeps: its mark, the picked row, a link in its content. Buttons stay the theme's.
const ACCENT = {
  code: { dark: ["#3ab0d8", "#8fdaf3"], light: ["#0a6d93", "#085d7d"] },
  reader: { dark: ["#6ea6ff", "#b3d0ff"], light: ["#1f5fbf", "#1a52a6"] },
  notebook: { dark: ["#e0855f", "#f6b89c"], light: ["#b4532f", "#95401f"] },
  finder: { dark: ["#5b9cf5", "#a9ccfb"], light: ["#1f6fd1", "#1a5aab"] },
  monitor: { dark: ["#b57cf0", "#dcc0fa"], light: ["#8a3fc0", "#7535a6"] },
  studio: { dark: ["#7c83ff", "#c3c6ff"], light: ["#4f55e0", "#4146c2"] },
  graphite: { dark: ["#4da3ff", "#a6d1ff"], light: ["#1769d1", "#1457ae"] },
  darkroom: { dark: ["#a89cf0", "#d3ccfa"], light: ["#5747c2", "#4e3fb3"] },
  scholar: { dark: ["#7da2f0", "#b9cdfa"], light: ["#2a5298", "#244a8a"] },
};

// The ANSI colours the terminal draws with (xterm), one set per tone, readable on the code plate.
const ANSI = {
  dark: { black: "#1b2129", red: "#f07178", green: "#9ad285", yellow: "#e6c07b", blue: "#6cb6ff", magenta: "#d4a0f7", cyan: "#5fd1e6", white: "#d7dde5",
    brightBlack: "#8793a3", brightRed: "#ff8f95", brightGreen: "#b5e6a0", brightYellow: "#f2d398", brightBlue: "#8dc7ff", brightMagenta: "#e2bbfb", brightCyan: "#86e0f0", brightWhite: "#f3f6fa" },
  light: { black: "#24292f", red: "#c4262e", green: "#2a7a2e", yellow: "#8a5a00", blue: "#0b5cc4", magenta: "#8a3fb8", cyan: "#0a6d85", white: "#6e7781",
    brightBlack: "#57606a", brightRed: "#a40e26", brightGreen: "#1f6a28", brightYellow: "#7a4d00", brightBlue: "#0a4fae", brightMagenta: "#6e2fa0", brightCyan: "#085a6e", brightWhite: "#8c959f" },
};

// ---- colour helpers ----------------------------------------------------------------------

const hex = value => {
  const match = /^#([0-9a-f]{6})$/i.exec(String(value || ""));
  if (!match) throw new Error(`Not a colour: ${value}`);
  const n = parseInt(match[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
};
const toHex = rgb => `#${rgb.map(v => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, "0")).join("")}`;
const mix = (a, b, amount) => { const x = hex(a), y = hex(b); return toHex(x.map((v, i) => v + (y[i] - v) * amount)); };
const rgba = (color, alpha) => { const [r, g, b] = hex(color); return `rgba(${r}, ${g}, ${b}, ${alpha})`; };
const THEME_PANEL = Object.fromEntries(THEME_REGISTRY.map(theme => [theme.id, theme.panel]));

/** The skin an open window wears, or null when it is the shell's own (settings, missions…). */
function raw_skinFor(desc) {
  if (!desc || typeof desc !== "object") return null;
  if (desc.type === "pane") {
    if (desc.kind === "preview" && String(desc.target || "").startsWith("remote")) return null;
    return PANE_SKIN[desc.kind] || null;
  }
  if (desc.type === "app") return APP_SKIN[desc.app] || null;
  return null;
}

/** Light or dark, from the theme registry (Morning and Paper are light). */
export const skinTone = theme => (THEME_SCHEME[theme] === "light" ? "light" : "dark");

// A note in a dark theme is a sheet of that theme, one step up from the window it lies on: a brown page in a green, blue
// or purple window is two themes at once. The serif title and the terracotta ticks and tags still say it is Notes.
const themeSheet = theme => {
  const ink = THEME_INK[theme], step = amount => mix(THEME_PANEL[theme], ink.text, amount);
  return { bg: step(0.035), raised: step(0.085), text: ink.text, text2: mix(ink.text, ink.muted, 0.4), muted: ink.muted };
};

/** What an app adds to a theme: its content's colours (null: it has no plate) and its accent (null: the theme's). */
function raw_skinPalette(skin, theme) {
  if (!SKINS.includes(skin)) return null;
  const tone = skinTone(theme);
  const spec = CONTENT[skin];
  const toward = THEME_INK[theme].bg;
  const base = spec?.[tone];
  const [accent, accentText] = ACCENT[skin]?.[tone] || [];
  const leant = () => ({ ...base, bg: mix(base.bg, toward, spec.lean), raised: mix(base.raised, toward, tone === "dark" ? spec.lean : spec.lean / 3) });
  return {
    skin, theme, tone, frame: THEME_PANEL[theme],
    content: base === "theme" ? themeSheet(theme) : base ? leant() : null,
    accent: accent ? { accent, text: accentText } : null,
  };
}

/** CSS custom properties for a window wearing `skin` in `theme`. Never one of the theme's own names. */
function raw_skinTokens(skin, theme) {
  const p = raw_skinPalette(skin, theme);
  if (!p) return null;
  const { content, accent, tone } = p;
  return {
    ...(accent ? { "--nx-app-accent": accent.accent, "--nx-app-accent-text": accent.text, "--nx-app-accent-soft": rgba(accent.accent, tone === "dark" ? 0.2 : 0.12) } : {}),
    ...(content ? { "--nx-content-bg": content.bg, "--nx-content-raised": content.raised, "--nx-content-text": content.text, "--nx-content-text-2": content.text2, "--nx-content-muted": content.muted } : {}),
    ...(skin === "code" ? Object.fromEntries(Object.entries(ANSI[tone]).map(([name, value]) => [`--nx-ansi-${name.replace(/[A-Z]/g, c => `-${c.toLowerCase()}`)}`, value])) : {}),
  };
}

export const skinFor = desc => checkedProofsEModel("appskin.skinFor", [desc], raw_skinFor(desc));
export const skinPalette = (skin, theme) => checkedProofsEModel("appskin.skinPalette", [skin, theme], raw_skinPalette(skin, theme));
export const skinTokens = (skin, theme) => checkedProofsEModel("appskin.skinTokens", [skin, theme], raw_skinTokens(skin, theme));

// Every skin in every theme, checked once (the contracts measure contrast): the proofs-e-models runner calls this;
// the shell calls skinTokens per window and caches it.
export function allSkins() {
  return SKINS.flatMap(skin => THEME_IDS.map(theme => ({ skin, theme, palette: skinPalette(skin, theme), tokens: skinTokens(skin, theme) })));
}

const cache = new Map();
/** skinTokens, computed (and checked) once per skin and theme. */
export function cachedSkinTokens(skin, theme) {
  if (!skin) return null;
  const key = `${skin}|${theme}`;
  if (!cache.has(key)) cache.set(key, skinTokens(skin, THEME_IDS.includes(theme) ? theme : "dark"));
  return cache.get(key);
}
