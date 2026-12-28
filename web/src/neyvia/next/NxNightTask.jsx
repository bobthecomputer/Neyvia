import { useEffect, useState } from "react";
import { ChevronLeft, CircleStop, Copy, FilePen, FolderOpen, Hand, MessageSquare, Play, SquareCheck } from "lucide-react";

import { EvidenceLink } from "./NxNightShiftParts.jsx";
import { Fold, Menu, Page, Section } from "./NxPage.jsx";
import { AnswerCard, StateWord } from "./NxWorkAsk.jsx";
import { STARTS, MAY, doneWhen, who } from "./nxAwayModel.js";
import { nightshift } from "./nxNightShiftApi.js";
import { canMarkDone, completionBasis, completionOptions, completionPayload } from "./nxNightShiftModel.js";
import { folderWords } from "./nxFolderWords.js";
import { os } from "./nxOsStore.js";
import { Button, useTick } from "./nxPrimitives.jsx";
import { gpuKept, holdNote, holdReason } from "./nxTogetherModel.js";
import { lastedSince, when } from "./nxWhen.js";
import { AWAY, leaveFor } from "./nxWorkPlace.js";

// One task from the list, opened: what was asked, the one thing to do about it, what came out, and its facts folded.
// Every press here asks the PC's own task engine; nothing is marked done without the check the task carries.

// Changed words of a task, by its id, until they are saved or given up: leaving the page is not a decision about them.
const edits = new Map();
const words = task => ({ title: task.title || task.id, prompt: task.prompt || "", needs: task.needs });
const same = (one, other) => one.title === other.title && one.prompt === other.prompt && one.needs.join() === other.needs.join();

/** `changed`: something is written that Escape alone must not throw away. */
function Form({ label, go, busy, ready = true, changed = false, error, onSubmit, onCancel, children, cancel = "Keep it as it was" }) {
  return (
    <form className="nx-wk-form" aria-label={label} onSubmit={event => { event.preventDefault(); if (ready) onSubmit(); }} onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); if (!changed) onCancel(); } }}>
      {children}
      {error ? <p role="alert">{error}</p> : null}
      <footer><Button variant="outline" type="submit" loading={busy} disabled={!ready}>{go}</Button><Button disabled={busy} onClick={onCancel}>{cancel}</Button></footer>
    </form>
  );
}

// What the PC answers when the task moved on while a form was open.
const MOVED = [[/Task changed/, "This task changed somewhere else meanwhile. Copy your words if you need them, then press Keep it as it was to see the newest version."],
  [/Only dormant tasks|recorded attempt cannot be edited/, "This task has started, so its words can't be changed any more. Copy yours and add them as a new task."],
  [/Stop the active harness/, "This task has just started. Close this and press Stop if it should not go on."]];

function useSend(onDone) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = async (action, payload, said) => {
    setBusy(true); setError("");
    try { await nightshift(action, payload); if (said) os.notify({ level: "success", message: said }); setBusy(false); onDone(); }
    catch (failure) { setError(MOVED.find(([said]) => said.test(failure?.message || ""))?.[1] || failure?.message || "That didn't reach your PC. Try again."); setBusy(false); }
  };
  return { busy, error, send };
}

/** The check a task carries, run again now. Some checks need to be told what to look at. */
function CheckForm({ task, onDone, onCancel }) {
  const kind = completionOptions(task)[0]?.value;
  const [value, setValue] = useState({ hash: "", command: "", output: "" });
  const { busy, error, send } = useSend(onDone);
  const needsOutput = kind === "command" || (kind === "result" && !task.runId);
  const ready = kind === "commit" ? Boolean(value.hash.trim() || task.completionEvidence?.hash) : kind === "command" ? Boolean(value.command.trim() && value.output.trim()) : needsOutput ? Boolean(value.output.trim()) : true;
  const field = (key, label) => <label><span>{label}</span><input className="nx-input" value={value[key]} onChange={event => setValue(current => ({ ...current, [key]: event.target.value }))} /></label>;
  return (
    <Form label="Check the result" go="Check it now" busy={busy} ready={ready} error={error} onCancel={onCancel} cancel="Not now" onSubmit={() => void send("tick", { id: task.id, evidence: completionPayload(task, value) }, "The check passed. This task is finished.")}>
      <p>Your PC looks at the result again. It counts as finished only if this is true: <b>{doneWhen(task.completionEvidence)}</b></p>
      {kind === "commit" ? field("hash", "Which commit") : null}
      {kind === "command" ? field("command", "The command you ran") : null}
      {needsOutput ? field("output", "What it said") : null}
    </Form>
  );
}

