/** Build Neyvia's small Mac programs into the staged backend. An installed Mac has no Swift compiler to build them with:
 * without neyvia-peer-vault it can't link other PCs or keep passwords, without neyvia-vision-text it can't read words in pictures. */
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';

const HELPERS = { 'neyvia-peer-vault': 'PeerVault.swift', 'neyvia-vision-text': 'VisionText.swift' };

export function stageMacHelpers(repo, backend, { run = spawnSync, platform = process.platform, arch = process.arch, identity = process.env.APPLE_SIGNING_IDENTITY } = {}) {
  if (platform !== 'darwin') return [];
  mkdirSync(join(backend, 'bin'), { recursive: true });
  const must = (command, args, what) => {
    const done = run(command, args, { cwd: repo, encoding: 'utf8' });
    if (done.error || done.status !== 0) throw new Error(`${what}: ${done.error?.message || done.stderr || done.stdout}`);
  };
  return Object.entries(HELPERS).map(([name, source]) => {
    const built = join(backend, 'bin', name);
    must('swiftc', ['-target', `${arch === 'x64' ? 'x86_64' : 'arm64'}-apple-macosx14.0`, '-O', join(repo, 'native', 'macos', source), '-o', built],
      `The Mac helper ${name} could not be built (it needs Apple's command line tools: xcode-select --install)`);
    // The keychain remembers which program made a key by its signature, so a released copy carries the app's own.
    if (identity && identity !== '-') must('codesign', ['--force', '--options', 'runtime', '--timestamp', '--sign', identity, built], `The Mac helper ${name} could not be signed`);
    return { path: `bin/${name}`, sha256: createHash('sha256').update(readFileSync(built)).digest('hex') };
  });
}
