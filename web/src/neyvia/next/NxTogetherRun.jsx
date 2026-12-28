import { useEffect, useRef, useState } from "react";
import { Check, ChevronLeft, CircleStop, Copy, FilePen, FolderOpen, GitMerge, Handshake, MessageSquare, Pause, Play, RotateCcw, Trash2, X } from "lucide-react";

import { EvidenceLink } from "./NxNightShiftParts.jsx";
import { Fold, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { AnswerCard, ListPage, StateWord } from "./NxWorkAsk.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { useMissionTimeline } from "./nxMissionTimelineApi.js";
import { actorName } from "./nxMissionTimelineModel.js";
import { markForHarness } from "./nxMissionsModel.js";
import { os } from "./nxOsStore.js";
import { actionNote } from "./nxParallelModel.js";
import { Button, Icon, compactTokens, useTick } from "./nxPrimitives.jsx";
import { answerRequest, changeBrief, markDone, planGoal, reviewWork, tellTeam, useRouting, useTeamDetail } from "./nxTogetherApi.js";
import { mayDo, nextStep, progressLine, roundOf, routesFor, whereItIs, whoIs, withWriting } from "./nxTogetherModel.js";
import { lasted, lastedSince, when } from "./nxWhen.js";
import { leaveFor, TEAMS } from "./nxWorkPlace.js";

// One team, opened: what was asked, the one thing to do now, who does what, what was checked. Pressing a helper opens its
// chat; "Work on its own" brings the person back here. Git names, every event and older tries stay folded.

const plural = (count, one) => `${count} ${one}${count === 1 ? "" : "s"}`;
const copy = async (text, what) => {
  try { await navigator.clipboard.writeText(text); os.notify({ level: "success", message: `${what} copied` }); }
  catch { os.notify({ level: "warning", message: "Couldn't copy. Select the text instead." }); }
};

/** Words that open in full when there is more of them than fits. */
function Goal({ children }) {
  const text = useRef(null);
  const [more, setMore] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => { const node = text.current; if (node && !open) setMore(node.scrollHeight > node.clientHeight + 2); }, [children, open]);
  return <div className="nx-wk-goal"><h2 ref={text} data-open={open || undefined}>{children}</h2>{more ? <Button size="sm" onClick={() => setOpen(!open)}>{open ? "Show less" : "Show all of it"}</Button> : null}</div>;
}

// ---------------------------------------------------------------- the one thing to do

const asksFor = title => { const text = String(title || "").trim(); return !text ? "May it go on?" : /[?.!]$/.test(text) ? text : `${text}?`; };

