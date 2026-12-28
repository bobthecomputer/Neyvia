import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useState } from "react";

import "./nxSettingsInline.css";

import { Segmented } from "./nxPrimitives.jsx";
import { os, useOs } from "./nxOsStore.js";
import { callTool } from "./nxBus.js";
import { TRANSPARENCY_CHOICES, transparencyChoice } from "./nxTransparencyModel.js";

// Settings that also live where they are used. "Thinking and actions" is a view choice, so besides
// Settings > Agents it sits in every chat's + menu, one tap from the conversation it changes.

/** The saved Thinking and actions level and a change that saves it on the PC first, then shows it. */
export function useTransparencyChoice() {
  const level = useOs(state => state.transparency);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const change = async next => {
    if (busy || next === level) return;
    setBusy(true); setError("");
    try {
      await callTool("neyvia.view.transparency", { level: next });
      os.setTransparency(next);
    } catch (failure) { setError(failure?.message || "This setting couldn’t be saved. Try again."); }
    finally { setBusy(false); }
  };
  return { level, busy, error, change };
}

/** The chat settings' view row: how much of agents' thinking and actions every chat shows. */
export function ChatViewChoice() {
  const { level, busy, error, change } = useTransparencyChoice();
  return (
    // Arrow keys belong to the choice here, not to the menu around it.
    <div className="nx-plus-view" role="group" aria-label="Show in chats" aria-busy={busy}
      onKeyDown={event => { if (event.key.startsWith("Arrow") || event.key === "Home" || event.key === "End") event.stopPropagation(); }}>
      <span className="nx-plus-view-label">Show in every chat</span>
      <Segmented size="sm" label="Show in chats" value={transparencyChoice(level)} disabled={busy} onChange={next => void change(next)}
        options={TRANSPARENCY_CHOICES} />
      {error ? <p className="nx-notice is-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
    </div>
  );
}
