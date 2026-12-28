import { PaneLoading } from "./NxPaneLoading.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { reducedMotion } from "./nxMorph.js";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Bot, Plus, Workflow } from "lucide-react";

import "./nxOrchestra.css";
import { NxMissionTimeline } from "./NxMissionTimeline.jsx";
import { Page } from "./NxPage.jsx";
import { Button, Icon, local } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { autopilotGet, conductorGet } from "./nxAgentsApi.js";
import { shapeJob } from "./nxConductorModel.js";
import { AgentBlock, BudgetBlock, ChecksBlock, GoalBlock, Missing, NoteBlock, TaskBlock } from "./NxOrchestraBlocks.jsx";
import { ApprovalBar, OrchestraHeader, PlanNote, PlanTools, openConductorPlanner } from "./NxOrchestraHeader.jsx";
import { BlockShell, SlashMenu, useModelHints } from "./NxOrchestraParts.jsx";
import { applyDoc, approveAndStart, controlMission, useMissionList, useRunChats } from "./nxOrchestraApi.js";
import { loadDoc, storeDoc } from "./nxOrchestraStore.js";
import {
  blockLabel, compileDoc, diffDoc, docFromAutopilot, docFromConductor, docFromMission, emptyDoc, insertBlock, makeBlock, moveBlock, numbering, removeBlock,
} from "./nxOrchestraModel.js";

// Paul's orchestration: a typeset block document inside the chat that
// defines a mission (goal, agents, tasks, budget, acceptance) and is also its
// live control surface (start, pause, stop, per-task state with the reason,
// redirect by editing, a link from a running task to its chat). Everything
// shown is the stored mission's real state; edits become either an in-place
// redirect or a new mission version (nxOrchestraModel.diffDoc).

const localKey = (missionId, taskId) => (String(taskId).startsWith(`${missionId}:`) ? String(taskId).slice(missionId.length + 1) : String(taskId));

/** A draft worth keeping: anything typed beyond the seeded blocks. */
const hasContent = doc => Boolean(doc && !doc.missionId && doc.blocks.some(block =>
  (block.text || block.prompt || block.title || block.model || block.role || "").trim() || (block.items || []).some(item => item.trim())));

function useDoc(scope, session, missions, ready) {
  const [doc, setDoc] = useState(() => loadDoc(scope));
  // A chat opened for the first time: its newest stored mission, or a fresh page in its folder.
  useEffect(() => {
    const saved = loadDoc(scope);
    if (saved) { setDoc(saved); return; }
    if (!ready) { setDoc(null); return; }
    const superseded = new Set(missions.map(mission => mission.plan?.supersedes).filter(Boolean));
    const linked = scope ? missions.filter(mission => mission.plan?.sessionId === scope && !superseded.has(mission.id)).at(-1) : null;
    setDoc(linked ? docFromMission(linked, scope) : emptyDoc({ sessionId: scope, folder: session?.cwd || "" }));
  }, [scope, ready]); // eslint-disable-line react-hooks/exhaustive-deps -- seeds once per chat, after the first mission read
  useEffect(() => {
    if (!doc) return undefined;
    const timer = setTimeout(() => storeDoc(scope, doc), 250);
    return () => clearTimeout(timer);
  }, [scope, doc]);
  return [doc, setDoc];
}

