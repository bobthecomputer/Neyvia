import { useEffect, useMemo, useRef, useState } from "react";
import { CalendarClock, Download, ShieldCheck, SlidersHorizontal } from "lucide-react";

import { ErrorNotice } from "./NxErrorNotice.jsx";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { AfterChoice, afterOptions } from "./NxNightTask.jsx";
import { Menu } from "./NxPage.jsx";
import { AskBox, Choice, keepFolder, startFolder, workFolders } from "./NxWorkAsk.jsx";
import { MAY, STARTS } from "./nxAwayModel.js";
import { examplePath } from "./nxMachine.js";
import { prettyModel } from "./nxModelLabel.js";
import { nightshift } from "./nxNightShiftApi.js";
import { HARNESSES, MODEL_HINTS, OWNER_FOR, authoredCompletion } from "./nxNightShiftModel.js";
import { os } from "./nxOsStore.js";
import { gpuKept } from "./nxTogetherModel.js";
import { Button, Segmented, local } from "./nxPrimitives.jsx";
import { ownStorage } from "./nxWindowDrafts.js";

// Adding to the list for while you're away: one line and Enter with the choices already made, or a whole list at once.

const DEFAULTS = { harness: "neyvia", model: "", effort: "", permissionMode: "workspace-write", starts: "now" };
const BLANK = { title: "", id: "", needs: [], requiresGpu: false, tokens: "", minutes: "", path: "", contains: "" };
const isBlank = extra => JSON.stringify(extra) === JSON.stringify(BLANK);
const keptExtra = () => ({ ...BLANK, ...local.get("work.task.extra", {}) });
const ADDED = { night: "Added. It starts tonight from 23:00.", now: "Added. It starts as soon as there's room." };

// Tasks on their way to the PC, in the order they were written. The words leave the box as soon as Enter is pressed, so the
// next task can be written meanwhile. Kept outside the box: it may be left, or left and opened again, before the PC answers.
const sending = { jobs: [], box: null };
// The same words in this window's own storage: a page that is reloaded on the way finds what the PC never got.
const WAY = "nx.work.sending";
const noteWay = () => { try { if (sending.jobs.length) ownStorage().setItem(WAY, JSON.stringify(sending.jobs.map(job => job.words))); else ownStorage().removeItem(WAY); } catch { /* only a second copy */ } };
function lostOnTheWay(tasks) {
  if (sending.jobs.length) return [];
  let words = [];
  try { words = JSON.parse(ownStorage().getItem(WAY) || "[]"); } catch { /* nothing to find */ }
  noteWay();
  return words.filter(text => !tasks.some(task => task.prompt === text));
}
/** Words that were not added stand in front of what was written since. */
const giveBack = words => local.set("work.task", [...words, local.get("work.task", "")].filter(Boolean).join("\n"));

const said = failure => { const words = String(failure?.message || "").trim().replace(/[.!]$/, ""); return words && failure?.code !== "network" ? `Your PC said: ${words}.` : "Your PC didn't answer."; };

async function create({ words, extra, choice, folder }) {
  const yours = choice.harness === "owner";
  const limits = { ...(Number(extra.tokens) > 0 ? { maxTaskTokens: Math.round(Number(extra.tokens)) } : {}), ...(Number(extra.minutes) > 0 ? { maxTaskSeconds: Math.round(Number(extra.minutes) * 60) } : {}) };
  const task = await nightshift("create", {
    mode: choice.starts === "night" ? "night" : "autonomous", prompt: words,
    ...(extra.id.trim() ? { id: extra.id.trim() } : {}), ...(extra.title.trim() ? { title: extra.title.trim() } : {}),
    owner: yours ? "Owner" : OWNER_FOR[choice.harness],
    ...(yours ? {} : { harness: choice.harness, permissionMode: choice.permissionMode, ...(choice.model.trim() ? { model: choice.model.trim() } : {}), ...(choice.effort ? { effort: choice.effort } : {}) }),
    ...(folder?.path ? { folder: folder.path } : {}), needs: extra.needs, requiresGpu: extra.requiresGpu,
    ...(extra.path.trim() ? { completionEvidence: authoredCompletion("file", extra.path, extra.contains) } : {}), ...(Object.keys(limits).length ? { limits } : {}),
  });
  keepFolder(folder);
  return yours || choice.starts === "hold" ? "" : task?.id || "";
}

