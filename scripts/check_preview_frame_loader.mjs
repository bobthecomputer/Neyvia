import assert from 'node:assert/strict';
import path from 'node:path';
import { build } from 'esbuild';

// Bundled as the interface is built: the thread groups reach nxBus.js, which reads Vite's import.meta.env.
const bundled = await build({ stdin: { contents: `
  export { frameLoader } from './web/src/neyvia/next/nxFrameLoader.js';
  export { groupItems } from './web/src/neyvia/next/nxThreadGroups.js';`, resolveDir: path.resolve(import.meta.dirname, '..') },
  bundle: true, format: 'esm', platform: 'node', write: false, loader: { '.css': 'empty' },
  define: { 'import.meta.env.DEV': 'false' } });
const { frameLoader, groupItems } = await import(`data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].text).toString('base64')}`);

const pending = [], loaded = [], errors = [];
const settle = () => new Promise(resolve => setImmediate(resolve));
const queue = frameLoader(frame => new Promise((resolve, reject) => pending.push({ frame, resolve, reject })),
  frame => loaded.push(frame), error => errors.push(error.message));
queue.push(1);
await settle();
for (let frame = 2; frame <= 100; frame++) queue.push(frame);
assert.equal(pending.length, 1, 'Only one image decode may run');
pending[0].resolve();
await settle();
assert.deepEqual(loaded, [1], 'Frequent incoming frames must not starve first pixels');
assert.equal(pending[1].frame, 100, 'Intermediate queued frames must be coalesced');
pending[1].reject(new Error('actual image decode failure'));
await settle();
assert.deepEqual(errors, ['actual image decode failure']);
queue.push(101);
await settle();
pending[2].resolve();
await settle();
assert.deepEqual(loaded, [1, 101], 'A failed decode must not block subsequent frames');
queue.push(102);
await settle();
queue.close();
pending[3].resolve();
await settle();
assert.deepEqual(loaded, [1, 101], 'Closed windows must not publish stale images');
console.log('Preview frame queue: starvation, coalescing, error recovery and window teardown passed.');
const transcript = ['assistant', 'tool', 'reasoning', 'tool', 'assistant'].map((kind, index) => ({ kind, id: String(index) }));
assert.deepEqual(groupItems(transcript, 'summaries').map(row => row.type), ['assistant', 'tools', 'assistant']);
console.log('Steps and the thinking between them read as one line between two messages.');
