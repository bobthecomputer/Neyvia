import { DisclosureIcon, DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { useEffect, useRef, useState } from "react";
import { Check, Lock, LockOpen, ShieldCheck, Skull } from "lucide-react";
import { Icon, Popover, useRovingKeys } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { setDangerMode, useDangerMode } from "./NxDangerMode.jsx";
import "./nxSettingsInline.css";

// The permission row under a chat's message box: this chat's mode, plus the PC-wide
// Danger mode switch (on asks once more here; off is one click).

/** `part`: "modes" lists this chat's modes in place (the chat's settings), "danger" is the PC-wide switch on its own;
 *  without it, a button that opens both. `inSettings`: the button on the Settings page, which needs no way to itself. */
export function PermissionPicker({ modes, value, onChange, part = "", inSettings = false }) {
  const anchor = useRef(null);
  const listRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(null);
  const [dangerError, setDangerError] = useState("");
  const [dangerSaving, setDangerSaving] = useState(false);
  const [working, setWorking] = useState(0);
  const warning = useRef(null);
  const dangerOn = useDangerMode();
  useEffect(() => {
    if (working && !dangerOn) warning.current?.scrollIntoView({ block: "nearest" });
  }, [working, dangerOn]);
  const onKeyDown = useRovingKeys(listRef);
  if (!modes.length && part !== "danger") return null;
  // What the next turn will actually use: a picked mode as picked; with none picked, Danger mode means the agent's full
  // access mode (connected_sessions/neyvia.py), so that row is the one ticked, never the default "Read only" (7 Nov).
  const picked = modes.find(mode => mode.id === value);
  const fullMode = modes.find(mode => /full|bypass|danger/i.test(mode.id || ""));
  const current = picked || (dangerOn && fullMode) || modes.find(mode => mode.default) || modes[0];
  const fullNow = /full|bypass|danger/i.test(current?.id || "");
  const wide = dangerOn || fullNow;
  const close = () => { setOpen(false); setConfirming(null); setDangerError(""); setWorking(0); };
  const danger = async enabled => {
    setDangerSaving(true); setDangerError("");
    try {
      const result = await setDangerMode(enabled);
      setWorking(result?.stillWorking?.filter(row => row?.fullAccessUntilItEnds).length || 0);
      setConfirming(null);
    } catch (failure) {
      setDangerError(failure?.message || "Danger mode couldn't be changed on your PC.");
    } finally {
      setDangerSaving(false);
    }
  };
  const choose = mode => {
    if (mode.id === "bypassPermissions") { setConfirming(mode); return; }
    onChange(mode.id); close();
  };
  const dangerSwitch = (
    <button type="button" role="switch" aria-checked={dangerOn} aria-label="Danger mode" disabled={dangerSaving}
      className={`nx-picker-row nx-picker-danger${dangerOn ? " is-on" : ""}`}
      onClick={() => (dangerOn ? void danger(false) : setConfirming("danger"))}>
              <Icon as={Skull} size={14} />
              <span className="nx-picker-main"><strong>Danger mode{dangerOn ? ": on" : ""}</strong>
                <span>{dangerOn ? "Commands and file changes have full access. Click to turn it off." : "Allow commands and file changes in any folder."}</span></span>
              <span className={`nx-picker-switch${dangerOn ? " is-on" : ""}`} aria-hidden="true" />
            </button>
  );
  const list = (
            <div role="listbox" aria-label="What it may do" ref={listRef} onKeyDown={onKeyDown} className={`nx-picker-list${part ? " is-inline" : ""}`}>
              {modes.map(mode => (
                <button key={mode.id} type="button" role="option" aria-selected={mode.id === current?.id} title={part && mode.id !== current?.id ? mode.description : undefined}
                  className={`nx-picker-row${mode.id === current?.id ? " is-on" : ""}`} onClick={() => choose(mode)}>
                  <span className="nx-picker-main"><strong>{mode.label}</strong>{mode.description && (!part || mode.id === current?.id) ? <span>{mode.description}</span> : null}</span>
                  {mode.id === current?.id ? <Icon as={Check} size={14} className="nx-picker-check" /> : null}
                </button>
              ))}
            </div>
  );
  const confirm = confirming === "danger" ? (
    <Confirm bare question="Turn on Danger mode?" yes="Turn on Danger mode" keep="Keep it off" busy={dangerSaving} error={dangerError} onYes={() => void danger(true)} onKeep={() => setConfirming(null)}>
      Agents can run commands and change files in any folder, Neyvia included. Screen control covers only their own agent desktop and follows the project’s choice. Your desktop stays private; external actions keep their approval rules.
    </Confirm>
  ) : confirming ? (
    <Confirm bare question="Bypass permissions?" yes="Confirm bypass" keep="Cancel" onYes={() => { onChange(confirming.id); close(); }} onKeep={close}>
      Claude Code can run commands and change files without asking. Use this only in a folder you trust. Local screen control uses its own agent desktop and follows the project’s choice. Your desktop stays private; external actions keep their approval rules.
    </Confirm>
  ) : null;
  const finishing = working > 0 && !dangerOn ? <p ref={warning} className="nx-route-risk" role="status">
    {working === 1 ? "One turn keeps full access until it ends. Press Stop in that chat to end it now."
      : `${working} turns keep full access until they end. Press Stop in each affected chat to end them now.`}
  </p> : null;
  if (part) return confirm || <>{part === "modes" ? list : dangerSwitch}
    {finishing}
    {dangerError ? <p className="nx-route-risk" role="alert"><ErrorNotice error={dangerError} /></p> : null}</>;
  return (
    <>
      <button ref={anchor} type="button" className={`nx-chip${wide ? " is-warn" : ""}`} aria-haspopup="dialog" aria-expanded={open}
        onClick={() => open ? close() : setOpen(true)} title={dangerOn ? "Permissions · Danger mode is on" : "Permissions"}>
        <Icon as={dangerOn ? Skull : wide ? LockOpen : /ask|manual|default|approval/i.test(current?.id || "") ? Lock : ShieldCheck} size={14} />
        <span className="nx-chip-label">{dangerOn && fullNow ? "Full access to this PC" : `Permissions: ${current?.label || "Default"}`}</span>
        <DisclosureIcon open={open} direction="down" />
      </button>
      <Popover anchor={anchor} open={open} onClose={close} width={300} label="Permissions">
        {confirm || (
          <div className="nx-picker">
            <div className="nx-picker-head">Permissions</div>
            {wide ? <p className="nx-picker-foot">Full access covers local actions on the agent desktop, subject to the project’s choice. Your desktop stays private. External actions keep their approval rules.</p> : null}
            {list}
            {dangerOn ? dangerSwitch : <details className="nx-picker-foot"><DisclosureSummary>More: PC-wide access</DisclosureSummary>{dangerSwitch}</details>}
            {finishing}
            {dangerError ? <p className="nx-route-risk" role="alert">{(<ErrorNotice error={dangerError} />)}</p> : null}
            {inSettings ? null : <button type="button" className="nx-picker-foot nx-picker-foot-link" onClick={() => { close(); os.showPane("settings", "agents"); }}>
              How agents behave, in Settings</button>}
          </div>
        )}
      </Popover>
    </>
  );
}
