/** Stage the Python backend used by the installed Neyvia desktop app.
 *
 * The bundle is for anyone: files that belong to this PC's owner are left out by the same list as the public source
 * tree (scripts/public_export.py), and the last step compares what is staged with the owner's own messages. Only
 * --owner-pc, for an installer that stays on the owner's PC, keeps them.
 */

import { cpSync, existsSync, lstatSync, mkdirSync, readdirSync, renameSync, statSync, readFileSync, writeFileSync } from "node:fs";
import { createHash } from 'node:crypto';
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { remapsBuildPaths, stageEvolverCore } from './stage_evolver_core.mjs';
import { stageMacHelpers } from './stage_mac_helpers.mjs';
import { stageNativeTools } from './stage_native_tools.mjs';
import { CRATE_LICENCES, crateLicences } from './stage_licences.mjs';

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const runtimeOnly = process.argv.includes('--runtime-only');
const ownerPc = process.argv.includes('--owner-pc');
const evidenceRoot = join(repoRoot, 'scripts', 'evidence');
const targetFlag = process.argv.indexOf("--target-root");
const explicitTarget = targetFlag < 0 ? (process.env.NEYVIA_BUILD_TARGET_ROOT || process.env.CARGO_TARGET_DIR || null) : process.argv[targetFlag + 1];
if ((targetFlag >= 0 || explicitTarget) && (!explicitTarget || !isAbsolute(explicitTarget))) throw new Error("Explicit staging target must be absolute");
const targetRoot = explicitTarget ? resolve(explicitTarget) : resolve(repoRoot, "src-tauri", "target");
const stagedRoot = resolve(targetRoot, "backend-bundle");
const stagedRelative = relative(targetRoot, stagedRoot);
if (!stagedRelative || stagedRelative.startsWith("..") || isAbsolute(stagedRelative) || !stagedRoot.startsWith(targetRoot + sep)) {
  throw new Error("Backend staging path is outside the selected target.");
}
for (let parent = targetRoot; ; parent = dirname(parent)) {
  if (existsSync(parent) && lstatSync(parent).isSymbolicLink()) throw new Error("Backend staging refuses linked target parents");
  if (dirname(parent) === parent) break;
}

