import { useSyncExternalStore } from "react";

import { local } from "./nxPrimitives.jsx";
import { getOs } from "./nxOsStore.js";

// Which apps you open, so the switcher shows yours first. Kept in this browser only: an id, a count and a time.

const KEY = "apps.used";
const listeners = new Set();
const ID = /^[\w-]{1,40}$/;

/** The first time, apps you already gave a place on screen count as used once. */
function firstRead() {
  const saved = local.get(KEY, null);
  if (saved && typeof saved === "object" && !Array.isArray(saved)) return saved;
  const placed = Object.keys(getOs().placements || {}).filter(key => key.startsWith("app:")).map(key => key.slice(4).replace(/@home$/, "")).filter(id => ID.test(id));
  return Object.fromEntries([...new Set(placed)].map(id => [id, { n: 1, at: Date.now() }]));
}

let used = null;
const current = () => (used ||= firstRead());

export function noteAppOpened(id) {
  if (!ID.test(String(id || ""))) return;
  const before = current();
  used = { ...before, [id]: { n: Math.min(999, (before[id]?.n || 0) + 1), at: Date.now() } };
  local.set(KEY, used);
  for (const listener of listeners) listener();
}

export const useAppUse = () => useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, current);
