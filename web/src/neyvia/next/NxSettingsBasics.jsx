import { useEffect, useState } from "react";

import { Section } from "./NxPage.jsx";
import { Segmented } from "./nxPrimitives.jsx";
import { Pick, Setting, SettingError, SettingLink, Switch } from "./NxSettingsKit.jsx";
import { NxThemePicker } from "./NxThemePicker.jsx";
import { BackgroundSetting, SunSetting, TextSizeSetting, TypefaceSetting, useLookSaver } from "./NxLook.jsx";
import { VoiceSettings } from "./NxVoiceSettings.jsx";
import { DENSITIES, THEME_LABELS, THEME_TO_SETTINGS, getOs, os, useOs } from "./nxOsStore.js";
import { useShownTheme, useSunSetting } from "./nxSun.js";
import { THEME_DAYPAIR, hasLight } from "./nxThemeRegistry.js";
import { explainSettingsError, saveSettings } from "./nxSettingsApi.js";
import { setCalmPreferences, useCalmPreferences } from "./nxCalmPreferences.js";
import { useNx } from "./nxStore.js";
import { appLabel } from "./NxSidebar.jsx";
import { useProviderOptions } from "./NxComposer.jsx";
import { ModelPicker } from "./NxModelPicker.jsx";
import { PermissionPicker } from "./NxPermissionPicker.jsx";
import { newChatApp, newChatDefaults, offeredDefaults, saveNewChatDefaults } from "./nxNewChatDefaults.js";
import { FolderSetting } from "./NxFolderSettings.jsx";
import { useGuest } from "./NxOwnerOnly.jsx";

// Basics: what most people change, each with its control in the open: the theme, what a new chat opens with and where,
// and a row to notifications. Look: text size and the rest of the look. Speech: talking to Neyvia.

/** Shown at once, then saved on the PC; a refusal puts the saved look back. */
function useSavedLook() {
  const [error, setError] = useState("");
  const change = async (apply, patch) => {
    setError("");
    apply();
    try { await saveSettings(patch); }
    catch (failure) {
      setError(explainSettingsError(failure).message);
      const prefs = getOs().prefs;
      if (prefs) os.setPrefs(prefs, { keep: { look: true } });
    }
  };
  return { error, change };
}

/** The agent and model a new chat opens with, and what it may do: the same menus as under the message box. */
function useNewChatChoice() {
  const sources = useNx(state => state.list.sources);
  const [app, setApp] = useState(newChatApp);
  const options = useProviderOptions(app, null);
  const [choice, setChoice] = useState(() => newChatDefaults(app));
  useEffect(() => { setChoice(offeredDefaults(newChatDefaults(app), options)); }, [app, options]);
  const agents = (sources || []).filter(source => (source.canStart ?? source.available) !== false);
  const shown = agents.some(source => source.app === app) ? agents : [{ app }, ...agents];
  const change = patch => { setChoice(current => ({ ...current, ...patch })); saveNewChatDefaults(app, patch); };
  const pick = next => { setApp(next); saveNewChatDefaults(next); };
  return { app, pick, shown, options, choice, change };
}

function NewChatModel() {
  const { app, pick, shown, options, choice, change } = useNewChatChoice();
  return (
    <Setting title="Model for new chats" id="nx-set-new-model">
      <Pick label="Agent for new chats" value={app} onChange={pick} options={shown.map(source => ({ value: source.app, label: source.label || appLabel(source.app) }))} />
      <ModelPicker app={app} models={options?.models || []} value={choice.model || null} effort={choice.effort || null} onChange={change} loading={!options} unavailable={options?.unavailable} />
    </Setting>
  );
}

/** What a new chat may do; it lives with the agents, and follows the agent picked for new chats in Basics. */
export function NewChatPermissions() {
  const { app, shown, options, choice, change } = useNewChatChoice();
  const modes = options?.permissionModes || [];
  const agent = shown.find(source => source.app === app)?.label || appLabel(app);
  return (
    <Section id="nx-set-sec-new-chats">
      <Setting title="What agents may do" line={`What a new ${agent} chat may do without asking`} id="nx-set-permissions">
        {modes.length ? <PermissionPicker inSettings modes={modes} value={choice.permission || null} onChange={permission => change({ permission })} />
          : <span className="nx-page-row-meta">{options ? "Set by the agent" : "Reading…"}</span>}
      </Setting>
    </Section>
  );
}

