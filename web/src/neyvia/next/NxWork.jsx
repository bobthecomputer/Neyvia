import { Suspense, useEffect, useRef, useState } from "react";

import "./nxWork.css";
import { NxNightShift } from "./NxNightShift.jsx";
import { NxTogether } from "./NxTogether.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { lazyScreen } from "./nxLazyScreen.jsx";
import { loadDoc } from "./nxOrchestraStore.js";
import { useOs } from "./nxOsStore.js";
import { Segmented } from "./nxPrimitives.jsx";
import { AWAY, TEAMS, cameFrom, forgetWhere, lastTab, rememberTab, workPlace } from "./nxWorkPlace.js";

// "Work on its own": the one screen work is handed over from. Two tabs: one goal for several agents, and a list that runs
// while you are away. Every older way in (Orchestrate, Conductor, Parallel branches, Night Shift, a link in a chat, an
// agent's pane.show) lands on the right tab with the right thing open (nxWorkPlace).

const NxOrchestra = lazyScreen(() => import("./NxOrchestra.jsx"), "NxOrchestra");

const TABS = [{ value: TEAMS, label: "Several agents, one goal" }, { value: AWAY, label: "A list for while you're away" }];

export function NxWork({ kind = "mission", target = "", folders = [], onOpenChat }) {
  // Read once per visit: what was asked for, else the team you left to read a helper's chat, else the tab used last.
  const [place, setPlace] = useState(() => { const { at: _at, ...found } = workPlace(kind, target) || cameFrom() || { tab: lastTab(), open: "" }; return { plan: "", folder: "", open: "", panel: null, ...found }; });
  useEffect(() => { forgetWhere(); }, []);
  const go = change => setPlace(current => ({ ...current, folder: "", panel: null, ...change }));
  useEffect(() => { rememberTab(place.tab); }, [place.tab]);
  // "Work on its own" pressed again while it is open goes back to the list, like the first press.
  const stage = useOs(os => os.stage);
  const first = useRef(stage);
  useEffect(() => { if (stage !== first.current && ["mission", "parallel"].includes(stage?.kind)) { first.current = stage; setPlace(current => ({ ...current, plan: "", folder: "", open: "", panel: null, ...workPlace(stage.kind, stage.target) })); } }, [stage]);
  const tabs = <Segmented label="What to hand over" value={place.tab} options={TABS} onChange={tab => go({ tab, open: "", plan: "" })} />;
  if (place.plan) {
    // "draft" is the plan you were writing; once that one is saved it is a team, and a new page opens.
    const asked = place.plan === "draft" ? (loadDoc("")?.missionId ? "new" : "") : place.plan;
    return <Suspense fallback={<PaneLoading what="the plan" shape="form" />}><NxOrchestra key={place.plan} scope="" request={{ target: asked, seq: 1 }} folders={folders} onOpenChat={onOpenChat} onClose={() => go({ plan: "" })} /></Suspense>;
  }
  if (place.tab === AWAY) return <NxNightShift tabs={tabs} folders={folders} asked={place.panel} open={place.open} onOpen={open => go({ open })} onOpenChat={onOpenChat} />;
  return <NxTogether tabs={tabs} folders={folders} folder={place.folder} open={place.open} onOpen={(open, from) => setPlace(current => (from === undefined || current.open === from ? { ...current, folder: "", open } : current))}
    onPlan={plan => go({ plan })} onAway={() => go({ tab: AWAY, open: "" })} onOpenChat={onOpenChat} />;
}