// The task is kept whatever happens here, so a start that failed can be asked for again.
async function begin(id, job) {
  const onAdded = () => sending.box?.added();
  try {
    await nightshift("start", { ids: [id] });
    os.notify({ level: "success", message: job.gpu ? `Added. It waits while ${gpuKept(job.gpu)}.` : ADDED[job.choice.starts] || ADDED.now, action: { label: "Undo", run: () => void nightshift("stop", { id }).then(onAdded, onAdded) } });
  } catch (failure) {
    if (!sending.box) { os.notify({ level: "warning", message: "Your task is on the list, but it did not start. Open the list and press Start." }); return; }
    sending.box.fault({ title: "It is on your list, but it did not start", error: said(failure), kind: "crash", actionLabel: "Start again",
      onRetry: async () => { sending.box?.fault(""); await begin(id, job); onAdded(); } });
  }
}

/** One after the other. A task that could not be added, and those behind it, come back in front of what was written since. */
async function sendAll() {
  while (sending.jobs.length) {
    try {
      const id = await create(sending.jobs[0]);
      if (id) await begin(id, sending.jobs[0]);
      sending.jobs.shift(); noteWay();
      sending.box?.added();
    } catch (failure) {
      const back = sending.jobs.splice(0);
      const since = local.get("work.task", "");
      giveBack(back.map(job => job.words)); noteWay();
      if (isBlank(keptExtra())) local.set("work.task.extra", isBlank(back[0].extra) ? null : back[0].extra);
      if (sending.box) sending.box.back({ message: `${said(failure)} Its words are back in the box.`, detail: failure?.message }, since ? null : back[0].choice);
      else os.notify({ level: "warning", message: "Your task was not added. Its words are back in the box above the list." });
    }
  }
  sending.box?.idle();
}

