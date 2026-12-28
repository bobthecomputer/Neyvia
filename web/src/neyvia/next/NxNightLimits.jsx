import { useEffect, useRef, useState } from "react";

import { usedLeft } from "./nxDashboardModel.js";
import "./nxNightShift.css";
import "./nxWork.css";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Fold, Section } from "./NxPage.jsx";
import { NxReading } from "./NxReading.jsx";
import { callNx } from "./nxApi.js";
import { nightshift } from "./nxNightShiftApi.js";
import { HARNESSES, duration, harnessLabel, policyForm, policyPatch, quietNow } from "./nxNightShiftModel.js";
import { os } from "./nxOsStore.js";
import { Button, compactTokens } from "./nxPrimitives.jsx";

// What work on its own may use: one form, one Save. Read before every start and while tasks run. Blank means no limit.
// Shown from the list's menu ("Limits and quiet hours") and in Settings.

const plan = row => `${harnessLabel(row.app)}, ${String(row.label || row.window).toLowerCase()}`;
const number = value => (String(value ?? "").trim() === "" ? null : Number(value));
const machineForm = policy => ({
  commit: policy?.minFreeCommitGb ?? "", ram: policy?.minFreeRamGb ?? "", slots: policy?.heavySlots ?? "", dir: policy?.heavySlotDir || "",
  pace: policy?.paceBelowHoldPercent ?? "", initiative: (policy?.initiative || "propose") === "propose",
});
const machinePatch = form => ({
  minFreeCommitGb: number(form.commit), minFreeRamGb: number(form.ram), heavySlots: number(form.slots), heavySlotDir: form.dir.trim() || null,
  paceBelowHoldPercent: number(form.pace), initiative: form.initiative ? "propose" : "off",
});

function Amount({ label, hint = "", unit = "", wide = false, value, onChange, disabled = false }) {
  return (
    <label className="nx-wk-limit">
      <span>{label}{hint ? <small>{hint}</small> : null}</span>
      <span><input className={`nx-input${wide ? " is-wide" : ""}`} inputMode="decimal" value={value} disabled={disabled} placeholder="any" onChange={event => onChange(event.target.value)} />{unit ? <em>{unit}</em> : null}</span>
    </label>
  );
}

function Check({ label, hint = "", checked, onChange }) {
  return <label className="nx-wk-limit"><span>{label}{hint ? <small>{hint}</small> : null}</span><input type="checkbox" role="switch" checked={checked} onChange={event => onChange(event.target.checked)} /></label>;
}

function usePlanLimits() {
  const [limits, setLimits] = useState(null);
  useEffect(() => {
    let alive = true;
    callNx("connected_agents_dashboard_command", {}).then(result => { if (alive) setLimits(result?.limits || []); }).catch(() => { if (alive) setLimits([]); });
    return () => { alive = false; };
  }, []);
  return limits;
}

const send = patch => nightshift("resources", patch).then(() => os.notify({ level: "success", message: "Saved. It counts from the next task on." }));

