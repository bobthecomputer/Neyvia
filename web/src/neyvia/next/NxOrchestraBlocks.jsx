import { DisclosureIcon } from "./NxDisclosure.jsx";
import { useId, useState } from "react";
import { flushSync } from "react-dom";
import { CornerDownRight, ShieldAlert } from "lucide-react";

import { ProviderMark } from "./ProviderMark.jsx";
import { EvidenceLink } from "./NxNightShiftParts.jsx";
import { Icon } from "./nxPrimitives.jsx";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { folderWords } from "./nxFolderWords.js";
import { modelLabel } from "./nxSubAgentModel.js";
import { markForHarness } from "./nxMissionsModel.js";
import { AutoText, LiveLink, StatusChip } from "./NxOrchestraParts.jsx";
import { EFFORTS, HARNESSES, PERMISSIONS, agentName, compileTaskPrompt, formatTokens, taskStatus } from "./nxOrchestraModel.js";

// The blocks of the orchestration document. Each one is edited in place; a
// task also carries its live state from the stored mission.

const Kicker = ({ children }) => <div className="nx-or-kicker">{children}</div>;

/** What is still missing, said at the field that misses it. Empty until the person has pressed Save once. */
function Missing({ problems = [], block, field }) {
  const found = problems.find(problem => problem.field === field && (problem.block || null) === (block?.id || null));
  return found ? <p className="nx-or-missing" role="alert">{found.text}</p> : null;
}
export { Missing };

export function GoalBlock({ block, patch, folders, slash, locked, problems }) {
  return (
    <>
      <Kicker>Goal</Kicker>
      <AutoText first data-field="goal" data-nx-tour="plan-goal" className="nx-or-goal" value={block.text} onChange={text => patch({ text })} onSlash={slash} readOnly={locked}
        placeholder="What should be true when it's done?" aria-label="Goal" />
      <Missing problems={problems} block={block} field="goal" />
      <div className="nx-or-folder" data-field="folder" data-nx-tour="plan-folder" data-chosen={block.folder ? "" : undefined}>
        {locked ? folderWords("", block.folder) : <NxFolderPicker compact value={block.folder ? { path: block.folder } : null} recent={folders} onChange={next => patch({ folder: next.path })} />}
      </div>
      <Missing problems={problems} block={block} field="folder" />
    </>
  );
}

function Field({ label, children, wide = false }) {
  return <label className={`nx-or-field${wide ? " is-wide" : ""}`}><span>{label}</span>{children}</label>;
}

/** The choices already made for an agent, in one line: pressing it opens them. */
function agentWords(block) {
  const app = HARNESSES.find(harness => harness.id === block.harness)?.label || "No app yet";
  const effort = EFFORTS.find(([id]) => id && id === block.effort)?.[1];
  const may = { "read-only": "can only read", workspace: "can change files", "full-access": "full access" }[block.permissionMode] || "can only read";
  return [app, block.model ? modelLabel(block.model) : "its usual model", effort ? `${effort.toLowerCase()} effort` : "", may].filter(Boolean).join(", ");
}

export function AgentBlock({ block, label, patch, slash, models, problems }) {
  const list = useId();
  const aria = `Agent ${label}`;
  const full = block.permissionMode === "full-access";
  const missing = problems?.some(problem => problem.field === "harness" && problem.block === block.id);
  const [open, setOpen] = useState(false);
  const shown = open || missing;
  return (
    <>
      <Kicker>Agent {label}</Kicker>
      <div className="nx-or-agent-head">
        <ProviderMark id={markForHarness(block.harness)} size={18} />
        <AutoText first single className="nx-or-name" value={block.name} onChange={name => patch({ name })} onSlash={slash}
          placeholder={agentName({ ...block, name: "" })} aria-label={`${aria} name`} />
        <AutoText single className="nx-or-role" value={block.role} onChange={role => patch({ role })} placeholder="What it is for, like “reviews every change”" aria-label={`${aria} role`} />
      </div>
      <button type="button" className="nx-or-disclose" aria-expanded={shown} onClick={() => setOpen(!shown)}><DisclosureIcon open={shown} />{agentWords(block)}</button>
      {shown ? <div className="nx-or-defs" role="group" aria-label={`${aria} settings`}>
        <Field label="Works in">
          <select data-field="harness" className="nx-or-inline" value={block.harness} onChange={event => patch({ harness: event.target.value })}>
            {HARNESSES.map(harness => <option key={harness.id} value={harness.id}>{harness.label}</option>)}
          </select>
        </Field>
        <Field label="Model">
          <input className="nx-or-inline" list={list} value={block.model} onChange={event => patch({ model: event.target.value })} placeholder="Its usual" spellCheck={false} />
          <datalist id={list}>{(models[block.harness] || []).map(model => <option key={model} value={model}>{modelLabel(model)}</option>)}</datalist>
        </Field>
        <Field label="Effort">
          <select className="nx-or-inline" value={block.effort} onChange={event => patch({ effort: event.target.value })}>
            {EFFORTS.map(([id, words]) => <option key={id || "usual"} value={id}>{words}</option>)}
          </select>
        </Field>
        <div className="nx-or-field is-perm">
          <span id={`${list}-perm`}>What it may do</span>
          <div role="radiogroup" aria-labelledby={`${list}-perm`} className="nx-or-perm">
            {PERMISSIONS.map(mode => (
              <button key={mode.id} type="button" role="radio" aria-checked={block.permissionMode === mode.id}
                className={`${block.permissionMode === mode.id ? "is-on" : ""}${mode.id === "full-access" ? " is-full" : ""}`}
                onClick={() => patch({ permissionMode: mode.id })}>{mode.label}</button>
            ))}
          </div>
        </div>
      </div> : null}
      <Missing problems={problems} block={block} field="harness" />
      {full ? <p className="nx-or-warn"><Icon as={ShieldAlert} size={13} />Full access: this agent may run any command and change files outside the folder.</p> : null}
      {shown || block.prompt ? <AutoText className="nx-or-prose" value={block.prompt} onChange={prompt => patch({ prompt })}
        placeholder="Anything it should always keep in mind (optional)" aria-label={`${aria} instructions`} /> : null}
    </>
  );
}

