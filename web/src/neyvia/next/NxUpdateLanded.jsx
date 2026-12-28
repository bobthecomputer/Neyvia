import { useEffect } from "react";
import { backendBase } from "./nxApi.js";
import { reloadByItself } from "./nxRecoveryPosition.js";
import { os } from "./nxOsStore.js";
import { memoryDrafts } from "./nxMemoryDrafts.js";

// Apply update switches the interface without a restart; windows that are already open keep the one they
// loaded. This watches the service's desktop-entry.json (the file the desktop app loads its interface by)
// and, when a newer interface is served, offers to load it. Nothing reloads on its own.
const EVERY_MS = 20000;
// The button dismisses its notice after calling us. Check just after that
// dismissal so a warning with the same id stays visible, including on retry.
const load = () => queueMicrotask(() => reloadByItself("update", window, document));

// A reload that would drop files waiting in a message box was held back (nxRecoveryPosition): the person says when.
function held({ detail: why }) {
  const noSpace = why === "storage";
  const memory = memoryDrafts.hasDrafts();
  os.notify({
    id: "nx-update-landed", level: "info", sticky: true,
    message: noSpace ? "Your draft couldn't be saved" : memory ? "A memory has unsaved changes" : "Files are waiting in a message",
    detail: noSpace
      ? "Keep this page open. Copy your words or free up space on this device before reloading."
      : memory ? "Open Memory in that project. Save or cancel the draft before reloading."
        : "Reloading would lose the attachments. Send the message or remove the files first.",
    action: { label: "Try again", run: load },
  });
}

export function NxUpdateLanded() {
  useEffect(() => {
    let first = "";
    let shown = "";
    let timer;
    const check = async () => {
      if (document.visibilityState === "visible") {
        try {
          const response = await fetch(`${backendBase()}/desktop-entry.json`, { cache: "no-store" });
          const entry = response.ok ? await response.json() : null;
          const builtAt = String(entry?.builtAt || "");
          if (builtAt && !first) first = builtAt;
          if (builtAt && first && builtAt > first && builtAt !== shown) {
            shown = builtAt;
            os.notify({
              id: "nx-update-landed", level: "info", sticky: true,
              message: "A newer Neyvia interface is ready",
              detail: "It was applied on this PC. Load it to use it in this window; the page reloads.",
              action: { label: "Load it", run: load },
            });
          }
        } catch { /* the service is restarting or unreachable; the next check tries again */ }
      }
      timer = setTimeout(check, EVERY_MS);
    };
    void check();
    window.addEventListener("neyvia-reload-held", held);
    return () => { clearTimeout(timer); window.removeEventListener("neyvia-reload-held", held); };
  }, []);
  return null;
}
