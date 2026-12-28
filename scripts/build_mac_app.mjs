/** Build the Neyvia Mac app from this checkout: npm run mac-app -- [options]
 *
 * The app brings its own Python with every package, Node.js, npm and uv, so a person only opens it. It needs a Mac with
 * Apple silicon and macOS 14, because the pinned Python packages have no builds for Intel Macs. Building needs Xcode's
 * command line tools, Rust, and `npm ci` done in this checkout.
 *
 *   --out <folder>        where the app goes (default: src-tauri/target/mac)
 *   --identity <name>     the certificate to sign with, by name or fingerprint (default: APPLE_SIGNING_IDENTITY, else none).
 *                         Without one the app is signed "ad hoc": it opens on this Mac, other Macs refuse it.
 *   --notary-profile <p>  sign-in for Apple's check, saved before with `xcrun notarytool store-credentials`. In its place
 *                         APPLE_API_KEY_PATH, APPLE_API_KEY and APPLE_API_ISSUER may be set. Without either the app is
 *                         not sent to Apple. It needs a "Developer ID Application" certificate.
 *   --feed <latest.json>  the update list to add this Mac app to; written new when the file does not exist.
 *   --download-url <url>  the folder of the release the files will be in (default: this version's page on GitHub)
 *   --update-file         make the update file even without the update key; --sign-update signs it afterwards
 *   --sign-update <file>  build nothing: only sign that update file and, with --feed, add it to the update list. Needs no Mac.
 *   --app-only            stop after the app: no disk image and no update file
 *   --no-start-check      do not start the finished app's service once in an empty home folder
 *   --engine <folder>     add the optional local model engine: a folder with neyvia-metal and its LICENSE
 *   --add <folder>        put a folder into the app's Resources, for example a model. Can be given more than once.
 *   --private <label>     the owner's own edition, for example alpha132. It has its own data folder, keeps the owner's
 *                         files, bundles the Claude Code and Codex bridges, has no updater and needs --engine.
 *                         Never give it to anyone.
 *
 * An update file is made when TAURI_SIGNING_PRIVATE_KEY is set (with TAURI_SIGNING_PRIVATE_KEY_PASSWORD), because
 * installed apps refuse one without the right signature. The release on GitHub builds without that key, so that nothing
 * a build runs can read it, and signs on another computer with --sign-update. An app signed with a Developer ID is built strictly: every file
 * must match the module registry. Other builds are for testing and only list the files that do not, as `npm run installer`.
 */
