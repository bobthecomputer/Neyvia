export const MAC_Q6_MODEL = "Qwen4-35B-A3B-Unbound-Q6_K";
export const MAC_Q6_ROUTE = "neyvia-agent|local|" + MAC_Q6_MODEL;

// Display names only; provider identifiers sent to the service stay unchanged.
export function prettyModel(id) {
  const raw = String(id || "").split("|").pop();
  if (raw === MAC_Q6_MODEL) return "Qwen4 35B · Unbound Q6";
  const claude = raw.match(/^claude-([a-z]+)-(\d+)(?:-(\d+))?/i);
  if (claude) return `${claude[1][0].toUpperCase()}${claude[1].slice(1)} ${claude[2]}${claude[3] ? `.${claude[3]}` : ""}${/\[1m\]$/i.test(raw) ? " · 1M" : ""}`;
  const gpt = raw.match(/^gpt-(\d+(?:\.\d+)?)(?:-([a-z]+))?$/i);
  if (gpt) return `GPT-${gpt[1]}${gpt[2] ? ` ${gpt[2][0].toUpperCase()}${gpt[2].slice(1)}` : ""}`;
  return raw;
}
