// Neyvia bridge to tasteskill v2's inspector rules (MIT, Leonxlnx; vendored in third_party/taste_skill, see NOTICE.md).
// The page is rendered in Neyvia's own headless renderer (neyvia_design_taste.check); this file only hands over the
// in-page measuring functions and judges what they measured.
//   node design_taste_rules.mjs <skillDir> sources        -> {"probe": "<fn source>", "frame": "<fn source>"}
//   node design_taste_rules.mjs <skillDir> judge < input   -> {"findings": [...]}
// input: {"allow": [...], "viewports": [{"width", "metrics", "frames": [frame()...], "motion": {...} | null}]}
// The frame-based findings (covered and clipped text, empty screens, long pins, a still page) follow the vendored
// version's scripts/inspect.mjs; everything else is lib/rules.mjs judge() unchanged.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [skillDir, mode] = process.argv.slice(2);
if (!skillDir || !['sources', 'judge'].includes(mode)) { console.error('usage: design_rules.mjs <skillDir> sources|judge'); process.exit(2); }
const lib = (name) => pathToFileURL(join(skillDir, 'scripts', 'lib', name)).href;
const { probe, frame } = await import(lib('probe.mjs'));
// This function runs inside the rendered document alongside the vendored probe.
function repetition(metrics) {
  const visible = el => el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) &&
    el.getBoundingClientRect().width > 1 && el.getBoundingClientRect().height > 1;
  const controls = [...document.querySelectorAll('a[href],button,[role="button"]')].filter(visible);
  const textControls = controls.filter(el => /\p{L}/u.test(el.innerText || ''));
  const arrow = /[→↗➔➜⟶]/u;
  const arrows = textControls.filter(el =>
    arrow.test(el.innerText + getComputedStyle(el, '::after').content + getComputedStyle(el, '::before').content) ||
    !!el.querySelector('svg[class*="arrow" i],svg[data-icon*="arrow" i]'));
  // A repeated caption on a moving strip can be ornamental, or useful live information.
  const bands = [...document.querySelectorAll('div,ul,section,marquee')].filter(el => {
    if (el.children.length < 2 || el.children.length > 200 || !visible(el)) return false;
    const box = el.getBoundingClientRect();
    if (box.height > innerHeight / 5 || box.width < innerWidth / 2) return false;
    const parts = [...el.children].filter(c => visible(c) && c.textContent.trim());
    if (parts.length < 2) return false;
    const labels = parts.map(c => c.textContent.trim().replace(/\s+/g, ' '));
    const first = parts[0].getBoundingClientRect(), last = parts.at(-1).getBoundingClientRect();
    if (Math.abs(first.top - last.top) > first.height / 2 || last.left <= first.left) return false;
    return labels.some((label, index) => index > 0 && label === labels[0] &&
      labels.length >= index * 2 && labels.every((value, i) => value === labels[i % index]));
  });
  return {eyebrows: metrics.eyebrows.length, numberedLabels: metrics.numbered.length,
    textControls: textControls.length, arrowControls: arrows.length, repeatedBands: bands.length};
}
// Where the brief's working surface starts: the first control outside the header, navigation and footer, measured
// from the top of the document, and the page's visible words (the builder's look matches the brief's facts in them).
function firstScreen() {
  const visible = el => el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) &&
    el.getBoundingClientRect().width > 1 && el.getBoundingClientRect().height > 1;
  const chrome = el => !!el.closest('header,nav,footer,[role="banner"],[role="navigation"],[role="contentinfo"]');
  const buttonLike = el => { const s = getComputedStyle(el); return parseFloat(s.paddingTop) >= 6 &&
    (s.backgroundColor !== 'rgba(0, 0, 0, 0)' || parseFloat(s.borderTopWidth) > 0); };
  const fields = 'input:not([type=hidden]),select,textarea,button,summary,[role="button"],[role="radio"],[role="tab"],[role="switch"],[role="slider"],[role="checkbox"]';
  const controls = [...document.querySelectorAll(fields + ',a[href]')]
    .filter(el => visible(el) && !chrome(el) && (el.tagName !== 'A' || buttonLike(el)));
  const name = el => (el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText) ||
    el.innerText || el.value || el.placeholder || el.tagName).trim().replace(/\s+/g, ' ').slice(0, 60);
  const top = el => Math.round(el.getBoundingClientRect().top + scrollY);
  const first = controls.sort((a, b) => top(a) - top(b))[0];
  const text = (document.body && document.body.innerText) || '';
  return {firstControl: first ? {top: top(first), name: name(first)} : null, controls: controls.length,
    viewport: [innerWidth, innerHeight], replacementChars: (text.match(/\uFFFD|\u00C3[\u0080-\u00BF]|\u00E2\u20AC/g) || []).length,
    text: text.replace(/[ \t]+/g, ' ').slice(0, 12000)};
}
if (mode === 'sources') {
  const source = `() => {const m = (${probe.toString()})(); m.repetition = (${repetition.toString()})(m); m.firstScreen = (${firstScreen.toString()})(); return m;}`;
  console.log(JSON.stringify({probe: source, frame: frame.toString()}));
  process.exit(0);
}
const { judge } = await import(lib('rules.mjs'));
const { readChecks } = await import('./third_party/taste_skill/scripts/lib/rules.mjs');

