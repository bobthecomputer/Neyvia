import { isHtmlPage, splitMediaTime } from "./nxFileTargets.js";

// Only these formats open a player or the sandboxed HTML pane. An executable
// with a video-looking label must never become a game or media launch.
export function playableKind(asset) {
  const { path: file } = splitMediaTime(String(asset?.path || asset?.name || asset?.label || ""));
  if (isHtmlPage(file)) return "html";
  if (/\.(mp4|m4v|webm|mov|ogv)$/i.test(file)) return "video";
  if (/\.(mp3|wav|m4a|ogg|oga|flac|aac|opus)$/i.test(file)) return "audio";
  if (!asset?.path && asset?.mediaRef) {
    const type = String(asset.mime || asset.mediaType || asset.kind).split("/")[0];
    if (type === "video" || type === "audio") return type;
  }
  return "";
}

// Link only files observed in this chat; leave ambiguous basenames and code blocks intact.
export function outputLinks(assets = []) {
  const candidates = new Map();
  for (const asset of assets) for (const name of new Set([asset.name, asset.path].filter(Boolean))) {
    const list = candidates.get(name) || [];
    list.push(asset);
    candidates.set(name, list);
  }
  return new Map([...candidates].filter(([, rows]) => new Set(rows.map(row => row.path || row.mediaRef)).size === 1).map(([name, rows]) => [name, rows[0]]));
}
// Neyvia's own addresses start with a slash too; they are pages, not files.
const OWN_ADDRESS = /^\/(?:control|api)(?:[/?#]|$)/i;
/** The path in an agent's own link to a file on this PC, [name](C:/folder/name:12) or [name](src/name.py#L12); Markdown
 *  would drop its address, or ask Neyvia's service for a page of that name. A relative path belongs to the chat's folder. */
export function localFile(url) {
  const address = String(url || "").replace(/^file:\/\/(?:localhost)?(?=\/)/i, "").replace(/^\/(?=[a-z]:[\\/])/i, "");
  // Where in the file it points: :12, :12:5, #L12-L20 or #heading. A film's or sound's #t=5 stays.
  let decoded = address.replace(/(\S)#(?:L\d+.*|[\w-]+)$/i, "$1").replace(/^(.*[./\\][^:]*?):\d+(?::\d+)?$/, "$1");
  try { decoded = decodeURIComponent(decoded); } catch { /* a % in the name itself */ }
  if (!decoded || /^(?:[\\/]{2}|[?#]|www\.)/i.test(decoded) || OWN_ADDRESS.test(decoded)) return "";
  if (/^[a-z]:[\\/]./i.test(decoded)) return decoded;
  return /^(?:[a-z][\w+.-]*:|\/$|[\d.]+(?::|$))/i.test(decoded) ? "" : decoded;
}
/** The full path of a file named in a chat: a relative one starts at the chat's folder ("" when that is not known). */
export function fullPath(path, cwd) {
  if (!path || /^(?:[a-z]:[\\/]|[\\/]|~[\\/])/i.test(path)) return path || "";
  return cwd ? `${String(cwd).replace(/[\\/]$/, "")}/${path.replace(/^(?:\.[\\/])+/, "")}` : "";
}
export function remarkOutputLinks({ links }) {
  const names = [...links.keys()].sort((a, b) => b.length - a.length);
  const pattern = names.length ? new RegExp(names.map(name => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g") : null;
  const href = name => `#nx-output:${encodeURIComponent(name)}`;
  return tree => {
    const walk = node => {
      if (!node.children || ["link", "code", "html"].includes(node.type)) return;
      node.children = node.children.flatMap(child => {
        if (["link", "definition"].includes(child.type) && localFile(child.url)) return { ...child, url: href(localFile(child.url)) };
        if (child.type === "image" || child.type === "inlineCode") {
          const path = localFile(child.url || child.value);
          if (path && (child.type === "image" || playableKind({ path }) && /^(?:[a-z]:[\\/]|\/|\.{1,2}[\\/])/i.test(path))) {
            return { type: "link", url: href(path), children: [{ type: "text", value: child.alt || child.value || path.split(/[\\/]/).pop() }] };
          }
        }
        if (child.type === "inlineCode" && links.has(child.value)) return { type: "link", url: href(child.value), children: [{ type: "text", value: child.value }] };
        if (child.type !== "text" || !pattern) { walk(child); return child; }
        const value = child.value, parts = [];
        let from = 0;
        pattern.lastIndex = 0;
        for (const match of value.matchAll(pattern)) {
          const end = match.index + match[0].length;
          // A basename inside another filename or path is not the same file.
          if (/[\w./\\-]/.test(value[match.index - 1] || "") || /[\w/\\-]/.test(value[end] || "")) continue;
          if (match.index > from) parts.push({ type: "text", value: value.slice(from, match.index) });
          parts.push({ type: "link", url: href(match[0]), children: [{ type: "text", value: match[0] }] });
          from = end;
        }
        if (!from) return child;
        if (from < value.length) parts.push({ type: "text", value: value.slice(from) });
        return parts;
      });
    };
    walk(tree);
  };
}
