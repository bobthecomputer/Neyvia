// Launcher search (07 §R7.4): one ranked list across apps, actions, projects
// and chats. Pure, so the ranking can be tested without a browser.

import { checkNewChat, checkLauncher } from "./nxProofsEShellContracts.js";
import { folderWords } from "./nxFolderWords.js";
const HARNESSES = [
  { app: "codex", words: ["codex"] },
  { app: "claude-code", words: ["claude code", "claude"] },
  { app: "neyvia", words: ["neyvia"] },
  { app: "opencode", words: ["opencode", "open code"] },
];
// Every harness with a write adapter can start a chat (OpenCode joined with plan 15 T9).
export const STARTABLE = new Set(["codex", "claude-code", "neyvia", "opencode"]);

// The launcher's groups say what you came to do. The registry keeps its own suites (an app's id and suite never change
// here). `called`: the name the lessons use for the group; typed in the box, it finds the group's apps (nxSwitcherModel).
const GROUPS = [
  { id: "documents", suites: ["documents", "studio"], name: "Write and make", apps: ["notes", "files", "pdf", "image-studio", "scroll-generator", "mobile-studio"] },
  { id: "game-dev", name: "Make a game", called: "Game Studio", apps: ["unity", "roblox", "godot", "3d-studio", "asset-checks"] },
  { id: "lab", name: "Check and improve", apps: ["decompile", "security", "hill-climb", "awareness", "jbheaven"] },
];
/** The apps offered: one with no screen yet, one whose screen is another app's, and an owner-only one this PC does not have (`owned`) stay out. */
export const offeredApps = (suites, owned = []) => suites.map(suite => ({ ...suite,
  apps: suite.apps.filter(app => app.status !== "coming" && app.listed !== false && (!app.ownerOnly || owned.includes(app.id))) })).filter(suite => suite.apps.length);

/** Apps by what a person wants to do; each keeps the `suite` it opens with, and an app nobody placed stays with its suite. `own`: the shell's own apps a group also lists. */
export function launcherGroups(suites, own = []) {
  const placed = new Set(GROUPS.flatMap(group => group.apps));
  const apps = new Map([...own.map(app => [app.id, app]), ...suites.flatMap(suite => suite.apps.map(app => [app.id, { ...app, suite: suite.id }]))]);
  const of = group => group.suites || [group.id];
  const known = new Set(GROUPS.flatMap(of));
  const said = (group, app) => (group.called ? { ...app, called: group.called } : app);
  return [...GROUPS.map(group => ({ ...group, apps: [...group.apps.map(id => apps.get(id)), ...suites.filter(suite => of(group).includes(suite.id)).flatMap(suite => suite.apps).filter(app => !placed.has(app.id)).map(app => apps.get(app.id))].filter(Boolean).map(app => said(group, app)) })),
    ...suites.filter(suite => !known.has(suite.id)).map(suite => ({ ...suite, apps: suite.apps.filter(app => !placed.has(app.id)).map(app => apps.get(app.id)) }))].filter(group => group.apps.length);
}

