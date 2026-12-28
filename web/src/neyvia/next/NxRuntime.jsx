import { Blocks } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useState, useSyncExternalStore } from "react";

import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Fold } from "./NxPage.jsx";
import { OpenRow, Pick, SettingError, SettingLink } from "./NxSettingsKit.jsx";
import { backendBase, callNx } from "./nxApi.js";
import { os } from "./nxOsStore.js";
import { CEILINGS, mergeRuntimes, runtimeSummary } from "./nxRuntimeModel.js";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";
import { NxConnections } from "./NxConnections.jsx";

// Settings > Connections (pane "runtime"): the list is NxConnections. This file adds what belongs to one agent inside its
// row: the models it may use and the most it may do here. Both save through POST /api/ui/runtime and apply to new turns.
// Neyvia's check of itself is here too; it shows in Settings > Updates and help.

// Hermes can run on a Claude subscription through its plugin: a Hermes option, so it lives in the Hermes row.
const ClaudeThroughHermes = lazy(() => import("../NeyviaClaudeSubscription.jsx").then(module => ({ default: module.NeyviaClaudeSubscription })));
const HermesSignin = lazy(() => import("../NeyviaProviderAuthQueue.jsx"));
const HERMES_SIGNIN = ["hermes-anthropic"];

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function runtimeApi(body) {
  const response = await fetch(`${base()}/api/ui/runtime`, body ? {
    method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : { credentials: "include" });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || `Runtime check failed (HTTP ${response.status})`);
  const data = result?.data ?? result;
  return { ...data, reading: data.reading || { readAt: new Date().toISOString(), sourceKind: "health", staleAfterSeconds: 60 } };
}

const MODEL_PREVIEW = 12;
const FRESH = 60000;

// One reading for every open row, and for the chat's Environment card: what runs (fast) and the programs' own versions and
// sign-in (about 20 s the first time). The last one shows at once; one older than a minute is read again.
let reading = null;
let data = { matrix: null, catalog: null, matrixError: "", at: 0 };
let asking = null;
const listeners = new Set();
const set = patch => {
  data = { ...data, ...patch };
  const rows = mergeRuntimes(data.catalog, data.matrix);
  if (data.catalog && data.matrix && rows.length) reading = { ...runtimeSummary(rows), reading: data.matrix.reading };
  listeners.forEach(listener => listener());
};
const subscribe = listener => { listeners.add(listener); return () => listeners.delete(listener); };
export function useRuntimeReading() { return useSyncExternalStore(subscribe, () => reading); }

function readRuntimes(force = false) {
  if (asking || (!force && data.matrix && Date.now() - data.at < FRESH)) return asking;
  data.at = Date.now();
  callNx("get_harness_catalog_command", {}).then(catalog => set({ catalog })).catch(() => {});
  asking = runtimeApi().then(matrix => set({ matrix, matrixError: "" })).catch(error => set({ matrixError: error.message })).finally(() => { asking = null; });
  return asking;
}

function useRuntimes() {
  const state = useSyncExternalStore(subscribe, () => data);
  useEffect(() => { void readRuntimes(); }, []);
  return state;
}

// The connection rows use the programs' ids, the runtime rows a shorter one.
const RUNTIME_ID = { "neyvia-agent": "neyvia", "kimi-code": "kimi", "grok-build": "grok" };
const CEILING_WORDS = { "read-only": "Only read", workspace: "Change files in its folder", "full-access": "Anything you allow in a chat" };

