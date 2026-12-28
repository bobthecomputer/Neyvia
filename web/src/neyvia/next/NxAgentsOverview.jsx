import { Suspense, useCallback, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Activity, ChevronLeft, Cpu, FileDiff, MonitorPlay, Network, Power, RefreshCw, Search, ShieldCheck, Square } from "lucide-react";
import { callNx } from "./nxApi.js";
import { announce } from "./nxAnnounce.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Empty, Find, Menu, Page } from "./NxPage.jsx";
import { NxActivityList } from "./NxActivityList.jsx";
import { NxActivityPanel } from "./NxActivityPanel.jsx";
import { NxPacks } from "./NxPacks.jsx";
import { activitySections, firstRows } from "./nxActivityModel.js";
import { recentRows } from "./nxRecentModel.js";
import { useAgentsOverview } from "./nxAgentsOverviewApi.js";
import { observationTime, runningRows, SOURCE_NAMES } from "./nxAgentsOverviewModel.js";
import { useNeedsYou } from "./nxNeedsYou.js";
import { overviewActivity } from "./nxOverviewPresentation.js";
import { recognitionStep } from "./nxRowRecognition.js";
import { cutLine, tidyTitle } from "./nxLineWords.js";
import { markAllRead, noteChatOpened, readBrief, useReportsBrief } from "./nxReports.js";
import { useRowKeys } from "./nxRowKeys.js";
import { useRowTravel } from "./nxRowTravel.js";
import { useSidebarRows } from "./nxSidebarRows.js";
import { removeRow } from "./nxSwitchedOnApi.js";
import { lazyScreen } from "./nxLazyScreen.jsx";
import { loadList, useNx } from "./nxStore.js";
import { os } from "./nxOsStore.js";
import { innerOf, useInnerStep } from "./nxTrail.js";
import { useOfferMenu } from "./nxStageMenuSlot.js";
import { Button, Segmented, local, useMedia, useTick } from "./nxPrimitives.jsx";
import "./nxActivity.css";
import { PaneLoading } from "./NxPaneLoading.jsx";

// Activity. Job: find any chat by what happened in it, and see its steps. One search, four filters, one list by day;
// choosing a row shows its steps beside the list (over it when there is no room). What is asked for less than once a
// day is in the menu and opens here, in place of the list.

const PAGE = 14;
const LOOKED_MS = 3000;
const INSIDE = {
  files: { title: "Files changed today", icon: FileDiff, hint: "Who changed what, with undo", view: lazyScreen(() => import("./NxTodayCard.jsx"), "NxTodayCard") },
  holds: { title: "What still holds", icon: ShieldCheck, hint: "Claims your chats proved, checked again", view: lazyScreen(() => import("./NxStillHolds.jsx"), "NxStillHolds") },
  background: { title: "Running in the background", icon: Power, hint: "Everything switched on, each with its off switch", view: lazyScreen(() => import("./NxSwitchedOn.jsx"), "NxSwitchedOn") },
  who: { title: "Who works with whom", icon: Network, hint: "Chats and the helpers they started", view: lazyScreen(() => import("./NxWhoWorks.jsx"), "NxWhoWorks") },
  gpu: { title: "GPU queue", icon: Cpu, hint: "Who uses the GPU and who waits for it", view: lazyScreen(() => import("./NxGpuPage.jsx"), "NxGpuPage") },
};
const NxAgentAction = lazyScreen(() => import("./NxAgentAction.jsx"), "AgentAction");
// Every old way in: the list ("unread"), a page inside, or one chat's steps.
const insideOf = target => ({ "Switched on": "background", today: "files" })[target] || (INSIDE[target] ? target : "");
const FILTERS = ["needs", "working", "errors"];

/** Chats whose messages hold the words, as the PC finds them: id to the matching words. Quiet when the PC cannot.
 *  `answered`: the words the PC has answered for, so nothing is called missing before that. */
