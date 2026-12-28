import { ErrorNotice } from "./NxErrorNotice.jsx";
import {IosPart, AppleTargets} from "./NxAppleTargets.jsx";
import {CopyPath, JobLine, Missing, Check1} from "./NxMobileBuildParts.jsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Copy, ExternalLink, FolderOpen, Hammer, Keyboard, Moon, Play, Plus, RefreshCw, RotateCwSquare, Smartphone, TriangleAlert, Type } from "lucide-react";

import "./nxMobileStudio.css";
import "../neyviaAppFactoryStudio.css";
import { AppSketch, SAMPLE } from "../NeyviaAppFactoryCanvas.jsx";
import { shortPath } from "./nxMachine.js";
import { Phone, insetsFor, useFit } from "./NxPhone.jsx";
export { Phone } from "./NxPhone.jsx";
import { backendBase } from "./nxApi.js";
import { approveUiRequest, callTool, reportAppState } from "./nxBus.js";
import { filesCall } from "./nxDocsApi.js";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { Button, CloseButton, Icon, IconButton, Segmented, local, useTick } from "./nxPrimitives.jsx";
import { getOs, os, useOs } from "./nxOsStore.js";
import { setCommentUi, useCommentUi } from "./nxComments.js";
import { windowKey } from "./nxPlacementModel.js";
import { when } from "./nxWhen.js";
import { openPageTab } from "./NxPageAddress.jsx";

// Mobile Studio (Studio suite): your app in a phone, live while it is being written; then the builds that go on a real
// phone, beside it. Your apps are on the left. Bot side: neyvia.mobile.* on the same state (app:mobile-studio); what is
// changed here is reported back.

const WINDOW = windowKey({ type: "app", app: "mobile-studio" });
const BEZEL = 12;

/** Call a neyvia.mobile.* tool; a refused call still returns its answer (missing pieces, approval, why it stopped). A build
 *  starts its job and returns while it runs; the side panel follows it on mobile.status. */
async function mobile(action, args = {}) {
  const answer = receipt => receipt?.result?.data ?? receipt?.result ?? receipt;
  try { return answer(await callTool(`neyvia.mobile.${action}`, args)); }
  catch (error) {
    if (error?.data?.result) { const refused = answer(error.data); return refused.error || !error.message ? refused : { ...refused, error: error.message }; }
    throw error;
  }
}

/** The person pressed the button, so their click is the approval; then the call runs. */
async function mobileApproved(action, args) {
  const first = await mobile(action, args);
  if (first?.status !== "approval_required") return first;
  await approveUiRequest(first.approvalId);
  // The click answered it; the approval notice the backend raised has nothing left to ask.
  const clear = () => { for (const notice of getOs().notices.filter(row => row.approvalId === first.approvalId)) os.dismiss(notice.id); };
  clear();
  setTimeout(clear, 1200); // the notice may still be on its way over the bus
  return mobile(action, args);
}

// ------------------------------------------------------------- put it on a phone

