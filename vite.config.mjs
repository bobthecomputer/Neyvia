import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { readFileSync, readdirSync, realpathSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { checkVitePhysicalPaths } from "./scripts/release-contracts.mjs";
import { interfaceLicences } from "./scripts/stage_licences.mjs";
import { retryPaneImports } from "./scripts/retry_pane_imports.mjs";

const host = process.env.TAURI_DEV_HOST || "127.0.0.1";
const port = Number(process.env.TAURI_DEV_PORT || "1420");
// A check or a build (worker_wall.py) has no service unless it names one: its pages never reach the Neyvia in use.
const backendTarget = process.env.FLUXIO_WEB_BACKEND_URL || `http://127.0.0.1:${process.env.NEYVIA_WALLED === "1" ? 9 : 47880}`;
// Keep Vite and Rollup on one physical path when the operator checkout uses
// Windows directory junctions (for example a C: workspace backed by D:).
const webRoot = realpathSync(fileURLToPath(new URL("./web", import.meta.url)));
const repoRoot = resolve(webRoot, "..");
const webSrc = resolve(webRoot, "src");

// The desktop app keeps a copy of this interface, but prefers the current one
// from the PC service, so a promotion updates the desktop app without a new
// build. The page stays on the app's own origin (every desktop feature keeps
// working) and only its code is loaded from the service; relative imports then
// fetch the rest from there too. If the service does not answer in time, the
// copy inside the app loads instead. Browsers and phones load their own copy.
// A service copy built before the app's own belongs to an older release (a new
// install next to a PC service that has not been promoted yet); mixing it with
// this app broke boot, so the newer copy wins.
const desktopServicePort = Number(process.env.NEYVIA_PC_SERVICE_PORT || "47881");
if (!Number.isInteger(desktopServicePort) || desktopServicePort < 1024 || desktopServicePort > 65535) throw new Error("Invalid desktop PC service port");
const DESKTOP_UI_SERVICE = `http://127.0.0.1:${desktopServicePort}`;
const DESKTOP_LOADER = `(() => {
  const own = __ENTRY__;
  const load = (base, entry, failed) => {
    window.__NEYVIA_UI_BUILD__ = { js: entry.js, builtAt: entry.builtAt };
    // Safari, and every browser on an iPhone, draws nothing at all while a style sheet in the head is still loading.
    // As "print" it does not hold the opening screen back; that screen leaves once they are here (index.html, ready).
    // One that fails is asked for again in its own place, so the order of the styles never changes.
    window.__neyviaStyles = Promise.all((entry.css || []).map(href => new Promise(done => {
      let link = null, tries = 0;
      const ask = () => {
        const next = document.createElement("link");
        next.rel = "stylesheet"; next.crossOrigin = ""; next.media = "print";
        next.onload = () => { next.media = "all"; done(); };
        next.onerror = () => { if (++tries < 5) setTimeout(ask, tries * 1000); else done(); };
        next.href = base + href;
        if (link) link.replaceWith(next); else document.head.appendChild(next);
        link = next;
      };
      ask();
    })));
    for (const href of entry.preload || []) {
      const link = document.createElement("link");
      link.rel = "modulepreload"; link.crossOrigin = ""; link.href = base + href;
      document.head.appendChild(link);
    }
    const script = document.createElement("script");
    script.type = "module"; script.crossOrigin = ""; script.src = base + entry.js;
    // The service can stop between answering the entry and sending its code (a release switch): the copy
    // inside the app then loads, rather than an empty window. The splash ignores this recoverable error.
    if (failed) { script.dataset.neyviaFallback = "1"; script.onerror = failed; }
    document.body.appendChild(script);
  };
  const desktop = Boolean(window.__TAURI_INTERNALS__) && (location.hostname === "tauri.localhost" || location.protocol === "tauri:");
  if (!desktop) { load("./", own); return; }
  const service = "${DESKTOP_UI_SERVICE}";
  // Every account on this computer has the same port. The shell says whose program answers there: somebody else's
  // never runs code in this window or receives its chats, and the recovery screen says so. A shell that cannot
  // tell changes nothing.
  const taken = async () => {
    const holder = await Promise.resolve().then(() => window.__TAURI_INTERNALS__.invoke("pc_service_holder")).catch(() => "");
    if (holder !== "other") return false;
    window.__NEYVIA_SERVICE_TAKEN__ = true;
    window.__neyviaDesktopRecovery?.pulse();
    return true;
  };
  if (${process.env.NEYVIA_PRIVATE_MAC_EDITION === "1"}) {
    // Serve data from the private backend, code only from this signed bundle.
    window.__NEYVIA_UI_SERVICE__ = service;
    window.__NEYVIA_UI_SOURCE__ = "bundled";
    const deadline = Date.now() + 30000;
    const ready = async () => {
      if (await taken()) return;
      const probe = new AbortController();
      const timer = setTimeout(() => probe.abort(), 1500);
      try {
        const response = await fetch(service + "/desktop-entry.json", { cache: "no-store", signal: probe.signal });
        if (response.ok) return load("./", own);
      } catch {} finally { clearTimeout(timer); }
      if (Date.now() >= deadline) return load("./", own);
      setTimeout(ready, 250);
    };
    void ready();
    return;
  }
  const stop = new AbortController();
  let timer;
  taken()
    .then(other => {
      if (other) return new Promise(() => {}); // nothing is loaded from there
      timer = setTimeout(() => stop.abort(), 2000);
      return fetch(service + "/desktop-entry.json", { cache: "no-store", signal: stop.signal });
    })
    .then(response => (response.ok ? response.json() : Promise.reject(new Error(String(response.status)))))
    .then(current => {
      clearTimeout(timer);
      if (!current || typeof current.js !== "string") throw new Error("no entry");
      window.__NEYVIA_UI_SERVICE__ = service; // the live bus still runs there when its interface is older
      if (!(String(current.builtAt || "") >= String(own.builtAt || ""))) throw new Error("older than this app");
      window.__NEYVIA_UI_SOURCE__ = service;
      load(service + "/", current, () => {
        window.__NEYVIA_UI_FAILED_BUILD__ = { js: current.js, builtAt: current.builtAt };
        window.__NEYVIA_UI_SOURCE__ = "bundled";
        load("./", own);
      });
    })
    .catch(() => {
      clearTimeout(timer);
      window.__NEYVIA_UI_SOURCE__ = "bundled";
      load("./", own);
      // Right after Windows starts, the app can open before the service answers. Keep asking for a few
      // minutes; once a newer service copy answers, reload into it rather than staying on this older one.
      const started = Date.now();
      const poll = setInterval(() => {
        if (Date.now() - started > 300000) { clearInterval(poll); return; }
        fetch(service + "/desktop-entry.json", { cache: "no-store" })
          .then(response => (response.ok ? response.json() : null))
          .then(current => {
            if (!current || typeof current.js !== "string") return;
            clearInterval(poll);
            // New desktop shells own recovery and its increasing retry cooldown.
            // Keep this poll only for shells shipped before that supervisor.
            if (window.__neyviaDesktopRecovery) { window.__neyviaDesktopRecovery.pulse(); return; }
            if (String(current.builtAt || "") >= String(own.builtAt || "") && window.dispatchEvent(new Event("neyvia-before-reload", { cancelable: true }))) location.reload();
          })
          .catch(() => {});
      }, 3000);
    });
})();`;

function desktopLoader() {
  let entry = null;
  let outDir = "";
  const builtAt = new Date().toISOString();
  const strip = href => href.replace(/^\.?\//, "");
  return {
    name: "neyvia-desktop-loader",
    apply: "build",
    configResolved(config) {
      outDir = config.build.outDir;
    },
    transformIndexHtml: {
      order: "post",
      handler(html) {
        const script = /<script type="module" crossorigin src="([^"]+)"><\/script>\s*/g;
        const style = /<link rel="stylesheet" crossorigin href="([^"]+)">\s*/g;
        const preload = /<link rel="modulepreload" crossorigin href="([^"]+)">\s*/g;
        const scripts = [...html.matchAll(script)];
        if (scripts.length !== 1) return html; // an unexpected page shape is left exactly as Vite built it
        entry = {
          js: strip(scripts[0][1]),
          css: [...html.matchAll(style)].map(match => strip(match[1])),
          preload: [...html.matchAll(preload)].map(match => strip(match[1])),
          builtAt,
        };
        // The small installer loads its own copy as Vite wrote it, but its service is asked for this file too:
        // without it the desktop's "Reconnecting" cover would stay up over a service that runs.
        if (process.env.NEYVIA_SLIM_INSTALLER === "1") return html;
        const page = html.replace(script, "").replace(style, "").replace(preload, "");
        return page.replace("</body>", `<script>${DESKTOP_LOADER.replace("__ENTRY__", JSON.stringify(entry))}</script>\n</body>`);
      },
    },
    writeBundle() {
      if (entry) writeFileSync(resolve(outDir, "desktop-entry.json"), `${JSON.stringify(entry)}\n`);
    },
  };
}