function Requires({ block, tasks, numbering, onChange }) {
  const others = tasks.filter(task => task.key !== block.key);
  if (!others.length) return null;
  const toggle = key => onChange(block.needs.includes(key) ? block.needs.filter(need => need !== key) : [...block.needs, key]);
  return (
    <div className="nx-or-requires" role="group" aria-label={`Task ${numbering.taskLabel(block.key)} starts after`}>
      <span>Starts after</span>
      {others.map(task => {
        const on = block.needs.includes(task.key);
        return (
          <button key={task.key} type="button" aria-pressed={on} className={`nx-or-req${on ? " is-on" : ""}`} onClick={() => toggle(task.key)}
            title={on ? `Remove: ${task.title || task.key}` : `Start after ${task.title || task.key}`}>
            {numbering.taskLabel(task.key)}{task.title ? <span>{task.title}</span> : null}
          </button>
        );
      })}
    </div>
  );
}

// Enter in a check adds the next one and moves the caret there before the next
// keystroke arrives.
function addAfter(event, add, index) {
  const list = event.target.closest("ol");
  flushSync(add);
  list?.querySelectorAll("textarea")[index + 1]?.focus();
}

function Checks({ items, onChange, label }) {
  const update = (index, text) => onChange(items.map((item, position) => (position === index ? text : item)));
  return (
    <ol className="nx-or-checks" aria-label={label}>
      {items.map((item, index) => (
        <li key={index}>
          <AutoText single value={item} onChange={text => update(index, text)} placeholder={index ? "Another check" : "Done when…"}
            aria-label={`${label} ${index + 1}`}
            onEnter={event => addAfter(event, () => onChange([...items.slice(0, index + 1), "", ...items.slice(index + 1)]), index)}
            onEmptyBackspace={items.length > 1 ? () => { onChange(items.filter((_, position) => position !== index)); } : null} />
        </li>
      ))}
    </ol>
  );
}

