import { callNx } from "./nxApi.js";

// A first start: is setup still to do, and has the person already begun? The question goes to the PC as soon as the
// shell loads, not after setup's own code has arrived, so setup can open before anything else is pressed. Somebody who
// has pressed or typed something in the shell by the time the answer comes is at work: setup is then offered, not put
// on top of them. Signing in, before the shell is there, does not count.
let touched = false;
if (typeof window !== "undefined") {
  const note = event => {
    if (!event.isTrusted || !event.target?.closest?.(".nx-root")) return;
    touched = true;
    window.removeEventListener("pointerdown", note, true); window.removeEventListener("keydown", note, true);
  };
  window.addEventListener("pointerdown", note, true); window.addEventListener("keydown", note, true);
}
export const hasBegun = () => touched;

const ask = () => callNx("onboarding_state_command", { tourOnly: true });
const early = typeof window !== "undefined" ? ask().catch(() => null) : Promise.resolve(null);
/** Setup's saved state, asked for once when the shell loaded; asked again if that first try failed. */
export const firstRunState = async () => (await early) || ask();
/** Setup opens by itself: never opened here before, and not put away. */
export const opensSetup = answer => Boolean(answer?.state?.firstRun && !answer.state.dismissed);

const SETTLED = "nx.setup.settled"; // this browser has had its answer: no later start waits for one
/** Is setup about to cover Home? The opening screen stays for this answer, `ms` at most, so nobody presses something on
 *  Home and hits setup instead. */
export async function setupComesFirst(ms = 2500, state = firstRunState) {
  try { if (localStorage.getItem(SETTLED)) return false; } catch { /* asked every time */ }
  let timer;
  const answer = await Promise.race([state().catch(() => null), new Promise(resolve => { timer = setTimeout(resolve, ms, null); })]);
  clearTimeout(timer);
  if (answer?.state && !opensSetup(answer)) try { localStorage.setItem(SETTLED, "1"); } catch { /* asked every time */ }
  return opensSetup(answer);
}
