import { useRef, useState } from "react";

export function normalizedRegion(a, b) {
  if (!a || !b) return null;
  const x = Math.max(0, Math.min(1, Math.min(a.x, b.x))), y = Math.max(0, Math.min(1, Math.min(a.y, b.y)));
  const w = Math.min(1 - x, Math.abs(a.x - b.x)), h = Math.min(1 - y, Math.abs(a.y - b.y));
  return w >= .03 && h >= .03 ? { x, y, w, h } : null;
}

// Capture handlers prevent a selection gesture from reaching the controlled app.
export function useWatchRegion(canvas) {
  const [picking, setPicking] = useState(false), [region, setRegion] = useState(null), [draft, setDraft] = useState(null);
  const start = useRef(null);
  const point = event => { const r = canvas.current?.getBoundingClientRect(); return r?.width && r?.height ? { x: (event.clientX - r.left) / r.width, y: (event.clientY - r.top) / r.height } : null; };
  const capture = event => { if (!picking || !canvas.current?.contains(event.target)) return false; event.preventDefault(); event.stopPropagation(); return true; };
  return { picking, region, draft,
    pick: () => { setRegion(null); setDraft(null); setPicking(true); },
    reset: () => { setRegion(null); setDraft(null); setPicking(false); },
    style: region ? { transformOrigin: "0 0", transform: `scale(${1 / Math.max(region.w, region.h)}) translate(${-region.x * 100}%, ${-region.y * 100}%)` } : {},
    handlers: {
      onPointerDownCapture: event => { if (!capture(event)) return; start.current = point(event); canvas.current?.setPointerCapture(event.pointerId); },
      onPointerMoveCapture: event => { if (!capture(event) || !start.current) return; setDraft(normalizedRegion(start.current, point(event))); },
      onPointerUpCapture: event => { if (!capture(event)) return; const next = normalizedRegion(start.current, point(event)); start.current = null; setDraft(null); if (next) { setRegion(next); setPicking(false); } },
      onClickCapture: capture,
    },
  };
}
