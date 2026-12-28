// The project preview's pure rules (no imports, run by the project-preview contract under node): which addresses
// are previewed, the feel choices, how a picked element's source is worded ("exact" only from the compiler) and what
// changed on it after the chat's change.

/** Only a dev server on this PC is previewed through the proxy; anything else keeps the owned-browser page. */
export function isLocalDevServer(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" && Boolean(parsed.port) && ["127.0.0.1", "localhost", "[::1]"].includes(parsed.hostname)
      && parsed.port !== "47881";
  } catch {
    return false;
  }
}

export const DENSITY_OPTIONS = [{ value: "compact", label: "Compact" }, { value: "comfortable", label: "Comfortable" }, { value: "spacious", label: "Spacious" }];
export const MOTION_OPTIONS = [{ value: 0, label: "Off" }, { value: 0.5, label: "0.5×" }, { value: 1, label: "1×" }, { value: 1.5, label: "1.5×" }, { value: 2, label: "2×" }];
export const CONTRAST_OPTIONS = [{ value: "soft", label: "Soft" }, { value: "normal", label: "Normal" }, { value: "high", label: "High" }];
export const DEFAULT_FEEL = { density: "comfortable", motion: 1, contrast: "normal" };

export const sameFeel = (a, b) => a?.density === b?.density && Number(a?.motion) === Number(b?.motion) && a?.contrast === b?.contrast;

/** Plain words for where a picked element comes from; "exact" only when the compiler said so. */
export function sourceLine(located) {
  if (!located) return { tone: "muted", text: "Finding where it comes from…" };
  if (located.basis === "compiler-jsx-source") {
    const where = `${located.file}:${located.line}:${located.column}`;
    return located.exact
      ? { tone: "exact", text: `${where}`, note: "Exact: the compiler tagged this element." }
      : { tone: "near", text: `Inside ${where}`, note: located.note || "The closest element in your source that contains it." };
  }
  if (located.basis === "text-match") {
    return { tone: "guess", text: `Likely ${located.candidates.slice(0, 2).map(row => `${row.file}:${row.line}`).join(" or ")}`, note: located.reason };
  }
  return { tone: "none", text: "Source not known", note: located.reason };
}

/** What changed on a picked element after the chat's change, compared field by field. */
export function elementDiff(before, after) {
  if (!before) return null;
  if (!after) return { found: false, changes: [] };
  const changes = [];
  if (before.text !== after.text) changes.push({ what: "text", from: before.text, to: after.text });
  for (const key of ["color", "background", "fontSize", "padding", "borderRadius"]) {
    if (before.style?.[key] !== after.style?.[key]) changes.push({ what: key, from: before.style?.[key], to: after.style?.[key] });
  }
  if (before.rect && after.rect && (Math.abs(before.rect.w - after.rect.w) > 1 || Math.abs(before.rect.h - after.rect.h) > 1)) {
    changes.push({ what: "size", from: `${before.rect.w}×${before.rect.h}`, to: `${after.rect.w}×${after.rect.h}` });
  }
  if (before.tag !== after.tag) changes.push({ what: "element", from: before.tag, to: after.tag });
  return { found: true, changes };
}
