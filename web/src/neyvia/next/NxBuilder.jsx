import { useMemo, useState } from "react";
import { ChevronLeft, FolderOpen, History, SquarePen, Users } from "lucide-react";

import "./nxWork.css";
import { ProviderMark } from "./ProviderMark.jsx";
import { Empty, Menu, Row, Section } from "./NxPage.jsx";
import { markFor } from "./NxSidebarParts.jsx";
import { TeamRow } from "./NxTogether.jsx";
import { ListPage, StateWord } from "./NxWorkAsk.jsx";
import { os } from "./nxOsStore.js";
import { Button, useTick } from "./nxPrimitives.jsx";
import { chatAsks } from "./nxOverviewPresentation.js";
import { placeSession } from "./nxSidebarModel.js";
import { useTeams } from "./nxTogetherApi.js";
import { lastedSince, when } from "./nxWhen.js";

// "Projects" (pane "builder", target = a project's folder): every folder you work in, the ones that need you first, and
// inside one its chats and teams. The shape is the same as the rest of "Work on its own": a row, one fact, one press.

const SHOWN = 8;
const clean = path => String(path || "").replace(/[\\/]+$/, "").replace(/\\/g, "/").toLowerCase();
const more = (titles, verb, verbs) => (titles.length === 1 ? `“${titles[0]}” ${verb}` : `“${titles[0]}” and ${titles.length - 1} more ${verbs}`);
const newest = (a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || ""));

function projectsFrom(rows, teams, now) {
  const found = new Map();
  for (const row of rows) {
    if (row.archived) continue;
    const place = placeSession(row);
    if (place.group !== "project") continue;
    const key = place.project.toLowerCase();
    const project = found.get(key) || { key, name: place.project, path: place.path, chats: [], needs: [], running: [] };
    project.chats.push(row);
    if (chatAsks(row, now)) project.needs.push(row);
    else if (row.status === "working") project.running.push(row);
    found.set(key, project);
  }
  for (const project of found.values()) {
    project.chats.sort(newest);
    project.latest = project.chats[0];
    project.teams = teams.filter(team => clean(team.folder) === clean(project.path));
    const waiting = project.teams.filter(team => ["needs", "ready"].includes(team.state)), working = project.teams.filter(team => ["working", "planning"].includes(team.state));
    project.state = project.needs.length || waiting.length ? "needs" : project.running.length || working.length ? "working" : "quiet";
    const title = row => row.title || "A chat without a name";
    project.line = project.needs.length ? more(project.needs.map(title), "needs you", "need you")
      : waiting.length ? more(waiting.map(team => team.goal), "waits for you", "wait for you")
        : project.running.length ? more(project.running.map(title), "is working", "are working")
          : working.length ? more(working.map(team => team.goal), "is working", "are working") : title(project.latest);
  }
  return [...found.values()].sort((a, b) => newest(a.latest, b.latest));
}

function ChatRow({ row, now, onOpenChat }) {
  const failed = row.status === "failed";
  const state = chatAsks(row, now) ? (failed ? "failed" : "needs") : row.status === "working" ? "working" : "";
  return <Row className="nx-wk-row" mark={<ProviderMark id={markFor(row)} size={18} />} title={row.title || "A chat without a name"} onOpen={() => onOpenChat(row.id)} tone={{ working: "running", failed: "error" }[state] || state}
    meta={state ? <StateWord state={state}>{state === "working" ? lastedSince(row.status_since) || "Working" : failed ? "Stopped" : "Needs you"}</StateWord> : <span>{when(row.updated_at)}</span>} />;
}

