import { invoke } from "@tauri-apps/api/core";
import { isDesktopApp } from "./nxApi.js";

// The desktop app's window has no tabs: a link that asks for a new one did nothing. Such links open in the person's own
// browser instead. Only a real click counts, on an https link or a page this PC serves; the app checks the address again.
const native = () => isDesktopApp();
const HERE = new Set(["127.0.0.1", "localhost", "[::1]"]);

export function webLink(value) {
  try {
    const url = new URL(value);
    return (url.protocol === "https:" || url.protocol === "http:" && HERE.has(url.hostname)) && url.hostname && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}

export async function openWebLink(value) {
  const url = webLink(value);
  if (!url) return false;
  if (native()) { await invoke("open_web_link_command", { url }); return true; }
  window.open(url, "_blank", "noopener,noreferrer");
  return true;
}

export function linkToOpen(event) {
  if (!event.isTrusted || event.defaultPrevented || event.button !== 0) return "";
  const link = event.target?.closest?.("a[href]");
  return link && link.target === "_blank" && !link.hasAttribute("download") ? webLink(link.href) : "";
}

export function installWebLinks(target = document) {
  if (!native()) return;
  target.addEventListener("click", event => {
    const url = linkToOpen(event);
    if (!url) return;
    event.preventDefault();
    void openWebLink(url).catch(() => import("./nxOsStore.js").then(({ os }) => os.notify({ level: "warning", message: `This link could not be opened: ${url}` })));
  }, true); // before the page's own handlers, some of which stop the click
}