const buildPython = process.env.NEYVIA_BUILD_PYTHON || (process.platform === "win32" ? "python" : "python3");
const python = (args, input = '') => spawnSync(buildPython, args,
  { cwd: repoRoot, input, encoding: "utf8", windowsHide: true, maxBuffer: 64 * 1024 * 1024, env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1", PYTHONUTF8: "1" } });

const sources = [
  [join(repoRoot, "tools", "laya"), join(stagedRoot, "tools", "laya")],
  [join(repoRoot, "src", "grant_agent"), join(stagedRoot, "src", "grant_agent")],
  // The vendored CL language kernel; grant_agent.cl.parser and its siblings are aliases of it.
  [join(repoRoot, "src", "neyvia_cl"), join(stagedRoot, "src", "neyvia_cl")],
  [join(repoRoot, "scripts"), join(stagedRoot, "scripts")],
  [join(repoRoot, "config"), join(stagedRoot, "config")],
  [join(repoRoot, "manuals"), join(stagedRoot, "manuals")],
  [join(repoRoot, ".codex", "skills"), join(stagedRoot, ".codex", "skills")],
  // "Add Neyvia to my Claude Code" installs from these (src/grant_agent/claude_mod.py).
  [join(repoRoot, "plugins", "neyvia"), join(stagedRoot, "plugins", "neyvia")],
  [join(repoRoot, ".claude-plugin", "marketplace.json"), join(stagedRoot, ".claude-plugin", "marketplace.json")],
  [join(repoRoot, "src-tauri", "resources", "backend-requirements.txt"), join(stagedRoot, "backend-requirements.txt")],
  // The app starts this backend as the PC service when none runs; the window loads its interface from there.
  [join(repoRoot, "web", "dist"), join(stagedRoot, "web", "dist")],
  // Whole apps: a phone preview copies the study app's folder, and its page needs the vendored library beside it. The
  // module registry below names only the files written here.
  [join(repoRoot, "apps", "scroll-study"), join(stagedRoot, "apps", "scroll-study")],
  [join(repoRoot, "apps", "hyperframes-studio"), join(stagedRoot, "apps", "hyperframes-studio")],
  // The CL protocol primer every agent prompt is built from (cl/protocol.py, claude_code_host.py).
  [join(repoRoot, "docs", "standard"), join(stagedRoot, "docs", "standard")],
  // Single files the service or its checks of itself read outside those folders; a release carries the same list.
  ...[JSON.parse(readFileSync(join(repoRoot, "config", "release_files.json"), "utf8"))]
    .flatMap(shipped => Object.keys({ ...shipped.files, ...shipped.proofFiles }))
    .map(name => [join(repoRoot, ...name.split("/")), join(stagedRoot, ...name.split("/"))]),
];
// Preserve the generated module map in installed source workspaces too.
// Ownership includes manifests/configuration that deliberately have no source hash.
const moduleRegistry = JSON.parse(readFileSync(join(repoRoot, 'config', 'neyvia.modules.json'), 'utf8'));
// Module loading also checks declared documentation/assets, even when the
// behavior registry intentionally omits them from source ownership.
const declaredModuleFiles = [];
// A source snapshot (the dogfood repo) can lack registered files that only run on demand and carry a registry
// whose hashes predate later edits. A dogfood build bundles the checkout as it is and lists both in the
// manifest instead of failing. Release builds never set this, so they stay strict.
const allowMissing = process.env.NEYVIA_BUNDLE_DOGFOOD === '1';
const missingModuleFiles = [];
const driftedModuleFiles = [];
// The compiled manuals are made by hand. An installer with an old set would make every agent wait while the app works
// them out again, so stop before anything is copied; a dogfood build only says so.
{
  const manuals = python([join(repoRoot, 'scripts', 'public_copy_check.py'), '--manuals', repoRoot]);
  if (manuals.status !== 0 && !allowMissing) throw new Error(`The installer was not built. ${manuals.stderr || manuals.stdout}`);
  if (manuals.status !== 0) console.warn(`Dogfood build: ${manuals.stderr || manuals.stdout}`);
}
for (const entry of readdirSync(join(repoRoot, 'apps'), { withFileTypes: true })) {
  if (!entry.isDirectory()) continue;
  if (lstatSync(join(repoRoot, 'apps', entry.name)).isSymbolicLink()) throw new Error('Linked module directory: ' + entry.name);
  const manifest = join(repoRoot, 'apps', entry.name, 'neyvia.module.json');
  if (existsSync(manifest)) {
    if (lstatSync(manifest).isSymbolicLink()) throw new Error('Linked module manifest: ' + entry.name);
    declaredModuleFiles.push(...JSON.parse(readFileSync(manifest, 'utf8')).files);
  }
}
for (const name of new Set([...moduleRegistry.ownedFiles, ...declaredModuleFiles])) {
  const source = resolve(repoRoot, name);
  const rel = relative(repoRoot, source);
  if (allowMissing && rel && !rel.startsWith('..') && !isAbsolute(rel) && !existsSync(source)) {
    missingModuleFiles.push(name);
    continue;
  }
  if (!rel || rel.startsWith('..') || isAbsolute(rel) || !existsSync(source) || !statSync(source).isFile()) {
    throw new Error('Invalid registered module source: ' + name);
  }
  for (let parent = source; parent !== repoRoot; parent = dirname(parent)) {
    if (lstatSync(parent).isSymbolicLink()) throw new Error('Linked registered module source: ' + name);
  }
  const alreadyStaged = sources.some(([root]) => {
    const child = relative(root, source);
    return !child || (!child.startsWith('..') && !isAbsolute(child) && statSync(root).isDirectory());
  });
  if (!alreadyStaged) sources.push([source, join(stagedRoot, rel)]);
}
sources.push([join(repoRoot, 'MODULES.md'), join(stagedRoot, 'MODULES.md')],
  [join(repoRoot, 'modules'), join(stagedRoot, 'modules')]);
// Local add-on packs (Setup → Downloads) install by copying files out of the installed backend, so every file
// their manifests name must be staged too (sdk/typescript, native/ios, ...).
{
  const packRegistry = JSON.parse(readFileSync(join(repoRoot, 'config', 'onboarding_packs.json'), 'utf8'));
  for (const [packId, manifestPath] of Object.entries(packRegistry.manifests || {})) {
    if (!packRegistry.packages?.[packId]?.localComponents) continue;
    const manifestFile = resolve(repoRoot, manifestPath);
    for (const file of JSON.parse(readFileSync(manifestFile, 'utf8')).files) {
      const source = resolve(dirname(manifestFile), file.url);
      const rel = relative(repoRoot, source);
      if (!rel || rel.startsWith('..') || isAbsolute(rel)) throw new Error(`Add-on ${packId} names a file outside the repository: ${file.url}`);
      const alreadyStaged = sources.some(([root]) => {
        const child = relative(root, source);
        return !child || (!child.startsWith('..') && !isAbsolute(child) && statSync(root).isDirectory());
      });
      if (!alreadyStaged) sources.push([source, join(stagedRoot, rel)]);
    }
  }
}
if (runtimeOnly) {
  // The runtime reads these admitted metadata/fixture records directly.
  // Full historical proof trees remain in source and D receipts, outside the
  // installed backend. Existing full-source staging remains available.
  for (const name of [
    'C2h-engine-admission.json','C2g-engine-fragment-admission.json','C2g-engine-admission.json',
    'C2g-engine-pr1080-verified-build.json','PROOFS-b-revalidation.json',
    'C13g-motion/positive/report.json','C13g-contracts/connectors/report.json','C13g-contracts/font-geometry/report.json',
  ]) {
    const file = join(evidenceRoot, name);
    if (existsSync(file)) sources.push([file, join(stagedRoot,'scripts','evidence',name)]);
  }
}
const excludedNames = new Set(["__pycache__", ".pytest_cache", ".mypy_cache", ".agent_control", ".agent_runs", '.git', 'node_modules']);
const include = source => {
  if (runtimeOnly && resolve(source) === evidenceRoot) return false;
  const name = source.split(/[\\/]/).at(-1);
  if (excludedNames.has(name) || /\.(pyc|pyo)$/i.test(name)) return false;
  return !lstatSync(source).isSymbolicLink();
};

for (const [source] of sources) {
  if (!existsSync(source)) throw new Error(`Required backend source is missing: ${relative(repoRoot, source)}`);
}
if (existsSync(stagedRoot)) renameSync(stagedRoot, `${stagedRoot}.previous-${Date.now()}`);
const evolverCore = stageEvolverCore(repoRoot, stagedRoot);
const macHelpers = stageMacHelpers(repoRoot, stagedRoot);
const nativeTools = stageNativeTools(repoRoot, stagedRoot);
writeFileSync(join(stagedRoot, 'bin', CRATE_LICENCES), crateLicences(repoRoot));
for (const [source, destination] of sources) {
  mkdirSync(dirname(destination), { recursive: true });
  if (process.platform === "win32" && statSync(source).isDirectory() && resolve(source) !== resolve(repoRoot, 'config')) {
    // Bounded parallel copy avoids serial metadata waits on large proof trees.
    // /E never deletes; /XJ excludes linked files and directories like the
    // cross-platform filter. Robocopy 0..7 are successful copy outcomes.
    const result = spawnSync("robocopy.exe", [source, destination, "/E", "/XJ", "/MT:6", "/R:0", "/W:0",
      "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XD", ...excludedNames, ...(runtimeOnly ? [evidenceRoot] : []), "/XF", "*.pyc", "*.pyo"],
      { windowsHide: true, encoding: "utf8" });
    if (result.error || result.status === null || result.status >= 8) {
      throw new Error(`Backend copy failed for ${relative(repoRoot, source)}: ${result.error?.message || result.stdout || result.stderr || result.status}`);
    }
  } else {
    cpSync(source, destination, { recursive: true, filter: include });
  }
}

// The plugin's manual skills are generated here, from the manuals being staged, so an installed app never
// carries stale ones. The version file lets the installed backend report which build it is.
{
  const made = python([join(repoRoot, "scripts", "build_claude_plugin_skills.py"), "--out", join(stagedRoot, "plugins", "neyvia", "skills")]);
  if (made.status !== 0) throw new Error(`Claude plugin skills were not generated: ${made.stderr || made.stdout}`);
  writeFileSync(join(stagedRoot, "VERSION"), JSON.parse(readFileSync(join(repoRoot, "package.json"), "utf8")).version + "\n");
}

const required = [
  "src/grant_agent/cli.py",
  "plugins/neyvia/.claude-plugin/plugin.json",
  ".claude-plugin/marketplace.json",
  "VERSION",
  "src/grant_agent/web_backend.py",
  "scripts/run_web_backend.py",
  "web/dist/index.html",
  "web/dist/desktop-entry.json",
  "web/dist/THIRD_PARTY_LICENSES.txt",
  "docs/standard/1.1/primer.md",
  "src/neyvia_cl/o200k_base.tiktoken",
  "src/grant_agent/chat_stream.py",
  "src/grant_agent/codex_app_server_stream.py",
  "scripts/verify_authenticated_live_agent.py",
  "config/tool_suite_lock.json",
  "config/capability_packs.json",
  "config/neyvia_manuals.json",
  "config/fixcl_manual_cache.json",
  "manuals/cl/proofs.cl",
  ".codex/skills/jbheaven-enhanced-workflow/SKILL.md",
  "backend-requirements.txt",
  "src/grant_agent/managed_environment.py",
  "MODULES.md",
  "config/neyvia.modules.json",
  "config/neyvia_secret_broker.json",
  "apps/scroll-study/www/vendor/ts-fsrs.js",
];
for (const item of required) {
  if (!existsSync(join(stagedRoot, item))) throw new Error(`Staged backend is incomplete: ${item}`);
}

function stats(directory) {
  let files = 0;
  let bytes = 0;
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const full = join(directory, entry.name);
    if (entry.isDirectory()) {
      const nested = stats(full);
      files += nested.files;
      bytes += nested.bytes;
    } else {
      files++;
      bytes += statSync(full).size;
    }
  }
  return { files, bytes };
}
const sourceHashes = {};
const versionFile = join(stagedRoot, 'VERSION');
const expectedVersion = JSON.parse(readFileSync(join(repoRoot, 'package.json'), 'utf8')).version + '\n';
if (readFileSync(versionFile, 'utf8') !== expectedVersion) throw new Error('Staged backend version drifted');
sourceHashes.VERSION = createHash('sha256').update(readFileSync(versionFile)).digest('hex');
for (const name of required.filter(name => name !== 'backend-requirements.txt' && name !== 'VERSION')) {
  const digest = file => createHash('sha256').update(readFileSync(file)).digest('hex');
  if (digest(join(repoRoot,name)) !== digest(join(stagedRoot,name))) throw new Error(`Staged source drifted: ${name}`);
  sourceHashes[name] = digest(join(stagedRoot,name));
}
const moduleSourceHashes = {};
for (const [name, expected] of Object.entries(moduleRegistry.sourceHashes)) {
  if (missingModuleFiles.includes(name)) continue;
  const raw = readFileSync(join(stagedRoot, name));
  const text = raw.toString('utf8');
  const normalized = Buffer.from(text, 'utf8').equals(raw) ? Buffer.from(text.replace(/\r\n/g, '\n'), 'utf8') : raw;
  const actual = createHash('sha256').update(normalized).digest('hex');
  if (actual !== expected && allowMissing) driftedModuleFiles.push(name);
  else if (actual !== expected) throw new Error('Staged module source drifted: ' + name);
  moduleSourceHashes[name] = actual;
}
const tracked = spawnSync('git', ['ls-files', '-co', '--exclude-standard', '-z'], { cwd:repoRoot, encoding:'utf8', windowsHide:true, maxBuffer:64 * 1024 * 1024 });
if (tracked.status !== 0) throw new Error('The installer must be built from an editable Neyvia checkout.');
const names = new Set(tracked.stdout.split('\0').filter(Boolean));
// Every copied file matched the checkout above. Now the owner's files leave, and the hashes follow what stays.
if (!ownerPc) {
  const made = python([join(repoRoot, 'scripts', 'public_export.py'), '--staged', stagedRoot], [...names].join('\0'));
  if (made.status !== 0) throw new Error(`Private files were not taken out of the staged backend: ${made.stderr || made.stdout}`);
  const { removed, rewritten, private: priv } = JSON.parse(made.stdout);
  for (const name of priv) names.delete(name);
  for (const list of [missingModuleFiles, driftedModuleFiles]) list.splice(0, list.length, ...list.filter(name => !priv.includes(name)));
  for (const hashes of [sourceHashes, moduleSourceHashes]) {
    for (const name of removed) delete hashes[name];
    for (const name of rewritten) if (name in hashes) hashes[name] = createHash('sha256').update(readFileSync(join(stagedRoot, name))).digest('hex');
  }
  console.log(`For anyone: ${removed.length} private files left out, ${rewritten.length} rewritten.`);
  for (const name of required) if (!existsSync(join(stagedRoot, name))) throw new Error(`The private-file filter took out a file the app needs: ${name}`);
  if (!process.env.CI && !remapsBuildPaths()) console.warn('The desktop program built after this will hold the folder paths of this PC, and your account name with them. Build with `npm run installer`, which leaves them out.');
}
const result = stats(stagedRoot);
const inputScopes = ['src/', 'web/src/', 'web/public/', 'scripts/', 'config/', 'manuals/', 'docs/standard/', 'plugins/', 'packages/', 'apps/', 'templates/', 'tools/', 'modules/', '.claude-plugin/', 'rust/'];
const inputRoots = new Set(['package.json', 'package-lock.json', 'vite.config.mjs', 'web/index.html']);
const inputHashes = {};
for (const name of names) {
  if (!(inputRoots.has(name) || inputScopes.some(scope => name.startsWith(scope))) || name.split('/').some(part => ['__pycache__', 'node_modules', '.git', 'target', '.agent_control'].includes(part)) || name.endsWith('.pyc')) continue;
  const file = join(repoRoot, name);
  if (existsSync(file) && statSync(file).isFile()) inputHashes[name] = createHash('sha256').update(readFileSync(file)).digest('hex');
}
// In these folders the person's own files lie between ours. The move of a person's data out of the program folder
// (src/grant_agent/service_handover.py) tells them apart by this list of what was really packed.
const sharedHashes = {};
for (const folder of ['config', '.codex']) {
  for (const entry of readdirSync(join(stagedRoot, folder), { withFileTypes: true, recursive: true })) {
    if (!entry.isFile()) continue;
    const file = join(entry.parentPath, entry.name);
    sharedHashes[relative(stagedRoot, file).replaceAll('\\', '/')] = createHash('sha256').update(readFileSync(file)).digest('hex');
  }
}
writeFileSync(join(stagedRoot,'backend-bundle-manifest.json'),JSON.stringify({schema:'neyvia.backend-bundle.v1',
  // A portable Mac copy has its own resources and no editable Git tree.
  ...(ownerPc && !(process.platform === "darwin" && process.env.NEYVIA_PRIVATE_MAC_EDITION === "1")
    ? { sourceCheckout:repoRoot } : {}),
  runtimeArtifacts:[evolverCore, ...macHelpers, ...nativeTools],
  sourceHashes:inputHashes,
  mode:runtimeOnly?'runtime-only':'full-source', files:result.files,bytes:result.bytes,requiredSourceHashes:sourceHashes,moduleSourceHashes,sharedHashes,
  excludedProofHistory:runtimeOnly,excludedNames:[...excludedNames],dogfood:allowMissing,missingModuleFiles,driftedModuleFiles,generatedAt:new Date().toISOString()},null,2)+'\n');
if (missingModuleFiles.length) console.warn(`Dogfood build: skipped ${missingModuleFiles.length} registered files missing from this checkout: ${missingModuleFiles.join(', ')}`);
if (driftedModuleFiles.length) console.warn(`Dogfood build: ${driftedModuleFiles.length} files differ from the module registry's hashes (listed in the manifest)`);
if (!ownerPc && !existsSync(join(repoRoot, 'PUBLIC_COPY.json'))) {
  // Names only catch the private files someone thought of; this reads what is staged against the owner's own messages.
  // In a public copy the chats on this PC are somebody else's, and quoting Neyvia in one is no leak.
  const words = python([join(repoRoot, 'scripts', 'owner_words.py'), stagedRoot]);
  if (words.status === 2) console.warn(`The staged text was not fully compared with the owner's messages: ${words.stdout.trim().split('\n').at(-1)}`);
  else if (words.status !== 0) throw new Error(`The staged backend repeats the owner's own messages:\n${words.stdout || words.stderr}`);
}
console.log(`Backend bundle ready: ${result.files} files, ${(result.bytes / 1024 / 1024).toFixed(2)} MiB.`);
