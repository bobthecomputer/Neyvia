import { useEffect, useState } from "react";
import { Section } from "./NxPage.jsx";
import { Button } from "./nxPrimitives.jsx";
import { Pick, Setting, SettingError, SettingMore } from "./NxSettingsKit.jsx";
import { SourceUpdate } from "./NxSourceUpdate.jsx";
import { ApplyUpdate } from "./NxApplyUpdate.jsx";
import { callNx, isDesktopApp } from "./nxApi.js";
import { keptFiles, namesOf } from "./nxKeptWords.js";
import { pcSystem } from "./nxMachine.js";
import { useOs } from "./nxOsStore.js";
import { explainSettingsError, saveSettings } from "./nxSettingsApi.js";

const RELEASES = "https://github.com/bobthecomputer/Neyvia/releases/latest";

/** The version that runs: changes made on this PC and a whole version to try first (only with the source here), and new releases. */
export function UpdateSettings() {
  if (import.meta.env.VITE_NEYVIA_PRIVATE_MAC) {
    // This edition deliberately ships without the public updater or a checkout.
    // Avoid mounting either settings poller, including in browser windows.
    return <Section id="nx-set-sec-updates" title="Neyvia’s version">
      <Setting title={"Neyvia Private " + import.meta.env.VITE_NEYVIA_PRIVATE_VERSION}
        line="This Mac uses private updates. Neyvia keeps your chats and local models when you switch versions." />
      <SettingMore title="Install or restore a private update">
        <p>Finish your chats, then quit Neyvia with ⌘Q. Open the private update folder in Finder.</p>
        <p>To update, double-click <strong>Install Neyvia update.command</strong>. Keep the rest of the folder together.</p>
        <p>To undo that update, quit Neyvia and double-click <strong>Restore previous Neyvia.command</strong> in the same folder.</p>
      </SettingMore>
    </Section>;
  }
  return <StandardUpdateSettings />;
}

/**
 * Does this PC have Neyvia's own source to build from? null until the service has said so. An installed copy has none:
 * its answer leaves `desktop` out (neyvia_apply.py), and the two cards that build a version here have nothing to do.
 */
function useSource() {
  const [source, setSource] = useState(null);
  useEffect(() => {
    let closed = false, timer;
    const ask = () => callNx("neyvia_update_apply_status_command")
      .then(reply => { if (!closed) setSource(Boolean(reply && "desktop" in reply)); })
      .catch(() => { if (!closed) timer = setTimeout(ask, 5000); });
    void ask();
    return () => { closed = true; clearTimeout(timer); };
  }, []);
  return source;
}

function StandardUpdateSettings() {
  const source = useSource();
  const system = pcSystem(), windows = system === "windows" || !system;
  return <Section id="nx-set-sec-updates" title="Neyvia’s version">
    {source ? <ApplyUpdate /> : null}
    {!windows ? <DownloadUpdate mac={system === "mac"} /> : isDesktopApp() ? <ReleaseUpdate />
      : source === false ? <Setting title="New versions" line="Open the Neyvia app on the PC itself to look for one." /> : null}
    {source && windows ? <SettingMore className="nx-apply-other" title="Try a whole version before switching"><SourceUpdate /></SettingMore> : null}
  </Section>;
}

/** Only the Windows app can replace itself. The address is written out, so it can also be read off or copied. */
function DownloadUpdate({ mac }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { try { await navigator.clipboard.writeText(RELEASES); setCopied(true); } catch { setCopied(false); } };
  return <Setting title="New versions" line={`Neyvia does not update itself on ${mac ? "a Mac" : "Linux"} yet. Download the new version from the release page and ${mac ? "put it in Applications in place of this one" : "install it over this one"}. Your chats and settings stay.`}
    below={<p><a href={RELEASES} target="_blank" rel="noreferrer">{RELEASES.slice(8)}</a></p>}>
    <Button variant="outline" onClick={() => void copy()}>{copied ? "Copied" : "Copy the address"}</Button>
  </Setting>;
}

// What the desktop program does with a new release (setting appAutoUpdate, src-tauri/src/app_update.rs).
const POLICY = {
  ask: "Neyvia tells you when one is ready, and you install it here.",
  allow: "They install by themselves when nothing is running and you are not using this window.",
  off: "Neyvia does not look for them. You can still check here.",
};

/** New releases in the Windows app: what it may do by itself, and one button to look now. */
function ReleaseUpdate() {
  const settings = useOs(state => state.prefs?.settings);
  const [chosen, setChosen] = useState("");   // the pick while it is being saved
  const policy = chosen || settings?.appAutoUpdate;
  const [update, setUpdate] = useState(null);
  const [busy, setBusy] = useState(false);
  const [held, setHeld] = useState(false);   // something runs that installing would stop
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const install = async () => {
    setMessage("Downloading the signed update…");
    try {
      const reply = await window.__TAURI_INTERNALS__.invoke("app_update_install", { now: held });
      if (reply?.state === "working") {
        const names = reply.onlyUnsaved ? namesOf(await keptFiles()) : "";
        setHeld(true);
        setMessage(names ? `Not saved yet: ${names}. Save first, or install anyway: Neyvia keeps what you typed.` : "Something is still running, and installing would stop it. Wait until it is done, or install anyway.");
      }
      if (reply?.state === "current") { setUpdate(null); setHeld(false); setMessage("Neyvia is up to date."); }
    } catch (failure) {
      if (!/app_update_install not found/i.test(String(failure?.message || failure))) throw failure;
      // A desktop program from before that command: its plugin installs, without looking at what runs.
      await update.downloadAndInstall(event => { if (event.event === "Finished") setMessage("Installing…"); });
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    }
  };
  const look = async () => {
    const { check } = await import("@tauri-apps/plugin-updater");
    const next = await check();
    setUpdate(next);
    setMessage(next ? `Neyvia ${next.version} is available.` : "Neyvia is up to date.");
  };
  const run = async work => {
    setBusy(true); setMessage(""); setError("");
    try { await work(); }
    catch (failure) { setMessage(""); setError(String(failure?.message || failure || "The update could not complete. Try again.")); }
    finally { setBusy(false); }
  };
  const choose = async next => {
    setError(""); setChosen(next);
    try { await saveSettings({ appAutoUpdate: next }); }
    catch (failure) { setError(explainSettingsError(failure).message); }
    finally { setChosen(""); }
  };
  // A service without the setting belongs to a program that installs a release while its window is not in use.
  const by = !settings ? "" : !policy ? "They install by themselves while you are not using this window."
    : settings.localOnly ? "“Keep everything on this PC” is on, so Neyvia does not look for them by itself." : POLICY[policy] || POLICY.ask;
  return <Setting title="New versions" line={message || `Signed releases from GitHub. ${by}`} role="status" aria-busy={busy} below={error ? <SettingError error={error} /> : null}>
    {policy ? <Pick label="New versions of Neyvia" value={policy} disabled={settings.localOnly} onChange={next => void choose(next)}
      options={[{ value: "allow", label: "On their own" }, { value: "ask", label: "Ask me first" }, { value: "off", label: "Never" }]} /> : null}
    <Button variant="outline" disabled={busy} onClick={() => void run(update ? install : look)}>{held ? "Install anyway" : update ? `Download and install ${update.version}` : "Check for a release"}</Button>
  </Setting>;
}
