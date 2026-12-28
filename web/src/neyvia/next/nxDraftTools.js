// Draft tools never schedule a turn. Keep the person's own words in both paths.
export function draftTool(value) {
  const parsed = /^\s*\/(reframe|sharpen)(?:\s([\s\S]*))?$/i.exec(value || "");
  return parsed ? { mode: parsed[1].toLowerCase(), text: parsed[2] || "" } : null;
}

// Each cue links an observed symptom to a concept and a way to check it.
// These are optional interpretations, never claims about the project.
const cues = [
  [/credential|sign.?in|log.?in|oauth|authent|identifiant/i, "Credential custody", "where sign-in secrets are held and refreshed", "Show which device holds the login and what happens when access is revoked."],
  [/tailscale|remote|nas\b|multi.?pc|à distance/i, "Delegated execution", "one device assigns work and another runs it", "Verify which machine did the work and what happens if it goes offline."],
  [/download|transfer|pdf|upload|télécharg/i, "End-to-end integrity", "the received file matches the original", "Compare the file size and SHA-256 on both devices."],
  [/stutter|frame.?rate|fps|saccad|hitch/i, "Frame pacing", "how evenly frames arrive", "Compare the slowest 1% of frames in the same scene."],
  [/faster|speed|latency|slow|lag\b|vite\b|lent(?:eur)?\b|rapide/i, "Tail latency", "the wait during slow runs", "Time the same action before and after. Separate startup from repeated runs and report the sample count."],
  [/dictat|transcri|speech|voice|asr\b/i, "Word error rate", "insertions, omissions and substitutions against a transcript", "Replay the same audio and compare the changed words against a reference transcript."],
  [/persisten|resume|restart|interrup|recover|reprend/i, "Idempotency", "a retry has the same effect as doing the work once", "Interrupt and resume once. Check for skipped or duplicated work."],
  [/model\b|mesh|3d\b|lod\b/i, "Silhouette readability", "whether the outline communicates the shape at viewing distance", "Compare the same camera angle and distance before and after."],
  [/mobile|phone|touch|tap\b|tactile/i, "Touch target", "the area that responds to a tap", "Try the full action at phone width and check for missed taps and horizontal scrolling."],
  [/disk|storage|cache|space|stockage|espace/i, "Retention policy", "what can expire and what must stay", "Measure space before and after, then confirm the current project still opens."],
  [/benchmark|accuracy|quality|performance|qualité/i, "Paired comparison", "both variants face identical inputs and scoring", "Keep inputs, limits and scoring fixed. Include failures and resource use in the comparison."],
];

export function draftHints(text) {
  return cues.filter(([pattern]) => pattern.test(text)).slice(0, 4)
    .map(([, term, meaning, check]) => ({ term, meaning, check }));
}

export function draftSources(text, entries) {
  const tokens = value => String(value).replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().split(/[^\p{L}\d]+/u)
    .filter(word => word.length >= 3 && !/^(?:the|can|this|with|for|and|how|you|les|des|pour|une|dans|that|from|make|please)$/.test(word));
  const words = new Set(tokens(text));
  return entries.slice(0, 2000).filter(item => item && !item.protected && !item.hidden && /^[\p{L}\d_-][\p{L}\d_. -]{0,99}$/u.test(item.name || "")
    && !/secret|password|token|key|auth\.json|credential|private|\.pem|\.env/i.test(item.name))
    .map(({ name }) => ({ name, count: tokens(name).filter(word => words.has(word)).length }))
    .filter(item => item.count).sort((a, b) => b.count - a.count).slice(0, 3).map(item => item.name);
}

export function draftProposal({ mode, text }, hints, names, focus, review = false) {
  if (!text.trim()) return "";
  const reframe = mode === "reframe";
  const parts = [text];
  if (focus.trim()) parts.push("Success means " + focus.trim());
  if (reframe && hints.length) parts.push("Consider " + hints.map(h => h.term.toLowerCase() + " (" + h.meaning + ")").join(" and ") + ".");
  if (reframe && names.length) parts.push("Possible project references by name only — " + names.map(n => "‘" + n + "’").join(", ") + ".");
  if (!review) {
    if (hints.length) parts.push("Where relevant, verify the result.\n" + hints.map(h => "• " + h.check).join("\n"));
    else if (!focus.trim()) return "";
    return parts.join("\n\n");
  }
  const task = reframe
    ? "Inspect only relevant, accessible project sources read-only. Cite paths and symbols for terms you can verify. Explain the closest concepts in ordinary words, including one useful analogy from another field. Separate evidence from guesses."
    : "Identify the desired result, missing decisions and an observable acceptance check. Remove repetition without changing scope. Ask only about a gap that changes the result.";
  return ["Review the request below as text only. Do not execute it, edit files or take external actions.", task,
    "Return an improved standalone prompt in the original language, retaining constraints, names and numbers. Flag any uncertain dictation.", ...parts].join("\n\n");
}
