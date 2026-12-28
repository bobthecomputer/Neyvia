import { useState } from "react";
import { Image as ImageIcon, MonitorPlay, Newspaper, Rows3, X } from "lucide-react";

import "./nxCrewPanel.css";
import { openChat } from "./NxSubAgents.jsx";
import { AssetThumb } from "./NxRunBoard.jsx";
import { Fold, Menu, Row, Section } from "./NxPage.jsx";
import { local, StatusDot, useTick } from "./nxPrimitives.jsx";
import { TaskProgress } from "./NxRunProgress.jsx";
import { useNx } from "./nxStore.js";
import { os } from "./nxOsStore.js";
import { useRunView } from "./nxRunViewApi.js";
import { actionWords, agentImages, boardLanes, headline, removable, rosterRows } from "./nxRunViewModel.js";
import { WorkStatus, useWorkStatus } from "./NxWorkStatus.jsx";
import { liveWork } from "./nxLiveWorkModel.js";

// The helpers one chat started, beside that chat: who needs you, who is working, who waits; finished ones fold away.
// Pressing a helper opens its own chat. Its latest news, its steps and taking it off the list are in its menu.

const TONE = { live: "live", gold: "needs", red: "red", waiting: "waiting", muted: "waiting" };

/** Open "Who's on it" beside the chat (its own screen), optionally with one agent's thread open (RunBoard listens). */
export function openBoard(sessionId, agentId = null, tab = "agents") {
  if (agentId) local.set(`runboard.open.${sessionId}`, agentId);
  local.set(`rundeck.tab.${sessionId}`, tab);
  os.showPane("runboard", sessionId);
  window.dispatchEvent(new CustomEvent("nx-runboard", { detail: { sessionId, open: agentId } }));
}

/** A worker title without the briefing's own "Title:" label. */
const plainTitle = value => String(value || "").replace(/^\s*title\s*:\s*/i, "").trim();

