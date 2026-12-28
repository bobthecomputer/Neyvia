import { useEffect, useMemo, useState } from "react";
import { Eye, LayoutDashboard, MessageSquare, MonitorPlay, ScanEye } from "lucide-react";

import "./nxRunDeck.css";
import "./nxWork.css";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Empty, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { AssetThumb, HelperView, RunBoard } from "./NxRunBoard.jsx";
import { markFor } from "./NxSidebarParts.jsx";
import { Story } from "./NxStory.jsx";
import { ListPage, StateWord } from "./NxWorkAsk.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { os } from "./nxOsStore.js";
import { Button, Icon, Segmented, local, useTick } from "./nxPrimitives.jsx";
import { ago, imageSources, layaState, rosterRows } from "./nxRunViewModel.js";
import { useRunView } from "./nxRunViewApi.js";
import { useNx } from "./nxStore.js";
import { modelLabel } from "./nxSubAgentModel.js";
import { when } from "./nxWhen.js";

// "Who's on it" (pane "runboard", target = a chat's id): everyone working on one chat, the pictures they made, its story
// and what was read off the screen. Without a chat it asks which one. RunAssets and AssetThumb show pictures in the chat.

export { AssetThumb };

const TABS = ["agents", "images", "story", "laya"];

/** The images one step of the chat made or looked at, right after it in the chat. */
export function RunAssets({ assets, sessionId, view }) {
  if (!assets?.length) return null;
  const shown = assets.slice(0, 8);
  return (
    <div className="nx-rv-inline" aria-label="Images from this step">
      {shown.map(asset => <AssetThumb key={asset.path} asset={asset} sessionId={sessionId} view={view} size="sm" />)}
      {assets.length > shown.length ? <span className="nx-rv-more">+{assets.length - shown.length}</span> : null}
    </div>
  );
}

/** LAYA in use: a chip that glows and scans while LAYA looks at the screen, a count once it has. */
export function LayaChip({ laya, onClick }) {
  if (!laya?.count && !laya?.active) return null;
  return (
    <button type="button" className={`nx-rv-laya${laya.active ? " is-active" : ""}`} onClick={onClick}
      title="LAYA is Neyvia's screen and vision layer: it looks at the screen, reads it and drives apps for the agent."
      aria-label={laya.active ? "LAYA is looking at the screen now" : `LAYA: ${laya.count} attempted, ${laya.succeeded || 0} succeeded, ${laya.failed || 0} failed`}>
      <span className="nx-rv-laya-eye" aria-hidden="true"><Icon as={ScanEye} size={13} /></span>
      <span>{laya.active ? "LAYA is looking" : `LAYA · ${laya.count} ${laya.count === 1 ? "attempt" : "attempts"}${laya.lastAt ? ` · Last attempt ${ago(laya.lastAt)}` : ""}`}</span>
    </button>
  );
}

function Gallery({ view, sessionId }) {
  const [from, setFrom] = useState(undefined);
  const sources = imageSources(view);
  const all = (view?.assets || []).filter(asset => asset.kind === "image");
  const picked = from === undefined || !sources.some(source => source.id === from) ? undefined : from;
  const assets = picked === undefined ? all : all.filter(asset => (asset.agent || null) === picked);
  if (!all.length) return <p className="nx-page-hint">No pictures yet. What this chat and its helpers draw, save or look at shows here.</p>;
  const name = sources.find(source => source.id === picked)?.label;
  return (
    <Section title={name ? `From ${name}` : "All pictures"} count={assets.length} action={sources.length > 1 ? <Menu text="Whose" size="sm" label="Whose pictures" items={[{ id: "all", label: "Everyone", checked: picked === undefined, onSelect: () => setFrom(undefined) }, "-", ...sources.map(source => ({ id: source.id ?? "chat", label: source.label, note: String(source.count), checked: picked === source.id, onSelect: () => setFrom(source.id) }))]} /> : null}>
      <div className="nx-rv-gallery">{assets.map(asset => <AssetThumb key={asset.path} asset={asset} sessionId={sessionId} view={view} size={picked === undefined ? "md" : "lg"} />)}</div>
    </Section>
  );
}

