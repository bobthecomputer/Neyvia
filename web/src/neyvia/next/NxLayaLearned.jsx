import { Fold } from "./NxPage.jsx";

const ACTIONS = { click: "Press", press: "Press", key: "Press the key", type: "Type in", set: "Fill in", select: "Choose", scroll: "Scroll" };

/** A saved example in words: a learned press names the control, anything else reads as it was written. */
function words(label) {
  const text = String(label);
  if (!text.startsWith("{")) return text;
  const pick = key => new RegExp(`"${key}"\\s*:\\s*"([^"]+)`).exec(text)?.[1]?.trim() || ""; // the label can be cut short, so no JSON.parse
  const action = pick("action"), name = pick("name") || pick("text");
  return action ? [ACTIONS[action] || action.replace(/_/g, " "), name ? `"${name}"` : "the control it found"].join(" ") : text;
}

export function LayaLearned({ instant, page = false }) {
  if (!instant?.recent?.length) return null;
  const latest = words(instant.recent[0].label);
  const body = <section className="nx-laya-card nx-laya-learned" aria-label="LAYA learning" aria-live="polite">
    {page ? null : <h4 className="nx-laya-h">The last thing it learned</h4>}
    <p title={String(instant.recent[0].label)}>{latest.length > 120 ? `${latest.slice(0, 120)}…` : latest}</p>
    <p className="nx-laya-quiet">{instant.episodes} example{instant.episodes === 1 ? "" : "s"} saved on this PC. When it is unsure, your main model still answers.</p>
  </section>;
  return page ? <Fold label="The last thing it learned">{body}</Fold> : body;
}
