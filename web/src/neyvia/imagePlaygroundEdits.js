// Image Studio revisions: per-layer adjustments, the edit snapshots undo/redo
// walks, and the one compositor the canvas export and the provider snapshot
// share, so what is exported is what the canvas shows.

export const ADJUSTMENTS = [
  { key: "brightness", label: "Brightness", min: 0, max: 200, step: 1, initial: 100, unit: "%" },
  { key: "contrast", label: "Contrast", min: 0, max: 200, step: 1, initial: 100, unit: "%" },
  { key: "saturate", label: "Saturation", min: 0, max: 200, step: 1, initial: 100, unit: "%" },
  { key: "hue", label: "Hue", min: -180, max: 180, step: 1, initial: 0, unit: "°" },
  { key: "blur", label: "Blur", min: 0, max: 20, step: 0.5, initial: 0, unit: "px" },
];

const clampTo = (value, { min, max, initial }) => {
  const number = Number(value);
  return Number.isFinite(number) ? Math.min(max, Math.max(min, number)) : initial;
};

/** A layer's adjustments with every value in range; missing ones are neutral. */
export function layerAdjust(layer) {
  const saved = layer?.adjust && typeof layer.adjust === "object" ? layer.adjust : {};
  return Object.fromEntries(ADJUSTMENTS.map(row => [row.key, clampTo(saved[row.key] ?? row.initial, row)]));
}

export const isAdjusted = layer =>
  Boolean(layer?.flipX || layer?.flipY) || ADJUSTMENTS.some(row => layerAdjust(layer)[row.key] !== row.initial);

/** One CSS/canvas filter string; "none" when nothing is adjusted (canvas and DOM read it the same way). */
export function layerFilter(layer) {
  const value = layerAdjust(layer);
  const parts = [];
  if (value.brightness !== 100) parts.push(`brightness(${value.brightness}%)`);
  if (value.contrast !== 100) parts.push(`contrast(${value.contrast}%)`);
  if (value.saturate !== 100) parts.push(`saturate(${value.saturate}%)`);
  if (value.hue !== 0) parts.push(`hue-rotate(${value.hue}deg)`);
  if (value.blur !== 0) parts.push(`blur(${value.blur}px)`);
  return parts.length ? parts.join(" ") : "none";
}

/** Style for an image layer's <img>: filter and mirror, so the selection outline stays sharp. */
export function layerImageStyle(layer) {
  const filter = layerFilter(layer);
  const flip = layer?.flipX || layer?.flipY ? `scale(${layer.flipX ? -1 : 1}, ${layer.flipY ? -1 : 1})` : undefined;
  return { filter: filter === "none" ? undefined : filter, transform: flip };
}

export function adjustPatch(layer, key, value) {
  const row = ADJUSTMENTS.find(item => item.key === key);
  return { adjust: { ...layerAdjust(layer), [key]: clampTo(value, row) } };
}

export const resetAdjustPatch = () => ({ adjust: undefined, flipX: false, flipY: false });

// ------------------------------------------------------------ edit snapshots

/** The part of the project an edit changes: layers and the canvas itself. Selection, prompt and notes are not edits. */
export function editableSnapshot(project) {
  return {
    layers: project.layers,
    selectedLayerId: project.selectedLayerId,
    canvas: { width: project.canvas.width, height: project.canvas.height, background: project.canvas.background },
  };
}

/** Same edit state? Image sources compare by reference so large data URLs are never re-serialised. */
export function sameEdit(a, b) {
  if (!a || !b) return false;
  if (a.layers === b.layers && a.canvas.width === b.canvas.width && a.canvas.height === b.canvas.height && a.canvas.background === b.canvas.background) return true;
  if (a.layers.length !== b.layers.length) return false;
  if (a.canvas.width !== b.canvas.width || a.canvas.height !== b.canvas.height || a.canvas.background !== b.canvas.background) return false;
  return a.layers.every((layer, index) => {
    const other = b.layers[index];
    if (layer === other) return true;
    if (layer.src !== other.src) return false;
    const { src: _a, ...restA } = layer;
    const { src: _b, ...restB } = other;
    return JSON.stringify(restA) === JSON.stringify(restB);
  });
}

/** Put a snapshot back without touching history, prompt, notes or the chosen model. */
export function restoreEditable(project, snapshot) {
  const sizeChanged = snapshot.canvas.width !== project.canvas.width || snapshot.canvas.height !== project.canvas.height;
  return {
    ...project,
    layers: snapshot.layers,
    selectedLayerId: snapshot.layers.some(layer => layer.id === project.selectedLayerId) ? project.selectedLayerId : snapshot.selectedLayerId,
    canvas: { ...project.canvas, ...snapshot.canvas },
    provider: sizeChanged ? { ...project.provider, size: `${snapshot.canvas.width}x${snapshot.canvas.height}` } : project.provider,
  };
}

// ------------------------------------------------------------ compositor

function shapeFill(ctx, layer) {
  const fill = String(layer.fill || "rgba(255,255,255,.16)");
  if (!fill.startsWith("linear-gradient(")) return fill;
  // Split stops outside colour-function parentheses; match the CSS layers already use.
  const parts = fill.slice(16, -1).split(/,(?![^()]*\))/).map(part => part.trim());
  const angle = parts[0].match(/^(-?[\d.]+)deg$/);
  if (angle) parts.shift();
  const radians = (angle ? Number(angle[1]) : 180) * Math.PI / 180;
  const dx = Math.sin(radians), dy = -Math.cos(radians);
  const length = Math.abs(layer.width * dx) + Math.abs(layer.height * dy);
  const gradient = ctx.createLinearGradient(-dx * length / 2, -dy * length / 2, dx * length / 2, dy * length / 2);
  parts.forEach((part, index) => {
    const stop = part.match(/^(.*)\s+([\d.]+)%$/);
    gradient.addColorStop(stop ? Number(stop[2]) / 100 : index / (parts.length - 1), stop ? stop[1] : part);
  });
  return gradient;
}

