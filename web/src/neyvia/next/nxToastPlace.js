// Where a notice stands: the first of three places in which it lies over nothing a person can press. Under the title bar
// on the right, as always; else the bottom right corner; else the empty middle of the title bar. With something to press
// in all three it takes the one with the least; the screen's main button counts for most, then a box to type in (the find box).

const PRESSABLE = "button, a[href], input, textarea, select, summary, [role=button], [role=option], [role=tab], [contenteditable=true]";
export const TOAST_PLACES = ["top", "bottom", "bar"];

const covers = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

// A heading may span a column even when its words occupy just the left half.
// Count individual lines, clipped to the heading (including its ellipsis).
function headlineBoxes(root, onTop) {
  const boxes = [];
  if (!document.createRange) return boxes;
  for (const node of root.querySelectorAll(".nx-overview-verdict h1, .nx-session-title")) {
    const area = onTop(node);
    if (!area) continue;
    const range = document.createRange();
    range.selectNodeContents(node.querySelector?.(".nx-session-title span") || node);
    for (const line of range.getClientRects()) {
      const rect = { left: Math.max(area.left, line.left), right: Math.min(area.right, line.right),
        top: Math.max(area.top, line.top), bottom: Math.min(area.bottom, line.bottom) };
      if (rect.left < rect.right && rect.top < rect.bottom) boxes.push({ rect, weight: 2 });
    }
  }
  return boxes;
}

// If the centre of the bar is occupied, use a free stretch beside the title.
// Treat stacked notices as one block so none can slide off the screen.
function freeBarOffset(root, notices, boxes) {
  if (!root.getBoundingClientRect || root.classList?.contains("is-phone")) return null;
  const bounds = root.getBoundingClientRect();
  const left = Math.min(...notices.map(rect => rect.left));
  const width = Math.max(...notices.map(rect => rect.right)) - left;
  const occupied = boxes.map(box => box.rect)
    .filter(box => notices.some(rect => rect.top < box.bottom && rect.bottom > box.top))
    .sort((a, b) => a.left - b.left);
  let start = bounds.left + 8, best = null;
  for (const box of [...occupied, { left: bounds.right, right: bounds.right }]) {
    const end = Math.min(bounds.right, box.left) - 8 - width;
    if (end >= start) {
      const shift = Math.max(start, Math.min(end, left)) - left;
      if (best === null || Math.abs(shift) < Math.abs(best)) best = shift;
    }
    start = Math.max(start, box.right + 8);
  }
  return best;
}

/** `host` is the notices' own box, standing in one of its places (`data-place`); it is moved through them and left in the best. */
export function placeToasts(host, root) {
  if (!host || !root) return;
  // Only what can be pressed now counts: a control under a window that covers the whole screen does not. The notices are
  // taken out while this is measured, so they do not stand in front of what they are measured against.
  host.style.display = "none";
  // Measure the screen without the space reserved by the previous pass.
  host.dataset.place = TOAST_PLACES[0];
  host.style.translate = "";
  const onTop = item => { const rect = item.getBoundingClientRect(); const hit = rect.width && rect.height && document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2); return hit && (hit === item || item.contains(hit)) ? rect : null; };
  const boxes = [...root.querySelectorAll(PRESSABLE)].filter(item => !host.contains(item) && !item.closest("[inert], [aria-hidden=true]"))
    .map(item => ({ rect: onTop(item), weight: item.matches(".nx-btn-primary") ? 4 : item.matches("input:not([type=checkbox], [type=radio]), textarea, [contenteditable=true]") ? 3 : 1 })).filter(item => item.rect);
  boxes.push(...headlineBoxes(root, onTop));
  // A persistent notice could otherwise sit over a message indefinitely.
  const sticky = host.dataset.sticky && !root.classList?.contains("is-phone");
  if (sticky) for (const thread of root.querySelectorAll(".nx-thread")) {
    const area = onTop(thread);
    if (!area) continue;
    const column = thread.querySelector(".nx-thread-col")?.getBoundingClientRect() || area;
    boxes.push({ rect: { left: column.left, right: column.right,
      top: Math.max(area.top, column.top), bottom: Math.min(area.bottom, column.bottom) }, weight: 1 });
  }
  host.style.display = "";
  let best = TOAST_PLACES[0], least = Infinity;
  for (const place of TOAST_PLACES) {
    host.dataset.place = place;
    const rects = [...host.children].map(child => child.getBoundingClientRect());
    const cost = boxes.reduce((sum, box) => sum + (rects.some(rect => covers(rect, box.rect)) ? box.weight : 0), 0);
    if (cost && place === "bar") {
      const shift = freeBarOffset(root, rects, boxes);
      if (shift !== null) { host.style.translate = `${shift}px`; return; }
    }
    if (cost < least) { best = place; least = cost; }
    if (!cost) break;
  }
  host.dataset.place = sticky && least ? "reserved" : best;
}
