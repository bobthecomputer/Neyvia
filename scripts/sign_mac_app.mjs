/** Sign a Mac app that carries programs of its own, and have Apple check it (notarisation) when asked to.
 *
 * Every program and library inside is signed first, then the app as a whole: Apple refuses an app with one unsigned file
 * in it, and an Apple-silicon Mac does not start an unsigned program. src-tauri/mac holds what the programs may do.
 * runtime.entitlements is for the bundled Python and Node: Node compiles while it runs, and both load packages the person
 * installs, which somebody else signed or nobody did. Node's own signature also asks for get-task-allow, which Apple
 * refuses, so Node is signed again too. */
import { closeSync, openSync, readFileSync, readSync, readdirSync, rmSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';

/** Whether a file begins like a Mac program or library. */
export function isMachO(head) {
  if (head.length < 8) return false;
  // Several processors in one file. A Java class begins with the same four bytes, but its next number is 45 or more.
  return head.readUInt32LE(0) === 0xfeedfacf || (head.readUInt32BE(0) === 0xcafebabe && head.readUInt32BE(4) < 20);
}

function machOFiles(folder) {
  return readdirSync(folder, { withFileTypes: true, recursive: true }).filter(entry => entry.isFile())
    .map(entry => join(entry.parentPath, entry.name)).filter(file => {
      const head = Buffer.alloc(8), handle = openSync(file);
      try { return isMachO(head.subarray(0, readSync(handle, head, 0, 8, 0))); } finally { closeSync(handle); }
    });
}

/** Only a "Developer ID Application" certificate from Apple opens on other people's Macs. `identity` may be its name or
 * its fingerprint; "-" and a certificate somebody made are for the Mac the app was built on. */
export function isDeveloperId(identity, run) {
  if (identity === '-') return false;
  if (identity.startsWith('Developer ID Application')) return true;
  const listed = run('security', ['find-identity', '-v', '-p', 'codesigning']).stdout || '';
  return listed.split('\n').some(line => line.includes(identity) && line.includes('"Developer ID Application'));
}

/** Apple's rules for a published app: the hardened runtime, and the time of signing from Apple's clock. */
const strength = released => released ? ['--options', 'runtime', '--timestamp'] : ['--timestamp=none'];

export function signInside(repo, app, { identity, released, must }) {
  const resources = join(app, 'Contents', 'Resources');
  const files = machOFiles(resources), runs = file => dirname(file) === join(resources, 'runtime', 'bin') && /^(node|python3\.\d+)$/.test(basename(file));
  const sign = (some, more = []) => {
    for (let from = 0; from < some.length; from += 100) must('codesign', ['--force', '--sign', identity, ...strength(released), ...more, ...some.slice(from, from + 100)]);
  };
  sign(files.filter(file => !runs(file)));
  sign(files.filter(runs), ['--entitlements', join(repo, 'src-tauri', 'mac', 'runtime.entitlements')]);
  return files.length;
}

export const signApp = (repo, app, { identity, released, must }) =>
  must('codesign', ['--force', '--sign', identity, ...strength(released), '--entitlements', join(repo, 'src-tauri', 'mac', 'app.entitlements'), app]);

/** How to sign in to Apple's check, or null when the owner gave nothing for it. Only ways that keep the secret out of the
 * command line, where every program on this Mac could read it. */
export function notaryLogin(env, profile = '') {
  if (profile) return ['--keychain-profile', profile];
  const names = ['APPLE_API_KEY_PATH', 'APPLE_API_KEY', 'APPLE_API_ISSUER'], missing = names.filter(name => !env[name]);
  if (missing.length === names.length) return null;
  if (missing.length) throw new Error(`Apple's check needs ${names.join(', ')} together. Not set: ${missing.join(', ')}.`);
  return ['--key', env.APPLE_API_KEY_PATH, '--key-id', env.APPLE_API_KEY, '--issuer', env.APPLE_API_ISSUER];
}

/** Send an app or a disk image to Apple, wait for the answer and attach it, so the first start works without internet. */
export function notarize(file, login, { run, must }) {
  const sent = file.endsWith('.app') ? `${file}.zip` : file;
  if (sent !== file) must('ditto', ['-c', '-k', '--keepParent', file, sent]);
  let answer;
  try {
    const done = run('xcrun', ['notarytool', 'submit', sent, '--wait', '--timeout', '1h', '--output-format', 'json', ...login]);
    try { answer = JSON.parse(done.stdout); } catch { throw new Error(`Apple's check gave no answer: ${done.stderr || done.stdout}`); }
  } finally {
    if (sent !== file) rmSync(sent, { force: true });
  }
  if (answer.status !== 'Accepted') {
    const log = answer.id ? run('xcrun', ['notarytool', 'log', answer.id, ...login]).stdout : '';
    throw new Error(`Apple did not accept ${basename(file)}: ${answer.message || answer.status}\n${log}`);
  }
  must('xcrun', ['stapler', 'staple', file]);
}

/** Whether installed apps take a file as an update: its signature opens with the public key they hold, and the file name
 * signed with it is this file's. They compare that name with the version they are offered. */
export async function signedForInstalledApps(file, signature, publicKey) {
  const { createHash, createPublicKey, verify } = await import('node:crypto');
  const second = text => Buffer.from(Buffer.from(text.trim(), 'base64').toString('utf8').split('\n')[1] || '', 'base64');
  const key = second(publicKey), signed = second(signature); // "Ed", 8 bytes of key number, then the key; "ED", number, signature
  if (key.length !== 42 || signed.length !== 74 || !key.subarray(2, 10).equals(signed.subarray(2, 10))) return false;
  const ed25519 = createPublicKey({ key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), key.subarray(10)]), format: 'der', type: 'spki' });
  if (!verify(null, createHash('blake2b512').update(readFileSync(file)).digest(), ed25519, signed.subarray(10))) return false;
  const [, , line = '', seal = ''] = Buffer.from(signature.trim(), 'base64').toString('utf8').split('\n'), note = line.replace(/^trusted comment: /, '');
  return note.split('\t').includes(`file:${basename(file)}`)
    && verify(null, Buffer.concat([signed.subarray(10), Buffer.from(note)]), ed25519, Buffer.from(seal, 'base64'));
}
