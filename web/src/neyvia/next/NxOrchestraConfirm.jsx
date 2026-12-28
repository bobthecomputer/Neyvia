import { DisclosureIcon, DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, Folder, Pause, Play, Square, TriangleAlert, Workflow } from "lucide-react";

import "./nxOrchestraConfirm.css";
import { ProviderMark } from "./ProviderMark.jsx";
import { Button, Icon, Spinner, StatusDot, compactTokens, local, useTick } from "./nxPrimitives.jsx";
import { GenChips } from "./NxGenUi.jsx";
import { callNx } from "./nxApi.js";
import { approveUiRequest, listMissions, missionRequest } from "./nxBus.js";
import { useRunChats } from "./nxOrchestraApi.js";
import { prettyModel } from "./NxModelPicker.jsx";
import { SubAgentCard } from "./NxSubAgents.jsx";
import { canMarkDone } from "./nxNightShiftModel.js";
import { nightshift } from "./nxNightShiftApi.js";
import { missionIdOf, taskRow, workPlanRequest } from "./nxSubAgentModel.js";
import { NxOrchestraPlan, NxOrchestraPlanFor } from "./NxOrchestraPlan.jsx";

// An agent's orchestration proposal, confirmed where it was made (orchestration lives in the chat). The agent calls
// mission.create (stored dormant); this card shows the plan with choices Paul taps instead of typing (which steps, the
// model and effort per harness, per step if he opens one), and one Start. The same card then is the live view: each
// step a sub-agent card (watch, open its thread, write to it), with Pause and Stop.

const MARK = { codex: "codex", "claude-code": "claude", neyvia: "neyvia", opencode: "opencode" };
const HARNESS = { codex: "Codex", "claude-code": "Claude Code", neyvia: "Neyvia", opencode: "OpenCode" };
const EFFORTS = ["low", "medium", "high", "xhigh"];

// One shared read of the mission store for every card in the chat; re-read while something runs.
const shared = { data: null, at: 0, pending: null, listeners: new Set() };
async function readMissions(force = false) {
  if (!force && shared.data && Date.now() - shared.at < 2500) return shared.data;
  if (!shared.pending) {
    shared.pending = listMissions().then(data => { shared.data = data; shared.at = Date.now(); for (const fn of shared.listeners) fn(data); return data; })
      .finally(() => { shared.pending = null; });
  }
  return shared.pending;
}
function useMission(id) {
  const [state, setState] = useState(() => ({ data: shared.data, error: "" }));
  useEffect(() => {
    const listen = data => setState({ data, error: "" });
    shared.listeners.add(listen);
    readMissions().catch(error => setState(current => ({ ...current, error: error?.message || "Missions could not be read." })));
    return () => { shared.listeners.delete(listen); };
  }, [id]);
  const mission = (state.data?.missions || []).find(row => row.id === id) || null;
  const running = mission?.tasks?.some(task => task.status === "running") || mission?.status === "running";
  useEffect(() => {
    if (!mission) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void readMissions().catch(() => {}); }, running ? 4000 : 15000);
    return () => clearInterval(timer);
  }, [Boolean(mission), running]); // eslint-disable-line react-hooks/exhaustive-deps
  return { mission, startOnly: Boolean(state.data?.startOnly), loaded: Boolean(state.data), error: state.error, refresh: () => readMissions(true) };
}

