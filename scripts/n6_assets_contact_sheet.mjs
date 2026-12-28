// Contact sheet of every mark and icon the control UI draws (proof/n6-cloud/assets/contact-sheet.png):
// the app icons (favicon, PWA, maskable, apple-touch), the Neyvia sun mark and its North Star variant, every
// provider mark, and every Lucide icon the UI imports, on Morning (light), Forest (dark) and North Star panels
// using the real theme CSS, at 1x (left) and 2x (right) device pixels.
//
//   node scripts/n6_assets_contact_sheet.mjs [--out proof/n6-cloud/assets]
//
// The components are the real ones (ProviderMark, NorthStarMark, lucide-react), bundled with esbuild and
// rendered to static markup; nothing is redrawn by hand.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "esbuild";
import { chromium } from "playwright";

const repo = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const next = path.join(repo, "web/src/neyvia/next");
const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) => (value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs), []));
const out = path.resolve(args.out || path.join(repo, "proof/n6-cloud/assets"));
fs.mkdirSync(out, { recursive: true });

// Every Lucide icon the UI imports, by its exported name.
const lucide = new Set();
for (const file of fs.readdirSync(next, { recursive: true })) {
  if (!/\.(jsx?|mjs)$/.test(file) || /\.test\./.test(file)) continue;
  const text = fs.readFileSync(path.join(next, file), "utf8");
  for (const match of text.matchAll(/import\s*\{([^}]*)\}\s*from\s*["']lucide-react["']/g)) {
    for (const part of match[1].split(",")) { const name = part.trim().split(/\s+as\s+/)[0]; if (/^[A-Z]/.test(name)) lucide.add(name); }
  }
}
const icons = [...lucide].sort();

const work = fs.mkdtempSync(path.join(os.tmpdir(), "nx-sheet-"));
const entry = path.join(work, "entry.jsx");
fs.writeFileSync(entry, `
import { renderToStaticMarkup } from "react-dom/server";
import * as L from "lucide-react";
import { ProviderMark, providerMarkIds } from ${JSON.stringify(path.join(next, "ProviderMark.jsx"))};
import { NorthStarMark } from ${JSON.stringify(path.join(next, "NxNeyviaMark.jsx"))};
const html = node => renderToStaticMarkup(node);
export const marks = providerMarkIds.map(id => ({ id, small: html(<ProviderMark id={id} size={16} />), large: html(<ProviderMark id={id} size={32} />) }));
export const northStar = { small: html(<NorthStarMark size={16} />), large: html(<NorthStarMark size={32} />) };
export const icons = ${JSON.stringify(icons)}.filter(name => L[name]).map(name => { const Glyph = L[name]; return { name, svg: html(<Glyph size={16} strokeWidth={1.75} aria-hidden="true" />) }; });
`);
await build({ entryPoints: [entry], bundle: true, platform: "node", format: "esm", outfile: path.join(work, "bundle.mjs"), jsx: "automatic",
  loader: { ".css": "empty", ".svg": "dataurl", ".png": "dataurl", ".jpg": "dataurl", ".webp": "dataurl" }, nodePaths: [path.join(repo, "node_modules")], logLevel: "error",
  // The OS store subscribes to the live shell; a static render only needs the theme it reads.
  plugins: [{ name: "static-os", setup(on) {
    on.onResolve({ filter: /nxOsStore\.js$/ }, () => ({ path: "nx-static-os", namespace: "nx-static" }));
    on.onLoad({ filter: /.*/, namespace: "nx-static" }, () => ({ contents: "export const useOs = select => select({ theme: 'light' }); export const os = {};", loader: "js" }));
  } }],
  banner: { js: "import { createRequire as __nxRequire } from 'node:module'; const require = __nxRequire(import.meta.url);" } });
const rendered = await import(pathToFileURL(path.join(work, "bundle.mjs")).href);

const css = ["nxTokens.css", "nxThemes.css", "providerMark.css"].map(file => fs.readFileSync(path.join(next, file), "utf8")).join("\n");
const publicIcons = [["Favicon (SVG)", "neyvia-mark.svg"], ["PWA 192", "neyvia-192.png"], ["PWA 512", "neyvia-512.png"], ["Maskable 192", "neyvia-maskable-192.png"],
  ["Maskable 512", "neyvia-maskable-512.png"], ["iOS 180", "neyvia-apple-touch-180.png"], ["Badge 96 (white, on a chip)", "neyvia-badge-96.png"]];
const iconUrl = file => pathToFileURL(path.join(repo, "web/public/icons", file)).href;
const panel = (theme, name) => `
<section class="nx sheet" data-nx-theme="${theme}">
  <h2>${name}</h2>
  <h3>App icons, shown at 16, 32 and 64 px (the maskable icon with its 80% safe zone)</h3>
  <div class="row">${publicIcons.map(([label, file]) => `<figure><div class="sizes">${[16, 32, 64].map(px => `<img src="${iconUrl(file)}" width="${px}" height="${px}" alt=""${file.includes("badge") ? ' class="badge"' : ""}>`).join("")}${file.includes("maskable") ? `<span class="mask"><img src="${iconUrl(file)}" width="64" height="64" alt=""></span>` : ""}</div><figcaption>${label}</figcaption></figure>`).join("")}</div>
  <h3>Marks, 16 and 32 px</h3>
  <div class="grid marks">${rendered.marks.map(mark => `<figure><div class="sizes">${mark.small}${mark.large}</div><figcaption>${mark.id}</figcaption></figure>`).join("")}
    <figure><div class="sizes">${rendered.northStar.small}${rendered.northStar.large}</div><figcaption>neyvia (North Star)</figcaption></figure></div>
  <h3>Interface icons (Lucide, stroke 1.75), 16 px — ${rendered.icons.length} in use</h3>
  <div class="grid icons">${rendered.icons.map(icon => `<figure>${icon.svg}<figcaption>${icon.name}</figcaption></figure>`).join("")}</div>
</section>`;
const page = `<!doctype html><meta charset="utf-8"><style>${css}
  body { margin: 0; font: 11px/1.3 system-ui, sans-serif; background: #888; }
  .sheet.nx { position: static; inset: auto; display: block; overflow: visible; }
  .sheet { padding: 16px 18px 20px; background: var(--nx-bg); color: var(--nx-text); width: 1180px; }
  .sheet h2 { margin: 0 0 6px; font-size: 15px; } .sheet h3 { margin: 14px 0 8px; font-size: 11px; font-weight: 600; color: var(--nx-muted); }
  .row { display: flex; gap: 22px; flex-wrap: wrap; } .grid { display: grid; gap: 8px 6px; }
  .grid.marks { grid-template-columns: repeat(9, 1fr); } .grid.icons { grid-template-columns: repeat(12, 1fr); }
  figure { margin: 0; display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0; }
  figcaption { font-size: 9px; color: var(--nx-muted); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sizes { display: flex; align-items: center; gap: 8px; color: var(--nx-text); }
  .icons svg { color: var(--nx-text); }
  .badge { background: var(--nx-muted); border-radius: 50%; padding: 2px; }
  .mask { display: inline-block; width: 64px; height: 64px; border-radius: 50%; overflow: hidden; clip-path: circle(40% at 50% 50%); }
</style><body>${panel("light", "Morning (light)")}${panel("dark", "Forest (dark)")}${panel("star", "North Star")}</body>`;
const pagePath = path.join(work, "sheet.html");
fs.writeFileSync(pagePath, page);

const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_PATH || "/opt/pw-browsers/chromium", args: ["--no-sandbox", "--allow-file-access-from-files"] });
const shots = [];
for (const scale of [1, 2]) {
  const context = await browser.newContext({ viewport: { width: 1180, height: 900 }, deviceScaleFactor: scale });
  const tab = await context.newPage();
  await tab.goto(pathToFileURL(pagePath).href);
  await tab.waitForLoadState("networkidle");
  const file = path.join(out, `contact-sheet-${scale}x.png`);
  await tab.screenshot({ path: file, fullPage: true });
  shots.push(file);
  await context.close();
}
// One sheet: 1x on the left, 2x on the right, each at its own device pixels.
const join = await browser.newContext({ viewport: { width: 1180 * 3 + 20, height: 900 }, deviceScaleFactor: 1 });
const tab = await join.newPage();
await tab.setContent(`<body style="margin:0;display:flex;gap:20px;align-items:flex-start;background:#666">${shots.map(file => `<img src="data:image/png;base64,${fs.readFileSync(file).toString("base64")}">`).join("")}</body>`);
await tab.waitForTimeout(300);
await tab.screenshot({ path: path.join(out, "contact-sheet.png"), fullPage: true });
await browser.close();
fs.rmSync(work, { recursive: true, force: true });
console.log(JSON.stringify({ marks: rendered.marks.length + 1, icons: rendered.icons.length, files: ["contact-sheet.png", ...shots.map(file => path.basename(file))] }));
