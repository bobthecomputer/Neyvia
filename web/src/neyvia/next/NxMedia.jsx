import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, FileText, Play } from "lucide-react";

import { CloseButton, Icon, useFocusTrap } from "./nxPrimitives.jsx";
import { backendBase, callNx, isDesktopApp } from "./nxApi.js";
import { fullPath, playableKind } from "./nxOutputLinks.js";
import { getNx, isOtherPc } from "./nxStore.js";
import { os } from "./nxOsStore.js";
import { StoryVideo } from "./NxStoryVideo.jsx";

// Images in a chat: the user's pasted screenshots, images in replies, and
// tool screenshots. Transcripts carry a mediaRef (a hash of the image), not a
// URL. Browsers load it from the media route with their session cookie; the
// desktop app has no cookie there. A linked chat's media URL belongs to
// the other PC. In both cases read the bytes through the chat command.

const commandCache = new Map(); // session + content version -> shared URL, retained only while shown
const cacheKey = (sessionId, mediaRef) => JSON.stringify([sessionId, mediaRef]);

function commandUrl(sessionId, mediaRef) {
  const key = cacheKey(sessionId, mediaRef);
  let entry = commandCache.get(key);
  if (!entry || entry.failed) {
    entry ??= { users: 0, url: null, promise: null };
    entry.failed = false;
    entry.promise = callNx("connected_session_media_command", { id: sessionId, mediaRef })
      .then(found => {
        const bytes = Uint8Array.from(atob(found.data), char => char.charCodeAt(0));
        entry.url = URL.createObjectURL(new Blob([bytes], { type: found.mime }));
        return entry.url;
      }).catch(() => { entry.failed = true; return null; });
    commandCache.set(key, entry);
  }
  return entry.promise;
}

function release(sessionId, ref) {
  const key = cacheKey(sessionId, ref);
  const entry = commandCache.get(key);
  if (!entry) return;
  entry.users -= 1;
  // React can remount during the same tick. Retire only when nobody still displays these bytes.
  setTimeout(() => {
    if (entry.users > 0 || commandCache.get(key) !== entry) return;
    commandCache.delete(key);
    void entry.promise.then(url => { if (url) URL.revokeObjectURL(url); });
  }, 0);
}

/** The image address, or a promise for bytes requested through the chat. */
export function mediaSource(sessionId, attachment) {
  const ref = attachment?.mediaRef || attachment?.id;
  const served = !attachment?.url || String(attachment.url).startsWith("/api/");
  if (ref && sessionId && served && (isDesktopApp() || isOtherPc(sessionId))) return commandUrl(sessionId, ref);
  if (attachment?.url) return String(attachment.url).startsWith("/") ? `${backendBase()}${attachment.url}` : attachment.url;
  if (!ref || !sessionId) return null;
  return `${backendBase()}/api/connected/media?session=${encodeURIComponent(sessionId)}&media=${encodeURIComponent(ref)}`;
}

/**
 * Where an attachment's image loads from (null while it resolves, false when it can't be shown here).
 * `keepPrevious` is for a live frame that changes in place (live output, Play panel): the previous image's
 * address is returned until the next one has resolved, and on the desktop app its bytes are kept until then,
 * so the frame never blinks empty between versions (pair it with SwapImage, which waits for the decode).
 */
