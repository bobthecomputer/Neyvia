import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { useEffect, useId, useState } from "react";
import { Check, Copy, FileText, GitCommitHorizontal, GitPullRequestArrow, MessageSquare, Moon, Receipt, ScrollText, ShieldCheck, SquareArrowOutUpRight, TriangleAlert, User } from "lucide-react";

import "./nxMissionTimeline.css";
import { ProviderMark } from "./ProviderMark.jsx";
import { Button, Icon, StatusDot, ago, useTick } from "./nxPrimitives.jsx";
import { applyUiAction, os } from "./nxOsStore.js";
import { approveUiRequest } from "./nxBus.js";
import { actionNote } from "./nxParallelModel.js";
import { postTimelineAction, useMissionTimeline } from "./nxMissionTimelineApi.js";
import { STATE_LABEL, STATE_TONE, STATUS_WORD, stageLabel, actorMark, actorName, evidenceLabel, evidenceTarget, focusStage, headline, settled, timeOf } from "./nxMissionTimelineModel.js";

// Mission timeline (plan 29): one component for any piece of work. Five stages (goal, work, issue, correction,
// review), each pending, active (the theme's warm light), done, needs attention or skipped ("No issues"). A stage opens
// into its events: who did it, one plain line, when, and evidence chips that open the file, chat, run or ref.
// Protected actions waiting for the owner are buttons; "Finish into main" asks first, like the Parallel pane.
// Review and done settle into the calm summary line, which opens back into the stages.
// Data: useMissionTimeline (GET /api/ui/mission-timeline, refetched on the bus's mission.timeline.changed).
//
// variant: "header" (top of a pane), "card" (collapsed card under a chat's plan checklist), "inline" (inside a row
// that was opened on purpose). `mission` is a mission id (`parallel:<run>`); `chat` a session id instead.

const EVIDENCE_ICON = { file: FileText, commit: GitCommitHorizontal, receipt: Receipt, chat: MessageSquare, run: SquareArrowOutUpRight, log: ScrollText, brief: Moon };

function openEvidence(evidence, onOpenChat) {
  const target = evidenceTarget(evidence);
  if (target.type === "chat") {
    if (onOpenChat) onOpenChat(target.sessionId);
    else applyUiAction("session.open", { id: target.sessionId });
  } else if (target.type === "pane") os.showPane(target.kind, target.target);
  else if (target.type === "copy") {
    void navigator.clipboard?.writeText(target.text).then(
      () => os.notify({ level: "success", message: `${target.what} ${target.text.slice(0, 12)} copied` }),
      () => os.notify({ level: "info", message: `${target.what}: ${target.text}` }),
    );
  }
}

function Evidence({ item, onOpenChat }) {
  const target = evidenceTarget(item);
  if (target.type === "none") return null;
  const label = evidenceLabel(item);
  const verb = target.type === "copy" ? "Copy" : "Open";
  return (
    <button type="button" className={`nx-mt-ev is-${item.kind}`} onClick={() => openEvidence(item, onOpenChat)} title={`${verb} ${item.ref}`}>
      <Icon as={target.type === "copy" ? (item.kind === "commit" ? GitCommitHorizontal : Copy) : EVIDENCE_ICON[item.kind] || FileText} size={12} />
      <span>{label}</span>
    </button>
  );
}

function Actor({ actor }) {
  const mark = actorMark(actor);
  const name = actorName(actor);
  return (
    <span className="nx-mt-actor" title={name}>
      {mark ? <ProviderMark id={mark} size={16} title={name} /> : <Icon as={User} size={13} />}
    </span>
  );
}

function Event({ event, onOpenChat }) {
  const time = timeOf(event.at, ago);
  const who = actorName(event.actor);
  return (
    <li className={`nx-mt-event is-${event.status || "info"}`}>
      <Actor actor={event.actor} />
      <div className="nx-mt-event-body">
        <p className="nx-mt-event-line">
          {event.status === "attention" ? <Icon as={TriangleAlert} size={12} className="nx-mt-event-warn" /> : null}
          <span>{event.summary}</span>
        </p>
        <p className="nx-mt-event-meta">
          {who ? <span className="nx-mt-who">{who}</span> : null}
          {time.short ? <time dateTime={event.at} title={time.exact}>{time.short}</time> : null}
        </p>
        {event.evidence.length ? <div className="nx-mt-evs">{event.evidence.map((item, index) => <Evidence key={`${item.kind}:${item.ref}:${index}`} item={item} onOpenChat={onOpenChat} />)}</div> : null}
      </div>
    </li>
  );
}

