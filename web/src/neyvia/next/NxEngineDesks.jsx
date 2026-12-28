// Unity and Roblox inside Game Studio: your projects on the left, and for the open one whether it works, what the last
// run looked like, and one button that really plays it (hidden, nothing on screen).
import { useCallback, useEffect, useState } from "react";
import { Box, Copy, ExternalLink, FolderOpen, Gamepad2, MessageSquare, Play, Plus, RefreshCw, SearchCheck, Square, SquarePlay, Wrench } from "lucide-react";

import { AddForm, Facts, Jobs, Loading, Problem, Shot, Verdict, askAgent, usePress } from "./NxDesk.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Find, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { pressDesk, shortFolder, useDesk } from "./nxDeskApi.js";
import { Button, Icon, local, useTick } from "./nxPrimitives.jsx";
import { reportAppState } from "./nxBus.js";
import { os } from "./nxOsStore.js";
import { when } from "./nxWhen.js";

function usePicked(app, rows) {
  const [picked, setPicked] = useState(() => local.get(`desk.pick.${app}`, ""));
  const current = rows.find(row => row.path === picked) || rows[0] || null;
  const pick = path => { setPicked(path); local.set(`desk.pick.${app}`, path); };
  return [current, pick];
}

/** The verdict on what is selected, asked again whenever that changes. */
function useVerdict(app, args, stamp) {
  const [verdict, setVerdict] = useState(null);
  const key = args ? JSON.stringify(args) : "";
  useEffect(() => {
    let alive = true;
    setVerdict(null);
    if (!key) return undefined;
    pressDesk(app, "judge", JSON.parse(key)).then(
      next => { if (alive) setVerdict(next); },
      () => { if (alive) setVerdict(null); });
    return () => { alive = false; };
  }, [app, key, stamp]);
  return verdict;
}

const matches = (find, ...texts) => !find.trim() || texts.join(" ").toLowerCase().includes(find.trim().toLowerCase());
const pathItems = path => [
  { id: "files", label: "Show it in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", path) },
  { id: "path", label: "Copy its path", icon: Copy, onSelect: () => navigator.clipboard?.writeText(path) },
];

