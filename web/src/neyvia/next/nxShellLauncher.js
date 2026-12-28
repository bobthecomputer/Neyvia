import { BUILTIN_SCENES } from "./nxLayoutModel.js";
import { THEMES, THEME_LABELS, THEME_SCHEME, getOs, os } from "./nxOsStore.js";
import { windowAt } from "./nxPlacementModel.js";
import { placeSession } from "./nxSidebarModel.js";
import { keys } from "./nxMachine.js";
import { signOutHere } from "./nxApi.js";
import { canSignOutHere } from "./nxOwner.js";
import { startVoiceCommand } from "./NxVoice.jsx";
import { openFromUi } from "./nxOutputsApi.js";
import { TOOL_SUITES, openImageStudio, openTool } from "./NxToolScreens.jsx";
import { openSetting } from "./nxSettingsOpen.js";

// What the switcher (Ctrl K) offers besides apps and chats, and what each
// action does. Pure lists from the shell's state; NxShell keeps only routing.

const TOOL_LAUNCH = [
  ["app-factory", "App Factory", "Describe an app, build a draft, try it", ["app factory", "create app", "build app", "factory", "native", "desktop app"]],
  ["preview", "App preview", "Try App Factory builds and review their look", ["app preview", "preview app", "taste", "test app"]],
  ["harnesses", "Harnesses", "Give a task to one agent program, such as Claude Code or Codex, or compare them", ["harness", "harnesses", "batch", "prompt batches", "compare", "benchmark", "profiles", "instructions", "provider sign in"]],
  ["ios-studio", "iOS Studio", "Build, preview and package iPhone and iPad apps", ["ios", "iphone", "ipad", "xcode", "mac builder"]],
  ["lab", "Lab", "Experiments, benchmarks, security, authored tools, MCP", ["lab", "experiments", "benchmarks", "adapters", "computer use proof"]],
  ["library", "Library", "Skills and capability packs, readiness and domain packs", ["library", "capabilities", "packs", "tool suite", "domain"]],
  ["notebook", "Notebook", "Sources, research and saved artifacts", ["notebook", "research", "sources", "documents"]],
  ["marketplace", "Apps and mods", "Apps and mods: add, switch on or off, update, roll back", ["marketplace", "market", "apps and mods", "mods", "install", "packages", "apps store", "modules", "installed programs"]],
  ["office-suite", "Office tools", "Convert and render documents with Craft office and Pandoc", ["office", "wordcraft", "pandoc", "convert", "docx"]],
  ["personal-mesh", "Phones and Folder Sync", "Trusted devices, Nearby Send and folders kept in sync", ["other pcs", "personal mesh", "mesh", "nearby", "nearby send", "folder sync", "trust", "devices", "phone"]],
  ["security", "Security", "Runtime audit, scope checks, purple-team plan", ["security", "audit", "threat model", "red team", "purple team"]],
  ["mcp-broker", "MCP servers", "Search, describe and call brokered MCP tools", ["mcp", "broker", "servers", "tools"]],
  ["lumaforge", "LumaForge", "Adjust and export images", ["lumaforge", "image edit", "adjust"]],
  ["frameweave", "FrameWeave", "Preview video and mark in and out", ["frameweave", "video", "clip"]],
  ["citecraft", "CiteCraft", "Sources, claims and research notes", ["citecraft", "citations", "claims", "research"]],
  ["aegis-range", "Aegis Range", "Security findings with severity", ["aegis", "findings", "security range"]],
  ["cueledger", "CueLedger", "Audio waveform and timestamped cues", ["cueledger", "audio", "cues", "waveform"]],
];
// Tool screens the backend's app.open already knows; the rest open locally.
const NAVIGABLE = new Set(["app-factory", "preview", "harnesses", "ios-studio", "lab", "library", "notebook", "lumaforge", "frameweave", "citecraft", "aegis-range", "cueledger"]);

const DENSITY_ACTIONS = [["calm", "Just the chat"], ["workshop", "Chat and panels"], ["grove", "Everything"]];

/** One entry per project folder, pointing at its latest chat. */
export function launcherProjects(rows) {
  const found = new Map();
  for (const row of rows) {
    if (row.archived) continue;
    const place = placeSession(row);
    if (place.group !== "project" || !place.path) continue;
    const key = place.project.toLowerCase();
    const known = found.get(key);
    if (!known || String(row.updated_at || "") > known.updated) found.set(key, { name: place.project, path: place.path, latest: row.id, updated: String(row.updated_at || "") });
  }
  return [...found.values()];
}