/** Android: the next step first (build, then install), what this PC has behind a fold. */
function AndroidPart({ status, busy, onBuild, onInstall, askShell, onShell, onVerify, onStop }) {
  const android = status.android || {};
  const jobs = (status.jobs || []).filter(row => row.platform === "android" && row.project === status.project?.root);
  const last = status.builds?.android;
  const built = last?.status === "completed";
  const online = (android.devices || []).filter(device => device.state === "device");
  const targets = [
    ...online.map(device => ({ value: device.serial, label: `${device.emulator ? "Emulator" : "Phone"} ${device.model || device.serial}` })),
    ...(android.avds || []).filter(() => !online.some(device => device.emulator)).map(avd => ({ value: `avd:${avd}`, label: `Start ${avd.replace(/_/g, " ")}` })),
  ];
  const [target, setTarget] = useState("");
  const [checked, setChecked] = useState(null);
  const chosen = target || targets[0]?.value || "";
  const has = name => !(android.missing || []).some(item => item.id === name);
  const running = jobs.some(job => job.status === "running");
  return (
    <section className="nx-ms-part" aria-label="Android">
      {android.ready ? <p>{built ? <>Built {when(last.finishedAt)}.</> : "Ready to build the .apk."}</p>
        : <p>This PC needs Android's build tools first, about {android.totalMissing || "500 MB"}. Installing Android Studio brings them all; this page notices when they are here.</p>}
      {built ? <CopyPath path={last.artifactPath} /> : null}
      {built && targets.length ? (
        <div className="nx-ms-row">
          <select className="nx-input nx-ms-select" value={chosen} onChange={event => setTarget(event.target.value)} aria-label="Install on">
            {targets.map(row => <option key={row.value} value={row.value}>{row.label}</option>)}
          </select>
          <Button variant="primary" disabled={busy || running} onClick={() => onInstall(chosen)}>Install</Button>
        </div>
      ) : null}
      {built && !targets.length ? <p className="nx-ms-copy">To install it, plug in a phone with USB debugging on.</p> : null}
      {askShell ? (
        <div className="nx-ms-confirm">
          <span>This app has no Android shell yet. Add one with Capacitor (about 25 MB), then build?</span>
          <Button variant="outline" onClick={() => onShell(true)}>Add and build</Button>
          <Button onClick={() => onShell(false)}>Not now</Button>
        </div>
      ) : android.ready && !running ? (
        <div className="nx-ms-row">
          <Button variant={built && targets.length ? "outline" : "primary"} icon={Hammer} disabled={busy} onClick={onBuild}>{built ? "Build again" : "Build the .apk"}</Button>
          {built ? <Button disabled={busy} onClick={async () => setChecked({ ...(await onVerify()), of: last.artifactSha256 })}>Check it</Button> : null}
        </div>
      ) : null}
      {checked && checked.of === last?.artifactSha256 ? <ApkCheck result={checked} /> : null}
      {jobs.slice(0, 2).map(job => <JobLine key={job.id} job={job} onStop={onStop} />)}
      <Fold label={android.ready ? "What this PC has" : "What is missing"}>
        <ul className="nx-ms-checks">
          <Check1 ok={has("jdk")} detail={android.javaVersion ? `Java ${android.javaVersion}` : ""}>Java</Check1>
          <Check1 ok={Boolean(android.sdk)} detail={android.sdk ? shortPath(android.sdk) : ""}>Android SDK</Check1>
          <Check1 ok={has("build-tools") && Boolean(android.sdk)} detail={android.buildTools?.at(-1) || ""}>Build tools</Check1>
          <Check1 ok={has("platform") && Boolean(android.sdk)} detail={android.platforms?.at(-1) || ""}>Android platform</Check1>
          <Check1 ok={android.emulatorReady} detail={android.avds?.length ? `${android.avds.length} phone${android.avds.length > 1 ? "s" : ""}` : ""}>Emulator, optional</Check1>
        </ul>
        {(android.notes || []).map(note => <p key={note} className="nx-ms-note"><Icon as={TriangleAlert} size={14} />{note}</p>)}
        <Missing items={android.missing} title={android.missing?.length ? "To build" : ""} />
        <Missing items={android.emulatorMissing} title={android.emulatorMissing?.length ? "To run an emulator" : ""} />
        {android.gradleNote ? <p className="nx-ms-copy">{android.gradleNote}</p> : null}
      </Fold>
    </section>
  );
}

/** What "Check .apk" read: the bytes against the build's receipt, the signature (apksigner) and the package (aapt2). */
function ApkCheck({ result }) {
  if (!result || result.ok === false) {
    return <p className="nx-ms-note" role="status"><Icon as={TriangleAlert} size={14} />{(result?.error ? (<ErrorNotice error={result?.error} />) : "The .apk could not be checked.")}</p>;
  }
  const schemes = Object.entries(result.signature?.schemes || {}).filter(([, on]) => on).map(([name]) => name).join(", ");
  return (
    <ul className="nx-ms-checks" role="status" aria-label="Android package check">
      <Check1 ok detail={`${Math.round((result.bytes || 0) / 1000)} kB`}>Same bytes as the build</Check1>
      <Check1 ok detail={schemes ? `scheme ${schemes}` : ""}>Signed{result.signature?.debugCertificate ? " with the debug key" : ""}</Check1>
      <Check1 ok detail={result.versionName ? `version ${result.versionName}` : ""}>Package {result.package}</Check1>
      <Check1 ok={false} detail="needs a phone or an emulator">Not installed or opened yet</Check1>
    </ul>
  );
}

// ---------------------------------------------------------- empty state

// The iPhone 16 Pro (grant_agent/neyvia_mobile_studio.py DEVICES) for the empty studio's sample.
const SAMPLE_PHONE = { id: "iphone-16-pro", platform: "ios", width: 402, height: 874, radius: 62, cutout: "island", statusBar: 54, home: "indicator",
  safe: { portrait: [62, 0, 34, 0], landscape: [0, 62, 21, 62] } };

function Start({ onCreate, onCancel, busy, error }) {
  const [parent, setParent] = useState(() => local.get("ms.parent", ""));
  const [name, setName] = useState("");
  // Kept in your own folder unless you choose another; the new app makes its own folder inside.
  useEffect(() => { if (!parent) void filesCall("list", {}).then(result => setParent(current => current || result?.places?.[0]?.path || ""), () => {}); }, [parent]);
  // The name typed here appears on the phone as you type (a sketch; the real app replaces it).
  const typed = name.trim();
  const sample = { ...SAMPLE, name: typed || SAMPLE.name, template: "checklist", brief: typed ? "Your starter app, ready to open in the phone and to build for iPhone and Android." : SAMPLE.brief };
  return (
    <div className="nx-ms-start">
      <figure className="nx-ms-start-phone" aria-label="A sketch of the app" data-content>
        <Phone device={SAMPLE_PHONE} orientation="portrait" dark scale={0.62}>
          <AppSketch spec={sample} items={typed ? [] : ["Water the tomatoes", "Repot the basil", "Order seeds"]} narrow />
        </Phone>
      </figure>
      <form onSubmit={event => { event.preventDefault(); if (parent && typed.length > 1 && !busy) { local.set("ms.parent", parent); onCreate(parent, typed); } }}>
        <strong>Start a phone app</strong>
        <label><span>What is it called?</span><input className="nx-input" value={name} onChange={event => setName(event.target.value)} placeholder="Pocket Garden" /></label>
        <div className="nx-ms-save-in"><span>Keep it in</span>
          <NxFolderPicker value={parent ? { path: parent, name: parent.split(/[\\/]/).filter(Boolean).pop() } : null} recent={[]} title="Choose where to keep it" hint="It gets its own folder inside" onChange={next => setParent(next.path)} />
        </div>
        <div className="nx-ms-row"><Button type="submit" variant="primary" icon={Plus} loading={busy} disabled={busy || !parent || typed.length < 2}>Make the app</Button>
          {onCancel ? <Button onClick={onCancel}>Cancel</Button> : null}</div>
        {error ? <p className="nx-ms-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      </form>
    </div>
  );
}

// ------------------------------------------------------------------- app

export function NxMobileStudio({ target }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState({ device: "", orientation: "portrait", dark: false, textScale: 1, keyboard: false });
  const [reloadKey, setReloadKey] = useState(0);
  const [app, setApp] = useState(null);
  const [appErrors, setAppErrors] = useState([]);
  const [lastReload, setLastReload] = useState(null);
  const [askShell, setAskShell] = useState(false);
  const [panel, setPanel] = useState(false); // "Put it on a phone" is open beside the phone
  const [platform, setPlatform] = useState(() => local.get("ms.platform", "android"));
  const [starting, setStarting] = useState(false); // making a new app while another one is open
  const [showing, setShowing] = useState("work");
  const [apps, setApps] = useState(() => local.get("ms.apps", []));
  const commenting = useCommentUi(WINDOW).mode;
  const frameRef = useRef(null);
  const [stageEl, setStageEl] = useState(null); // a state ref: the stage mounts after the start screen
  const project = status?.project?.root || "";
  const inbox = useOs(state => state.inbox);
  useTick(Boolean(lastReload), 5000);

  const refresh = useCallback(async (projectPath) => {
    try {
      const next = await mobile("status", projectPath ? { project: projectPath } : {});
      if (next?.ok === false && next.error) throw new Error(next.error);
      setStatus(next);
      setView(current => current.device ? current : { device: next.device, orientation: next.orientation, dark: next.dark, textScale: next.textScale, keyboard: next.keyboard });
      setError("");
      return next;
    } catch (failure) {
      const text = String(failure?.message || "");
      // A transport error names an internal URL; say what it means instead.
      setError(/error sending request|failed to fetch|network|connection refused|10061|timed out/i.test(text)
        ? "Neyvia on this PC didn't answer. It may still be starting."
        : text || "Mobile Studio could not read its state.");
      return null;
    }
  }, []);

  useEffect(() => { void refresh(target || undefined); }, [refresh, target]);

  // Commands from the bot side: mobile.preview (phone, rotation, dark, folder) and job updates.
  useEffect(() => {
    const mine = inbox.filter(entry => entry.app === "mobile-studio");
    if (!mine.length) return;
    os.drain("mobile-studio", mine.at(-1).seq);
    const shown = mine.filter(entry => entry.action === "mobile.preview").at(-1)?.payload;
    if (shown) {
      setView(current => ({ ...current, device: shown.device || current.device, orientation: shown.orientation || current.orientation, dark: shown.dark ?? current.dark, textScale: shown.textScale ?? current.textScale, keyboard: shown.keyboard ?? current.keyboard }));
    }
    void refresh(shown?.project || project || undefined);
  }, [inbox, refresh, project]);

  const running = (status?.jobs || []).some(job => job.status === "running");
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) void refresh(project || undefined); }, running ? 2000 : 15000);
    return () => clearInterval(timer);
  }, [refresh, project, running]);

  // The apps opened here, newest first: the list on the left.
  const opened = status?.project;
  useEffect(() => {
    if (!opened?.root) return;
    setApps(current => {
      if (current[0]?.root === opened.root && current[0]?.name === opened.name) return current;
      const next = [{ root: opened.root, name: opened.name }, ...current.filter(row => row.root !== opened.root)].slice(0, 12);
      local.set("ms.apps", next);
      return next;
    });
  }, [opened?.root, opened?.name]);

  const devices = status?.devices || [];
  const device = devices.find(row => row.id === view.device) || devices[0];
  const preview = status?.preview;

  const change = patch => {
    setView(current => {
      const next = { ...current, ...patch };
      reportAppState("mobile-studio", { ...next, project });
      return next;
    });
  };

  // The phone helper inside the page talks back: look, errors, reloads.
  useEffect(() => {
    const onMessage = event => {
      if (!frameRef.current || event.source !== frameRef.current.contentWindow || event.data?.source !== "nx-mobile") return;
      const data = event.data;
      if (data.type === "sdk-request") {
        const frame = frameRef.current;
        const routes = { state: "__neyvia/state", commit: "__neyvia/commit", identity: "identity.json" };
        const route = routes[data.operation];
        const base = new URL(frame.src, location.href);
        if (!route || base.origin !== location.origin || !base.pathname.startsWith("/api/ui/mobile-preview/")) return;
        const reply = payload => frame.contentWindow?.postMessage({ source: "nx-studio", type: "sdk-response", id: data.id, ...payload }, "*");
        void fetch(new URL(route, base), data.operation === "commit"
          ? { method: "POST", credentials: "omit", headers: { "Content-Type": "application/json", "X-Neyvia-App": "1" }, body: JSON.stringify(data.body) }
          : { credentials: "omit", cache: "no-store" })
          .then(async response => reply({ status: response.status, value: await response.json() }))
          .catch(error => reply({ status: 502, value: { ok: false, error: error.message } }));
      }
      if (data.type === "sdk-control-result") frameRef.current.__nxSdkControl = data;
      if (data.type === "ready") { setApp(data); setAppErrors([]); }
      if (data.type === "error") setAppErrors(current => [...current.slice(-2), data]);
      if (data.type === "reloaded") setLastReload({ at: Date.now(), what: data.what });
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  // Rotation changes the safe areas without reloading the app, like a phone.
  useEffect(() => {
    if (!device || !frameRef.current) return;
    frameRef.current.contentWindow?.postMessage({ source: "nx-studio", type: "safe", safe: insetsFor(device, view.orientation) }, "*");
  }, [device, view.orientation]);

  const src = useMemo(() => {
    if (!preview?.url || !device) return "";
    if (preview.mode === "expo") return preview.url;
    return `${backendBase()}${preview.url}?device=${device.id}&orientation=${view.orientation}&dark=${view.dark ? 1 : 0}&textScale=${view.textScale}&keyboard=${view.keyboard ? 1 : 0}&r=${reloadKey}`;
    // Rotation is applied live; the page reloads only for another phone (its user agent), dark mode or a reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview?.url, preview?.mode, device?.id, view.dark, view.textScale, view.keyboard, reloadKey]);
  useEffect(() => { setApp(null); }, [src]);

  const landscape = view.orientation === "landscape";
  const outer = device ? (() => {
    const se = device.home === "button";
    const w = (landscape ? device.height : device.width) + (se ? (landscape ? 144 : 28) : BEZEL * 2);
    const h = (landscape ? device.width : device.height) + (se ? (landscape ? 28 : 144) : BEZEL * 2);
    return { width: w, height: h };
  })() : { width: 400, height: 800 };
  const scale = useFit(stageEl, outer);

  const act = async (work, success) => {
    setBusy(true);
    try {
      const result = await work();
      if (result?.ok === false) {
        const missing = result.missing?.length ? ` Missing: ${result.missing.map(item => `${item.label} (${item.size})`).join(", ")}.` : "";
        os.notify({ level: result.status === "blocked" ? "warning" : "error", message: (result.error || "That didn't work.") + missing });
      } else if (success) os.notify({ level: "info", message: success });
      await refresh(project || undefined);
      return result;
    } catch (failure) {
      os.notify({ level: "error", message: failure?.message || "That didn't work." });
      return null;
    } finally { setBusy(false); }
  };

  const openFolder = async path => {
    setStarting(false); setShowing("work");
    const result = await act(() => mobileApproved("preview", { project: path }));
    if (result?.ok !== false) { setApp(null); await refresh(path); }
  };
  const stopJob = job => act(() => mobileApproved("stop", { job: job.id, project }), "Stopped");
  // The job line under the card follows the build from here, with its Stop.
  const built = what => `${what} build started`;
  const create = async (parent, name) => {
    const result = await act(() => mobileApproved("create", { path: parent, name }), `Created ${name}`);
    if (result?.created) { setStarting(false); await refresh(result.created); }
  };

  if (!status && !error) return <PaneLoading what="Mobile Studio" shape="frame" onRetry={() => void refresh(target || undefined)} />;
  if (!status) return <Empty icon={TriangleAlert} title="Mobile Studio can't reach this PC" line={<ErrorNotice error={error} />} action={<Button variant="outline" onClick={() => void refresh(target || undefined)}>Try again</Button>} />;

  const info = status.project;
  const making = !info || starting;
  const absolute = src && preview?.mode === "static" ? new URL(src, window.location.href).href : src;
  const ready = Object.entries({ ios: "iPhone build", android: "Android build", macos: "Mac build", ipados: "iPad build" }).filter(([id]) => status.builds?.[id]?.status === "completed");
  const openPanel = value => { if (value) { setPlatform(value); local.set("ms.platform", value); } setPanel(true); setShowing("work"); };
  const build = (id, args = {}) => act(() => mobileApproved("build", { platform: id, project, ...args }), built(id === "ios" ? "iPhone" : "Android"));
  const phoneMenu = devices.flatMap((row, index) => [index && (devices[index - 1].platform === "ios" || devices[index - 1].platform === "android") && devices[index - 1].platform !== row.platform ? "-" : null,
    { id: row.id, label: row.name, checked: row.id === device?.id, onSelect: () => { change({ device: row.id }); setApp(null); } }]);

  return (
    <AppFrame className={`nx-ms${panel && !making ? " has-form" : ""}`} label="Mobile Studio" showing={making ? "work" : showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show your apps" listLabel="Your apps"
      find={<NxFolderPicker value={null} recent={apps.map(row => ({ path: row.root, name: row.name }))} placeholder="Open an app's folder" title="Open an app's folder" hint="Web, Capacitor or Expo" onChange={next => openFolder(next.path)} />}
      title={making ? "" : info.name} titleHint={info?.root}
      status={making ? null : lastReload ? `updated ${when(lastReload.at)}` : preview?.hotReload === "on" ? "follows every save" : preview?.hotReload || null}
      tools={making || !device ? null : <>
        {commenting ? <IconButton icon={Play} label="Play the app" className="nx-cm-ui" onClick={() => { setCommentUi(WINDOW, { mode: false, active: null, draft: null }); frameRef.current?.focus(); }} /> : null}
        <Menu text={device.name} label="Which phone" icon={Smartphone} items={phoneMenu} />
        <IconButton icon={RotateCwSquare} label={landscape ? "Turn upright" : "Turn sideways"} active={landscape} onClick={() => change({ orientation: landscape ? "portrait" : "landscape" })} />
        {src ? <IconButton icon={RefreshCw} label="Reload the app" onClick={() => { setApp(null); setReloadKey(key => key + 1); }} /> : null}
      </>}
      action={making || panel ? null : <Button variant="primary" icon={Smartphone} onClick={() => openPanel()}>Put it on a phone</Button>}
      menu={making ? null : <Menu label="More for this app" items={[
        { id: "dark", label: "Phone in dark mode", icon: Moon, checked: Boolean(view.dark), onSelect: () => change({ dark: !view.dark }) },
        { id: "keys", label: "Keyboard open", icon: Keyboard, checked: Boolean(view.keyboard), onSelect: () => change({ keyboard: !view.keyboard }) },
        ...[[1, "Text at normal size"], [1.25, "Text a little larger"], [1.5, "Text half again larger"], [2, "Text at double size"]].map(([value, label]) => ({ id: `t${value}`, label, icon: Type, checked: Number(view.textScale) === value, onSelect: () => change({ textScale: value }) })),
        "-",
        absolute && { id: "tab", label: "Open in a browser tab", icon: ExternalLink, onSelect: () => void openPageTab(absolute) },
        { id: "folder", label: "Show its folder in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", info.root) },
        { id: "path", label: "Copy its folder path", icon: Copy, onSelect: () => navigator.clipboard?.writeText(info.root) },
        info.iosBundleId && { id: "id", label: "Copy its app ID", note: info.iosBundleId, icon: Copy, onSelect: () => navigator.clipboard?.writeText(info.iosBundleId) },
      ]} />}
      list={apps.length ? <>
        <Section title="Your apps" action={<Button icon={Plus} onClick={() => { setStarting(true); setPanel(false); }}>New</Button>}>
          {apps.map(row => <Row key={row.root} title={row.name || shortPath(row.root)} line={shortPath(row.root)} current={!making && row.root === info?.root} onOpen={() => void openFolder(row.root)} />)}
        </Section>
        {ready.length && !making ? <Section title="Built">
          {ready.map(([id, label]) => <Row key={id} title={label} line={when(status.builds[id].finishedAt)} onOpen={() => openPanel(id === "macos" || id === "ipados" ? "apple" : id)} />)}
        </Section> : null}
      </> : null}>
      {making ? <Start onCreate={create} onCancel={info ? () => setStarting(false) : null} busy={busy} error={error} /> : (
        <div className="nx-ms-desk">
          <div className="nx-ms-main">
            <div className="nx-ms-stage nx-app-plate" ref={setStageEl}>
              {device ? <Phone device={device} orientation={view.orientation} dark={view.dark} keyboard={view.keyboard} src={src} frameRef={frameRef} app={app} scale={scale}
                sandbox={preview?.mode === "expo" ? "allow-scripts allow-same-origin allow-forms allow-modals allow-popups" : "allow-scripts allow-forms allow-modals allow-popups allow-downloads"} /> : null}
              {!src ? (
                <div className="nx-ms-nopreview">
                  <p>{preview?.note || "Nothing to show yet."}</p>
                  {preview?.canStartExpo ? <Button variant="outline" disabled={busy} onClick={() => act(() => mobileApproved("preview", { startExpo: true }), "Starting the Expo preview")}>Start Expo preview</Button> : null}
                </div>
              ) : null}
            </div>
            {appErrors.length ? <div className="nx-ms-apperror" role="status"><Icon as={TriangleAlert} size={14} /><span>{appErrors.at(-1).message}</span>{appErrors.at(-1).where ? <code>{appErrors.at(-1).where}</code> : null}</div> : null}
          </div>
          {panel ? (
            <aside className="nx-ms-side nx-scroll" aria-label="Put it on a phone" onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setPanel(false); } }}>
              <header><strong>Put it on a phone</strong><CloseButton label="Close this form" onClick={() => setPanel(false)} /></header>
              <Segmented label="Which kind" value={platform} onChange={value => { setPlatform(value); local.set("ms.platform", value); }} options={[{ value: "android", label: "Android" }, { value: "ios", label: "iPhone" }, { value: "apple", label: "Other Apple" }]} />
              {platform !== "android" && !info.iosBundleId ? <p className="nx-ms-note"><Icon as={TriangleAlert} size={14} />It needs an app ID first: ios.bundleIdentifier in app.json.</p> : null}
              {platform === "ios" ? <IosPart status={status} busy={busy} onBuild={() => build("ios")} onSetup={() => act(() => mobileApproved("setup", { part: "ios-compiler", project }), "Downloading the iPhone compiler")} onStop={stopJob} />
                : platform === "apple" ? <AppleTargets status={status} busy={busy} onAction={(action, args) => act(() => mobileApproved(action, args))} onStop={stopJob} />
                  : <AndroidPart status={status} busy={busy} askShell={askShell}
                    onShell={yes => { setAskShell(false); if (yes) void build("android", { addShell: true }); }}
                    onBuild={async () => { const result = await build("android"); setAskShell(Boolean(result?.needsShell)); }}
                    onVerify={() => act(() => mobileApproved("verify", { platform: "android", project }))}
                    onStop={stopJob}
                    onInstall={value => act(() => mobileApproved("install", value.startsWith("avd:") ? { target: "emulator", avd: value.slice(4), project } : { target: value, project }), "Installing")} />}
            </aside>
          ) : null}
        </div>
      )}
    </AppFrame>
  );
}
