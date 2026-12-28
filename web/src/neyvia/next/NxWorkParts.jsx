import { useEffect, useState } from "react";
import { Cpu } from "lucide-react";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Empty, Fold, Row, Section } from "./NxPage.jsx";
import { Button, StatusDot } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { examplePath } from "./nxMachine.js";
import { saveSettings, explainSettingsError } from "./nxSettingsApi.js";
import { etaReading, gpuWords, spanWords, waitWords } from "./nxWorkModel.js";

// What a chat's steps say about its work: when it will finish, what it waits for, the helpers it started; and the one
// GPU chats share.

const LIVE = new Set(["working", "waiting", "asking"]);
const sinceWords = (value, now) => { const at = typeof value === "number" ? value : Date.parse(value || ""); return Number.isFinite(at) && at ? spanWords((now - at) / 1000) : ""; };

/** What it waits for and when it expects to finish, each as one sentence. */
export function WorkLines({ row, now = Date.now() }) {
  if (!LIVE.has(row.state)) return null;
  const wait = row.needs ? null : waitWords(row), eta = etaReading(row.eta, now), held = sinceWords(row.gpu?.since, now);
  const waited = wait && sinceWords(wait.since, now);
  return <>
    {wait ? <p data-wait={wait.kind}>{wait.line.replace(/[.\s]+$/, "")}{waited ? `, for ${waited}` : ""}.</p> : null}
    {row.gpu?.holds ? <p data-gpu="holds">Using the GPU{held ? ` for ${held}` : ""}. The others wait for it.</p> : null}
    {eta ? <p className={eta.overdue ? "nx-act-stall" : ""} data-eta={Math.round(eta.remaining)} title={eta.title}>{eta.overdue ? `${eta.left}.` : `${eta.left}, ${eta.finish}.`}</p> : null}
  </>;
}

/** The helpers a chat started: the ones still going, then how many have finished. */
export function SubAgents({ helpers = [], now = Date.now() }) {
  const shown = helpers.filter(child => child.reported || LIVE.has(child.state)), rest = helpers.length - shown.length;
  if (!helpers.length) return null;
  return <Section title="Helpers" data-sub-agents={helpers.length}>
    {shown.map(child => {
      const wait = child.state === "working" ? waitWords(child) : null, eta = LIVE.has(child.state) ? etaReading(child.eta, now) : null;
      const word = child.state === "working" ? wait ? wait.word : "Working" : child.state === "done" ? "Done" : child.state === "failed" ? "Stopped with an error" : child.state === "stopped" ? "Stopped" : "Not known";
      return <Row key={child.id} data-sub-agent={child.title} title={child.title} line={wait ? wait.line : child.activity || ""} tone={child.state === "failed" ? "error" : child.state === "working" ? "running" : ""}
        meta={<span title={eta?.title}>{child.state === "working" || child.state === "failed" ? <StatusDot tone={child.state === "failed" ? "red" : wait ? "waiting" : "live"} /> : null}{[word, eta && !eta.overdue ? eta.left.toLowerCase() : ""].filter(Boolean).join(", ")}</span>} />;
    })}
    {rest ? <p className="nx-page-hint">{shown.length ? `${rest} more finished.` : `${rest} ${rest === 1 ? "helper" : "helpers"}, all finished.`}</p> : null}
  </Section>;
}

/** Two live chats on the same task in the same folder, usually a launch that was tried again after a restart. */
export function Duplicate({ entry, titles }) {
  return <p className="nx-act-double" data-duplicate={entry.ids.length} title={entry.ids.map(id => titles.get(id)?.label || id).join("\n")}>{entry.ids.length} chats are doing this same job in the same files. Keep one and stop the other.</p>;
}

/** Who has the GPU and for how long, then who waits, in turn. */
export function GpuQueue({ gpu, titles, now = Date.now() }) {
  const words = gpuWords(gpu, new Map([...titles].map(([id, value]) => [id, value.title])), now);
  if (!words) return null;
  if (words.problem) return <p role="alert" className="nx-page-hint"><ErrorNotice error={words.problem} /></p>;
  if (!words.holder && !words.waiters.length) return <Empty icon={Cpu} title="The GPU is free" line="A chat that needs it can start straight away." />;
  return <>
    <Section title="Using it now" data-gpu-holder={words.holder ? words.holder.name : "free"}>
      {words.holder ? <Row title={words.holder.name} line={words.holder.command !== words.holder.name ? words.holder.command : ""} tone="running" meta={<><StatusDot tone="live" />{words.held ? `for ${words.held}` : "now"}</>} /> : <p className="nx-page-hint">Nobody. The next in line can start.</p>}
    </Section>
    {words.waiters.length ? <Section title="Waiting, in turn" data-gpu-waiting={words.waiters.length}>
      {words.waiters.map(item => <Row key={item.pid} title={item.name} line={item.command !== item.name ? item.command : ""} meta={item.since ? `for ${sinceWords(item.since, now)}` : null} />)}
    </Section> : null}
  </>;
}

/** Where the lock that chats take turns through lives (Settings, gpuLock.folder); empty keeps no queue. */
export function GpuSetup({ onSaved }) {
  const [folder, setFolder] = useState(null), [busy, setBusy] = useState(false), [note, setNote] = useState("");
  useEffect(() => { let alive = true; callNx("settings_get_command", {}).then(data => { if (alive) setFolder(data?.settings?.gpuLock?.folder || ""); }, () => { if (alive) setFolder(""); }); return () => { alive = false; }; }, []);
  const save = async event => {
    event.preventDefault(); setBusy(true); setNote("");
    try { await saveSettings({ gpuLock: { folder: folder.trim() } }); setNote(folder.trim() ? "Saved." : "Saved. No queue is kept."); onSaved?.(); }
    catch (failure) { setNote(explainSettingsError(failure).message); }
    finally { setBusy(false); }
  };
  if (folder == null) return null;
  const form = <form className="nx-act-form" onSubmit={save}>
    <label htmlFor="nx-gpu-folder">Folder with gpulock.py</label>
    <div><input id="nx-gpu-folder" className="nx-input" value={folder} disabled={busy} placeholder={examplePath("gpu-lock")} onChange={event => setFolder(event.target.value)} /><Button type="submit" disabled={busy}>{busy ? "Saving" : "Save"}</Button></div>
    {note ? <p className="nx-page-hint" role="status">{note}</p> : null}
  </form>;
  return <Fold label="Where the queue is kept" open={!folder}>{form}</Fold>;
}
