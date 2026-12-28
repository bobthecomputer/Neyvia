// Sidebar grouping and cleanup rules (plan 07 §4). Pure functions over the
// session list, so the tree is the same in every density and easy to test.
//
// Projects are branches, chats are leaves. Chats whose folder is not a real
// project (Codex's dated scratch folders, generated images, temp dirs) go to
// "No folder", sub-grouped into Images / Quick / Other by what the PC read in
// the transcript (sidebar.state): never by title or folder name.

import { endedLabel, needsYou } from "./nxSummaryMeaning.js";
import { checkSidebar } from "./nxProofsEShellContracts.js";
import { liveWork, activityAt } from "./nxLiveWorkModel.js";

// A browser's saved failure is not evidence about a service that just restarted.
// Keep the known facts, but force one fresh observation before counting an error.
export function restoreHistoryObservation(entry) {
  const sidebar = entry?.sidebar;
  if (!sidebar || !(sidebar.readError || sidebar.readPending || sidebar.taskHistory?.incomplete)) return entry;
  return { ...entry, stamp: '', sidebar: { ...sidebar, readError: false, readErrorReason: null, readPending: true } };
}
export const DEFAULT_CLEANUP = { noFolderDays: 7, projectDays: 30, tidyThreshold: 30, autoArchive: false };
const DAY = 24 * 60 * 60 * 1000;

const NO_FOLDER_PATTERNS = [
  /[\\/]\.neyvia[\\/]chats[\\/][0-9a-f]{24}([\\/]|$)/i, // Private homes for project-less chats, not repositories
  /[\\/]documents[\\/]codex[\\/]\d{4}-\d{2}-\d{2}([\\/]|$)/i, // Codex chats started without a project
  /[\\/]\.codex[\\/]generated_images([\\/]|$)/i,
  /[\\/]appdata[\\/]local[\\/]temp([\\/]|$)/i,
  /^[a-z]:[\\/](tmp|temp)([\\/]|$)/i,
  /^\/tmp(\/|$)/,
  /[\\/](scratch|scratchpad|\.sandbox-scratch|sandbox-scratch|scratch-workspaces)([\\/]|$)/i,
  /[\\/]scratch-[^\\/]*$/i,
  // Neyvia's own throwaway workspaces: read-only chat copies, proofs, previews, NAS pulls.
  /[\\/](read_only_workspaces|read-only-chat)([\\/]|$)/i,
  /[\\/]\.agent_control[\\/]/i,
];
// A bare home, Desktop, Downloads or Documents folder is a place, not a project.
const LOOSE_FOLDER = /^([a-z]:[\\/]users[\\/][^\\/]+|\/home\/[^/]+|\/users\/[^/]+)([\\/](desktop|downloads|documents))?[\\/]?$/i;

/** CLI chats (`codex exec`, a Claude Code terminal or `claude -p`) share one branch whatever the app; their folders are often throwaway worktrees. */
export const CLI_BRANCH = "CLI";
export const cliBranch = () => CLI_BRANCH;