function useFound(find) {
  const [found, setFound] = useState(() => new Map()), [answered, setAnswered] = useState("");
  useEffect(() => {
    const query = find.trim();
    if (query.length < 3) { setFound(old => old.size ? new Map() : old); setAnswered(query); return undefined; }
    const abort = new AbortController();
    const timer = setTimeout(() => {
      callNx("connected_sessions_list_command", { query, limit: 100 }, { signal: abort.signal }).then(result => {
        if (!abort.signal.aborted) setFound(new Map((result?.sessions || []).map(row => [row.id, row.search_excerpt ? cutLine(row.search_excerpt, 200) : ""])));
      }, () => {}).finally(() => { if (!abort.signal.aborted) setAnswered(query); });
    }, 250);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [find]);
  return { found, answered };
}

let phoneScroll = 0;
// On a phone the step in the history knows what was open: "chat <id>" or "page <name>".
const heldOf = kind => { const [was, id] = innerOf("activity").split(" "); return was === kind ? id : ""; };

export function NxAgentsOverview({ onOpenChat, target = "" }) {
  const pane = useRef(null), list = useRef(null), search = useRef(null);
  const phone = useMedia("(max-width: 760px)");
  const { data, error, busy, reload } = useAgentsOverview(pane);
  const allChats = useSidebarRows({ includeHidden: true });
  const listed = useNx(state => state.list);
  const { view } = useNeedsYou();
  const { brief } = useReportsBrief();
  const [inside, setInside] = useState(() => heldOf("page") || insideOf(target));
  const [filter, setFilter] = useState(() => FILTERS.includes(target) ? target : "all");
  const [chosen, setChosen] = useState(() => innerOf("activity") ? heldOf("chat") : insideOf(target) || FILTERS.includes(target) || target === "unread" ? "" : target);
  const [find, setFind] = useState(""), [limit, setLimit] = useState(PAGE), [action, setAction] = useState(null), [narrow, setNarrow] = useState(phone);
  const words = useDeferredValue(find), { found, answered } = useFound(find);
  const now = Date.now();
  useTick(true, 15000);

  // What ended since this device last showed Activity keeps its place for the whole visit; the next visit starts from now.
  const [since] = useState(() => local.get("activity.lookedAt", 0));
  const seenAll = useRef(false);
  useEffect(() => {
    const timer = setInterval(() => {
      if (seenAll.current || document.hidden || !document.hasFocus() || !pane.current?.getClientRects().length) return;
      seenAll.current = true;
      local.set("activity.lookedAt", Date.now());
      void markAllRead().catch(() => {});
    }, LOOKED_MS);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => { void readBrief().catch(() => {}); }, []);

  const chats = useMemo(() => new Map(allChats.map(row => [row.id, row])), [allChats]);
  const hidden = useMemo(() => { const listed = new Set(view.visible); return new Set(allChats.filter(row => !listed.has(row)).map(row => row.id)); }, [allChats, view]);
  // Silence is measured as of the observation, never as of a clock that ran on while a cached picture was served.
  const seen = observationTime(data), asOf = seen != null && seen < now ? seen : now;
  const rows = useMemo(() => {
    const nodes = (data?.nodes || []).map(node => {
      const chat = node.parentId ? null : chats.get(node.sessionId);
      if (!chat) return { ...node, title: tidyTitle(node.title) };
      const activity = overviewActivity(chat, undefined, { now: asOf, run: node });
      return { ...node, title: chat.title, activity: recognitionStep(activity, node.activity), progressReported: activity.progressReported };
    });
    return recentRows(runningRows({ ...data, nodes }, asOf), allChats, data?.turns || {}, asOf, Infinity);
  }, [data, allChats, chats, asOf]);
  const sections = useMemo(() => activitySections({ rows, chats, view, hidden, filter, find: words, found, since, now: asOf }), [rows, chats, view, hidden, filter, words, found, since, asOf]);
  const { shown, rest } = firstRows(sections, limit);
  const looked = words.trim(), results = sections.reduce((sum, section) => sum + section.entries.length, 0);
  // Said once typing has stopped and the messages were searched too: before, a search changed the list in silence.
  const spoken = useRef("");
  spoken.current = results ? `${results} ${results === 1 ? "chat" : "chats"} found.` : `Nothing about “${looked}”.`;
  useEffect(() => {
    if (!looked || find.trim() !== looked || answered !== looked) return undefined;
    const timer = setTimeout(() => announce(spoken.current), 600);
    return () => clearTimeout(timer);
  }, [find, looked, answered]);
  const asks = useMemo(() => new Map([...view.needs, ...view.olderRequests].filter(item => item.row).map(item => [item.row.id, item])), [view]);
  const titles = useMemo(() => new Map(rows.map(row => [row.id, { title: row.title, label: row.title }])), [rows]);
  const node = rows.find(row => row.sessionId === chosen);
  const chat = chosen ? chats.get(chosen) || (node && { id: chosen, title: node.title, app: node.app, project: node.project, status: node.state, updated_at: node.lastActivityAt }) : null;

  useLayoutEffect(() => {
    const element = pane.current;
    const measure = () => setNarrow(element.clientWidth > 0 && element.clientWidth < 800);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => { if (phone && rows.length && list.current) list.current.scrollTop = phoneScroll; }, [phone, rows.length > 0]);
  useRowTravel(list);
  const onListKeys = useRowKeys(list, { follow: Boolean(chat) && !narrow });

  const openChat = useCallback(id => { os.closeWindow("pane:agents:"); os.closeWindow("pane:task-history:"); noteChatOpened(id); onOpenChat?.(id); }, [onOpenChat]);
  // The first press shows the steps, a second one on the same row opens the chat.
  const choose = id => { if (id === chosen && chat) openChat(id); else setChosen(id); };
  const close = useCallback(() => {
    const id = chosen;
    setChosen("");
    requestAnimationFrame(() => list.current?.querySelector(`[data-home-agent="${CSS.escape(id)}"] button`)?.focus());
  }, [chosen]);
  // A chat's steps, or a page inside, are one step in: Back leads to the list first.
  useInnerStep("activity", chosen ? `chat ${chosen}` : inside ? `page ${inside}` : "", at => { if (at) { setChosen(heldOf("chat")); setInside(heldOf("page")); } else { if (chosen) close(); setInside(""); } }, phone);
  const onKeyDown = event => {
    if (event.key !== "Escape" || event.defaultPrevented || action) return;
    if (chat) close(); else if (inside) setInside(""); else if (find) setFind(""); else return;
    event.preventDefault(); event.stopPropagation();
  };
  const change = set => value => { set(value); setLimit(PAGE); if (list.current) list.current.scrollTop = 0; };
  // Remove needs no dialog: it is undone with Put back, in Running in the background.
  const act = (kind, row) => {
    if (kind !== "remove") { setAction({ kind, row }); return; }
    removeRow(row).then(() => { os.notify({ level: "success", message: `Removed ${row.title}. Put it back from Running in the background.` }); setChosen(""); void reload(); },
      failure => os.notify({ level: "error", message: failure.message }));
  };

  const pending = (data?.sources || []).filter(source => !source.available && /pending/i.test(source.error || ""));
  // Nothing to show is not "nothing happened" until the chats and every source have answered at least once. A later
  // `refreshing` is the PC reading again behind a full answer, so an empty list stays the same empty list.
  const reading = !sections.length && !words && !error && (!data || Boolean(data.loading) || pending.length > 0 || data.stillReading || ["idle", "loading"].includes(listed.status));
  const refresh = () => { void loadList({ query: "", fresh: true }); void reload(); };
  const sub = INSIDE[inside];
  // Everything that runs and can be stopped, in one press and one question (the board's own Stop, row by row).
  const stoppable = rows.filter(row => row.actions?.stop);
  // The queue is kept by a script of the person's own; without its folder there is nothing to show or to do.
  const queue = Boolean(data?.gpu) || (data?.sources || []).some(source => source.id === "gpu");
  const more = [...Object.entries(INSIDE).filter(([id]) => id !== "gpu" || queue).map(([id, item]) => ({ id, label: item.title, icon: item.icon, hint: item.hint, onSelect: () => setInside(id) })), "-",
    { id: "together", label: "Watch together", icon: MonitorPlay, hint: "Every running chat side by side", onSelect: () => os.showPane("sessions", "") },
    { id: "refresh", label: "Read everything again", icon: RefreshCw, disabled: busy, onSelect: refresh },
    stoppable.length ? "-" : null,
    stoppable.length ? { id: "stop-all", label: stoppable.length === 1 ? "Stop the one that runs" : `Stop all ${stoppable.length} that run`, icon: Square, danger: true, onSelect: () => setAction({ kind: "stop-all", rows: stoppable }) } : null];
  // In a window its items join the title bar's Menu: one Menu on the screen.
  const inBar = useOfferMenu(sub ? [] : more);
  if (sub) {
    const View = sub.view;
    return <section ref={pane} className="nx-act" aria-label="Activity" onKeyDown={onKeyDown}>
      <div className="nx-act-top"><Page width="work" tools={<><Button icon={ChevronLeft} onClick={() => setInside("")}>All activity</Button><h2>{sub.title}</h2></>} /></div>
      <div className="nx-act-inside nx-scroll"><Page width="work"><Suspense fallback={<PaneLoading what={sub.title} shape="rows" compact />}>
        <View onOpenChat={openChat} data={data} error={error} onAction={act} revision={data?.revision} removed={data?.removed || []} onChanged={reload} titles={titles} now={now} />
      </Suspense></Page></div>
      {action ? <Suspense fallback={null}><NxAgentAction key={`${action.kind}:${action.row?.id || "all"}`} action={action} onClose={() => setAction(null)} onDone={() => { setAction(null); void reload(); }} /></Suspense> : null}
    </section>;
  }
  return <section ref={pane} className={`nx-act${chat ? " has-chat" : ""}${narrow ? " is-narrow" : ""}`} aria-label="Activity" onKeyDown={onKeyDown}>
    {phone ? <h1 className="nx-visually-hidden">Activity</h1> : null}
    <div className="nx-act-top" onKeyDown={onListKeys}><Page width="work" tools={<>
      <Find inputRef={search} value={find} onChange={change(setFind)} label="Search what your chats did" />
      <Segmented label="Show" value={filter} onChange={change(setFilter)} options={[{ value: "all", label: "All" }, { value: "needs", label: "Needs you", count: view.counts.needs },
        { value: "working", label: "Working", count: view.counts.working }, { value: "errors", label: "Errors" }]} />
      {inBar ? null : <Menu label="More in Activity" data-nx-tour="activity-more" items={more} />}
    </>} /></div>
    <div className="nx-act-body">
      <div ref={list} className="nx-act-list nx-scroll" data-nx-tour="activity-list" onKeyDown={onListKeys} onScroll={phone ? event => { phoneScroll = event.currentTarget.scrollTop; } : undefined}>
        <Page width="work">
          {error ? <p role="alert" className="nx-page-hint"><ErrorNotice error={error} onRetry={reload} /></p>
            : listed.status === "error" ? <p role="alert" className="nx-page-hint">The chats could not be read, so some may be missing. <button type="button" className="nx-link" onClick={refresh}>Try again</button></p> : null}
          {reading ? <PaneLoading what="your chats" shape="rows" compact /> : null}
          {filter === "all" && !words ? <NxPacks onOpenChat={openChat} /> : null}
          <NxActivityList sections={shown} duplicates={data?.duplicates} titles={titles} found={found} asks={asks} chosen={chat?.id} now={now} ready={Boolean(data && !data.loading && !data.stillReading)} onChoose={choose} />
          {rest ? <Button className="nx-act-earlier" onClick={() => setLimit(value => value + 30)}>Show more</Button> : null}
          {!sections.length && !reading && !error ? words ? <Empty icon={Search} title={`Nothing about “${words.trim()}”`} action={<Button onClick={() => { setFind(""); search.current?.focus(); }}>Clear the search</Button>} />
            : <Empty icon={Activity} title={{ needs: "No requests waiting", working: "Nothing is running", errors: "No chat stopped with an error" }[filter] || "Nothing has happened yet"} line={filter === "all" ? "What your chats do shows up here, day by day." : ""} /> : null}
          {!reading && pending.length ? <p className="nx-page-hint" role="status">Still reading: {pending.map(source => (SOURCE_NAMES[source.id] || source.id).toLowerCase()).join(", ")}.</p> : null}
        </Page>
      </div>
      {chat ? <NxActivityPanel key={chat.id} row={chat} node={node} ask={asks.get(chat.id)} brief={brief?.morning?.items?.find(item => item.sessionId === chat.id)} narrow={narrow} phone={phone} now={now} onClose={close} onOpenChat={openChat} onAction={act} /> : null}
    </div>
    {action ? <Suspense fallback={null}><NxAgentAction key={`${action.kind}:${action.row?.id || "all"}`} action={action} onClose={() => setAction(null)} onDone={() => { setAction(null); void reload(); }} /></Suspense> : null}
  </section>;
}
