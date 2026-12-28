import { canFollowSun, hasLight, themeNames } from "./nxThemeRegistry.js";

// Every setting Neyvia has and the one place it lives, so Settings draws its groups from here, its search finds
// anything, and Ctrl+K finds the same things (settingsForSwitcher). Pure data: opening one is nxSettingsOpen.js.
//
//   group    the Settings group that holds it. Basics is what most people change; the rest is one press deeper.
//   card     the section it sits in (#nx-set-sec-<card>), anchor: its control inside that section
//   open     it lives on another screen instead: {pane, target} or {app}
//   keywords plain words a person would type, next to the label's own

export const SETTINGS_GROUPS = [
  { id: "basics", label: "Basics", icon: "sliders", keywords: ["everyday settings", "common settings"] },
  { id: "fonts", label: "Look", icon: "image", keywords: ["fonts and background", "fonts", "background", "appearance", "design", "customise", "customize"] },
  { id: "speech", label: "Speech", icon: "mic", keywords: ["voice", "dictation", "talk", "microphone", "speech to text"] },
  { id: "agents", label: "Agents", icon: "sparkles", keywords: ["agent behaviour", "agent behavior", "ai", "assistant"] },
  { id: "privacy", label: "Privacy", icon: "shield", keywords: ["security", "safe", "permissions"] },
  { id: "notify", label: "Notifications", icon: "bell", keywords: ["notifs", "alerts", "sounds", "pings"] },
  { id: "tidying", label: "Clean-up", icon: "leaf", keywords: ["clean up", "storage", "space", "tidy"] },
  { id: "help", label: "Updates and help", icon: "download", keywords: ["help", "about", "version", "keyboard"] },
  { id: "account", label: "Account", icon: "users", keywords: ["accounts", "name", "password", "people", "profile", "users", "members"], line: true },
  { id: "connections", label: "Connections", icon: "plug", keywords: ["sign in", "login", "log in", "api key", "keys", "provider", "agents", "runtimes", "connect", "harness", "local models"] },
  { id: "usage", label: "Usage", icon: "chart", keywords: ["limits", "cost", "price", "spend", "tokens", "plan", "quota", "credits", "budget", "weekly limit"] },
  { id: "pcs", label: "Other PCs and phones", icon: "devices", keywords: ["phone", "laptop", "remote", "pair", "link"] },
];
export const GROUP_BY_ID = Object.fromEntries(SETTINGS_GROUPS.map(group => [group.id, group]));

// The list on the left: five pages whose names say what is inside. A page with several groups shows them as parts
// to switch between; Basics opens Notifications from its own row. Every group keeps its id, so a pane, a lesson or
// Ctrl+K still opens the exact one.
export const SETTINGS_PAGES = [
  { id: "basics", label: "Basics", icon: "sliders", groups: ["basics", "notify"], parts: false },
  { id: "look", label: "Look and speech", icon: "image", groups: ["fonts", "speech"] },
  // Opens at Usage: how much of the week is left is the thing looked at most here (two presses from the gear).
  { id: "agents", label: "Limits and agents", icon: "chart", groups: ["usage", "agents", "connections"] },
  { id: "account", label: "Account and devices", icon: "users", groups: ["account", "pcs"] },
  { id: "upkeep", label: "Privacy, clean-up and updates", icon: "shield", groups: ["privacy", "tidying", "help"] },
];
export const PAGE_OF_GROUP = Object.fromEntries(SETTINGS_PAGES.flatMap(page => page.groups.map(group => [group, page])));