const COMMAND = /^(?:new-chat|previous-chat|apply-update|arrange|float|tidy|sidebar|voice|close-stage|sign-out)$|^(?:scene|theme|density|place):/;
const APP_SCREENS = { browser: "browser", "3d-studio": "3d-studio", laya: "laya", memory: "memory", "tool-friction": "tool-friction", "agent-view": "agent-view" };
/** Every entry says what it is for the switcher: a screen, an app, or something it does. */
export const launcherActions = state => listActions(state).map(action => ({ ...action, kind: COMMAND.test(action.id) ? "Action" : action.id.startsWith("tool-app:") || APP_SCREENS[action.id] ? "App" : "Screen", ...(APP_SCREENS[action.id] ? { app: APP_SCREENS[action.id] } : {}) }));
function listActions({ density, theme, arranging, scenes, sidebarHidden, stage, chatId, floating, hasPrevious }) {
  return [
    { id: "home", title: "Home", subtitle: "What needs you, what is working, and a new chat", keywords: ["start", "overview", "today", "needs you"] },
    { id: "new-chat", title: "New chat", keywords: ["start", "compose"] },
    { id: "memory", title: "Memory", subtitle: "What Neyvia remembers in this project", keywords: ["memory", "remember", "recall", "forget", "preferences"] },
    ...(hasPrevious ? [{ id: "previous-chat", title: "Back to the previous conversation", subtitle: `${keys("Ctrl K")}, then Enter`, keywords: ["switch", "recent", "layer", "last"] }] : []),
    { id: "builder", title: "Projects", subtitle: "Every folder you work in, its chats and its teams", keywords: ["builder", "dashboard", "projects", "overview", "board", "today", "next"] },
    { id: "nightshift", title: "A list for while you're away", subtitle: "Write down what's next; it's done in order and you read the results when you're back", keywords: ["work on its own", "autonomous", "on its own", "night shift", "waiting", "away", "night", "overnight", "tasks", "board", "TASKS.md", "prerequisites", "budget", "morning", "later", "queue"] },
    { id: "agent-view", title: "Watch agent screens", subtitle: "Agents working on their own screens: watch, steer them, catch up with a time-lapse", keywords: ["agents at work", "agents", "watch", "live", "computer use", "screen", "time-lapse", "timelapse", "replay", "steer", "feedback", "browser agent"] },
    { id: "missions", title: "Several agents, one goal", subtitle: "Say the goal; they split it, work at the same time and check each other", keywords: ["work on its own", "missions", "mission", "orchestration", "orchestrate", "autopilot", "agents", "tasks", "plan", "team", "document", "budget", "conductor", "goal", "planner", "verifier", "task tree", "parallel branches", "parallel", "branches", "worktrees", "worktree", "merge", "conflict", "main agent", "tracks"] },
    { id: "onboarding", title: "Setup", subtitle: "Downloads, the Claude Code mod, Codex skills and connections", keywords: ["setup", "set up", "onboarding", "first run", "interests", "settings", "welcome", "install", "packs", "runtimes", "agents"] },
    { id: "unique", title: "What makes Neyvia different", subtitle: "The things a plain chat does not do, and what unlocks each", keywords: ["help", "different", "unique", "what is neyvia", "features", "laya", "manuals", "mod", "skills", "new", "learn"] },
    { id: "starters", title: "File starters", subtitle: "Start a packing list, a birthday card or a week of dinners", keywords: ["first", "start", "packing", "birthday", "dinners", "example", "help"] },
    { id: "guide", title: "Quick guide", subtitle: "Plan a weekend in five swipes", keywords: ["guide", "manual", "book", "read", "what is neyvia", "help", "learn", "handbook", "intro", "how to", "tutorial", "interactive guide"] },
    { id: "full-tour", title: "The full tour", subtitle: "Every chapter, with examples of the current screens", keywords: ["help", "tour", "tutorial", "video", "chapters", "watch"] },
    { id: "usage", setting: "usage", title: "Usage", subtitle: "Plan windows, tokens by day and model, estimated API cost", keywords: ["usage", "tokens", "cost", "price", "spend", "limits", "plan", "quota", "analytics", "cache", "budget", "api"] },
    { id: "agents", title: "Activity", subtitle: "Every chat and run, newest first: what each did in plain words, unread results, what stopped moving, Stop or Remove", keywords: ["activity", "task history", "history", "timeline", "progress", "recent", "unread", "while I was away", "what finished", "every agent", "agents overview", "running", "what's running", "whats running", "status", "working", "stuck", "is it working", "agents", "overview", "tree", "delegation", "subagents", "needs you", "autopilot", "timers"] },
    { id: "switched-on", title: "Everything that's switched on", subtitle: "Speech engine, LAYA, scheduled follow-ups, shared apps, work on its own, Local-only…: what each does, and one click to turn it off", keywords: ["switched on", "turn off", "on", "off", "background", "services", "stop", "disable", "running in the background", "scheduled", "reminders", "manage", "remove"] },
    { id: "sessions", title: "Watch together", subtitle: "Every running session in one grid, with live transcripts and actions", keywords: ["sessions", "side by side", "grid", "running sessions", "transcripts", "watch"] },
    { id: "connections", setting: "connections", title: "Connections", subtitle: "Every agent, key and local model: sign in, test, connect in one click", keywords: ["connections", "connect", "connected", "sign in", "login", "log in", "keys", "api keys", "accounts", "harnesses", "providers", "test", "kimi", "gptme", "local models"] },
    { id: "runtime", setting: "agents-connected", title: "Agent apps on this PC", subtitle: "Codex, Claude Code, OpenCode and more: which are installed, their version, models and limits", keywords: ["runtime", "runtimes", "harness", "harnesses", "codex", "claude", "opencode", "models", "permissions", "ceiling", "cli", "agents", "installed", "version"] },
    { id: "preview", title: "Preview: apps agents are using", subtitle: "Watch an agent drive an app and use it with it", keywords: ["preview", "computer use", "watch", "live", "app", "drive", "desktop", "take over", "test", "window", "cua"] },
    { id: "remote-use", title: "Use an app on another PC", subtitle: "Live, with a one-use code from that PC", keywords: ["other pcs", "remote", "remote control", "other pc", "another pc", "control", "zen", "chatgpt", "tailscale", "connect", "screen"] },
    { id: "remote-share", title: "Let another PC use an app here", subtitle: "Pick the windows and the time; Stop now anytime", keywords: ["other pcs", "remote", "remote control", "share", "share screen", "allow", "other pc", "another pc", "stop", "kill switch"] },
    { id: "browser", title: "Browser", subtitle: "Your tabs and agents' tabs: spaces, split view, reader mode, peek", keywords: ["browser", "web", "internet", "tabs", "url", "website", "search", "arc", "spaces", "split", "reader", "peek", "obscura", "agent tabs", "history", "downloads"] },
    { id: "3d-studio", title: "3D Studio", subtitle: "The browser 3D scene editor: side panel, full screen or a bubble", keywords: ["3d", "three d", "scene", "babylon", "mesh", "model", "studio", "webgl", "game"] },
    { id: "tool-friction", title: "How tools feel", subtitle: "Which tools agents found confusing, slow, missing or misleading, and what they asked for", keywords: ["tools", "tool friction", "friction", "feelings", "felt", "confusing", "slow", "misleading", "missing", "descriptions", "agents", "feedback", "board"] },
    { id: "laya", title: "What LAYA checked", subtitle: "LAYA is the small model on this PC that judges results and steers the browser: its answers, as a window", keywords: ["laya activity", "laya", "local model", "small model", "decisions", "tokens saved", "computer use"] },
    { id: "idea-atlas", title: "Idea Atlas", subtitle: "Questions your agents looked into, and what they advise", keywords: ["idea atlas", "ideas", "idea", "atlas", "advice", "brief", "ways forward", "brainstorm"] },
    { id: "outputs", title: "Outputs", subtitle: "Every file, change, image, report and receipt agents made", keywords: ["outputs", "artifacts", "results", "files", "images", "reports", "receipts", "diffs", "changes", "gallery", "published"] },
    // Screens brought over from the tool view (NxToolScreens), with the same controls and backend.
    ...TOOL_LAUNCH.map(([app, title, subtitle, keywords]) => ({ id: `tool-app:${app}`, title, subtitle, keywords })),
    { id: "terminal", title: "Terminal", subtitle: "A shell in this chat's folder", keywords: ["terminal", "shell", "console", "powershell", "command", "cmd", "prompt"] },
    { id: "accounts", setting: "account", title: "Accounts", subtitle: "Your password and devices; people on this PC", keywords: ["account", "accounts", "users", "people", "password", "profile", "devices", "signed in", "members", "sign out", "logout"] },
    // Destructive actions rank below every other match (nxLauncherModel): "browser" found Sign out third.
    ...(canSignOutHere() ? [{ id: "sign-out", title: "Sign out of this browser", destructive: true, keywords: ["sign out", "log out", "logout", "leave"] }] : []),
    { id: "apply-update", setting: "updates", title: "Apply update", subtitle: "Put what you and your agents changed on this PC into the running Neyvia", keywords: ["update", "updates", "apply", "apply update", "upgrade", "new version", "release", "install update", "what's new", "whats new", "changes not live"] },
    { id: "arrange", title: arranging ? "Finish arranging" : "Arrange the layout", subtitle: "Move and resize regions, arrange the home widgets", keywords: ["move", "resize", "customize", "widgets", "dashboard", "layout", "rearrange", "drag", "dock"] },
    ...Object.entries({ ...BUILTIN_SCENES, ...scenes }).map(([id, scene]) => ({ id: `scene:${id}`, title: `Scene: ${scene.label}`, subtitle: scene.hint || "Saved scene", keywords: ["scene", "mode", "layout", "preset", scene.label] })),
    ...(chatId ? [{ id: "replay", title: "Replay this chat, fast", subtitle: "Everything that happened, at up to 60×", keywords: ["replay", "playback", "history", "timeline", "rewind", "watch", "accelerated"] }] : []),
    ...(chatId ? [{ id: "float", title: floating ? "Bring this chat back from its bubble" : "Float this chat as a bubble", subtitle: "Keep an eye on it from anywhere", keywords: ["float", "bubble", "window", "pip", "pin", "watch"] }] : []),
    ...THEMES.map(id => ({ id: `theme:${id}`, title: `Theme: ${THEME_LABELS[id]}`, subtitle: id === theme ? "Current" : "", keywords: ["colour", "color", THEME_SCHEME[id], "appearance", id] })),
    ...DENSITY_ACTIONS.map(([level, label]) => ({ id: `density:${level}`, title: `Layout: ${label}`, subtitle: level === density ? "Current" : "", keywords: [label, level, "layout", "density"] })),
    { id: "tidy", setting: "cleanup", title: "Archive old chats", subtitle: "See which ones first, then confirm", keywords: ["cleanup", "archive", "clean", "tidy", "sidebar", "stale"] },
    { id: "look", setting: "fonts", title: "Look", subtitle: "Theme, typeface, text size and background", keywords: ["look", "appearance", "font", "typeface", "text size", "bigger text", "background", "wallpaper", "picture", "colour", "color", "theme", "dark", "light"] },
    { id: "settings", title: "Settings", subtitle: "Look, voice, accounts, local-only and updates; search finds every setting", keywords: ["settings", "preferences", "options", "search settings", "voice", "dictation", "accounts", "updates", "cleanup", "automatic", "archive", "theme", "density", "initiative", "night shift", "budget", "local-only", "offline", "privacy", "internet", "setup"] },
    { id: "sidebar", title: sidebarHidden ? "Show the sidebar" : "Hide the sidebar", keywords: ["sidebar"] },
    { id: "help", title: "Keyboard and voice", subtitle: `Every shortcut and every voice command (${keys("Ctrl /")})`, keywords: ["keyboard", "shortcuts", "keys", "hotkeys", "voice", "commands", "accessibility", "help", "what can i say"] },
    { id: "voice", title: "Say a command", subtitle: `Hold ${keys("Ctrl Alt Space", { control: true })}, talk, release`, keywords: ["voice", "speak", "talk", "say", "command", "microphone", "mic", "hands free", "accessibility"] },
    ...(stage ? [{ id: "close-stage", title: "Close the open app", keywords: ["close", "undock"] }] : []),
    // Placement of the app beside the chat (every window also has these as buttons and Alt+Shift+arrows).
    ...(stage ? [
      { id: "place:side", title: "Move the open app to the side panel", keywords: ["side", "panel", "dock", "move", "placement", "split"] },
      { id: "place:full", title: "Open app full screen", keywords: ["full screen", "fullscreen", "maximize", "placement"] },
      { id: "place:bubble", title: "Collapse the open app to a bubble", keywords: ["bubble", "minimize", "float", "pip", "placement"] },
    ] : []),
  ];
}

