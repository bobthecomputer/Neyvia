// Motion's existing preset API, backed by the same CSS source of truth as
// controls and cards. Read on use, after styles load, not at module startup.
// MotionConfig in NxShell still owns OS/app reduced-motion preferences.
// Rows ask for it on every draw, and reading a style makes the browser lay the page out first: one read serves 2 s.
const read = new Map();
function preset(phase) {
  const kept = read.get(phase);
  if (kept && performance.now() - kept.at < 2000) return kept.value;
  const value = readPreset(phase);
  read.set(phase, { at: performance.now(), value });
  return value;
}
function readPreset(phase) {
  const style = typeof document === 'undefined' ? null : getComputedStyle(document.documentElement);
  const time = style?.getPropertyValue(`--nx-duration-${phase}`).trim() || '0ms';
  const curve = style?.getPropertyValue(`--nx-ease-${phase}`).match(/cubic-bezier\(([^)]+)\)/)?.[1].split(',').map(Number);
  return { type: 'tween', duration: parseFloat(time) / (time.endsWith('ms') ? 1000 : 1), ease: curve?.length === 4 ? curve : 'easeOut' };
}
export const SPRING = {
  get snappy() { return preset('exit'); },
  get settle() { return preset('settle'); },
};