function Project({ project, now, onBack, onOpenChat, onNewChat }) {
  const [all, setAll] = useState(false);
  const busy = new Set([...project.needs, ...project.running].map(row => row.id));
  const chats = project.chats.filter(row => !busy.has(row.id));
  const list = rows => rows.map(row => <ChatRow key={row.id} row={row} now={now} onOpenChat={onOpenChat} />);
  const handOver = () => os.showPane("mission", `new:${project.path}`);
  return (
    <ListPage label={project.name} className="nx-wk-team" onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented) { event.stopPropagation(); onBack(); } }} tools={<>
      <Button icon={ChevronLeft} onClick={onBack}>All projects</Button>
      <span data-end="" className="nx-wk-end">
        <Button variant="outline" icon={SquarePen} onClick={() => onNewChat({ folder: { path: project.path, name: project.name } })}>New chat here</Button>
        <Menu label={`More for ${project.name}`} items={[
          { id: "team", label: "Several agents, one goal", icon: Users, onSelect: handOver },
          { id: "replay", label: "Play back its latest chat", icon: History, onSelect: () => os.showPane("replay", project.latest.id) },
        ]} />
      </span></>}>
      <header className="nx-wk-top"><div className="nx-wk-goal"><h2>{project.name}</h2></div><p className="nx-wk-state"><span title={project.path}>{project.path}</span>{project.latest?.git_branch ? <span>{project.latest.git_branch}</span> : null}</p></header>
      {project.needs.length ? <Section title="Needs you">{list(project.needs)}</Section> : null}
      {project.running.length ? <Section title="Working">{list(project.running)}</Section> : null}
      {project.teams.length ? <Section title="Teams">{project.teams.map(team => <TeamRow key={team.id} team={{ ...team, project: "" }} onOpen={id => os.showPane("mission", id)} />)}</Section> : null}
      {chats.length ? <Section title={busy.size ? "Other chats" : "Chats"} action={chats.length > SHOWN ? <Button size="sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${chats.length}`}</Button> : null}>{list(all ? chats : chats.slice(0, SHOWN))}</Section> : null}
    </ListPage>
  );
}

export function NxBuilder({ rows, target = "", onOpenChat, onNewChat }) {
  const { groups } = useTeams();
  const [all, setAll] = useState(false);
  const now = Date.now();
  useTick(rows.some(row => row.status === "working"), 30000);
  const projects = useMemo(() => projectsFrom(rows, [...groups.needs, ...groups.working, ...groups.earlier], now), [rows, groups]); // eslint-disable-line react-hooks/exhaustive-deps
  const open = target ? projects.find(project => clean(project.path) === clean(target) || project.key === String(target).toLowerCase()) : null;
  if (open) return <Project key={open.key} project={open} now={now} onBack={() => os.showPane("builder", "")} onOpenChat={onOpenChat} onNewChat={onNewChat} />;
  const of = state => projects.filter(project => project.state === state);
  const quiet = of("quiet");
  const list = found => found.map(project => (
    <Row key={project.key} className="nx-wk-row" mark={<FolderOpen size={18} aria-hidden="true" />} title={project.name} line={project.line} tone={{ needs: "needs", working: "running" }[project.state] || ""}
      meta={project.state === "quiet" ? <span>{when(project.latest.updated_at)}</span> : <StateWord state={project.state}>{project.state === "needs" ? "Needs you" : "Working"}</StateWord>} onOpen={() => os.showPane("builder", project.path || project.key)} />
  ));
  return (
    <ListPage label="Projects">
      {of("needs").length ? <Section title="Needs you">{list(of("needs"))}</Section> : null}
      {of("working").length ? <Section title="Working">{list(of("working"))}</Section> : null}
      {quiet.length ? <Section title={projects.length > quiet.length ? "Quiet" : "All projects"} action={quiet.length > SHOWN ? <Button size="sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${quiet.length}`}</Button> : null}>{list(all ? quiet : quiet.slice(0, SHOWN))}</Section> : null}
      {!projects.length ? <Empty icon={FolderOpen} title="No project yet" line="A folder shows here when it holds a code project and a chat works in it." action={<Button variant="primary" icon={SquarePen} onClick={() => onNewChat({})}>New chat</Button>} /> : null}
    </ListPage>
  );
}
