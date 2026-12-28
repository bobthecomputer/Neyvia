// Read-only installed-service observation. Reuse an existing authenticated browser session.
// Output contains clocks, counts and hashes, never chat text or authentication data.
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { createHash } from 'node:crypto';
import http from 'node:http';
import https from 'node:https';
const [authPath, output, seconds = '600', base] = process.argv.slice(2);
if (!authPath || !output || !base) throw new Error('Usage: node scripts/measure_summary_cadence.mjs <session file> <output file> <seconds> <URL>');
if (!['http:', 'https:'].includes(new URL(base).protocol)) throw new Error('Supply an HTTP or HTTPS URL.');
const auth = JSON.parse(await readFile(authPath, 'utf8'));
const cookie = auth.cookies.filter(row => row.domain === new URL(base).hostname).map(row => `${row.name}=${row.value}`).join('; ');
const hash = value => createHash('sha256').update(JSON.stringify(value)).digest('hex').slice(0, 16);
function request(path, body) {
  const url = new URL(path, base);
  return new Promise((resolve, reject) => {
    const encoded = body == null ? null : JSON.stringify(body);
    const req = (url.protocol === 'https:' ? https : http).request(url, { method: encoded ? 'POST' : 'GET', agent: false,
      headers: { Cookie: cookie, Connection: 'close', ...(encoded ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(encoded) } : {}) } }, res => {
      const chunks = []; res.on('data', chunk => chunks.push(chunk)); res.on('error', reject);
      res.on('end', () => { try { resolve({ status: res.statusCode, body: JSON.parse(Buffer.concat(chunks)) }); } catch (error) { reject(error); } });
    });
    req.on('error', reject); req.setTimeout(20000, () => req.destroy(new Error('Read timed out'))); req.end(encoded);
  });
}
async function read(command, payload) {
  const start = performance.now();
  const { status, body } = await request('/api/backend', { command, payload });
  if (status !== 200 || !body.ok) throw new Error(`${command}: ${status} ${body.error?.code || ''}`);
  return { data: body.data, ms: Math.round(performance.now() - start) };
}
const initial = await read('connected_sessions_list_command', { limit: 500 });
const selected = initial.data.sessions.filter(row => row.status === 'working' && /chat-story/.test(row.cwd || row.project_root || '')).slice(0, 2);
if (!selected.length) throw new Error('No selected active chats; cannot claim an active-run observation.');
const aliases = new Map(selected.map((row, index) => [row.id, `chat-${index + 1}`]));
const report = { kind: 'read-only service sampling, not UI render latency', intervalMs: 15000, startedAt: new Date().toISOString(), samples: [] };
await mkdir(dirname(output), { recursive: true });
const started = Date.now();
do {
  const sampledAt = new Date().toISOString();
  const results = await Promise.allSettled(selected.map(async row => {
    const sidebar = await read('sidebar_state_command', { ids: [row.id] });
    const view = await read('connected_session_run_view_command', { id: row.id });
    const page = await read('connected_session_read_command', { id: row.id, limit: 100 });
    const progress = sidebar.data.sessions?.[0]?.sidebar?.progress;
    const last = page.data.items?.at(-1);
    return { chat: aliases.get(row.id), sampledAt, sidebarMs: sidebar.ms, viewMs: view.ms, pageMs: page.ms,
      progressAt: progress?.at, progressHash: hash(progress?.text || ''), stepAt: last?.at,
      storyVersion: view.data.story?.version, storyCount: view.data.story?.count, storyLatestAt: view.data.story?.moments?.at(-1)?.at,
      imageCount: view.data.assets?.filter(asset => asset.kind === 'image').length,
      working: view.data.working };
  }));
  const attention = await request('/api/ui/attention?since=0').then(({ status, body }) => { const d = body.data || body; return { status, cursor: d.cursor, latestAt: d.events?.[0]?.at, count: d.events?.length }; }).catch(e => ({ error: e.message }));
  report.samples.push({ sampledAt, chats: results.map(r => r.status === 'fulfilled' ? r.value : { error: r.reason.message }), attention });
  report.endedAt = new Date().toISOString();
  await writeFile(output, JSON.stringify(report, null, 2));
  console.log(JSON.stringify({ sampledAt, samples: report.samples.length, errors: results.filter(r => r.status === 'rejected').length }));
  if (Date.now() - started >= Number(seconds) * 1000) break;
  await new Promise(resolve => setTimeout(resolve, Math.min(15000, Number(seconds) * 1000 - (Date.now() - started))));
} while (true);