function HoldForm({ task, onDone, onCancel }) {
  const [reason, setReason] = useState("");
  const { busy, error, send } = useSend(onDone);
  return (
    <Form label="Put it on hold" go="Put it on hold" busy={busy} changed={Boolean(reason.trim())} error={error} onCancel={onCancel} onSubmit={() => void send("block", { id: task.id, reason: holdReason(reason) })}>
      <label><span>What it waits for, if you want to note it</span><input className="nx-input" autoFocus value={reason} placeholder="The new icons" onChange={event => setReason(event.target.value)} /></label>
      <p className="nx-wk-said">It stays on the list and does not start until you press Start.</p>
    </Form>
  );
}

export function AfterChoice({ tasks, value, onChange }) {
  return <div className="nx-wk-after" role="group" aria-label="Starts after">{tasks.map(other => <label key={other.id}><input type="checkbox" checked={value.includes(other.id)} onChange={event => onChange(event.target.checked ? [...value, other.id] : value.filter(id => id !== other.id))} /><span>{other.title || other.id}</span></label>)}</div>;
}
/** What a task may wait for: everything on the list that isn't finished, and what it already waits for. */
export const afterOptions = (tasks, value, skip = "") => tasks.filter(other => other.id !== skip && (other.status !== "done" || value.includes(other.id)));

function EditForm({ task, board, onDone, onCancel }) {
  // `from`: the words these were changed from, and their version, so newer words are never written over.
  const [form, setForm] = useState(() => edits.get(task.id) || { ...words(task), from: words(task), at: task.updatedAt });
  const { title, prompt, needs } = form;
  const expectedUpdatedAt = same(form.from, words(task)) ? task.updatedAt : form.at;
  const changed = !same(form, words(task));
  const put = patch => { const next = { ...form, ...patch }; if (same(next, words(task))) edits.delete(task.id); else edits.set(task.id, next); setForm(next); };
  const over = then => () => { edits.delete(task.id); then(); };
  const { busy, error, send } = useSend(over(onDone));
  const others = afterOptions(board.tasks, needs, task.id);
  return (
    <Form label="Change the task" go="Save it" busy={busy} ready={Boolean(title.trim() && prompt.trim())} changed={changed} error={error} onCancel={over(onCancel)}
      onSubmit={() => void send("edit", { id: task.id, expectedUpdatedAt, patch: { title: title.trim(), prompt: prompt.trim(), needs } }, "Saved. Press Start when you want it to run.")}>
      <label><span>Name</span><input className="nx-input" autoFocus value={title} onChange={event => put({ title: event.target.value })} /></label>
      <label><span>What it should do</span><textarea className="nx-input" rows={4} value={prompt} onChange={event => put({ prompt: event.target.value })} /></label>
      {others.length ? <div className="nx-wk-label"><span>Starts after</span><AfterChoice tasks={others} value={needs} onChange={value => put({ needs: value })} /></div> : null}
      <p>Saving stops it. You press Start again when it reads right.</p>
    </Form>
  );
}