// What the build leaves out. The interface asks package.json for its version only, and made-up data answers under
// `vite dev` only, but both were written whole into the files every visitor downloads.
const DEV_DATA = /(?:^|\/)nx(?:\w*Fixtures?|BusMock)\.js$/;
function releaseOnly() {
  const packageFile = resolve(repoRoot, "package.json").replaceAll("\\", "/");
  return {
    name: "neyvia-release-only",
    apply: "build",
    enforce: "pre",
    resolveId(source) {
      return DEV_DATA.test(source) ? "\0neyvia-dev-data" : null;
    },
    load(id) {
      if (id === "\0neyvia-dev-data") return "export default null;";
      if (id.replaceAll("\\", "/") === packageFile) return JSON.stringify({ version: JSON.parse(readFileSync(id, "utf8")).version });
      return null;
    },
  };
}

// licences.txt: Neyvia's own licence and notices, then the licence each included package came with. About shows it
// (NxLicences.jsx); the fonts' licence asks for its text to travel with them.
function licenceText(packages) {
  const read = file => { try { return readFileSync(file, "utf8").replaceAll("\r\n", "\n").trim(); } catch { return ""; } };
  const licenceIn = folder => { try { return readdirSync(folder).filter(name => /^(?:licen[cs]e|copying|notice)/i.test(name)).sort().map(name => read(resolve(folder, name))).filter(Boolean).join("\n\n"); } catch { return ""; } };
  const parts = [["Neyvia", read(resolve(repoRoot, "LICENSE"))], ["Third-party notices", read(resolve(repoRoot, "THIRD_PARTY_NOTICES.md"))]];
  const vendor = resolve(webSrc, "neyvia/next/vendor");
  for (const name of readdirSync(vendor).sort()) parts.push([name, licenceIn(resolve(vendor, name))]);
  const same = new Map(); // one text for all packages that carry the very same one
  for (const [name, folder] of [...packages].sort(([a], [b]) => a.localeCompare(b))) {
    const { version = "", license = "" } = JSON.parse(read(resolve(folder, "package.json")) || "{}");
    const text = licenceIn(folder) || `Licence: ${typeof license === "string" ? license : license?.type || "see the package"}`;
    same.set(text, [...(same.get(text) || []), `${name} ${version}`.trim()]);
  }
  for (const [text, names] of same) parts.push([names.join(", "), text]);
  const line = "=".repeat(72);
  return `${parts.filter(([, text]) => text).map(([name, text]) => `${line}\n${name}\n${line}\n\n${text}`).join("\n\n\n")}\n`;
}
function licences() {
  return {
    name: "neyvia-licences",
    apply: "build",
    generateBundle() {
      const packages = new Map();
      for (const id of this.getModuleIds()) {
        const found = /^(.*\/node_modules\/((?:@[^/]+\/)?[^/]+))\//.exec(id.replace(/^\0/, "").replaceAll("\\", "/"));
        if (found && !packages.has(found[2])) packages.set(found[2], found[1]);
      }
      // Fonts and other files reached from a style sheet are no modules of their own.
      for (const name of Object.keys(JSON.parse(readFileSync(resolve(repoRoot, "package.json"), "utf8")).dependencies)) {
        if (!packages.has(name)) packages.set(name, resolve(repoRoot, "node_modules", name));
      }
      this.emitFile({ type: "asset", fileName: "licences.txt", source: licenceText(packages) });
    },
  };
}

