import { useState } from "react";
import { FolderOpen } from "lucide-react";

import { useGameFolder } from "./nxDeskApi.js";
import { droppedPath } from "./nxDevicesModel.js";
import { Icon } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";

// The game tools read one folder on the PC and refuse every path outside it, so the page says which one that is, opens
// it in Files, and takes what is dropped from there instead of a path typed by hand.

/** A path in the game folder: typed, or a file or folder dropped from Files. */
export function GamePathField({ label, value, onChange, placeholder }) {
  const [over, setOver] = useState(false);
  return (
    <label className={`nx-gd-field nx-gd-drop${over ? " is-over" : ""}`}
      onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={event => { event.preventDefault(); setOver(false); const path = droppedPath(event.dataTransfer); if (path) onChange(path); }}>
      <span>{label}</span>
      <input className="nx-input is-mono" value={value} onChange={event => onChange(event.target.value)} placeholder={placeholder} spellCheck={false} />
    </label>
  );
}

/** Which folder that is. `what`: "The file" or "The folder". */
export function GameFolderLine({ what }) {
  const folder = useGameFolder();
  if (!folder) return null;
  return (
    <p className="nx-gd-where">
      <span>{what} has to be inside your game folder. Drop it here from Files, or type its path.</span>
      <button type="button" className="nx-gd-where-open" title="Show it in Files" onClick={() => os.openApp("files", "documents", folder)}><Icon as={FolderOpen} size={14} /><code>{folder}</code></button>
    </p>
  );
}
