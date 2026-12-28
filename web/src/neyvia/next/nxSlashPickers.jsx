// Every slash picker and the slash commands that open a screen. Look pickers (theme, layout, typeface, text size,
// background, follow the sun, ambient light, motion) work from any chat box and save exactly like Settings > Look;
// chat pickers (model, effort, access) change only the chat they are typed in, like its run settings. The "/" menu
// lists each picker by its first word; NxSlashPicker.jsx draws the row.
import {
  Activity, Brain, ChartColumn, Cpu, FolderOpen, Gauge, Globe, History, Image, Keyboard, LayoutGrid, Lightbulb, Mic, Archive,
  Palette, PanelLeft, PictureInPicture2, Plug, Plus, Settings, ShieldCheck, SquareTerminal, SunMoon, Type, Users, ZoomIn, Compass,
} from "lucide-react";
import { DENSITIES, THEME_TO_SETTINGS, getOs, os, useOs } from "./nxOsStore.js";
import { FONTS, PRESETS, SWATCHES, TEXT_SIZES, normalizeLook } from "./nxLookModel.js";
import { THEME_DAYPAIR, THEME_INK, THEME_LABELS, THEME_REGISTRY, canFollowSun } from "./nxThemeRegistry.js";
import { keys } from "./nxMachine.js";
import { saveSettings } from "./nxSettingsApi.js";
import { effortLabel, modelChoices } from "./nxSlashPickerModel.js";
import { Mini, twinOf } from "./NxThemePicker.jsx";
import { runInterfaceAction } from "./nxShellLauncher.js";

const DENSITY_LABELS = { calm: "Just the chat", workshop: "Chat and panels", grove: "Everything" };
const DENSITY_NOTES = { calm: "Panels stay closed", workshop: "Panels stand beside the chat", grove: "Everything at once, with the activity rail" };

function ThemeArt({ theme }) {
  const twin = twinOf(theme);
  return (
    <span className="nx-themepick-art" style={{ background: theme.ink.bg, color: theme.ink.text }}>
      <Mini theme={theme} />
      {twin ? <span className="nx-themepick-half" style={{ background: twin.ink.bg, color: twin.ink.text }}><Mini theme={twin} /></span> : null}
    </span>
  );
}

/** Save a Settings patch; a refusal puts the saved settings back and goes on to the row, which says why. */
async function saveOrRestore(patch) {
  try { await saveSettings(patch); }
  catch (failure) { const prefs = getOs().prefs; if (prefs) os.setPrefs(prefs); throw failure; }
}
async function saveLook() {
  try { await saveSettings({ look: getOs().look }); }
  catch (failure) { const saved = getOs().prefs?.settings?.look; if (saved) os.setLook(saved); throw failure; }
}
function setLook(patch) {
  const current = getOs().look;
  os.setLook(normalizeLook({ ...current, ...patch, background: { ...current.background, ...(patch.background || {}) } }));
}

const backgroundId = bg => (bg.kind === "preset" ? `preset:${bg.preset}` : bg.kind);
function backgroundPatch(id, theme) {
  const bg = getOs().look.background;
  if (id === "theme") return { background: { kind: "theme" } };
  if (id.startsWith("preset:")) return { background: { kind: "preset", preset: id.slice(7) } };
  // nx-raw-colour: the solid swatch falls back to the stored default colour
  if (id === "solid") return { background: { kind: "solid", color: bg.color || SWATCHES[theme]?.[1] || "#13241b" } };
  return { background: { kind: "image" } };
}

