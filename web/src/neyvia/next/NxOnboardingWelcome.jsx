import { useCallback, useEffect, useRef, useState } from "react";
import { Pause } from "lucide-react";

import { callNx } from "./nxApi.js";
import { Button, IconButton } from "./nxPrimitives.jsx";
import { essentialsView } from "./nxOnboardingModel.js";

/** The download of Neyvia's own parts, for setup and the downloads page: its state, and the calls that change it. */
const STILL_MS = 8000; // with no new bytes for this long, the line says so instead of standing at one percentage
export function useParts(basePack, onStatus) {
  const [still, setStill] = useState(false);
  const view = essentialsView(basePack, { still });
  useEffect(() => {
    setStill(false);
    if (!view.busy) return undefined;
    const timer = setTimeout(() => setStill(true), STILL_MS);
    return () => clearTimeout(timer);
  }, [view.busy, basePack?.doneBytes]);
  const act = useCallback(async command => {
    try { onStatus(await callNx(command)); } catch (failure) { onStatus({ ...basePack, state: "failed", error: failure?.message || "The download could not start." }); }
  }, [basePack, onStatus]);
  useEffect(() => {
    if (!view.busy) return undefined;
    const timer = setInterval(() => { callNx("onboarding_base_pack_status_command").then(onStatus).catch(() => { /* the next one tells */ }); }, 600);
    return () => clearInterval(timer);
  }, [view.busy, onStatus]);
  return { view, start: () => void act("onboarding_base_pack_start_command"), pause: () => void act("onboarding_base_pack_pause_command") };
}

/** One line at the foot of setup while Neyvia fetches its own parts. It starts by itself on a first start and says nothing once done. */
export function PartsLine({ basePack, onStatus, firstRun, quiet = false }) {
  const { view, start, pause } = useParts(basePack, onStatus);
  const started = useRef(false);
  useEffect(() => {
    if (started.current || !basePack) return;
    started.current = true;
    if (firstRun && basePack.state === "idle" && !basePack.nothingToFetch) start();
  }, [basePack, firstRun, start]);
  if (quiet || !basePack || view.state === "done" || view.state === "idle") return null;
  return (
    <div className="nx-onb-parts" data-state={view.state}>
      {view.busy ? <span className="nx-onb-meter" role="progressbar" aria-label="Fetching Neyvia's parts" aria-valuemin={0} aria-valuemax={100} aria-valuenow={view.percent}><i style={{ width: `${view.percent}%` }} /></span> : null}
      <span role="status">{view.still ? `Neyvia's parts are waiting at ${view.percent}%. Check this PC's internet connection.` : view.busy ? `Fetching Neyvia's parts, ${view.percent}%. You can go on.`
        : view.state === "paused" ? (/^Paused/.test(basePack.detail || "Paused") ? "Neyvia's parts are paused." : `Neyvia's parts stopped at ${view.percent}%. Go on to get the rest.`) : `Neyvia's parts stopped. ${view.detail}`}</span>
      {view.busy ? <IconButton icon={Pause} label="Pause the download" onClick={pause} /> : <Button onClick={start}>{view.state === "paused" ? "Go on" : "Try again"}</Button>}
    </div>
  );
}
