// Compare visible tile centres in a regular, centred grid. The observer
// provides unmodified RGBA bytes. No OCR, game-specific labels or memory.
import { sha } from "./browser.mjs";

export function layout(image, columns, rows, pitch) {
  const { width, height, data } = image;
  if (
    ![columns, rows].every((n) => Number.isInteger(n) && n >= 3 && n <= 10) ||
    ![width, height].every((n) => Number.isInteger(n) && n > 0 && n <= 2048) ||
    data.length !== width * height * 4
  )
    throw Error("Expected a bounded grid and RGBA image");
  if (!Number.isInteger(pitch) || pitch < 18 || columns * pitch > width || rows * pitch > height)
    throw Error("Invalid tile size");
  const radius = Math.min(32, Math.floor(pitch * 0.23)),
    pixels = Buffer.alloc(4 * radius * radius);
  const patches = [];
  for (let row = 0; row < rows; row++)
    for (let col = 0; col < columns; col++) {
      const x0 = Math.round((width + (2 * col + 1 - columns) * pitch) / 2) - radius;
      const y0 = Math.round((height + (2 * row + 1 - rows) * pitch) / 2) - radius;
      let i = 0;
      for (let y = y0; y < y0 + 2 * radius; y++)
        for (let x = x0; x < x0 + 2 * radius; x++) {
          const n = (y * width + x) * 4;
          pixels[i++] = Number(data[n] + data[n + 1] + data[n + 2] < 330);
        }
      patches.push(sha(pixels));
    }
  return patches;
}

export function shifts(columns, rows) {
  const all = [];
  for (const [axis, limit] of [
    ["row", rows],
    ["column", columns],
  ])
    for (let index = 0; index < limit; index++)
      for (const delta of [-1, 1]) all.push({ axis, index, delta });
  return all;
}

export function shifted(cells, columns, rows, { axis, index, delta }) {
  const row = axis === "row";
  const length = row ? columns : rows;
  if (
    !(row || axis === "column") ||
    !Number.isInteger(index) ||
    index < 0 ||
    index >= (row ? rows : columns) ||
    ![-1, 1].includes(delta) ||
    cells.length !== rows * columns
  )
    throw Error("Invalid grid change");
  const next = cells.slice();
  const address = (i) => (row ? index * columns + i : i * columns + index);
  for (let i = 0; i < length; i++) next[address((i + delta + length) % length)] = cells[address(i)];
  return next;
}

export function track(before, after, columns, rows, pitch) {
  if (before.width !== after.width || before.height !== after.height) throw Error("Canvas size changed");
  const start = layout(before, columns, rows, pitch);
  if (new Set(start).size !== start.length) return null;
  const observed = layout(after, columns, rows, pitch).map((hash) => start.indexOf(hash));
  const unknown = observed.indexOf(-1);
  // One cursor can obscure a tile. Infer it only from a unique remaining
  // patch. A duplicate visible tile is never considered a match.
  if (new Set(observed).size !== start.length) return null;
  if (unknown !== -1) observed[unknown] = start.findIndex((_, i) => !observed.includes(i));
  return { observed, unknown };
}

export function identify(before, after, columns, rows) {
  if (![columns, rows].every((n) => Number.isInteger(n) && n >= 3 && n <= 10))
    throw Error("Unsupported grid");
  const limit = Math.min(Math.floor(before.width / columns), Math.floor(before.height / rows), 128);
  const results = [];
  const start = Array.from({ length: columns * rows }, (_, i) => i);
  const choices = shifts(columns, rows).map((change) => ({
    change,
    state: shifted(start, columns, rows, change),
  }));
  for (let pitch = 18; pitch <= limit; pitch++) {
    const result = track(before, after, columns, rows, pitch);
    if (!result) continue;
    for (const { change, state } of choices)
      if (state.every((v, i) => result.observed[i] === v)) results.push({ change, pitch, ...result });
  }
  return results.length === 1 ? results[0] : null;
}
