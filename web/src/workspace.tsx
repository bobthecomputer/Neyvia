import React from "react";
import { createRoot } from "react-dom/client";
import { X } from "lucide-react";
import { neyviaStorage } from "./neyvia/neyviaStorage.js";

import "./neyvia/neyviaFonts.css";
import { NeyviaApp } from "./neyvia/NeyviaApp";
import { NeyviaRootBoundary, SiteDataBlocked, siteDataBlocked } from "./neyvia/NeyviaRootBoundary.jsx";
import { registerNeyviaPwa } from "./pwa";

const rootElement = document.getElementById("root");

if (!rootElement) {
  throw new Error("Neyvia web root element is missing.");
}

// Its sentence is what the onboarding manual checks (storage-warning-honest): change both together.
function StorageNotice() {
  const [open, setOpen] = React.useState(true);
  return open ? <aside className="neyvia-storage-warning" role="alert">
    <span>Large local saves are unavailable. Saved data has been kept. Keep this window open until server sync completes, then reload to retry.</span>
    <button type="button" aria-label="Close this notice" onClick={() => setOpen(false)}><X size={18} aria-hidden="true" /></button>
  </aside> : null;
}

if (siteDataBlocked()) createRoot(rootElement).render(<SiteDataBlocked />);
else void neyviaStorage.initialize().then(storage => createRoot(rootElement).render(
  <React.StrictMode>
    <NeyviaRootBoundary>
      {!storage.available ? <StorageNotice /> : null}
      <NeyviaApp />
    </NeyviaRootBoundary>
  </React.StrictMode>,
));

void registerNeyviaPwa();