/** Follow the sun shows the picked theme's day or night twin: said here, or picking Morning in the evening seems to do nothing. */
function SunNow({ picked }) {
  const shown = useShownTheme();
  const sun = useSunSetting();
  if (shown === picked) return null;
  return <p className="nx-look-guard" role="status">Following the sun: {THEME_LABELS[shown]} until {shown === THEME_DAYPAIR[picked]?.day ? sun.sunset : sun.sunrise}. <button type="button" className="nx-link" onClick={() => window.dispatchEvent(new CustomEvent("nx:go-setting", { detail: "follow-sun" }))}>Change that</button></p>;
}

export function BasicsGroup({ onShow }) {
  const guest = useGuest(); // starts no chats and gets no notifications from this PC
  const theme = useOs(state => state.theme);
  const { error, change } = useSavedLook();
  return (
    <Section id="nx-set-sec-basics">
      <Setting title="Theme" below={<><NxThemePicker value={theme} onChange={id => void change(() => os.setTheme(id), { theme: THEME_TO_SETTINGS[id] })} /><SunNow picked={theme} /><SettingError error={error} /></>} />
      {guest ? null : <NewChatModel />}
      {guest ? null : <SettingLink title="Connections" line="Sign in to Claude, ChatGPT, Gemini and other providers" onOpen={() => onShow?.("connections")} />}
      {guest ? null : <FolderSetting />}
      {guest ? null : <SettingLink title="Notifications" line="What pops up, and what waits in the bell" onOpen={() => onShow?.("notify")} />}
    </Section>
  );
}

export function SpeechGroup() {
  return <Section id="nx-set-sec-speech"><VoiceSettings /></Section>;
}

const DENSITY_LABELS = { calm: "Just the chat", workshop: "Chat and panels", grove: "Everything" };
const GOAL_LAYOUTS = [
  { value: "follow", label: "With what is open" },
  { value: "chat", label: "Above the message box" },
  { value: "line", label: "On one line" },
];

export function FontsGroup() {
  const theme = useOs(state => state.theme);
  const density = useOs(state => state.density);
  const ambient = useOs(state => state.ambient);
  const rain = useOs(state => state.rain);
  const motion = useOs(state => state.motion);
  const lit = useOs(state => hasLight(state.theme) && state.look.background.kind === "theme"); // a background of your own covers it (nxLook.css)
  const calm = useCalmPreferences();
  const saver = useLookSaver();
  const { error, change } = useSavedLook();
  return (
    <>
      <Section id="nx-set-sec-look">
        <TextSizeSetting />
        <BackgroundSetting saver={saver} />
        <TypefaceSetting saver={saver} />
        <SunSetting saver={saver} />
        {lit ? <Setting title="Light behind the chat" line="Warms up while an agent works."><Switch label="Light behind the chat" checked={ambient} onChange={on => os.setAmbient(on)} /></Setting> : null}
        {theme === "terminal" ? <Setting title="Falling characters" line="In the margins of the Terminal theme."><Switch label="Falling characters" checked={rain} onChange={on => os.setRain(on)} /></Setting> : null}
        <Setting title="Less motion" line="Off follows this device’s own setting."><Switch label="Less motion" checked={motion === "reduce"} onChange={on => os.setMotion(on ? "reduce" : "system")} /></Setting>
        <SettingError error={saver.error} />
      </Section>
      <Section id="nx-set-sec-layout" title="Where things sit">
        <Setting title="How much shows at once"><Segmented label="Density" value={density} onChange={id => void change(() => os.setDensity(id), { density: id })} options={DENSITIES.map(id => ({ value: id, label: DENSITY_LABELS[id] || id }))} /></Setting>
        <Setting title="Goal and checklist"><Pick label="Goal and checklist layout" value={calm.goalLayout} options={GOAL_LAYOUTS} onChange={goalLayout => setCalmPreferences({ goalLayout })} /></Setting>
        <Setting title="When an agent shows its screen"><Pick label="When an agent shows its screen" value={calm.showScreen} options={[{ value: "beside", label: "Beside the chat" }, { value: "full", label: "Full screen" }]} onChange={showScreen => setCalmPreferences({ showScreen })} /></Setting>
        <Setting title="When I leave a live chat"><Pick label="When I leave a live chat" value={calm.leaveLive} options={[{ value: "mini", label: "Keep a small picture" }, { value: "close", label: "Close the picture" }]} onChange={leaveLive => setCalmPreferences({ leaveLive })} /></Setting>
        <SettingError error={error} />
      </Section>
    </>
  );
}