function StageMark({ status }) {
  if (status === "done") return <span className="nx-mt-dot"><Icon as={Check} size={10} /></span>;
  if (status === "attention") return <span className="nx-mt-dot"><Icon as={TriangleAlert} size={10} /></span>;
  return <span className="nx-mt-dot" />;
}

function Stages({ timeline, open, onOpen, panelId }) {
  return (
    <ol className="nx-mt-stages" aria-label="Stages">
      {timeline.stages.map((stage, index) => {
        const note = stage.note || (stage.status === "pending" ? "Not yet" : "");
        const expandable = stage.events.length > 0;
        return (
          <li key={stage.id} className={`nx-mt-step is-${stage.status}`} style={{ "--i": index }}>
            <button type="button" className={`nx-mt-stage is-${stage.status}${open === stage.id ? " is-open" : ""}${stage.status === "active" ? " is-active" : ""}`}
              aria-expanded={expandable ? open === stage.id : undefined} aria-controls={expandable && open === stage.id ? panelId : undefined}
              disabled={!expandable} onClick={() => onOpen(open === stage.id ? "" : stage.id)}
              aria-label={`${stageLabel(stage)}, ${STATUS_WORD[stage.status]}${stage.note ? `: ${stage.note}` : ""}${expandable ? `, ${stage.events.length} ${stage.events.length === 1 ? "event" : "events"}` : ""}`}>
              <StageMark status={stage.status} />
              <span className="nx-mt-stage-text">
                <span className="nx-mt-stage-label">{stageLabel(stage)}</span>
                {note ? <span className="nx-mt-stage-note">{note}</span> : null}
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

const CONFIRM = {
  "parallel.finish": action => ({ title: `${action.label}?`, body: `What the helpers made goes into ${action.into || "your project"}. Save or undo your own unfinished changes there first.`, go: action.label }),
};

function Actions({ timeline, onDone }) {
  const [confirming, setConfirming] = useState("");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  useEffect(() => { setConfirming(""); setNote(""); setError(""); }, [timeline.missionId]);
  if (!timeline.actions.length && !note && !error) return null;
  const run = async action => {
    setConfirming(""); setBusy(action.id); setError(""); setNote("");
    try {
      if (action.kind === "approval") {
        await approveUiRequest(action.request.approvalId);
        setNote("Approved.");
      } else {
        const reply = await postTimelineAction(action);
        const finish = reply?.run?.finish;
        setNote(actionNote(action.request?.body?.operation, reply) || (finish ? `It is in ${finish.into} now.` : "Done."));
      }
    } catch (failure) { setError(failure.message); }
    finally { setBusy(""); onDone(); }
  };
  const asked = timeline.actions.find(action => action.id === confirming);
  const ask = asked ? (CONFIRM[asked.kind] || (() => null))(asked) : null;
  return (
    <div className="nx-mt-actions">
      {ask ? (
        <Confirm question={ask.title} yes={ask.go} keep="Not yet" danger={false} onYes={() => void run(asked)} onKeep={() => setConfirming("")}>{ask.body}</Confirm>
      ) : timeline.actions.map(action => (
        <Button key={action.id} size="sm" variant="primary" loading={busy === action.id} disabled={Boolean(busy)}
          icon={action.kind === "parallel.finish" ? GitPullRequestArrow : ShieldCheck}
          onClick={() => (CONFIRM[action.kind] ? setConfirming(action.id) : void run(action))}>{action.label}</Button>
      ))}
      <span className="nx-mt-action-note" aria-live="polite">{error ? <span className="is-error" role="alert">{(<ErrorNotice error={error} />)}</span> : note}</span>
    </div>
  );
}

function Body({ timeline, onOpenChat, reload, showTitle }) {
  const calm = settled(timeline);
  const [open, setOpen] = useState("");
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();
  useEffect(() => { setOpen(""); setExpanded(false); }, [timeline.missionId]);
  const stage = timeline.stages.find(item => item.id === open);
  useTick(Boolean(stage), 30000);
  const tone = STATE_TONE[timeline.state] || "idle";
  const showStages = !calm || expanded;
  // While work runs the five stages say where it stands; the head row shows only when it has more to say
  // (the settled summary, the mission's name, or an action waiting for the owner).
  const head = calm || (showTitle && timeline.title) || timeline.actions.length > 0;
  return (
    <>
      {head ? (
        <div className="nx-mt-head">
          <span className={`nx-mt-state is-${tone}`}><StatusDot tone={tone} pulse={timeline.state === "attention"} />{STATE_LABEL[timeline.state]}</span>
          {calm ? (
            <button type="button" className="nx-mt-summary" aria-expanded={expanded} onClick={() => { setExpanded(!expanded); setOpen(""); }}
              title={expanded ? "Hide the stages" : "Show the stages"}>
              <span className="nx-mt-summary-text">
                {showTitle && timeline.title ? <span className="nx-mt-summary-title">{timeline.title}</span> : null}
                <span className="nx-mt-summary-line">{timeline.summary || headline(timeline)}</span>
              </span>
              <DisclosureIcon open={expanded} />
            </button>
          ) : showTitle && timeline.title ? <span className="nx-mt-title" title={timeline.title}>{timeline.title}</span> : <span className="nx-mt-gap" />}
          <Actions timeline={timeline} onDone={reload} />
        </div>
      ) : <span className="nx-visually-hidden">{STATE_LABEL[timeline.state]}</span>}
      {showStages ? <Stages timeline={timeline} open={open} onOpen={setOpen} panelId={panelId} /> : null}
      {showStages && stage ? (
        <div id={panelId} className="nx-mt-panel" role="region" aria-label={`${stageLabel(stage)}: events`}>
          <ol className="nx-mt-events">{stage.events.map(event => <Event key={event.key} event={event} onOpenChat={onOpenChat} />)}</ol>
        </div>
      ) : null}
    </>
  );
}

/**
 * The Mission timeline. Renders nothing while there is no timeline (a chat without a goal, a mission the backend has
 * no record of). `inline` shows a short note while reading and when the read failed, since it was opened on purpose.
 */
export function NxMissionTimeline({ mission = "", chat = "", variant = "header", onOpenChat, showTitle = false, className = "", quiet = false }) {
  const target = chat ? { chat } : mission || "";
  const { timeline, status, error, reload } = useMissionTimeline(target);
  const [cardOpen, setCardOpen] = useState(false);
  if (!timeline) {
    if (variant !== "inline" || !target) return null;
    return <p className={`nx-mt-quiet${className ? ` ${className}` : ""}`} role="status">{(status === "loading" ? "Opening it…" : (status === "offline" ? (<ErrorNotice error={`This couldn't be read. ${error}`} />) : "No timeline for this mission yet."))}</p>;
  }
  const classes = `nx-mt is-${variant} is-state-${timeline.state}${className ? ` ${className}` : ""}`;
  if (variant === "card") {
    const focus = focusStage(timeline);
    // quiet: a checklist line above already says the work is moving; the card returns when there is news
    // (a stage needs the person, a fix is being checked, or the goal is ready or settled).
    if (quiet && focus?.status === "active" && ["goal", "work"].includes(focus.id)) return null;
    return (
      <section className={`${classes}${cardOpen ? " is-open" : ""}`} aria-label="Mission timeline" data-mission={timeline.missionId}>
        <button type="button" className="nx-mt-cardhead" aria-expanded={cardOpen} onClick={() => setCardOpen(!cardOpen)}>
          <StatusDot tone={STATE_TONE[timeline.state] || "idle"} pulse={timeline.state === "attention"} />
          <span className="nx-mt-cardname" title="This work's goal and how far it is">Goal</span>
          <span className={`nx-mt-cardline${focus?.status === "attention" ? " is-attention" : ""}`}>{headline(timeline)}</span>
          <DisclosureIcon open={cardOpen} />
        </button>
        {cardOpen ? <div className="nx-mt-cardbody"><Body timeline={timeline} onOpenChat={onOpenChat} reload={reload} showTitle /></div> : null}
      </section>
    );
  }
  return (
    <section className={classes} aria-label="Mission timeline" data-mission={timeline.missionId} aria-busy={status === "loading" || undefined}>
      <Body timeline={timeline} onOpenChat={onOpenChat} reload={reload} showTitle={showTitle} />
    </section>
  );
}

export default NxMissionTimeline;
