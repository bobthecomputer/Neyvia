import { useMemo, useRef, useState } from "react";
import { ArchivedChats, Branch, Leaves, NoFolder, Section } from "./NxSidebarParts.jsx";
import { local } from "./nxPrimitives.jsx";
import { useNeedsYouQuestions } from "./NxNotifications.jsx";
import { ACTIVE_LANES, calmLanes, familyBranches, keepLaneOrder, mostUsedBranches, searchLeaves } from "./nxCalmSidebarModel.js";

const PROJECTS_SHOWN = 8;

/** Pinned, Needs you, Working, Done, Projects: each chat once, under the first heading that fits it. */
export function SidebarLanes({ tree, activeId, onSelect, now, rows, order, searching = false, asks = false, archived = null, empty = false }) {
  const [cleared, setCleared] = useState(() => local.get("side.doneCleared", 0));
  const [allProjects, setAllProjects] = useState(false);
  const sorted = useMemo(() => calmLanes(tree, { now, cleared, order }), [tree, now, cleared, order]);
  const lanes = { ...sorted }; // the kept orders below replace whole lanes, never the sorted ones
  const questions = useNeedsYouQuestions(lanes.needsYou.map(leaf => leaf.session.id), asks); // off in the tour's sample sidebar
  // Pinned, Needs you and Working hold their rows in place while chats stream (activity order would
  // reshuffle them on every step); a row moves only when its state changes. Name and stable orders
  // never move on their own, so they stay as sorted, and choosing another order starts afresh.
  const kept = useRef({ order, lanes: {} });
  if (kept.current.order !== order) kept.current = { order, lanes: {} };
  if (order !== "name" && order !== "stable") for (const id of ACTIVE_LANES) {
    lanes[id] = keepLaneOrder(kept.current.lanes[id], lanes[id]);
    kept.current.lanes[id] = lanes[id].map(leaf => leaf.session.id);
  }
  const branches = familyBranches(lanes.projects.filter(branch => branch.sessions.length));
  const pinnedBefore = Math.min(8, Number(local.get("side.pinnedSeen", 0)) || 0);
  if (rows?.length && lanes.pinned.length !== pinnedBefore) local.set("side.pinnedSeen", lanes.pinned.length);
  const list = { activeId, onSelect, now };
  if (searching) return <div role="group" aria-label="Search results">
    <Leaves leaves={searchLeaves(tree, order)} limit={30} {...list} />
    <ArchivedChats sessions={archived || []} {...list} found />
  </div>;
  const inside = leaves => Boolean(activeId) && leaves.some(leaf => leaf.session.id === activeId);
  const lane = (id, title, leaves, { tone, limit = Infinity, action = null, more = null } = {}) => leaves.length || more ? <Section id={id} title={title} tone={tone} count={leaves.length} action={action} reveal={inside(leaves)}>
    <Leaves leaves={leaves} lane={id} limit={limit} {...list} />{more}
  </Section> : null;
  const shown = (allProjects ? branches : mostUsedBranches(branches, PROJECTS_SHOWN, activeId))
    .map((branch, index) => index === 0 ? { ...branch, defaultOpen: true } : branch);
  const loose = Object.values(lanes.noFolder).flat().length;
  return <>
    {/* Before the list arrives, hold the room the Pinned lane took last time, so it doesn't shove the list down. */}
    {!rows?.length && !empty && pinnedBefore ? <div className="nx-lane-reserve" aria-hidden="true" style={{ "--nx-rows": pinnedBefore }} /> : null}
    {lane("pinned", "Pinned", lanes.pinned)}
    {/* One "Needs you": the chats waiting, then any question without a row here. */}
    {lane("needs-you", "Needs you", lanes.needsYou, { tone: "needs", more: questions.node })}
    {lane("working", "Working", lanes.working, { tone: "running" })}
    {lane("done-today", "Done", lanes.done, { limit: 4, action: <button type="button" className="nx-side-quiet" title="Put these chats back in their projects" onClick={() => { const at = Date.now(); setCleared(at); local.set("side.doneCleared", at); }}>Clear</button> })}
    {branches.length || loose || archived?.length ? <section className="nx-side-section is-projects" role="group" aria-label="Projects">
      <h3 className="nx-side-label">Projects</h3>
      {shown.map(branch => <Branch key={branch.name} branch={branch} {...list} />)}
      {branches.length > PROJECTS_SHOWN ? <button type="button" data-roving className="nx-row-more" onClick={() => setAllProjects(!allProjects)}>{allProjects ? "Show fewer" : `Show ${branches.length - shown.length} more projects`}</button> : null}
      <NoFolder groups={lanes.noFolder} rows={rows} order={order} {...list} />
      <ArchivedChats sessions={archived || []} {...list} />
    </section> : null}
  </>;
}