import { chmodSync, cpSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, readlinkSync, realpathSync, renameSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { createHash, randomInt } from 'node:crypto';
import { homedir, tmpdir } from 'node:os';
import { basename, dirname, isAbsolute, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn, spawnSync } from 'node:child_process';
import { createServer } from 'node:net';
import { parseArgs } from 'node:util';
import { buildPathsRemapped } from './stage_evolver_core.mjs';
import { stageMacRuntime } from './stage_mac_runtime.mjs';
import { isDeveloperId, notarize, notaryLogin, signApp, signInside, signedForInstalledApps } from './sign_mac_app.mjs';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const privatePort = '47926';
const run = (command, args, options = {}) => spawnSync(command, args, { cwd: repo, encoding: 'utf8', maxBuffer: 256 * 1024 * 1024, ...options });
const must = (command, args, options = {}) => {
  const done = run(command, args, options);
  if (done.error || done.status !== 0) {
    const said = done.error?.message || `${done.stdout || ''}${done.stderr || ''}`.trim().split('\n').slice(-40).join('\n') || `it ended with ${done.signal || done.status}`;
    throw new Error(`${basename(command)} ${args.slice(0, 2).join(' ')} failed.\n${said}`);
  }
  return (done.stdout || '').trim();
};
const sleep = ms => new Promise(done => setTimeout(done, ms));

/** The Mac's row in the update list installed apps read, beside the rows for Windows. */
export function addToFeed(feed, { version, url, signature, date = new Date() }) {
  const listed = String(feed?.version || version).replace(/^v/, '');
  if (listed !== version) throw new Error(`The update list is for Neyvia ${listed}, but this app is ${version}. Build both from the same version.`);
  return { version, notes: `Neyvia ${version}`, pub_date: date.toISOString(), ...feed,
    platforms: { ...feed?.platforms, 'darwin-aarch64': { signature: signature.trim(), url } } };
}

const readFeed = file => existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : null;

/** Files that hold this computer's home folder, and with it the account name of whoever built the app. Every Mac at GitHub
 * has the account "runner", and uv and some Python packages were built there too: that name says nothing about anybody. */
export function filesNaming(folder, home) {
  if (basename(home) === 'runner') return [];
  return readdirSync(folder, { withFileTypes: true, recursive: true }).filter(entry => entry.isFile())
    .map(entry => join(entry.parentPath, entry.name)).filter(file => readFileSync(file).includes(home));
}

/** Keep the command path used by existing integrations. Both adapters run from the signed app, without user config. */
export function stagePrivateCommands(resources) {
  const commands = join(resources, 'commands'), core = join(repo, 'plugins', 'neyvia-core');
  mkdirSync(commands, { recursive: true });
  cpSync(join(repo, 'src-tauri', 'mac', 'neyvia'), join(commands, 'neyvia'));
  // Source archives and checkouts on filesystems without Unix modes can lose this bit.
  chmodSync(join(commands, 'neyvia'), 0o755);
  const modules = readdirSync(join(core, 'mcp'), { withFileTypes: true })
    .filter(entry => entry.isFile() && entry.name.endsWith('.py')).map(entry => join('mcp', entry.name));
  for (const harness of ['codex', 'claude-code']) {
    const pack = join(commands, harness);
    mkdirSync(join(pack, 'mcp'), { recursive: true });
    for (const file of ['client.py', 'parity.json', ...modules]) cpSync(join(core, file), join(pack, file));
    writeFileSync(join(pack, 'adapter.json'), JSON.stringify({ harness, backend: `http://127.0.0.1:${privatePort}` }) + '\n');
  }
}

export function prepareMacSigning(app) {
  // Extra resources may come from a read-only bundle. Check links before
  // touching attributes, then make the staged copy writable for xattr.
  if (!lstatSync(app).isDirectory()) throw new Error('Signing needs a staged app directory.');
  const root = realpathSync(app);
  for (const entry of readdirSync(root, { withFileTypes: true, recursive: true })) {
    if (!entry.isSymbolicLink()) continue;
    const file = join(entry.parentPath, entry.name);
    if (isAbsolute(readlinkSync(file)) || !realpathSync(file).startsWith(root + sep)) {
      throw new Error(`The app has an absolute link or a link outside its folder: ${file}`);
    }
  }
  must('chmod', ['-R', 'u+w,go+rX', app]);
  must('xattr', ['-cr', app]);
}

/** What the app sets for its service (own_runtime in src-tauri/src/private_mac.rs), in a home folder nobody used, with the
 * short PATH a program opened from Finder gets. The switches keep a check away from this Mac's network and other programs. */
export function serviceEnvironment(app, home) {
  const tools = join(app, 'Contents', 'Resources', 'runtime', 'bin'), managed = join(home, '.neyvia');
  return {
    HOME: home, TMPDIR: join(home, 'tmp'), PATH: [tools, '/usr/bin', '/bin', '/usr/sbin', '/sbin'].join(':'),
    NEYVIA_PYTHON: join(tools, 'python3.13'), PYTHONNOUSERSITE: '1', PYTHONDONTWRITEBYTECODE: '1',
    PYTHONPYCACHEPREFIX: join(managed, 'cache', 'python'), NEYVIA_PROVISIONING_ROOT: join(managed, 'provisioning'),
    NEYVIA_NO_COMPONENT_SYNC: '1', NEYVIA_NO_NETWORK_JOIN: '1', NEYVIA_TOOL_AUTO_UPDATE: '0', FLUXIO_RUNTIME_AUTO_UPDATE: '0',
    FLUXIO_WATCHDOG_AUTOSTART: '0', NEYVIA_SUMMARY_FILL: '0', NEYVIA_LAYA_AUTOSTART: '0',
  };
}

/** The archive an installed app updates itself from. The updater unpacks file by file and does not know the Mac's extra
 * records, which would then lie in the app as files of their own and break its signature. */
export const packUpdate = (app, file) =>
  must('tar', ['--no-xattrs', '--no-mac-metadata', '-czf', file, '-C', dirname(app), basename(app)], { env: { ...process.env, COPYFILE_DISABLE: '1' } });

/** Sign an update file, check that installed apps will take it, and add it to the update list. */
export async function signUpdate(file, { feed, downloadUrl } = {}) {
  const config = JSON.parse(readFileSync(join(repo, 'src-tauri', 'tauri.conf.json'), 'utf8')), { version } = config, { updater } = config.plugins;
  const named = `${config.productName}_${version}_aarch64.app.tar.gz`;
  if (basename(file) !== named || !existsSync(file)) throw new Error(`The update file for this version is called ${named}, and ${file} is not that file.`);
  if (!process.env.TAURI_SIGNING_PRIVATE_KEY) throw new Error('There is no update key here. Set TAURI_SIGNING_PRIVATE_KEY and TAURI_SIGNING_PRIVATE_KEY_PASSWORD.');
  must(process.execPath, [join(repo, 'node_modules/@tauri-apps/cli/tauri.js'), 'signer', 'sign', file], { env: { TAURI_SIGNING_PRIVATE_KEY_PASSWORD: '', ...process.env } });
  const signature = readFileSync(`${file}.sig`, 'utf8');
  if (!await signedForInstalledApps(file, signature, updater.pubkey))
    throw new Error('This update key does not belong to the public key in src-tauri/tauri.conf.json. Installed apps would refuse the update.');
  if (!feed) return;
  const base = downloadUrl || updater.endpoints[0].replace(/\/latest\/download\/[^/]+$/, `/download/neyvia-v${version}`);
  writeFileSync(feed, JSON.stringify(addToFeed(readFeed(feed), { version, signature, url: `${base}/${named}` }), null, 2) + '\n');
}

const sealed = app => must('codesign', ['--verify', '--deep', '--strict', app]);

async function freePort() {
  for (;;) {
    const port = randomInt(49152, 65000);
    const free = await new Promise(done => {
      const server = createServer().once('error', () => done(false)).once('listening', () => server.close(() => done(true)));
      server.listen(port, '127.0.0.1');
    });
    if (free) return port;
  }
}

/** Use the finished app as a person would, except for its window: its tools, its service, a global npm install. Then the
 * signature must still be valid. */
export async function checkApp(app, { startService = true } = {}) {
  sealed(app);
  const home = mkdtempSync(join(tmpdir(), 'neyvia-mac-check-'));
  const env = serviceEnvironment(app, home), backend = join(app, 'Contents', 'Resources', 'backend');
  const options = { cwd: home, env };
  try {
    mkdirSync(env.TMPDIR);
    if (basename(app) === 'Neyvia Private.app') {
      const launcher = join(app, 'Contents', 'Resources', 'commands', 'neyvia');
      for (const harness of ['codex', 'claude-code']) {
        // argparse exits before any session lookup or service connection.
        must(launcher, [harness, '--help'], options);
      }
    }
    must(env.NEYVIA_PYTHON, ['-c', 'import agents, blake3, cryptography, ddgs, jsonschema, numpy, PIL, psutil, scipy, sqlite3, ssl, tiktoken, websockets'], options);
    // As a hook beside a running agent starts it, and a program that passes none of the app's settings on.
    must(env.NEYVIA_PYTHON, ['-I', '-c', 'import asyncio, http.client, numpy, unittest'], { cwd: home, env: { HOME: home, PATH: '/usr/bin:/bin' } });
    sealed(app);
    for (const tool of ['node', 'npm', 'npx', 'uv']) must(join(app, 'Contents', 'Resources', 'runtime', 'bin', tool), ['--version'], options);
    const sample = join(home, 'sample');
    mkdirSync(sample);
    writeFileSync(join(sample, 'package.json'), '{"name":"neyvia-sample","version":"1.0.0","bin":{"neyvia-sample":"run.js"}}');
    writeFileSync(join(sample, 'run.js'), '#!/usr/bin/env node\nconsole.log("ok")\n');
    must(join(app, 'Contents', 'Resources', 'runtime', 'bin', 'npm'), ['install', '-g', '--offline', '--no-audit', '--no-fund', sample], options);
    if (must(join(home, '.neyvia', 'runtime', 'bin', 'neyvia-sample'), [], options) !== 'ok') throw new Error('A tool installed with npm does not start.');
    sealed(app);
    if (startService) {
      const port = await freePort(), data = join(home, 'data');
      mkdirSync(data);
      let said = '';
      const service = spawn(env.NEYVIA_PYTHON, [join(backend, 'scripts', 'run_web_backend.py'), '--host', '127.0.0.1', '--port', String(port),
        '--root', data, '--static-root', join(backend, 'web', 'dist'), '--skip-runtime-auto-update'], { ...options, detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
      const ended = new Promise(done => service.once('exit', done).once('error', done));
      for (const stream of [service.stdout, service.stderr]) stream.on('data', text => { said = (said + text).slice(-8000); });
      try {
        const until = Date.now() + 10 * 60_000;
        let answer = '';
        while (!answer.includes('fluxio-web')) {
          if (service.exitCode !== null || service.signalCode) throw new Error(`The app's service ended while it started.\n${said}`);
          if (Date.now() > until) throw new Error(`The app's service did not answer within ten minutes.\n${said}`);
          await sleep(500);
          answer = await fetch(`http://127.0.0.1:${port}/api/health`, { signal: AbortSignal.timeout(8000) }).then(got => got.text()).catch(() => '');
        }
        const page = await fetch(`http://127.0.0.1:${port}/`).then(got => got.text());
        if (!page.includes('<div id="root"')) throw new Error("The app's service does not serve its interface.");
      } finally {
        const stop = signal => { try { process.kill(-service.pid, signal); } catch { /* it has ended */ } };
        stop('SIGTERM');
        await Promise.race([ended, sleep(20_000)]);
        stop('SIGKILL'); // what it started itself, or a service that did not end
        await ended;
      }
      sealed(app);
    }
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
}

function options(argv) {
  const { values } = parseArgs({ args: argv, options: {
    out: { type: 'string' }, identity: { type: 'string' }, 'notary-profile': { type: 'string' }, feed: { type: 'string' }, 'download-url': { type: 'string' },
    'update-file': { type: 'boolean' }, 'sign-update': { type: 'string' }, 'app-only': { type: 'boolean' }, 'no-start-check': { type: 'boolean' }, engine: { type: 'string' }, add: { type: 'string', multiple: true },
    private: { type: 'string' }, help: { type: 'boolean' } } });
  return values;
}

/** Everything that would only be noticed after a long build. */
function ready(given, released, login, version) {
  if (process.platform !== 'darwin' || process.arch !== 'arm64') throw new Error('The Mac app can only be built on a Mac with Apple silicon, with a Node.js made for it.');
  for (const [tool, args, help] of [['cargo', ['--version'], 'Install Rust from https://rustup.rs.'], ['swiftc', ['--version'], 'Run xcode-select --install.'], ['git', ['--version'], 'Run xcode-select --install.']])
    if (run(tool, args).status !== 0) throw new Error(`${tool} is missing. ${help}`);
  if (!existsSync(join(repo, 'node_modules', '@tauri-apps', 'cli', 'tauri.js'))) throw new Error('Run `npm ci` in this folder first.');
  if (login && !released) throw new Error('Apple only checks an app signed with a "Developer ID Application" certificate. Name it with --identity.');
  if (given.engine) for (const name of ['neyvia-metal', 'LICENSE']) if (!existsSync(join(given.engine, name))) throw new Error(`${given.engine} has no ${name}.`);
  for (const folder of given.add || []) if (!existsSync(folder) || !statSync(folder).isDirectory()) throw new Error(`${folder} is not a folder.`);
  if (given.feed) {
    if (given['app-only']) throw new Error('--app-only makes no update file, so there is nothing to put in --feed.');
    if (!process.env.TAURI_SIGNING_PRIVATE_KEY) throw new Error('The update list needs a signed update file. Set TAURI_SIGNING_PRIVATE_KEY.');
    addToFeed(readFeed(given.feed), { version, url: '', signature: '' });
  }
  if (given.private !== undefined) {
    if (!/^alpha[0-9]+$/.test(given.private)) throw new Error('--private needs a label such as alpha132.');
    if (!given.engine) throw new Error("The owner's edition does not start without the local model engine. Add --engine.");
    if (login || given.feed) throw new Error("The owner's edition holds private files, so it is never sent to Apple or put in the update list.");
  }
}

export async function buildMacApp(argv) {
  const given = options(argv);
  if (given.help) { console.log(readFileSync(fileURLToPath(import.meta.url), 'utf8').split('*/')[0].replace(/^\/\*\* |^ \* ?/gm, '')); return null; }
  for (const name of ['out', 'feed', 'engine']) if (given[name]) given[name] = resolve(given[name]);
  if (given['sign-update']) {
    const file = resolve(given['sign-update']);
    await signUpdate(file, { feed: given.feed, downloadUrl: given['download-url'] });
    console.log(`Signed: ${file}`);
    return { update: file };
  }
  given.add = given.add?.map(folder => resolve(folder));
  const identity = given.identity || process.env.APPLE_SIGNING_IDENTITY || '-', released = isDeveloperId(identity, run);
  const login = notaryLogin(process.env, given['notary-profile']);
  const config = JSON.parse(readFileSync(join(repo, 'src-tauri', 'tauri.conf.json'), 'utf8')), { version } = config;
  ready(given, released, login, version);
  const owner = given.private !== undefined, name = owner ? 'Neyvia Private' : config.productName;
  const out = given.out || join(repo, 'src-tauri', 'target', 'mac'), work = join(out, 'work'), app = join(out, `${name}.app`);
  const step = text => console.log(`\n== ${text}`);

  // Tauri signs and sends to Apple by itself when it sees these, but it would do so before the app is complete.
  const env = Object.fromEntries(Object.entries(buildPathsRemapped(repo)).filter(([key]) => !/^(APPLE_|TAURI_SIGNING_)/.test(key)));
  if (!released) env.NEYVIA_BUNDLE_DOGFOOD ??= '1';
  env.PYTHONDONTWRITEBYTECODE = '1'; // compiled files would carry this computer's folders into the app
  if (owner) Object.assign(env, { NEYVIA_PRIVATE_MAC_EDITION: '1', NEYVIA_PRIVATE_BUILD: given.private, NEYVIA_PC_SERVICE_PORT: privatePort });
  const node = (file, ...args) => must(process.execPath, [join(repo, file), ...args], { env });

  step('Python, Node.js and uv');
  const runtime = join(work, 'runtime');
  rmSync(runtime, { recursive: true, force: true });
  const python = await stageMacRuntime(repo, runtime, { work, must, env });

  step('Interface');
  node('node_modules/vite/bin/vite.js', 'build', '--config', 'vite.config.mjs');

  step('Backend');
  for (const old of existsSync(work) ? readdirSync(work).filter(entry => entry.startsWith('backend-bundle')) : []) rmSync(join(work, old), { recursive: true, force: true });
  env.NEYVIA_BUILD_PYTHON ??= python;
  console.log(node('scripts/prepare_backend_bundle.mjs', '--target-root', work, ...(owner ? ['--owner-pc'] : [])));

  step('Desktop program');
  const configs = ['tauri.mac-app.conf.json', ...(owner ? ['tauri.private-mac.conf.json'] : [])].flatMap(file => ['--config', join(repo, 'src-tauri', file)]);
  node('node_modules/@tauri-apps/cli/tauri.js', 'build', '--ci', '--bundles', 'app', ...configs);
  const target = JSON.parse(must('cargo', ['metadata', '--no-deps', '--format-version', '1', '--manifest-path', join(repo, 'src-tauri', 'Cargo.toml')], { env })).target_directory;

  step('Put together');
  rmSync(app, { recursive: true, force: true });
  cpSync(join(target, 'release', 'bundle', 'macos', `${name}.app`), app, { recursive: true, verbatimSymlinks: true });
  const resources = join(app, 'Contents', 'Resources'), backend = join(resources, 'backend');
  mkdirSync(resources, { recursive: true });
  renameSync(join(work, 'backend-bundle'), backend);
  renameSync(runtime, join(resources, 'runtime'));
  for (const file of ['LICENSE', 'THIRD_PARTY_NOTICES.md']) cpSync(join(repo, file), join(resources, file));
  const naming = owner ? [] : filesNaming(app, homedir());
  if (naming.length) throw new Error(`These files hold the path of your home folder, and with it your account name:\n  ${naming.slice(0, 20).join('\n  ')}`);
  if (owner) { // TIKTOKEN_CACHE_DIR in private_mac.rs; the name is the one tiktoken gives this table
    if (!given.add?.some(folder => basename(folder) === 'commands')) stagePrivateCommands(resources);
    mkdirSync(join(resources, 'runtime', 'tiktoken'));
    cpSync(join(repo, 'src', 'neyvia_cl', 'o200k_base.tiktoken'), join(resources, 'runtime', 'tiktoken', 'fb374d419588a4632f3f557e76b4b70aebbca790'));
  }
  if (given.engine) {
    cpSync(join(given.engine, 'neyvia-metal'), join(backend, 'bin', 'neyvia-metal'));
    cpSync(join(given.engine, 'LICENSE'), join(resources, 'runtime', 'licenses', 'llama.cpp.txt'));
  }
  for (const folder of given.add || []) cpSync(folder, join(resources, basename(folder)), { recursive: true, verbatimSymlinks: true });
  prepareMacSigning(app);

  step(identity === '-' ? 'Sign for this Mac only (no certificate was given)' : `Sign${released ? '' : ' with a certificate that only this Mac trusts'}`);
  const count = signInside(repo, app, { identity, released, must });
  const manifest = join(backend, 'backend-bundle-manifest.json'), listed = JSON.parse(readFileSync(manifest, 'utf8'));
  for (const made of listed.runtimeArtifacts) made.sha256 = createHash('sha256').update(readFileSync(join(backend, made.path))).digest('hex');
  writeFileSync(manifest, JSON.stringify(listed, null, 2) + '\n');
  signApp(repo, app, { identity, released, must });
  console.log(`${count} programs and libraries, then the app.`);

  step('Check');
  await checkApp(app, { startService: !given['no-start-check'] });
  if (login) { step("Apple's check"); notarize(app, login, { run, must }); must('spctl', ['--assess', '--type', 'execute', app]); }
  const made = { app, version };
  if (!owner && !given['app-only']) {
    step('Files for the release');
    const start = join(out, `${name}_${version}_aarch64`), folder = mkdtempSync(join(work, 'image-'));
    made.image = `${start}.dmg`;
    try {
      cpSync(app, join(folder, `${name}.app`), { recursive: true, verbatimSymlinks: true });
      symlinkSync('/Applications', join(folder, 'Applications'));
      // hdiutil opens the image as a disk while it fills it, and fails now and then because macOS is still reading that disk.
      for (let left = 5; ; left -= 1) {
        const done = run('hdiutil', ['create', '-volname', name, '-srcfolder', folder, '-fs', 'HFS+', '-format', 'ULFO', '-ov', made.image]);
        if (done.status === 0) break;
        if (left === 1) throw new Error(`The disk image could not be made.\n${done.stderr}`);
        await sleep(5000);
      }
    } finally { rmSync(folder, { recursive: true, force: true }); }
    if (released) must('codesign', ['--force', '--sign', identity, '--timestamp', made.image]);
    if (login) notarize(made.image, login, { run, must });
    if (process.env.TAURI_SIGNING_PRIVATE_KEY || given['update-file']) {
      made.update = `${start}.app.tar.gz`;
      packUpdate(app, made.update);
      if (process.env.TAURI_SIGNING_PRIVATE_KEY) await signUpdate(made.update, { feed: given.feed, downloadUrl: given['download-url'] });
    }
  }
  step('Done');
  for (const file of [made.app, made.image, made.update].filter(Boolean)) console.log(file);
  if (!released) console.log('For this Mac only: other Macs open an app only when it is signed with a "Developer ID Application" certificate and checked by Apple.');
  else if (!login) console.log("Not sent to Apple's check, so other Macs will warn that they cannot verify it.");
  return made;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  buildMacApp(process.argv.slice(2)).catch(error => { console.error(`\n${error.message}`); process.exitCode = 1; });
}
