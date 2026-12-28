import { os } from "./nxOsStore.js";

// Words voice control's grammar did not know ("connect OpenCode Go"): the launcher reads them as a plain-English command,
// right where Paul is, and runs a clear reading at once (as dictating into the launcher would).

let pending = "";
const listeners = new Set();

export function handCommandToLauncher(words) {
  pending = String(words || "").trim();
  if (!pending) return;
  os.setLauncher(true);
  for (const listener of listeners) listener();
}
export function takeHandedCommand() {
  const words = pending;
  pending = "";
  return words;
}
export function onHandedCommand(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
