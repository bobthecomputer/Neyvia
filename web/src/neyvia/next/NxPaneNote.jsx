import { Copy } from "lucide-react";
import { PaneRefused } from "./NxPaneObserver.jsx";
import { Icon } from "./nxPrimitives.jsx";

/** A pane that has nothing to draw says why, with the target it was given. `refused` also tells the agent that asked for it. */
export function PaneNote({ icon, title, target, refused, children }) {
  return (
    <div className="nx-pane-honest">
      {refused ? <PaneRefused reason={`${title}${children ? `: ${children}` : ""}`} /> : null}
      <Icon as={icon} size={22} />
      <strong>{title}</strong>
      {target ? (
        <code className="nx-pane-target" title={target}>
          {target}
          <button type="button" aria-label="Copy" title="Copy" onClick={() => void navigator.clipboard?.writeText(target)}><Icon as={Copy} size={13} /></button>
        </code>
      ) : null}
      {children ? <p>{children}</p> : null}
    </div>
  );
}
