import { useState } from "react";
import { ArrowUp, Eye } from "lucide-react";
import "./nxTeam.css";
import { Fold, Row } from "./NxPage.jsx";
import { Button, Icon, Spinner, StatusDot } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { ServiceImg } from "./NxServiceImg.jsx";
import { ROLE_TONE, STATUS_WORD, captureUrl, framesOf, sheetOf, teamAction, teamIdOf, useChatTeams, useTeam, useTeamForChat } from "./nxTeamApi.js";

// A live team inside the chat that started it (neyvia.team.start): who plays which role on which model, the newest
// captures, open notes bound to a frame, the director's latest call, and one box to tell the team something.
// It reads the board again whenever the bus says the team changed; Watch opens the captures large in the Team pane.

function openChat(id) {
  const params = new URLSearchParams(window.location.search);
  params.set("chat", id); params.delete("view");
  window.history.pushState(null, "", `${window.location.pathname}?${params}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function watchTeam(teamId, artifactId = "", file = "") {
  os.showPane("team", [teamId, artifactId, file].filter(Boolean).join("|"));
}

/** The newest team this chat started, at the foot of the thread, when the transcript shows no Team card of its own. */
export function NxChatTeams({ sessionId, hidden = false }) {
  const teams = useChatTeams(sessionId);
  if (hidden || !teams.length) return null;
  return <NxTeamCard key={teams[0].teamId} teamId={teams[0].teamId} sessionId={sessionId} />;
}

export function NxTeamCard({ item = null, teamId: given = "", sessionId = "" }) {
  const named = given || teamIdOf(item);
  const settled = Boolean(item?.data?.status) && item.data.status !== "running";
  const byChat = useTeamForChat(sessionId, item?.at, !named && settled);
  const teamId = named || byChat.id;
  const { team, error, loading } = useTeam(teamId);
  if (!teamId) {
    if (settled && byChat.done && item?.data?.status !== "error") return null; // a start that made no team draws nothing
    return item?.data?.status === "error" && byChat.done
      ? <div className="nx-team is-error"><p className="nx-team-why">The team didn't start: {String(item.data.output || item.data.result || "no reason given").slice(0, 300)}</p></div>
      : <div className="nx-team"><p className="nx-team-why"><Spinner size={11} /> Starting the team…</p></div>;
  }
  if (!team) return <div className="nx-team"><p className="nx-team-why">{loading ? <><Spinner size={11} /> Reading what they did…</> : error}</p></div>;
  const live = team.state === "active";
  const artifacts = (team.latestArtifacts || []).slice(0, 3);
  const notes = (team.openNotes || []).slice(-5).reverse();
  const direction = (team.directions || []).at(-1);
  const m = team.metrics || {};
  return (
    <section className={`nx-team${live ? " is-live" : ""}`} aria-label={`Team ${team.title}`}>
      <header className="nx-team-head">
        <div className="nx-team-main">
          <strong className="nx-team-title">{team.title}</strong>
          <span className="nx-team-sub">{live ? team.goal : team.summary || `Finished. ${team.goal}`}</span>
        </div>
        <Button size="sm" variant="outline" icon={Eye} onClick={() => watchTeam(team.teamId)}>Watch them</Button>
      </header>
      <div className="nx-team-roles">
        {team.roles.map(role => (
          <Row key={role.role} mark={<StatusDot tone={ROLE_TONE[role.status] || "waiting"} pulse={role.status === "working"} />} title={role.label} where={role.model || "nobody yet"}
            line={role.doing || role.task || STATUS_WORD[role.status] || role.status} onOpen={role.chat ? () => openChat(role.chat) : undefined} />
        ))}
      </div>
      {artifacts.length ? (
        <div className="nx-team-artifacts">
          {artifacts.map(artifact => <ArtifactStrip key={artifact.id} teamId={team.teamId} artifact={artifact} />)}
        </div>
      ) : live ? <p className="nx-team-why">Nothing made yet. The first version shows here.</p> : null}
      {direction || team.ledger?.next ? <p className="nx-team-direction">{directionLine(direction, team)}</p> : null}
      {notes.length ? (
        <Fold label={`What they told each other, ${notes.length}`}>
          <ul className="nx-team-notes" aria-label="Open notes">
            {notes.map(note => (
              <li key={note.id} className={`nx-team-note is-${note.kind}`}>
                <strong>{note.from} to {note.to}</strong> <span>{note.text}</span>{" "}
                {note.artifactId ? (
                  <button type="button" className="nx-team-note-at" onClick={() => watchTeam(team.teamId, note.artifactId)}>
                    {note.frame ? `See frame ${note.frame}` : "See it"}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
          <p className="nx-team-why">{m.posts || 0} versions, {m.notes || 0} notes, {m.directions || 0} new directions{m.pushFailures ? `, ${m.pushFailures} messages didn't arrive` : ""}.</p>
        </Fold>
      ) : null}
      {live ? <TellTeam team={team} /> : null}
    </section>
  );
}