export function BudgetPanel({ policy, summary, onSaved, onClose }) {
  const [form, setForm] = useState(() => policyForm(policy || {}));
  const [machine, setMachine] = useState(() => machineForm(policy));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const limits = usePlanLimits();
  // Every event re-reads the policy as a new object. It comes into the form only when the saved policy itself changed,
  // and never over edits that are not saved yet.
  const [edited, setEdited] = useState(false);
  const dirty = useRef(false);
  const saved = JSON.stringify(policy || {});
  useEffect(() => { if (!dirty.current) { const value = JSON.parse(saved); setForm(policyForm(value)); setMachine(machineForm(value)); } }, [saved]);
  const touch = () => { dirty.current = true; setEdited(true); };
  const set = change => { touch(); setForm(current => ({ ...current, ...change })); };
  const setPc = change => { touch(); setMachine(current => ({ ...current, ...change })); };
  const setBudget = (id, change) => set({ budgets: { ...form.budgets, [id]: { ...form.budgets[id], ...change } } });
  const { patch, problems } = policyPatch(form);
  const numbers = () => { const { paused: _saved, ...rest } = patch; return { ...rest, ...machinePatch(machine) }; }; // Pause saves itself
  // Leaving without Save says so and offers it once more. The changed numbers are not kept: they would look set without being so.
  const leaving = useRef(null);
  leaving.current = () => {
    if (!dirty.current) return;
    if (problems.length) { os.notify({ level: "warning", message: `Your new limits are not saved. ${problems[0]}` }); return; }
    const changes = numbers();
    os.notify({ id: "limits-unsaved", level: "warning", message: "Your new limits are not saved.", action: { label: "Save them",
      run: () => send(changes).then(onSaved, failure => os.notify({ level: "warning", message: failure?.message || "That didn't reach your PC. Set the limits again." })) } });
  };
  useEffect(() => () => leaving.current(), []);
  // Pausing is a switch, not a number to fill in: it counts at once, or someone would leave believing nothing new starts.
  const pause = async paused => {
    setForm(current => ({ ...current, paused }));
    try { await nightshift("resources", { paused }); os.notify({ level: "success", message: paused ? "Paused. Whoever is working finishes first." : "The list goes on." }); onSaved?.(); }
    catch (failure) { setForm(current => ({ ...current, paused: !paused })); os.notify({ level: "warning", message: failure?.message || "That didn't reach your PC. Try again." }); }
  };
  const save = async () => {
    setBusy(true); setError(""); dirty.current = false;
    try { await send(numbers()); setEdited(false); onSaved?.(); }
    catch (failure) { dirty.current = true; setError(failure?.message || "That didn't reach your PC. Try again."); }
    finally { setBusy(false); }
  };
  const usage = summary?.perHarness || {};
  const plans = (limits || []).filter(row => row.app === "codex" || row.app === "claude-code");
  const holdAt = Number(form.holdAt) || 70;
  const quiet = form.quietOn && quietNow({ start: form.quietStart, end: form.quietEnd, timeZone: form.quietTz });
  return (
    <form className="nx-wk-limits" aria-label="Limits and quiet hours" onSubmit={event => { event.preventDefault(); if (!problems.length) void save(); }}>
      <Section title="The list">
        <Check label="Pause the list" hint="Nothing new starts. Whoever is working finishes first." checked={form.paused} onChange={paused => void pause(paused)} />
        <Amount label="Tasks at once" hint="Never two in the same project" value={form.maxConcurrent} onChange={maxConcurrent => set({ maxConcurrent })} unit="tasks" />
        <Amount label="Hours per night" hint="Then whoever is still working stops" value={form.maxNightHours} onChange={maxNightHours => set({ maxNightHours })} unit="hours" />
        <Amount label="Minutes per task" value={form.maxTaskMinutes} onChange={maxTaskMinutes => set({ maxTaskMinutes })} unit="minutes" />
        <Amount label="Tokens per task" value={form.maxTaskTokens} onChange={maxTaskTokens => set({ maxTaskTokens })} unit="tokens" wide />
      </Section>
      <Section title="Your plans">
        <Check label="Wait when a plan is nearly used up" hint="New tasks wait for the reset, then start by themselves." checked={form.holdOn} onChange={holdOn => set({ holdOn })} />
        {form.holdOn ? <Amount label="Hold at" value={form.holdAt} onChange={value => set({ holdAt: value })} unit="% used" /> : null}
        {plans.length ? (
          <ul className="nx-ns-plan">
            {plans.map(row => {
              const used = Math.round(Number(row.usedPercent));
              const held = form.holdOn && Number.isFinite(used) && used >= holdAt;
              return (
                <li className="nx-wk-limit" key={`${row.app}-${row.window}`} data-held={held || undefined}>
                  {row.readAt || row.at ? <NxReading reading={row}>{plan(row)}</NxReading> : <span>{plan(row)}</span>}
                  <span>{Number.isFinite(used) ? usedLeft(used) : "Not known"}{held ? ", new tasks wait" : ""}</span>
                </li>
              );
            })}
          </ul>
        ) : null}
      </Section>
      <Section title="Quiet hours">
        <Check label="Keep the GPU for dictation" hint="Tasks that need the GPU wait." checked={form.gpuForAsr} onChange={gpuForAsr => set({ gpuForAsr })} />
        <Check label="Quiet GPU hours" hint="While you use the PC. GPU tasks wait, and running ones stop." checked={form.quietOn} onChange={quietOn => set({ quietOn })} />
        {form.quietOn ? (
          <div className="nx-wk-limit" role="group" aria-label="Quiet hours">
            <span>From and to<small>{quiet ? "Quiet now" : "Not quiet now"}</small></span>
            <span>
              <input className="nx-input" type="time" aria-label="Quiet from" value={form.quietStart} onChange={event => set({ quietStart: event.target.value })} />
              <input className="nx-input" type="time" aria-label="Quiet until" value={form.quietEnd} onChange={event => set({ quietEnd: event.target.value })} />
              <select className="nx-input" aria-label="Which clock" value={form.quietTz} onChange={event => set({ quietTz: event.target.value })}><option value="local">This PC</option><option value="UTC">UTC</option></select>
            </span>
          </div>
        ) : null}
      </Section>
      <div className="nx-wk-folds">
        <Fold label="A limit for each agent">
          {HARNESSES.map(({ id, label }) => {
            const row = usage[id] || {};
            const used = [row.reportedTokens ? `${compactTokens(row.reportedTokens)} tokens` : "", row.elapsedSeconds ? duration(row.elapsedSeconds) : ""].filter(Boolean).join(", ");
            return (
              <div key={id} className="nx-wk-limit" role="group" aria-label={label}>
                <span>{label}<small>{id === "opencode" ? "It doesn't say how many tokens it uses" : used ? `${used} used so far` : "Nothing used yet"}</small></span>
                <span>
                  <input className="nx-input is-wide" inputMode="numeric" aria-label={`${label} tokens`} placeholder="any" disabled={id === "opencode"} value={form.budgets[id]?.tokens || ""} onChange={event => setBudget(id, { tokens: event.target.value })} /><em>tokens</em>
                  <input className="nx-input" inputMode="decimal" aria-label={`${label} hours`} placeholder="any" value={form.budgets[id]?.hours || ""} onChange={event => setBudget(id, { hours: event.target.value })} /><em>hours</em>
                </span>
              </div>
            );
          })}
        </Fold>
        <Fold label="What this PC keeps free">
          <Amount label="Free space to keep" hint="New tasks wait while a drive they need has less" value={form.minFreeGb} onChange={minFreeGb => set({ minFreeGb })} unit="GB" />
          <Amount label="Memory to keep free" value={machine.ram} onChange={ram => setPc({ ram })} unit="GB" />
          <Amount label="Memory and page file to keep free" hint="A heavy task needs 4 GB more" value={machine.commit} onChange={commit => setPc({ commit })} unit="GB" />
          <Amount label="Heavy tasks at once" hint="Builds, browsers and model runs" value={machine.slots} onChange={slots => setPc({ slots })} unit="tasks" />
          <label className="nx-wk-limit"><span>Folder where others note a heavy task<small>Each file in it counts as one</small></span><span><input className="nx-input is-path" value={machine.dir} placeholder="None" onChange={event => setPc({ dir: event.target.value })} /></span></label>
          <Amount label="Slow down near the plan's hold" hint="One task for each app when it is this close" value={machine.pace} onChange={pace => setPc({ pace })} unit="% before" />
        </Fold>
      </div>
      <Check label="Suggest next steps" hint="For tasks that failed, got stuck or wait too long. Nothing runs until you approve it." checked={machine.initiative} onChange={initiative => setPc({ initiative })} />
      <footer data-unsaved={edited || undefined}>
        {problems.length ? <ul className="nx-ns-problems">{problems.map(problem => <li key={problem}>{problem}</li>)}</ul> : null}
        {error ? <ErrorNotice error={error} /> : null}
        <Button variant="primary" type="submit" loading={busy} disabled={busy || !edited || Boolean(problems.length)}>Save the limits</Button>{onClose ? <Button onClick={onClose}>Close</Button> : null}
        {edited ? <span className="nx-wk-quiet" role="status">Not saved yet</span> : null}
      </footer>
    </form>
  );
}
