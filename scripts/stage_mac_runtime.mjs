/** The programs the Mac app brings along, so that nobody has to install them: Python with Neyvia's packages, Node.js with
 * npm, and uv. src-tauri/mac-runtime.json names the versions; every download is compared with the checksum there. */
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { basename, dirname, join } from 'node:path';

const sha256 = file => createHash('sha256').update(readFileSync(file)).digest('hex');

/** npm would put `npm install -g` beside the Node it runs with, inside the signed app: the signature would no longer be
 * valid and the next update would remove the tool. This is npm's own file for whoever packs it. The folder is the one
 * Neyvia already looks for tools in (neyvia_managed_runtime_root). A prefix in the person's ~/.npmrc still wins, and a
 * Node of their own never reads this. */
export const NPMRC = '; The Neyvia app is signed and must not change, so global tools go to Neyvia\'s folder in your home folder.\nprefix=${HOME}/.neyvia/runtime\n';

/** Python writes compiled files beside the code it loads, and one such file makes the app's signature invalid. The app names
 * another folder when it starts its service, but a Python started with -I (Neyvia's own checks beside a running agent are)
 * or from a program that passes no settings on never hears of it. Python runs this file at every start, in every
 * environment somebody makes with it too. */
export const SITE = `# The Neyvia app is signed and must not change, so compiled files go to Neyvia's folder in your home folder.
import os
import sys

# -B stops automatic writes, but the backend also calls compileall directly.
if sys.pycache_prefix is None:
    folder = os.path.expanduser("~/.neyvia/cache/python")
    if os.path.isabs(folder):
        sys.pycache_prefix = folder
    else:
        sys.dont_write_bytecode = True
`;

/** An archive with the right checksum: one that is already in `folder`, else from its maker's address. */
export async function download({ url, sha256: wanted }, folder, get = fetch) {
  const file = join(folder, basename(new URL(url).pathname));
  if (existsSync(file) && sha256(file) === wanted) return file;
  console.log(`Downloading ${url}`);
  const answer = await get(url);
  if (!answer.ok) throw new Error(`${url} answered HTTP ${answer.status}. Try again, or put the file in ${folder} yourself.`);
  const data = Buffer.from(await answer.arrayBuffer());
  const found = createHash('sha256').update(data).digest('hex');
  if (found !== wanted) throw new Error(`${url} is not the file src-tauri/mac-runtime.json names (sha256 ${found}, expected ${wanted}). It was not used.`);
  mkdirSync(folder, { recursive: true });
  writeFileSync(`${file}.part`, data);
  renameSync(`${file}.part`, file);
  return file;
}

/** Python as uv installs it, without what only building against it or testing it needs. */
function stagePython(source, runtime, must) {
  const minor = readdirSync(join(source, 'lib')).find(name => /^python3\.\d+$/.test(name));
  const library = join(source, 'lib', minor);
  const left = path => {
    const name = basename(path);
    return name === '__pycache__' || name === 'pkgconfig' || name.startsWith('config-3.') || name.endsWith('.tbd.in')
      || dirname(path) === join(library, 'site-packages');
  };
  cpSync(join(source, 'lib'), join(runtime, 'lib'), { recursive: true, verbatimSymlinks: true, filter: path => !left(path) });
  cpSync(join(source, 'bin', minor), join(runtime, 'bin', minor));
  for (const name of ['python3', 'python']) symlinkSync(minor, join(runtime, 'bin', name));
  // uv writes the folder it installed to into these two; the app is moved to wherever the person puts it.
  must('install_name_tool', ['-id', `@rpath/lib${minor}.dylib`, join(runtime, 'lib', `lib${minor}.dylib`)]);
  for (const name of readdirSync(join(runtime, 'lib', minor)).filter(name => name.startsWith('_sysconfigdata_'))) {
    const file = join(runtime, 'lib', minor, name);
    writeFileSync(file, readFileSync(file, 'utf8').replaceAll(realpathSync(source), '/install').replaceAll(source, '/install'));
  }
  cpSync(join(library, 'LICENSE.txt'), join(runtime, 'licenses', 'CPython.txt'));
  return { python: join(runtime, 'bin', minor), library: join(runtime, 'lib', minor), packages: join(runtime, 'lib', minor, 'site-packages') };
}

