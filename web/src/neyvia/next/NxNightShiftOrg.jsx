import { ErrorNotice } from "./NxErrorNotice.jsx";
// Night Shift's scheduler readings, its own proposals, colleagues and recipes (ideas 17, 18, 19, 24).
// Every block says what it is in plain words; nothing here runs work without the owner's click.
import { useCallback, useEffect, useMemo, useState } from "react";
import { BookOpen, Check, Pencil, Play, RotateCcw, Trash2, UsersRound, X } from "lucide-react";

import "./nxNightShiftOrg.css";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { Empty, Menu, Row, Section } from "./NxPage.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { folderWords } from "./nxFolderWords.js";
import { prettyModel } from "./nxModelLabel.js";
import { Button } from "./nxPrimitives.jsx";
import { when } from "./nxWhen.js";
import { os } from "./nxOsStore.js";
import { nightshift } from "./nxNightShiftApi.js";
import { useNx } from "./nxStore.js";
import { recentFolders } from "./nxNewChatFolders.js";
import { PaneLoading } from "./NxPaneLoading.jsx";

function minutes(seconds) {
  if (seconds == null) return "";
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

function useRead(action, payload, deps = [], every = 0) {
  const [state, setState] = useState({ data: null, error: "" });
  const load = useCallback(async () => {
    try { setState({ data: await nightshift(action, payload, { force: true }), error: "" }); }
    catch (failure) { setState(current => ({ ...current, error: failure.message })); }
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    void load();
    if (!every) return undefined;
    const id = setInterval(() => { if (!document.hidden) void load(); }, every);
    return () => clearInterval(id);
  }, [load, every]);
  return [state, load];
}

function Unread({ onRetry }) {
  return <Empty icon={RotateCcw} title="This can't be read right now" line="It is kept on your PC, which didn't answer." action={<Button icon={RotateCcw} onClick={() => void onRetry()}>Try again</Button>} />;
}
const folderOf = path => folderWords(String(path || "").split(/[\\/]/).filter(Boolean).pop() || "", path);
const helpers = count => `${count} ${count === 1 ? "helper" : "helpers"}`;

// ---------------------------------------------------------------- what the scheduler weighs (17)

export function SchedulerCard({ revision }) {
  const [{ data, error }, load] = useRead("scheduler", {}, [], 30000);
  useEffect(() => { void load(); }, [revision, load]);
  if (!Array.isArray(data?.lines)) return error ? <p className="nx-ns-fine" role="status">This couldn't be read: {(<ErrorNotice error={error} />)}</p> : null;
  return (
    <section className="nx-nso-card" aria-label="Why something waits">
      {data.waiting?.length ? <Section title="Waiting now">{data.waiting.map(row => <Row key={row.id} className="nx-wk-row" title={row.title || row.id} line={row.reason} meta={row.seconds != null ? <span>{minutes(row.seconds)}</span> : null} />)}</Section>
        : <p className="nx-page-hint">Nothing is waiting.</p>}
      <Section title="What it looks at before a task starts" hint={`Read ${when(data.at)}`}>
        <ul className="nx-nso-lines">{data.lines.map(line => <li key={line} className={/unknown|not reported|out of date|fixture/i.test(line) ? "is-unsure" : ""}>{line}</li>)}</ul>
      </Section>
    </section>
  );
}

// ---------------------------------------------------------------- Background work noticed (24)

export function InitiativeCard({ revision, onChanged }) {
  const [{ data }, load] = useRead("initiative", { op: "list" }, [], 60000);
  const [busy, setBusy] = useState("");
  useEffect(() => { void load(); }, [revision, load]);
  if (!data) return null;
  const open = (data.proposals || []).filter(row => row.status === "open");
  const act = async (op, id) => {
    setBusy(id + op);
    try { await nightshift("initiative", { op, id }); os.notify({ level: "success", message: op === "approve" ? "Approved. It works on its own under the saved limits." : "Dismissed. It will not be proposed again this week." }); await load(); onChanged?.(); }
    catch (failure) { os.notify({ level: "warning", message: failure.message }); }
    finally { setBusy(""); }
  };
  const findings = data.measurement?.findings || [];
  if (!open.length && !data.outcomes?.length && !findings.length) return null;
  return (
    <Section title="Noticed on the list" aria-label="Noticed on the list" hint="Nothing runs until you approve it.">
      {open.length ? <ul className="nx-nso-proposals">{open.map(row => (
        <li key={row.id}>
          <div><strong>{row.title}</strong><span className="nx-ns-fine">{row.why}</span></div>
          <div className="nx-nso-actions">
            {row.action !== "look" ? <Button size="sm" variant="outline" icon={Check} disabled={Boolean(busy)} onClick={() => act("approve", row.id)}>{row.action === "policy" ? "Apply" : row.action === "stop-and-retry" ? "Stop and retry" : "Retry once"}</Button> : null}
            <Button size="sm" icon={X} disabled={Boolean(busy)} onClick={() => act("dismiss", row.id)}>{row.action === "look" ? "Got it" : "Dismiss"}</Button>
          </div>
        </li>))}</ul> : null}
      {data.outcomes?.length ? <p className="nx-ns-fine">Approved: {data.outcomes.map(row => `${row.title}, ${row.status || "not started"}`).join("; ")}</p> : null}
      {findings.length ? <p className="nx-ns-fine">Daily check {data.measurement?.day}: {findings.join(" ")}</p> : null}
    </Section>
  );
}

// ---------------------------------------------------------------- colleagues (18)

// The service's own line for each is written for the agent; this is the same, for a person.
const DOES = {
  Builder: "Builds what you ask, small and complete, the way this project does it",
  Reviewer: "Reads changes and plans, finds real mistakes and says what to fix. Changes nothing",
  Designer: "Works out layout, wording and how things fit together",
  Tester: "Runs the real thing and says what worked and what didn't",
};

function Colleague({ row, folder, onSaved }) {
  const [prefs, setPrefs] = useState(row.preferences);
  const picked = row.modelChoice === "picked";
  const [model, setModel] = useState(picked ? row.model || "" : "");
  const [picking, setPicking] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [ask, setAsk] = useState("");
  const [busy, setBusy] = useState("");
  useEffect(() => { setPrefs(row.preferences); setModel(picked ? row.model || "" : ""); setPicking(false); }, [row.preferences, row.model, picked]);
  const send = async (key, payload, message) => {
    setBusy(key);
    try { await nightshift("colleagues", { folder, name: row.name, ...payload }); if (message) os.notify({ level: "success", message }); await onSaved(); }
    catch (failure) { os.notify({ level: "warning", message: failure.message }); }
    finally { setBusy(""); }
  };
  const app = row.harness === "codex" ? "Codex" : "Claude Code";
  const modelDirty = (picked || picking) && model.trim() !== (picked ? row.model || "" : "") && Boolean(model.trim());
  const dirty = prefs !== row.preferences || modelDirty;
  return (
    <details className={`nx-nso-colleague${row.enabled ? "" : " is-off"}`} aria-label={row.name}>
      <DisclosureSummary><span><strong>{row.name}</strong><small>{DOES[row.name] || row.about}</small></span><em>{row.enabled ? (row.memory.length ? `Remembers ${row.memory.length === 1 ? "1 thing" : `${row.memory.length} things`}` : "") : "Off here"}</em></DisclosureSummary>
      <div className="nx-nso-body">
      {row.enabled ? <form className="nx-nso-ask" onSubmit={event => { event.preventDefault(); if (ask.trim()) void send("call", { op: "call", ask: ask.trim() }, `${row.name} has it, and works on its own within your limits.`).then(() => setAsk("")); }}>
        <input className="nx-input" value={ask} aria-label={`What ${row.name} should do`} placeholder={`What should ${row.name} do here?`} onChange={event => setAsk(event.target.value)} />
        <Button variant="outline" type="submit" disabled={!ask.trim() || Boolean(busy)}>Hand it over</Button>
      </form> : null}
      <label className="nx-wk-limit"><span>{row.name} works in this project</span><input type="checkbox" checked={row.enabled} disabled={Boolean(busy)}
        onChange={event => send("on", { op: "set", patch: { enabled: event.target.checked } }, event.target.checked ? `${row.name} is on in this project` : `${row.name} is off in this project`)} /></label>
      <div className="nx-ns-row">
        {picked || picking
          ? <label className="nx-ns-field"><span>The model you picked, in {app}</span><input className="nx-input" value={model} placeholder={row.routed?.model || "model name"} onChange={event => setModel(event.target.value)} /></label>
          : <p className="nx-ns-fine">Neyvia picks the model: {row.routed?.model ? prettyModel(row.routed.model) : "the app's own"} in {app} now.</p>}
        {picked
          ? <Button size="sm" disabled={Boolean(busy)} onClick={() => send("auto", { op: "set", patch: { modelChoice: "auto" } }, `Neyvia picks the model for ${row.name} again`)}>Let Neyvia pick</Button>
          : picking ? <Button size="sm" onClick={() => { setPicking(false); setModel(""); }}>Let Neyvia pick</Button>
            : <Button size="sm" disabled={Boolean(busy)} onClick={() => setPicking(true)}>Pick another</Button>}
      </div>
      <label className="nx-ns-field"><span>What {row.name} should always keep to</span>
        <textarea className="nx-input" rows={2} value={prefs} placeholder="For example: keep reviews short; never touch the database." onChange={event => setPrefs(event.target.value)} /></label>
      {dirty ? <Button size="sm" disabled={Boolean(busy)} onClick={() => send("save", { op: "set", patch: { preferences: prefs, ...(modelDirty ? { model: model.trim() } : {}) } }, `${row.name} saved`)}>Save</Button> : null}
      <p className="nx-nso-sub">What {row.name} remembers in this project</p>
      {row.memory.length ? <ul className="nx-nso-memory">{row.memory.map((item, index) => (
        <li key={item.at + index}><span>{item.text}</span><Button size="sm" disabled={Boolean(busy)} aria-label={`Forget “${item.text}”`} onClick={() => send("forget" + index, { op: "forget", index }, "Forgotten")}>Forget it</Button></li>
      ))}</ul> : <p className="nx-ns-fine">Nothing yet. When {row.name} decides something later tasks should keep, it is remembered here.</p>}
      {row.memory.length > 1 && !clearing ? <Button size="sm" className="nx-nso-clear" icon={Trash2} disabled={Boolean(busy)} onClick={() => setClearing(true)}>Forget all {row.memory.length}</Button> : null}
      {clearing ? <Confirm question={`Forget all ${row.memory.length} things ${row.name} remembers here?`} yes="Forget them" icon={Trash2} keep="Keep them" busy={Boolean(busy)}
        onYes={() => void send("reset", { op: "reset" }, `${row.name} remembers nothing about this project now`).then(() => setClearing(false))} onKeep={() => setClearing(false)}>They can't be brought back.</Confirm> : null}
      </div>
    </details>
  );
}

export function ColleaguesPanel({ onChanged }) {
  const sessions = useNx(state => state.sessions);
  const folders = useMemo(() => recentFolders(sessions || {}), [sessions]);
  const [folder, setFolder] = useState(() => folders[0]?.path || "");
  const [{ data, error }, load] = useRead("colleagues", { op: "list", folder }, [folder]);
  useEffect(() => { if (!folder && folders[0]) setFolder(folders[0].path); }, [folders, folder]);
  return (
    <section className="nx-nso-panel" aria-label="Colleagues">
      <p className="nx-page-hint">Four agents that know a project: what you always want, and what they decided before.</p>
      <label className="nx-ns-field"><span>Project</span>
        <select className="nx-input" value={folder} onChange={event => setFolder(event.target.value)}>
          {folders.map(row => <option key={row.path} value={row.path}>{row.name}</option>)}
        </select></label>
      {error && !data ? <Unread onRetry={load} /> : null}
      {!data && !error && folder ? <PaneLoading what="this project" shape="rows" compact onRetry={load} /> : null}
      {data?.enabled === false ? <p className="nx-page-hint" title="NEYVIA_COLLEAGUES=0 in this PC's settings">Colleagues are switched off on this PC.</p> : null}
      {data?.colleagues ? data.colleagues.map(row => <Colleague key={row.name} row={row} folder={folder} onSaved={async () => { await load(); onChanged?.(); }} />) : null}
    </section>
  );
}

// ---------------------------------------------------------------- recipes (19)

function RecipeEditor({ recipe, onSaved, onCancel }) {
  const [goal, setGoal] = useState(recipe.goal);
  const [tasks, setTasks] = useState(recipe.workers.map(worker => worker.task));
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await nightshift("recipes", { op: "edit", id: recipe.id, patch: { goal, workers: recipe.workers.map((worker, index) => ({ ...worker, task: tasks[index] })) } });
      os.notify({ level: "success", message: "Recipe saved" }); onSaved();
    } catch (failure) { os.notify({ level: "warning", message: failure.message }); }
    finally { setBusy(false); }
  };
  return (
    <div className="nx-nso-editor">
      <label className="nx-ns-field"><span>Goal</span><textarea className="nx-input" rows={2} value={goal} onChange={event => setGoal(event.target.value)} /></label>
      {recipe.workers.map((worker, index) => (
        <label key={index} className="nx-ns-field"><span>Helper {index + 1}, {worker.role}</span>
          <textarea className="nx-input nx-nso-mono" rows={4} value={tasks[index]} onChange={event => setTasks(current => current.map((task, at) => at === index ? event.target.value : task))} /></label>
      ))}
      <footer className="nx-ns-foot"><Button size="sm" onClick={onCancel}>Cancel</Button><Button size="sm" variant="primary" disabled={busy} onClick={save}>Save it</Button></footer>
    </div>
  );
}