/** The one thing to do about this task now. */
function TaskThing({ row, board, busy, error, act, openChat, onCheck, onEdit, onLimits, canEdit }) {
  const { task, state } = row;
  const start = label => ({ label, icon: Play, busy: busy === "start", disabled: Boolean(busy), onPress: () => act("start", { ids: [task.id] }) });
  const chat = row.sessionId ? { label: "Open its chat", icon: MessageSquare, onPress: openChat } : null;
  const mark = canMarkDone(task) ? { label: "Mark it done", icon: SquareCheck, busy: busy === "accept", disabled: Boolean(busy), onPress: () => act("accept", { id: task.id }) } : null;
  const waiting = (task.dependents || []).map(id => board.byId.get(id)).filter(other => other && other.status !== "done");
  if (state === "needs" && task.yours) return <AnswerCard title="This one is yours to do" error={error} primary={completionOptions(task).length ? { label: "Check that it's done", icon: SquareCheck, onPress: onCheck } : mark}><p>Tasks that wait for it start once it is done.</p></AnswerCard>;
  if (state === "needs" && task.status === "needs_review") return <AnswerCard title="It finished, but the check didn't pass" error={error} primary={{ label: "Check it again", icon: SquareCheck, onPress: onCheck }} quiet={[chat]}><p>{row.line}</p></AnswerCard>;
  // Its chat is where what it lacks can be given; starting it again alone would stop at the same place.
  if (state === "needs") return <AnswerCard tone="error" title={row.line} error={error} primary={chat || start("Start it again")} quiet={[chat ? { ...start("Start it again"), icon: undefined } : null]} />;
  if (row.onHold) return <AnswerCard tone="quiet" title="You put this on hold" error={error} primary={start("Start it")} quiet={[canEdit ? { label: "Change it", onPress: onEdit } : null, chat]}><p>{holdNote(task.reason) ? <>It waits for: <b>{holdNote(task.reason)}</b></> : "It does not start until you press Start."}</p></AnswerCard>;
  if (row.word === "Stopped by you") return <AnswerCard tone="quiet" title="You stopped this" error={error} primary={start("Start it again")} quiet={[chat]} />;
  if (state === "next" && !task.armed && !task.yours) return <AnswerCard tone="quiet" title="Nothing has run yet" error={error} primary={start("Start it")} quiet={[canEdit ? { label: "Change it", onPress: onEdit } : null]}><p>{task.open?.length ? `${row.line}.` : "It begins as soon as there's room."}</p></AnswerCard>;
  // On from the start and never over by itself: without this the task would wait for ever and not say what to do.
  const reserved = state === "next" && /^GPU reserved for (.+)$/i.exec(task.reason || "")?.[1];
  if (reserved) return <AnswerCard tone="quiet" title={`It waits because ${gpuKept(reserved)}`} error={error} primary={onLimits ? { label: "Open the limits", onPress: onLimits } : null}><p>Switch that off under Quiet hours and it starts when there's room.</p></AnswerCard>;
  if (["came", "earlier"].includes(state)) return (
    <AnswerCard tone="quiet" title={completionBasis(task.evidence) === "Observed completion check passed" ? "Finished, and its check passed" : task.status === "needs_review" ? "Finished, not checked" : "Finished"} error={error} primary={mark && waiting.length ? mark : chat || mark}
      quiet={[mark && (waiting.length ? chat : chat && mark), task.status === "needs_review" ? { label: "Do it again", busy: busy === "start", disabled: Boolean(busy), onPress: () => act("start", { ids: [task.id] }) } : null]}>
      {row.line ? <p className="nx-wk-said">{row.line}</p> : null}
      {mark && waiting.length ? <p><b>{waiting[0].title || waiting[0].id}</b>{waiting.length > 1 ? ` and ${waiting.length - 1} more` : ""} waits until you mark this done.</p> : null}
      {task.evidence ? <div><EvidenceLink evidence={task.evidence} onOpenChat={openChat} /></div> : null}
    </AnswerCard>
  );
  return error ? <p className="nx-wk-fault" role="alert">{error}</p> : null;
}

