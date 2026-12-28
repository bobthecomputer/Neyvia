import { DisclosureIcon } from "./NxDisclosure.jsx";
import { useRef, useState } from "react";
import { ChevronLeft, FilePlus2, FolderOpen, Network, Pause, Play, PlaneTakeoff, Save, ShieldCheck, Square } from "lucide-react";

import { ago, Button, CloseButton, compactTokens, Icon, IconButton, Popover, Spinner, StatusDot, useRovingKeys } from "./nxPrimitives.jsx";
import { autopilotList, conductorList } from "./nxAgentsApi.js";
import { shapeJob } from "./nxConductorModel.js";
import { os } from "./nxOsStore.js";
import { missionControls } from "./nxOrchestraModel.js";

// The document's head: what it is, where the mission stands, and the one
// next action (save, apply the edits, start, pause, stop). Below it, the
// approval Paul gives before anything runs.

const PHASE_TONE = { "Running": "live", "Blocked": "red", "Evidence ready": "green", "Paused": "idle", "Stopped": "idle", "Waiting": "idle", "Saved, not started": "gold" };

function counts(mission) {
  const tasks = mission?.tasks || [];
  const by = state => tasks.filter(task => task.status === state).length;
  return { total: tasks.length, done: by("done"), running: by("running"), blocked: by("blocked"), review: by("needs_review") };
}

