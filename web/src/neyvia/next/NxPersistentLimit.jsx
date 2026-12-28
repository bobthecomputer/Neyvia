import { useEffect, useId, useState } from "react";
import { Clock } from "lucide-react";
import { LIMITS, persistentResult, timeLabel, timeRemaining } from "./nxPersistentTime.js";
import "./nxPersistentLimit.css";

export function PersistentLimit({ minutes, onChange }) {
  const hint = useId();
  const selected = LIMITS.includes(minutes) ? minutes : null;
  const index = LIMITS.indexOf(selected);
  const select = persistentMinutes => onChange({ persistentMinutes });
  return <div className="nx-persistent-limit">
    <div><Clock aria-hidden="true" size={15} />Time limit<strong>{timeLabel(selected)}</strong></div>
    <input aria-label="Persistent time limit" aria-describedby={hint} aria-valuetext={timeLabel(selected)}
      type="range" min="0" max={LIMITS.length - 1} step="1" value={index}
      style={{ "--filled": (100 * index / (LIMITS.length - 1)) + "%" }}
      onChange={event => select(LIMITS[Number(event.target.value)])} />
    <div className="nx-limit-presets">
      {[15, 60, 120, 180, null].map(value =>
        <button type="button" key={value || "off"} aria-pressed={selected === value}
          onClick={() => select(value)}>{timeLabel(value)}</button>)}
    </div>
    <p id={hint}>Starts after setup. Approval waits count. Work can finish early.</p>
  </div>;
}

export function PersistentResult({ run }) {
  const result = persistentResult(run);
  if (!result) return null;
  return <section className="nx-persistent-result" aria-label="Last Persistent turn">
    <div>Last Persistent turn <strong>{result.outcome}</strong></div>
    {result.rows.length > 0 && <dl>{result.rows.map(([label, value]) =>
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
  </section>;
}

export function PersistentClock({ run, active, minutes }) {
  const deadline = active && run?.persistentDeadlineMs;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!deadline) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [deadline]);
  const selected = active ? run?.persistentMinutes : minutes;
  if (!selected) return null;
  const label = deadline ? timeRemaining(deadline, now) : timeLabel(selected);
  return <span className="nx-persistent-clock" title={deadline
    ? "Time limit at " + new Date(deadline).toLocaleTimeString() : "Time limit for the next turn"}>
    <Clock aria-hidden="true" size={13} />{label}
  </span>;
}
