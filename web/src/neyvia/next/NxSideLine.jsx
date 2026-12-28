import { AppWindow, Bot, Globe, MonitorPlay } from "lucide-react";
import { createContext, useContext } from "react";

import { Icon } from "./nxPrimitives.jsx";
import "./nxSideLine.css";

// Engine side / user side (plan 41 L4, backend view_sides.py): every Browser and Preview pane says in one plain line
// what it shows and who drives it. side = {side: "engine" | "user", driver: "agent" | "you" | "nobody", what, says}.

const DRIVER = { agent: "Agent driving", you: "You're driving", nobody: "Paused", both: "You and the agent" };
const ICON = { engine: Bot, user: Globe, app: AppWindow, app_page: MonitorPlay };

// Set by a pane that has already said what it shows (the Live pane over an app's page), so a pane it embeds for the
// same page does not repeat the line.
export const SideStated = createContext(false);

export function SideLine({ side, icon, wrap = false }) {
  const stated = useContext(SideStated);
  if (!side || stated) return null;
  return (
    <p className={`nx-sideline is-${side.side} by-${side.driver}${wrap ? " is-wrap" : ""}`} role="status" aria-live="polite" title={side.says}>
      <Icon as={ICON[icon] || ICON[side.side] || Globe} size={13} />
      <strong>{side.what}</strong>
      <span className="nx-sideline-who">{DRIVER[side.driver] || side.driver}</span>
      <span className="nx-sideline-says">{side.says}</span>
    </p>
  );
}