const rows = [
  // Basics
  { id: "theme", label: "Theme", group: "basics", card: "basics", anchor: '[role=radiogroup][aria-label="Theme"]', icon: "palette",
    keywords: ["colour", "color", "dark", "light", "forest", "morning", "sunset", "night green", "terminal", "paper", "north star", "star", "navy", "ember", "appearance", "look", "skin", "dark mode", "light mode"] },
  { id: "text-size", label: "Text size", group: "fonts", card: "look", anchor: '[aria-label="Text size"]', icon: "text-size",
    keywords: ["font size", "zoom", "bigger", "smaller", "larger", "tiny", "too small", "readable", "accessibility", "scale", "letters"] },
  { id: "new-chat-model", label: "Model for new chats", group: "basics", card: "basics", anchor: "#nx-set-new-model", icon: "sparkles",
    keywords: ["model", "default model", "agent", "claude", "codex", "opus", "sonnet", "gpt", "which model", "effort", "thinking time"] },
  { id: "after-task", label: "When the task works", group: "agents", card: "after-a-task", anchor: "#nx-set-after-task", icon: "compass",
    keywords: ["after", "next", "keep going", "stop", "improve", "polish", "night", "away", "plan", "limit", "autonomous", "long run"] },
  { id: "permissions", label: "What agents may do", group: "privacy", card: "new-chats", anchor: "#nx-set-permissions", icon: "shield",
    keywords: ["permission", "permissions", "access", "full access", "read only", "ask before", "approve", "approval", "danger mode", "edit files", "bypass"] },
  { id: "dictation-shortcut", label: "Hold to talk", group: "speech", card: "voice", anchor: '[aria-label="Hold to talk"]', icon: "mic",
    keywords: ["voice", "dictation", "shortcut", "hotkey", "microphone", "mic", "talk", "speak", "hold to dictate"] },
  { id: "dictation", label: "Speech to text", called: "dictation", group: "speech", card: "voice", anchor: '[aria-label="Speech to text"]', icon: "mic",
    keywords: ["dictation engine", "voice", "speech", "microphone", "mic", "talk", "local", "openai", "codex", "whisper", "transcription", "speak"] },
  { id: "dictation-codex", label: "Check Codex sign-in for dictation", group: "speech", card: "voice", anchor: "#nx-set-voice-check", icon: "mic",
    keywords: ["codex", "sign in", "check again", "dictation"] },

  // Fonts and background
  { id: "background", label: "Background", group: "fonts", card: "look", anchor: '[aria-label="Background"]', icon: "image",
    keywords: ["wallpaper", "picture", "image", "photo", "colour", "color", "dim", "blur"] },
  { id: "typeface", label: "Typeface", group: "fonts", card: "look", anchor: '[aria-label="Typeface"]', icon: "type",
    keywords: ["font", "fonts", "letters", "type"] },
  { id: "follow-sun", label: "Follow the sun", group: "fonts", card: "look", anchor: '[aria-label="Follow the sun"]', icon: "sun-moon",
    keywords: ["day", "night", "automatic theme", "sunrise", "sunset", "into the night", "crossfade"] },
  { id: "motion", label: "Less motion", group: "fonts", card: "look", anchor: '[aria-label="Less motion"]', icon: "motion",
    keywords: ["animation", "animations", "reduce motion", "accessibility", "springs", "slides"] },
  { id: "ambient", label: "Light behind the chat", group: "fonts", card: "look", anchor: '[aria-label="Light behind the chat"]', icon: "light",
    keywords: ["ambient light", "glow", "light", "warm", "agent working"] },
  { id: "matrix-rain", label: "Falling characters", group: "fonts", card: "look", anchor: '[aria-label="Falling characters"]', icon: "rain",
    keywords: ["matrix rain", "terminal", "rain", "margins"] },
  { id: "density", label: "How much shows at once", group: "fonts", card: "layout", anchor: '[aria-label="Density"]', icon: "panels",
    keywords: ["density", "layout", "calm", "workshop", "grove", "panels", "clutter"] },
  { id: "goal-layout", label: "Where the goal and checklist go", group: "fonts", card: "layout", anchor: '[aria-label="Goal and checklist layout"]', icon: "panels",
    keywords: ["goal", "checklist", "layout", "one line"] },
  { id: "agent-screen", label: "When an agent shows its screen", group: "fonts", card: "layout", anchor: '[aria-label="When an agent shows its screen"]', icon: "panels",
    keywords: ["beside", "full screen", "steer", "watch"] },
  { id: "leave-live", label: "When I leave a live chat", group: "fonts", card: "layout", anchor: '[aria-label="When I leave a live chat"]', icon: "panels",
    keywords: ["mini player", "picture in picture"] },

  // Agents
  { id: "chat-folders", label: "When I don't choose a folder", group: "basics", card: "folders", anchor: '[aria-label="When I don\'t choose a folder"]', icon: "panels",
    keywords: ["no folder", "new folder", "best matching folder", "project", "chat", "parent folder"] },
  { id: "initiative", label: "Work they do without being asked", group: "agents", card: "initiative", anchor: '[aria-label="Initiative"]', icon: "sparkles",
    keywords: ["how much agents do on their own", "initiative", "suggest", "act and tell", "silent", "autonomy", "housekeeping", "on their own"] },
  { id: "initiative-project", label: "A different level for one project", group: "agents", card: "initiative", anchor: "#nx-set-project-initiative", icon: "sparkles",
    keywords: ["initiative per project", "project", "folder", "override", "initiative"] },
  { id: "transparency", label: "How much of their work you see", group: "agents", card: "transparency", anchor: '[aria-label="Thinking and actions"]', icon: "eye",
    keywords: ["thinking and actions", "transparency", "reasoning", "thinking", "tool calls", "commands", "show everything", "summaries", "minimal", "detail", "verbose"] },
  { id: "prompts", label: "Instructions agents follow", group: "agents", card: "prompts", icon: "scroll",
    keywords: ["agent instructions", "instructions", "prompt", "persona", "role", "override", "agents.md", "system prompt", "favourite", "favorite", "saved prompts", "red team"] },
  { id: "judge", label: "A second agent checks long work", group: "agents", card: "judge", anchor: '[aria-label="A second agent checks long work"]', icon: "eye",
    keywords: ["trajectory judge", "judge", "trajectory", "side judge", "checkpoint", "contest", "checks", "drifting", "unproven", "frequency"] },
  { id: "model-routing", label: "Ask another model when stuck", group: "agents", card: "routing", anchor: '[aria-label="Allow advice from another model"]', icon: "sparkles",
    keywords: ["model advice", "model routing", "strong model", "planning", "stuck", "effort", "haiku", "opus", "luna", "sol"] },
  { id: "tool-corrections", label: "Mistakes agents learned from", group: "agents", card: "corrections", icon: "sparkles",
    keywords: ["corrections neyvia noticed", "correction ledger", "wrong tool", "not that", "expected", "tool hints", "undo", "learned", "misunderstanding"] },
  { id: "memory", label: "What Neyvia remembers", group: "agents", open: { app: "memory" }, where: "Memory", icon: "brain",
    keywords: ["memory", "remember", "remembers", "memories", "recall", "forget", "forgetting", "corrections", "preferences", "what neyvia knows", "private", "project memory"] },
  { id: "routines", label: "Routines", group: "agents", card: "routines", anchor: "summary", icon: "repeat",
    keywords: ["routine", "workflow", "workflows", "saved steps", "repeat", "recurring", "schedule", "scheduled", "automation", "automate", "stop a routine", "cancel", "run again", "every day", "night shift"] },
  { id: "switched-on", label: "What runs in the background", group: "agents", open: { pane: "agents", target: "Switched on" }, where: "Activity", icon: "power",
    keywords: ["everything that's switched on", "turn off", "switch off", "stop", "disable", "background", "running in the background", "always on", "what's on", "keeps running", "scheduled", "reminders", "follow ups",
      "speech engine", "laya", "sharing", "shared apps", "auto archive", "cli updates", "programs", "kill", "quiet", "battery"] },
  { id: "night-budget", label: "Limits and quiet hours", group: "agents", open: { pane: "mission", target: "limits" }, where: "Work on its own", icon: "moon",
    keywords: ["background work budget", "night shift", "budget", "plan hold", "limits", "tokens", "gpu", "quiet hours", "per night", "overnight", "pause"] },

  // Privacy
  { id: "local-only", label: "Keep everything on this PC", group: "privacy", card: "privacy", anchor: '[role=switch][aria-label="Local-only"]', icon: "shield",
    keywords: ["local-only", "local only", "offline", "privacy", "private", "internet", "network", "block", "cloud", "no internet"] },
  { id: "local-proof", label: "Check that nothing gets out", group: "privacy", card: "privacy", anchor: ".nx-set-check", icon: "shield",
    keywords: ["prove local-only is blocking", "check", "test", "blocked", "prove", "verify", "local-only"] },
  { id: "other-company", label: "Let another company's model read a chat", group: "privacy", card: "privacy", anchor: "#nx-set-other-company", icon: "shield",
    keywords: ["another company", "share", "sharing", "anthropic", "openai", "recap", "recaps", "second check", "privacy", "send chats"] },
  { id: "trusted-folders", label: "Folders that never ask for trust", group: "privacy", card: "without-asking", anchor: "#nx-set-trusted-folders", icon: "shield",
    keywords: ["trust", "trust this folder", "trusted", "workspace", "folder", "away", "stops", "waiting", "permission"] },
  { id: "agent-starts", label: "Agents may start sessions", group: "privacy", card: "without-asking", anchor: "#nx-set-agent-starts", icon: "compass",
    keywords: ["agents", "start", "sessions", "helpers", "pack", "ask each time", "always", "overnight", "overseer"] },
  { id: "away-approvals", label: "Answer permission questions while you're away", group: "privacy", card: "without-asking", anchor: "#nx-set-away-approvals", icon: "compass",
    keywords: ["away", "approve", "approvals", "permission", "waiting", "night", "allow"] },
  { id: "browsing", label: "Websites agents may open", group: "privacy", card: "browsing", anchor: '[aria-label="Agent browsing"]', icon: "compass",
    keywords: ["agent browsing", "browser", "websites", "sites", "web", "allow list", "allowed sites", "follow my intent", "full access", "ask me", "internet", "browse"] },
  { id: "without-asking", label: "Things they may do without asking", group: "privacy", card: "without-asking", anchor: "#nx-set-without-asking", icon: "compass",
    keywords: ["permissions", "standing permissions", "approvals", "ask", "asking", "without asking", "trust", "learned sites", "allowed", "scopes", "maturity"] },
  { id: "passwords", label: "Saved passwords", group: "privacy", card: "browsing", anchor: "#nx-set-passwords", icon: "key",
    keywords: ["passwords", "password", "import passwords", "saved passwords", "sign-ins", "logins", "vault", "profiles", "chrome passwords", "edge passwords", "bitwarden", "1password"] },

  // Notifications
  { id: "notifications", label: "What you are told about", group: "notify", card: "notifications", anchor: '[aria-label="Chats: In Neyvia"]', icon: "bell",
    keywords: ["notifications", "notifs", "bell", "alerts", "sound", "noise", "mute", "quiet", "chime", "desktop", "phone", "push", "ntfy", "notification"] },

  // Clean-up
  { id: "cleanup", label: "Old chats", group: "tidying", card: "cleanup", icon: "leaf",
    keywords: ["chat cleanup", "tidy", "archive", "archive old chats", "fallen leaves", "old chats", "sidebar", "automatic", "put them back", "rules", "delete chats", "hide chats"] },
  { id: "files", label: "Files agents leave behind", group: "tidying", card: "files", icon: "leaf",
    keywords: ["clean up", "cleanup", "disk", "space", "worktrees", "scratch", "temp", "codex logs", "delete", "free space", "c drive", "clutter"] },

  // Updates and help
  { id: "updates", label: "Neyvia's version", group: "help", card: "updates", icon: "download",
    keywords: ["neyvia updates", "update", "upgrade", "version", "release", "install", "preview local changes", "check for updates", "go back", "apply", "apply update", "what's new"] },
  { id: "tool-updates", label: "Update command-line tools", group: "help", card: "tools", anchor: '[aria-label="Global CLI updates"]', icon: "refresh",
    keywords: ["global cli updates", "tool updates", "npm", "command-line", "cli", "auto update", "automatic updates", "global tools"] },
  { id: "setup", label: "Setup, guide and file starters", group: "help", card: "setup", icon: "compass",
    keywords: ["onboarding", "setup", "re-enter setup", "tour", "tutorial", "tutorials", "starters", "packing", "birthday", "dinners", "help", "downloads", "mod", "codex skills", "what makes neyvia different", "welcome", "learn"] },
  { id: "shortcuts", label: "Keyboard shortcuts and voice commands", group: "help", action: "help", icon: "keyboard",
    keywords: ["keys", "hotkeys", "keyboard", "voice commands", "help"] },
  { id: "this-screen", label: "Controls on this screen", group: "help", card: "this-screen", icon: "keyboard",
    keywords: ["controller", "gamepad", "screen reader", "skip links", "device name", "accessibility", "voice commands"] },
  { id: "app-check", label: "Neyvia’s check of itself", group: "help", card: "tools", anchor: "#nx-set-app-check", icon: "shield",
    keywords: ["self check", "app check", "readiness", "health", "broken", "diagnose"] },
  { id: "about", label: "About Neyvia", group: "help", card: "about", icon: "scroll",
    keywords: ["legal", "licence", "license", "credits", "trademarks", "marks", "open source"] },

  // Account
  { id: "accounts", label: "Your name and password", group: "account", card: "you", icon: "users",
    keywords: ["account", "name", "password", "change password", "profile", "sign out", "log out", "logout", "display name"] },
  { id: "signed-in", label: "Where you're signed in", group: "account", card: "devices", icon: "devices",
    keywords: ["sign in", "sign out", "devices", "signed in on", "sessions", "browsers", "log out", "logged in"] },
  { id: "people", label: "Other people on this PC", group: "account", card: "people", icon: "users",
    keywords: ["users", "people", "add someone", "someone else", "guest", "add person", "reset password", "family", "owner"] },

  // Connections, usage and other PCs are whole groups; these are the parts people look for by name.
  { id: "api-keys", label: "API keys", group: "connections", card: "keys", icon: "key",
    keywords: ["api key", "keys", "openrouter", "openai", "anthropic", "minimax", "gemini", "deepseek", "groq", "mistral", "opencode go", "provider key", "pay as you go"] },
  { id: "agents-connected", label: "Connect an agent", group: "connections", card: "agents", icon: "plug",
    keywords: ["claude code", "codex", "chatgpt", "opencode", "gemini", "google", "antigravity", "cursor", "sign in", "install agent", "allowed models", "model limit"] },
  { id: "local-models", label: "Models that run on this PC", group: "connections", card: "keys", anchor: "[data-connection='local-models'] .nx-page-row-main", icon: "plug",
    keywords: ["local models", "local model", "lm studio", "ollama", "offline model", "free model", "own model"] },
  { id: "neyvia-inside", label: "Neyvia inside Claude Code, Codex and others", group: "connections", card: "agents", anchor: "[data-connection='claude-code'] .nx-page-row-main", icon: "plug",
    keywords: ["pack", "plugin", "extension", "terminal", "mcp", "add neyvia", "harness"] },
  { id: "mcp", label: "MCP servers", group: "connections", open: { app: "mcp-broker", suite: "lab" }, where: "MCP servers", icon: "plug",
    keywords: ["mcp", "tools", "servers", "connectors"] },
  { id: "other-pcs", label: "Linked PCs", group: "pcs", card: "other-pcs", icon: "devices",
    keywords: ["pairing", "shared folders", "remote", "remote control", "personal mesh", "devices", "pair", "computers", "other pc", "link"] },
  { id: "phone", label: "Open Neyvia on your phone", group: "pcs", card: "phone", icon: "devices",
    keywords: ["phone", "mobile", "address", "tailscale", "home screen", "ipad", "tablet", "android", "iphone"] },
];