/** Node.js and npm. The other half of the archive is for building Node add-ons and for corepack. */
function stageNode(source, runtime) {
  cpSync(join(source, 'bin', 'node'), join(runtime, 'bin', 'node'));
  cpSync(join(source, 'lib', 'node_modules', 'npm'), join(runtime, 'lib', 'node_modules', 'npm'), { recursive: true, verbatimSymlinks: true });
  for (const name of ['npm', 'npx']) symlinkSync(`../lib/node_modules/npm/bin/${name}-cli.js`, join(runtime, 'bin', name));
  writeFileSync(join(runtime, 'lib', 'node_modules', 'npm', 'npmrc'), NPMRC);
  cpSync(join(source, 'LICENSE'), join(runtime, 'licenses', 'Node.txt'));
}

/** Precompile the imports Python needs before sitecustomize can redirect later writes.
 * Skip site initialization here, or our own cache redirect sends these files to the build user's home. */
export function compileStartup(python, library, must, env) {
  must(python, ['-I', '-S', '-B', '-m', 'compileall', '-q', '-f', '-l', '--invalidation-mode', 'unchecked-hash', '.', 'encodings', 'collections', 're'], { cwd: library, env });
}

/** Fill `runtime`, an empty or missing folder. `work` keeps the downloads between two builds. Returns the Python in it. */
export async function stageMacRuntime(repo, runtime, { work, downloads = join(work, 'downloads'), must, env = process.env }) {
  const wanted = JSON.parse(readFileSync(join(repo, 'src-tauri', 'mac-runtime.json'), 'utf8'));
  for (const folder of ['bin', 'lib', 'licenses']) mkdirSync(join(runtime, folder), { recursive: true });
  mkdirSync(work, { recursive: true });
  const unpacked = mkdtempSync(join(work, 'unpacked-'));
  try {
    for (const tool of ['node', 'uv']) must('tar', ['-xzf', await download(wanted[tool], downloads), '-C', unpacked]);
    const [node, uvFolder] = ['node-v', 'uv-'].map(start => join(unpacked, readdirSync(unpacked).find(name => name.startsWith(start))));
    stageNode(node, runtime);
    const uv = join(runtime, 'bin', 'uv');
    cpSync(join(uvFolder, 'uv'), uv);
    chmodSync(uv, 0o755);
    for (const [name, file] of [['uv-MIT.txt', 'LICENSE-MIT'], ['uv-APACHE.txt', 'LICENSE-APACHE']]) cpSync(join(repo, 'third_party', 'uv', file), join(runtime, 'licenses', name));

    const pythons = env.UV_PYTHON_INSTALL_DIR || join(work, 'python');
    // Outside the checkout's project, and without the settings somebody has for uv or pip.
    const uvRun = args => must(uv, [...args, '--no-config', '--no-progress'], { cwd: work, env: { ...env, UV_PYTHON_INSTALL_DIR: pythons } });
    uvRun(['python', 'install', wanted.python, '--no-bin']);
    const python = stagePython(join(pythons, `cpython-${wanted.python}-macos-aarch64-none`), runtime, must);
    // Copied, not linked to uv's cache: signing changes these files.
    // The list names every package with its checksum, also the ones other packages need: nothing else is installed.
    uvRun(['pip', 'install', '--python', python.python, '--target', python.packages, '--require-hashes', '--no-deps', '--only-binary', ':all:', '--link-mode', 'copy',
      '--requirements', join(repo, 'src-tauri', 'resources', 'backend-requirements.txt')]);
    uvRun(['pip', 'check', '--python', python.python]);
    writeFileSync(join(python.library, 'sitecustomize.py'), SITE);
    compileStartup(python.python, python.library, must, env);
    // Start scripts with this computer's paths in them; Neyvia starts these packages by name.
    for (const name of ['bin', '.lock']) rmSync(join(python.packages, name), { recursive: true, force: true });
    return python.python;
  } finally {
    rmSync(unpacked, { recursive: true, force: true });
  }
}
