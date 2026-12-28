// Shared by Web and Private. Only the provider can resolve an alias. A label never becomes a routing ID.
const clean = value => typeof value === "string" ? value.trim() : "";
const title = value => value.charAt(0).toUpperCase() + value.slice(1);
const identifier = value => /^[a-z0-9][a-z0-9._:/+[\]-]{0,159}$/i.test(clean(value)) ? clean(value) : "";

function claudeName(id, display, resolved) {
  const raw = resolved || (id.startsWith("claude-") ? id : "");
  const version = raw.match(/^claude-([a-z][a-z0-9]*)-(\d{1,3})(?:[-.](\d{1,3}))?(?:-\d{8})?(\[1m\])?$/i);
  if (version) {
    const [, family, major, minor, context] = version;
    return "Claude " + title(family) + " " + major + (minor ? "." + minor : "") + (context ? " · 1M" : "");
  }
  // Future names and gateway-specific model IDs must remain identifiable without a release table.
  if (raw) return raw;
  if (id === "default" && (!display || /^default\b|^claude default$/i.test(display))) return "Claude Code default";
  const name = display || title(id);
  return /^claude\b/i.test(name) ? name : "Claude " + name;
}

// An id that only spells the name again ("gpt-6.1-sol", "claude-opus-5-6-20261001") says nothing new under it.
const letters = value => value.toLowerCase().replace(/-\d{8}(?=$|\[)/, "").replace(/[^a-z0-9]/g, "");

/** `code` is always the exact id, for hover text; `detail` is a second line, only where the name does not say it already. */
export function modelIdentity(provider, model) {
  const id = clean(model.model || model.id).split("|").pop();
  const display = clean(model.label);
  const resolved = identifier(model.resolvedModel);
  const isClaude = provider === "claude" || provider === "claude-code";
  let label = display || id || resolved;
  if (isClaude) label = claudeName(id, display, resolved);
  if (provider === "codex" || provider === "openai-codex") {
    const gpt = label.match(/^gpt-(\d+(?:\.\d+)?)(?:[- ](.+))?$/i);
    if (gpt) label = "GPT-" + gpt[1] + (gpt[2] ? " " + gpt[2].split(/[- ]+/).map(title).join(" ") : "");
  }
  const code = resolved && resolved !== id ? id + " → " + resolved : id;
  const alias = isClaude && !resolved && !/^claude-/i.test(id); // "opus" stands in "Claude Opus"
  return { label, code, detail: alias || letters(label) === letters(resolved || id) ? "" : code };
}
