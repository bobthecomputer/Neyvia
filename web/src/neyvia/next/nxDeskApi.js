// The app screens (Unity, Roblox, Security, Decompiling) read one state per app and press real buttons:
// GET/POST /api/ui/desk (grant_agent.app_desks). Agents use the same functions through their tools.
import { useCallback, useEffect, useRef, useState } from "react";
import { backendBase, plainFailure } from "./nxApi.js";
import { shortPath } from "./nxMachine.js";

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function request(path, options) {
  let response;
  try {
    response = await fetch(`${base()}${path}`, { credentials: "include", ...options });
  } catch {
    throw new Error("The PC service can't be reached.");
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || result?.data?.error || plainFailure(response.status));
  return result?.data ?? result;
}

export const readDesk = app => request(`/api/ui/desk?app=${encodeURIComponent(app)}`);

export const pressDesk = (app, verb, args = {}) => request("/api/ui/desk", {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ app, verb, arguments: args }),
});

/** A frame or contact sheet a run saved. */
export const pictureUrl = path => `${base()}/api/ui/desk/file?path=${encodeURIComponent(path)}`;

/** The app's state, read again every 2 s while something runs and every 15 s otherwise. */
export function useDesk(app) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const seen = useRef("");
  const reload = useCallback(async () => {
    try {
      const next = await readDesk(app);
      const text = JSON.stringify(next);
      if (text !== seen.current) { seen.current = text; setData(next); }
      setError("");
    } catch (failure) { setError(failure.message); }
  }, [app]);
  const busy = data?.jobs?.some(job => job.state === "running");
  useEffect(() => {
    void reload();
    const timer = setInterval(() => { if (!document.hidden) void reload(); }, busy ? 2000 : 15000);
    return () => clearInterval(timer);
  }, [reload, busy]);
  return { data, error, reload };
}

export const fileName = path => String(path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();

/** "C:\…\games\level-one" or "…/games/level-one" kept readable: the last two folders, and the drive where there is one. */
export function shortFolder(path) {
  const short = shortPath(path);
  return short && short !== path && /^[A-Za-z]:/.test(path) ? `${path.slice(0, 2)}\\${short}` : short || "";
}

let gameFolder = null;
/** The one folder the game tools may read: every path they take has to be inside it. "" until the PC has said it. */
export function useGameFolder() {
  const [folder, setFolder] = useState("");
  useEffect(() => {
    let alive = true;
    gameFolder ||= readDesk("roblox").then(data => String(data?.workspace || ""));
    gameFolder.then(value => { if (alive) setFolder(value); }, () => { gameFolder = null; });
    return () => { alive = false; };
  }, []);
  return folder;
}