/** `where` is what a search result says under the name: the group, or the screen a setting lives on. */
export const SETTINGS_INDEX = [
  ...SETTINGS_GROUPS.map(group => ({ id: group.id, label: group.label, group: group.id, where: "Settings", icon: group.icon, keywords: group.keywords, whole: true })),
  ...rows.map(entry => ({ ...entry, where: entry.where || GROUP_BY_ID[entry.group].label })),
];
export const SETTINGS_BY_ID = Object.fromEntries(SETTINGS_INDEX.map(entry => [entry.id, entry]));

// Names other screens, saved links and agents use for a place in Settings, and what each one means now.
export const SETTINGS_TARGETS = {
  look: "theme", appearance: "theme", compact: "theme", voice: "dictation-shortcut", night: "night-budget", tidy: "cleanup", disk: "files",
  keyboard: "shortcuts", danger: "permissions", runtime: "connections", runtimes: "connections",
};

/** Read a target: {group, entry}. A group's own name opens the group; anything unknown opens Basics. */
export function readTarget(target) {
  const id = String(target || "");
  const entry = SETTINGS_BY_ID[SETTINGS_TARGETS[id] || id];
  return entry ? { group: entry.group, entry: entry.whole ? null : entry } : { group: "basics", entry: null };
}

const ONLY_WITH = { "follow-sun": canFollowSun, "matrix-rain": id => id === "terminal" };
/**
 * A setting this look has no row for: null when it is there, otherwise what to say. Two settings belong to some themes only:
 * search still names them, says which themes, and leads to Theme. The light behind the chat is left out where nothing shows it.
 */
