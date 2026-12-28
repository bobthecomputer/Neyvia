// HTML has its own sandboxed viewer. The size limit applies only to the
// text editor (MAX_EDIT_BYTES in neyvia_panes.py on older PC services).
export const isHtmlPage = name => /\.html?$/i.test(name || "");

export function canEditSource(artifact) {
  if (artifact.kind === "html") return artifact.editable ?? artifact.size <= 2 * 1024 * 1024;
  return artifact.kind === "text" || artifact.kind === "markdown";
}

// Keep a media time range on the player URL. Never strip arbitrary # text
// from filenames or interpret a similarly named executable as media.
export function splitMediaTime(target) {
  const match = /\.(?:mp4|m4v|webm|mov|ogv|mp3|wav|m4a|ogg|oga|flac|aac|opus)(#t=(?:npt:)?\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)?)$/i.exec(target);
  return match ? { path: target.slice(0, -match[1].length), time: match[1] } : { path: target, time: "" };
}
