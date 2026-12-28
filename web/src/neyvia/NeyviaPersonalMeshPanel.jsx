import { useEffect, useRef, useState } from "react";
import { FolderSync, RefreshCw, Search, Send, Smartphone } from "lucide-react";

import {
  asList,
  formatBytes,
  formatValue,
  hasMeshSnapshot,
  settledError,
  settledValue,
} from "./neyviaPersonalMeshModel.js";
import { callNx } from "./next/nxApi.js";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Loading, Problem } from "./next/NxDesk.jsx";
import { Empty, Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import { os } from "./next/nxOsStore.js";
import { when } from "./next/nxWhen.js";
import { usePoller } from "./usePoller.js";
import "./next/nxDesk.css";

// Phones and Folder Sync: which devices this PC trusts, files sent over the local network, and folders kept the same on
// several devices. Only what the PC said is shown; a fact it did not give is left out, never written as a zero.

const PARTS = [
  { id: "trust", title: "Devices you trust", line: "Phones and computers on your private network", icon: Smartphone },
  { id: "nearby", title: "Send nearby", line: "Files to a phone or PC in the same room", icon: Send },
  { id: "sync", title: "Folders in sync", line: "The same folder on several devices", icon: FolderSync },
];
const said = (value, yes, no) => (value === true ? yes : value === false ? no : null);
const ROUTES = { direct: "straight to it", relay: "through a relay", "peer-relay": "through another device", offline: "offline" };
const route = state => ROUTES[String(state || "").toLowerCase()] || null;
const many = (value, one, more) => (Number.isFinite(Number(value)) && value !== null && value !== "" && value !== undefined ? `${value} ${Number(value) === 1 ? one : more}` : "");
const line = parts => parts.filter(Boolean).join(", ");

export function NeyviaPersonalMeshPanel({ open = false }) {
  const [showing, setShowing] = useState("list");
  const [tab, setTab] = useState("trust");
  const [state, setState] = useState("idle");
  const [refreshError, setRefreshError] = useState("");
  const [sectionErrors, setSectionErrors] = useState({ trust: "", nearby: "", sync: "" });
  const [trust, setTrust] = useState(null);
  const [nearbyCompat, setNearbyCompat] = useState(null);
  const [history, setHistory] = useState(null);
  const [activeTransfer, setActiveTransfer] = useState(null);
  const [sidecar, setSidecar] = useState(null);
  const [devices, setDevices] = useState(null);
  const [discoveryState, setDiscoveryState] = useState("idle");
  const [discoveryError, setDiscoveryError] = useState("");
  const [syncCompat, setSyncCompat] = useState(null);
  const [syncHealth, setSyncHealth] = useState(null);
  const [syncHealthState, setSyncHealthState] = useState("idle");
  const [syncHealthError, setSyncHealthError] = useState("");
  const requestGeneration = useRef(0);

  const refresh = async () => {
    const generation = ++requestGeneration.current;
    setState("loading");
    setRefreshError("");

    const results = await Promise.allSettled([
      callNx("get_mesh_enrollment_trust_command", {}),
      callNx("get_nearby_send_compatibility_command", {}),
      callNx("get_nearby_transfer_history_command", { limit: 40 }),
      callNx("get_nearby_active_transfer_command", {}),
      callNx("get_folder_sync_compatibility_command", {}),
      callNx("get_nearby_receiver_sidecar_status_command", {}),
    ]);
    if (generation !== requestGeneration.current) return;

    const [trustResult, nearbyResult, historyResult, activeResult, syncResult, sidecarResult] = results;
    const nextSnapshot = {
      trust: settledValue(trustResult),
      nearbyCompat: settledValue(nearbyResult),
      history: settledValue(historyResult),
      activeTransfer: settledValue(activeResult),
      syncCompat: settledValue(syncResult),
      sidecar: settledValue(sidecarResult),
    };

    setTrust(nextSnapshot.trust);
    setNearbyCompat(nextSnapshot.nearbyCompat);
    setHistory(nextSnapshot.history);
    setActiveTransfer(nextSnapshot.activeTransfer);
    setSyncCompat(nextSnapshot.syncCompat);
    setSidecar(nextSnapshot.sidecar);

    const trustError = settledError(trustResult, "This PC did not say which devices it trusts.");
    const nearbyErrors = [
      settledError(nearbyResult, "This PC did not say whether it can send nearby."),
      settledError(historyResult, "What was sent before could not be read."),
      settledError(activeResult, "What is being sent now could not be read."),
      settledError(sidecarResult, "Receiving could not be checked."),
    ].filter(Boolean);
    const syncError = settledError(syncResult, "Folder Sync could not be checked.");
    setSectionErrors({
      trust: trustError,
      nearby: nearbyErrors.join(" "),
      sync: syncError,
    });

    if (hasMeshSnapshot(nextSnapshot)) {
      setState("ready");
      if (results.some(result => result.status === "rejected")) {
        setRefreshError("Some of this could not be read just now. The rest is current.");
      }
    } else {
      setState("unavailable");
      setRefreshError("This PC did not answer, so nothing here is shown as connected.");
    }
  };

  useEffect(() => {
    if (!open) {
      requestGeneration.current += 1;
      return undefined;
    }
    void refresh();
    return () => {
      requestGeneration.current += 1;
    };
  }, [open]);

  // A running transfer is followed at 1 s while it moves, backing off to 8 s when it stalls; hidden pages are skipped.
  usePoller(async () => {
    const active = await callNx("get_nearby_active_transfer_command", {});
    setActiveTransfer(active);
    if (active?.active === false) {
      const transfers = await callNx("get_nearby_transfer_history_command", { limit: 40 });
      setHistory(transfers);
    }
    return active;
  }, {
    enabled: Boolean(open) && activeTransfer?.active === true, activeMs: 1000, maxMs: 8000,
    onError: error => setSectionErrors(current => ({
      ...current,
      nearby: `The file being sent could not be followed: ${formatValue(error?.message, "no reason given")}`,
    })),
  });

  const loadSyncHealth = async () => {
    setSyncHealthState("loading");
    setSyncHealthError("");
    try {
      const health = await callNx("get_folder_sync_health_command", {
        includeFolderStatus: true,
        refresh: true,
      });
      setSyncHealth(health);
      if (health?.available === false) {
        setSyncHealthState("unavailable");
        setSyncHealthError(formatValue(health?.reason, "Folder Sync is not running on this PC."));
      } else {
        setSyncHealthState("ready");
      }
    } catch (error) {
      setSyncHealth(null);
      setSyncHealthState("unavailable");
      setSyncHealthError(formatValue(error?.message, "Neyvia did not answer."));
    }
  };

  useEffect(() => {
    if (!open || tab !== "sync" || syncHealthState !== "idle") return undefined;
    void loadSyncHealth();
    return undefined;
  }, [open, tab, syncHealthState]);

  const discoverNearby = async () => {
    setDiscoveryState("loading");
    setDiscoveryError("");
    try {
      const result = await callNx("discover_nearby_devices_command", { timeoutSeconds: 2 });
      setDevices(result);
      setDiscoveryState("ready");
    } catch (error) {
      setDevices(null);
      setDiscoveryState("unavailable");
      setDiscoveryError(formatValue(error?.message, "Looking for devices did not work."));
    }
  };

  if (!open) return null;

  const hasSnapshot = hasMeshSnapshot({ trust, nearbyCompat, history, activeTransfer, syncCompat, sidecar });
  const peers = asList(trust?.trust?.peers);
  const blocked = asList(trust?.enrollment?.gates).filter(gate => gate?.passed !== true);
  const services = asList(trust?.services?.active);
  const transfers = asList(history?.transfers);
  const found = asList(devices?.devices);
  const folders = asList(syncHealth?.folders);
  const links = asList(syncHealth?.connections);
  const moving = activeTransfer?.active === true ? activeTransfer.progress : null;
  const syncing = syncHealth?.available === true;
  const syncUnasked = !syncHealth && syncHealthState === "unavailable"; // Neyvia could not ask, so it does not know whether it runs
  const part = PARTS.find(row => row.id === tab) || PARTS[0];
  const pick = id => { setTab(id); setShowing("work"); };
  const reread = () => { void refresh(); if (tab === "sync") void loadSyncHealth(); };
  const fileRow = (file, index) => <Row key={file?.fileId || file?.sha256 || index} title={formatValue(file?.fileName, "A file without a name")} meta={said(file?.remoteHashVerified, "arrived whole", "not checked")} />;

  return (
    <AppFrame label="Phones and Folder Sync" showing={showing} onBack={() => setShowing("list")} listLabel="What this does" title={part.title}
      action={tab === "nearby" ? <Button variant="primary" icon={Search} busy={discoveryState === "loading"} onClick={() => void discoverNearby()}>Look for devices</Button> : null}
      actionOn="work"
      menu={<Menu label="More for your devices" items={[{ id: "read", label: "Read it again", icon: RefreshCw, onSelect: reread }]} />}
      list={<Section title="Your devices">{PARTS.map(row => <Row key={row.id} title={row.title} line={row.line} current={row.id === tab} onOpen={() => pick(row.id)} />)}</Section>}>
      <div className="nx-desk-page" data-neyvia-personal-mesh="true" data-state={state} aria-busy={state === "loading"}>
        {!hasSnapshot ? <Loading what="your devices" error={state === "unavailable" ? refreshError : ""} reload={() => void refresh()} /> : <>
          {refreshError ? <Problem text={sectionErrors[tab] || refreshError} /> : null}
          {tab === "trust" ? <div className="nx-desk-group" data-mesh-section="trust">
            {peers.length ? <Section title="Trusted" count={peers.length}>
              {peers.map((peer, index) => <Row key={peer?.deviceId || peer?.dnsName || index} title={formatValue(peer?.hostName || peer?.dnsName || peer?.deviceId, "A device without a name")}
                line={line([peer?.os, asList(peer?.addresses)[0], route(peer?.routeState)])} meta={said(peer?.online, "online", "offline")} />)}
            </Section> : <Empty icon={Smartphone} title="No trusted devices yet" line={formatValue(trust?.enrollment?.reason, "Join your phone or other PC to the same private network, then read this again.")} action={<Button icon={RefreshCw} onClick={reread}>Read it again</Button>} />}
            {blocked.length ? <Section title="Before you can add one">
              {blocked.map((gate, index) => <Row key={gate?.gate || index} title={formatValue(gate?.gate, "A step without a name").replace(/[_-]+/g, " ")} line={formatValue(gate?.reason, "")} />)}
            </Section> : null}
            <Fold label="What agents may do, and what is shared">
              <Facts rows={[
                ["Agents may add devices", said(trust?.policy?.agentMayEnrollDevices, "Yes", "No")],
                ["Agents may remove devices", said(trust?.policy?.agentMayRevokeDevices, "Yes", "No")],
                ["Setup codes run out quickly", said(trust?.policy?.shortLivedEnrollment, "Yes", "No")],
                ["Network", formatValue(trust?.selectedProvider, "")],
                ["Shared from this PC", services.map(service => service?.serviceId).filter(Boolean).join(", ") || "Nothing"],
              ]} />
            </Fold>
          </div> : null}
          {tab === "nearby" ? <div className="nx-desk-group" data-mesh-section="nearby">
            <Problem text={discoveryError} />
            {moving ? <Section title="Sending now">
              <Row title={line([many(moving?.summary?.completedFiles, "file done", "files done"), moving?.summary?.fileCount ? `of ${moving.summary.fileCount}` : ""]) || "Files are on their way"}
                line={`${formatBytes(moving?.summary?.bytesSent)} of ${formatBytes(moving?.summary?.totalBytes)}. It can't be stopped from here.`} data-nearby-active="true" />
              {asList(moving?.files).map(fileRow)}
            </Section> : null}
            {devices ? <Section title="Found near you" count={found.length || null}>
              {found.map((device, index) => <Row key={device?.fingerprint || device?.endpoint || index} title={formatValue(device?.alias || device?.deviceModel, "A device without a name")} line={formatValue(device?.endpoint, "")} />)}
              {found.length ? null : <p className="nx-desk-muted">No device answered. Open LocalSend on it and use the same Wi-Fi.</p>}
            </Section> : null}
            {transfers.length ? <Section title="Sent before" count={transfers.length} data-nearby-history="true">
              {transfers.map((transfer, index) => <Row key={transfer?.receiptId || index} title={many(transfer?.summary?.fileCount, "file", "files") || "Files"}
                line={line([transfer?.summary?.totalBytes ? formatBytes(transfer.summary.totalBytes) : "", when(transfer?.completedAt)])} meta={said(transfer?.ok, "arrived", "did not arrive")}>
                {asList(transfer?.files).length ? <Fold label="Its files">{asList(transfer.files).map(fileRow)}</Fold> : null}
              </Row>)}
            </Section> : !moving && !devices ? <Empty icon={Send} title={history ? "Nothing sent yet" : "What was sent before could not be read"} line="Devices that run LocalSend on the same Wi-Fi can be found from here." /> : null}
            <Fold label="Is it set up?">
              <Facts rows={[
                ["LocalSend on this PC", said(nearbyCompat?.client?.installed, "Installed", "Not installed")],
                ["The program is the real one", said(nearbyCompat?.client?.hashVerified, "Checked", "Not checked")],
                ["Ready to receive", said(sidecar?.running, "Yes", "No, receiving is off")],
                ["Tried between real devices", formatValue(history?.physicalDeviceProof?.reason, "")],
              ]} />
            </Fold>
          </div> : null}
          {tab === "sync" ? <div className="nx-desk-group" data-mesh-section="sync" data-sync-availability={syncing ? "available" : "unavailable"}>
            {syncing ? <>
              <Section title="Folders" count={folders.length || null}>
                {folders.map((folder, index) => <Row key={folder?.folderId || index} title={formatValue(folder?.label || folder?.folderId, "A folder without a name")} line={formatValue(folder?.path, "")} meta={folder?.paused === true ? "paused" : null} />)}
                {folders.length ? null : <p className="nx-desk-muted">No folder is shared yet.</p>}
              </Section>
              {links.length ? <Section title="Devices it talks to" count={links.length}>
                {links.map((link, index) => <Row key={link?.deviceRef || index} title={formatValue(link?.deviceRef, "A device")} line={`${formatBytes(link?.inBytesTotal)} in, ${formatBytes(link?.outBytesTotal)} out`} meta={said(link?.connected, "connected", "not connected")} />)}
              </Section> : null}
            </> : syncHealthState === "loading" || syncHealthState === "idle" ? <Loading what="your folders" reload={() => void loadSyncHealth()} />
              : <>
                <Empty icon={FolderSync} title={syncCompat?.binary?.installed === false ? "Folder Sync is not set up yet" : syncUnasked ? "Folder Sync could not be checked" : syncHealth?.enablement?.problem === "key-missing" ? "Folder Sync needs its key" : syncHealth?.enablement?.problem === "key-refused" ? "Folder Sync refused its key" : "Folder Sync is not running"} line={syncCompat?.binary?.installed === false ? "It needs a small download. Get it once, and your folders stay the same on your devices." : syncUnasked ? syncHealthError : ["key-missing", "key-refused"].includes(syncHealth?.enablement?.problem) ? "Neyvia reads Syncthing with a key. The steps below say where it is." : "Start Syncthing on this PC, then read this again."} action={syncCompat?.binary?.installed === false ? <Button variant="primary" onClick={() => os.openOnboarding("downloads", "downloads")}>See the downloads</Button> : <Button variant="primary" data-neyvia-mesh-action="load-sync-health" onClick={() => void loadSyncHealth()}>Read it again</Button>} />
                {asList(syncHealth?.enablement?.steps).length ? <Section title="To turn it on"><ol className="nx-desk-steps neyvia-personal-mesh-enablement">{asList(syncHealth.enablement.steps).map((step, index) => <li key={index}>{formatValue(step, "")}</li>)}</ol></Section> : null}
              </>}
            <Fold label="Is it set up?">
              <Facts rows={[
                ["Syncthing on this PC", line([said(syncCompat?.binary?.installed, "Installed", "Not installed"), formatValue(syncCompat?.binary?.version || syncCompat?.transport?.version, "")])],
                ["The program is the real one", said(syncCompat?.binary?.hashVerified, "Checked", "Not checked")],
                ["Neyvia may read it", said(syncHealth?.enablement?.credentialAvailable ?? syncCompat?.transport?.credentialAvailable, "Yes", "No, its key is missing")],
              ]} />
            </Fold>
          </div> : null}
        </>}
      </div>
    </AppFrame>
  );
}