export function settingAway(entry, { theme, background = "theme" } = {}) {
  if (entry?.id === "ambient") return hasLight(theme) && background === "theme" ? null : { hidden: true, go: background === "theme" ? "theme" : "background", why: background === "theme" ? "Paper has no light behind the chat." : "The background you chose covers the light behind the chat." };
  const fits = ONLY_WITH[entry?.id];
  if (!fits || fits(theme)) return null;
  const names = themeNames(fits);
  return { go: "theme", where: `Works with ${names}`, why: `“${entry.label}” only works with ${names}. Choose ${/ and /.test(names) ? "one of them" : "it"} here first.` };
}

const fold = text => String(text || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9./]+/g, " ").trim();

// Words people type around the thing they want: "turn off the sounds", "how do I make it bigger".
const FILLER = new Set("a an and are be can change choose do does don't find get go how i in is it like make me my neyvia of off on or please put see set setting settings show so switch that the this to turn use want what where which with you your".split(" "));

/** How well one word fits an entry: its label counts most, the start of a word more than its middle. 0 when it doesn't.
 * Its other name (`called`) comes next, before a label that only mentions the word. */
function fit(word, entry) {
  const label = ` ${fold(entry.label)}`;
  const keys = ` ${fold(entry.keywords.join(" "))}`;
  if (label.startsWith(` ${word}`)) return 12;
  if (entry.called === word) return 10;
  if (label.includes(` ${word}`)) return 9;
  if (entry.keywords.some(key => fold(key) === word)) return 8;
  if (keys.includes(` ${word}`)) return 6;
  if (label.includes(word)) return 5;
  if (keys.includes(word)) return 3;
  return fold(entry.where).includes(word) ? 2 : 0;
}

