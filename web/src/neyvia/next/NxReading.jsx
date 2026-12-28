import { useSyncExternalStore } from "react";
import { readingState } from "./nxReadingModel.js";
import "./nxReading.css";

// One clock for every mounted reading, including panels retained after a network failure.
let clock = Date.now(), timer;
const listeners = new Set();
function subscribe(listener) {
  listeners.add(listener);
  if (!timer) timer = setInterval(() => { clock = Date.now(); listeners.forEach(fn => fn()); }, 1000);
  return () => { listeners.delete(listener); if (!listeners.size) { clearInterval(timer); timer = null; } };
}
export function useReading(row, source = "limits") {
  const now = useSyncExternalStore(subscribe, () => clock);
  return readingState(row, source, Math.max(now, Date.now()));
}
export function NxReading({ reading = {}, source = "limits", as: Tag = "span", className = "", labelFirst = false, children, ...props }) {
  const state = useReading(reading, source);
  if (state.expired) return null;
  const age = <small className="nx-reading-age" title={String(state.at || "Read time unavailable")}>{state.text}</small>;
  return <Tag {...props} className={`${className} nx-reading${state.stale ? " is-reading-stale" : ""}`} data-reading-stale={state.stale}>
    {labelFirst ? age : null}{children}{labelFirst ? null : age}
  </Tag>;
}
