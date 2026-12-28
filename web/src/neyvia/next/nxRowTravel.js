import { useLayoutEffect, useRef } from 'react';
import { SPRING } from './nxSpring.js';
import { reducedMotion } from './nxMorph.js';

/**
 * Home's rows keep their identity: a chat that goes from Working to Needs you, or ends, travels to its new place and its
 * neighbours close up after it, so nothing jumps. Nothing runs while no row changes group.
 */
export function useRowTravel(container) {
  const seen = useRef(null);
  useLayoutEffect(() => {
    const root = container.current, origin = root?.getBoundingClientRect();
    if (!origin) return;
    const rows = new Map();
    for (const element of root.querySelectorAll('[data-home-agent]')) {
      const box = element.getBoundingClientRect();
      if (box.height) rows.set(element.dataset.homeAgent, { element, x: box.left - origin.left, y: box.top - origin.top + root.scrollTop, group: element.closest('[data-home-group]')?.dataset.homeGroup });
    }
    const before = seen.current;
    seen.current = rows;
    if (!before?.size || reducedMotion() || ![...rows].some(([id, row]) => before.get(id)?.group !== row.group)) return;
    const { duration, ease } = SPRING.settle;
    const timing = { duration: duration * 1000, easing: Array.isArray(ease) ? `cubic-bezier(${ease.join(',')})` : 'ease-out' };
    for (const [id, row] of rows) {
      const was = before.get(id), dx = was ? was.x - row.x : 0, dy = was ? was.y - row.y : 0;
      if (!was) row.element.animate([{ opacity: 0 }, { opacity: 1 }], timing);
      else if (Math.abs(dx) + Math.abs(dy) > 1) row.element.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }], timing);
    }
  });
}