export const basename = path => String(path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "";

// A chat can have a useful working folder without belonging to a project.
// Never label it with a private chat home, workspace id or temporary directory.
export function looseFolderName(session) {
  const cwd = String(session.cwd || "");
  if (!cwd || LOOSE_FOLDER.test(cwd) || NO_FOLDER_PATTERNS.some(pattern => pattern.test(cwd))) return "";
  if (/^\/(?:private\/tmp|(?:private\/)?var\/folders)(?:\/|$)/i.test(cwd) || /[\\/]\.(?:neyvia|codex|claude)(?:[\\/]|$)/i.test(cwd)) return "";
  return basename(cwd);
}

const folderKey = path => String(path || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();

/**
 * The known project (a sidebar project or an observed folder) that holds a chat's folder, deepest first, for a chat
 * the PC hasn't traced to its repository yet: a chat in <project>/src/x or <project>/systems/ui/standin shows in
 * <project> straight away instead of as its own one-chat project or in No folder until the next read.
 */
export function knownProjectFor(session, known = {}) {
  if (session.project_root || session.project_known === false || !session.cwd || NO_FOLDER_PATTERNS[0].test(session.cwd)) return null;
  const cwd = folderKey(session.cwd);
  const best = (Array.isArray(known) ? known : knownRoots(known)).find(({ root }) => cwd === root || cwd.startsWith(root + "/"))?.project;
  return best ? { ...session, project_known: true, project_root: best.path, project_name: best.name || basename(best.path) } : null;
}

/** The known projects as knownProjectFor reads them, deepest folder first, each folder key made once: a sidebar of
 * 819 chats spent ~8 s of one render re-making both keys for every chat x every known folder (2 Nov profile). */
export function knownRoots(known = {}) {
  return Object.values(known).map(project => ({ project, root: folderKey(project?.path) }))
    .filter(({ project, root }) => root && !project.subject)
    .sort((a, b) => b.root.length - a.root.length);
}

/** Projects with no chat in this many days fold into "Older projects", with the CLI test runs. */
export const OLDER_PROJECT_DAYS = 3;

/** Splits project branches into the ones in use and the ones folded away (old, or CLI test runs). The open chat's project and any project with a working or waiting chat stay in use. */
export function splitOlderProjects(projects, { activeId = "", now = Date.now(), days = OLDER_PROJECT_DAYS } = {}) {
  const recent = [];
  const older = [];
  for (const branch of projects) {
    const busy = branch.sessions.some(leaf => leaf.session.id === activeId || leaf.state === "running" || leaf.state === "needs");
    const updated = Date.parse(branch.updated || "");
    const old = branch.sessions.length > 0 && Number.isFinite(updated) && now - updated > days * DAY;
    (!busy && (branch.background || old) ? older : recent).push(branch);
  }
  return { recent, older };
}

// The sidebar asks this for every chat on every render (light, lanes, cleanup, the bell): once per row and thread, except
// for a working chat, whose answer can turn with the clock.
const needsYouKept = new WeakMap();
export function isNeedsYou(session, now = Date.now(), thread = session.loadedThread) {
  const kept = needsYouKept.get(session);
  if (kept && kept.thread === thread) return kept.value;
  // Use exactly the row dot's decision, including newer loaded transcript text.
  const value = liveWork(session, session.run, thread, { now }).kind === 'waiting_user';
  if (session.status !== 'working') needsYouKept.set(session, { thread, value });
  return value;
}

/** Where a chat belongs: a project branch, or "No folder" with a kind. Worked out and checked once per row object. */
const placed = new WeakMap();
export function placeSession(session) {
  let place = placed.get(session);
  if (!place) placed.set(session, place = checkSidebar("placeSession", [session], resolvePlacement(session)));
  return place;
}
function resolvePlacement(session) {
  if (session.projectOverride?.path && NO_FOLDER_PATTERNS[0].test(session.projectOverride.path)) return { group: "nofolder", kind: kindOf(session) };
  if (session.projectOverride !== undefined) {
    if (session.projectOverride) return { group: "project", project: session.projectOverride.name, path: session.projectOverride.path, subject: session.projectOverride.subject === true };
    return { group: "nofolder", kind: kindOf(session) };
  }
  const cwd = String(session.cwd || "");
  if (session.background === true) return { group: "project", project: cliBranch(session), path: null, background: true };
  if (cwd && NO_FOLDER_PATTERNS.some(pattern => pattern.test(cwd))) return { group: "nofolder", kind: kindOf(session) };
  if (cwd && LOOSE_FOLDER.test(cwd) && !session.git_branch) return { group: "nofolder", kind: kindOf(session) };
  // project_root without a project: a removed worktree lane or a moved project, which the PC traced to its repository.
  if (!session.project_root && (session.project_known === false || session.project_known !== true && !session.git_branch)) return { group: "nofolder", kind: kindOf(session) };
  const name = cwd ? basename(cwd) : session.project;
  if (!name) return { group: "nofolder", kind: kindOf(session) };
  // A worktree or a subfolder groups under its repository (project_root, observed by the PC).
  return { group: "project", project: session.project_name || session.project || name, path: session.project_root || cwd || null };
}

const KINDS = new Set(["images", "quick", "other"]);

/**
 * The No folder lane from the transcript observation: Images when the chat
 * made an image, Quick when the whole transcript has fewer than 3 prompts,
 * Other otherwise, and Other while it hasn't been read (or couldn't be).
 */
export function kindOf(session) {
  const kind = session?.sidebar?.kind;
  return checkSidebar("kindOf", [session], KINDS.has(kind) ? kind : "other");
}

const AGENT_TONE = {
  running: ["live", "Working"], in_progress: ["live", "Working"], started: ["live", "Working"], working: ["live", "Working"], queued: ["live", "Starting"],
  ok: ["idle", "Turn ended"], completed: ["idle", "Turn ended"], done: ["idle", "Turn ended"], success: ["idle", "Turn ended"],
  error: ["red", "Failed"], failed: ["red", "Failed"],
  interrupted: ["idle", "Stopped"], cancelled: ["idle", "Stopped"], canceled: ["idle", "Stopped"], idle: ["idle", "Idle"],
  ended: ["idle", "Ended"],
  unknown: ["idle", "Unavailable"],
};

/** An agent's status as a dot tone and a word ("unknown" says so). */
export function agentStatus(status, report = "") {
  if (["ok", "completed", "done", "success"].includes(String(status || "").toLowerCase())) return { tone: "idle", word: needsYou(report) ? "Turn ended" : endedLabel(report) };
  const [tone, word] = AGENT_TONE[String(status || "").toLowerCase()] || ["idle", "Unknown"];
  return { tone, word };
}

const AGENT_RANK = { live: 0, gold: 1, red: 1, green: 2, idle: 3 };
/** Working first, then failed, then the rest, each in the order they started. */
export function orderAgents(agents = []) {
  return [...agents].sort((a, b) => AGENT_RANK[agentStatus(a.status).tone] - AGENT_RANK[agentStatus(b.status).tone]);
}

/** Counts over an agent tree: total, working, failed. */
export function agentSummary(agents = []) {
  const summary = { total: 0, running: 0, failed: 0 };
  const walk = nodes => {
    for (const node of nodes || []) {
      summary.total += 1;
      const { tone } = agentStatus(node.status);
      if (tone === "live") summary.running += 1;
      if (tone === "red") summary.failed += 1;
      walk(node.children);
    }
  };
  walk(agents);
  return checkSidebar("agentSummary", [agents], summary);
}

/** Chat ids that are an observed child of another chat (they show under it, not on their own). */
export function childChatIds(sessions) {
  const ids = new Set();
  const walk = nodes => { for (const node of nodes || []) { if (node.sessionId) ids.add(node.sessionId); walk(node.children); } };
  for (const session of sessions) walk(session?.sidebar?.agents);
  return ids;
}

/** A leaf's light: running, needs you, error, stale (a candidate to fall), or ok. */
export function leafState(session, place, policy = DEFAULT_CLEANUP, now = Date.now()) {
  if (session.status === "failed") return "error";
  if (session.status === "working") return "running";
  if (isNeedsYou(session, now)) return "needs";
  if (isStale(session, place, policy, now)) return "stale";
  return "ok";
}

function isStale(session, place, policy, now) {
  const days = place.group === "nofolder" ? policy.noFolderDays : policy.projectDays;
  const updated = Date.parse(session.updated_at || "");
  return Number.isFinite(updated) && days > 0 && now - updated > days * DAY;
}

/** Chats the cleanup policy may archive. Never: pinned, needs you, running. */
export function staleCandidates(sessions, policy = DEFAULT_CLEANUP, now = Date.now()) {
  const result = sessions.filter(session => {
    if (session.pinned || session.archived) return false;
    // A waiting status keeps a chat out of tidy-up even without a pending request: tidying errs on keeping.
    if (["working", "waiting_input", "waiting_approval"].includes(session.status) || isNeedsYou(session, now)) return false;
    if (session.has_uncommitted || session.has_running_jobs) return false;
    if (session.cleanup_safety?.status !== "observed") return false;
    return isStale(session, placeSession(session), policy, now);
  });
  return checkSidebar("staleCandidates", [sessions, policy, now], result, DEFAULT_CLEANUP);
}

export function shouldOfferTidy(total, stale, policy = DEFAULT_CLEANUP) {
  return checkSidebar("shouldOfferTidy", [total, stale, policy], stale > 0 && (total > policy.tidyThreshold || stale >= 10));
}

const byRecent = (a, b) => activityAt(b) - activityAt(a) || a.id.localeCompare(b.id);

/**
 * The whole tree: Needs you, Pinned, project branches (most recent first,
 * including empty projects the model just created), and No folder.
 */
export function buildTree(sessions, { projects = [], policy = DEFAULT_CLEANUP, now = Date.now() } = {}) {
  // A chat that another chat started (an observed agent link) hangs under its parent instead.
  const children = childChatIds(sessions.filter(session => session && !session.archived));
  const visible = sessions.filter(session => session && !session.archived && !children.has(session.id)).sort(byRecent);
  const needsYou = [];
  const pinned = [];
  const branches = new Map();
  const noFolder = { images: [], quick: [], other: [] };
  for (const project of projects) {
    const key = project.name.toLowerCase();
    if (!branches.has(key)) branches.set(key, { name: project.name, path: project.path || null, sessions: [], updated: "" });
  }
  for (const session of visible) {
    const place = placeSession(session);
    const leaf = { session, place, state: leafState(session, place, policy, now), agents: session.sidebar?.agents || [] };
    if (isNeedsYou(session, now)) { needsYou.push(leaf); continue; }
    if (session.pinned) { pinned.push(leaf); continue; }
    if (place.group === "nofolder") { noFolder[place.kind].push(leaf); continue; }
    const key = place.project.toLowerCase();
    if (!branches.has(key)) branches.set(key, { name: place.project, path: place.path, subject: place.subject === true, background: place.background === true, sessions: [], updated: "" });
    const branch = branches.get(key);
    branch.sessions.push(leaf);
    if (!branch.path && place.path) branch.path = place.path;
    if (String(session.updated_at || "") > branch.updated) branch.updated = String(session.updated_at || "");
  }
  const projectList = [...branches.values()].sort((a, b) => b.updated.localeCompare(a.updated));
  const noFolderCount = noFolder.images.length + noFolder.quick.length + noFolder.other.length;
  return checkSidebar("buildTree", [sessions, { projects, policy, now }], { needsYou, pinned, projects: projectList, noFolder, noFolderCount, total: visible.length, folded: children.size });
}