export function AddTask({ board, folders, policy = null, ready = false, onAdded, onLimits }) {
  const rows = useMemo(() => workFolders(folders), [folders]);
  const [text, setText] = useState(() => local.get("work.task", ""));
  const [folder, setFolder] = useState(() => startFolder(rows));
  const [choice, setChoice] = useState(() => ({ ...DEFAULTS, ...local.get("work.task.choice", {}) }));
  const [extra, setExtra] = useState(keptExtra);
  const [more, setMore] = useState(() => !isBlank(keptExtra())); // a choice kept from before is never out of sight
  const [working, setWorking] = useState(() => sending.jobs.length > 0);
  const [error, setError] = useState("");
  useEffect(() => { if (!folder && rows[0]) setFolder(startFolder(rows)); }, [rows, folder]);
  const write = value => { setText(value); local.set("work.task", value || null); };
  // Full access is a choice for one task, never the one the next task starts with.
  const choose = patch => setChoice(current => {
    const next = { ...current, ...patch };
    local.set("work.task.choice", { ...next, permissionMode: next.permissionMode === "full-access" ? "workspace-write" : next.permissionMode });
    return next;
  });
  const put = patch => setExtra(current => { const next = { ...current, ...patch }; local.set("work.task.extra", isBlank(next) ? null : next); return next; });
  const yours = choice.harness === "owner";
  const path = useRef(null), contains = useRef(null);
  const box = useRef(null);
  box.current = {
    added: onAdded, fault: setError, idle: () => setWorking(false),
    back: (message, before) => { setText(local.get("work.task", "")); setExtra(keptExtra()); if (before) setChoice(before); setError({ title: "Your task was not added", error: message, kind: "crash" }); },
  };
  useEffect(() => {
    const here = { added: () => box.current.added(), fault: value => box.current.fault(value), idle: () => box.current.idle(), back: (...said) => box.current.back(...said) };
    sending.box = here;
    return () => { if (sending.box === here) sending.box = null; };
  }, []);
  useEffect(() => {
    const lost = ready ? lostOnTheWay(board.tasks) : [];
    if (lost.length) { giveBack(lost); setText(local.get("work.task", "")); }
  }, [ready]); // eslint-disable-line react-hooks/exhaustive-deps
  const add = () => {
    if (Boolean(extra.path.trim()) !== Boolean(extra.contains.trim())) {
      const missing = extra.path.trim() ? contains : path;
      setError({ title: "Done when needs two things", error: { message: "Name both the file and the words it should contain." }, kind: "invalid", actionLabel: "Fill it in", onAction: () => { setMore(true); setTimeout(() => missing.current?.focus()); } });
      return;
    }
    setError("");
    sending.jobs.push({ words: text.trim(), extra, choice, folder, gpu: extra.requiresGpu ? policy?.gpuReservedFor || "" : "" }); noteWay();
    write(""); setExtra(BLANK); local.set("work.task.extra", null);
    if (choice.permissionMode === "full-access") setChoice(current => ({ ...current, permissionMode: "workspace-write" }));
    if (sending.jobs.length === 1) { setWorking(true); void sendAll(); }
  };
  const start = STARTS.find(item => item.value === choice.starts) || STARTS[0];
  const may = MAY.find(item => item.value === choice.permissionMode) || MAY[1];
  const others = afterOptions(board.tasks, extra.needs);
  const pick = (key, label, options) => <select className="nx-input" aria-label={label} value={choice[key]} onChange={event => choose({ [key]: event.target.value, ...(key === "harness" ? { model: "" } : {}) })}>{options}</select>;
  return (
    <AskBox label="What should be done next" placeholder="What should be done next?" value={text} onChange={write} onSubmit={add} working={working} action="Add it" error={error}
      foot={<>
        <NxFolderPicker compact title="Choose a folder" value={folder?.path ? folder : null} recent={rows} onChange={setFolder} />
        {yours ? null : <Menu text={may.label} icon={ShieldCheck} label="What it may do" placement="bottom-start" items={MAY.map(item => ({ id: item.value, label: item.label, checked: item.value === choice.permissionMode, onSelect: () => choose({ permissionMode: item.value }) }))} />}
        {yours ? null : <Menu text={start.label} icon={CalendarClock} label="When it starts" placement="bottom-start" items={STARTS.map(item => ({ id: item.value, label: item.label, checked: item.value === choice.starts, onSelect: () => choose({ starts: item.value }) }))} />}
        <Button icon={SlidersHorizontal} aria-label={more ? "Fewer choices" : "More choices"} aria-expanded={more} onClick={() => setMore(!more)}>{more ? "Fewer" : "More"}</Button>
      </>}
      more={more ? <>
        <Choice label="Who does it">
          {pick("harness", "Who does it", [...HARNESSES.map(item => <option key={item.id} value={item.id}>{item.label}</option>), <option key="owner" value="owner">Me</option>])}
          {yours ? null : pick("model", "Model", [<option key="" value="">Its usual model</option>, ...[...new Set([...MODEL_HINTS, choice.model].filter(Boolean))].map(model => <option key={model} value={model}>{prettyModel(model)}</option>)])}
          {yours ? null : pick("effort", "Effort", [<option key="" value="">Usual effort</option>, ...["low", "medium", "high"].map(effort => <option key={effort} value={effort}>{effort[0].toUpperCase() + effort.slice(1)} effort</option>)])}
        </Choice>
        <Choice label="Name"><input className="nx-input" value={extra.title} aria-label="Name" onChange={event => put({ title: event.target.value })} placeholder="The first words of the task" /><input className="nx-input is-short" value={extra.id} aria-label="Short id, optional" onChange={event => put({ id: event.target.value })} placeholder="Short id" /></Choice>
        <Choice label="Done when" hint="Your PC checks this"><input ref={path} className="nx-input" value={extra.path} aria-label="The file to check" onChange={event => put({ path: event.target.value })} placeholder="notes/summary.md" /><span className="nx-wk-quiet">contains</span><input ref={contains} className="nx-input" value={extra.contains} aria-label="The words it should contain" onChange={event => put({ contains: event.target.value })} placeholder="these words" /></Choice>
        {others.length ? <Choice label="Starts after"><AfterChoice tasks={others} value={extra.needs} onChange={needs => put({ needs })} /></Choice> : null}
        {yours ? null : (
          <Choice label="Stop after">
            <label className="nx-wk-unit"><input className="nx-input" inputMode="numeric" value={extra.minutes} aria-label="Stop after, in minutes" placeholder="any" onChange={event => put({ minutes: event.target.value })} />minutes</label>
            <label className="nx-wk-unit"><input className="nx-input is-wide" inputMode="numeric" value={extra.tokens} aria-label="Stop after, in tokens" placeholder="any" onChange={event => put({ tokens: event.target.value })} />tokens</label>
            <label className="nx-wk-unit"><input type="checkbox" checked={extra.requiresGpu} onChange={event => put({ requiresGpu: event.target.checked })} />Needs the GPU</label>
            {extra.requiresGpu && policy?.gpuReservedFor ? <span className="nx-wk-quiet">It waits while {gpuKept(policy.gpuReservedFor)}. <Button size="sm" variant="outline" onClick={onLimits}>Change that</Button></span> : null}
          </Choice>
        )}
      </> : null} />
  );
}