/** `others`: the rest of the list (your games, the other editors). `bridge`: the step-by-step editor tools, folded. */
export function UnityDesk({ session, nav, onShowChat, others = null, bridge = null }) {
  const { data, error, reload } = useDesk("unity");
  const projects = data?.projects || [];
  const [project, pick] = usePicked("unity", projects);
  const [runName, setRunName] = useState("");
  const [making, setMaking] = useState(false);
  const [showing, setShowing] = useState("work");
  const [find, setFind] = useState("");
  const [looking, setLooking] = useState(false);
  const lookAgain = () => { setLooking(true); void reload().finally(() => setLooking(false)); };
  const { press, busy, problem, clear } = usePress("unity", reload);
  const jobs = data?.jobs || [];
  const running = jobs.find(job => job.state === "running" && job.target === project?.path);
  const lastRun = project?.runs?.[0]?.run || "";
  const shown = project?.runs?.some(row => row.run === runName) ? runName : lastRun;
  const finished = project?.runs?.find(row => row.run === shown)?.ok != null;
  const verdict = useVerdict("unity", project && shown && finished ? { project: project.path, run: shown } : null, project?.last?.at);
  useEffect(() => { setRunName(""); clear(); }, [project?.path]);
  useEffect(() => { reportAppState("unity-desk", { project: project?.path || null, run: shown || null, goal: verdict?.goal ?? null }); }, [project?.path, shown, verdict?.goal]);

  if (!data) return <Loading what="Unity" error={error} reload={reload} />;
  const licence = data.licence || {};
  const ready = data.editor && !licence.needsPerson && licence.state !== "missing";
  const create = async name => { const ok = (await press("new", { project: name }, "new"))?.ok; if (ok) setMaking(false); return ok; };
  const open = path => { pick(path); setMaking(false); setShowing("work"); };
  // Only a run that got as far as taking pictures has a contact sheet.
  const drawn = project?.runs?.find(row => row.run === shown);
  const sheet = drawn?.sheetPath ? drawn.sheetPath : drawn?.sheet ? [project.path, ".neyvia", "unity-runs", shown, "sheet.png"].join(project.path.includes("\\") ? "\\" : "/") : "";
  const starting = making || !project;
  const line = row => jobs.some(job => job.state === "running" && job.target === row.path) ? "Playing now" : !row.last ? "Not played yet" : !row.last.finished ? "Playing now" : `${row.last.ok ? "Works" : "Did not pass"}, ${when(row.last.at)}`;

  return (
    <AppFrame className="nx-desk" label="Unity" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show your projects" listLabel="Unity projects"
      find={<Find value={find} onChange={setFind} label="Find a project" />}
      title={starting ? "New project" : project.name} titleHint={starting ? "" : project.path} status={starting ? null : running ? "playing now" : null}
      action={starting || !ready || running || project.open ? null : <Button variant="primary" icon={Play} loading={busy === "play"} onClick={() => press("play", { project: project.path }, "play")}>Check and play</Button>}
      menu={starting ? null : <Menu label="More for this project" items={[
        { id: "ask", label: "Have an agent change it", icon: MessageSquare, onSelect: () => askAgent(`In the Unity project ${project.path}, use Neyvia's Unity tools to change this, then play it and fix it until the change is there and works: `, { session, nav, onShowChat }) },
        ready && !running && { id: "editor", label: project.editorRunning ? "Close the live editor" : "Open a live editor", hint: "Unity stays open out of sight, so each change is quick", icon: project.editorRunning ? Square : SquarePlay, onSelect: () => press(project.editorRunning ? "editor-stop" : "editor-start", { project: project.path }, "editor") },
        "-", ...pathItems(project.path)]} />}
      list={<>
        <Section title="Your projects" action={ready ? <Button icon={Plus} onClick={() => { setMaking(true); setShowing("work"); }}>New</Button> : null}>
          {projects.filter(row => matches(find, row.name, row.path)).map(row => <Row key={row.path} title={row.name} line={line(row)} current={!starting && row.path === project.path} onOpen={() => open(row.path)} />)}
        </Section>
        {others}
      </>}>
      <div className="nx-desk-page">
        <Problem text={error} />
        {!data.editor && !starting ? <p className="nx-desk-needs">Unity is not on this PC yet. Install an editor from Unity Hub; this page notices when it is here.</p>
          : data.editor && (licence.needsPerson || licence.state === "missing") ? <p className="nx-desk-needs">{typeof licence.needsPerson === "string" ? licence.needsPerson : "Unity needs its licence. Open Unity Hub once while online."}</p> : null}
        <Problem text={problem} />
        {starting && !data.editor ? (
          <Empty icon={Box} title="Unity is not on this PC" line="Get Unity Hub and install an editor with it. This page then makes your first project." action={<div className="nx-desk-buttons">
            <a className="nx-btn nx-btn-primary" href="https://unity.com/download" target="_blank" rel="noreferrer"><Icon as={ExternalLink} size={15} /><span className="nx-btn-label">Get Unity Hub</span></a>
            <Button icon={RefreshCw} loading={looking} onClick={lookAgain}>Look again</Button></div>} />
        ) : starting ? (
          <Empty icon={Box} title={projects.length ? "Name the new project" : "Start your first Unity project"} line="Neyvia makes it, then plays it once out of sight so you can see it."
            action={ready ? <AddForm label="Its name" placeholder="first-level" action="Make it" busy={busy === "new"} onSubmit={create} hint={`Kept in ${shortFolder(data.workspace)}`} /> : null} />
        ) : <>
          {project.open && !project.editorRunning ? <p className="nx-desk-needs">This project is open in a Unity window. Close it there before playing it here.</p> : null}
          <Jobs app="unity" jobs={jobs} reload={reload} target={project.path} />
          {!project.runCount && !running ? <Empty icon={SquarePlay} title="Not played yet" line="Check and play compiles it, plays it for a few seconds out of sight, and keeps the pictures." /> : null}
          <Verdict verdict={verdict} passed="It works" failed="It did not pass" line={project.last && shown === lastRun ? `${when(project.last.at)}${project.last.seconds ? `, ${Math.round(project.last.seconds)} seconds` : ""}` : runLabel(shown)} />
          {sheet ? <Shot path={sheet} label={`Pictures from ${project.name}`} key={sheet} /> : null}
          {project.runs?.length > 1 ? (
            <Section title="Earlier runs" className="nx-desk-earlier">
              {project.runs.map(row => <Row key={row.run} title={runLabel(row.run)} meta={row.ok == null ? "Playing" : row.ok ? "Worked" : "Did not pass"} current={row.run === shown} onOpen={() => setRunName(row.run)} />)}
            </Section>
          ) : null}
          {bridge}
          <Fold label="Unity on this PC"><Facts rows={[["Editor", data.version ? `Unity ${data.version}` : data.editor], ["Licence", licence.needsPerson || licence.state === "missing" ? "Needs you" : licence.validUntil ? `Ready until ${licence.validUntil.slice(0, 10)}` : "Ready"], ["New projects go in", data.workspace]]} /></Fold>
        </>}
      </div>
    </AppFrame>
  );
}

