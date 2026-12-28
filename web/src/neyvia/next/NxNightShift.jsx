import { useEffect, useMemo, useState } from "react";
import { BookOpen, CalendarClock, ChevronLeft, Download, Gauge, Lightbulb, ListTree, Moon, Pause, Play, RotateCcw, UsersRound } from "lucide-react";

import "./nxNightShift.css";
import "./nxWork.css";
import { AddTask, ImportTasks } from "./NxNightAdd.jsx";
import { BudgetPanel } from "./NxNightLimits.jsx";
import { NightSuggestions } from "./NxNightShiftSuggestions.jsx";
import { ColleaguesPanel, InitiativeCard, RecipesPanel, SchedulerCard } from "./NxNightShiftOrg.jsx";
import { TaskView } from "./NxNightTask.jsx";
import { Empty, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { ListPage, Ring, StateWord, workFolders } from "./NxWorkAsk.jsx";
import { awayList, readKey } from "./nxAwayModel.js";
import { lastList, nightshift, useNightShift } from "./nxNightShiftApi.js";
import { morning, shapeBoard } from "./nxNightShiftModel.js";
import { os } from "./nxOsStore.js";
import { useNx } from "./nxStore.js";
import { taskAttention } from "./nxTaskAttention.js";
import { Button, compactTokens, local, useTick } from "./nxPrimitives.jsx";
import { AWAY, leaveFor } from "./nxWorkPlace.js";
import { lasted, lastedSince, when } from "./nxWhen.js";
import { PaneLoading } from "./NxPaneLoading.jsx";

// "A list for while you're away": one line and Enter adds a task; the list says what needs you, what came out, what is
// being done and what is next. The task engine is src/grant_agent/nightshift*.py. Limits, recipes, colleagues, the import
// and the suggestions are each one press away in the menu and open in this same screen.

const SHOWN = 6;
const toneOf = row => (row.state === "now" ? "working" : row.state !== "needs" ? "" : row.task.status === "blocked" ? "failed" : "needs");

export function ListRow({ row, number, onRead, onOpen, onOpenChat, onStart, busy }) {
  const tone = toneOf(row);
  const open = () => {
    onRead?.(row);
    if (row.task.status === "running" && row.sessionId) { leaveFor({ tab: AWAY, open: "" }); onOpenChat?.(row.sessionId); } else onOpen(row.id);
  };
  const mark = row.state === "next" ? <span className="nx-wk-number">{number}</span> : <Ring state={tone || (row.word === "Finished" ? "finished" : "")} done={tone === "working" ? 1 : 0} total={3} />;
  const meta = tone ? <StateWord state={tone}>{row.state === "now" ? lastedSince(row.at) : row.word}</StateWord> : row.state === "next" ? null : <span>{row.word === "Finished" ? when(row.at) : `${row.word}, ${when(row.at)}`}</span>;
  return (
    <Row className={`nx-wk-row${row.state === "came" ? " nx-wk-result" : ""}`} data-ns-task={row.id} mark={mark} title={row.title} where={row.where} line={row.line} tone={{ working: "running", failed: "error" }[tone] || tone} meta={meta} onOpen={open}
      actions={row.waits && onStart ? <Button size="sm" variant="outline" icon={Play} disabled={busy} onClick={() => onStart([row.id])}>Start</Button> : null} />
  );
}

/** What happens with several tasks, from the saved limit: a task that builds on another has to say so. */
function howMany(policy) {
  const most = policy?.maxConcurrent;
  if (most === 1) return "One task at a time, in order, with nobody watching. What came out waits here.";
  return `${most ? `Up to ${most} tasks run at once` : "Tasks run at the same time"}, with nobody watching. What came out waits here. When one needs another, set Starts after under More.`;
}

const STEPS = ["First", "Then", "After that"];

/** The tasks that wait for one another, step by step, in the rows the list uses; the ones that wait for nothing are folded. */
function InOrder({ board, list, onOpen, onOpenChat }) {
  const rowOf = new Map(list.rows.map(row => [row.id, row]));
  const linked = new Set(board.edges.flatMap(edge => [edge.from, edge.to]));
  const steps = board.levels.map(level => level.filter(task => linked.has(task.id))).filter(level => level.length);
  const alone = board.tasks.filter(task => !linked.has(task.id));
  const rows = (tasks, number) => tasks.map(task => <ListRow key={task.id} row={rowOf.get(task.id)} number={number} onOpen={onOpen} onOpenChat={onOpenChat} />);
  return (
    <>
      {steps.map((level, index) => <Section key={index} title={STEPS[index] || `Step ${index + 1}`}>{rows(level, index + 1)}</Section>)}
      {alone.length ? <div className="nx-wk-folds"><Fold label={alone.length === 1 ? "1 task waits for nothing" : `${alone.length} tasks wait for nothing`}>{rows(alone, "")}</Fold></div> : null}
    </>
  );
}

const PANELS = { limits: "Limits and quiet hours", import: "Bring in a list", recipes: "Recipes", colleagues: "Colleagues", suggestions: "Suggestions", order: "What waits for what", checks: "Why something waits" };

export function NxNightShift({ tabs = null, folders = [], asked = null, open = "", onOpen: given = null, onOpenChat }) {
  const { status, summary: fresh, policy: rules, refresh } = useNightShift(true);
  const [last] = useState(lastList);
  const summary = fresh || last?.summary || null, policy = rules || last?.policy || null;
  const [own, setOwn] = useState(open);
  const opened = given ? open : own;
  const onOpen = given || setOwn;
  const [panel, setPanel] = useState(asked?.name || "");
  useEffect(() => { if (asked) setPanel(asked.name); }, [asked]);
  const [busy, setBusy] = useState("");
  const [all, setAll] = useState(false);
  const [teams, setTeams] = useState(() => local.get("work.teamTasks", false) === true);
  const [read, setRead] = useState(() => local.get("work.read", []));
  const [recap, setRecap] = useState(null);
  const rows = useMemo(() => workFolders(folders), [folders]);
  const board = useMemo(() => shapeBoard(summary?.tasks || [], { includeMissions: teams }), [summary, teams]);
  // A task asked for by its id opens even when it belongs to a team and the list leaves those out.
  const whole = useMemo(() => (opened && !board.byId.has(opened) ? shapeBoard(summary?.tasks || [], { includeMissions: true }) : board), [summary, board, opened]);
  // A task whose chat stopped to ask something is not being done: it needs an answer.
  const sessions = useNx(state => state.sessions), runs = useNx(state => state.runs);
  const waiting = useMemo(() => Object.values(sessions || {}).filter(chat => taskAttention(chat)?.kind === "needs_you")
    .map(chat => ({ sessionId: chat.id, runId: runs[chat.id]?.runId || chat.run?.runId || "" })), [sessions, runs]);
  const list = useMemo(() => awayList(whole, { recap, read, waiting }), [whole, recap, read, waiting]);
  const card = useMemo(() => morning(summary), [summary]);
  useTick(list.now.length > 0, 30000);
  // What each task said and which chat it used, from the saved recap of the last night. The list never waits for it.
  const over = board.tasks.filter(task => ["done", "needs_review", "running", "blocked"].includes(task.status) && task.runId).map(task => `${task.id}:${task.status}`).join();
  useEffect(() => {
    if (!over) return undefined;
    let alive = true;
    nightshift("recap", { scope: "latest-night" }).then(found => { if (alive) setRecap(found); }).catch(() => { /* the rows keep their own words */ });
    return () => { alive = false; };
  }, [over]);

  const run = async (key, action, payload, message) => {
    setBusy(key);
    try { await nightshift(action, payload); if (message) os.notify({ level: "success", message }); await refresh(); }
    catch (failure) { os.notify({ level: "warning", message: failure?.message || "That didn't reach your PC. Try again." }); }
    finally { setBusy(""); }
  };
  const limits = () => { onOpen(""); setPanel("limits"); };
  const start = ids => run("start", "start", { ids }, ids.length > 1 ? `Started ${ids.length} tasks. Each begins when there's room.` : "");
  const markRead = entries => setRead(current => { const next = [...new Set([...entries.map(readKey), ...current])].slice(0, 400); local.set("work.read", next); return next; });
  const toggle = () => run("pause", "resources", { paused: !policy?.paused }, policy?.paused ? "The list goes on." : "Paused. Whoever is working finishes first.");

  const row = opened ? list.rows.find(item => item.id === opened) : null;
  if (row) return <TaskView key={row.id} row={row} board={whole} onBack={() => onOpen("")} onChanged={refresh} onOpenChat={onOpenChat} onLimits={limits} />;
  if (panel) {
    const back = () => setPanel("");
    const body = {
      limits: () => <BudgetPanel policy={policy} summary={summary} onSaved={refresh} />,
      import: () => <ImportTasks folders={rows} onDone={refresh} />,
      recipes: () => <RecipesPanel onOpenChat={onOpenChat} />,
      colleagues: () => <ColleaguesPanel onChanged={refresh} />,
      suggestions: () => <><InitiativeCard revision={summary} onChanged={refresh} /><NightSuggestions revision={summary} onChanged={refresh} /></>,
      order: () => <InOrder board={board} list={list} onOpen={id => { back(); onOpen(id); }} onOpenChat={onOpenChat} />,
      checks: () => <SchedulerCard revision={summary} />,
    }[panel]();
    return (
      <ListPage label={PANELS[panel]} className="nx-wk-team" tools={<Button icon={ChevronLeft} onClick={back}>The whole list</Button>}
        onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented) { event.stopPropagation(); back(); } }}>
        <div className="nx-wk-goal"><h2>{PANELS[panel]}</h2></div>
        {body}
      </ListPage>
    );
  }

  const menu = (
    <span data-end=""><Menu label="More for this list" width={264} items={[
      policy ? { id: "pause", label: policy.paused ? "Go on with the list" : "Pause the list", icon: policy.paused ? Play : Pause, disabled: Boolean(busy), onSelect: () => void toggle() } : null,
      { id: "limits", label: PANELS.limits, icon: Gauge, onSelect: () => setPanel("limits") },
      { id: "checks", label: PANELS.checks, icon: CalendarClock, onSelect: () => setPanel("checks") },
      { id: "period", label: "Count the limits from now", icon: RotateCcw, disabled: Boolean(busy) || Boolean(card?.running.length), hint: card?.running.length ? "Someone is still working" : undefined, onSelect: () => void run("night", "begin", {}, "The limits count from now.") },
      "-",
      { id: "suggestions", label: PANELS.suggestions, icon: Lightbulb, onSelect: () => setPanel("suggestions") },
      { id: "import", label: PANELS.import, icon: Download, onSelect: () => setPanel("import") },
      { id: "recipes", label: PANELS.recipes, icon: BookOpen, onSelect: () => setPanel("recipes") },
      { id: "colleagues", label: PANELS.colleagues, icon: UsersRound, onSelect: () => setPanel("colleagues") },
      "-",
      board.tasks.some(task => task.needs.length) ? { id: "order", label: PANELS.order, icon: ListTree, onSelect: () => setPanel("order") } : null,
      board.missionCount ? { id: "teams", label: "Show what teams do here too", checked: teams, onSelect: () => { setTeams(!teams); local.set("work.teamTasks", !teams || null); } } : null,
    ]} /></span>
  );
  const lines = (entries, options = {}) => entries.map((entry, index) => <ListRow key={entry.id} row={entry} number={index + 1} onOpen={onOpen} onOpenChat={onOpenChat} busy={Boolean(busy)} {...options} />);
  const cut = entries => (all ? entries : entries.slice(0, SHOWN));
  const rest = entries => (entries.length > SHOWN ? <Button size="sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${entries.length}`}</Button> : null);
  const spent = card && !card.empty ? [card.workSeconds ? `${lasted(card.workSeconds * 1000)} of work` : "", card.newTokens ? `${compactTokens(card.newTokens)} new tokens` : ""].filter(Boolean).join(", ") : "";
  return (
    <ListPage label="A list for while you're away" tools={<>{tabs}{menu}</>}>
      <div className="nx-wk-hand">
        <p className="nx-page-hint">{howMany(policy)}</p>
        <AddTask board={board} folders={rows} policy={policy} ready={Boolean(fresh)} onLimits={limits} onAdded={() => void refresh()} />
      </div>
      {policy?.paused ? <p className="nx-wk-paused" role="status"><Pause size={15} aria-hidden="true" />The list is paused. Nothing new starts.<Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void toggle()}>Go on</Button></p> : null}
      {!fresh && last && status !== "loading" ? <p className="nx-wk-paused" role="status"><Moon size={15} aria-hidden="true" />Your PC isn't answering. This is the list as it last was.<Button size="sm" variant="outline" icon={RotateCcw} onClick={() => void refresh()}>Try again</Button></p> : null}
      {list.needs.length ? <Section title="Needs you">{lines(list.needs)}</Section> : null}
      {list.came.length ? <Section title="What came out" className="nx-wk-came" count={spent} action={<Button size="sm" onClick={() => markRead(list.came)}>Mark as read</Button>}>{lines(cut(list.came), { onRead: entry => markRead([entry]) })}</Section> : null}
      {list.now.length ? <Section title="Being done now">{lines(list.now)}</Section> : null}
      {list.next.length ? <Section title="Up next" action={list.held.length > 1 ? <Button size="sm" icon={Play} disabled={Boolean(busy)} onClick={() => void start(list.held.map(entry => entry.id))}>Start all {list.held.length}</Button> : rest(list.next)}>{lines(list.held.length > 1 ? list.next : cut(list.next), { onStart: start })}</Section> : null}
      {list.earlier.length ? <div className="nx-wk-folds"><Fold label={`Earlier, ${list.earlier.length}`}>{lines(list.earlier)}</Fold></div> : null}
      {summary && !list.rows.length ? <Empty icon={Moon} title="Nothing on the list" line="Write one task above and press Enter. Add as many as you like, then leave." /> : null}
      {!summary && status === "loading" ? <PaneLoading what="your list" shape="rows" compact onRetry={refresh} /> : null}
      {!summary && status !== "loading" ? <Empty icon={Moon} title="Your PC isn't answering" line="The list lives on your PC. What you write above stays here until it is back." action={<Button icon={RotateCcw} onClick={() => void refresh()}>Try again</Button>} /> : null}
    </ListPage>
  );
}
