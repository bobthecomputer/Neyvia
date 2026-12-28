import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ChevronLeft, EyeOff, MessageSquare } from "lucide-react";

import "./nxRunBoard.css";
import "./nxWork.css";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Viewer, useSource } from "./NxMedia.jsx";
import { Fold, Menu, Page, Row, Section } from "./NxPage.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { ProgressMap, ProgressTrack, TaskProgress } from "./NxRunProgress.jsx";
import { SubAgentDetail, openChat } from "./NxSubAgents.jsx";
import { StateWord } from "./NxWorkAsk.jsx";
import { Button, local } from "./nxPrimitives.jsx";
import { actionWords, agentImages, assetAttachment, assetSource, boardLanes, cardRow, headline, intentWords, nudgeCard, removable } from "./nxRunViewModel.js";
import { clock } from "./nxSubAgentModel.js";
import { when } from "./nxWhen.js";

// Who is on one chat: the agent that runs it, then every helper it started, the ones that stopped first. A row says who,
// what it does now or said last, and how long. Opening one shows its own thread, its pictures and a box to write to it.

const MARK = { "Claude Code": "claude", Codex: "codex", Neyvia: "neyvia", OpenCode: "opencode" };
const STATE = {
  running: ["Working", "working"], thinking: ["Working", "working"], idle: ["Idle", ""], unknown: ["Not heard from", ""], done: ["Finished", ""], interrupted: ["Stopped", "needs"],
  error: ["Failed", "failed"], blocked: ["Stuck", "failed"], waiting: ["Waiting", "needs"], waiting_input: ["Needs you", "needs"], waiting_approval: ["Needs you", "needs"],
};
const stateOf = row => STATE[row.status] || STATE.unknown;
const LANE_TITLES = { attention: "Stopped or stuck", running: "Working", unknown: "Not heard from lately", done: "Finished" };
const LANE_ORDER = ["attention", "running", "unknown", "done"];
const FOLD_OVER = 5;

const assetCaption = (asset, view) => {
  const from = assetSource(asset, view);
  return `${asset.name}${from ? ` · ${from}` : ""} · ${asset.path}`;
};

/** Every image of the chat, oldest first, as viewer entries, and where `asset` is among them. */
function chatGallery(view, asset) {
  const images = (view?.assets || []).filter(row => row.kind === "image" && row.mediaRef);
  const list = images.some(row => row.path === asset.path) ? images : [...images, asset];
  const ordered = [...list].sort((a, b) => String(a.at || "").localeCompare(String(b.at || "")));
  return {
    items: ordered.map(row => ({ key: row.mediaRef || row.path, attachment: assetAttachment(row), alt: row.name, caption: assetCaption(row, view) })),
    index: Math.max(0, ordered.findIndex(row => row.path === asset.path)),
  };
}

/** One image: its thumbnail, opening full size with where it came from, stepping through the chat's other images. */
export function AssetThumb({ asset, sessionId, view, size = "md" }) {
  const thumb = useSource(sessionId, assetAttachment(asset, { thumb: true }));
  const full = useSource(sessionId, assetAttachment(asset));
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const from = assetSource(asset, view);
  const label = `${asset.name}${from ? `, ${from}` : ""}`;
  const src = thumb || (asset.thumbRef ? null : full); // no thumbnail made yet: the image itself
  if (failed) return null;
  return (
    <>
      <button type="button" className={`nx-rv-thumb is-${size}${src ? "" : " is-loading"}`} onClick={() => (full || src) && setOpen(chatGallery(view, asset))}
        aria-label={`Open ${label} full size`} title={`${label} · ${asset.path}`}>
        {src ? <img src={src} alt="" loading="lazy" decoding="async" onError={() => setFailed(true)} /> : null}
        {from && size === "md" ? <span className="nx-rv-thumb-from">{from.replace(/^from /, "")}</span> : null}
        {size === "lg" ? <span className="nx-rv-thumb-name">{asset.name}</span> : null}
      </button>
      {open ? <Viewer src={full || src} alt={label} caption={assetCaption(asset, view)} {...open} sessionId={sessionId} onClose={() => setOpen(false)} /> : null}
    </>
  );
}

