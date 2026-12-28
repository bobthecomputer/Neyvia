/** The licence texts of other people's work inside the app, copied from the packages themselves: MIT, BSD, ISC and OFL ask that
 * they go with every copy. The interface's packages are written beside the built interface (vite.config.mjs), the crates of the
 * compiled programs beside those programs (prepare_backend_bundle.mjs). A package that brings no text is named as such; none is
 * made up for it. */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { spawnSync } from 'node:child_process';

export const INTERFACE_LICENCES = 'THIRD_PARTY_LICENSES.txt';
export const CRATE_LICENCES = 'rust-LICENSES.txt';
// Everything compiled into the app: the desktop program, the learning evaluator and the tools in stage_native_tools.mjs.
const PROGRAMS = ['src-tauri', 'rust/evolver-core', 'rust/vfx-forge', 'rust/texture-forge', 'rust/art-judge', 'rust/laya2d'];

/** The licence files at the top of a package, with the one it names itself. */
export function licenceTexts(folder, named = '') {
  const files = readdirSync(folder, { withFileTypes: true }).filter(entry => entry.isFile()
    && /^(licen[cs]es?|copying|copyright|notice|unlicense|ofl)([-_.].*)?$/i.test(entry.name) && !/\.(js|ts|json|rs|html)$/i.test(entry.name)).map(entry => entry.name);
  if (named && existsSync(join(folder, named)) && !files.includes(named)) files.push(named);
  return files.sort().map(name => readFileSync(join(folder, name), 'utf8').replace(/\r\n/g, '\n').replace(/[ \t]+$/gm, '').trim()).filter(Boolean);
}

/** One file: every package with its licence and the numbers of its texts, then each text once. */
export function licencesFile(title, packages) {
  const numbers = new Map(), lines = [];
  for (const one of [...packages].sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : a.version < b.version ? -1 : 1)) {
    const own = one.texts.map(text => { if (!numbers.has(text)) numbers.set(text, numbers.size + 1); return numbers.get(text); });
    lines.push(`${one.name} ${one.version} - ${one.licence || 'no licence named'} - ${own.length ? `text ${own.join(', ')}`
      : `the package brings no licence text; its source is at ${one.home || 'the address in its package'}`}`);
  }
  return [title, '', ...lines, ...[...numbers].flatMap(([text, number]) => ['', `${'='.repeat(30)} text ${number} ${'='.repeat(30)}`, '', text]), ''].join('\n');
}

/** The folder of the npm package a built file came from, or null for Neyvia's own files. */
export function packageFolder(id) {
  const path = id.replace(/^\0/, '').replace(/\?.*$/s, '').replaceAll('\\', '/');
  const found = /^.*\/node_modules\/(?:@[^/]+\/)?[^/]+(?=\/)/.exec(path);
  return found && existsSync(join(found[0], 'package.json')) ? found[0] : null;
}

/** A style sheet with the ones it imports, by path. Only one of the two builders in package.json can tell which those are. */
export function styleSheets(id, seen = new Set()) {
  const file = id.replace(/^\0/, '').replace(/\?.*$/s, ''), isFile = path => statSync(path, { throwIfNoEntry: false })?.isFile();
  if (seen.has(file) || !isFile(file)) return seen;
  seen.add(file);
  for (const [, name] of readFileSync(file, 'utf8').matchAll(/@import\s+(?:url\(\s*)?["']?([^"'()\s;]+)/g)) {
    if (/^([a-z]+:|\/)/i.test(name)) continue; // another website
    const beside = join(dirname(file), name);
    if (name.startsWith('.') || isFile(beside)) { styleSheets(beside, seen); continue; }
    for (let folder = dirname(file); ; folder = dirname(folder)) {
      const found = join(folder, 'node_modules', name);
      if (existsSync(found)) { isFile(found) ? styleSheets(found, seen) : seen.add(join(found, 'package.json')); break; }
      if (dirname(folder) === folder) break;
    }
  }
  return seen;
}

/** For the interface's build: the texts of every npm package whose code, styles or fonts are in it. */
export function interfaceLicences() {
  let root = '';
  return {
    name: 'neyvia-licences',
    apply: 'build',
    configResolved(config) { root = config.root; },
    generateBundle(_, bundle) {
      const used = [];
      for (const made of Object.values(bundle)) {
        if (made.type === 'chunk') for (const [id, module] of Object.entries(made.modules)) { if (module.renderedLength) used.push(id); }
        else for (const name of made.originalFileNames || []) used.push(join(root, name));
      }
      // A style sheet leaves no code in a script, and one style sheet can pull in another.
      const styles = new Set();
      for (const id of this.getModuleIds()) if (/\.css(\?|$)/.test(id)) styleSheets(id, styles);
      used.push(...styles);
      const packages = [...new Set(used.map(packageFolder).filter(Boolean))].map(folder => {
        const about = JSON.parse(readFileSync(join(folder, 'package.json'), 'utf8')), texts = licenceTexts(folder);
        if (!texts.length) this.warn(`${about.name} ${about.version} brings no licence text. ${INTERFACE_LICENCES} says so.`);
        return { name: about.name, version: about.version, licence: about.license, home: about.repository?.url || about.homepage, texts };
      });
      const seen = new Set();
      this.emitFile({ type: 'asset', fileName: INTERFACE_LICENCES, source: licencesFile("Work of others inside Neyvia's interface: npm packages and typefaces, with their licences.",
        packages.filter(one => { const key = `${one.name} ${one.version}`; return !seen.has(key) && seen.add(key); })) });
    },
  };
}

/** The texts of every crate the app's programs are built with on this kind of computer. Cargo has them, as it just built them. */
export function crateLicences(repo, { run = spawnSync } = {}) {
  const cargo = (command, args, cwd) => {
    const done = run(command, args, { cwd, windowsHide: true, encoding: 'utf8', maxBuffer: 256 * 1024 * 1024 });
    if (done.error || done.status !== 0) throw new Error(`The licences of the Rust crates could not be read: ${done.error?.message || done.stderr || done.stdout}`);
    return done.stdout;
  };
  const system = /^host: (.+)$/m.exec(cargo('rustc', ['-vV'], repo))[1].trim(), crates = new Map();
  for (const program of PROGRAMS) {
    const folder = join(repo, ...program.split('/'));
    for (const one of JSON.parse(cargo('cargo', ['metadata', '--locked', '--format-version', '1', '--filter-platform', system], folder)).packages) {
      if (!one.source && !one.manifest_path.replaceAll('\\', '/').includes('/third_party/')) continue; // Neyvia's own
      crates.set(`${one.name} ${one.version}`, { name: one.name, version: one.version, licence: one.license,
        home: one.source ? `https://crates.io/crates/${one.name}/${one.version}` : one.repository, texts: licenceTexts(dirname(one.manifest_path), one.license_file || '') });
    }
  }
  return licencesFile("Work of others inside Neyvia's compiled programs: Rust crates, with their licences.", crates.values());
}