export function RecipesPanel({ onOpenChat }) {
  const sessions = useNx(state => state.sessions);
  const chats = useMemo(() => Object.values(sessions || {}).filter(row => row?.cwd && !row.archived && row.origin !== "neyvia-harness")
    .sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || ""))).slice(0, 20), [sessions]);
  const [{ data, error }, load] = useRead("recipes", { op: "list" }, []);
  const [{ data: plans }, loadPlans] = useRead("recipes", { op: "candidates" }, []);
  const [open, setOpen] = useState("");
  const [asking, setAsking] = useState("");
  const [busy, setBusy] = useState("");
  const act = async (key, payload, message) => {
    setBusy(key);
    try { const result = await nightshift("recipes", payload); if (message) os.notify({ level: "success", message: message(result) }); await Promise.all([load(), loadPlans()]); return result; }
    catch (failure) { os.notify({ level: "warning", message: failure.message }); return null; }
    finally { setBusy(""); }
  };
  const rerun = async (recipe, chat) => {
    const result = await act("rerun" + recipe.id, { op: "rerun", id: recipe.id, mainChatId: chat },
      value => value.held ? `The new plan waits: ${value.held}` : "New helpers are starting in that project. Follow them in its chat.");
    if (result && onOpenChat) onOpenChat(chat);
  };
  if (error && !data) return <Unread onRetry={load} />;
  if (!data) return <PaneLoading what="your recipes" shape="rows" compact onRetry={load} />;
  const kept = data.recipes || [], could = (plans?.plans || []).filter(plan => !plan.saved);
  return (
    <section className="nx-nso-panel" aria-label="Recipes">
      {kept.length ? <div className="nx-page-rows">{kept.map(recipe => {
        const last = recipe.reruns?.at(-1), times = recipe.reruns?.length || 0;
        return (
          <Row key={recipe.id} className="nx-wk-row" mark={<BookOpen size={18} />} title={recipe.name} where={`${helpers(recipe.workers.length)}, from ${folderOf(recipe.fromProject)}`}
            line={last?.held ? `The last run waits: ${last.held}` : recipe.goal} meta={times ? <span title={`Last in ${folderOf(last.project)}`}>{times === 1 ? "Used once" : `Used ${times} times`}</span> : null}
            onOpen={() => setOpen(open === recipe.id ? "" : recipe.id)}
            actions={<>
              <Menu size="sm" text="Run it again" icon={Play} width={320} label={`Run ${recipe.name} in this chat's project`} disabled={Boolean(busy) || !chats.length}
                items={chats.map(chat => ({ id: chat.id, label: chat.title || "A chat without a name", note: chat.project || folderOf(chat.cwd), onSelect: () => void rerun(recipe, chat.id) }))} />
              <Menu size="sm" label={`More for ${recipe.name}`} items={[
                { id: "change", label: "Change it", icon: Pencil, onSelect: () => setOpen(recipe.id) },
                { id: "remove", label: "Remove it", icon: Trash2, danger: true, onSelect: () => setAsking(recipe.id) }]} />
            </>}>
            {asking === recipe.id ? <Confirm question={`Remove “${recipe.name}”?`} yes="Remove it" icon={Trash2} busy={Boolean(busy)}
              onYes={() => void act("rm" + recipe.id, { op: "remove", id: recipe.id }, () => "Recipe removed").then(() => setAsking(""))} onKeep={() => setAsking("")}>What its teams made stays where it is.</Confirm> : null}
            {open === recipe.id ? <RecipeEditor recipe={recipe} onCancel={() => setOpen("")} onSaved={() => { setOpen(""); void load(); }} /> : null}
          </Row>
        );
      })}</div> : null}
      {could.length ? <Section title={kept.length ? "Finished teams you could keep" : "Finished teams"} hint={kept.length ? "" : "Keep a plan that worked, and run it again on another project."}>{could.map(plan => (
        <Row key={plan.workId} className="nx-wk-row" mark={<UsersRound size={18} />} title={plan.goal} where={`${helpers(plan.workers)}, ${folderOf(plan.project)}`} line={plan.reasons.length ? `Can't be kept: ${plan.reasons.join("; ")}` : ""}
          actions={plan.reasons.length ? null : <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => act("save" + plan.workId, { op: "save", workId: plan.workId }, () => "Kept as a recipe")}>Keep it</Button>} />))}</Section> : null}
      {!kept.length && !could.length ? <Empty icon={BookOpen} title="No recipes yet" line="When several agents finish a goal, keep their plan here and run it again on another project." action={<Button icon={UsersRound} onClick={() => os.showPane("mission", "together")}>Start several agents on one goal</Button>} /> : null}
    </section>
  );
}