/** Inside an agent's row: the models it may use and the most it may do. */
function AgentLimits({ card }) {
  const state = useRuntimes();
  const id = RUNTIME_ID[card.id] || card.id;
  const row = mergeRuntimes(state.catalog, state.matrix).find(item => item.id === id || item.id === card.id);
  const [filter, setFilter] = useState("");
  const [all, setAll] = useState(false);
  const [allowed, setAllowed] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const store = async patch => {
    setBusy(true); setError("");
    try {
      const result = await runtimeApi({ action: "policy", app: row.policyId, permissionCeiling: row.ceiling || "full-access", allowedModels: row.allowedModels, ...patch });
      set({ matrix: { ...data.matrix, policies: result.policies || data.matrix.policies } });
      setAllowed(null);
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  };
  const hermes = card.id === "hermes" && card.installed ? (
    <Suspense fallback={<Spinner size={14} />}>
      <ClaudeThroughHermes callBackend={callNx} />
      <HermesSignin callBackend={callNx} only={HERMES_SIGNIN} title="Claude extra credits" intro="" />
    </Suspense>
  ) : null;
  if (!row) return <>{!state.matrix && !state.matrixError ? <Spinner size={14} /> : null}{hermes}</>;
  const chosen = allowed || row.allowedModels;
  const needle = filter.trim().toLowerCase();
  const matching = row.models.filter(model => !needle || `${model.id} ${model.label || ""}`.toLowerCase().includes(needle));
  // Allowed and default models first, so a long list still shows what matters.
  const ordered = [...matching].sort((a, b) => Number(row.allowedModels.includes(b.id)) - Number(row.allowedModels.includes(a.id)) || Number(Boolean(b.default)) - Number(Boolean(a.default)));
  const models = all || needle ? ordered : ordered.slice(0, MODEL_PREVIEW);
  const offers = row.capabilities.filter(item => item.available);
  return (
    <>
      {row.policyId ? (
        <div className="nx-rt-limits" aria-label={`Limits for ${card.label}`} role="group">
          <div className="nx-set-line"><span>The most it may do on this PC</span>
            <Pick label={`The most ${card.label} may do`} value={row.ceiling || "full-access"} disabled={busy} onChange={permissionCeiling => void store({ permissionCeiling })}
              options={CEILINGS.map(item => ({ value: item.value, label: CEILING_WORDS[item.value] || item.label }))} /></div>
          {row.models.length ? (
            <Fold label={`Models it may use: ${row.allowedModels.length ? `${row.allowedModels.length} of ${row.models.length}` : `all ${row.models.length}`}`}>
              {row.models.length > MODEL_PREVIEW ? <input className="nx-input" type="search" placeholder="Find a model" value={filter} aria-label={`Find a ${card.label} model`} onChange={event => setFilter(event.target.value)} /> : null}
              <ul className="nx-rt-models">
                {models.map(model => <li key={model.id}><label title={model.id}><input type="checkbox" checked={chosen.includes(model.id)} onChange={event => setAllowed(event.target.checked ? [...chosen, model.id] : chosen.filter(item => item !== model.id))} /><span>{model.label || model.id}</span></label></li>)}
              </ul>
              <div className="nx-set-buttons">
                <Button variant="outline" loading={busy} disabled={!allowed || busy} onClick={() => void store({ allowedModels: chosen })}>{chosen.length ? `Allow only ${chosen.length === 1 ? "this one" : `these ${chosen.length}`}` : "Allow every model"}</Button>
                {!needle && row.models.length > MODEL_PREVIEW ? <Button onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${row.models.length}`}</Button> : null}
              </div>
            </Fold>
          ) : row.modelError ? <p><ErrorNotice error={row.modelError} /></p> : null}
          <SettingError error={error} />
        </div>
      ) : null}
      {hermes}
      {offers.length ? <Fold label={`What ${card.label} can do here`}><ul className="nx-rt-caps">{offers.map(item => <li key={item.key}>{item.label}</li>)}</ul></Fold> : null}
    </>
  );
}

/** Where the self-check is red: the button runs the fix its failing step names, or the line says what only you can do. */
function SelfCheckFix({ fix, onFixed }) {
  const [state, setState] = useState({ busy: false, note: "" });
  if (!fix?.label) return null;
  const run = () => {
    setState({ busy: true, note: "" });
    runtimeApi({ action: "self-check-fix", fix: fix.action })
      .then(result => { setState({ busy: false, note: result?.ok === false ? result.error : result?.done || "Done." }); onFixed?.(); })
      .catch(error => setState({ busy: false, note: error.message }));
  };
  return <div className="nx-set-sub" data-self-check-fix={fix.action || "you"}>
    <p>{fix.label}</p>
    {fix.action ? <Button variant="outline" loading={state.busy} disabled={state.busy} onClick={run}>{fix.button || "Fix it"}</Button> : null}
    {state.note ? <p role="status">{state.note}</p> : null}
  </div>;
}

const CHECK_WORD = { passed: "Everything works", running: "Checking now", partial: "Nothing wrong so far", error: "Could not run", failed: "Something is broken" };

/** Neyvia checks itself after an update: one row that says how that went, and the way out when it did not go well. */
export function AppCheck() {
  const { matrix } = useRuntimes();
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const check = matrix?.selfCheck;
  const state = check?.state;
  useEffect(() => {
    if (state !== "running") return undefined;
    const timer = setInterval(() => void readRuntimes(true), 30000);
    return () => clearInterval(timer);
  }, [state]);
  const onFixed = useCallback(() => void readRuntimes(true), []);
  if (!check || state === "unknown") return null;
  const failures = Array.isArray(check.failures) ? check.failures : [];
  const notRun = Array.isArray(check.notRun) ? check.notRun : [];
  const bad = failures.length > 0 || state === "error" || state === "failed";
  const shown = all ? failures : failures.slice(0, 6);
  return (
    <OpenRow id="nx-set-app-check" data-self-check={state} title="Neyvia’s check of itself" value={bad ? CHECK_WORD.failed : CHECK_WORD[state] || state} tone={bad ? "error" : ""} open={open} onToggle={() => setOpen(!open)}
      below={bad && state !== "running" && check.plain?.fix ? <SelfCheckFix fix={check.plain.fix} onFixed={onFixed} /> : null}>
      {check.plain?.headline ? <p>{check.plain.headline}</p> : null}
      {state === "error" ? <SettingError error={check.error} /> : null}
      {!bad && state !== "running" ? <SelfCheckFix fix={check.plain?.fix} onFixed={onFixed} /> : null}
      {failures.length ? <ul className="nx-rt-caps nx-rt-failures">{shown.map(item => <li key={item.claim}>{item.claim}: {item.error}</li>)}</ul> : null}
      {failures.length > 6 ? <div className="nx-set-buttons"><Button onClick={() => setAll(value => !value)}>{all ? "Show fewer" : `Show all ${failures.length}`}</Button></div> : null}
      {notRun.length ? <Fold label={`Not checked yet (${notRun.length})`}><ul className="nx-rt-caps nx-rt-failures">{notRun.map(item => <li key={item.claim}>{item.claim}: {item.error}</li>)}</ul></Fold> : null}
    </OpenRow>
  );
}

export function ConnectionsGroup() {
  return <NxConnections Extra={AgentLimits} after={<SettingLink mark={<Icon as={Blocks} size={18} />} title="MCP servers" line="Tools from other programs, for every agent." onOpen={() => os.openApp("mcp-broker", "lab", null)} />} />;
}
