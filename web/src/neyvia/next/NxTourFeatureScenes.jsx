import { NxStage } from "./NxStage.jsx";
import { LookControls } from "./NxLook.jsx";
import { useEffect, useState } from "react";
import { NxAgentView } from "./agentview/NxAgentView.jsx";
import { holdExampleRuns } from "./agentview/nxAgentViewApi.js";
import { exampleRuns } from "./agentview/nxAgentViewExample.js";
import { placeItems } from "./NxStageMenu.jsx";
import { Menu } from "./NxPage.jsx";
import { PLACEMENT_LABELS } from "./nxPlacementModel.js";
import { AppSketch, SAMPLE } from "../NeyviaAppFactoryCanvas.jsx";

const NOOP = () => {};
const NAV = { onNewChat: NOOP };

// These scenes mount the shipped read-only entry screens. No generation,
// editor connection, chat turn or consent is started by the tour.
function AppScene({ app }) {
  return <div className="nx-tour-feature"><NxStage stage={{ type: "app", app }} readOnly nav={NAV} onClose={NOOP} /></div>;
}
export function LookScene() {
  return <div className="nx-tour-feature nx-scroll"><LookControls /></div>;
}
// The real "Agents at work" cards on two made-up runs. The example is held before the cards first ask
// (a child asks before its parent's effects run) and let go when the scene ends.
export function WatchingScene() {
  const [release] = useState(() => holdExampleRuns(exampleRuns()));
  useEffect(() => release, [release]);
  return <div className="nx-tour-feature"><NxAgentView /></div>;
}
export function FactoryScene() { return <AppScene app="app-factory" />; }
export function ConnectorsScene() { return <AppScene app="3d-studio" />; }
export function ImagesScene() { return <AppScene app="image-studio" />; }
export function PlacementScene({ p }) {
  const placement = p < .25 ? "main" : p < .5 ? "side" : p < .75 ? "full" : "bubble";
  const moves = placeItems({ placement, onPlace: NOOP, onRestore: NOOP });
  return <div className={`nx-tour-feature is-placement-${placement}`}>
    <header><strong>Apps anywhere</strong><Menu items={moves} label="Menu" /></header>
    <p>{PLACEMENT_LABELS[placement]}</p>
    <div className="nx-tour-placement-preview"><AppSketch spec={SAMPLE} items={["Water the tomatoes", "Repot the basil", "Order seeds"]} narrow /></div>
  </div>;
}