export function useSource(sessionId, attachment, { keepPrevious = false, attempt = 0 } = {}) {
  const ref = attachment?.mediaRef || attachment?.id;
  const url = attachment?.url;
  const identity = JSON.stringify([sessionId, ref, url, attempt]);
  const [source, setSource] = useState({ identity: null, url: null });
  const held = useRef(null); // keep the previous bytes until the next version has resolved
  useEffect(() => {
    let live = true;
    const initial = mediaSource(sessionId, { mediaRef: ref, url });
    const requested = initial && typeof initial.then === "function";
    if (requested) commandCache.get(cacheKey(sessionId, ref)).users += 1;
    const settle = found => {
      if (!live) return;
      setSource({ identity, url: found });
      if (held.current) { const [heldSession, heldRef] = held.current; held.current = null; release(heldSession, heldRef); }
    };
    if (requested) void initial.then(found => settle(found || false));
    else settle(initial || null);
    return () => {
      live = false;
      if (!requested) return;
      if (keepPrevious) {
        if (held.current) release(...held.current);
        held.current = [sessionId, ref];
      } else release(sessionId, ref);
    };
  }, [identity, sessionId, ref, url, keepPrevious]); // identity includes every source-changing field
  useEffect(() => () => { if (held.current) { release(...held.current); held.current = null; } }, []);
  if (source.identity === identity) return source.url;
  // Never render the previous version while the replacement is loading, unless the caller swaps in place.
  return keepPrevious && source.url ? source.url : null;
}

/** A full-size image; a small one (a sprite, an icon) is enlarged by whole steps so its pixels stay crisp. */
function FullImage({ src, alt }) {
  const [size, setSize] = useState(null);
  const onLoad = event => {
    const image = event.currentTarget;
    const { naturalWidth: width, naturalHeight: height } = image;
    if (!width || !height) return; // no intrinsic size (an SVG without one): show it as the browser lays it out
    // A smaller image grows to fill the room its CSS caps leave (gallery arrows and caption included). A tiny sprite
    // grows by whole steps and stays crisp; anything else scales smoothly.
    const style = getComputedStyle(image);
    const room = (value, fallback) => (Number.isFinite(parseFloat(value)) ? parseFloat(value) : fallback);
    const fit = Math.min(room(style.maxWidth, innerWidth - 48) / width, room(style.maxHeight, innerHeight - 100) / height);
    const pixel = Math.max(width, height) <= 128;
    const scale = pixel ? Math.floor(fit) : fit;
    setSize(scale > 1 ? { width: Math.round(width * scale), height: Math.round(height * scale), pixel } : null);
  };
  return <img src={src} alt={alt} onLoad={onLoad} className={size?.pixel ? "is-enlarged" : undefined} style={size ? { width: size.width, height: size.height } : undefined} />;
}

/** One gallery image, loaded from its attachment; the image the viewer was opened on shows its known address at once. */
function GalleryImage({ sessionId, entry, src: known }) {
  const loaded = useSource(sessionId, known ? null : entry.attachment);
  const src = known || loaded;
  if (src === false) return <p className="nx-media-missing">This image isn't available on this device.</p>;
  return src ? <FullImage src={src} alt={entry.alt} /> : <span className="nx-media-loading" aria-label="Loading image" />;
}

/**
 * An image full size, on a solid plate (the same surface as its thumbnail).
 * `items` (each { key, attachment, alt, caption }) and `index` make it a gallery of every image in the chat:
 * the arrows, the arrow keys and a swipe go to the previous or next one.
 */
