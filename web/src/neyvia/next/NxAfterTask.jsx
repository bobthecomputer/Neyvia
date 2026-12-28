import { useEffect, useState } from "react";

import { callNx } from "./nxApi.js";
import { Setting, SettingError } from "./NxSettingsKit.jsx";
import { Segmented } from "./nxPrimitives.jsx";

// Whether agents improve a task once it works, and how much of each plan they leave alone (neyvia_after_task_command:
// {} reads, {action: "set", level|reserve} changes; only the owner in the app may change it). Agents read it through
// neyvia.next.step.

const LEVELS = [
  { value: "finish", label: "Stop there", line: "They finish what you asked, check it and stop." },
  { value: "polish", label: "Improve it", line: "They also make a few improvements to what you asked for, then stop." },
];
const RESERVES = [10, 20, 40].map(value => ({ value, label: `${value}%` }));

export function AfterTaskSettings() {
  const [limits, setLimits] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    callNx("neyvia_after_task_command", {}).then(result => { if (live && result?.level) setLimits(result); }, failure => { if (live) setError(failure.message); });
    return () => { live = false; };
  }, []);
  const change = async patch => {
    setBusy(true); setError("");
    try { setLimits(await callNx("neyvia_after_task_command", { action: "set", ...patch })); }
    catch (failure) { setError(failure.message || "That didn't save. Try again."); }
    finally { setBusy(false); }
  };
  if (!limits && !error) return null; // not read yet, or an older service without it
  return (
    <>
      <Setting id="nx-set-after-task" title="When the task works" aria-busy={busy}
        line={LEVELS.find(row => row.value === limits?.level)?.line}
        below={error ? <SettingError error={error} /> : null}>
        <Segmented label="When the task works" value={limits?.level} disabled={busy} onChange={level => void change({ level })}
          options={LEVELS.map(({ value, label }) => ({ value, label }))} />
      </Setting>
      <Setting title="Leave this much of each plan" line="Below it, agents add nothing new. What you asked for is still finished.">
        <Segmented label="Leave this much of each plan" value={limits?.reserve} disabled={busy} onChange={reserve => void change({ reserve })} options={RESERVES} />
      </Setting>
    </>
  );
}
