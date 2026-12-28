// Rasterises the Neyvia sun mark SVGs into the PNG sources the app ships.
// Run after `python scripts/brand/neyvia_sun_mark.py`; then `npx tauri icon` builds ICO/ICNS and the
// mobile sets from the two 1024 sources (see docs/NEYVIA_BRAND.md).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = file => fs.readFileSync(path.join(root, file), "utf8");

const jobs = [
  // Desktop: the disc alone on transparent, so the taskbar shows a sun, not a tile.
  { svg: "src-tauri/icons/neyvia-icon.svg", out: "src-tauri/icons/neyvia-desktop-1024.png", size: 1024 },
  // Mobile stores want an opaque tile.
  { svg: "docs/brand/neyvia-app-icon-light.svg", out: "src-tauri/icons/neyvia-mobile-1024.png", size: 1024, opaque: true },
  { svg: "docs/brand/neyvia-app-icon-light.svg", out: "web/public/icons/neyvia-192.png", size: 192 },
  { svg: "docs/brand/neyvia-app-icon-light.svg", out: "web/public/icons/neyvia-512.png", size: 512 },
  { svg: "docs/brand/neyvia-app-icon-maskable.svg", out: "web/public/icons/neyvia-maskable-512.png", size: 512, opaque: true },
  // Android launchers ask for a 192 maskable icon too; iOS takes an opaque, full-bleed 180.
  { svg: "docs/brand/neyvia-app-icon-maskable.svg", out: "web/public/icons/neyvia-maskable-192.png", size: 192, opaque: true },
  { svg: "docs/brand/neyvia-app-icon-touch.svg", out: "web/public/icons/neyvia-apple-touch-180.png", size: 180, opaque: true },
  // Android draws a notification badge from the alpha channel only: the sun disc in white, the tree cut out.
  { svg: "docs/brand/neyvia-sun-mark.svg", out: "web/public/icons/neyvia-badge-96.png", size: 96, badge: true },
];
// --only <text>: rasterise just the outputs whose path contains <text> (adding one icon re-encodes no other).
const only = process.argv.includes("--only") ? process.argv[process.argv.indexOf("--only") + 1] : "";

const installed = [process.env.CHROMIUM_PATH, chromium.executablePath(), "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find(file => file && fs.existsSync(file));
const browser = await chromium.launch(installed ? { executablePath: installed } : {});
try {
  for (const job of jobs.filter(job => !only || job.out.includes(only))) {
    const page = await browser.newPage({ viewport: { width: job.size, height: job.size }, deviceScaleFactor: 1 });
    const svg = read(job.svg).replace("<svg ", `<svg width="${job.size}" height="${job.size}" `);
    await page.setContent(`<html><body style="margin:0;background:${job.opaque ? "#fbf6ec" : "transparent"}">${svg}</body></html>`);
    if (job.badge) await page.evaluate(async size => {
      // Keep the bright sunset as white and drop the dark ink, so the silhouette reads at 24 dp.
      const source = document.querySelector("svg");
      const image = new Image();
      image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(source))}`;
      await image.decode();
      const canvas = Object.assign(document.createElement("canvas"), { width: size, height: size });
      const draw = canvas.getContext("2d");
      draw.drawImage(image, 0, 0, size, size);
      const pixels = draw.getImageData(0, 0, size, size);
      for (let i = 0; i < pixels.data.length; i += 4) {
        const [r, g, b, a] = pixels.data.slice(i, i + 4);
        const light = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
        pixels.data.set([255, 255, 255, Math.round(a * Math.min(1, Math.max(0, (light - 0.1) / 0.08)))], i);
      }
      draw.putImageData(pixels, 0, 0);
      document.body.replaceChildren(canvas);
      canvas.style.display = "block";
    }, job.size);
    await page.screenshot({ path: path.join(root, job.out), omitBackground: !job.opaque, clip: { x: 0, y: 0, width: job.size, height: job.size } });
    await page.close();
    console.log(`wrote ${job.out}`);
  }
} finally {
  await browser.close();
}
