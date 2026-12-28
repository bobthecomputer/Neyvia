import { DisclosureSummary } from "./NxDisclosure.jsx";
import { useCallback, useEffect, useState } from "react";
import { Button } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { SettingError, SettingMore } from "./NxSettingsKit.jsx";

const axes = ["folders", "commands", "network", "apps", "tools"];
const labels = { folders: "Folders", commands: "Commands, word for word", network: "Websites and addresses", apps: "Apps", tools: "Tools" };
const STATES = { proposed: "waiting for you", approved: "allowed", expired: "ended", revoked: "stopped" };
const active = row => row.state === "approved" && row.expires * 1000 > Date.now();
const invoke = payload => callNx("standing_permissions_command", payload);
const UNITS = { minutes: 1, hours: 60, days: 1440 };
const LONGEST = 365 * 1440;
/** Minutes as the person would say them: the largest unit that fits without a rest. */
const split = minutes => {
  const unit = minutes % 1440 === 0 ? "days" : minutes % 60 === 0 ? "hours" : "minutes";
  return { count: minutes / UNITS[unit], unit };
};
const lasting = minutes => {
  const { count, unit } = split(minutes);
  return `${count} ${count === 1 ? unit.slice(0, -1) : unit}`;
};

function Proposal({ row, busy, onChange }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({});
  const [editRevision, setEditRevision] = useState(null);
  const [time, setTime] = useState(() => split(row.scope.durationMinutes));
  const minutes = Number(time.count) * UNITS[time.unit];
  const timeOk = Number.isInteger(minutes) && minutes >= 1 && minutes <= LONGEST;
  const edit = () => {
    setDraft(Object.fromEntries(axes.map(key => [key, row.scope[key].join("\n")])));
    setEditing(true);
    setEditRevision(row.revision);
  };
  const send = (action, extra = {}) => onChange({ action, id: row.id, revision: row.revision, ...extra });
  const save = async event => {
    event.preventDefault();
    const scope = Object.fromEntries(axes.map(key => [key, draft[key].split("\n").map(s => s.trim()).filter(Boolean)]));
    if (await send("scope_edit", { revision: editRevision, scope: { ...scope, durationMinutes: row.scope.durationMinutes } })) setEditing(false);
  };
  const state = row.state === "approved" && !active(row) ? "expired" : row.state;
  const timed = row.id !== "scope-lost" && !editing && ["proposed", "approved", "expired"].includes(state);
  return <article className="nx-set-entry" data-permission-proposal={row.id}>
    <strong>{row.subject}: {STATES[state] || state}</strong>
    <p>{row.reason}</p><p className="nx-set-path">{row.project}</p>
    {editing ? <form onSubmitCapture={save}>
      <p>One per line. Empty means no access.</p>
      {axes.map(key => <label key={key} className="nx-set-field">{labels[key]}
        <textarea className="nx-input" aria-label={labels[key]} rows={2} value={draft[key]}
          onChange={event => setDraft(value => ({ ...value, [key]: event.target.value }))} />
      </label>)}
      <div className="nx-set-buttons"><Button type="submit" variant="outline" disabled={busy}>Save what it may reach</Button><Button type="button" disabled={busy} onClick={() => setEditing(false)}>Cancel</Button></div>
    </form> : <>
      <dl>{axes.map(key => <div key={key}><dt>{labels[key]}</dt><dd>{row.scope[key].join("\n") || "None"}</dd></div>)}</dl>
      <p>{lasting(row.scope.durationMinutes)}{active(row) ? `, until ${new Date(row.expires * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}` : state === "proposed" ? " once you allow it" : ""}</p>
    </>}
    {timed ? <div className="nx-set-field" role="group" aria-label="How long it lasts">{state === "proposed" ? "How long it lasts" : "New time, counted from now"}
      <span className="nx-set-buttons nx-grant-time">
        <input className="nx-input" aria-label="How many" type="number" min="1" step="1" max={LONGEST / UNITS[time.unit]} value={time.count}
          onChange={event => setTime(value => ({ ...value, count: event.target.value }))} />
        <select className="nx-input" aria-label="Minutes, hours or days" value={time.unit} onChange={event => setTime(value => ({ ...value, unit: event.target.value }))}>
          {Object.keys(UNITS).map(unit => <option key={unit} value={unit}>{unit}</option>)}
        </select>
        {state === "proposed" ? null : <Button disabled={busy || !timeOk} variant="outline" onClick={() => void send("scope_time", { durationMinutes: minutes })}>{state === "expired" ? "Allow again for this long" : "Set this time"}</Button>}
      </span>
    </div> : null}
    <div className="nx-set-buttons">
      {state === "proposed" && !editing ? <><Button disabled={busy || !timeOk} variant="primary" onClick={() => void send("scope_approve", { durationMinutes: minutes })}>Allow this</Button><Button disabled={busy} variant="outline" onClick={edit}>Change what it may reach</Button></> : null}
      {state === "proposed" || state === "approved" ? <Button disabled={busy} onClick={() => void send("scope_revoke")}>{state === "proposed" ? "Refuse" : "Stop allowing it"}</Button> : null}
    </div>
  </article>;
}