/** "Open…": a stored mission, an Autopilot checklist or a Conductor plan becomes this document. */
function SourceMenu({ missions, superseded, scope, onPick }) {
  const anchor = useRef(null);
  const list = useRef(null);
  const [open, setOpen] = useState(false);
  const [extra, setExtra] = useState({ status: "idle", autopilot: [], conductor: [] });
  const onKeyDown = useRovingKeys(list);
  const show = () => {
    setOpen(value => !value);
    if (extra.status !== "idle") return;
    setExtra(current => ({ ...current, status: "loading" }));
    Promise.allSettled([autopilotList(), conductorList({ limit: 8 })]).then(([autopilot, conductor]) => setExtra({
      status: "ready",
      autopilot: autopilot.status === "fulfilled" ? (autopilot.value?.runs || []).filter(run => !scope || run.sessionId === scope).filter(run => run.items?.length).slice(0, 5) : [],
      conductor: conductor.status === "fulfilled" ? (conductor.value?.jobs || []).map(shapeJob).filter(job => job?.tasks?.length).slice(0, 6) : [],
    }));
  };
  const visible = missions.filter(mission => !superseded.has(mission.id)).slice().reverse();
  const mine = visible.filter(mission => scope && mission.plan?.sessionId === scope);
  const others = visible.filter(mission => !mine.includes(mission)).slice(0, 8);
  const pick = target => { setOpen(false); onPick(target); };
  const row = (key, glyph, title, meta, target) => (
    <button key={key} type="button" role="menuitem" className="nx-menu-item nx-or-src" onClick={() => pick(target)}>
      <Icon as={glyph} size={14} /><span><strong>{title}</strong>{meta ? <small>{meta}</small> : null}</span>
    </button>
  );
  return (
    <>
      <Button ref={anchor} size="sm" variant="ghost" icon={FolderOpen} aria-haspopup="menu" aria-expanded={open} onClick={show}>Open</Button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="bottom-end" width={340} role={null}>
        <div role="menu" aria-label="Open a plan" ref={list} onKeyDown={onKeyDown} className="nx-menu nx-or-src-menu">
          {row("new", FilePlus2, "New plan", "Start from a goal, an agent and a task", "new")}
          {row("conductor-new", Network, "Let an agent write the plan", "You say the goal, it splits it up", "conductor-pane")}
          {mine.length ? <div className="nx-menu-label">This chat's plans</div> : null}
          {mine.map(mission => row(mission.id, Network, mission.goal, `${missionControls(mission).label}, ${(mission.tasks || []).length} tasks${mission.updatedAt ? `, ${ago(mission.updatedAt)}` : ""}`, `mission:${mission.id}`))}
          {others.length ? <div className="nx-menu-label">Other plans</div> : null}
          {others.map(mission => row(mission.id, Network, mission.goal, `${missionControls(mission).label}, ${(mission.tasks || []).length} tasks`, `mission:${mission.id}`))}
          {extra.status === "loading" ? <div className="nx-or-src-wait"><Spinner size={12} /> Reading your other plans…</div> : null}
          {extra.autopilot.length ? <div className="nx-menu-label">Checklists that run by themselves</div> : null}
          {extra.autopilot.map(run => row(run.runId, PlaneTakeoff, String(run.text || "Autopilot run").split("\n")[0], `${run.items.length} items, ${run.status}`, `autopilot:${run.runId}`))}
          {extra.conductor.length ? <div className="nx-menu-label">Plans an agent wrote</div> : null}
          {extra.conductor.map(job => row(job.id, Network, job.goal || job.id, `${job.label}, ${job.tasks.length} tasks`, `conductor:${job.id}`))}
        </div>
      </Popover>
    </>
  );
}

/** The buttons a plan has now: at most one is filled. */
function PlanActions({ mission, diff, busy, pending, controls, onSave, onStart, onControl, size = "sm" }) {
  return (
    <>
      {!mission ? (
        <>
          <Button size={size} variant="outline" icon={Save} disabled={Boolean(busy)} loading={busy === "save"} onClick={() => onSave(false)} title="Keep it without starting it">Save</Button>
          <Button size={size} variant="primary" icon={Play} disabled={Boolean(busy)} loading={busy === "start"} onClick={() => onSave(true)}>Save and start</Button>
        </>
      ) : null}
      {pending ? (
        <Button size={size} variant="primary" icon={Save} disabled={Boolean(busy)} loading={busy === "save"} onClick={() => onSave(false)}>
          {diff.kind === "redirect" ? `Apply ${diff.redirects.length} change${diff.redirects.length === 1 ? "" : "s"}` : "Save changes"}
        </Button>
      ) : null}
      {mission && !pending && controls.canStart ? <Button size={size} variant="primary" icon={Play} disabled={Boolean(busy)} loading={busy === "start"} onClick={onStart}>{controls.startLabel}</Button> : null}
      {mission && controls.canPause ? <Button size={size} icon={Pause} disabled={Boolean(busy)} loading={busy === "pause"} onClick={() => onControl("pause")}>Pause</Button> : null}
      {mission && controls.canStop ? <Button size={size} icon={Square} disabled={Boolean(busy)} loading={busy === "stop"} onClick={() => onControl("stop")}>Stop</Button> : null}
    </>
  );
}

/** What saving will do to the plan there is now. */
function diffWords(diff) {
  if (diff.kind === "redirect") return `${diff.redirects.map(change => change.title).join(", ")}: your changes are used when ${diff.redirects.length === 1 ? "it starts" : "they start"}.`;
  return `Saving replaces the plan you have now, because ${diff.reasons.slice(0, 3).join(", ")}${diff.reasons.length > 3 ? ` and ${diff.reasons.length - 3} more` : ""}. What is running stops; ${diff.keepDone.length ? `${diff.keepDone.length} finished task${diff.keepDone.length === 1 ? " stays" : "s stay"} finished` : "what it already did stays readable"}.`;
}

/** The plan on its own screen ("Work on its own"): the tool line every screen has, with the way back first. */
export function PlanTools({ mission, diff, busy, onSave, onStart, onControl, onOpen, missions, superseded, scope, onClose }) {
  const controls = missionControls(mission);
  return (
    <>
      <Button icon={ChevronLeft} onClick={onClose}>All teams</Button>
      <span data-end="" className="nx-wk-end" data-nx-tour="plan-actions">
        <SourceMenu missions={missions} superseded={superseded} scope={scope} onPick={onOpen} />
        <PlanActions mission={mission} diff={diff} busy={busy} pending={Boolean(mission && diff.kind !== "same")} controls={controls} onSave={onSave} onStart={onStart} onControl={onControl} size="md" />
      </span>
    </>
  );
}

/** One line under the tools: what is missing, what saving changes, or how far it is. */
export function PlanNote({ mission, diff, problems }) {
  const tally = counts(mission);
  if (problems.length) return <p className="nx-or-diff" role="status">{problems.length === 1 ? "One thing is still missing." : `${problems.length} things are still missing.`}</p>;
  if (mission && diff.kind !== "same") return <p className="nx-or-diff">{diffWords(diff)}</p>;
  if (mission) return <p className="nx-page-hint nx-or-state" data-state={missionControls(mission).label}>{missionControls(mission).label}, {tally.done} of {tally.total} done</p>;
  return <p className="nx-page-hint">Write what should be true when it's done, then one step for each agent. Nothing starts until you press Save and start.</p>;
}

export function OrchestraHeader({ doc, mission, diff, problems, busy, onSave, onStart, onControl, onOpen, missions, superseded, scope, inline, folded, onFold, onClose, headRef }) {
  const goal = doc.blocks.find(block => block.type === "goal")?.text?.trim();
  const controls = missionControls(mission);
  const tally = counts(mission);
  const version = (doc.history?.length || 0) + 1;
  const pending = mission && diff.kind !== "same";
  const title = goal || "New plan";
  const tokens = mission?.usage?.reportedTokens;
  return (
    <header ref={headRef} className={`nx-or-head${inline ? " is-inline" : ""}${folded ? " is-folded" : ""}`}>
      <div className="nx-or-head-main">
        {folded ? (
          <h2><button type="button" className="nx-or-head-goal" title={title} onClick={() => onFold(false)}>{title}</button></h2>
        ) : <h2 title={title}>{title}</h2>}
        {mission ? <span className="nx-or-state" data-state={controls.label}>
          <StatusDot tone={PHASE_TONE[controls.label] || "idle"} pulse={controls.label === "Running"} />{controls.label}
          <span className="nx-or-tally">{tally.done} of {tally.total} done{tally.running ? ` · ${tally.running} running` : ""}{tally.blocked ? ` · ${tally.blocked} blocked` : ""}{version > 1 ? ` · version ${version}` : ""}{tally.review ? ` · ${tally.review} to review` : ""}{tokens ? ` · ${compactTokens(tokens)} tokens` : ""}</span>
        </span> : <p className="nx-or-explainer">{problems.length ? <strong role="status">{problems.length === 1 ? "One thing is still missing." : `${problems.length} things are still missing.`}</strong>
          : "Say what you want, split it into tasks and choose who does each one. Their work shows up here once you start it."}</p>}
      </div>
      <div className="nx-or-head-actions" data-nx-tour="plan-actions">
        <SourceMenu missions={missions} superseded={superseded} scope={scope} onPick={onOpen} />
        <PlanActions mission={mission} diff={diff} busy={busy} pending={pending} controls={controls} onSave={onSave} onStart={onStart} onControl={onControl} />
        {onFold ? <IconButton size="sm" aria-expanded={!folded} label={folded ? "Show the plan" : "Fold the plan away"} onClick={() => onFold(!folded)}><DisclosureIcon open={!folded} /></IconButton> : null}
        {onClose ? <CloseButton size="sm" label={inline ? "Close the plan in this chat" : "Close the plan"} onClick={onClose} /> : null}
      </div>
      {pending && !folded ? (
        <p className="nx-or-diff">{diffWords(diff)}</p>
      ) : null}
    </header>
  );
}

export function ApprovalBar({ count, busy, onApprove, onDismiss }) {
  return (
    <div className="nx-or-approval" role="alert" data-nx-tour="plan-approve">
      <Icon as={ShieldCheck} size={16} />
      <p>Starting hands {count === 1 ? "this task" : `these ${count} tasks`} to {count === 1 ? "its agent" : "their agents"} as written below, with the limits you set.</p>
      <Button size="sm" variant="primary" loading={busy} onClick={onApprove}>Approve and start</Button>
      <CloseButton size="sm" label="Not now" onClick={onDismiss} />
    </div>
  );
}

/** Open the Conductor's own planner (its pane), for "Let the Conductor plan it". */
export const openConductorPlanner = () => os.showPane("mission", "conductor:new");