function NextThing({ team, act, busy, error, openChat, onPlan, routing }) {
  const step = nextStep(team);
  const routes = routesFor(routing);
  const [sendBack, setSendBack] = useState(false);
  useEffect(() => { setSendBack(false); }, [team.id, team.held?.task]);
  if (!step) return null;
  if (step.kind === "approve") {
    const { helper } = step;
    const answer = decision => act(decision, () => answerRequest(team, helper, decision));
    return (
      <AnswerCard title={asksFor(helper.request.title)} error={error}
        primary={{ label: "Allow it once", busy: busy === "approve", disabled: Boolean(busy), onPress: () => answer("approve") }}
        quiet={[{ label: "Don't allow it", busy: busy === "deny", disabled: Boolean(busy), onPress: () => answer("deny") }, helper.sessionId ? { label: "Open its chat", onPress: () => openChat(helper) } : null]}>
        <p><b>{helper.title}</b> waits for your answer.</p>
        {helper.request.detail ? <pre tabIndex={0}>{helper.request.detail}</pre> : null}
      </AnswerCard>
    );
  }
  if (step.kind === "start") {
    // A team whose builders can only read would run to the end and leave nothing behind: say so where Start is pressed.
    const builders = team.helpers.filter(row => !row.checker);
    const reads = team.source === "goal" && builders.length > 0 && builders.every(row => mayDo(row) === "can only read");
    const again = () => act("again", () => planGoal({ goal: team.goal, folder: team.folder, checks: team.checks.map(row => row.text).join("\n"), routes: { ...routes, executor: withWriting(routes.executor, routes.runtimes) } }));
    return (
      <AnswerCard title={reads ? "These helpers can only read files" : "Read the plan, then start it"} error={error}
        primary={reads ? { label: "Plan it again, with changes allowed", busy: busy === "again", disabled: Boolean(busy), onPress: again }
          : { label: `Start ${plural(team.total, "helper")}`, icon: Play, busy: busy === "start", disabled: Boolean(busy), onPress: () => act("start", () => tellTeam(team, "start")), tour: "plan-approve" }}
        quiet={[reads ? { label: "Start anyway", busy: busy === "start", disabled: Boolean(busy), onPress: () => act("start", () => tellTeam(team, "start")) } : null,
          team.can.edit ? { label: "Change the plan", onPress: () => onPlan(team.source === "plan" ? team.id.slice(8) : team.id) } : null]}>
        <p>{reads ? `They would finish without changing anything in ${team.project}.` : `Nothing has run yet. They ${builders.some(row => mayDo(row) === "has full access") ? "have full access to this PC" : `work in ${team.project}`} and stop if a check fails.`}</p>
      </AnswerCard>
    );
  }
  if (step.kind === "resume") return (
    <AnswerCard tone="quiet" title={`Paused at ${team.done} of ${team.total}`} error={error}
      primary={{ label: "Carry on", icon: Play, busy: busy === "resume", disabled: Boolean(busy), onPress: () => act("resume", () => tellTeam(team, "resume")) }} />
  );
  if (step.kind === "join") return (
    <AnswerCard title={`Put the work into ${team.project}?`} error={error}
      primary={{ label: `Put it into ${team.project}`, icon: GitMerge, busy: busy === "finish", disabled: Boolean(busy) || !step.commit, onPress: () => act("finish", () => tellTeam(team, "finish", { into: team.base, approved: true, commit: step.commit })) }}>
      {step.commit ? <p>This adds the checked revision <code title={step.commit}>{step.commit.slice(0, 12)}</code> to <b>{team.base}</b>. Save or commit your own changes there first.</p>
        : <p>The checks did not identify a revision. Reopen this team to review the latest result before adding it.</p>}
    </AnswerCard>
  );
  if (step.kind === "review") {
    // Nothing here could confirm this step, or a check failed: whether it is right is the person's to say, and the others wait.
    const { helper } = step, { checks, unconfirmed } = team.held;
    const again = { label: "Plan it again", busy: busy === "again", disabled: Boolean(busy), onPress: () => act("again", () => planGoal({ goal: team.goal, folder: team.folder, checks: team.checks.map(row => row.text).join("\n"), routes })) };
    return (
      <AnswerCard title={`Is ${helper ? `“${helper.title}”` : "this"} right?`} error={sendBack ? "" : error}
        primary={sendBack ? null : { label: "Accept it", icon: Check, busy: busy === "accept", disabled: Boolean(busy), onPress: () => act("accept", () => reviewWork(team, team.held.task)) }}
        quiet={sendBack ? [] : [{ label: "Send it back", disabled: Boolean(busy), onPress: () => setSendBack(true) }, helper?.sessionId ? { label: "Open its chat", onPress: () => openChat(helper) } : null, again]}>
        <p>{unconfirmed ? "It finished, but nothing on this PC could check it. It goes on when you say so." : "It finished, but the check did not hold. It goes on when you say so."}</p>
        {checks.length ? <ul>{checks.map(text => <li key={text}>{text}</li>)}</ul> : null}
        {team.why && !unconfirmed ? <p className="nx-wk-said">{team.why}</p> : null}
        {sendBack ? <Asked helper={{ value: "", label: "What must change", go: "Send it back", max: 4000, close: () => setSendBack(false), onSend: text => reviewWork(team, team.held.task, text) }} /> : null}
      </AnswerCard>
    );
  }
  if (step.kind === "done") return (
    <AnswerCard title={`“${step.helper.title}” finished. Is it right?`} error={error}
      primary={{ label: "Mark it done", icon: Check, busy: busy === "done", disabled: Boolean(busy), onPress: () => act("done", () => markDone(step.helper)) }}
      quiet={[step.helper.sessionId ? { label: "Open its chat", onPress: () => openChat(step.helper) } : null]}>
      <p>It has no check that this PC can run, so it counts as done when you say so. What comes after it starts then.</p>
    </AnswerCard>
  );
  if (step.kind === "again") return (
    <AnswerCard tone={team.state === "failed" ? "error" : "needs"} title={team.why || (team.state === "failed" ? "It didn't get there" : "Have a look before you use this")} error={error}
      primary={{ label: "Plan it again", icon: RotateCcw, busy: busy === "again", disabled: Boolean(busy), onPress: () => act("again", () => planGoal({ goal: team.goal, folder: team.folder, checks: team.checks.map(row => row.text).join("\n"), routes })) }}
      quiet={[step.helper?.sessionId ? { label: "See where it stopped", onPress: () => openChat(step.helper) } : null]}>
      <p>{team.done ? `What ${team.done === 1 ? "the first helper" : `the first ${team.done} helpers`} made is kept.` : "Nothing in the folder was changed by a finished helper."}</p>
    </AnswerCard>
  );
  const words = step.what === "conflict" ? "Two helpers changed the same lines" : step.what === "checks" ? "The check at the end didn't pass" : step.helper?.line || team.why || "A helper needs a look";
  return (
    <AnswerCard tone={team.state === "failed" ? "error" : "needs"} title={step.what === "helper" && step.helper ? `${step.helper.title}: ${words}` : words} error={error}
      primary={step.helper?.sessionId ? { label: step.what === "helper" ? "Open its chat" : "Open the lead's chat", icon: MessageSquare, onPress: () => openChat(step.helper) }
        : team.can.start ? { label: "Try it again", icon: Play, busy: busy === "start", disabled: Boolean(busy), onPress: () => act("start", () => tellTeam(team, "start")) } : null}>
      {step.what === "helper" ? null : <p>Tell the lead how it should be. It finishes the rest by itself.</p>}
    </AnswerCard>
  );
}