/** Score how well `query` matches `text`: 0 = no match, higher is better. */
export function score(text, query) {
  const hay = String(text || "").toLowerCase();
  const needle = query.trim().toLowerCase();
  if (!needle) return 0;
  if (hay === needle) return 100;
  if (hay.startsWith(needle)) return 80;
  if (new RegExp(`\\b${needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(hay)) return 60;
  if (hay.includes(needle)) return 40;
  // Loose letter-by-letter matching only for short single words ("pdfv", "hcl").
  if (/\s/.test(needle) || needle.length > 10) return 0;
  let at = 0;
  for (const char of needle) {
    at = hay.indexOf(char, at);
    if (at < 0) return 0;
    at += 1;
  }
  return 15;
}

/** "new codex chat in dictation" -> { app: "codex", project: "dictation" } */
export function parseNewChat(query) {
  return checkNewChat(query, parseChatPhrase(query));
}
function parseChatPhrase(query) {
  const match = /^new\s+(.+?)\s+(?:chat|conversation|session)(?:\s+in\s+(.+))?$/i.exec(query.trim());
  if (!match) return null;
  const said = match[1].toLowerCase();
  const harness = HARNESSES.find(entry => entry.words.some(word => said === word || said.startsWith(word)));
  if (!harness) return null;
  return { app: harness.app, project: (match[2] || "").trim() || null };
}

/**
 * Build ranked results. `sources` = { suites, actions, projects, chats };
 * each result is { key, group, title, subtitle, disabled?, run } with `run`
 * left to the caller via `payload`.
 */
export function searchLauncher(query, { suites = [], actions = [], projects = [], chats = [] }, limit = 24) {
  return checkLauncher(query, { suites, actions, projects, chats }, limit, collectLauncherResults(query, { suites, actions, projects, chats }, limit));
}
function collectLauncherResults(query, { suites, actions, projects, chats }, limit) {
  const q = query.trim();
  if (!q) return [];
  const results = [];
  const add = (group, key, title, subtitle, value, extra = {}) => { if (value > 0) results.push({ group, key, title, subtitle, rank: value, ...extra }); };

  const wanted = parseNewChat(q);
  if (wanted) {
    const project = wanted.project ? projects.map(entry => ({ entry, value: score(entry.name, wanted.project) })).sort((a, b) => b.value - a.value)[0] : null;
    const folder = project?.value ? project.entry : null;
    const startable = STARTABLE.has(wanted.app);
    results.push({
      group: "Actions", key: `new:${wanted.app}:${folder?.path || ""}`, rank: 200,
      title: `New ${labelOf(wanted.app)} chat${folder ? ` in ${folder.name}` : ""}`,
      subtitle: !startable ? `${labelOf(wanted.app)} chats can't be started from Neyvia yet` : wanted.project && !folder ? `No project matches “${wanted.project}”` : "Opens the composer ready to type",
      disabled: !startable, payload: { type: "new-chat", app: wanted.app, folder },
    });
  }
  for (const suite of suites) {
    const suiteScore = score(suite.name, q);  // the +5 favours a matching suite over its apps; it must not list unmatched suites
    add("Apps", `suite:${suite.id}`, suite.name, suite.description, suiteScore > 0 ? suiteScore + 5 : 0, { payload: { type: "suite", suite: suite.id } });
    for (const app of suite.apps) {
      const value = Math.max(score(app.name, q), score(`${suite.name} ${app.name}`, q) - 5, score(app.description, q) - 20);
      add("Apps", `app:${app.id}`, app.name, app.status !== "coming" ? suite.name : `${suite.name} · Coming`, value,
        { disabled: app.status === "coming", payload: { type: "app", app: app.id, suite: suite.id } });
    }
  }
  for (const action of actions) {
    if (action.destructive) continue;  // listed after everything else by leavingResults, never cut by the limit
    add("Actions", `action:${action.id}`, action.title, action.subtitle || "", actionScore(action, q), { payload: { type: "action", id: action.id } });
  }
  for (const project of projects) {
    add("Projects", `project:${project.name}`, folderWords(project.name), project.path || "Project", score(project.name, q), { payload: { type: "project", project } });
  }
  for (const chat of chats) {
    add("Chats", `chat:${chat.id}`, chat.title || "Untitled chat", folderWords(chat.project, chat.path), Math.max(score(chat.title, q), score(chat.project, q) - 25), { payload: { type: "chat", id: chat.id } });
  }
  const order = ["Actions", "Apps", "Projects", "Chats"];
  return results
    .sort((a, b) => (b.rank - a.rank) || (a.disabled ? 1 : 0) - (b.disabled ? 1 : 0) || order.indexOf(a.group) - order.indexOf(b.group))
    .slice(0, limit);
}

const actionScore = (action, q) => Math.max(score(action.title, q), ...(action.keywords || []).map(word => score(word, q) - 10));
/** Destructive actions that match (Sign out): never ranked among the rest ("browser" found Sign out third), always
 *  listed last under their own heading, so typing "sign out" still finds it however many chats match. */
export function leavingResults(query, actions = []) {
  const q = query.trim();
  if (!q) return [];
  return actions.filter(action => action.destructive && actionScore(action, q) > 0).map(action => ({
    group: "Leave", key: `action:${action.id}`, title: action.title, subtitle: action.subtitle || "", rank: actionScore(action, q),
    destructive: true, payload: { type: "action", id: action.id },
  }));
}

function labelOf(app) {
  return { codex: "Codex", "claude-code": "Claude Code", neyvia: "Neyvia", opencode: "OpenCode" }[app] || app;
}
