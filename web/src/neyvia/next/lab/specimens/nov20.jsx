// 20 Nov pieces in the design lab, drawn from real backend output (nov20-fixture.json is what morning_brief.build,
// gemini_google.card_overlay and model_toolbelt.picker_lines returned on disposable state; regenerate it the same way).
import "../../nxConnections.css";
import "../../nxGenUi.css";
import { NxConnectionCard } from "../../NxConnectionCard.jsx";
import { ModelPicker } from "../../NxModelPicker.jsx";
import { NxGenUi } from "../../NxGenUi.jsx";
import fixture from "./nov20-fixture.json";

export const title = "20 Nov: Gemini card, toolbelt picker, cards that learn";

const noop = () => {};
const card = JSON.stringify({
  title: "Settings page: before I start", report: "brief", id: "lab-brief", dismissible: true,
  ui: [
    { type: "text", text: "Rebuild the settings page so every section explains itself." },
    { type: "choice", bind: "search", label: "Where should search go?", options: ["At the top", "In each section", "Both"] },
    { type: "steps", items: ["Keep the current colours", "Works on a phone", "One sentence per section"] },
    { type: "table", columns: ["Section", "Now"], rows: [["Accounts", "No help text"], ["Notifications", "Four toggles"]] },
    { type: "button", label: "Start", action: "send" },
  ],
});

export default function Nov20() {
  return (
    <div style={{ display: "grid", gap: 24, maxWidth: 760 }}>
      <section aria-label="Gemini connection">
        <h3>Gemini on Connections: the API door (before setup, signed in) and the subscription route (off, then on)</h3>
        <div className="nx-cn">
          <NxConnectionCard card={fixture.geminiSetup} onConnect={noop} onKeys={noop} onStopWaiting={noop} onProve={noop} startOpen />
          <NxConnectionCard card={fixture.geminiSigned} onConnect={noop} onKeys={noop} onStopWaiting={noop} onProve={noop} startOpen />
          <NxConnectionCard card={fixture.agyOff} onConnect={noop} onKeys={noop} onStopWaiting={noop} onProve={noop} startOpen />
          <NxConnectionCard card={fixture.agyOn} onConnect={noop} onKeys={noop} onStopWaiting={noop} onProve={noop} startOpen />
        </div>
      </section>
      <section aria-label="Model picker">
        <h3>Model picker with the measured toolbelt</h3>
        <ModelPicker app="neyvia" models={fixture.models} value={fixture.models[0].id} effort="high" onChange={noop} />
      </section>
      <section aria-label="Card">
        <h3>A chat card (phone width folds the details)</h3>
        <NxGenUi source={card} />
      </section>
    </div>
  );
}