// ---------------------------------------------------------------- who does what

function Asked({ helper }) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { onSend, value, label, go, close, max } = helper;
  useEffect(() => { setDraft(value); }, [value]);
  const send = async () => {
    setBusy(true); setError("");
    try { await onSend(draft.trim()); close(); } catch (failure) { setError(failure?.message || "That didn't reach your PC. Try again."); setBusy(false); }
  };
  return (
    <form className="nx-wk-words" onSubmit={event => { event.preventDefault(); if (draft.trim()) void send(); }} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); close(); } }}>
      <textarea className="nx-input" autoFocus rows={3} value={draft} maxLength={max} placeholder={max ? label : undefined} aria-label={label} onChange={event => setDraft(event.target.value)} />
      {error ? <p role="alert">{error}</p> : null}
      <footer><Button size="sm" variant="outline" type="submit" loading={busy} disabled={!draft.trim()}>{go}</Button><Button size="sm" onClick={close}>Keep it as it was</Button></footer>
    </form>
  );
}

function Helper({ team, helper, openChat }) {
  const [show, setShow] = useState("");
  const live = helper.state === "working";
  const planned = team.state === "ready";
  const line = planned ? helper.brief : helper.line || helper.brief;
  const items = [
    helper.sessionId && helper.brief ? { id: "brief", label: show === "brief" ? "Hide what it was asked" : "What it was asked", onSelect: () => setShow(show === "brief" ? "" : "brief") } : null,
    helper.canChange ? { id: "edit", label: "Change what it's asked", icon: FilePen, onSelect: () => setShow("edit") } : null,
    helper.question ? { id: "answer", label: "Answer it yourself", icon: MessageSquare, onSelect: () => setShow("answer") } : null,
    helper.branch ? { id: "branch", label: "Copy its branch name", icon: Copy, onSelect: () => void copy(helper.branch, "Branch name") } : null,
  ];
  const fact = live ? lastedSince(helper.updatedAt) || helper.word : helper.state === "finished" && helper.ms ? `Finished in ${lasted(helper.ms)}` : helper.word;
  return (
    <Row className="nx-wk-helper" data-state={helper.state} mark={<ProviderMark id={markForHarness(helper.app)} size={18} />} title={helper.title} where={planned ? [whoIs(helper), mayDo(helper)].filter(Boolean).join(", ") : whoIs(helper)} line={line}
      tone={helper.state === "needs" ? "needs" : helper.state === "failed" ? "error" : live ? "running" : ""} meta={planned ? <span title={helper.line || "Starts first"}>{helper.needs.length ? `Step ${roundOf(team, helper.id)}` : "Starts first"}</span> : <StateWord state={helper.state}>{fact}</StateWord>}
      onOpen={helper.sessionId ? () => openChat(helper) : helper.brief ? () => setShow(show === "brief" ? "" : "brief") : undefined}
      actions={<Menu label={`More for ${helper.title}`} items={items} />}>
      {show === "brief" ? <p className="nx-wk-brief">{helper.brief}</p> : null}
      {show === "edit" ? <Asked helper={{ value: helper.brief, label: `What ${helper.title} is asked`, go: "Use these words", close: () => setShow(""), onSend: text => changeBrief(team, helper, text) }} /> : null}
      {show === "answer" ? <><p className="nx-wk-brief">{helper.question?.question}</p><Asked helper={{ value: "", label: "Your answer", go: "Send the answer", close: () => setShow(""), onSend: text => tellTeam(team, "answer", { track: helper.id, answer: text, questionId: helper.question.id }) }} /></> : null}
      {helper.conflict?.length ? <p className="nx-wk-brief">{helper.conflict.join("\n")}</p> : null}
      {helper.state === "finished" && helper.evidence ? <div className="nx-wk-made"><EvidenceLink evidence={helper.evidence} onOpenChat={() => openChat(helper)} /></div> : null}
    </Row>
  );
}