const input = JSON.parse(readFileSync(0, 'utf8'));
const allow = [...(input.allow || []), ...(input.onPurpose || [])];
const checks = readChecks(new URL('../../manuals/cl/taste.cl', import.meta.url));
const MOTION_MIN = 8, MOTION_GOOD = 16;
const all = [];
for (const v of input.viewports || []) {
  const w = v.width;
  const out = judge(v.metrics, { width: w, allow: [], checks });
  const repeat = v.metrics.repetition;
  if (repeat?.arrowControls >= 3 && repeat.arrowControls * 4 >= repeat.textControls * 3)
    out.push({level: 'WARN', id: 'repeated-arrows', width: w,
      message: `${repeat.arrowControls} of ${repeat.textControls} labelled controls carry arrows.`});
  if (repeat?.repeatedBands)
    out.push({level: 'WARN', id: 'repeated-ticker', width: w,
      message: `${repeat.repeatedBands} ticker or marquee regions repeat the same text.`});
  const frames = (v.frames || []).filter(Boolean);
  const each = (key) => [...new Map(frames.flatMap((f, i) => (f[key] || []).map((c) => [c.text, { ...c, screen: i + 1 }]))).values()];
  const covered = each('covered');
  if (covered.length) out.push({ level: 'FAIL', id: 'covered-text', width: w, message: 'Large text lies under another element at some scroll position: ' + covered.slice(0, 4).map((c) => `"${c.text}" (screen ${c.screen}, ${Math.round(c.share * 100)}% hidden)`).join('; '), fix: '' });
  const clipped = each('clipped');
  if (clipped.length) out.push({ level: 'FAIL', id: 'clipped-text', width: w, message: 'Large text is cut off along its top by the box that holds it: ' + clipped.slice(0, 3).map((c) => `"${c.text}" (screen ${c.screen})`).join('; '), fix: '' });
  const over = each('pinnedOver');
  if (over.length) out.push({ level: 'WARN', id: 'pinned-over-picture', width: w, message: 'Pinned large text slides across pictures while the page scrolls: ' + over.slice(0, 3).map((c) => `"${c.text}" (screen ${c.screen})`).join('; '), fix: '' });
  const runs = new Map();
  (v.frames || []).forEach((f, i) => { for (const t of f?.big || []) { const r = runs.get(t) || { start: i, last: i - 1, best: 0 }; if (r.last === i - 1) r.last = i; else { r.start = i; r.last = i; } r.best = Math.max(r.best, r.last - r.start + 1); runs.set(t, r); } });
  const longPins = [...runs.entries()].filter(([, r]) => r.best >= 3);
  if (w >= 1100 && longPins.length) out.push({ level: 'WARN', id: 'long-pin', width: w, message: `The same large text stays on screen for ${Math.max(...longPins.map(([, r]) => r.best))} screens in a row: ` + longPins.slice(0, 2).map(([t]) => `"${t}"`).join('; '), fix: '' });
  const m = v.motion;
  if (w >= 1100 && m) {
    const moving = m.elements + (m.playingVideos || 0) * 4;
    if (moving < MOTION_MIN) out.push({ level: 'FAIL', id: 'still-page', width: w, message: `Only ${m.elements} element(s) moved while the page loaded and scrolled.`, fix: '' });
    else if (moving < MOTION_GOOD) out.push({ level: 'WARN', id: 'still-page', width: w, message: `Little motion: ${m.elements} element(s) moved while the page loaded and scrolled.`, fix: '' });
  }
  const empty = (v.frames || []).map((f, i) => ({ f, i })).filter(({ f }) => f && f.filled < 0.2);
  if (w >= 1100 && empty.length >= 2) out.push({ level: 'FAIL', id: 'empty-screens', width: w, message: `${empty.length} of ${(v.frames || []).length} desktop screens are almost empty ground: screens ${empty.map(({ i }) => i + 1).join(', ')}.`, fix: '' });
  all.push(...out);
}
// one row per rule and level; the other widths are noted (headline lines and overflow stay per width)
const merged = [];
for (const raw of all) {
  const policy = checks[raw.id] || {kind:'unusual', advice:''};
  const f = {...raw, kind:policy.kind, silenced:allow.includes(raw.id), fix:policy.advice};
  if (f.kind === 'unusual' || f.silenced) f.level = 'WARN';
  const same = merged.find((x) => x.id === f.id && x.level === f.level);
  if (same && f.id !== 'headline-lines' && f.id !== 'overflow') { same.alsoAt = [...(same.alsoAt || []), f.width]; continue; }
  merged.push(f);
}
console.log(JSON.stringify({ findings: merged }));