// Each harness's models, read once per page from the provider options the composer uses.
const options = new Map();
function useModels(apps) {
  const [, setTick] = useState(0);
  const key = apps.join(",");
  useEffect(() => {
    for (const app of apps) {
      if (options.has(app)) continue;
      options.set(app, callNx("connected_provider_options_command", { app }).then(value => { options.set(app, value); setTick(tick => tick + 1); return value; })
        .catch(() => { options.set(app, { models: [] }); setTick(tick => tick + 1); }));
    }
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return app => (options.get(app) instanceof Promise ? null : options.get(app)?.models || []);
}

const label = model => (model?.label && model.label !== model.id ? model.label : prettyModel(model?.id || model || ""));
/** The current model first, then the default and the next few: chips, not a menu. */
function modelChoices(models, current) {
  const list = [...models.filter(model => model.id === current), ...models.filter(model => model.default && model.id !== current), ...models.filter(model => !model.default && model.id !== current)];
  const shown = list.slice(0, 4).map(model => ({ value: model.id, label: label(model) }));
  if (current && !shown.some(option => option.value === current)) shown.unshift({ value: current, label: prettyModel(current) });
  return shown;
}

const PROPOSED = task => task.status === "waiting" && !task.runId && !task.armed;

/** Choices start as the agent proposed them; Paul's taps are kept per mission until it starts. */
function useChoices(mission) {
  const key = `orchestrate.choices.${mission?.id}`;
  const [choices, setChoices] = useState(() => local.get(key, null));
  const base = useMemo(() => Object.fromEntries((mission?.tasks || []).map(task => [task.id, { on: true, model: task.model || "", effort: task.effort || "" }])), [mission]);
  const merged = useMemo(() => Object.fromEntries(Object.entries(base).map(([id, value]) => [id, { ...value, ...(choices?.[id] || {}) }])), [base, choices]);
  const update = useCallback((ids, patch) => setChoices(current => {
    const next = { ...(current || {}) };
    for (const id of ids) next[id] = { ...(next[id] || {}), ...patch };
    local.set(key, next);
    return next;
  }), [key]);
  const reset = useCallback(() => { setChoices(null); local.set(key, null); }, [key]);
  return [merged, update, reset];
}

function TaskLine({ task, index, choice, chosen, models, onToggle, onChange, needsText, lockedSteps }) {
  const [open, setOpen] = useState(false);
  const pick = models.find(model => model.id === choice.model);
  const efforts = (pick?.efforts?.length ? pick.efforts : EFFORTS).filter(effort => ["low", "medium", "high", "xhigh", "max"].includes(effort));
  return (
    <li className={`nx-oc-task${chosen ? "" : " is-off"}${open ? " is-open" : ""}`}>
      <div className="nx-oc-task-row">
        <button type="button" className={`nx-oc-step${chosen ? " is-on" : ""}`} aria-pressed={chosen} disabled={lockedSteps}
          title={lockedSteps ? "Choosing steps needs the next Neyvia update" : chosen ? "Skip this step" : "Include this step"} onClick={onToggle}>
          <span className="nx-oc-step-n">{index + 1}</span>
        </button>
        <button type="button" className="nx-oc-task-main" aria-expanded={open} onClick={() => setOpen(!open)} title="Change this step's model or effort">
          <ProviderMark id={MARK[task.harness] || "neyvia"} size={14} />
          <span className="nx-oc-task-title">{task.title || task.id.split(":").pop()}</span>
          <span className="nx-oc-task-route">{label(pick || choice.model)}{choice.effort ? ` · ${choice.effort}` : ""}</span>
          <DisclosureIcon open={open} />
        </button>
      </div>
      {needsText ? <p className="nx-oc-needs">After {needsText}</p> : null}
      {open ? (
        <div className="nx-oc-tune">
          {models.length ? <GenChips label="Model" options={modelChoices(models, choice.model)} value={choice.model} onChange={model => onChange({ model })} /> : <span className="nx-oc-muted"><Spinner size={10} /> Reading models…</span>}
          <GenChips label="Effort" options={efforts} value={choice.effort} onChange={effort => onChange({ effort })} />
          <details className="nx-oc-prompt"><DisclosureSummary>Its instructions</DisclosureSummary><p>{task.prompt}</p></details>
        </div>
      ) : null}
    </li>
  );
}

function Proposal({ mission, startOnly, refresh }) {
  const tasks = mission.tasks || [];
  const [choices, update, reset] = useChoices(mission);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const apps = [...new Set(tasks.map(task => task.harness).filter(Boolean))];
  const modelsFor = useModels(apps);
  const byId = Object.fromEntries(tasks.map(task => [task.id, task]));
  const chosen = tasks.filter(task => choices[task.id]?.on !== false);
  // Choosing a step chooses what it needs; skipping one skips what needs it.
  const toggle = task => {
    if (choices[task.id]?.on !== false) {
      const off = new Set([task.id]);
      for (let grew = true; grew;) { grew = false; for (const other of tasks) if (!off.has(other.id) && other.needs?.some(need => off.has(need))) { off.add(other.id); grew = true; } }
      update([...off], { on: false });
    } else {
      const on = new Set([task.id]);
      for (let grew = true; grew;) { grew = false; for (const id of [...on]) for (const need of byId[id]?.needs || []) if (!on.has(need) && byId[need]) { on.add(need); grew = true; } }
      update([...on], { on: true });
    }
  };
  const start = async () => {
    setBusy("start"); setError("");
    try {
      for (const task of chosen) {
        const choice = choices[task.id];
        const patch = { ...(choice.model && choice.model !== task.model ? { model: choice.model } : {}), ...(choice.effort && choice.effort !== task.effort ? { effort: choice.effort } : {}) };
        if (Object.keys(patch).length) await missionRequest("control", { id: mission.id, action: "redirect", taskId: task.id, ...patch });
      }
      const body = { id: mission.id, action: "start", ...(chosen.length < tasks.length ? { only: chosen.map(task => task.id) } : {}) };
      const control = async () => { try { return await missionRequest("control", body); } catch (failure) { if (failure?.data?.status === "approval_required") return failure.data; throw failure; } };
      let result = await control();
      // The tap on Start, with the whole plan in view, is the owner's approval of exactly this plan.
      if (result?.status === "approval_required" && result.approvalId) { await approveUiRequest(result.approvalId); result = await control(); }
      if (result?.status === "denied") throw new Error("This exact plan was declined earlier. Change a choice to ask again.");
      if (result?.status === "approval_required") throw new Error("Neyvia still asks for approval. Open Settings › Approvals.");
      reset();
      await refresh();
    } catch (failure) { setError(failure?.message || "It didn't start. Nothing ran."); }
    finally { setBusy(""); }
  };
  const groups = apps.map(app => {
    const ids = chosen.filter(task => task.harness === app).map(task => task.id);
    const models = modelsFor(app) || [];
    const values = new Set(ids.map(id => choices[id].model));
    const efforts = new Set(ids.map(id => choices[id].effort));
    return { app, ids, models, model: values.size === 1 ? [...values][0] : "", effort: efforts.size === 1 ? [...efforts][0] : "" };
  }).filter(group => group.ids.length);
  return (
    <>
      <div className="nx-oc-choices">
        {groups.map(group => (
          <div key={group.app} className="nx-oc-group">
            <span className="nx-oc-group-name"><ProviderMark id={MARK[group.app] || "neyvia"} size={13} />{HARNESS[group.app] || group.app} · {group.ids.length} {group.ids.length === 1 ? "step" : "steps"}</span>
            {group.models.length ? <GenChips label="Model" options={modelChoices(group.models, group.model)} value={group.model} onChange={model => update(group.ids, { model })} /> : null}
            <GenChips label="Effort" options={EFFORTS} value={group.effort} onChange={effort => update(group.ids, { effort })} />
          </div>
        ))}
      </div>
      <ol className="nx-oc-tasks" aria-label="Steps">
        {tasks.map((task, index) => (
          <TaskLine key={task.id} task={task} index={index} choice={choices[task.id]} chosen={choices[task.id]?.on !== false} models={modelsFor(task.harness) || []}
            lockedSteps={!startOnly || tasks.length < 2} onToggle={() => toggle(task)} onChange={patch => update([task.id], patch)}
            needsText={(task.needs || []).map(need => tasks.findIndex(other => other.id === need) + 1).filter(Boolean).map(n => `step ${n}`).join(" and ")} />
        ))}
      </ol>
      {error ? <p className="nx-notice is-error" role="alert"><Icon as={TriangleAlert} size={13} />{(<ErrorNotice error={error} />)}</p> : null}
      <div className="nx-oc-actions">
        <Button variant="primary" icon={Play} loading={busy === "start"} disabled={Boolean(busy) || !chosen.length} onClick={() => void start()}>
          {chosen.length === tasks.length ? "Start" : `Start ${chosen.length} of ${tasks.length} steps`}
        </Button>
        <span className="nx-oc-fine">
          {mission.budget?.maxTokens ? `Up to ${compactTokens(mission.budget.maxTokens)} tokens · ` : ""}
          {(mission.acceptanceChecks || []).length} {(mission.acceptanceChecks || []).length === 1 ? "check" : "checks"} to pass
          {!startOnly && tasks.length > 1 ? " · choosing steps needs the next update" : ""}
        </span>
      </div>
    </>
  );
}

function Live({ mission, sessionId, appName, ThreadItems, refresh }) {
  const chats = useRunChats(mission);
  const rows = (mission.tasks || []).map(task => taskRow(task, task.runId ? chats[task.runId] || null : null));
  const running = rows.some(row => row.status === "running");
  useTick(running, 1000);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const act = async action => {
    setBusy(action); setError("");
    try { await missionRequest("control", { id: mission.id, action }); await refresh(); }
    catch (failure) { setError(failure?.message || `It didn't ${action}.`); }
    finally { setBusy(""); }
  };
  const now = Date.now();
  const done = async task => {
    setBusy(task.id); setError("");
    try { await nightshift("accept", { id: task.id }); await refresh(); }
    catch (failure) { setError(failure?.message || "That didn't reach your PC. Try again."); }
    finally { setBusy(""); }
  };
  const toMark = (mission.tasks || []).filter(task => task.status === "needs_review" && canMarkDone(task));
  return (
    <>
      <div className="nx-oc-live">
        {rows.map(row => <SubAgentCard key={row.id} row={row} parentId={sessionId} lead={appName} now={now} ThreadItems={ThreadItems} appName={appName} />)}
      </div>
      {error ? <p className="nx-notice is-error" role="alert"><Icon as={TriangleAlert} size={13} />{(<ErrorNotice error={error} />)}</p> : null}
      {toMark.length ? <div className="nx-oc-actions" role="group" aria-label="Finished, waits for you">{toMark.map(task => <Button key={task.id} size="sm" variant="primary" icon={Check} loading={busy === task.id} disabled={Boolean(busy)} onClick={() => void done(task)}>{`Mark “${task.title || task.localId || task.id}” done`}</Button>)}</div> : null}
      {mission.status === "running" || mission.status === "paused" ? (
        <div className="nx-oc-actions">
          {mission.status === "running"
            ? <Button size="sm" variant="outline" icon={Pause} loading={busy === "pause"} disabled={Boolean(busy)} onClick={() => void act("pause")}>Pause</Button>
            : <Button size="sm" variant="outline" icon={Play} loading={busy === "start"} disabled={Boolean(busy)} onClick={() => void act("start")}>Resume</Button>}
          <Button size="sm" variant="ghost" icon={Square} loading={busy === "stop"} disabled={Boolean(busy)} onClick={() => void act("stop")}>Stop</Button>
        </div>
      ) : null}
    </>
  );
}

const MISSION_STATE = {
  draft: ["idle", "Proposed"], running: ["live", "Running"], paused: ["gold", "Paused"], stopped: ["muted", "Stopped"],
};

/** The confirm card for one proposal, then its live view. */
export function NxOrchestraConfirm({ item, sessionId, appName, ThreadItems }) {
  if (item?.data?.workId) return <NxOrchestraPlan id={item.data.workId} initial={item.data.workSnapshot} sessionId={sessionId} ThreadItems={ThreadItems} />;
  const requestId = workPlanRequest(item);
  if (requestId) return <NxOrchestraPlanFor requestId={requestId} sessionId={sessionId} running={item.data?.status === "running"} ThreadItems={ThreadItems} />;
  return <MissionConfirm item={item} sessionId={sessionId} appName={appName} ThreadItems={ThreadItems} />;
}

function MissionConfirm({ item, sessionId, appName, ThreadItems }) {
  const id = useMemo(() => missionIdOf(item), [item]);
  const { mission, startOnly, loaded, error, refresh } = useMission(id);
  if (!id) return null;
  const tasks = mission?.tasks || [];
  const proposed = mission && mission.status === "draft" && tasks.every(PROPOSED);
  const done = tasks.filter(task => task.status === "done").length;
  const finished = tasks.length > 0 && done === tasks.length;
  const [tone, word] = finished ? ["green", "Done"] : MISSION_STATE[mission?.status] || ["idle", mission?.status || "…"];
  return (
    <section className={`nx-oc${proposed ? " is-proposal" : " is-live"}`} data-nx-orchestration={id} aria-label="Orchestration">
      <header className="nx-oc-head">
        <span className="nx-oc-icon"><Icon as={Workflow} size={15} /></span>
        <span className="nx-oc-heading">
          <span className="nx-oc-eyebrow">{proposed ? `${appName} proposes ${tasks.length} ${tasks.length === 1 ? "agent" : "agents"}` : "Orchestration"}</span>
          <span className="nx-oc-goal">{mission?.goal || "Reading the plan…"}</span>
        </span>
        {mission ? (
          <span className={`nx-oc-state is-${tone}`}>
            {mission.status === "running" && !finished ? <Spinner size={10} /> : <StatusDot tone={tone} />}
            {word}{!proposed && tasks.length ? ` · ${done} of ${tasks.length}` : ""}
          </span>
        ) : null}
      </header>
      {mission?.folder ? <p className="nx-oc-folder"><Icon as={Folder} size={12} />{mission.folder}</p> : null}
      {!mission ? (
        loaded || error
          ? <p className="nx-notice">{(error ? (<ErrorNotice error={error} />) : "This plan isn't in Neyvia's mission store on this PC (it may have been replaced by a newer version).")}</p>
          : <p className="nx-oc-muted"><Spinner size={11} /> Reading the plan…</p>
      ) : proposed
        ? <Proposal mission={mission} startOnly={startOnly} refresh={refresh} />
        : <Live mission={mission} sessionId={sessionId} appName={appName} ThreadItems={ThreadItems} refresh={refresh} />}
    </section>
  );
}
