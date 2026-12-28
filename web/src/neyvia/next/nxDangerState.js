// Read the same PC switch for the picker, an ordinary message and a retry.
// The service decides if it still applies at the moment the turn starts.
let value = { enabled: false, changedAt: null, known: false };
const listeners = new Set();
export const dangerSnapshot = () => value;
export function updateDanger(result) {
  value = { enabled: result?.enabled === true, changedAt: result?.changedAt ?? null, known: true };
  listeners.forEach(listener => listener());
}
export function watchDanger(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