/** The look pickers, read from the live store so each row starts on what is in use. */
export function useLookPickers() {
  const theme = useOs(state => state.theme);
  const density = useOs(state => state.density);
  const look = useOs(state => state.look);
  const ambient = useOs(state => state.ambient);
  const motion = useOs(state => state.motion);
  const bg = look.background;
  const pair = THEME_DAYPAIR[theme];
  const presets = PRESETS[theme] || PRESETS.dark;
  return [
    { id: "theme", words: ["theme", "themes", "style", "look", "colors", "colours"], icon: Palette, title: "Theme", menu: "Change the theme",
      hint: "Every theme in a row. Arrows try each on the app, Enter keeps it, Esc puts yours back.", live: true, quiet: true, current: theme,
      options: THEME_REGISTRY.map(entry => ({ id: entry.id, label: entry.label, note: entry.blurb, keys: entry.setting, art: <ThemeArt theme={entry} /> })),
      apply: id => os.setTheme(id), keep: id => saveOrRestore({ theme: THEME_TO_SETTINGS[id] }) },
    { id: "layout", words: ["layout", "density"], icon: LayoutGrid, title: "Layout", menu: "Change the layout",
      hint: "How much sits beside the chat.", live: true, quiet: true, current: density,
      options: DENSITIES.map(id => ({ id, label: DENSITY_LABELS[id] || id, note: DENSITY_NOTES[id] || "" })),
      apply: id => os.setDensity(id), keep: id => saveOrRestore({ density: id }) },
    { id: "font", words: ["font", "fonts", "typeface"], icon: Type, title: "Typeface", menu: "Change the typeface",
      hint: "Every typeface in a row, tried on the app as you move.", live: true, quiet: true, current: look.font,
      options: FONTS.map(font => ({ id: font.id, label: font.label, note: font.hint,
        art: <span className="nx-pick-type" style={{ fontFamily: font.text }}><b style={{ fontFamily: font.display, fontWeight: font.displayWeight, letterSpacing: font.tracking }}>Aa</b><i>Text</i></span> })),
      apply: id => setLook({ font: id }), keep: saveLook },
    { id: "size", words: ["size", "textsize", "zoom"], icon: ZoomIn, title: "Text size", menu: "Change the text size",
      hint: "Small, Medium or Large, for all text in Neyvia.", live: true, quiet: true, current: look.textSize,
      options: TEXT_SIZES.map(size => ({ id: size.id, label: size.label, note: `${Math.round(size.scale * 100)}%`, keys: { s: "smaller", m: "normal", l: "bigger larger" }[size.id] })),
      apply: id => setLook({ textSize: id }), keep: saveLook },
    { id: "background", words: ["background", "bg", "wallpaper"], icon: Image, title: "Background", menu: "Change the background",
      hint: "The theme's own, a preset, a calm colour or your picture.", live: true, quiet: true, current: backgroundId(bg),
      options: [
        { id: "theme", label: "Theme", note: "The theme's own background", art: <i className="nx-pick-swatch" style={{ background: (THEME_INK[theme] || THEME_INK.dark).bg }} /> },
        ...presets.map(entry => ({ id: `preset:${entry.id}`, label: entry.label, note: "A preset that follows the theme", art: <i className="nx-pick-swatch" style={{ background: entry.css }} /> })),
        // nx-raw-colour: the solid swatch falls back to the stored default colour
        { id: "solid", label: "Solid colour", note: "One calm colour (change it in Settings, Look)", art: <i className="nx-pick-swatch" style={{ background: bg.color || SWATCHES[theme]?.[1] || "#13241b" }} /> },
        ...(bg.image ? [{ id: "image", label: "Your picture", note: "The picture you chose in Settings", art: <i className="nx-pick-swatch is-image" /> }] : []),
      ],
      apply: id => setLook(backgroundPatch(id, theme)), keep: saveLook },
    { id: "sun", words: ["sun", "daynight"], icon: SunMoon, title: "Follow the sun", menu: "Follow the sun",
      hint: "Switch between a day and a night theme by your clock.", live: false, current: look.sun?.follow ? "on" : "off",
      unavailable: canFollowSun(theme) ? "" : `${THEME_LABELS[theme]} has no day and night pair. Forest, Morning, Sunset and Paper do: try /theme first.`,
      options: [
        { id: "on", label: "Follow the sun", note: pair?.lamp ? "Paper by day, lamplight after sunset" : `${THEME_LABELS[pair?.day || theme] || ""} by day, ${THEME_LABELS[pair?.night || theme] || ""} by night` },
        { id: "off", label: `Stay on ${THEME_LABELS[theme]}`, note: "The same theme all day" },
      ],
      keep: id => { setLook({ sun: { ...getOs().look.sun, follow: id === "on" } }); return saveLook().then(() => (id === "on" ? "Following the sun" : `Staying on ${THEME_LABELS[theme]}`)); } },
    { id: "ambient", words: ["ambient"], icon: Lightbulb, title: "Ambient light", menu: "Ambient light",
      hint: "Soft light behind the chat that warms up while an agent works.", live: true, quiet: true, current: ambient ? "on" : "off",
      options: [{ id: "on", label: "On", note: "Warms up while an agent works" }, { id: "off", label: "Off", note: "A still background" }],
      apply: id => os.setAmbient(id === "on"), keep: () => {} },
    { id: "motion", words: ["motion", "animations"], icon: Activity, title: "Motion", menu: "Motion",
      hint: "Follow this device, or reduce slides and springs to simple fades.", live: true, quiet: true, current: motion === "reduce" ? "reduce" : "system",
      options: [{ id: "system", label: "Follow this device", note: "Slides and springs, unless this device reduces them" }, { id: "reduce", label: "Reduce", note: "Fades only" }],
      apply: id => os.setMotion(id), keep: () => {} },
  ];
}

