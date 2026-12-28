import { useEffect, useState, useSyncExternalStore } from "react";
import { Check } from "lucide-react";
import { backendBase, plainFailure } from "./nxApi.js";
import { Fold } from "./NxPage.jsx";
import { Button, Icon } from "./nxPrimitives.jsx";
import { noticeWords } from "./nxErrorModel.js";
import "./nxHarnessMods.css";

let reading = { status: "idle", rows: [], error: "" };
let pending = null;
const listeners = new Set();
const subscribe = callback => { listeners.add(callback); return () => listeners.delete(callback); };
const snapshot = () => reading;
const publish = value => { reading = value; listeners.forEach(callback => callback()); };

async function api(body) {
  const response = await fetch(`${backendBase() || ""}/api/ui/harness-mods`, {
    credentials: "include", ...(body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result.ok === false) throw new Error(result.error || plainFailure(response.status, "The Neyvia pack"));
  return result.data || result;
}

async function load() {
  if (pending) return pending;
  pending = api().then(result => publish({ status: "ready", rows: result.harnesses || [], error: "" }))
    .catch(error => publish({ ...reading, status: "error", error: error.message }))
    .finally(() => { pending = null; });
  return pending;
}

function usePacks() {
  const state = useSyncExternalStore(subscribe, snapshot);
  useEffect(() => { if (reading.status === "idle") void load(); }, []);
  return state;
}
const identityOf = identity => ({ neyvia: "neyvia-agent", kimi: "kimi-code", grok: "grok-build" }[identity] || identity);

/** Neyvia's own tools inside another agent: what it brings, and the button that adds or removes it. One per agent's row. */
export function NeyviaPackCard({ identity, project: suggestedProject = "", compact = false, missing = "" }) {
  const catalog = usePacks();
  const row = catalog.rows.find(item => item.id === identityOf(identity));
  const [project, setProject] = useState(suggestedProject);
  const [state, setState] = useState({ busy: "", error: "", receipt: null });
  useEffect(() => { setProject(suggestedProject); setState({ busy: "", error: "", receipt: null }); }, [identity, suggestedProject]);
  if (!row) return catalog.status === "error" && !compact ? <p className="nx-notice is-error" role="alert">{noticeWords(catalog.error)} <Button size="sm" onClick={() => void load()}>Try again</Button></p> : null;
  if (row.native) return null;
  const action = async (kind, location = project) => {
    setState(current => ({ ...current, busy: kind, error: "" }));
    try {
      const receipt = await api({ action: kind, harness: row.id, ...(location ? { project: location } : {}) });
      await load(); // first, so the words and the buttons change together
      setState({ busy: "", error: "", receipt });
    } catch (error) { setState(current => ({ ...current, busy: "", error: error.message })); }
  };
  const current = row.installs.find(item => !item.project || item.project === project);
  const files = state.receipt?.changedFiles || state.receipt?.files || current?.files || [];
  const elsewhere = row.installs.filter(item => item.project && item.project !== project);
  return <section className={`nx-pack${compact ? " is-compact" : ""}`} aria-label={`Neyvia inside ${row.label}`} data-neyvia-pack={row.id}>
    <div className="nx-pack-head">
      <span><strong>Neyvia inside {row.label}</strong><small>{row.installed ? <span className="nx-pack-installed"><Icon as={Check} size={14} />Added</span> : `Its memory, checks and tools, in ${row.label}'s own window too.`}</small></span>
      <Button variant="outline" loading={state.busy === "install"} disabled={Boolean(state.busy) || (row.projectRequired && !project.trim())} onClick={() => void action("install")}>{current ? "Update it" : "Add Neyvia"}</Button>
      {current ? <Button disabled={Boolean(state.busy)} onClick={() => void action("remove", current.project)}>Remove</Button> : null}
    </div>
    {row.projectRequired ? <label className="nx-set-field"><span>Project folder</span>
      <input className="nx-input" value={project} onChange={event => setProject(event.target.value)} placeholder="Full path to your project" spellCheck={false} />
    </label> : null}
    {elsewhere.map(item => <div key={item.project} className="nx-set-line"><span>Added in {item.project}</span><Button disabled={Boolean(state.busy)} onClick={() => void action("remove", item.project)}>Remove there</Button></div>)}
    {state.busy ? <p role="status">{state.busy === "remove" ? "Removing the files Neyvia added…" : "Adding Neyvia's tools and instructions…"}</p> : null}
    {row.updateError ? <p className="nx-notice is-error" role="alert">It could not update by itself: {row.updateError}</p> : null}
    {state.error ? <p className="nx-notice is-error" role="alert">{noticeWords(state.error)}</p> : null}
    {state.receipt ? <p className="nx-pack-success" role="status">{state.receipt.action === "removed" ? "Removed." : missing ? `Added. It will be there when you install ${missing}.` : `Added. It will be there the next time you open ${row.label}.`}</p> : null}
    {compact ? null : <Fold label={`What it does in ${row.label}`}>
      <p>{row.limits}</p>
      <p>{row.scopeLabel} It updates when Neyvia does.</p>
      {files.length ? <Fold label={`Files it added (${files.length})`}><ul className="nx-pack-files">{files.map(file => <li key={file}>{file}</li>)}</ul></Fold> : null}
    </Fold>}
  </section>;
}
