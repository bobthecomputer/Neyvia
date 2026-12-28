import { useState } from "react";

import { Section } from "./NxPage.jsx";
import { Pick, Setting, SettingError, SettingLink, SettingMore } from "./NxSettingsKit.jsx";
import { UpdateSettings } from "./NxUpdate.jsx";
import { NxLicences } from "./NxLicences.jsx";
import { AppCheck } from "./NxRuntime.jsx";
import { MARKS_NOTICE } from "./nxLegal.js";
import { keys } from "./nxMachine.js";
import { os, useOs } from "./nxOsStore.js";
import { explainSettingsError, reenterSetup, saveSettings } from "./nxSettingsApi.js";

// Updates and help: which version runs, the ways to learn it, and who made what.

function ToolUpdates() {
  const policy = useOs(state => state.prefs?.settings?.toolAutoUpdate || "allow");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const change = async next => {
    setBusy(true); setError("");
    try { await saveSettings({ toolAutoUpdate: next }); }
    catch (failure) { setError(explainSettingsError(failure).message); }
    finally { setBusy(false); }
  };
  return (
    <Setting id="nx-set-sec-tools" title="Update command-line tools" line="The agents' own programs and the ones you installed for this PC." aria-busy={busy} below={error ? <SettingError error={error} /> : null}>
      <Pick label="Global CLI updates" value={policy} disabled={busy} onChange={next => void change(next)} options={[{ value: "allow", label: "On their own" }, { value: "ask", label: "Ask me first" }, { value: "off", label: "Never" }]} />
    </Setting>
  );
}

function Learn() {
  const [state, setState] = useState({ busy: false, error: "" });
  const setup = useOs(s => s.prefs?.setup);
  const reenter = async () => {
    setState({ busy: true, error: "" });
    try { await reenterSetup(); setState({ busy: false, error: "" }); }
    catch (failure) { setState({ busy: false, error: explainSettingsError(failure).message }); }
  };
  const again = setup?.requestedAt ? `. Last opened ${new Date(setup.requestedAt).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}` : "";
  return (
    <Section id="nx-set-sec-setup" title="Learn your way around">
      <SettingLink title="File starters" line="A packing list, a birthday card or a week of dinners." onOpen={() => os.openOnboarding("done", "starters")} />
      <SettingLink title="Interactive guide" line="Plan a weekend in five swipes." onOpen={() => os.openGuide()} />
      <SettingLink title="Setup" line={`Sign-ins and downloads again. What you have stays${again}.`} value={state.busy ? "Opening…" : ""} onOpen={() => void reenter()} />
      <SettingLink title="Keyboard shortcuts and voice commands" value={<kbd className="nx-kbd">{keys("Ctrl /")}</kbd>} onOpen={() => os.setHelp(true)} />
      <SettingMore title="Feature tours" eager>
        <SettingLink title="What only Neyvia does" line="A few minutes of the parts other apps don't have." onOpen={() => os.openOnboarding("unique", "unique")} />
        <SettingLink title="Every feature, one by one" onOpen={() => os.openOnboarding("tour", "tour")} />
      </SettingMore>
      <SettingError error={state.error} />
    </Section>
  );
}

export function HelpGroup() {
  return (
    <>
      <UpdateSettings />
      <Learn />
      <Section title="This screen and the programs under it">
        <ToolUpdates />
        <AppCheck />
        <SettingMore id="nx-set-sec-this-screen" title="Controls on this screen" line="This device's name, game controllers, voice commands and screen readers." eager><div className="nx-set-devices-home" /></SettingMore>
      </Section>
      <Section id="nx-set-sec-about" title="About">
        <p className="nx-set-about">{MARKS_NOTICE}</p>
        <p className="nx-set-about">Some small details are inspired by <a href="https://rareui.com" target="_blank" rel="noreferrer">Rare UI</a> and NumberFlow.</p>
        <SettingMore title="Licences" line="Of the fonts and libraries Neyvia includes."><NxLicences /></SettingMore>
      </Section>
    </>
  );
}