export function NxOrchestra({ scope = "", session = null, request = null, folders = [], onOpenChat, onClose, inline = false, reveal = 0, phone = false }) {
  const list = useMissionList(true);
  const ready = list.status !== "loading";
  const [doc, setDoc] = useDoc(scope, session, list.missions, ready);
  const mission = doc?.missionId ? list.missions.find(item => item.id === doc.missionId) || null : null;
  const superseded = useMemo(() => new Set(list.missions.map(item => item.plan?.supersedes).filter(Boolean)), [list.missions]);
  const runChats = useRunChats(mission);
  const models = useModelHints();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [approval, setApproval] = useState(null);
  const [asked, setAsked] = useState(false); // Save was pressed with something missing: each field now says what it needs
  const [focusId, setFocusId] = useState(null);
  const [focusField, setFocusField] = useState(null);
  const [drag, setDrag] = useState(null); // { id, over, position }
  const [footSlash, setFootSlash] = useState(false);
  const [slashAt, setSlashAt] = useState(null); // { element, index, replaceId }
  const footRef = useRef(null);
  const pageRef = useRef(null);
  const headRef = useRef(null);
  const handled = useRef(0);
  // Inside a chat the document can fold down to its head strip, so the
  // conversation keeps the screen and Start/Pause/Stop stay in reach.
  const [folded, setFoldedState] = useState(() => inline && local.get(`orch.fold.${scope}`, false) === true);
  const setFolded = useCallback(value => { setFoldedState(value); local.set(`orch.fold.${scope}`, value); }, [scope]);

  const compiled = useMemo(() => (doc ? compileDoc(doc) : { problems: [], request: null }), [doc]);
  const diff = useMemo(() => (doc ? diffDoc(doc, mission) : { kind: "new", redirects: [], reasons: [], keepDone: [] }), [doc, mission]);
  const marks = useMemo(() => numbering(doc?.blocks || []), [doc]);
  const liveByKey = useMemo(() => new Map((mission?.tasks || []).map(task => [localKey(mission.id, task.id), task])), [mission]);
  const pendingByKey = useMemo(() => new Map(diff.redirects.map(change => [change.key, "Edited. It starts with your new words."])), [diff]);

  // Replace the page (another mission, a checklist, a plan) and keep the old draft one Undo away.
  const docRef = useRef(doc);
  docRef.current = doc;
  const replace = useCallback((next, message) => {
    const previous = docRef.current;
    if (hasContent(previous)) os.notify({ level: "info", message: message || "Opened in the document.", action: { label: "Undo", run: () => setDoc(previous) } });
    else if (message) os.notify({ level: "info", message });
    setDoc(next);
    setApproval(null); setError(""); setAsked(false);
  }, [setDoc]);

  const open = useCallback(async target => {
    setError("");
    try {
      if (target === "new" || target.startsWith("new:")) replace(emptyDoc({ sessionId: scope, folder: target.slice(4) || session?.cwd || "" }));
      else if (target === "conductor-pane") openConductorPlanner();
      else if (target.startsWith("autopilot:")) {
        const run = await autopilotGet(target.slice(10));
        replace(docFromAutopilot(run?.run || run, { sessionId: scope, folder: session?.cwd || "" }), "Your Autopilot checklist is open here. Choose who does what, then save.");
      } else if (target.startsWith("conductor:")) {
        const job = shapeJob(await conductorGet(target.slice(10)));
        replace(docFromConductor(job, scope), "The Conductor's plan is open here. Check who does what, then save.");
      } else {
        const id = target.startsWith("mission:") ? target.slice(8) : target;
        const found = list.missions.find(item => item.id === id);
        if (!found) throw new Error("That plan isn't on this PC any more.");
        replace(docFromMission(found, scope));
      }
    } catch (failure) { setError(failure?.message || "That couldn't be opened."); }
  }, [list.missions, replace, scope, session?.cwd]);

  // Requests from elsewhere (launcher, Builder, Autopilot panel, a bus pane.show), once the missions are read.
  // Opened from the header, the composer or another surface: unfold and bring
  // the document into view at the top of the conversation.
  useEffect(() => {
    if (!inline || !reveal) return undefined;
    setFoldedState(false);
    const timer = setTimeout(() => headRef.current?.closest(".nx-thread")?.scrollTo({ top: 0, behavior: reducedMotion() ? "auto" : "smooth" }), 80);
    return () => clearTimeout(timer);
  }, [inline, reveal]);

  useEffect(() => {
    if (!request || request.seq <= handled.current || !request.target || !ready || !doc) return;
    handled.current = request.seq;
    void open(request.target);
  }, [request, ready, doc, open]);

  // Focus lands in the same commit as the new block, so the first keystroke after
  // "+", Ctrl+Enter or a slash pick already goes into it.
  useLayoutEffect(() => {
    if (!focusId) return;
    const target = pageRef.current?.querySelector(`[data-block="${focusId}"] [data-orch-first]`) || pageRef.current?.querySelector(`[data-block="${focusId}"] textarea, [data-block="${focusId}"] input`);
    target?.focus();
    target?.scrollIntoView?.({ block: "nearest" });
    setFocusId(null);
  }, [focusId]);
  // What is missing is named at its own field; the first one gets the caret.
  useLayoutEffect(() => {
    if (!focusField) return;
    const root = focusField.block ? pageRef.current?.querySelector(`[data-block="${focusField.block}"]`) : pageRef.current;
    const field = root?.querySelector(`[data-field="${focusField.field}"]`);
    (field?.matches("textarea, input, select, button") ? field : field?.querySelector("button, input"))?.focus();
    field?.scrollIntoView?.({ block: "center" });
    setFocusField(null);
  }, [focusField]);

  if (!doc) {
    return <section className={`nx-or${inline ? " is-inline" : ""}`} aria-label="The plan"><PaneLoading what="the plan" shape="form" /></section>;
  }

  const blocks = doc.blocks;
  const agents = blocks.filter(block => block.type === "agent");
  const tasks = blocks.filter(block => block.type === "task");
  const goal = blocks.find(block => block.type === "goal")?.text || "";
  const update = change => setDoc(current => ({ ...current, ...change(current) }));
  const patchBlock = id => fields => update(current => ({ blocks: current.blocks.map(block => (block.id === id ? { ...block, ...fields } : block)) }));
  const insertAt = (index, type) => {
    const block = makeBlock(type, doc);
    update(current => ({ blocks: insertBlock(current.blocks, index, block) }));
    setFocusId(block.id);
  };
  // A new task or agent joins its own kind, so the checks stay the last word of the plan.
  const addOne = type => { const last = blocks.findLastIndex(block => block.type === type); insertAt(last < 0 ? blocks.length : last + 1, type); };
  const move = (from, to) => { if (to >= 0 && to < blocks.length) update(current => ({ blocks: moveBlock(current.blocks, from, to) })); };
  const remove = id => {
    const index = blocks.findIndex(block => block.id === id);
    const previous = doc;
    update(current => ({ blocks: removeBlock(current.blocks, id) }));
    os.notify({ level: "info", message: `${blockLabel(blocks[index]?.type)} deleted.`, action: { label: "Undo", run: () => setDoc(previous) } });
    const neighbour = blocks[index - 1] || blocks[index + 1];
    if (neighbour) setFocusId(neighbour.id);
  };
  const duplicate = index => {
    const source = blocks[index];
    const fresh = makeBlock(source.type, doc);
    const { doneIn: _finished, ...rest } = structuredClone(source);
    const block = { ...rest, id: fresh.id, ...(source.type === "task" ? { key: fresh.key } : {}) };
    update(current => ({ blocks: insertBlock(current.blocks, index + 1, block) }));
    setFocusId(block.id);
  };

  const onDragStart = (event, id) => {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/x-nx-block", id);
    setDrag({ id, over: null, position: null });
  };
  const onDragOver = (event, id) => {
    if (!drag) return;
    event.preventDefault();
    const rect = event.currentTarget.getBoundingClientRect();
    const position = event.clientY < rect.top + rect.height / 2 ? "before" : "after";
    if (drag.over !== id || drag.position !== position) setDrag({ ...drag, over: id, position });
  };
  const onDrop = (event, id) => {
    if (!drag) return;
    event.preventDefault();
    const from = blocks.findIndex(block => block.id === drag.id);
    let to = blocks.findIndex(block => block.id === id) + (drag.position === "after" ? 1 : 0);
    if (from < to) to -= 1;
    move(from, to);
    setDrag(null);
  };

  const save = async start => {
    if (compiled.problems.length) { setAsked(true); setFocusField(compiled.problems[0]); return; }
    setAsked(false);
    setBusy(start ? "start" : "save"); setError("");
    try {
      const result = await applyDoc(doc, mission);
      setDoc(result.doc);
      await list.refresh();
      if (result.kind === "redirect") os.notify({ level: "info", message: `${result.count} task${result.count === 1 ? "" : "s"} changed. The rest of the plan is as it was.` });
      if (result.kind === "version") os.notify({ level: "info", message: `Saved as version ${(result.doc.history?.length || 0) + 1}. The one before is stopped.` });
      if (start) await begin(result.missionId);
    } catch (failure) { setError(failure?.message || "The plan couldn't be saved."); }
    finally { setBusy(""); }
  };
  const begin = async missionId => {
    const outcome = await controlMission(missionId, "start");
    if (outcome.approval) setApproval({ id: outcome.approval, missionId });
    else { setApproval(null); await list.refresh(); }
  };
  const start = async () => {
    setBusy("start"); setError("");
    try { await begin(mission.id); } catch (failure) { setError(failure?.message || "It couldn't start."); } finally { setBusy(""); }
  };
  const control = async action => {
    setBusy(action); setError("");
    try { await controlMission(mission.id, action); await list.refresh(); } catch (failure) { setError(failure?.message || `It couldn't ${action}.`); } finally { setBusy(""); }
  };
  const approve = async () => {
    setBusy("approve"); setError("");
    try {
      const outcome = await approveAndStart(approval.missionId, approval.id);
      if (outcome.approval) setApproval({ id: outcome.approval, missionId: approval.missionId });
      else setApproval(null);
      await list.refresh();
    } catch (failure) { setError(failure?.message || "Your yes didn't reach your PC. Try again."); }
    finally { setBusy(""); }
  };
  const problems = asked ? compiled.problems : [];

  const body = block => {
    const slash = element => setSlashAt({ element, index: blocks.indexOf(block) + 1, replaceId: isEmptyBlock(block) ? block.id : null });
    const patch = patchBlock(block.id);
    switch (block.type) {
      case "goal": return <GoalBlock block={block} patch={patch} folders={folders} slash={slash} problems={problems} />;
      case "agent": return <AgentBlock block={block} label={marks.agents.get(block.id)} patch={patch} slash={slash} models={models} problems={problems} />;
      case "task": return (
        <TaskBlock block={block} label={marks.tasks.get(block.id)} patch={patch} slash={slash} agents={agents} tasks={tasks} numbering={marks} goal={goal}
          live={block.doneIn ? null : liveByKey.get(block.key)} runChats={runChats} onOpenChat={onOpenChat} pending={pendingByKey.get(block.key)} problems={problems} />
      );
      case "budget": return <BudgetBlock block={block} patch={patch} slash={slash} problems={problems} />;
      case "checks": return <ChecksBlock block={block} patch={patch} slash={slash} problems={problems} />;
      default: return <NoteBlock block={block} patch={patch} slash={slash} onRemove={() => remove(block.id)} />;
    }
  };

  const head = (
    <OrchestraHeader doc={doc} mission={mission} diff={diff} problems={problems} busy={busy} onSave={save} onStart={start} onControl={control}
      onOpen={target => void open(target)} missions={list.missions} superseded={superseded} scope={scope}
      inline={inline} folded={inline && folded && !approval} onFold={inline ? setFolded : null} onClose={phone && !inline ? null : onClose} headRef={headRef} />
  );
  const page = (
    <div className="nx-or-page">
      {approval ? <ApprovalBar count={compiled.request?.tasks?.length || mission?.tasks?.length || 0} busy={busy === "approve"} onApprove={() => void approve()} onDismiss={() => setApproval(null)} /> : null}
      {error ? <p className="nx-or-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      {list.status === "offline" ? <p className="nx-or-error" role="status">Neyvia on your PC can't be reached. Keep writing; you can save when it is back.</p> : null}
      {mission ? <NxMissionTimeline mission={`mission:${mission.id}`} variant="card" onOpenChat={onOpenChat} className="nx-or-timeline" /> : null}
      {blocks.map((block, index) => (
        <BlockShell key={block.id} block={block} index={index} count={blocks.length}
          label={block.type === "task" ? `Task ${marks.tasks.get(block.id)}` : block.type === "agent" ? `Agent ${marks.agents.get(block.id)}` : blockLabel(block.type)}
          tone={block.type === "task" ? (block.doneIn ? "done" : liveByKey.get(block.key)?.status || "") : ""}
          drop={drag?.over === block.id && drag.id !== block.id ? drag.position : null}
          onDragStart={onDragStart} onDragOver={onDragOver} onDrop={onDrop} onDragEnd={() => setDrag(null)}
          onMove={to => move(index, to)} onDuplicate={() => duplicate(index)} onRemove={() => remove(block.id)} onInsert={type => insertAt(index + 1, type)}>
          {body(block)}
        </BlockShell>
      ))}
      <div className="nx-or-foot" data-nx-tour="plan-add">
        <Button size="sm" icon={Workflow} data-field="end" onClick={() => addOne("task")}>Add a task</Button>
        <Button size="sm" icon={Bot} onClick={() => addOne("agent")}>Add an agent</Button>
        <button ref={footRef} type="button" className="nx-or-add" title="Or type / on an empty line" onClick={() => setFootSlash(true)}>
          <Icon as={Plus} size={14} /><span>Budget, checks or a note</span>
        </button>
      </div>
      <Missing problems={problems} field="end" />
    </div>
  );
  const menus = (
    <>
      <SlashMenu anchor={footRef.current} open={footSlash} onClose={() => setFootSlash(false)} onPick={type => insertAt(blocks.length, type)} />
      <SlashMenu anchor={slashAt?.element || null} open={Boolean(slashAt)} onClose={() => setSlashAt(null)}
        onPick={type => {
          const at = slashAt;
          if (at?.replaceId) {
            const position = blocks.findIndex(block => block.id === at.replaceId);
            const block = makeBlock(type, doc);
            update(current => ({ blocks: current.blocks.map(entry => (entry.id === at.replaceId ? block : entry)) }));
            setFocusId(block.id);
            if (position < 0) insertAt(at.index, type);
          } else insertAt(at?.index ?? blocks.length, type);
        }} />
    </>
  );

  // In a chat: the head strip stays pinned at the top of the conversation and
  // the page sits above the first message, scrolling with it.
  if (inline) {
    return (
      <>
        {head}
        {folded && !approval ? null : (
          <section className={`nx-or is-inline${phone ? " is-phone" : ""}`} aria-label="The plan" ref={pageRef}>
            {page}
            {menus}
          </section>
        )}
      </>
    );
  }
  return (
    <Page label="The plan" className={`nx-wk-team nx-or-screen${phone ? " is-phone" : ""}`} onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented && !event.target.closest?.("textarea, input, select")) { event.stopPropagation(); onClose?.(); } }}
      tools={<PlanTools mission={mission} diff={diff} busy={busy} onSave={save} onStart={start} onControl={control} onOpen={target => void open(target)} missions={list.missions} superseded={superseded} scope={scope} onClose={onClose} />}>
      <PlanNote mission={mission} diff={diff} problems={problems} />
      <div className="nx-or" ref={pageRef}>{page}</div>
      {menus}
    </Page>
  );
}

/** A note or an untouched block is replaced by the block picked from "/"; anything else gets the new block below it. */
function isEmptyBlock(block) {
  return block.type === "note" && !String(block.text || "").trim();
}
