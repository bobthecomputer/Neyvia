// The same request and seek rules used by the rendered Story pane.
import { clockWords, exactWords } from "./nxWhen.js";
export function formatStoryTime(at, includeDate = false) {
  return at ? includeDate ? exactWords(at) : clockWords(at) : '';
}

export function storyPageRequest(sessionId, target, anchorId) {
  return { id: sessionId, ...target, ...(anchorId ? { anchorId } : {}) };
}

export function storySeek(index, count, page) {
  const selected = Math.max(0, Math.min(count - 1, index));
  const offset = page?.offset || 0;
  const loaded = page?.moments?.length || 0;
  return { index: selected, target: selected < offset || selected >= offset + loaded ? { offset: Math.floor(selected / 20) * 20 } : null };
}

export function storyMedia(moment) {
  return (moment?.media || []).filter(media => media.mediaRef || media.url);
}

export function storyLinks(text) {
  return [...new Set(String(text || "").match(/https:\/\/(?:github\.com|gitlab\.com)\/[^\s<>"')]+/g) || [])]
    .map(url => url.replace(/[.,;]+$/, ""));
}