function LayaList({ laya, view }) {
  if (!laya.count) return <p className="nx-page-hint">Nothing was read off the screen yet. When an agent looks at the screen or drives an app, each look shows here.</p>;
  const name = id => (view?.agents || []).find(row => row.id === id)?.title;
  return (
    <Section title="Looks at the screen" count={laya.count}>
      {[...laya.steps].reverse().map(step => <Row key={`${step.agent || ""}:${step.itemId}`} mark={<Eye size={16} />} title={step.what || "Looked at the screen"} where={step.agent ? name(step.agent) || "a helper" : ""} tone={step.running ? "running" : ""}
        meta={<StateWord state={step.running ? "working" : step.outcome === "failed" ? "failed" : ""}>{step.running ? "Looking now" : `${step.outcome === "failed" ? "Failed" : step.outcome === "succeeded" ? "Done" : "Tried"}, ${when(step.at)}`}</StateWord>} />)}
    </Section>
  );
}

/** Opened without a chat: the chats that have someone on them now, then the latest ones. */
function WhichChat({ rows }) {
  const live = rows.filter(row => !row.archived && ["working", "waiting_approval", "waiting_input"].includes(row.status));
  const needs = row => row.status !== "working";
  const recent = rows.filter(row => !row.archived && !live.includes(row)).sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || ""))).slice(0, live.length ? 4 : 8);
  const list = found => found.map(row => <Row key={row.id} className="nx-wk-row" mark={<ProviderMark id={markFor(row)} size={18} />} title={row.title || "A chat without a name"} tone={row.status === "working" ? "running" : live.includes(row) ? "needs" : ""}
    meta={live.includes(row) ? <StateWord state={row.status === "working" ? "working" : "needs"}>{row.status === "working" ? "Working" : "Needs you"}</StateWord> : <span>{when(row.updated_at)}</span>} onOpen={() => os.showPane("runboard", row.id)} />);
  return (
    <ListPage label="Who's on it">
      <p className="nx-page-hint">Choose a chat to see every helper it started, what each one does and the pictures they made.</p>
      {live.some(needs) ? <Section title="Needs you">{list(live.filter(needs))}</Section> : null}
      {live.some(row => !needs(row)) ? <Section title="Working">{list(live.filter(row => !needs(row)))}</Section> : null}
      {recent.length ? <Section title={live.length ? "Earlier" : "Latest chats"}>{list(recent)}</Section> : null}
      {!rows.length ? <Empty icon={LayoutDashboard} title="No chats yet" line="Once a chat starts helpers, they show here." /> : null}
    </ListPage>
  );
}

const plural = (count, word) => `${count} ${word}`;

