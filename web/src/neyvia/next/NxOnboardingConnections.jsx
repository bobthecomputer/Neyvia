import { NxConnections } from "./NxConnections.jsx";

/** The first question of setup: Settings > Connections in its short form. It reads its own state and says when an agent works. */
export function ConnectionsStep({ onReady }) {
  return <div className="nx-onb-slot" data-slot="connections"><NxConnections compact onReady={onReady} /></div>;
}