/** 20261215-143012 → "15 Dec 14:30". */
function runLabel(run) {
  const match = /^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/.exec(run);
  if (!match) return run;
  const [, year, month, day, hour, minute] = match;
  return `${new Date(Number(year), month - 1, Number(day)).toLocaleDateString("en-GB", { day: "numeric", month: "short" })} ${hour}:${minute}`;
}

export function RobloxDesk({ session, nav, onShowChat, others = null, bridge = null }) {
  const { data, error, reload } = useDesk("roblox");
  const places = data?.places || [];
  const [place, pick] = usePicked("roblox", places);
  const { press, busy, problem, clear } = usePress("roblox", reload);
  const [fixed, setFixed] = useState(null);
  const [lastCheck, setLastCheck] = useState(null); // {path, at}: pressing Check says when it ran, also when nothing changed
  const checked = lastCheck && lastCheck.path === place?.path ? lastCheck.at : "";
  useTick(Boolean(checked), 30000);
  const [making, setMaking] = useState(false);
  const [showing, setShowing] = useState("work");
  const [find, setFind] = useState("");
  const jobs = data?.jobs || [];
  const running = jobs.find(job => job.state === "running" && job.target === place?.path);
  const stamp = place ? `${place.changedAt}|${place.test?.at}|${running ? 1 : 0}|${checked}` : "";
  // Once a version has been played, "passed" means it was played and reached the goal, not only that the checks are clean.
  const verdict = useVerdict("roblox", place && !running ? { place: place.path, ...(place.test ? { brief: { played: true, reachedGoal: true } } : {}) } : null, stamp);
  useEffect(() => { clear(); setFixed(null); }, [place?.path]);
  const check = async () => {
    const path = place.path;
    if (await press("check", { place: path }, "check")) setLastCheck({ path, at: new Date().toISOString() });
  };
  useEffect(() => { reportAppState("roblox-desk", { place: place?.path || null, goal: verdict?.goal ?? null }); }, [place?.path, verdict?.goal]);
  const tune = useCallback(async () => {
    const result = await press("tune", { place: place.path }, "tune");
    if (result) setFixed(result);
  }, [press, place?.path]);

  if (!data) return <Loading what="Roblox" error={error} reload={reload} />;
  const unreachable = verdict?.errors?.some(row => row.id === "unreachable-parts" || row.id === "goal-unreachable");
  const create = async name => {
    const result = await press("new", { folder: name }, "new");
    if (result?.place) { pick(result.place); setMaking(false); }
    return result?.ok !== false && Boolean(result);
  };
  const nameOf = row => (row.name === "place.rbxlx" ? row.folder : row.name);
  const starting = making || !place;
  const line = row => jobs.some(job => job.state === "running" && job.target === row.path) ? "Playing now" : row.test ? `${row.test.ok ? "Plays through" : "Test failed"}, ${when(row.test.at)}` : "Not played yet";

  return (
    <AppFrame className="nx-desk" label="Roblox" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show your places" listLabel="Roblox places"
      find={<Find value={find} onChange={setFind} label="Find a place" />}
      title={starting ? "New place" : nameOf(place)} titleHint={starting ? "" : place.path} status={starting ? null : running ? "playing now" : null}
      action={starting || running ? null : data.studio
        ? <Button variant="primary" icon={Play} loading={busy === "play"} onClick={() => press("play", { place: place.path }, "play")}>Play test</Button>
        : <Button variant="primary" icon={SearchCheck} loading={busy === "check"} onClick={() => void check()}>Check</Button>}
      menu={starting ? null : <Menu label="More for this place" items={[
        data.studio && { id: "check", label: "Check it without playing", icon: SearchCheck, onSelect: () => void check() },
        { id: "ask", label: "Have an agent change it", icon: MessageSquare, onSelect: () => askAgent(`In the Roblox place ${place.path}, use Neyvia's Roblox tools to change this, then check it, play it through to the goal, and fix it until that works: `, { session, nav, onShowChat }) },
        "-", ...pathItems(place.path)]} />}
      list={<>
        <Section title="Your places" action={<Button icon={Plus} onClick={() => { setMaking(true); setShowing("work"); }}>New</Button>}>
          {places.filter(row => matches(find, nameOf(row), row.path)).map(row => <Row key={row.path} title={nameOf(row)} line={line(row)} current={!starting && row.path === place.path} onOpen={() => { pick(row.path); setMaking(false); setShowing("work"); }} />)}
        </Section>
        {others}
      </>}>
      <div className="nx-desk-page">
        <Problem text={error} />
        <Problem text={problem} />
        {starting ? (
          <Empty icon={Gamepad2} title={places.length ? "Name the new obby" : "Start your first obby"} line="It gets a start, platforms to jump, a goal and a test that plays it."
            action={<AddForm label="Its name" placeholder="sky-run" action="Make it" busy={busy === "new"} onSubmit={create} hint={`Kept in ${shortFolder(data.workspace)}. Put a .rbxlx file there and it shows up too.`} />} />
        ) : <>
          {!data.studio ? <p className="nx-desk-needs">Roblox Studio is not on this PC, so a place can be checked here but not played.</p> : null}
          <Jobs app="roblox" jobs={jobs} reload={reload} target={place.path} />
          <Verdict verdict={verdict} passed={place.test ? "It plays through" : "The checks pass, not played yet"} failed="Not ready" unknown={place.test ? "Not known yet" : "Not played yet"} line={[place.test && `Played ${when(place.test.at)}`, checked && (when(checked) === "now" ? "Checked just now" : `Checked ${when(checked)}`)].filter(Boolean).join(", ")} />
          {unreachable ? <div className="nx-desk-buttons"><Button variant="outline" icon={Wrench} loading={busy === "tune"} onClick={tune}>Fix what can't be reached</Button></div> : null}
          {fixed ? <p className="nx-desk-copy" role="status">{fixed.plain || (fixed.changed ? "The place was changed." : "No change helped.")}</p> : null}
          {place.test?.plain ? <p className="nx-desk-copy">{place.test.plain}</p> : null}
          {place.test ? <Shot path={place.test.contact} label="Screenshots from the play test" /> : null}
          {bridge}
          <Fold label="Roblox on this PC"><Facts rows={[["Roblox Studio", data.studio ? "Found" : "Not here"], ["Script checks", data.tools?.["luau-compile"] ? "The real Luau compiler" : "Basic"], ["New places go in", data.workspace]]} /></Fold>
        </>}
      </div>
    </AppFrame>
  );
}
