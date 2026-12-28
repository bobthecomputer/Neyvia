// Presentation of the existing, observed sidebar tree. No chat is archived by clearing a lane.
import { ModelContractError } from "./nxModelContracts.js";
import { chatAsks } from "./nxOverviewPresentation.js";
import { liveWork, activityAt } from "./nxLiveWorkModel.js";

export function projectColour(name) {
  let hash = 0;
  for (const ch of String(name || "")) hash = (hash * 31 + ch.charCodeAt(0)) | 0;
  return `var(--nx-project-${Math.abs(hash) % 6})`;
}
export function searchLeaves(tree, order = "recent") {
  const leaves = [...tree.pinned, ...tree.needsYou, ...tree.projects.flatMap(p => p.sessions), ...Object.values(tree.noFolder).flat()];
  return order === 'stable' ? leaves.sort((a, b) => (a.session.overviewIndex ?? 0) - (b.session.overviewIndex ?? 0)) : leaves.sort((a, b) => order === "name" ? (a.session.title || "").localeCompare(b.session.title || "") : activityAt(b.session) - activityAt(a.session) || a.session.id.localeCompare(b.session.id));
}

/** The tree without one chat: the main chat has its own first row, so it is in no lane as well. */
export function withoutChat(tree, id) {
  if (!id) return tree;
  const keep = leaves => leaves.filter(leaf => leaf.session.id !== id);
  return { ...tree, pinned: keep(tree.pinned), needsYou: keep(tree.needsYou), projects: tree.projects.map(branch => ({ ...branch, sessions: keep(branch.sessions) })),
    noFolder: Object.fromEntries(Object.entries(tree.noFolder).map(([kind, leaves]) => [kind, keep(leaves)])) };
}

/** Helper worktrees and lanes arrive as dozens of one-chat folders (shop-prices, shop-search, menu-loop, menu-weights…)
 *  and pushed the real projects off the list. Small folders whose names start with the same word fold into one group,
 *  at the place of its newest member and named after it ("realm-pvp and 6 more"); a folder with many chats keeps its own
 *  row, and so does a lone one. */
const FAMILY_MAX_CHATS = 8;
const familyKey = name => (String(name).match(/^[a-z]+/i)?.[0] || "").toLowerCase();
export function familyBranches(branches) {
  const members = new Map();
  for (const branch of branches) {
    const key = familyKey(branch.name);
    if (!key || branch.background || branch.subject || branch.sessions.length > FAMILY_MAX_CHATS) continue;
    members.set(key, [...(members.get(key) || []), branch]);
  }
  const placed = new Set();
  return branches.flatMap(branch => {
    const key = familyKey(branch.name), family = members.get(key);
    if (!family || family.length < 3 || !family.includes(branch)) return [branch];
    if (placed.has(key)) return [];
    placed.add(key);
    return [{ name: `${key}…`, family: family.map(item => item.name), path: null, updated: family.map(item => item.updated || "").sort().pop(),
      sessions: family.flatMap(item => item.sessions).sort((a, b) => activityAt(b.session) - activityAt(a.session)) }];
  });
}

/** The first projects, and the one the open chat is in wherever it stands. */
export function mostUsedBranches(branches, most, activeId = "") {
  const first = branches.slice(0, most);
  const open = activeId && branches.find(branch => branch.sessions.some(leaf => leaf.session.id === activeId));
  return open && !first.includes(open) ? [...first, open] : first;
}

export const ACTIVE_LANES = ["pinned", "needsYou", "working"];

// When a chat entered its present state. It changes only with the state, never with streaming.
const enteredAt = session => String(session.status_since || session.created_at || session.updated_at || "");

/**
 * A lane's rows in a fixed order: a row keeps its place while it stays in the lane, and a row
 * that just arrived goes on top (newest state change first). `previous` is the lane's last order (ids).
 */