export function NxRunDeck({ sessionId, ThreadItems, rows: chats = [] }) {
  const session = useNx(state => state.sessions[sessionId]);
  const run = useNx(state => state.runs[sessionId]);
  const items = useNx(state => state.threads[sessionId]?.items);
  const working = Boolean(run && ["running", "starting", "waiting"].includes(run.state)) || session?.status === "working";
  const appName = session?.category === "connected" ? { codex: "Codex", "claude-code": "Claude Code", opencode: "OpenCode" }[session.app] || "Neyvia" : "Neyvia";
  const { view, status, error, stale, lastSuccessAt } = useRunView(sessionId, { working });
  const rows = useMemo(() => rosterRows(view), [view]);
  const laya = layaState(view, items);
  const images = (view?.assets || []).filter(asset => asset.kind === "image").length;
  const [tab, setTab] = useState(() => local.get(`rundeck.tab.${sessionId}`, "agents"));
  const [openId, setOpenId] = useState(() => local.get(`runboard.open.${sessionId}`, null));
  const open = id => { setOpenId(id); local.set(`runboard.open.${sessionId}`, id); };
  const pick = value => { setTab(value); local.set(`rundeck.tab.${sessionId}`, value); };
  // The crew panel ("This chat") opens this on its agents, sometimes with one agent's thread.
  useEffect(() => {
    const onOpen = event => { if (event.detail?.sessionId === sessionId) { pick("agents"); if (event.detail.open) open(event.detail.open); } };
    const onStory = event => { if (event.detail?.sessionId === sessionId) setTab("story"); };
    window.addEventListener("nx-runboard", onOpen);
    window.addEventListener("nx-story", onStory);
    return () => { window.removeEventListener("nx-runboard", onOpen); window.removeEventListener("nx-story", onStory); };
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps
  useTick(working, 1000);
  if (!sessionId) return <WhichChat rows={chats} />;
  if (!view) {
    return status === "error" ? <Empty icon={LayoutDashboard} title="This chat can't be read now" line={error ? <ErrorNotice error={error} /> : ""} action={<Button icon={MessageSquare} onClick={() => os.showPane("runboard", "")}>Choose another chat</Button>} />
      : <PaneLoading what="who is on this chat" shape="rows" />;
  }
  const shownTab = TABS.includes(tab) ? tab : "agents";
  const counts = view.counts || {};
  const live = !stale && (counts.running || 0);
  if (shownTab === "story") return <Story view={view} sessionId={sessionId} stale={stale} error={error} onBoard={() => pick("agents")} />;
  const opened = shownTab === "agents" && openId ? rows.find(row => row.id === openId) : null;
  if (opened) return <HelperView key={opened.id} row={opened} view={view} sessionId={sessionId} appName={appName} ThreadItems={ThreadItems} onBack={() => open(null)} />;
  const said = [counts.running ? plural(counts.running, "working") : "", counts.blocked ? plural(counts.blocked, "stuck") : "", counts.error ? plural(counts.error, "failed") : "", counts.interrupted ? plural(counts.interrupted, "stopped") : "", counts.done ? plural(counts.done, "finished") : ""].filter(Boolean).join(", ");
  return (
    <ListPage label="Who's on this chat" className={`nx-rundeck${laya.active && !stale ? " is-laya" : ""}${live ? " is-live" : ""}`} tools={<>
      <Segmented label="Show" value={shownTab} onChange={pick} options={[{ value: "agents", label: "Who", count: rows.length || undefined }, { value: "images", label: "Pictures", count: images || undefined }, { value: "story", label: "Story" }, ...(shownTab === "laya" ? [{ value: "laya", label: "Looks" }] : [])]} />
      <span data-end="" className="nx-wk-end">
        {laya.active && !stale ? <LayaChip laya={laya} onClick={() => pick("laya")} /> : null}
        <Menu label="More for this chat" items={[
          { id: "live", label: "Watch what it runs", icon: MonitorPlay, onSelect: () => os.showPane("live", sessionId) },
          { id: "laya", label: "Looks at the screen", icon: ScanEye, note: laya.count ? String(laya.count) : "", onSelect: () => pick("laya") },
          { id: "other", label: "Choose another chat", icon: MessageSquare, onSelect: () => os.showPane("runboard", "choose") },
        ]} />
      </span></>}>
      <header className="nx-wk-top"><div className="nx-wk-goal"><h2>{session?.title || "This chat"}</h2></div>{said ? <p className="nx-wk-state"><span>{said}</span></p> : null}
        {stale ? <p role="status" className="nx-page-hint">Last read {ago(lastSuccessAt)}{status === "error" ? ", and reading it again failed" : ""}. Who is still working isn't known until it answers.</p> : null}</header>
      {shownTab === "agents" ? <RunBoard view={view} rows={rows} sessionId={sessionId} appName={appName} model={session?.model ? modelLabel(session.model) : ""} items={items} working={!stale && Boolean(view.working)} onOpen={open} />
        : shownTab === "images" ? <Gallery view={view} sessionId={sessionId} /> : <LayaList laya={laya} view={view} />}
      {view.coverage?.complete === false ? <p className="nx-page-hint">Only the newest part of this long chat is read so far. Earlier helpers and pictures appear as the rest is read.</p>
        : view.coverage?.assets?.truncated ? <p className="nx-page-hint">{view.coverage.assets.shown} of {view.coverage.assets.observed} pictures and files shown.</p> : null}
    </ListPage>
  );
}