export function TaskBlock({ block, label, patch, slash, agents, tasks, numbering, goal, live, runChats, onOpenChat, pending, problems }) {
  const [showPrompt, setShowPrompt] = useState(false);
  const aria = `Task ${label}`;
  const agent = agents.find(entry => entry.id === block.agent);
  const status = block.doneIn ? { status: "done", label: "Done earlier", tone: "green", reason: "Finished in an earlier version; kept as is." } : taskStatus(live);
  const session = live?.runId ? runChats[live.runId] : null;
  const evidence = live?.evidence;
  const locked = live?.status === "running" || Boolean(block.doneIn);
  return (
    <>
      <div className="nx-or-task-head">
        <span className="nx-or-num" aria-hidden="true">{label}</span>
        <AutoText first single data-field="title" className="nx-or-title" value={block.title} onChange={title => patch({ title })} onSlash={slash} readOnly={locked}
          placeholder="Name this task" aria-label={`${aria} title`} />
        <label className="nx-or-assign" title="Who does it">
          <Icon as={CornerDownRight} size={13} />
          {agent ? <ProviderMark id={markForHarness(agent.harness)} size={13} /> : null}
          <select data-field="agent" className="nx-or-inline" value={block.agent} disabled={locked} onChange={event => patch({ agent: event.target.value, verbatim: false })} aria-label={`${aria} agent`}>
            <option value="">{block.verbatim ? "As it was saved" : "Choose who"}</option>
            {agents.map((entry, index) => <option key={entry.id} value={entry.id}>{agentName(entry)}{agents.some(other => other !== entry && agentName(other) === agentName(entry)) ? ` ${index + 1}` : ""}</option>)}
          </select>
        </label>
        <StatusChip status={status} />
      </div>
      {status?.reason && status.status !== "done" ? <p className={`nx-or-reason is-${status.status}`}>{status.reason}</p> : null}
      <Missing problems={problems} block={block} field="title" />
      <Missing problems={problems} block={block} field="agent" />
      <AutoText data-field="prompt" data-nx-tour={`plan-T${label}`} className="nx-or-prose" value={block.prompt} readOnly={locked} onChange={prompt => patch({ prompt })}
        placeholder="What the agent should do" aria-label={`${aria} prompt`} />
      <Missing problems={problems} block={block} field="prompt" />
      <Requires block={block} tasks={tasks} numbering={numbering} onChange={needs => patch({ needs })} />
      <Checks items={block.checks?.length ? block.checks : [""]} onChange={checks => patch({ checks: checks.length === 1 && !checks[0] ? [] : checks })} label={`${aria} done when`} />
      <div className="nx-or-task-foot">
        <button type="button" className="nx-or-disclose" aria-expanded={showPrompt} onClick={() => setShowPrompt(open => !open)}>
          <DisclosureIcon open={showPrompt} />What the agent will read{block.verbatim ? " (sent as you wrote it)" : ""}
        </button>
        <LiveLink sessionId={session} onOpenChat={onOpenChat} label={live?.status === "running" ? "Watch it work" : "Open its chat"} />
        {evidence && live?.status === "done" ? <EvidenceLink evidence={evidence} onOpenChat={onOpenChat} /> : null}
        {pending ? <span className="nx-or-pending">{pending}</span> : null}
      </div>
      {showPrompt ? <pre className="nx-or-compiled" tabIndex={0} aria-label={`${aria}: what the agent will read`}>{compileTaskPrompt(block, agent, goal)}</pre> : null}
    </>
  );
}

export function BudgetBlock({ block, patch, slash, problems }) {
  const row = (field, unit, label, first = false) => (
    <label className="nx-or-bound">
      <span>At most</span>
      <input className="nx-or-inline is-num" inputMode="numeric" value={block[field]} onChange={event => patch({ [field]: event.target.value })}
        onKeyDown={event => { if (first && event.key === "/" && !block[field]) { event.preventDefault(); slash(event.currentTarget); } }}
        data-orch-first={first || undefined} data-field={first ? "budget" : undefined} placeholder="no limit" aria-label={label} />
      <span>{unit}{field !== "maxTaskMinutes" && formatTokens(block[field]) ? ` (${formatTokens(block[field])})` : null}</span>
    </label>
  );
  return (
    <>
      <Kicker>Budget</Kicker>
      <div className="nx-or-bounds">
        {row("maxTokens", "tokens for all of it", "Token limit for the whole plan", true)}
        {row("maxTaskTokens", "tokens for each task", "Token limit for each task")}
        {row("maxTaskMinutes", "minutes for each task", "Time limit for each task in minutes")}
      </div>
      <Missing problems={problems} block={block} field="budget" />
    </>
  );
}

export function ChecksBlock({ block, patch, slash, problems }) {
  const items = block.items?.length ? block.items : [""];
  return (
    <>
      <Kicker>All of it is done when</Kicker>
      <ol className="nx-or-checks" aria-label="All of it is done when">
        {items.map((item, index) => (
          <li key={index}>
            <AutoText single first={index === 0} data-field={index ? undefined : "checks"} data-nx-tour={index ? undefined : "plan-check"} value={item} onSlash={index === 0 ? slash : null}
              onChange={text => patch({ items: items.map((value, position) => (position === index ? text : value)) })}
              placeholder={index ? "Another check" : "Something you can open, press or read to be sure"} aria-label={`Check ${index + 1}`}
              onEnter={event => addAfter(event, () => patch({ items: [...items.slice(0, index + 1), "", ...items.slice(index + 1)] }), index)}
              onEmptyBackspace={items.length > 1 ? () => patch({ items: items.filter((_, position) => position !== index) }) : null} />
          </li>
        ))}
      </ol>
      <Missing problems={problems} block={block} field="checks" />
    </>
  );
}

export function NoteBlock({ block, patch, slash, onRemove }) {
  return (
    <AutoText first className="nx-or-prose is-note" value={block.text} onChange={text => patch({ text })} onSlash={slash}
      onEmptyBackspace={onRemove} placeholder="Write a note, or type / for a block" aria-label="Note" />
  );
}
