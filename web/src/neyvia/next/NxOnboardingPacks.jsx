import { useCallback, useEffect, useState } from "react";

import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Row } from "./NxPage.jsx";
import { SettingMore } from "./NxSettingsKit.jsx";
import { Button, Spinner } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { packView, packWords, packsBusy } from "./nxOnboardingModel.js";

// Add-on packs in setup: each one installs on its own through
// onboarding_pack_install_command (the same call as neyvia.onboarding.pack),
// shows its progress while the copy runs, and says Installed once every file passed its
// checksum. Packs this version can't install say in one line what they are waiting for.

/** Install state of every pack, refreshed while one is copying. */
export function usePackStatus(open) {
  const [statuses, setStatuses] = useState({});
  const [error, setError] = useState("");
  const merge = useCallback(result => {
    const rows = result?.packs || [];
    setStatuses(current => ({ ...current, ...Object.fromEntries(rows.map(row => [row.packId, row])) }));
  }, []);
  const refresh = useCallback(() => callNx("onboarding_pack_status_command").then(result => { merge(result); setError(""); })
    .catch(failure => setError(failure?.message || "Add-on status didn't load.")), [merge]);

  useEffect(() => { if (open) void refresh(); }, [open, refresh]);
  const busy = packsBusy(statuses);
  useEffect(() => {
    if (!open || !busy) return undefined;
    const timer = setInterval(() => void refresh(), 700);
    return () => clearInterval(timer);
  }, [open, busy, refresh]);

  const install = useCallback(async packId => {
    setStatuses(current => ({ ...current, [packId]: { ...(current[packId] || {}), packId, state: "queued", error: "" } }));
    try { merge(await callNx("onboarding_pack_install_command", { packId })); } catch (failure) {
      setStatuses(current => ({ ...current, [packId]: { ...(current[packId] || {}), packId, state: "failed", error: failure?.message || "The install didn't start." } }));
    }
  }, [merge]);
  return { statuses, error, install };
}

/** The service's raw refusals, in words a person can act on. */
const plainPackDetail = text => (/ed25519|signature/i.test(text || "") ? "Not signed for release yet, so it can't be installed from here." : text);

/** A download's progress, under its row. */
export function Meter({ label, percent }) {
  return <div className="nx-onb-meter" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}><i style={{ width: `${Math.max(percent, 4)}%` }} /></div>;
}

export function PackRow({ pack, status, onInstall, unlocks = [] }) {
  const view = packView(pack, status);
  const words = view.state === "failed" ? plainPackDetail(view.detail) : packWords(pack, status);
  return (
    <Row className="nx-onb-pack" data-state={view.state} title={pack.name} line={`${words}${unlocks.length && view.state !== "unavailable" ? `. For ${unlocks.join(", ").replace(/^[A-Z](?=[a-z])/, letter => letter.toLowerCase())}.` : ""}`} tone={view.state === "failed" ? "error" : ""}
      meta={view.busy ? <><Spinner size={12} />{view.percent}%</> : view.state === "failed" ? "Stopped" : ""}
      actions={view.canInstall ? <Button variant="outline" onClick={() => onInstall(pack.id)}>{view.state === "failed" ? "Try again" : "Install"}</Button> : null}>
      {view.busy ? <Meter label={`Installing ${pack.name}`} percent={view.percent} /> : null}
    </Row>
  );
}

/** Packs to install first (suggested ones on top), then what is installed, then what this version can't install yet. */
export function PacksSection({ packs, suggested, statuses, error, onInstall, unlocks = {} }) {
  const stateOf = pack => packView(pack, statuses[pack.id]).state;
  const rank = pack => (suggested.includes(pack.id) ? 0 : 1);
  const ready = packs.filter(pack => !["installed", "unavailable"].includes(stateOf(pack))).sort((a, b) => rank(a) - rank(b));
  const installed = packs.filter(pack => stateOf(pack) === "installed");
  const later = packs.filter(pack => stateOf(pack) === "unavailable");
  const row = pack => <PackRow key={pack.id} pack={pack} status={statuses[pack.id]} onInstall={onInstall} unlocks={unlocks[pack.id]} />;
  return (
    <>
      {error ? <p className="nx-notice is-error" role="alert"><ErrorNotice error={error} /></p> : null}
      {ready.map(row)}
      {installed.length ? <SettingMore title="Installed packs" value={`${installed.length}`}>{installed.map(row)}</SettingMore> : null}
      {later.length ? <SettingMore title="Not in this version yet" value={`${later.length}`}><p>Neyvia can't download these for you yet. They show up ready to install in a later update; there is nothing to do.</p>{later.map(row)}</SettingMore> : null}
    </>
  );
}