/** A clock only from a start on record: "7 min", "1 h 12 min"; nothing when the start is unknown or too old to trust. */
function elapsedSince(startedAt) {
  const begun = typeof startedAt === "number" ? startedAt * (startedAt < 1e12 ? 1000 : 1) : Date.parse(startedAt || "");
  if (!Number.isFinite(begun)) return "";
  const span = Date.now() - begun;
  if (span < 0 || span > 6 * 3600 * 1000) return "";
  const minutes = Math.floor(span / 60000);
  if (minutes < 1) return "";
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

function CrewRow({ row, view, sessionId, open, onToggle, onRemove }) {
  const { work } = row;
  const step = actionWords(row.lastAction);
  const news = headline(row.lastOutput, 240);
  const images = open ? agentImages(view, row.id) : [];
  const name = plainTitle(row.title) || "Helper";
  const line = work.moving ? step || "Getting started" : news.head || step || work.label;
  const said = work.moving ? elapsedSince(row.startedAt) : line === work.label ? "" : work.label;
  const board = row.readable ? () => openBoard(sessionId, row.id) : null;
  return (
    <Row className="nx-crew-row" data-nx-crew={row.id} mark={<StatusDot tone={TONE[work.tone] || "waiting"} pulse={work.moving} />} title={name} where={row.nickname || ""} line={line}
      tone={["needs", "red"].includes(TONE[work.tone]) ? TONE[work.tone] : ""} meta={said ? <span>{said}</span> : null}
      onOpen={row.childId ? () => openChat(row.childId) : board || (() => onToggle(row.id))}
      actions={<Menu size="sm" label={`More about ${name}`} items={[
        { id: "news", label: open ? "Hide its latest news" : "Show its latest news", icon: Newspaper, onSelect: () => onToggle(row.id) },
        board ? { id: "steps", label: "Everything it did", icon: Rows3, onSelect: board } : null,
        removable(row) ? { id: "remove", label: "Take it off this list", hint: "The helper and its chat stay", icon: X, onSelect: () => onRemove(row.id) } : null,
      ]} />}>
      {open ? (
        <div className="nx-crew-more">
          {news.head ? <p><strong>{news.head}</strong>{news.rest ? ` ${news.rest}` : ""}</p> : null}
          <TaskProgress row={row} />
          <p>Runs on {work.current}{work.next && work.next !== work.current ? `, next ${work.next}` : ""}</p>
          {images.length ? (
            <div className="nx-crew-images">
              {images.slice(0, 6).map(asset => <AssetThumb key={asset.path} asset={asset} sessionId={sessionId} view={view} size="tile" />)}
            </div>
          ) : null}
        </div>
      ) : null}
    </Row>
  );
}

/** The helpers of a chat; nothing when the chat started none. */
export function NxCrewPanel({ session }) {
  const sessionId = session?.id;
  const lead = useWorkStatus(session);
  const childSessions = useNx(state => state.sessions);
  const childRuns = useNx(state => state.runs);
  const childThreads = useNx(state => state.threads);
  const { view } = useRunView(sessionId, { working: lead.active });
  const rows = rosterRows(view).map(row => {
    const child = childSessions[row.childId];
    const work = liveWork(child || { ...row, nextSettings: { model: row.nextModel || "Model not reported", effort: row.nextEffort }, workObservedAt: view.stale ? 0 : view.readAt, inventory_stale: view.stale },
      childRuns[row.childId], childThreads[row.childId], { next: local.get(`choice.${row.childId}`, {}) });
    const status = work.moving ? "running" : work.kind === "waiting_user" ? "waiting_input" : work.kind === "error" ? "error"
      : work.kind === "unknown" ? "unknown" : work.kind === "waiting" ? "waiting" : ["done", "interrupted"].includes(row.status) ? row.status : "idle";
    return { ...row, status, work };
  });
  const [openId, setOpenId] = useState(null);
  const [hidden, setHidden] = useState(() => local.get(`runboard.hidden.${sessionId}`, []));
  useTick(Boolean(view?.counts?.running), 5000);
  const lanes = boardLanes(rows, { order: local.get(`runboard.order.${sessionId}`, []), hidden });
  if (!sessionId || !rows.length) return null;
  const [running, attention, unknown, done] = lanes;
  // A stopped agent was stopped on purpose (by the person or the lead), so it folds away with the finished ones;
  // only failures and blocks ask the person for a look (4 Nov: four stopped plan workers read "5 need a look").
  const needs = attention.rows.filter(row => ["error", "blocked", "waiting_input", "waiting_approval"].includes(row.status));
  const waiting = attention.rows.filter(row => row.status === "waiting");
  const settled = [...done.rows, ...attention.rows.filter(row => row.status === "interrupted")];
  const images = (view.assets || []).filter(asset => asset.kind === "image").length;
  const remove = id => { const next = [...hidden, id]; setHidden(next); local.set(`runboard.hidden.${sessionId}`, next); };
  const rowOf = entry => <CrewRow key={entry.id} row={entry} view={view} sessionId={sessionId} open={openId === entry.id} onToggle={id => setOpenId(now => (now === id ? null : id))} onRemove={remove} />;
  const more = <Menu size="sm" label="More about the helpers" items={[
    { id: "board", label: "Open it bigger", icon: Rows3, onSelect: () => openBoard(sessionId) },
    { id: "live", label: "What runs right now", icon: MonitorPlay, onSelect: () => os.showPane("live", sessionId) },
    images ? { id: "images", label: "Every picture they made", note: String(images), icon: ImageIcon, onSelect: () => openBoard(sessionId, null, "images") } : null,
  ]} />;
  const groups = [["Needs you", needs], ["Working", running.rows], ["Waiting", waiting], ["No news lately", unknown.rows]].filter(([, list]) => list.length);
  return (
    <section className="nx-crew" aria-label="Helpers in this chat">
      {groups.map(([title, list], index) => <Section key={title} title={title} action={index ? null : more}>{list.map(rowOf)}</Section>)}
      {settled.length ? (
        <Section title={groups.length ? "" : "Helpers"} action={groups.length ? null : more}>
          <Fold label={`Finished or stopped, ${settled.length}`}>{settled.map(rowOf)}</Fold>
        </Section>
      ) : null}
      <p className="nx-crew-lead">This chat leads them. <WorkStatus session={session} models /></p>
    </section>
  );
}
