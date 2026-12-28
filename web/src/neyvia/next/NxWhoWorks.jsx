import { useMemo, useState } from "react";
import { Eye, ListChecks, MessageSquare, Network, Square } from "lucide-react";
import { prettyModel } from "./nxModelLabel.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Empty, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { StatusDot } from "./nxPrimitives.jsx";
import { applyUiAction } from "./nxOsStore.js";
import { markForHarness } from "./nxMissionsModel.js";
import { overviewStateLabel, SOURCE_NAMES, workTeams } from "./nxAgentsOverviewModel.js";
import { NxMissionTimeline } from "./NxMissionTimeline.jsx";
import { rowMissionId } from "./nxMissionTimelineModel.js";
import { isShellActivity } from "./nxOverviewPresentation.js";
import { cutLine, tidyTitle } from "./nxLineWords.js";
import { when } from "./nxWhen.js";
import { PaneLoading } from "./NxPaneLoading.jsx";

const openPane = (kind, target = "") => kind === "app" ? applyUiAction("app.open", { app: target }) : applyUiAction("pane.show", { kind, target, placement: "full" });
const TALK = { messaged: "Wrote to", asked: "Asked", answered: "Answered", "waiting on": "Waits for" };
const DOTS = { working: "live", waiting: "gold", asking: "gold", failed: "red" };
const EARLIER = 6;
// Release QA M14: a row whose latest steps are still being read says so; only a read tail can report no step.
const activityLine = row => isShellActivity(row.activity) || /^stopped by (?:the )?owner/i.test(row.activity || "") ? "" : /^Activity unavailable:/i.test(row.activity || "") ? "Latest step not read yet" : row.activity || (row.activityPending ? "Reading its latest step…" : "");

function Member({ row, depth, now, onOpenChat, onAction, children = null }) {
  // A mission row (a Parallel run, a Conductor goal, a Mission plan) opens its timeline in place; read only while open.
  const mission = rowMissionId(row), [timeline, setTimeline] = useState(false);
  const open = row.sessionId ? () => onOpenChat(row.sessionId) : row.openTarget ? () => openPane(row.openTarget.kind, row.openTarget.target) : undefined;
  const dot = row.waitingOn ? "waiting" : DOTS[row.state], needs = ["waiting", "asking"].includes(row.state);
  // A helper nobody heard from is only a name: "Not started / unreported" says no more than leaving it out.
  const state = row.waitingOn ? `Waits for ${cutLine(row.waitingOn, 40)}` : row.state === "unknown" ? "" : overviewStateLabel(row);
  const items = [
    row.actions.watch && { id: "watch", label: "Watch it work", icon: Eye, onSelect: () => openPane("agentview", row.sessionId || row.runId) },
    row.actions.message && { id: "message", label: "Reply", icon: MessageSquare, onSelect: () => onAction("message", row) },
    mission && { id: "timeline", label: "Its timeline", icon: ListChecks, checked: timeline, onSelect: () => setTimeline(!timeline) },
    "-", row.actions.stop && { id: "stop", label: "Stop", icon: Square, danger: true, onSelect: () => onAction("stop", row) },
  ];
  return <Row className="nx-act-member" data-depth={Math.min(depth, 3)} title={tidyTitle(row.title)} where={row.model ? prettyModel(row.model) : ""} line={cutLine(activityLine(row), 160)} onOpen={open}
    mark={<ProviderMark id={markForHarness(row.app === "you" ? "neyvia" : row.app)} size={18} />} tone={row.state === "failed" ? "error" : needs ? "needs" : row.state === "working" ? "running" : ""}
    meta={<>{dot ? <StatusDot tone={dot} /> : null}{[state, row.state === "working" ? "" : when(row.lastActivityAt || row.startedAt, now)].filter(Boolean).join(", ")}</>}
    actions={items.some(item => item?.id) ? <Menu label={`More for ${row.title}`} items={items} /> : <span className="nx-act-nomenu" />}>
    {mission && timeline ? <NxMissionTimeline mission={mission} variant="inline" onOpenChat={onOpenChat} /> : null}
    {children}
  </Row>;
}

/** Chats that started others, each with its helpers under it, then who wrote to whom. */
export function NxWhoWorks({ data, error, now = Date.now(), onOpenChat, onAction }) {
  const { working, earlier, talks } = useMemo(() => workTeams(data), [data]);
  const unread = (data?.sources || []).filter(source => !source.available), pending = unread.some(source => /pending/i.test(source.error || ""));
  const broken = unread.filter(source => !/pending/i.test(source.error || ""));
  const member = ({ row, depth }, children) => <Member key={row.id} row={row} depth={depth} now={now} onOpenChat={onOpenChat} onAction={onAction}>{children}</Member>;
  // A team still at work shows everyone; one that is done is its lead, with its helpers behind one line.
  const ended = ([lead, ...helpers]) => member(lead, <Fold className="nx-act-more" label={`${helpers.length} ${helpers.length === 1 ? "helper" : "helpers"}`}><div>{helpers.map(one => member({ ...one, depth: one.depth - 1 }))}</div></Fold>);
  if (!data && error) return <p role="alert" className="nx-page-hint"><ErrorNotice error={error} /></p>;
  const none = !working.length && !earlier.length && !talks.length;
  if (none && (!data || data.loading || pending)) return <PaneLoading what="who works with whom" shape="rows" compact />;
  return <>
    {none ? <Empty icon={Network} title="Every chat works alone" line="When a chat starts helpers or writes to another chat, you see who does what here." /> : null}
    {working.length ? <Section title="Working">{working.map(team => team.map(one => member(one)))}</Section> : null}
    {earlier.length ? <Section title="Earlier">{earlier.slice(0, EARLIER).map(ended)}
      {earlier.length > EARLIER ? <Fold label={`${earlier.length - EARLIER} older`}><div>{earlier.slice(EARLIER).map(ended)}</div></Fold> : null}</Section> : null}
    {talks.length ? <Section title="Between chats">{talks.map((talk, index) => <Row key={index} title={tidyTitle(talk.from.title)} line={`${TALK[talk.kind] || talk.kind} ${tidyTitle(talk.to.title)}`} meta={when(talk.at, now)}
      onOpen={talk.from.sessionId ? () => onOpenChat(talk.from.sessionId) : undefined} />)}</Section> : null}
    {broken.length ? <p className="nx-page-hint" role="status">Could not read {broken.map(source => (SOURCE_NAMES[source.id] || source.id).toLowerCase()).join(", ")}.</p> : null}
  </>;
}