/** The chat's own pickers: model, effort and access, from the same values its run settings show. */
export function chatPickers({ appName = "This agent", models = [], model = null, effort = null, modes = [], permission = null, onChange, modelChoice = true, permissionChoice = true, loading = false }) {
  const current = models.find(entry => entry.id === model) || models.find(entry => entry.default) || models[0] || null;
  const levels = current?.efforts || [];
  const access = permission || modes.find(mode => mode.default)?.id || modes[0]?.id || null;
  const later = loading ? "Its choices are still loading; try again in a moment." : "";
  return [
    { id: "model", words: ["model", "models"], icon: Cpu, title: "Model", menu: "Change the model", hint: "This chat's model, from a row. Takes effect from your next message.",
      current: current?.id || null,
      unavailable: !modelChoice ? `${appName} picks its own model here.` : !models.length ? (later || `${appName} has no models to choose from here.`) : "",
      options: modelChoices(models),
      keep: id => {
        const picked = models.find(entry => entry.id === id);
        onChange({ model: id, effort: picked?.efforts?.includes(effort) ? effort : picked?.defaultEffort || null });
        const shown = modelChoices(models).find(entry => entry.id === id);
        return `Model: ${shown?.label || picked?.label || id}${shown?.note && shown.note !== "Its own default model" ? ` (${shown.note})` : ""}, from your next message`;
      } },
    { id: "effort", words: ["effort", "thinking"], icon: Gauge, title: "Effort", menu: "Change the effort", hint: "How hard the model thinks before it answers.",
      current: levels.includes(effort) ? effort : current?.defaultEffort || levels[0] || null,
      unavailable: !modelChoice ? `${appName} picks its own effort here.` : !current ? (later || "Pick a model first: /model.") : levels.length < 2 ? `${current.label || current.id} has one effort level.` : "",
      options: levels.map(level => ({ id: level, label: effortLabel(level), note: level === current?.defaultEffort ? "The model's default" : "" })),
      keep: id => { onChange({ model: current.id, effort: id }); return `Effort: ${effortLabel(id)}, from your next message`; } },
    { id: "access", words: ["access", "permissions", "permission"], icon: ShieldCheck, title: "Access", menu: "Change what it may do", hint: "Read only, ask first, edit files or full access, for this chat.",
      current: access,
      unavailable: !permissionChoice ? `${appName} doesn't take an access choice from here.` : !modes.length ? (later || "No access modes here.") : "",
      options: modes.map(mode => ({ id: mode.id, label: mode.label || mode.id, note: mode.description || "", keys: /full|bypass|danger/i.test(mode.id) ? "full danger" : "",
        confirm: mode.id === "bypassPermissions" ? "Bypass skips every approval in this chat. Press Enter again to switch." : "" })),
      keep: id => { onChange({ permission: id }); return `Access: ${modes.find(mode => mode.id === id)?.label || id}`; } },
  ];
}