function directionLine(direction, team) {
  const parts = [];
  if (direction?.goal) parts.push(`New goal: ${direction.goal}`);
  if (direction?.note) {
    const note = (team.notes || team.openNotes || []).find(n => n.id === direction.note);
    if (note) parts.push(`${note.to}: ${note.text}`);
  }
  if (direction?.assigned?.length) parts.push(`New tasks for ${direction.assigned.join(", ")}`);
  if (team.ledger?.next) parts.push(`Next: ${team.ledger.next}${team.ledger.why ? `, ${team.ledger.why}` : ""}`);
  return parts.join(". ");
}

function ArtifactStrip({ teamId, artifact }) {
  const frames = framesOf(artifact);
  const sheet = sheetOf(artifact);
  const shown = frames.slice(0, 6);
  return (
    <figure className="nx-team-artifact">
      <figcaption>
        <b>{artifact.title}</b>
        <span className="nx-team-by"> by {artifact.by}{artifact.replaces ? `, version ${artifact.version}` : ""}</span>
        {artifact.summary ? <span className="nx-team-summary">{artifact.summary}</span> : null}
      </figcaption>
      {shown.length ? (
        <div className="nx-team-frames">
          {shown.map(frame => (
            <button key={frame.file} type="button" className="nx-team-frame" onClick={() => watchTeam(teamId, artifact.id, frame.file)}
              title={`Frame ${frame.frame}${frame.of ? ` of ${frame.of}` : ""}: open it large`}>
              <ServiceImg src={captureUrl(frame.url)} alt={`${artifact.title}, frame ${frame.frame}`} />
              <span>{frame.frame}</span>
            </button>
          ))}
        </div>
      ) : sheet ? null : <p className="nx-team-why">{artifact.captureNote || "No pictures of this one."}</p>}
    </figure>
  );
}

function TellTeam({ team }) {
  const [text, setText] = useState("");
  const [to, setTo] = useState("all");
  const [state, setState] = useState("");
  const send = async event => {
    event.preventDefault();
    if (!text.trim()) return;
    setState("sending");
    try {
      const result = await teamAction("note", { teamId: team.teamId, to, text });
      setText("");
      setState(result.reached?.length ? `${result.reached.join(", ")} got it.` : "Kept for them. They read it next.");
    } catch (error) { setState(error.message); }
  };
  return (
    <form className="nx-team-tell" onSubmit={send}>
      <select value={to} onChange={event => setTo(event.target.value)} aria-label="Who the note is for">
        <option value="all">Everyone</option>
        {team.roles.map(role => <option key={role.role} value={role.role}>{role.label}</option>)}
      </select>
      <input value={text} onChange={event => setText(event.target.value)} placeholder="Tell them something while they work" aria-label="Note for the team" maxLength={1000} />
      <button type="submit" disabled={!text.trim() || state === "sending"} aria-label="Send to the team"><Icon as={ArrowUp} size={13} /></button>
      {state && state !== "sending" ? <span className="nx-team-sent" role="status">{state}</span> : null}
    </form>
  );
}
