import { isDesktopApp } from "./nxApi.js";
import { PANE_KINDS, os } from "./nxOsStore.js";

// The desktop app's tray can ask the page to show a pane: "Open Night Shift" sends { kind: "mission", target: "nightshift" }.
// Only known pane kinds open; anything else is ignored. Returns a stop function.
export function listenDesktopPanes() {
  if (!isDesktopApp()) return () => {};
  let stop = null;
  let gone = false;
  import("@tauri-apps/api/event")
    .then(({ listen }) => listen("neyvia://open-pane", event => {
      const { kind, target } = event.payload || {};
      if (PANE_KINDS.includes(kind)) os.showPane(kind, typeof target === "string" ? target : "");
    }))
    .then(unlisten => { if (gone) unlisten(); else stop = unlisten; })
    .catch(() => {});
  return () => { gone = true; stop?.(); };
}