function manualChunks(id) {
  const normalizedId = id.replaceAll("\\", "/");

  // Keep the single shell's tool support modules separately cacheable.
  if (
    normalizedId.endsWith("/missionControlModel.js")
  ) {
    return "neyvia-mission-models";
  }
  if (
    normalizedId.endsWith("/web/src/neyvia/RuntimeOperationsPanel.jsx") ||
    normalizedId.endsWith("/web/src/neyvia/HarnessesSurface.jsx") ||
    normalizedId.endsWith("/web/src/neyvia/NeyviaUpdatePanel.jsx")
  ) {
    return "neyvia-tool-operations";
  }
  if (!normalizedId.includes("node_modules")) {
    return undefined;
  }
  if (
    normalizedId.includes("node_modules/react/") ||
    normalizedId.includes("node_modules/scheduler")
  ) {
    return "vendor-react";
  }
  if (normalizedId.includes("node_modules/react-dom")) {
    return "vendor-react-dom";
  }
  if (normalizedId.includes("node_modules/@tauri-apps")) {
    return "vendor-tauri";
  }
  if (
    normalizedId.includes("node_modules/lucide-react") ||
    normalizedId.includes("node_modules/@phosphor-icons")
  ) {
    return "vendor-icons";
  }
  // Keep feature-only dependencies with their lazy importer. A single catch-all
  // vendor chunk made the Markdown parser part of the initial chat download.
  return undefined;
}

