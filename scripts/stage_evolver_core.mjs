/** Build and stage the exact native evaluator instead of requiring Cargo on an installed PC. */
import { copyFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';

/** The build environment that keeps this computer's folder paths, and with them the account name, out of compiled programs.
 * Rust uses the last rule that matches, so the more exact folders come after the home folder. */
export function buildPathsRemapped(repo, env = process.env, home = homedir()) {
  const flags = env.CARGO_ENCODED_RUSTFLAGS !== undefined
    ? env.CARGO_ENCODED_RUSTFLAGS.split('\x1f').filter(Boolean) : (env.RUSTFLAGS || '').split(/\s+/).filter(Boolean);
  const folders = [[resolve(home), 'home'], [resolve(env.CARGO_HOME || join(home, '.cargo')), 'cargo'], [resolve(repo), 'neyvia']];
  return { ...env, CARGO_ENCODED_RUSTFLAGS: [...flags, ...folders.map(([from, to]) => `--remap-path-prefix=${from}=${to}`)].join('\x1f') };
}

/** The build environment of a program that ships beside the app. On Windows it carries the C runtime in itself: otherwise it starts
 * only on a PC where some other program installed Microsoft's Visual C++ runtime. (The app itself does this through tauri-build.) */
export function shippedProgramEnv(repo, platform = process.platform, env = process.env, home = homedir()) {
  const built = buildPathsRemapped(repo, env, home);
  return platform === 'win32' ? { ...built, CARGO_ENCODED_RUSTFLAGS: `${built.CARGO_ENCODED_RUSTFLAGS}\x1f-C\x1ftarget-feature=+crt-static` } : built;
}
/** Stop the build when a Windows program would still ask the PC for that runtime. */
export function needsNoRuntime(program, name) {
  if (/vcruntime\d+\w*\.dll/i.test(readFileSync(program, 'latin1'))) throw new Error(`The program ${name} needs Microsoft's Visual C++ runtime, which not every PC has. Build it with -C target-feature=+crt-static.`);
}
export const remapsBuildPaths = (env = process.env) => `${env.CARGO_ENCODED_RUSTFLAGS || ''} ${env.RUSTFLAGS || ''}`.includes('--remap-path-prefix');

export function stageEvolverCore(repo, backend, { run = spawnSync, platform = process.platform } = {}) {
  const project = join(repo, 'rust', 'evolver-core');
  const target = join(project, 'target');
  const built = run('cargo', ['build', '--locked', '--release', '--manifest-path', join(project, 'Cargo.toml'), '--target-dir', target],
    { cwd: repo, windowsHide: true, encoding: 'utf8', env: shippedProgramEnv(repo, platform) });
  if (built.error || built.status !== 0) throw new Error(`The learning evaluator could not be built: ${built.error?.message || built.stderr || built.stdout}`);
  const name = platform === 'win32' ? 'evolver-text-core.exe' : 'evolver-text-core';
  const source = join(target, 'release', name);
  if (!existsSync(source)) throw new Error('The learning evaluator build did not produce its executable.');
  if (platform === 'win32') needsNoRuntime(source, name);
  mkdirSync(join(backend, 'bin'), { recursive: true });
  copyFileSync(source, join(backend, 'bin', name));
  // Frozen judge identity includes source and lockfile, even in installed mode.
  for (const file of ['Cargo.toml', 'Cargo.lock', 'src/main.rs']) {
    const destination = join(backend, 'rust', 'evolver-core', file);
    mkdirSync(dirname(destination), { recursive: true });
    copyFileSync(join(project, file), destination);
  }
  return { path: `bin/${name}`, sha256: createHash('sha256').update(readFileSync(source)).digest('hex') };
}
