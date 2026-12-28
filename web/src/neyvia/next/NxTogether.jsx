import { useEffect, useMemo, useState } from "react";
import { FilePen, Moon, SlidersHorizontal, Users } from "lucide-react";

import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { Empty, Menu, Row, Section } from "./NxPage.jsx";
import { AskBox, Choice, ListPage, Ring, StateWord, keepFolder, startFolder, workFolders } from "./NxWorkAsk.jsx";
import { TeamView } from "./NxTogetherRun.jsx";
import { RouteChoice } from "./NxWorkRoutes.jsx";
import { Button, local, useTick } from "./nxPrimitives.jsx";
import { planGoal, saveRoute, useRouting, useTeams } from "./nxTogetherApi.js";
import { canWrite, routesFor, rowLine, withWriting } from "./nxTogetherModel.js";
import { lastedSince, when } from "./nxWhen.js";
import { PaneLoading } from "./NxPaneLoading.jsx";

// "Several agents, one goal": say it in one sentence, read who does what, start it, and watch. The list under the box is
// every team on this PC, the ones that need you first. What an engine calls itself is never said here.

const SHOWN = 5;

/** A team as a row: how far, what was asked, where, what happens now. The whole row opens it. */
export function TeamRow({ team, onOpen }) {
  const live = ["working", "planning"].includes(team.state);
  const fact = live ? lastedSince(team.since) : ["needs", "ready", "failed"].includes(team.state) ? team.word : team.state === "finished" ? when(team.at) : `${team.word} ${when(team.at)}`;
  return (
    <Row className="nx-wk-row" mark={<Ring done={team.done} total={team.total} state={team.state} />} title={team.goal} where={team.project} line={rowLine(team)}
      tone={["needs", "ready"].includes(team.state) ? "needs" : team.state === "failed" ? "error" : live ? "running" : ""}
      meta={<StateWord state={team.state}>{fact}</StateWord>} onOpen={() => onOpen(team.id)} />
  );
}

function AskTeam({ folders, folder: given, onAsked, first }) {
  const rows = useMemo(() => workFolders(folders), [folders]);
  const [goal, setGoal] = useState(() => local.get("work.goal", ""));
  const [folder, setFolder] = useState(() => (given ? rows.find(row => row.path === given) || { path: given } : startFolder(rows)));
  const [more, setMore] = useState(false);
  const [checks, setChecks] = useState("");
  const [minutes, setMinutes] = useState("30");
  const [error, setError] = useState("");
  const [chooser, setChooser] = useState(0); // counts up to open the folder chooser from the notice
  const matrix = useRouting();
  const routes = useMemo(() => routesFor(matrix), [matrix]);
  useEffect(() => { if (!folder && rows[0]) setFolder(startFolder(rows)); }, [rows, folder]);
  const write = text => { setGoal(text); local.set("work.goal", text); setError(""); };
  const ask = async () => {
    if (!folder?.path) { setError({ title: "Choose a folder first", error: { message: "They all work in one folder on your PC. Choose it, then press Plan it." }, kind: "invalid", actionLabel: "Choose the folder", onAction: () => setChooser(count => count + 1) }); return; }
    setError(""); keepFolder(folder);
    onAsked("new");
    try {
      const id = await planGoal({ goal: goal.trim(), folder: folder.path, checks, minutes, routes });
      local.set("work.goal", null);
      onAsked(id, "new");
    } catch (failure) { local.set("work.fault", failure?.message || "That couldn't be planned."); onAsked("", "new"); }
  };
  useEffect(() => { const fault = local.get("work.fault", ""); if (fault) { setError(fault); local.set("work.fault", null); } }, []);
  // The builder was set to only read: the plan would finish with nothing made. Said once there is something to build.
  const stuck = goal.trim() && routes.executor && !canWrite(routes.executor);
  return (
    <AskBox label="What several agents should get done" placeholder="What should be true when it's done?" value={goal} onChange={write} onSubmit={() => void ask()} action="Plan it" error={error} focus={first}
      foot={<>
        <NxFolderPicker compact title="Choose a folder" value={folder?.path ? folder : null} recent={rows} openNow={chooser} onChange={value => { setFolder(value); setError(""); }} />
        <Button icon={SlidersHorizontal} aria-expanded={more} onClick={() => setMore(!more)}>{more ? "Fewer choices" : "More choices"}</Button>
      </>}
      note={stuck ? <p className="nx-wk-note">Whoever builds it can only read files now. <Button size="sm" variant="outline" onClick={() => void saveRoute("executor", withWriting(routes.executor, routes.runtimes)).catch(failure => setError(failure.message))}>Let it change files in this folder</Button></p> : null}
      more={more ? <>
        <Choice label="Check at the end" hint="One thing on each line"><textarea className="nx-input" rows={2} value={checks} placeholder="Every price matches the supplier's list" aria-label="Check at the end" onChange={event => setChecks(event.target.value)} /></Choice>
        <RouteChoice matrix={matrix} routes={routes} />
        <Choice label="Stop after"><label className="nx-wk-unit"><input className="nx-input" inputMode="numeric" value={minutes} aria-label="Stop after, in minutes" onChange={event => setMinutes(event.target.value)} />minutes</label></Choice>
      </> : null} />
  );
}

export function NxTogether({ tabs, folders, folder, open, onOpen, onPlan, onAway, onOpenChat }) {
  const { teams, groups, ready, fault } = useTeams();
  useTick(groups.working.length > 0, 30000);
  const [all, setAll] = useState(false);
  const opened = open ? [...groups.needs, ...groups.working, ...groups.earlier].find(row => row.id === open) || teams.find(row => row.id === open) : null;
  const menu = <span data-end=""><Menu label="More for several agents" items={[{ id: "plan", label: "Write the plan yourself", icon: FilePen, onSelect: () => onPlan("draft") }]} /></span>;
  if (open) return <TeamView key={open === "new" ? "new" : undefined} id={open} team={opened} ready={ready} onBack={() => onOpen("")} onOpen={onOpen} onPlan={onPlan} onOpenChat={onOpenChat} />;
  const nothing = ready && !teams.length;
  const earlier = all ? groups.earlier : groups.earlier.slice(0, SHOWN);
  const rows = list => list.map(row => <TeamRow key={row.id} team={row} onOpen={onOpen} />);
  return (
    <ListPage label="Several agents, one goal" tools={<>{tabs}{menu}</>}>
      <div className="nx-wk-hand">
        <p className="nx-page-hint">They split it up, work at once and check each other. You read the plan first.</p>
        <AskTeam folders={folders} folder={folder} first={Boolean(folder)} onAsked={onOpen} />
      </div>
      {groups.needs.length ? <Section title="Needs you">{rows(groups.needs)}</Section> : null}
      {groups.working.length ? <Section title="Working">{rows(groups.working)}</Section> : null}
      {groups.earlier.length ? (
        <Section title="Earlier" action={groups.earlier.length > SHOWN ? <Button size="sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${groups.earlier.length}`}</Button> : null}>{rows(earlier)}</Section>
      ) : null}
      {!ready && !fault && !teams.length ? <PaneLoading what="your teams" shape="rows" compact /> : null}
      {nothing && !fault ? <Empty icon={Users} title="No team yet" line="Write one sentence above, choose the folder and press Enter. The team you get shows here." action={<Button icon={Moon} onClick={onAway}>I only need one agent, later</Button>} /> : null}
      {fault ? <Empty icon={Users} title="Your PC isn't answering" line="Teams run on your PC. This fills in by itself when it is back." /> : null}
    </ListPage>
  );
}