export function keepLaneOrder(previous = [], leaves = []) {
  const byId = new Map(leaves.map(leaf => [leaf.session.id, leaf]));
  const kept = previous.filter(id => byId.has(id));
  const known = new Set(kept);
  const arrived = leaves.filter(leaf => !known.has(leaf.session.id))
    .sort((a, b) => enteredAt(b.session).localeCompare(enteredAt(a.session)) || String(a.session.id).localeCompare(String(b.session.id)));
  return [...arrived, ...kept.map(id => byId.get(id))];
}

export function calmLanes(tree, { now = Date.now(), cleared = 0, order = "recent" } = {}) {
  const lanes = { pinned: [], needsYou: [], working: [], done: [], projects: [], noFolder: { images: [], quick: [], other: [] } };
  const branches = new Map(tree.projects.map(p => [p.name.toLowerCase(), { ...p, sessions: [] }]));
  const today = new Date(now); today.setHours(0, 0, 0, 0);
  // Midnight does not clear away what finished a minute ago: an evening's results stay until the next morning.
  const since = Math.min(+today, now - 12 * 3600_000);
  const sorted = searchLeaves(tree, order);
  for (const leaf of sorted) {
    const s = leaf.session, at = activityAt(s);
    const work = liveWork(s, s.run, s.loadedThread, { now });
    // The same decision as Home and the bell (chatAsks). A question older than a day keeps its gold dot in its project.
    const asks = chatAsks(s, now);
    if (s.pinned) lanes.pinned.push(leaf);
    else if (asks === "now") lanes.needsYou.push(leaf);
    else if (work.active && !asks) lanes.working.push(leaf);
    else if (["completed", "done"].includes(s.run?.state || s.last_run_state) && at >= since && at > cleared) lanes.done.push(leaf);
    else if (leaf.place.group === "project") {
      const key = leaf.place.project.toLowerCase();
      // Attention and pins need not have a quiet branch in the input tree. If
      // their live classification changes, retain the chat in its actual project.
      if (!branches.has(key)) branches.set(key, { name: leaf.place.project, path: leaf.place.path || null,
        subject: leaf.place.subject === true, background: leaf.place.background === true, sessions: [], updated: s.updated_at || "" });
      branches.get(key).sessions.push(leaf);
    }
    else if (["completed", "done", "stopped", "interrupted"].includes(s.status) && at >= since && at > cleared) lanes.done.push(leaf);
    else lanes.noFolder[leaf.place.kind || "other"].push(leaf);
  }
  lanes.projects = [...branches.values()];
  return checkCalmLanes(tree, lanes, now);
}
export function checkCalmLanes(tree, result, now = Date.now()) {
  const original = [...tree.pinned, ...tree.needsYou, ...tree.projects.flatMap(p => p.sessions), ...Object.values(tree.noFolder).flat()];
  const all = [...result.pinned, ...result.needsYou, ...result.working, ...result.done, ...result.projects.flatMap(p => p.sessions), ...Object.values(result.noFolder).flat()];
  const ids = all.map(l => l.session.id);
  const seen = new Set(ids);
  const missing = original.filter(l => !seen.has(l.session.id));
  const inactive = result.working.filter(l => !liveWork(l.session, l.session.run, l.session.loadedThread, { now }).active);
  const unpinned = result.pinned.filter(l => !l.session.pinned);
  if (ids.length !== original.length || seen.size !== ids.length || missing.length || unpinned.length || inactive.length) {
    const error = new ModelContractError("proofs-e.shell.calmLanes");
    // Keep the guard strict, but identify the real divergent transition rather
    // than leave a new-chat failure with only an opaque contract name.
    error.message += `: input ${original.length}, output ${ids.length}, duplicates ${ids.length - seen.size}, missing ${missing.length}, unpinned ${unpinned.length}, inactive ${inactive.map(l => l.session.id).join(",") || "none"}`;
    throw error;
  }
  return result;
}
