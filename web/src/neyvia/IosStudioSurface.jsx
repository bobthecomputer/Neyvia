import { useEffect, useState } from "react";
import { ArrowLeft, Copy, MessageSquare, Play, Plus, RefreshCw, Square } from "lucide-react";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Loading, Problem } from "./next/NxDesk.jsx";
import { Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { examplePath, pcSystem } from "./next/nxMachine.js";
import { Button, IconButton } from "./next/nxPrimitives.jsx";
import { when } from "./next/nxWhen.js";
import { NeyviaDevicePreview } from "./NeyviaDevicePreview.jsx";

const PROJECT_ROOT_KEY = "neyvia.iosStudio.projectRoot";

function cleanText(value) {
  return String(value || "").trim();
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

function resolvedPreviewUrl(rawUrl) {
  if (!rawUrl || typeof window === "undefined") return rawUrl || "";
  try {
    const url = new URL(rawUrl);
    if (["127.0.0.1", "localhost"].includes(url.hostname) && !["127.0.0.1", "localhost"].includes(window.location.hostname)) {
      url.hostname = window.location.hostname;
      url.protocol = window.location.protocol;
    }
    return url.toString();
  } catch {
    return rawUrl;
  }
}

// The computer's own names for what a build needs, said the way a person would.
const CHECKS = {
  project: "The app's folder", node: "Node, which runs the preview", bundle: "The app's id", "windows-native": "Build tools on this PC",
  builder: "A Mac to build on", signing: "Your Apple team",
};
// What the chosen build cannot go without, though the PC calls it optional because another build does.
const NEEDED = { builder: "Write its address once, under Your Mac.", signing: "Write it once, under Your Mac." };
const STANDS = { ready: "ready", blocked: "missing", missing: "not checked", optional: "optional" };
const BUILDS = {
  "windows-native": { title: "On this PC", line: "A test package. An iPhone or the App Store will not take it as it is." },
  simulator: { title: "For the iPhone simulator", line: "Made on your Mac. No Apple membership needed." },
  development: { title: "For your own iPhone", line: "Made and signed on your Mac." },
  "app-store": { title: "For TestFlight and the App Store", line: "Made and signed on your Mac." },
};
const buildName = mode => BUILDS[mode]?.title || String(mode || "");
/** The folder an app gets when nobody names one, as the PC makes it from the app's name. */
const ownFolder = name => `apps/${cleanText(name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48) || "pocket-atlas"}`;

export function IosStudioSurface({ callBackend, currentProjectLabel, onRequestAction, onSetSurface, workspaceRoot = "" }) {
  const [connectedPreviewUrl, setConnectedPreviewUrl] = useState('');
  const [projectRoot, setProjectRoot] = useState(() => {
    if (typeof window === "undefined") return workspaceRoot;
    return window.localStorage?.getItem(PROJECT_ROOT_KEY) || workspaceRoot;
  });
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const onMac = pcSystem() === "mac"; // the build tools for this PC are Windows programs
  const [buildMode, setBuildMode] = useState(onMac ? "simulator" : "windows-native");
  const [page, setPageNow] = useState("preview");
  const [showing, setShowing] = useState("work");
  const setPage = id => { setPageNow(id); setShowing("work"); };
  const [createForm, setCreateForm] = useState({
    name: "",
    directory: "",
    bundleIdentifier: "",
  });
  const [builderForm, setBuilderForm] = useState({
    label: "My Mac",
    host: "",
    user: "",
    port: "22",
    remoteRoot: "~/NeyviaBuilds",
    identityFile: "",
    appleTeamId: "",
    knownHostsPolicy: "accept-new",
  });
  const [windowsForm, setWindowsForm] = useState({
    engine: "auto",
    distro: "default",
    minimumIos: "16.0",
    identityFile: "",
    certificateFile: "",
    provisioningProfile: "",
  });

  useEffect(() => {
    if (!projectRoot && workspaceRoot) setProjectRoot(workspaceRoot);
  }, [projectRoot, workspaceRoot]);

  useEffect(() => {
    if (typeof window !== "undefined" && projectRoot) {
      window.localStorage?.setItem(PROJECT_ROOT_KEY, projectRoot);
    }
  }, [projectRoot]);

  const refresh = async ({ silent = false } = {}) => {
    const root = cleanText(projectRoot);
    if (!root || typeof callBackend !== "function") return;
    if (!silent) setLoading(true);
    setError("");
    try {
      const next = await callBackend("get_ios_studio_status_command", { root }, { throwOnError: true });
      setStatus(next);
      const builder = next?.builder || {};
      setBuilderForm(current => ({
        ...current,
        label: builder.label || current.label,
        host: builder.host || "",
        user: builder.user || "",
        port: String(builder.port || 22),
        remoteRoot: builder.remoteRoot || "~/NeyviaBuilds",
        identityFile: builder.identityFile || "",
        appleTeamId: builder.appleTeamId || "",
        knownHostsPolicy: builder.knownHostsPolicy || "accept-new",
      }));
      const localConfig = next?.windowsToolchain?.config || {};
      setWindowsForm(current => ({
        ...current,
        engine: localConfig.engine || next?.windowsToolchain?.engine || current.engine,
        distro: localConfig.distro || next?.windowsToolchain?.distro || current.distro,
        minimumIos: localConfig.minimumIos || next?.windowsToolchain?.minimumIos || current.minimumIos,
        identityFile: localConfig.identityFile || "",
        certificateFile: localConfig.certificateFile || "",
        provisioningProfile: localConfig.provisioningProfile || "",
      }));
    } catch (caught) {
      setStatus(null);
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
    // projectRoot is the selected app boundary; backend function identity is intentionally ignored.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectRoot]);

  const runAction = async (action, task) => {
    setBusyAction(action);
    setError("");
    setNotice("");
    try {
      const result = await task();
      return result;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      return null;
    } finally {
      setBusyAction("");
    }
  };

  const createApp = async event => {
    event.preventDefault();
    const root = cleanText(workspaceRoot); // none: Neyvia's own folder, where App Factory keeps its apps too
    const result = await runAction("create", async () => {
      // Without Node the PC would write half an app and then stop, so that is asked before anything is written.
      const before = await callBackend("get_ios_studio_status_command", { root }, { throwOnError: true });
      if (before?.checks?.some(item => item.id === "node" && item.state === "blocked")) throw new Error("No such file or directory: 'npm'");
      return callBackend(
        "create_ios_app_command",
        {
          root,
          name: cleanText(createForm.name),
          directory: cleanText(createForm.directory),
          bundleIdentifier: cleanText(createForm.bundleIdentifier),
          installDependencies: true,
        },
        { throwOnError: true },
      );
    });
    if (result?.projectRoot) {
      setNotice(`${result.appName || "The app"} is ready.`);
      setProjectRoot(result.projectRoot);
      setStatus(result.status || null);
      setPage("preview");
    }
  };

  const saveAndVerifyBuilder = async event => {
    event.preventDefault();
    const result = await runAction("builder", async () => {
      await callBackend(
        "save_ios_builder_command",
        {
          root: projectRoot,
          ...builderForm,
          port: Number(builderForm.port || 22),
        },
        { throwOnError: true },
      );
      return callBackend("probe_ios_builder_command", { root: projectRoot }, { throwOnError: true });
    });
    if (result) {
      const probeReady = Boolean(result?.probe?.ready);
      setNotice(probeReady ? "Your Mac answered and Xcode is ready." : result?.probe?.summary || "Your Mac did not answer.");
      await refresh({ silent: true });
    }
  };

  const installWindowsCompiler = async () => {
    const result = await runAction("windows-setup", () =>
      callBackend(
        "install_windows_ios_toolchain_command",
        { root: projectRoot, engine: windowsForm.engine, distro: windowsForm.distro },
        { throwOnError: true },
      ),
    );
    if (result) {
      setNotice("The build tools are installed.");
      await refresh({ silent: true });
    }
  };

  const saveWindowsCompiler = async event => {
    event.preventDefault();
    const result = await runAction("windows-save", () =>
      callBackend(
        "save_windows_ios_config_command",
        { root: projectRoot, ...windowsForm },
        { throwOnError: true },
      ),
    );
    if (result) {
      setNotice("Saved. No password is kept.");
      await refresh({ silent: true });
    }
  };

  const togglePreview = async () => {
    const running = Boolean(status?.preview?.running);
    const command = running ? "stop_ios_preview_command" : "start_ios_preview_command";
    const result = await runAction("preview", () =>
      callBackend(
        command,
        running ? { root: projectRoot } : { root: projectRoot, port: 19006, installDependencies: true },
        { throwOnError: true },
      ),
    );
    if (result) {
      setNotice(running ? "Stopped." : "Starting. The first time takes a minute.");
      await refresh({ silent: true });
    }
  };

  const startBuild = async () => {
    const result = await runAction("build", () =>
      callBackend(
        "start_ios_build_command",
        { root: projectRoot, mode: buildMode, timeoutSeconds: 3600 },
        { throwOnError: true },
      ),
    );
    if (result) {
      if (result.status === "completed") setNotice("The build is ready.");
      else setError(result.error || "The build stopped. Its line below says why.");
      setPage("build");
      await refresh({ silent: true });
    }
  };

  const selectedMode = status?.buildModes?.find(item => item.id === buildMode) || null;
  const previewUrl = resolvedPreviewUrl(status?.preview?.url);
  const project = status?.project || {};
  const builder = status?.builder || {};
  const builderProbe = builder.lastProbe || {};
  const windowsToolchain = status?.windowsToolchain || {};
  const history = Array.isArray(status?.history) ? status.history : [];
  const copyValue = async value => {
    if (!value || typeof navigator === "undefined" || !navigator.clipboard) return;
    await navigator.clipboard.writeText(value);
    setNotice("Copied.");
  };

  const openAgent = () => {
    onRequestAction?.("ios-studio:open-agent", {
      projectRoot,
      appName: project.appName,
      bundleIdentifier: project.bundleIdentifier,
      framework: project.framework,
    });
  };

  const running = Boolean(status?.preview?.running);
  const working = Boolean(busyAction);
  const mode = BUILDS[buildMode] || {};
  const missing = (status?.checks || []).filter(item => item.state === "blocked");
  const needs = buildMode === "windows-native" ? missing
    : (status?.checks || []).filter(item => item.state !== "ready" && item.id !== "windows-native" && !(item.id === "signing" && buildMode === "simulator"))
      .map(item => item.state === "optional" && NEEDED[item.id] ? { ...item, state: "blocked", detail: NEEDED[item.id] } : item);
  const modes = (status?.buildModes || []).filter(item => !onMac || item.id !== "windows-native");
  const setWindows = (key, value) => setWindowsForm(current => ({ ...current, [key]: value }));
  const setMac = (key, value) => setBuilderForm(current => ({ ...current, [key]: value }));
  const field = (form, set, key, label, hint = "", extra = {}) => (
    <label className="nx-desk-field" key={key}><span>{label}</span><input className="nx-input" onChange={event => set(key, event.target.value)} value={form[key]} {...extra} />{hint ? <small>{hint}</small> : null}</label>
  );

  const PAGES = project.recognized ? [
    { id: "preview", title: "Try it", line: running ? "Running on this PC" : "Not running" },
    { id: "build", title: "Build it", line: history[0] ? `${history[0].status === "completed" ? "Last built" : "Last try stopped"} ${when(history[0].updatedAt)}` : "Not built yet" },
    ...(onMac ? [] : [{ id: "pc", title: "Build tools on this PC", line: windowsToolchain.ready ? "Ready" : "Not installed" }]),
    { id: "mac", title: "Your Mac", line: builderProbe.ready ? "Ready" : builder.host ? "Not checked" : "Needed for a real iPhone" },
  ] : [];
  const open = project.recognized ? PAGES.find(row => row.id === page)?.id || (page === "new" ? "new" : "preview") : "new";
  const title = open === "new" ? "New iPhone app" : PAGES.find(row => row.id === open)?.title;
  const actions = {
    preview: !status?.readiness?.windowsPreview ? null : running
      ? <Button variant="outline" icon={Square} loading={busyAction === "preview"} disabled={working} onClick={() => void togglePreview()}>Stop it</Button>
      : <Button variant="primary" icon={Play} loading={busyAction === "preview"} disabled={working} onClick={() => void togglePreview()}>Start it</Button>,
    build: <Button variant="primary" loading={busyAction === "build"} disabled={working || !selectedMode?.ready} onClick={() => void startBuild()}>Build it</Button>,
    pc: windowsToolchain.ready ? <Button type="submit" form="nx-ios-pc" variant="primary" loading={busyAction === "windows-save"} disabled={working}>Save</Button>
      : <Button variant="primary" loading={busyAction === "windows-setup"} disabled={working} onClick={() => void installWindowsCompiler()}>Install them</Button>,
    mac: <Button type="submit" form="nx-ios-mac" variant="primary" loading={busyAction === "builder"} disabled={working}>Save and check it</Button>,
    new: <Button type="submit" form="nx-ios-new" variant="primary" loading={busyAction === "create"} disabled={working}>Make the app</Button>,
  };
  const menu = [
    project.recognized ? { id: "chat", label: "Change it with a chat", icon: MessageSquare, onSelect: openAgent } : null,
    project.recognized && open !== "new" ? { id: "new", label: "New app", icon: Plus, onSelect: () => setPage("new") } : null,
    { id: "refresh", label: "Read it again", icon: RefreshCw, disabled: loading || !projectRoot, onSelect: () => void refresh() },
    status?.preview?.logPath ? { id: "log", label: "Copy where the preview's log is", icon: Copy, onSelect: () => void copyValue(status.preview.logPath) } : null,
    onSetSurface ? "-" : null,
    onSetSurface ? { id: "factory", label: "Back to App Factory", icon: ArrowLeft, onSelect: () => onSetSurface("app-factory") } : null,
  ];
  const list = PAGES.length ? <Section title={project.appName || "This app"}>{PAGES.map(row => <Row key={row.id} title={row.title} line={row.line} current={row.id === open} onOpen={() => setPage(row.id)} />)}</Section> : null;
  const folder = (
    <label className="nx-desk-field"><span>Folder of the app</span>
      <input className="nx-input" onChange={event => setProjectRoot(event.target.value)} placeholder={examplePath("Projects/pocket-atlas")} spellCheck={false} value={projectRoot} />
      <small>Open another iPhone app by its folder</small></label>
  );

  return (
    <AppFrame label="iOS Studio" actionOn="work" data-ios-studio-surface="true" list={list} listLabel="Parts of the app" title={loading ? "" : title} status={notice || null} action={loading ? null : actions[open]} menu={<Menu items={menu} />}
      showing={showing} onBack={() => setShowing("list")}>
      <div className="nx-desk-page">
        <Problem text={error} />
        {loading ? <Loading what="the app" /> : null}

        {!loading && open === "new" ? <div className="nx-ios-new"><div className="nx-desk-group">
          <form className="nx-desk-form" id="nx-ios-new" onSubmit={createApp}>
            {field(createForm, (key, value) => setCreateForm(current => ({ ...current, [key]: value })), "name", "Name", "What people see under its icon", { required: true, placeholder: "Pocket Atlas" })}
            {field(createForm, (key, value) => setCreateForm(current => ({ ...current, [key]: value })), "directory", "Folder", `Inside ${workspaceRoot ? currentProjectLabel || "the folder this chat works in" : "Neyvia's own folder"}. Leave it empty and it is named after the app`, { placeholder: ownFolder(createForm.name) })}
            {field(createForm, (key, value) => setCreateForm(current => ({ ...current, [key]: value })), "bundleIdentifier", "Its id at Apple", "Choose with care: Apple never lets you change it", { required: true, placeholder: "com.yourname.pocketatlas" })}
          </form>
          <Fold label="Open one you already have"><div className="nx-desk-form">{folder}</div></Fold>
        </div>
          <NeyviaDevicePreview appName={createForm.name || "Your app"} url={connectedPreviewUrl} running={Boolean(connectedPreviewUrl)} onOpenUrl={setConnectedPreviewUrl} />
        </div> : null}

        {!loading && open === "preview" ? (
          <NeyviaDevicePreview appName={project.appName || "Your app"} url={connectedPreviewUrl || previewUrl} running={Boolean(connectedPreviewUrl || running)} onOpenUrl={setConnectedPreviewUrl} starting={busyAction === "preview"} />
        ) : null}

        {open === "preview" ? <p className="nx-desk-muted" data-ios-capability-truth="true">This is the app's web version. The real iPhone version is built on a Mac.</p> : null}

        {open === "build" ? <>
          <form className="nx-desk-form" onSubmit={event => event.preventDefault()}>
            <label className="nx-desk-field"><span>Where it should run</span>
              <select className="nx-input" onChange={event => setBuildMode(event.target.value)} value={buildMode}>
                {modes.map(item => <option key={item.id} value={item.id}>{buildName(item.id)}{item.ready ? "" : " (not ready)"}</option>)}
              </select><small>{mode.line || selectedMode?.detail}</small></label>
          </form>
          {selectedMode?.ready ? null : <Section title="What it still needs">
            {needs.map(item => (
              <Row key={item.id} title={CHECKS[item.id] || item.label} line={item.detail} meta={STANDS[item.state] || item.state} tone={item.state === "blocked" ? "needs" : ""}
                onOpen={item.id === "windows-native" ? () => setPage("pc") : ["builder", "signing"].includes(item.id) ? () => setPage("mac") : undefined} />))}
          </Section>}
          {history.length ? <Section title="Builds" count={history.length}>
            {history.map(item => <Row key={item.jobId} title={buildName(item.mode)} where={when(item.updatedAt)} line={item.error || [formatBytes(item.artifactBytes), item.signatureKind || (item.target ? "not signed" : "")].filter(Boolean).join(", ")}
              meta={item.status === "completed" ? null : item.status === "failed" ? "stopped" : item.status} tone={item.status === "failed" ? "error" : item.status === "completed" ? "" : "running"}
              actions={item.artifactPath ? <IconButton icon={Copy} label="Copy where it is" onClick={() => void copyValue(item.artifactPath)} /> : null} />)}
          </Section> : null}
          <Fold label="The app">
            <Facts rows={[["Made with", project.framework === "expo" ? `Expo ${project.expoVersion || ""}`.trim() : "React Native"], ["Its id at Apple", project.bundleIdentifier || "none yet"],
              ...(status?.checks || []).filter(item => item.state === "ready").map(item => [CHECKS[item.id] || item.label, "ready"])]} />
            <div className="nx-desk-form">{folder}</div>
          </Fold>
        </> : null}

        {open === "pc" ? <form className="nx-desk-form" id="nx-ios-pc" onSubmit={saveWindowsCompiler}>
          <p className="nx-desk-copy">These make a test package here. A package for a real iPhone or the App Store is made on a Mac.</p>
          {windowsToolchain.ready ? null : <p className="nx-desk-muted">{windowsToolchain.summary}</p>}
          <Fold label="How they run" open={windowsToolchain.ready}>
            <label className="nx-desk-field"><span>Run them in</span>
              <select className="nx-input" onChange={event => setWindows("engine", event.target.value)} value={windowsForm.engine}>
                <option value="auto">Windows, or Linux on Windows if that fails</option>
                <option value="win32">Windows only</option>
                <option value="wsl2">Linux on Windows</option>
              </select></label>
            {windowsForm.engine === "win32" ? null : field(windowsForm, setWindows, "distro", "Which Linux")}
            {field(windowsForm, setWindows, "minimumIos", "Oldest iOS it should run on")}
          </Fold>
          <Fold label="Signing, only for a real iPhone">
            {field(windowsForm, setWindows, "identityFile", "Your key file (optional)")}
            {field(windowsForm, setWindows, "certificateFile", "Certificate file (optional)", "Not needed when the key file holds it")}
            {field(windowsForm, setWindows, "provisioningProfile", "Provisioning profile (optional)")}
            <p className="nx-desk-muted">The password for the key is read from NEYVIA_IOS_SIGNING_PASSWORD and never saved.</p>
          </Fold>
          <Facts rows={[["Compiler", windowsToolchain.tools?.clangVersion], ["Running in", windowsToolchain.ready ? (windowsToolchain.nativeProcess ? "Windows" : `Linux, ${windowsToolchain.distro}`) : ""]]} />
        </form> : null}

        {open === "mac" ? <form className="nx-desk-form" id="nx-ios-mac" onSubmit={saveAndVerifyBuilder}>
          <p className="nx-desk-copy">A Mac with Xcode builds the real app. Your Apple keys stay on the Mac.</p>
          {field(builderForm, setMac, "host", "Its address", "", { required: true, placeholder: "my-mac.tailnet.ts.net" })}
          {field(builderForm, setMac, "user", "Your user name there", "", { required: true })}
          {field(builderForm, setMac, "appleTeamId", "Apple team (optional)", "Needed for a real iPhone and the App Store", { maxLength: 10, onChange: event => setMac("appleTeamId", event.target.value.toUpperCase()) })}
          <Fold label="More about the connection">
            {field(builderForm, setMac, "label", "Name")}
            {field(builderForm, setMac, "port", "Port", "", { type: "number", min: 1, max: 65535 })}
            {field(builderForm, setMac, "remoteRoot", "Folder it builds in")}
            {field(builderForm, setMac, "identityFile", "Key file (optional)", "Without one, the keys this PC already holds are used")}
          </Fold>
          {builder.lastProbeAt ? <p className="nx-desk-muted">Checked {when(builder.lastProbeAt)}. {builderProbe.summary}</p> : null}
        </form> : null}
      </div>
    </AppFrame>
  );
}
