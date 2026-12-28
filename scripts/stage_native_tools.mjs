/** Put the programs Neyvia's tools call into the staged backend's bin/. An installed PC has no Rust, npm or Node to make them with:
 * without the asset programs the effects, texture and art tools only say "not built", without esbuild no app can be created. */
import { chmodSync, copyFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { needsNoRuntime, shippedProgramEnv } from './stage_evolver_core.mjs';

const ASSET_CRATES = ['vfx-forge', 'texture-forge', 'art-judge', 'laya2d'];

export function stageNativeTools(repo, backend, { run = spawnSync, platform = process.platform, arch = process.arch, env = process.env, home = homedir() } = {}) {
  const suffix = platform === 'win32' ? '.exe' : '';
  const bin = join(backend, 'bin');
  mkdirSync(bin, { recursive: true });
  const must = (command, args, options, what) => {
    const done = run(command, args, { windowsHide: true, encoding: 'utf8', ...options });
    if (done.error || done.status !== 0) throw new Error(`${what}: ${done.error?.message || done.stderr || done.stdout}`);
  };
  const stage = (source, name) => {
    if (!existsSync(source)) throw new Error(`The program ${name} is missing: ${source}`);
    const staged = join(bin, name + suffix);
    copyFileSync(source, staged);
    chmodSync(staged, 0o755);
    // A Mac refuses a downloaded app that holds a program its maker did not sign.
    const identity = env.APPLE_SIGNING_IDENTITY;
    if (platform === 'darwin' && identity && identity !== '-') {
      must('codesign', ['--force', '--options', 'runtime', '--timestamp', '--sign', identity, staged], {}, `The program ${name} could not be signed`);
    }
    return { path: `bin/${name}${suffix}`, sha256: createHash('sha256').update(readFileSync(staged)).digest('hex') };
  };
  // One shared target folder, and each crate's own .cargo/config.toml (read from the crate's folder) for the rest.
  const target = join(repo, 'rust', 'target');
  const programs = ASSET_CRATES.map(crate => {
    must('cargo', ['build', '--locked', '--release', '--target-dir', target], { cwd: join(repo, 'rust', crate), env: shippedProgramEnv(repo, platform, env, home) },
      `The program ${crate} could not be built`);
    const built = join(target, 'release', crate + suffix);
    if (platform === 'win32' && existsSync(built)) needsNoRuntime(built, crate);
    return stage(built, crate);
  });
  // npm keeps the program itself in a package per platform; on Windows it is not in a bin folder.
  const packaged = join(repo, 'node_modules', '@esbuild', `${platform}-${arch}`, ...(platform === 'win32' ? ['esbuild.exe'] : ['bin', 'esbuild']));
  if (!existsSync(packaged)) throw new Error(`The script bundler esbuild is missing (${packaged}). Run npm ci first.`);
  programs.push(stage(packaged, 'esbuild'));
  copyFileSync(join(repo, 'node_modules', 'esbuild', 'LICENSE.md'), join(bin, 'esbuild-LICENSE.md'));
  return programs;
}
