// Runs the interface's tests: tests/*.mjs and web/src/**/*.test.js. The files are named one by one, because a Node before 21
// does not read patterns after --test, and Neyvia runs on 20.19 too. What follows the command goes to Node:
// npm run test:frontend -- --test-name-pattern "sidebar"
import { spawnSync } from 'node:child_process';
import { readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const inside = (folder) => {
  try {
    return readdirSync(join(root, folder), { withFileTypes: true });
  } catch (error) {
    if (error.code === 'ENOENT') return []; // a public copy has no tests folder
    throw error;
  }
};
const below = (folder) => inside(folder).flatMap((entry) => entry.isDirectory()
  ? below(`${folder}/${entry.name}`)
  : entry.name.endsWith('.test.js') ? [`${folder}/${entry.name}`] : []);
const files = [...inside('tests').filter((entry) => entry.name.endsWith('.mjs')).map((entry) => `tests/${entry.name}`), ...below('web/src')].sort();
if (!files.length) {
  console.error('No interface tests found in tests or web/src.');
  process.exit(1);
}
const run = spawnSync(process.execPath, ['--test', ...process.argv.slice(2), ...files], { cwd: root, stdio: 'inherit', windowsHide: true });
if (run.error) throw run.error;
process.exit(run.status ?? 1);
