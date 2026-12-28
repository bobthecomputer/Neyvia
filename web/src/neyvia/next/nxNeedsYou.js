import { useMemo } from "react";
import { useNotifications } from "./nxNotifications.js";
import { homeOverview } from "./nxOverviewPresentation.js";
import { useSidebarRows } from "./nxSidebarRows.js";
import { useNx } from "./nxStore.js";

// Worked out once for the same rows and events, whoever asks: the sidebar, the bell, Home and Activity are on screen together.
let last = { rows: null, events: null, view: null };
function countOnce(rows, events) {
  if (last.rows !== rows || last.events !== events) last = { rows, events, view: homeOverview(rows, events) };
  return last.view;
}

/** The one "needs you" number. Home's headline, the bell, the sidebar's Needs you block and Activity's header all read
 *  it, so they never disagree (they showed 0, 6, 9 and 29 on one screen). It is homeOverview over every sidebar row and
 *  the notification feed: requests from the last day count as now; older unanswered ones are a labelled sub-count,
 *  never a second total. `known` is false until the PC has answered once, so no surface shows a confident 0. */
export function useNeedsYou() {
  const feed = useNotifications();
  const rows = useSidebarRows({ includeHidden: true });
  const status = useNx(state => state.list.status);
  return useMemo(() => {
    const view = countOnce(rows, feed.events);
    return { now: view.counts.needs, older: view.counts.older, view, known: rows.length > 0 || ["ready", "cached"].includes(status) };
  }, [rows, feed.events, status]);
}

/** "6 questions · 3 older" style words for a count and its older sub-count. */
export function needsYouWords({ now, older }, noun = "question") {
  const plural = count => `${count} ${noun}${count === 1 ? "" : "s"}`;
  if (!now) return older ? `${older} older ${noun}${older === 1 ? "" : "s"}` : "";
  return [plural(now), older ? `${older} older` : ""].filter(Boolean).join(" · ");
}
