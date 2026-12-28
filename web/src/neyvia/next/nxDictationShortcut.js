// A WebView key event, never an OS registration. Other apps keep their keys.
export const shortcuts = ["Ctrl+Shift+Space", "Alt+Shift+Space", "Off"];
const key = "neyvia.dictation.localShortcut";
export function readShortcut() {
  try {
    const v = localStorage.getItem(key);
    return shortcuts.includes(v) ? v : shortcuts[0];
  } catch { return shortcuts[0]; }
}
export function saveShortcut(value) {
  if (!shortcuts.includes(value)) throw new Error("Unknown shortcut.");
  localStorage.setItem(key, value);
}
export function matchesShortcut(event) {
  if (event.code !== "Space" || !event.shiftKey || event.metaKey ||
      !event.isTrusted || !document.hasFocus() || document.fullscreenElement) return false;
  const value = readShortcut();
  return value === shortcuts[0] ? event.ctrlKey && !event.altKey :
    value === shortcuts[1] && event.altKey && !event.ctrlKey;
}
