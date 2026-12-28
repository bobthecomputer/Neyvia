import { NxTimers } from "./NxTimers.jsx";

// The thin line along the bottom: running timers, nothing else. How things stand is on Home and in the bell.
export function NxIndicators() {
  return (
    <footer className="nx-strip" aria-label="Status">
      <NxTimers />
      <span className="nx-strip-spacer" />
    </footer>
  );
}