const loadImage = src => new Promise(resolve => {
  const img = new Image();
  img.onload = () => resolve(img);
  img.onerror = () => resolve(null);
  img.src = src;
});

/**
 * Draw the visible layers onto a new canvas at `scale`. Returns the canvas and the names of
 * image layers that couldn't be read, so a caller never reports a partial picture as complete.
 */
export async function composeCanvas(project, { scale = 1 } = {}) {
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(project.canvas.width * scale));
  canvas.height = Math.max(1, Math.round(project.canvas.height * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("This browser can't draw a canvas.");
  const filters = "filter" in ctx;
  const skipped = [];
  let unfiltered = false;
  ctx.scale(scale, scale);
  ctx.fillStyle = project.canvas.background;
  ctx.fillRect(0, 0, project.canvas.width, project.canvas.height);
  for (const layer of project.layers.filter(row => row.visible !== false)) {
    const img = layer.type === "image" && layer.src ? await loadImage(layer.src) : null;
    if (layer.type === "image" && !img) { skipped.push(layer.name || "Image layer"); continue; }
    ctx.save();
    ctx.globalCompositeOperation = layer.blendMode === "normal" || !layer.blendMode ? "source-over" : layer.blendMode;
    ctx.globalAlpha = layer.opacity ?? 1;
    ctx.translate(layer.x + layer.width / 2, layer.y + layer.height / 2);
    ctx.rotate(((layer.rotation || 0) * Math.PI) / 180);
    if (layer.type === "shape") {
      const radius = Math.min(Math.max(layer.radius ?? 24, 0), Math.min(layer.width, layer.height) / 2);
      ctx.fillStyle = shapeFill(ctx, layer);
      ctx.beginPath();
      ctx.roundRect(-layer.width / 2, -layer.height / 2, layer.width, layer.height, radius);
      ctx.fill();
    } else if (img) {
      // As the canvas shows it: rounded corners, and the picture covering its box (object-fit: cover).
      const radius = Math.min(Math.max(layer.radius ?? 12, 0), Math.min(layer.width, layer.height) / 2);
      ctx.beginPath();
      ctx.roundRect(-layer.width / 2, -layer.height / 2, layer.width, layer.height, radius);
      ctx.clip();
      const filter = layerFilter(layer);
      if (filter !== "none") { if (filters) ctx.filter = filter; else unfiltered = true; }
      ctx.scale(layer.flipX ? -1 : 1, layer.flipY ? -1 : 1);
      const cover = Math.max(layer.width / img.naturalWidth, layer.height / img.naturalHeight);
      const sw = layer.width / cover, sh = layer.height / cover;
      ctx.drawImage(img, (img.naturalWidth - sw) / 2, (img.naturalHeight - sh) / 2, sw, sh, -layer.width / 2, -layer.height / 2, layer.width, layer.height);
    }
    ctx.restore();
  }
  return { canvas, skipped, unfiltered };
}

export const EXPORT_FORMATS = [
  { id: "png", label: "PNG", mime: "image/png", lossy: false },
  { id: "jpeg", label: "JPEG", mime: "image/jpeg", lossy: true },
  { id: "webp", label: "WebP", mime: "image/webp", lossy: true },
];
export const EXPORT_SCALES = [0.5, 1, 2];

const EXTENSIONS = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp" };

export function exportFileName(base, mime, date = new Date()) {
  const stem = String(base || "image").replace(/\.[a-z0-9]+$/i, "").replace(/[^\w.-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "image";
  const stamp = date.toISOString().slice(0, 16).replace(/[-:]/g, "").replace("T", "-");
  return `${stem}-${stamp}.${EXTENSIONS[mime] || "png"}`;
}

/**
 * Render and hand the file to the browser's download. Reads back the real encoded type,
 * since a browser that can't write WebP quietly writes PNG instead.
 */
export async function exportComposite(project, { format = "png", scale = 1, quality = 0.92, name = "image" } = {}) {
  const wanted = EXPORT_FORMATS.find(row => row.id === format) || EXPORT_FORMATS[0];
  const { canvas, skipped, unfiltered } = await composeCanvas(project, { scale });
  if (skipped.length || unfiltered) {
    throw new Error(skipped.length ? `Export stopped because these image layers could not be read: ${skipped.join(", ")}. Reopen or hide them and try again.`
      : "This browser cannot export your adjustments. Use a browser with canvas filter support; your edits have not been changed.");
  }
  let blob;
  try {
    blob = await new Promise((resolve, reject) => canvas.toBlob(value => (value ? resolve(value) : reject(new Error("The browser returned an empty file."))), wanted.mime, wanted.lossy ? quality : undefined));
  } catch (failure) {
    if (failure?.name === "SecurityError") throw new Error("The browser won't let this page read one of the images (it comes from another address), so it can't be exported.");
    throw failure;
  }
  const fileName = exportFileName(name, blob.type, new Date());
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
  return { fileName, bytes: blob.size, type: blob.type, wantedType: wanted.mime, width: canvas.width, height: canvas.height, skipped, unfiltered };
}

/** Fit an image of natural size w×h inside the canvas, centred, never upscaled. */
export function fitLayerBox(canvas, width, height) {
  const scale = Math.min(1, canvas.width / width, canvas.height / height);
  const w = Math.round(width * scale), h = Math.round(height * scale);
  return { x: Math.round((canvas.width - w) / 2), y: Math.round((canvas.height - h) / 2), width: w, height: h };
}