export function TaskView({ row, board, onBack, onChanged, onOpenChat, onLimits }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const { task, state } = row;
  const canEdit = ["waiting", "blocked"].includes(task.status) && !task.runId && !task.evidence;
  const [mode, setMode] = useState(() => (canEdit && edits.has(task.id) ? "edit" : "")); // words left here earlier come back with the task
  useTick(task.status === "running", 20000);
  useEffect(() => { setMode(now => (now === "edit" && edits.has(task.id) ? now : "")); setError(""); }, [task.id, task.status]);
  const act = async (action, payload) => {
    setBusy(action); setError("");
    try { await nightshift(action, payload); await onChanged(); }
    catch (failure) { setError(failure?.message || "That didn't reach your PC. Try again."); }
    finally { setBusy(""); }
  };
  const openChat = () => { leaveFor({ tab: AWAY, open: task.id }); onOpenChat?.(row.sessionId); };
  const canStop = !task.yours && (task.status === "running" || (task.status === "waiting" && task.armed));
  const done = () => { setMode(""); void onChanged(); };
  const asked = Boolean(task.prompt && task.prompt !== row.title);
  const names = ids => ids.map(id => board.byId.get(id)?.title || id).join(", ");
  const facts = [
    ["Who", who(task) + (task.effort ? `, ${task.effort} effort` : "")], ["Ran on", task.modelNote || ""], ["What it may do", task.yours ? "" : MAY.find(item => item.value === task.permissionMode)?.label || ""], ["Folder", task.folder ? <span title={task.folder}>{folderWords(task.folder.split(/[\\/]/).filter(Boolean).pop(), task.folder)}</span> : ""],
    ["Starts", task.status === "waiting" && task.armed ? (task.mode === "night" ? STARTS[1].label : STARTS[0].label) : ""], ["After", names(task.needs)], ["Before", names(task.dependents || [])], ["GPU", task.requiresGpu ? "Needs the GPU" : ""],
    ["Limit", [task.limits?.maxTaskTokens ? `${task.limits.maxTaskTokens.toLocaleString("en-GB")} tokens` : "", task.limits?.maxTaskSeconds ? `${Math.round(task.limits.maxTaskSeconds / 60)} minutes` : ""].filter(Boolean).join(", ")],
    ["Done when", task.completionEvidence ? <span title={task.completionEvidence.path}>{doneWhen(task.completionEvidence)}</span> : ""], ["Files", row.files.join(", ")], ["Last change", when(task.updatedAt)],
  ].filter(([, value]) => value);
  const escape = event => { if (event.key === "Escape" && !event.defaultPrevented && !event.target.closest?.("textarea, input, select")) { event.preventDefault(); event.stopPropagation(); onBack(); } };
  const dot = state === "now" ? "working" : state === "needs" ? (task.status === "blocked" ? "failed" : "needs") : "";
  return (
    <Page label={`Task: ${row.title}`} className="nx-wk-team" onKeyDown={escape} tools={<>
      <Button icon={ChevronLeft} onClick={onBack}>The whole list</Button>
      <span data-end="" className="nx-wk-end">
        {/* A waiting task is held, not stopped: one way, Put it on hold, which keeps it on the list. */}
        {task.status === "waiting" && task.armed && !task.yours ? <Button icon={Hand} disabled={Boolean(busy)} onClick={() => setMode("hold")}>Put it on hold</Button> : null}
        {canStop && task.status === "running" ? <Button icon={CircleStop} loading={busy === "stop"} disabled={Boolean(busy)} onClick={() => void act("stop", { id: task.id })}>Stop</Button> : null}
        <Menu label="More for this task" items={[
          canEdit ? { id: "edit", label: "Change the task", icon: FilePen, onSelect: () => setMode("edit") } : null,
          task.status === "waiting" && !task.armed ? { id: "hold", label: "Put it on hold", icon: Hand, onSelect: () => setMode("hold") } : null,
          !["done", "running"].includes(task.status) && !task.open?.length && completionOptions(task).length ? { id: "check", label: "Check the result", icon: SquareCheck, onSelect: () => setMode("check") } : null,
          task.folder ? { id: "folder", label: "Open its folder", icon: FolderOpen, onSelect: () => { leaveFor({ tab: AWAY, open: task.id }); os.openApp("files", "documents", task.folder); } } : null,
          { id: "copy", label: "Copy what it was asked", icon: Copy, onSelect: () => void navigator.clipboard?.writeText(task.prompt || row.title).then(() => os.notify({ level: "success", message: "Copied" }), () => {}) },
        ]} />
      </span></>}>
      <header className="nx-wk-top">
        <div className="nx-wk-goal"><h2>{row.title}</h2></div>
        <p className="nx-wk-state"><StateWord state={dot}>{state === "now" ? `Working for ${lastedSince(task.updatedAt)}` : row.word || row.line}</StateWord><span>{row.where}</span></p>
      </header>
      {mode === "check" ? <CheckForm task={task} onCancel={() => setMode("")} onDone={done} />
        : mode === "hold" ? <HoldForm task={task} onCancel={() => setMode("")} onDone={done} />
          : mode === "edit" ? <EditForm task={task} board={board} onCancel={() => setMode("")} onDone={done} />
            : state === "now" && row.sessionId ? <AnswerCard tone="quiet" title={row.line} error={error} quiet={[{ label: "Open its chat", icon: MessageSquare, onPress: openChat }]} />
              : <TaskThing row={row} board={board} busy={busy} error={error} act={act} openChat={openChat} canEdit={canEdit} onEdit={() => setMode("edit")} onLimits={onLimits} onCheck={() => setMode("check")} />}
      {mode !== "edit" && asked ? <Section title="What it was asked"><p className="nx-wk-asked">{task.prompt}</p></Section> : null}
      <div className="nx-wk-folds"><Fold label="Details" open={!asked}><dl className="nx-wk-facts is-alone">{facts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl></Fold></div>
    </Page>
  );
}