/** "/" menu rows that open each picker: picking one types its command so the row opens. */
export function pickerCommands(pickers, setDraftTo, firstRank = 12) {
  return pickers.map((picker, index) => ({
    id: `pick-${picker.id}`, name: picker.words[0], aliases: picker.words.slice(1), icon: picker.icon, rank: firstRank + index,
    label: picker.menu || picker.title, description: picker.hint || "", run: () => setDraftTo(`/${picker.words[0]}`),
  }));
}

/** "/" menu rows that open a screen, the same ones the launcher (Ctrl Space) runs. */
export function screenCommands({ chatId = "", floating = false, firstRank = 30, newChat = true } = {}) {
  const go = id => () => runInterfaceAction(id, { chatId, floating });
  const rows = [
    newChat ? { id: "new", name: "new", aliases: ["newchat", "start", "clear"], icon: Plus, label: "New chat", description: "Start a fresh chat. This one stays in the sidebar.", run: () => window.dispatchEvent(new Event("nx:new-chat")) } : null,
    { id: "settings", name: "settings", aliases: ["preferences", "options", "config"], icon: Settings, label: "Open Settings", description: "Look, voice, accounts, local-only and updates.", run: go("settings") },
    { id: "keys", name: "keys", aliases: ["help", "shortcuts", "keyboard", "hotkeys"], icon: Keyboard, label: "Keyboard and voice", description: `Every shortcut and voice command (${keys("Ctrl /")}).`, run: go("help") },
    { id: "usage", name: "usage", aliases: ["cost", "tokens", "limits"], icon: ChartColumn, label: "Usage", description: "Plan windows, tokens by day and model, estimated cost.", run: go("usage") },
    { id: "agents", name: "agents", aliases: ["activity", "recent", "running", "jobs", "everyone", "unread"], icon: Users, label: "Activity", description: "Every chat and run, newest first: what it did, unread results, Stop.", run: go("agents") },
    { id: "terminal", name: "terminal", aliases: ["shell", "console", "powershell"], icon: SquareTerminal, label: "Terminal", description: "A shell in this chat's folder.", run: go("terminal") },
    { id: "browser", name: "browser", aliases: ["web", "tabs"], icon: Globe, label: "Browser", description: "Your tabs and the agents' tabs.", run: go("browser") },
    { id: "memory", name: "memory", aliases: ["remember", "recall"], icon: Brain, label: "Memory", description: "What Neyvia remembers in this project.", run: go("memory") },
    { id: "outputs", name: "outputs", aliases: ["files", "results", "artifacts"], icon: FolderOpen, label: "Outputs", description: "Every file, change, image and report agents made.", run: go("outputs") },
    chatId ? { id: "replay", name: "replay", aliases: ["rewind", "playback"], icon: History, label: "Replay this chat", description: "Everything that happened here, at up to 60×.", run: go("replay") } : null,
    chatId ? { id: "float", name: "float", aliases: ["bubble", "pip"], icon: PictureInPicture2, label: floating ? "Bring this chat back" : "Float this chat", description: "Keep an eye on it from anywhere as a bubble.", run: go("float") } : null,
    { id: "sidebar", name: "sidebar", aliases: ["side"], icon: PanelLeft, label: "Show or hide the sidebar", description: "More room for the chat, or the chat list back.", run: go("sidebar") },
    { id: "voice", name: "voice", aliases: ["say", "speak", "mic"], icon: Mic, label: "Say a command", description: "Voice control: talk, then release.", run: go("voice") },
    { id: "connections", name: "connections", aliases: ["connect", "login", "signin"], icon: Plug, label: "Connections", description: "Every agent, key and local model: sign in and test.", run: go("connections") },
    { id: "tidy", name: "tidy", aliases: ["cleanup", "archive"], icon: Archive, label: "Archive old chats", description: "See which ones first, then confirm.", run: go("tidy") },
    { id: "tour", name: "guide", aliases: ["tutorial", "tour"], icon: Compass, label: "Interactive guide", description: "Plan a weekend in five swipes.", run: go("tour") },
  ].filter(Boolean);
  return rows.map((row, index) => ({ ...row, rank: firstRank + index }));
}