// The same version is used for the desktop shell and the service web bundle.
const privateMac = process.env.NEYVIA_PRIVATE_MAC_EDITION === "1";
const buildLabel = privateMac ? process.env.NEYVIA_PRIVATE_BUILD || "" : "";
if (buildLabel && !/^alpha[0-9]+$/.test(buildLabel)) throw new Error("Invalid private build label");
const privateVersion = privateMac
  ? [JSON.parse(readFileSync(resolve(repoRoot, "src-tauri/tauri.conf.json"), "utf8")).version, buildLabel].filter(Boolean).join(" · ")
  : "";

export default defineConfig(({ command }) => checkVitePhysicalPaths({
  define: { "import.meta.env.VITE_NEYVIA_PRIVATE_MAC": privateMac,
    "import.meta.env.VITE_NEYVIA_PRIVATE_VERSION": JSON.stringify(privateVersion),
    "import.meta.env.VITE_NEYVIA_SLIM_INSTALLER": process.env.NEYVIA_SLIM_INSTALLER === "1" },
  // Packaged Tauri builds need relative asset URLs instead of /assets/... .
  base: command === "serve" ? "/" : "./",
  plugins: [releaseOnly(), react(), tailwindcss(), retryPaneImports(), licences(), desktopLoader(), interfaceLicences()],
  root: webRoot,
  resolve: {
    alias: {
      "~": webSrc,
    },
  },
  server: {
    host,
    port,
    strictPort: true,
    fs: {
      // A worktree's node_modules may be a junction to another checkout: allow
      // its real path too, or bundled fonts (Geist) answer 403 in dev.
      allow: [repoRoot, realpathSync(resolve(repoRoot, "node_modules"))],
    },
    hmr: {
      protocol: "ws",
      host,
    },
    proxy: {
      "/api": backendTarget,
      "/health": backendTarget,
    },
  },
  preview: {
    host,
    port,
    strictPort: true,
  },
  build: {
    outDir: resolve(webRoot, "dist"),
    emptyOutDir: true,
    modulePreload: {
      resolveDependencies(file, deps, { hostType }) {
        // Keep the entry and workspace preloads. On later screens, asking for
        // the whole dependency tree during an outage can pin *each* failure
        // in the browser module cache. Vite loads required CSS separately.
        return hostType === "js" && /\/Nx(?!Shell-)/.test(file) ? [] : deps;
      },
    },
    // Makes the release performance gate account for entry imports precisely.
    manifest: true,
    rollupOptions: {
      output: {
        manualChunks,
      },
    },
  },
}, repoRoot));