/** While the goal is being split there is one helper, the one who splits it. */
function Planner({ team, routing, chat, openChat }) {
  const route = routesFor(routing).planner;
  return (
    <Section title="Who does what" hint={`The others show here in a minute or two. You can leave this screen; ${team.project} isn't touched before you say so.`}>
      <Row className="nx-wk-helper" aria-live="polite" mark={<ProviderMark id={markForHarness(route?.app || "neyvia")} size={18} />} title="Split the goal into parts" where={route ? whoIs(route) : ""}
        line="Reads the folder and decides who does what" tone="running" meta={<StateWord state="working">Working</StateWord>} onOpen={chat ? () => openChat(chat) : undefined} />
    </Section>
  );
}

function Checks({ team }) {
  if (!team.checks.length) return null;
  const judged = team.checks.some(row => row.ok !== null);
  return (
    <Section title={judged ? "Checked at the end" : ["failed", "stopped"].includes(team.state) ? "Not checked yet" : team.state === "finished" ? "What had to be true" : "Will be checked at the end"}>
      <ul className="nx-wk-checks">
        {team.checks.map(row => (
          <li key={row.text} data-ok={row.ok === null ? undefined : row.ok}>
            <span aria-hidden="true">{row.ok === true ? <Icon as={Check} size={15} /> : row.ok === false ? <Icon as={X} size={15} /> : null}</span>
            <p><span className="nx-visually-hidden">{row.ok === true ? "Passed: " : row.ok === false ? "Didn't pass: " : ""}</span>{row.text}{row.seen ? <small>{row.seen}</small> : null}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

// ---------------------------------------------------------------- the story, read only when it is opened

function Story({ team }) {
  const { timeline, status } = useMissionTimeline(team.id);
  const events = (timeline?.stages || []).flatMap(stage => stage.events).sort((a, b) => String(a.at || "").localeCompare(String(b.at || "")));
  const facts = [
    ["Started", when(team.since)], ["Last change", when(team.at)],
    ["Worked for", team.ms ? lasted(team.ms) : ""], ["Tokens", Number.isFinite(team.tokens) && team.tokens ? compactTokens(team.tokens) : ""],
    ["Folder", team.folder], ["Into", team.base], ["Branch", team.branch],
  ].filter(([, value]) => value);
  return (
    <>
      {events.length ? <ol className="nx-wk-story">{events.map(event => <li key={event.key}><time dateTime={event.at}>{when(event.at)}</time><p>{event.summary}{actorName(event.actor) ? <small>{actorName(event.actor)}</small> : null}</p></li>)}</ol>
        : <p className="nx-page-hint">{status === "loading" ? "Reading what happened" : "Nothing else was written down about this one."}</p>}
      <dl className="nx-wk-facts">{facts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
    </>
  );
}

// ---------------------------------------------------------------- the screen

const ASK = {
  stop: team => ({ title: `Stop ${team.helpers.filter(row => row.state === "working").length > 1 ? "every helper" : "this team"}?`, body: "Whoever is working stops now. What is finished stays, and you can carry on later.", go: "Stop them", icon: CircleStop }),
  settle: team => ({ title: "Delete their working copies?", body: `This deletes the copies of ${team.project} they worked in${team.landed ? "." : `. The work is not in ${team.project}; their branches are kept.`}`, go: "Delete the copies", icon: Trash2 }),
  merge: () => ({ title: "Put the finished parts together now?", body: "The lead joins what is finished so far. The others keep working.", go: "Put them together", icon: Handshake }),
};

export function TeamView({ id, team, ready, onBack, onOpen, onPlan, onOpenChat }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [asking, setAsking] = useState("");
  const [story, setStory] = useState(false);
  const routing = useRouting();
  const live = ["working", "planning"].includes(team?.state);
  useTick(live, 20000);
  useTeamDetail(id, live || team?.state === "needs");
  useEffect(() => { setError(""); setAsking(""); }, [id]);
  const openChat = helper => { leaveFor({ tab: TEAMS, open: team.id }); onOpenChat?.(helper.sessionId); };
  const act = async (name, work) => {
    setBusy(name); setError("");
    try {
      const reply = await work();
      setAsking("");
      if (typeof reply === "string" && reply.startsWith("conductor:")) { onOpen(reply); return; }
      const note = ["finish", "merge"].includes(name) ? actionNote(name, reply) : name === "settle" ? "Their working copies are deleted." : "";
      if (note) os.notify({ level: "info", message: note });
    } catch (failure) { setError(failure?.message || "That didn't reach your PC. Try again."); }
    finally { setBusy(""); }
  };
  const back = <Button icon={ChevronLeft} onClick={onBack}>All teams</Button>;
  const escape = event => { if (event.key === "Escape" && !event.defaultPrevented && !event.target.closest?.("textarea, input, select")) { event.preventDefault(); event.stopPropagation(); onBack(); } };
  if (!team) return (
    <ListPage label="Team" tools={back} onKeyDown={escape}>
      {ready && id !== "new" ? <p className="nx-page-hint">This team isn't on your PC any more.</p> : <PaneLoading what="the team" compact />}
    </ListPage>
  );
  const ask = asking ? ASK[asking](team) : null;
  const place = whereItIs(team);
  const quiet = team.can.pause ? <Button icon={Pause} loading={busy === "pause"} disabled={Boolean(busy)} onClick={() => void act("pause", () => tellTeam(team, "pause"))}>Pause</Button>
    : team.can.stop && live ? <Button icon={CircleStop} onClick={() => setAsking("stop")}>Stop</Button>
      : team.state === "finished" && team.folder ? <Button icon={FolderOpen} onClick={() => { leaveFor({ tab: TEAMS, open: team.id }); os.openApp("files", "documents", team.folder); }}>Open the folder</Button> : null;
  const planner = team.turns?.find(row => row.sessionId);
  const menu = [
    team.can.stop && (team.can.pause || !live) ? { id: "stop", label: "Stop them all", icon: CircleStop, danger: true, onSelect: () => setAsking("stop") } : null,
    team.can.merge ? { id: "merge", label: "Put finished parts together", icon: Handshake, onSelect: () => setAsking("merge") } : null,
    team.can.edit && team.state !== "ready" ? { id: "edit", label: "Change the plan", icon: FilePen, onSelect: () => onPlan(team.source === "plan" ? team.id.slice(8) : team.id) } : null,
    planner ? { id: "planner", label: "Open the planner's chat", icon: MessageSquare, onSelect: () => openChat(planner) } : null,
    { id: "goal", label: "Copy the goal", icon: Copy, onSelect: () => void copy(team.goal, "Goal") },
    team.can.settle ? "-" : null,
    team.can.settle ? { id: "settle", label: "Delete their working copies", icon: Trash2, danger: true, onSelect: () => setAsking("settle") } : null,
  ];
  return (
    <ListPage label={`Team: ${team.goal}`} className="nx-wk-team" tools={<>{back}<span data-end="" className="nx-wk-end">{quiet}<Menu label="More for this team" items={menu} /></span></>} onKeyDown={escape}>
      <header className="nx-wk-top">
        <Goal>{team.goal}</Goal>
        <p className="nx-wk-state"><StateWord state={team.state}>{team.state === "working" ? `Working for ${lastedSince(team.since)}` : team.state === "finished" ? `Finished ${when(team.at)}` : team.word}</StateWord>{[["ready", "planning"].includes(team.state) ? "" : team.state === "finished" ? plural(team.total, "helper") : progressLine(team), team.project, place].filter(Boolean).map(text => <span key={text}>{text}</span>)}</p>
      </header>
      {ask ? <Confirm question={ask.title} yes={ask.go} icon={ask.icon} keep="Keep it as it is" danger={asking !== "merge"} busy={Boolean(busy)} error={error} onYes={() => act(asking, () => tellTeam(team, asking))} onKeep={() => setAsking("")}>{ask.body}</Confirm>
        : <NextThing team={team} act={act} busy={busy} error={error} openChat={openChat} onPlan={onPlan} routing={routing} />}
      {team.helpers.length ? <Section title={["finished", "failed", "stopped"].includes(team.state) ? "Who did what" : "Who does what"}>{team.helpers.map(row => <Helper key={row.id} team={team} helper={row} openChat={openChat} />)}</Section>
        : team.state === "planning" ? <Planner team={team} routing={routing} chat={planner} openChat={openChat} /> : null}
      <Checks team={team} />
      {team.remembered || team.state === "planning" ? null : (
        <div className="nx-wk-folds">
          <Fold label={["finished", "failed", "stopped"].includes(team.state) ? "How it went" : team.state === "ready" ? "Folder and dates" : "What happened so far"} onToggle={event => setStory(event.currentTarget.open)}>{story ? <Story team={team} /> : null}</Fold>
          {team.earlier?.length ? <Fold label={plural(team.earlier.length, "earlier try").replace(/trys$/, "tries")}>{team.earlier.map(row => <Row key={row.id} title={when(row.at)} line={progressLine(row)} meta={<StateWord state="">{row.word}</StateWord>} onOpen={() => onOpen(row.id)} />)}</Fold> : null}
        </div>
      )}
    </ListPage>
  );
}