/** Run an interface action. Returns false for the ones that need the shell (chats, tidy). */
export function runInterfaceAction(id, { chatId, floating } = {}) {
  if (id.startsWith("density:")) os.setDensity(id.slice(8));
  else if (id.startsWith("theme:")) os.setTheme(id.slice(6));
  else if (id.startsWith("scene:")) os.scene(id.slice(6));
  else if (id === "arrange") os.arrange();
  else if (id === "builder") os.showPane("builder", "");
  else if (id === "agent-view") os.openApp("agent-view", "", null);
  else if (id === "work") os.showPane("mission", "");
  else if (id === "missions") os.showPane("mission", "together");
  else if (id === "plan") os.showPane("mission", "plan");
  else if (id === "nightshift") os.showPane("mission", "nightshift");
  else if (id === "conductor") os.showPane("mission", "conductor");
  else if (id === "parallel") os.showPane("parallel", "");
  else if (id === "accounts") os.showPane("accounts", "");
  else if (id === "runtime" || id === "connections") os.showPane("runtime", "");  // Connections is the top of the Runtimes pane
  else if (id === "usage") os.showPane("usage", "");
  else if (id === "agents" || id === "switched-on") os.showPane("agents", id === "switched-on" ? "Switched on" : "");
  else if (id === "sessions") os.showPane("sessions", "");
  else if (id === "terminal") os.showPane("terminal", "");
  else if (id === "preview") os.showPane("preview", "");
  else if (id === "remote-use") os.showPane("preview", "remote:use");
  else if (id === "remote-share") os.showPane("preview", "remote:host");
  else if (id === "browser") os.openApp("browser", "", null);
  else if (id === "3d-studio") os.openApp("3d-studio", "studio", null);
  else if (id === "laya") os.openApp("laya", "", null);
  else if (id === "memory") os.openApp("memory", "", null);
  else if (id === "idea-atlas") os.openApp("idea-atlas", "", null);
  else if (id === "tool-friction") os.openApp("tool-friction", "", null);
  else if (id.startsWith("app:")) os.openApp(id.slice(4), "", null);  // an app by id (What's running opens Mobile Studio this way)
  else if (id.startsWith("place:")) {
    const win = windowAt(getOs().windows, "main");
    if (win) os.placeWindow(win.id, id.slice(6));
  }
  else if (id === "outputs") void openFromUi("outputs", { local: () => os.showPane("outputs", "") });
  else if (id.startsWith("tool-app:")) {
    const app = id.slice(9);
    if (app === "image-studio") openImageStudio();
    else if (NAVIGABLE.has(app)) void openFromUi(app, { suite: TOOL_SUITES[app], local: () => openTool(app) }); else openTool(app);
  }
  else if (id === "onboarding") os.openOnboarding("welcome");
  else if (id === "settings") os.showPane("settings", "");
  else if (id === "look") os.showPane("settings", "look");
  else if (id === "tidy") os.showPane("settings", "tidy");
  else if (id === "starters") os.openOnboarding("done", "starters");
  else if (id === "guide") os.openGuide();
  else if (id === "full-tour") os.openOnboarding("unique", "tour");
  else if (id === "unique") os.openOnboarding("unique", "unique");
  else if (id === "sign-out" && canSignOutHere()) void signOutHere().catch(error => os.notify({ level: "error", message: error.message }));
  else if (id === "apply-update") openSetting("updates");
  else if (id === "float" && chatId) (floating ? os.unfloat : os.float)(chatId);
  else if (id === "task-history") os.showPane("task-history", "");
  else if (id === "replay" && chatId) os.showPane("replay", chatId);
  else if (id === "sidebar") os.toggleSidebar();
  else if (id === "close-stage") os.closeStage();
  else if (id === "help") os.setHelp(true);
  else if (id === "voice") startVoiceCommand();
  else return false;
  return true;
}