export function Viewer({ src, alt, onClose, caption = null, items = null, index = 0, sessionId = null, children }) {
  const box = useRef(null);
  const gallery = Array.isArray(items) && items.length > 1 ? items : null;
  const [at, setAt] = useState(() => Math.min(Math.max(0, index), (gallery?.length || 1) - 1));
  const go = useCallback(step => setAt(current => (gallery ? (current + step + gallery.length) % gallery.length : current)), [gallery]);
  const swipe = useRef(null);
  useFocusTrap(box, true);
  useEffect(() => { box.current?.querySelector(".nx-media-close")?.focus(); }, []);
  useEffect(() => {
    const onKey = event => {
      if (event.key === "Escape") onClose();
      else if (gallery && event.key === "ArrowRight") { event.preventDefault(); go(1); }
      else if (gallery && event.key === "ArrowLeft") { event.preventDefault(); go(-1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, gallery, go]);
  const entry = gallery ? gallery[at] : null;
  const shownAlt = entry ? entry.alt : alt;
  const shownCaption = entry ? entry.caption : caption;
  const stop = event => event.stopPropagation();
  const onTouchStart = event => { const touch = event.touches[0]; swipe.current = touch ? { x: touch.clientX, y: touch.clientY } : null; };
  const onTouchEnd = event => {
    const start = swipe.current; const touch = event.changedTouches[0]; swipe.current = null;
    if (!gallery || !start || !touch) return;
    const dx = touch.clientX - start.x; const dy = touch.clientY - start.y;
    if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
  };
  // At the shell root, so no transformed message bubble can clip a fixed overlay.
  return createPortal(
    <div ref={box} className={`nx-media-viewer${gallery ? " is-gallery" : ""}`} role="dialog" aria-modal="true" aria-label={shownAlt}
      onClick={onClose} onTouchStart={onTouchStart} onTouchEnd={onTouchEnd}>
      <div className="nx-media-plate" onClick={stop}>
        {children || (entry ? <GalleryImage key={entry.key} sessionId={sessionId} entry={entry} src={at === index ? src : null} /> : <FullImage src={src} alt={alt} />)}
      </div>
      {shownCaption || gallery ? (
        <p className="nx-media-caption" onClick={stop}>
          {gallery ? <span className="nx-media-count">{at + 1} of {gallery.length}</span> : null}
          {shownCaption ? <span className="nx-media-caption-text">{shownCaption}</span> : null}
        </p>
      ) : null}
      {gallery ? (
        <>
          <button type="button" className="nx-media-step is-prev" aria-label="Previous image" onClick={event => { stop(event); go(-1); }}><Icon as={ChevronLeft} size={22} /></button>
          <button type="button" className="nx-media-step is-next" aria-label="Next image" onClick={event => { stop(event); go(1); }}><Icon as={ChevronRight} size={22} /></button>
        </>
      ) : null}
      <CloseButton size="lg" className="nx-media-close" label="Close" onClick={onClose} />
    </div>,
    document.querySelector(".nx") || document.body,
  );
}

// Every image attachment shown in each chat, so opening one can step through all of them in the order they appear.
const shownImages = new Map(); // sessionId -> Set of { element, entry }

function chatImages(sessionId) {
  const rows = [...(shownImages.get(sessionId) || [])].filter(row => row.element.current?.isConnected);
  rows.sort((a, b) => (a.element.current.compareDocumentPosition(b.element.current) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
  // The same image can show twice (in the thread and in a side card); the gallery lists it once.
  const seen = new Set();
  return rows.filter(row => !seen.has(row.entry.key) && seen.add(row.entry.key));
}

function ImageAttachment({ sessionId, item }) {
  const [attempt, setAttempt] = useState(0);
  const src = useSource(sessionId, item, { attempt });
  const [open, setOpen] = useState(null); // { items, index } while the viewer is open
  const [failed, setFailed] = useState(false);
  const element = useRef(null);
  const alt = item.label || "Attached image";
  useEffect(() => {
    const row = { element, entry: { key: item.mediaRef || item.id || item.url, attachment: item, alt, caption: item.label || null } };
    if (!shownImages.has(sessionId)) shownImages.set(sessionId, new Set());
    const rows = shownImages.get(sessionId);
    rows.add(row);
    return () => { rows.delete(row); if (!rows.size) shownImages.delete(sessionId); };
  }, [sessionId, item, alt]);
  if (src === false && isOtherPc(sessionId)) {
    return <div className="nx-picture-retry">
      <span>{alt} couldn’t load. Check the other computer’s connection and Neyvia version.</span>
      <button type="button" className="nx-attach-file" aria-label={`Retry picture: ${alt}`} onClick={() => setAttempt(n => n + 1)}>Retry picture</button>
    </div>;
  }
  if (failed || src === false || (!src && !item.mediaRef && !item.id)) {
    return <span className="nx-attach-file"><Icon as={FileText} size={13} />{item.label ? `${item.label}: this picture can't be shown. Its file may be gone.` : "This picture can't be shown. Its file may be gone."}</span>;
  }
  const show = () => {
    if (!src) return;
    const rows = chatImages(sessionId);
    const at = rows.findIndex(row => row.entry.key === (item.mediaRef || item.id || item.url));
    setOpen({ items: rows.map(row => row.entry), index: Math.max(0, at) });
  };
  return (
    <>
      <button ref={element} type="button" className={`nx-attach-image${src ? "" : " is-loading"}`} disabled={!src} onClick={show} aria-label={`Open ${alt}`}>
        {src ? <img src={src} alt={alt} loading="lazy" onError={() => setFailed(true)} /> : null}
      </button>
      {open ? <Viewer src={src} alt={alt} items={open.items} index={open.index} sessionId={sessionId} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

/** Open a file an agent named: a relative path starts at the chat's folder. */
export function showFile(kind, path, sessionId) {
  const full = fullPath(path, getNx().sessions[sessionId]?.cwd);
  if (full) os.showPane(kind, full);
  else os.notify({ level: "warning", message: "This link needs the full path to the file on the PC." });
}

/** Chat links and attachments share the same tap. Only an explicit tap loads
 * the bytes. A connected reference stays bound to its chat and content hash. */
export function PlayableLink({ asset, sessionId, children, className }) {
  const [open, setOpen] = useState(false);
  const kind = playableKind(asset);
  const name = asset.name || asset.label || asset.path?.split(/[\\/]/).pop() || kind;
  const show = event => {
    event.preventDefault();
    event.stopPropagation();
    if (kind !== "html" && asset.mediaRef && sessionId) return setOpen(true);
    showFile("artifact", asset.path, sessionId);
  };
  return <>
    <a className={className} href={"#output-" + encodeURIComponent(asset.mediaRef || asset.path)} onClick={show}>{children || name}</a>
    {open && <Viewer alt={name} onClose={() => setOpen(false)}>
      <StoryVideo asset={{ name, kind, mediaRef: asset.mediaRef }} sessionId={sessionId} />
    </Viewer>}
  </>;
}

/** Pictures from folded steps (screenshots, images an agent opened), newest last: a few, then the rest on request. */
export function StepPictures({ items, sessionId }) {
  const [all, setAll] = useState(false);
  const pictures = [...new Map(items.flatMap(item => (item.data?.attachments || []).filter(entry => entry.kind === "image"))
    .map(entry => [entry.mediaRef || entry.id || entry.url, entry])).values()];
  if (!pictures.length) return null;
  const shown = all ? pictures : pictures.slice(-3);
  return (
    <div className="nx-step-pictures">
      <Attachments items={shown} sessionId={sessionId} />
      {pictures.length > shown.length ? <button type="button" className="nx-attach-file" onClick={() => setAll(true)}>Show all {pictures.length} pictures</button> : null}
    </div>
  );
}

export function Attachments({ items, sessionId }) {
  if (!items?.length) return null;
  return (
    <div className="nx-attachments">
      {items.map(item => item.kind === "image" ? <ImageAttachment key={item.id} sessionId={sessionId} item={item} /> :
        playableKind(item) && (item.path || item.mediaRef) ? (
          <PlayableLink key={item.id} className="nx-attach-file" asset={item} sessionId={sessionId}>
            <Icon as={Play} size={14} />{item.label || item.name || "Play"}
          </PlayableLink>
        ) : (
        item.path ? <button key={item.id} type="button" className="nx-attach-file" onClick={() => showFile("file", item.path, sessionId)}><Icon as={FileText} size={13} />{item.label || "File"}</button> :
        <span key={item.id} className="nx-attach-file"><Icon as={FileText} size={13} />{item.label || "File"}</span>
      ))}
    </div>
  );
}