/** A whole list at once, from a TASKS.md or pasted. Everything comes in waiting for Start. */
export function ImportTasks({ folders, onDone }) {
  const [source, setSource] = useState("path");
  const [form, setForm] = useState({ path: "", text: "", folder: folders[0]?.path || "", model: "", permissionMode: "read-only" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);
  const put = patch => setForm(current => ({ ...current, ...patch }));
  const ready = source === "path" ? form.path.trim() : form.text.trim();
  const submit = async () => {
    setBusy(true); setError(""); setResult(null);
    try {
      const answer = await nightshift("import", { ...(source === "path" ? { path: form.path.trim() } : { text: form.text }), ...(form.folder.trim() ? { folder: form.folder.trim() } : {}), defaults: { permissionMode: form.permissionMode, ...(form.model.trim() ? { model: form.model.trim() } : {}) } });
      setResult(answer); onDone();
    } catch (failure) { setError(failure?.message || "That couldn't be read."); }
    finally { setBusy(false); }
  };
  return (
    <form className="nx-wk-form" aria-label="Bring in a list" onSubmit={event => { event.preventDefault(); if (ready) void submit(); }}>
      <p>One task on each line, like <code>- [ ] B1 · Codex · needs: A1 · Write the parser</code>. Nothing starts until you press Start.</p>
      <Segmented label="Where the list is" value={source} onChange={setSource} options={[{ value: "path", label: "A file on this PC" }, { value: "text", label: "Paste it" }]} />
      {source === "path" ? <label><span>The file</span><input className="nx-input" value={form.path} onChange={event => put({ path: event.target.value })} placeholder={examplePath("Projects/plans/TASKS.md")} /></label>
        : <label><span>The list</span><textarea className="nx-input" rows={7} value={form.text} onChange={event => put({ text: event.target.value })} placeholder={"- [ ] A1 · Codex · needs: none · Write the parser\n- [ ] B1 · Codex · needs: A1 · Test the parser"} /></label>}
      <label><span>Folder, for lines that don't name one</span><input className="nx-input" list="nx-wk-folders" value={form.folder} onChange={event => put({ folder: event.target.value })} placeholder="A private folder for each task" /><datalist id="nx-wk-folders">{folders.map(item => <option key={item.path} value={item.path}>{item.name}</option>)}</datalist></label>
      <label><span>Model for every line</span><input className="nx-input" list="nx-wk-models" value={form.model} onChange={event => put({ model: event.target.value })} placeholder="Its usual" /><datalist id="nx-wk-models">{MODEL_HINTS.map(item => <option key={item} value={item} />)}</datalist></label>
      <label><span>What they may do</span><select className="nx-input" value={form.permissionMode} onChange={event => put({ permissionMode: event.target.value })}>{MAY.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
      {result ? <p role="status">{result.imported?.length ? `Added ${result.imported.join(", ")}.` : "Nothing new."}{result.existing?.length ? ` Already on your list: ${result.existing.join(", ")}.` : ""}</p> : null}
      {error ? <ErrorNotice error={error} /> : null}
      <footer><Button variant="primary" type="submit" icon={Download} loading={busy} disabled={!ready}>Bring it in</Button></footer>
    </form>
  );
}
