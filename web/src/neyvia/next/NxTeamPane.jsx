import { useEffect, useMemo, useState } from "react";
import { Pause, Play, Users } from "lucide-react";

import "./nxTeam.css";
import { Empty, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { ListPage, StateWord } from "./NxWorkAsk.jsx";
import { os } from "./nxOsStore.js";
import { ServiceImg } from "./NxServiceImg.jsx";
import { Button, Icon } from "./nxPrimitives.jsx";
import { captureUrl, framesOf, sheetOf, useRecentTeams, useTeam } from "./nxTeamApi.js";
import { when } from "./nxWhen.js";

// The Team pane beside the chat (pane kind "team", target "teamId|artifactId|file"): the newest artifact's frames
// playing as a loop, large, with the notes bound to them. It follows each new artifact as it is posted unless Paul
// picked an older one; the strip below holds every version in order.

/** A team's name and what it was asked. The service names an unnamed team with the first letters of its goal, cut
    wherever they end; then the goal's first sentence is the name. */
function teamWords(team) {
  const goal = String(team.goal || "").replace(/\s+/g, " ").trim(), title = String(team.title || "").replace(/\s+/g, " ").trim();
  return title && !goal.startsWith(title) ? [title, goal] : [goal.split(/(?<=[.!?])\s/)[0] || title || "A team", ""];
}

/** Opened without a team: the latest ones, or where a team starts. */
function WhichTeam() {
  const teams = useRecentTeams();
  if (!teams) return <ListPage label="Teams"><PaneLoading what="the teams" shape="rows" compact /></ListPage>;
  const list = rows => rows.map(team => <Row key={team.teamId} className="nx-wk-row nx-wk-long" mark={<Users size={18} aria-hidden="true" />} title={teamWords(team)[0]} line={teamWords(team)[1]} where={Object.keys(team.roles || {}).join(", ")}
    tone={team.state === "active" ? "running" : ""} meta={<StateWord state={team.state === "active" ? "working" : ""}>{team.state === "active" ? "Working" : when(team.updatedAtUtc)}</StateWord>} onOpen={() => os.showPane("team", team.teamId)} />);
  const live = teams.filter(team => team.state === "active"), over = teams.filter(team => team.state !== "active");
  return (
    <ListPage label="Teams">
      {live.length ? <Section title="Working">{list(live)}</Section> : null}
      {over.length ? <Section title="Earlier">{list(over)}</Section> : null}
      {!teams.length ? <Empty icon={Users} title="No team has shown its work yet" line="When agents build something together, each version they make plays here." action={<Button icon={Users} onClick={() => os.showPane("mission", "together")}>Start several agents on one goal</Button>} /> : null}
    </ListPage>
  );
}

export function NxTeamPane({ target }) {
  const [teamId, wantedArtifact = "", wantedFile = ""] = String(target || "").split("|");
  const { team, error, loading } = useTeam(teamId);
  const [picked, setPicked] = useState(wantedArtifact);
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(!wantedFile);
  useEffect(() => { setPicked(wantedArtifact); setPlaying(!wantedFile); }, [wantedArtifact, wantedFile]);
  const artifacts = team?.artifacts || [];
  const current = artifacts.find(a => a.id === picked) || artifacts.at(-1);
  const frames = useMemo(() => framesOf(current), [current]);
  useEffect(() => {
    const at = wantedFile ? frames.findIndex(f => f.file === wantedFile) : -1;
    setIndex(at >= 0 ? at : 0);
  }, [current?.id, wantedFile, frames.length]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!playing || frames.length < 2) return undefined;
    const timer = setInterval(() => setIndex(i => (i + 1) % frames.length), 240);
    return () => clearInterval(timer);
  }, [playing, frames.length]);
  if (!teamId) return <WhichTeam />;
  if (!team) return loading ? <PaneLoading what="what the team made" shape="page" /> : <Empty icon={Users} title="This team can't be read now" line={error} action={<Button onClick={() => os.showPane("team", "")}>See the other teams</Button>} />;
  const frame = frames[index];
  const sheet = sheetOf(current);
  const bound = (team.notes || []).filter(n => current && n.artifactId === current.id);
  const following = !picked || picked === artifacts.at(-1)?.id;
  return (
    <div className="nx-team-pane" data-team={team.teamId}>
      <header className="nx-team-pane-head">
        <Icon as={Users} size={14} />
        <b>{teamWords(team)[0]}</b>
        <span className="nx-team-pane-state">{team.state === "active" ? "Working" : "Finished"}</span>
        {!following ? <button type="button" className="nx-team-link" onClick={() => setPicked("")}>Follow newest</button> : null}
      </header>
      {current ? (
        <>
          <div className="nx-team-stage">
            {frame ? <ServiceImg src={captureUrl(frame.url)} alt={`${current.title}, frame ${frame.frame}`} />
              : sheet ? <ServiceImg src={captureUrl(sheet.url)} alt={`${current.title}, contact sheet`} />
              : <p className="nx-team-why">{current.captureNote || "This version came without a picture."}</p>}
          </div>
          <div className="nx-team-stage-bar">
            <button type="button" className="nx-team-link" onClick={() => setPlaying(p => !p)} disabled={frames.length < 2}>
              <Icon as={playing ? Pause : Play} size={12} />{playing ? "Pause" : "Play"}
            </button>
            <span><b>{current.title}</b> by {current.by}{current.version > 1 ? `, version ${current.version}` : ""}</span>
            {frame ? <span className="nx-team-by">Frame {frame.frame}{frame.of ? ` of ${frame.of}` : ""}</span> : null}
          </div>
          {frames.length > 1 ? (
            <div className="nx-team-frames is-pane">
              {frames.map((f, i) => (
                <button key={f.file} type="button" className={`nx-team-frame${i === index ? " is-on" : ""}`} onClick={() => { setPlaying(false); setIndex(i); }}>
                  <ServiceImg src={captureUrl(f.url)} alt={`frame ${f.frame}`} /><span>{f.frame}</span>
                </button>
              ))}
            </div>
          ) : null}
          {current.summary ? <p className="nx-team-goal">{current.summary}</p> : null}
          {bound.length ? (
            <ul className="nx-team-notes">
              {bound.map(note => (
                <li key={note.id} className={`nx-team-note is-${note.kind}${note.state === "done" ? " is-done" : ""}`}>
                  <span className="nx-team-note-who">{note.from} to {note.to}</span>
                  <span className="nx-team-note-kind">{note.state === "done" ? "fixed" : note.kind}</span>
                  {note.frame ? (
                    <button type="button" className="nx-team-note-at" onClick={() => {
                      const at = frames.findIndex(f => Number(f.frame) >= Number(note.frame));
                      setPlaying(false); setIndex(at >= 0 ? at : frames.length - 1);
                    }}>frame {note.frame}</button>
                  ) : null}
                  <span className="nx-team-note-text">{note.text}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : <p className="nx-team-why">Nothing made yet. The first version plays here the moment an agent has one.</p>}
      {artifacts.length > 1 ? (
        <div className="nx-team-history" aria-label="Every version">
          {artifacts.map(artifact => {
            const cover = framesOf(artifact)[0] || sheetOf(artifact);
            return (
              <button key={artifact.id} type="button" className={`nx-team-version${artifact.id === current?.id ? " is-on" : ""}`}
                onClick={() => setPicked(artifact.id)} title={`${artifact.title} by ${artifact.by}`}>
                {cover ? <ServiceImg src={captureUrl(cover.url)} alt="" /> : null}
                <span>{artifact.version > 1 ? `Version ${artifact.version}` : artifact.title}</span>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
