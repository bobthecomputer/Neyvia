import { useState } from "react";

import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Choice } from "./NxWorkAsk.jsx";
import { harnessLabel } from "./nxMissionsModel.js";
import { prettyModel } from "./nxModelLabel.js";
import { saveRoute } from "./nxTogetherApi.js";

// Who plans, who builds and who checks a goal several agents work on. Kept on this PC for the next goal as soon as a
// choice is complete; a team keeps the choice it was planned with.

const PARTS = [["planner", "Plans it", "Never changes files"], ["executor", "Builds it", ""], ["verifier", "Checks it", "Looks for mistakes"]];
const MODE = { "read-only": "Only reads", plan: "Only reads", ask: "Asks first", manual: "Asks first", workspace: "Changes files", auto: "Changes files", acceptEdits: "Changes files", "full-access": "Full access", full: "Full access", bypassPermissions: "Full access" };

function Part({ name, label, hint, route, runtimes }) {
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState("");
  const now = draft || route || {};
  const runtime = runtimes.find(row => row.id === now.app);
  const models = runtime?.options?.models || [];
  const modes = runtime?.options?.permissionModes || [];
  const efforts = models.find(row => row.id === now.model)?.efforts || [];
  const change = async patch => {
    const { saved: _saved, ...next } = { ...now, ...patch };
    if (patch.app) {
      const fresh = runtimes.find(row => row.id === patch.app)?.options || {};
      next.model = (fresh.models?.find(row => row.default) || fresh.models?.[0])?.id || "";
      next.effort = "";
      const wanted = name === "executor" ? ["workspace", "auto", "acceptEdits"] : ["read-only", "plan", "ask"];
      next.permissionMode = (fresh.permissionModes || []).map(mode => mode.id).find(id => wanted.includes(id)) || fresh.permissionModes?.[0]?.id || "";
    }
    if (patch.model) next.effort = "";
    setDraft(next); setError("");
    try { await saveRoute(name, Object.fromEntries(Object.entries(next).filter(([, value]) => value))); setDraft(null); }
    catch (failure) { setError(failure?.message || "That choice wasn't kept."); }
  };
  const pick = (key, aria, options) => <select className="nx-input" aria-label={`${label}: ${aria}`} value={now[key] || ""} onChange={event => void change({ [key]: event.target.value })}>{options}</select>;
  return (
    <Choice label={label} hint={hint}>
      {pick("app", "app", runtimes.length ? runtimes.map(row => <option key={row.id} value={row.id}>{harnessLabel(row.id)}</option>) : <option value={now.app || ""}>{harnessLabel(now.app)}</option>)}
      {pick("model", "model", [...(models.some(row => row.id === now.model) ? [] : [<option key="now" value={now.model || ""}>{prettyModel(now.model) || "Its usual"}</option>]), ...models.map(row => <option key={row.id} value={row.id}>{row.label && row.label !== row.id ? row.label : prettyModel(row.id)}</option>)])}
      {efforts.length ? pick("effort", "effort", [<option key="" value="">Usual effort</option>, ...efforts.map(effort => <option key={effort} value={effort}>{effort[0].toUpperCase() + effort.slice(1)} effort</option>)]) : null}
      {name === "executor" ? pick("permissionMode", "what it may do", modes.length ? modes.map(mode => <option key={mode.id} value={mode.id}>{MODE[mode.id] || mode.label}</option>) : <option value={now.permissionMode || ""}>{MODE[now.permissionMode] || "As set"}</option>) : null}
      {error ? <div className="nx-wk-fault"><ErrorNotice error={error} /></div> : null}
    </Choice>
  );
}

export function RouteChoice({ matrix, routes }) {
  if (!matrix) return <Choice label="Who does it"><span className="nx-wk-quiet">Asking your PC which agents it has</span></Choice>;
  if (!routes.planner) return <Choice label="Who does it"><span className="nx-wk-quiet">No agent on this PC is connected yet. Open Settings, Connections.</span></Choice>;
  return PARTS.map(([name, label, hint]) => <Part key={name} name={name} label={label} hint={hint} route={routes[name]} runtimes={routes.runtimes} />);
}
