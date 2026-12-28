import { useSyncExternalStore } from "react";
import { local } from "./nxPrimitives.jsx";
import { calmPreferences } from "./nxCalmPreferencesModel.js";
let state = calmPreferences(local.get("calm.preferences", {}));
const listeners = new Set();
export function setCalmPreferences(patch) { state = calmPreferences({ ...state, ...patch }); local.set("calm.preferences", state); listeners.forEach(fn => fn()); }
export function useCalmPreferences() { return useSyncExternalStore(fn => { listeners.add(fn); return () => listeners.delete(fn); }, () => state); }
if (typeof window !== "undefined") window.addEventListener("storage", () => { state = calmPreferences(local.get("calm.preferences", {})); listeners.forEach(fn => fn()); });
