import { EffortPicker, ModelPicker } from "./NxModelPicker.jsx";
import { PermissionPicker } from "./NxPermissionPicker.jsx";
import { RoutePicker } from "./NxRoutePicker.jsx";
import { SystemPromptPicker } from "./NxSystemPromptPicker.jsx";
import { RunSetting } from "./NxRunChip.jsx";
import { PersistentLimit } from "./NxPersistentLimit.jsx";
import { Fold } from "./NxPage.jsx";

// Both composers expose the same small set of choices, without changing defaults.
export function ComposerSettings({ app, models, model, effort, persistentMinutes, billing, note, onChange,
  loading, unavailable, onRetry, modes, permission, transports, transport, modelChoice = true, permissionChoice = true, otherComputer, children }) {
  return <>
    {modelChoice ? <RunSetting name="Model">
      <ModelPicker app={app} models={models} loading={loading} unavailable={unavailable} onRetry={onRetry} value={model} effort={effort}
        billing={billing} note={note} onChange={onChange} separateEffort inline />
      <EffortPicker models={models} model={model} effort={effort} onChange={onChange} />
      {["codex", "neyvia"].includes(app) && effort === "persistent"
        ? <PersistentLimit minutes={persistentMinutes} onChange={onChange} /> : null}
    </RunSetting> : null}
    {permissionChoice && modes?.length ? <RunSetting name="What it may do"><PermissionPicker part="modes" modes={modes} value={permission} onChange={next => onChange({ permission: next })} /></RunSetting> : null}
    <Fold label="More settings" className="nx-more-chat-settings">
      {!otherComputer && ["neyvia", "claude-code", "codex"].includes(app) ? <RunSetting name="System prompt"><SystemPromptPicker agent={app} /></RunSetting> : null}
      {transports?.length ? <RunSetting name="Connection">
          <RoutePicker transports={transports} value={transport} onChange={next => onChange({ transport: next })} />
        </RunSetting> : null}
      {children}
      {otherComputer ? <p className="nx-run-setting-note">Change the folder, system prompt and Judge settings on {otherComputer}.</p>
        : <RunSetting name="Every chat on this PC"><PermissionPicker part="danger" modes={modes} value={permission} /></RunSetting>}
    </Fold>
  </>;
}