/** Access an agent asked for in advance, and what each agent's record of finished and failed work says. In Settings > Privacy. */
export function PermissionScopes() {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState({ subject: "", source: "", kind: "rollback", reason: "" });
  const read = useCallback(() => invoke({ action: "scope_list" }).then(value => { setData(value); setError(""); }).catch(failure => setError(failure.message)), []);
  useEffect(() => { void read(); const timer = setInterval(read, 5000); return () => clearInterval(timer); }, [read]);
  const change = async payload => {
    setBusy(true); setError("");
    try { await invoke(payload); await read(); return true; }
    catch (failure) { setError(failure.message || "Permissions could not be saved."); return false; }
    finally { setBusy(false); }
  };
  const proposals = data?.proposals || [];
  const waiting = proposals.filter(row => row.state === "proposed").length;
  const allowed = proposals.filter(active).length;
  return <>
    <SettingMore id="nx-permission-scopes" title="Access agents asked for" line="You read it before it counts, and it ends by itself." eager aria-busy={busy}
      value={waiting ? `${waiting} waiting for you` : allowed ? `${allowed} allowed now` : data ? "None" : ""} data-tone={waiting ? "needs" : undefined}>
      {!data && !error ? <p>Reading…</p> : null}
      {data && !proposals.length ? <p>Nothing asked for yet. Neyvia's own agent can ask before risky work; other agents keep the permissions you give their chat.</p> : null}
      {proposals.map(row => <Proposal key={row.id} row={row} busy={busy} onChange={change} />)}
      {proposals.length ? <p>Stopping it blocks the next action. A command already running is stopped in its chat.</p> : null}
      <SettingError error={error} />
    </SettingMore>
    <SettingMore id="nx-permission-record" title="How well each agent has done" line="Finished tasks add points, mistakes take them away. It only changes what is suggested to you.">
      <p>New, then practised at 5 points, reliable at 20, established at 50. A finished task adds 1. A refusal takes 2, a correction 5, a failure or undo 10, and drops a level.</p>
      {data?.maturity.agents.map(agent => <div key={agent.subject} className="nx-set-entry"><strong>{agent.subject}: {agent.label}, {agent.points} points</strong>
        <p>{Object.entries(agent.counts).map(([kind, count]) => `${kind} ${count}`).join(", ")}</p><p>{agent.reason}</p></div>)}
      {!data?.maturity.agents.length ? <p>No finished tasks counted yet.</p> : null}
      {data?.maturity.agents.length ? <details className="nx-page-fold"><DisclosureSummary>Report something it got wrong</DisclosureSummary>
        <form onSubmitCapture={async event => {
          event.preventDefault();
          if (await change({ action: "maturity_regression", ...report })) setReport(value => ({ ...value, source: "", reason: "" }));
        }}>
          <label className="nx-set-field">Which agent <select className="nx-input" required aria-label="Agent or model" value={report.subject} onChange={event => setReport(value => ({ ...value, subject: event.target.value }))}>
            <option value="">Choose…</option>{data.maturity.agents.map(agent => <option key={agent.subject} value={agent.subject}>{agent.subject}</option>)}
          </select></label>
          <label className="nx-set-field">What happened <select className="nx-input" aria-label="Outcome" value={report.kind} onChange={event => setReport(value => ({ ...value, kind: event.target.value }))}><option value="rollback">I undid its work</option><option value="correction">I corrected it</option></select></label>
          <label className="nx-set-field">Task number or undo number <input className="nx-input" required maxLength={500} aria-label="Task ID or undo receipt" value={report.source} onChange={event => setReport(value => ({ ...value, source: event.target.value }))} /></label>
          <label className="nx-set-field">Why <input className="nx-input" required maxLength={1000} aria-label="Outcome reason" value={report.reason} onChange={event => setReport(value => ({ ...value, reason: event.target.value }))} /></label>
          <div className="nx-set-buttons"><Button type="submit" variant="outline" disabled={busy}>Add to its record</Button></div>
        </form>
      </details> : null}
      {data?.history.length || data?.maturity.history.length ? <details className="nx-page-fold"><DisclosureSummary>History</DisclosureSummary>
        <ul>{data?.history.map((row, index) => <li key={`${row.at}-${index}`}>{new Date(row.at * 1000).toLocaleString("en-GB")}, {row.id}: {row.reason}</li>)}</ul>
        <ul>{data?.maturity.history.slice().reverse().map(row => <li key={`${row.subject}-${row.event}`}>{row.subject} went from level {row.previous} to {row.level}: {row.reason} ({row.event})</li>)}</ul>
      </details> : null}
    </SettingMore>
  </>;
}
