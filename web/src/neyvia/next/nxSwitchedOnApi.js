import { useCallback, useEffect, useRef, useState } from "react";
import { callTool } from "./nxBus.js";
import { saveSettings } from "./nxSettingsApi.js";
import { os } from "./nxOsStore.js";
import { runInterfaceAction } from "./nxShellLauncher.js";

const unwrap = reply => reply?.result ?? reply;

export async function readSwitchedOn() {
  const value = unwrap(await callTool("neyvia.agents.switched_on", {}));
  if (value?.ok === false) throw new Error(value.error || "Could not read what is switched on");
  return value;
}

/** Re-reads on open, when the overview changes, and every 20 s while the pane is visible. */
export function useSwitchedOn(revision) {
  const [state, setState] = useState({ data: null, error: "" });
  const alive = useRef(true), flight = useRef(false);
  const load = useCallback(async () => {
    if (flight.current || document.hidden) return;
    flight.current = true;
    try { const data = await readSwitchedOn(); if (alive.current) setState({ data, error: "" }); }
    catch (error) { if (alive.current) setState(s => ({ ...s, error: error.message })); }
    finally { flight.current = false; }
  }, []);
  useEffect(() => {
    alive.current = true; void load();
    const timer = setInterval(load, 20000);
    return () => { alive.current = false; clearInterval(timer); };
  }, [load]);
  useEffect(() => { void load(); }, [revision, load]);
  return { ...state, reload: load };
}

/** The item's one control: the owner's own stop/cancel/toggle, the person's own setting, or its Settings card. */
export async function runControl(item) {
  const control = item.control || {};
  if (control.by === "service") {
    const reply = unwrap(await callTool("neyvia.agents.switch", { id: item.id, ...(control.op === "on" ? { on: true } : {}) }));
    if (reply?.ok === false) throw new Error(reply.error || "It did not switch");
    return reply;
  }
  if (control.by === "settings") return saveSettings(control.patch);
  if (control.by === "pane") { os.showPane("settings", item.settings || ""); return { ok: true, opened: true }; }
  throw new Error("This one has no control here");
}

export function openItem(item) {
  if (item.pane && runInterfaceAction(item.pane)) return true;
  if (item.settings) { os.showPane("settings", item.settings); return true; }
  return false;
}

/** Remove one row from What's running (held, waiting, finished). Only this list: the chat, its card and the Night
 * Shift task stay as they are, and Put back undoes it. (An Autopilot run removed from its chat card is gone for good.) */
export async function removeRow(row) {
  const reply = unwrap(await callTool("neyvia.agents.dismiss", { id: row.id }));
  if (reply?.ok === false) throw new Error(reply.error || "Could not remove it");
  return reply;
}

export async function restoreRow(id) {
  const reply = unwrap(await callTool("neyvia.agents.restore", { id }));
  if (reply?.ok === false) throw new Error(reply.error || "Could not put it back");
  return reply;
}
