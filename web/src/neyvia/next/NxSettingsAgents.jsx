import { useState } from "react";

import { Section } from "./NxPage.jsx";
import { AfterTaskSettings } from "./NxAfterTask.jsx";
import { Button } from "./nxPrimitives.jsx";
import { Pick, Setting, SettingError, SettingLink, SettingMore } from "./NxSettingsKit.jsx";
import { InitiativeSetting } from "./NxSettingsParts.jsx";
import { JudgeSettings } from "./NxJudgeSettings.jsx";
import { ModelRoutingCard } from "./NxModelRouting.jsx";
import { ToolCorrectionsCard } from "./NxToolCorrections.jsx";
import { RoutineLibrary } from "./NxWorkflow.jsx";
import { SystemPromptPanel } from "./NxSystemPromptPicker.jsx";
import { NeyviaPromptEditorDialog } from "../NeyviaPromptEditorDialog.jsx";
import { useTransparencyChoice } from "./NxSettingsInline.jsx";
import { TRANSPARENCY_CHOICES, transparencyChoice } from "./nxTransparencyModel.js";
import { openSetting } from "./nxSettingsOpen.js";
import { callNx } from "./nxApi.js";

// Agents: where they work, how much they do and show, who checks them, what they are told. Memory and the
// background work keep their own screens; a row each leads there.

function ShownSetting() {
  const { level, busy, error, change } = useTransparencyChoice();
  const shown = transparencyChoice(level);
  return (
    <Setting id="nx-set-sec-transparency" title="How much of their work you see" line={TRANSPARENCY_CHOICES.find(row => row.value === shown)?.hint} aria-busy={busy} below={error ? <SettingError error={error} /> : null}>
      <Pick label="Thinking and actions" value={shown} disabled={busy} onChange={next => void change(next)} options={TRANSPARENCY_CHOICES} />
    </Setting>
  );
}

function InstructionsSetting() {
  const [editing, setEditing] = useState(false);
  return (
    <>
      <SettingMore id="nx-set-sec-prompts" title="Instructions agents follow" line="Your saved prompts, and what each kind of agent is told.">
        <SystemPromptPanel />
        <div className="nx-set-buttons"><Button variant="outline" onClick={() => setEditing(true)}>Edit what each agent is told…</Button></div>
      </SettingMore>
      {editing ? <NeyviaPromptEditorDialog callBackend={callNx} onClose={() => { setEditing(false); window.dispatchEvent(new Event("nx:system-prompts-changed")); }} /> : null}
    </>
  );
}

export function AgentsGroup({ rows }) {
  return (
    <>
      <Section>
        <ShownSetting />
        <InstructionsSetting />
      </Section>
      <Section title="After a task">
        <AfterTaskSettings />
        <InitiativeSetting rows={rows} />
      </Section>
      <Section title="A second opinion">
        <JudgeSettings />
        <ModelRoutingCard />
        <SettingMore id="nx-set-sec-corrections" title="Mistakes agents learned from" line="Wrong tools and corrections, kept as hints you can undo."><ToolCorrectionsCard /></SettingMore>
      </Section>
      <Section title="Saved work and schedules">
        <SettingMore id="nx-set-sec-routines" title="Routines" line="See the steps you saved and manage scheduled runs.">
          <RoutineLibrary />
        </SettingMore>
        <SettingLink title="What Neyvia remembers" line="Read it, correct it or make it forget." onOpen={() => openSetting("memory")} />
        <SettingLink title="What runs in the background" line="Each thing that stays on, with its own off switch." onOpen={() => openSetting("switched-on")} />
        <SettingLink title="Limits and quiet hours" line="How long, how much and when, for work while you are away." onOpen={() => openSetting("night-budget")} />
      </Section>
    </>
  );
}