/** Every word that says something must fit; when nothing holds them all, the entries that hold the most of them. */
export function searchSettings(query, index = SETTINGS_INDEX) {
  const typed = fold(query).split(" ").filter(Boolean);
  const meant = typed.filter(word => !FILLER.has(word));
  const words = meant.length ? meant : typed;
  if (!words.length) return [];
  const scored = [];
  for (const entry of index) {
    const fits = words.map(word => fit(word, entry) || (/[^s]s$/.test(word) && word.length > 3 ? fit(word.slice(0, -1), entry) : 0));
    const held = fits.filter(Boolean).length;
    if (held) scored.push({ entry, held, score: fits.reduce((sum, value) => sum + value, 0) + (entry.whole || entry.group === "basics" ? 1 : 0) });
  }
  const most = Math.max(0, ...scored.map(row => row.held));
  return scored.filter(row => row.held === most).sort((a, b) => b.score - a.score || a.entry.label.localeCompare(b.entry.label)).map(row => row.entry);
}

/** For the one switcher (Ctrl+K, nxSwitcherModel): every group and setting as a plain row. Open one with openSetting(id). */
export const settingsForSwitcher = () => SETTINGS_INDEX.map(entry => ({ id: entry.id, name: entry.label, called: entry.called, words: entry.keywords, where: entry.whole ? "" : entry.where, icon: entry.icon }));