/** What a helper does now, or the last thing it said: one sentence. */
function lineOf(row) {
  const news = headline(row.lastOutput), step = actionWords(row.lastAction);
  if (row.status === "running") return (row.lastActionRunning && step) || news.head || step || "Getting started";
  return news.head || step || intentWords(row.opening).replace(/^I['’]ll\s+|^I will\s+/i, "") || "It left nothing to read here";
}

function factOf(row, now) {
  const [word, state] = stateOf(row);
  const span = clock(cardRow(row), now);
  if (state === "working") return span || word;
  if (row.status === "done") return span ? `Finished in ${span}` : `Finished ${when(row.endedAt || row.lastAt || row.lastActiveAt, now)}`;
  const at = row.lastActiveAt || row.endedAt || row.lastAt;
  return at ? `${word} ${when(at, now)}` : word;
}

function HelperRow({ row, view, now, onOpen, onRemove, onMove }) {
  const state = stateOf(row)[1];
  const parent = row.parentAgent ? (view?.agents || []).find(agent => agent.id === row.parentAgent)?.title : "";
  return (
    <Row className="nx-wk-row" data-nx-board-card={row.id} mark={<ProviderMark id={MARK[row.harness] || "neyvia"} size={18} />} title={row.title} where={parent ? `for ${parent}` : row.harness} line={lineOf(row)}
      tone={{ working: "running", failed: "error" }[state] || state} meta={<StateWord state={state}>{factOf(row, now)}</StateWord>} onOpen={() => onOpen(row.id)}
      actions={<Menu label={`More for ${row.title}`} items={[
        row.childId ? { id: "chat", label: "Open its chat", icon: MessageSquare, onSelect: () => openChat(row.childId) } : null,
        { id: "up", label: "Move up", icon: ArrowUp, onSelect: () => onMove(row.id, -1) }, { id: "down", label: "Move down", icon: ArrowDown, onSelect: () => onMove(row.id, 1) },
        removable(row) ? { id: "hide", label: "Take it off this list", icon: EyeOff, onSelect: () => onRemove(row.id) } : null,
      ]} />} />
  );
}

/** The lead's own state from the chat's items: its newest step and the first sentence of what it last said. */
function leadOf(items, working) {
  let step = "", said = "", running = false;
  for (let index = items.length - 1; index >= 0 && (!step || !said); index -= 1) {
    const item = items[index];
    const data = item?.data || {};
    if (!step && item?.kind === "tool" && !data.agentActivity) { step = actionWords(data.category === "command" ? String(data.command || data.input || "").split(/\r?\n/)[0] : data.title || data.name); running = data.status === "running"; }
    if (!said && item?.kind === "assistant" && String(data.text || "").trim()) said = headline(String(data.text), 220).head;
  }
  return (working && running && step) || said || step;
}

/** One helper, opened: its thread and a box to write to it. */
export function HelperView({ row, view, sessionId, appName, ThreadItems, onBack }) {
  const card = useMemo(() => cardRow(row), [row]);
  const now = Date.now();
  const images = agentImages(view, row.id);
  const intent = intentWords(row.opening).replace(/^I['’]ll\s+|^I will\s+/i, "");
  return (
    <Page label={row.title} className="nx-wk-team" data-nx-board-card={row.id} onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented && !event.target.closest?.("textarea, input")) { event.stopPropagation(); onBack(); } }}
      tools={<><Button icon={ChevronLeft} onClick={onBack}>Everyone on it</Button>{row.childId ? <span data-end=""><Button icon={MessageSquare} onClick={() => openChat(row.childId)}>Open its chat</Button></span> : null}</>}>
      <header className="nx-wk-top">
        <div className="nx-wk-goal"><h2 title={row.path || undefined}>{row.title}</h2></div>
        <p className="nx-wk-state"><StateWord state={stateOf(row)[1]}>{factOf(row, now)}</StateWord><span>{[row.harness, row.nickname].filter(Boolean).join(", ")}</span>{row.toolCount > 0 ? <span>{row.toolCount} {row.toolCount === 1 ? "step" : "steps"}</span> : null}</p>
        {intent ? <p className="nx-wk-asked">{intent}</p> : null}
        <ProgressTrack row={row} now={now} /><TaskProgress row={row} now={now} />
      </header>
      {row.readError ? <p className="nx-wk-fault" role="alert"><ErrorNotice error={row.readError} /></p> : null}
      {images.length ? <Section title="Pictures" count={images.length}><div className="nx-rv-gallery">{images.map(asset => <AssetThumb key={asset.path} asset={asset} sessionId={sessionId} view={view} />)}</div></Section> : null}
      {card.readable ? <Section title="What it said and did" className="nx-rb-thread"><SubAgentDetail row={card} parentId={sessionId} lead={appName} ThreadItems={ThreadItems} appName={appName} /></Section> : null}
    </Page>
  );
}

/** Everyone on one chat. */
export function RunBoard({ view, rows, sessionId, appName, model, items = [], working, onOpen }) {
  const [order, setOrder] = useState(() => local.get(`runboard.order.${sessionId}`, []));
  const [hidden, setHidden] = useState(() => local.get(`runboard.hidden.${sessionId}`, []));
  const lanes = useMemo(() => boardLanes(rows, { order, hidden }), [rows, order, hidden]);
  const removed = rows.filter(row => hidden.includes(row.id) && removable(row));
  const save = (key, set) => next => { set(next); local.set(`runboard.${key}.${sessionId}`, next); };
  const saveOrder = save("order", setOrder), saveHidden = save("hidden", setHidden);
  const now = Date.now();
  const said = useMemo(() => leadOf(items, working), [items, working]);
  const list = found => found.map(row => <HelperRow key={row.id} row={row} view={view} now={now} onOpen={onOpen} onRemove={id => saveHidden([...hidden, id])} onMove={(id, step) => saveOrder(nudgeCard(rows, order, id, step))} />);
  return (
    <>
      <Section title="Runs this chat">
        <Row className="nx-wk-row" mark={<ProviderMark id={MARK[appName] || "neyvia"} size={18} />} title={appName} where={model} line={said} tone={working ? "running" : ""} meta={<StateWord state={working ? "working" : ""}>{working ? "Working" : view?.stale ? "Not heard from" : "Not working now"}</StateWord>} onOpen={() => openChat(sessionId)} />
      </Section>
      {LANE_ORDER.map(key => lanes.find(lane => lane.key === key)).filter(lane => lane?.rows.length).map(lane => (lane.key === "done" && lane.rows.length > FOLD_OVER ? (
        <div className="nx-wk-folds" key={lane.key}><Fold label={`Finished, ${lane.rows.length}`}>{list(lane.rows)}</Fold></div>
      ) : (
        <Section key={lane.key} title={LANE_TITLES[lane.key]} action={lane.key !== "running" && lane.rows.length > 1 ? <Button size="sm" onClick={() => saveHidden([...new Set([...hidden, ...lane.rows.map(row => row.id)])])}>Take them off the list</Button> : null}>{list(lane.rows)}</Section>
      )))}
      {!rows.length ? <p className="nx-page-hint">It works alone so far. Every helper it starts gets a row here.</p> : null}
      {removed.length ? <p className="nx-wk-note"><span>{removed.length} taken off this list.</span><Button size="sm" onClick={() => saveHidden([])}>Bring {removed.length === 1 ? "it" : "them"} back</Button></p> : null}
      {rows.length > 1 ? <div className="nx-wk-folds"><Fold label="When each one worked"><ProgressMap rows={rows} onFind={onOpen} /></Fold></div> : null}
    </>
  );
}
