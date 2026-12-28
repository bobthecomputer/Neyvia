// Register the n6 error model cases in the existing executable CL contract runner.
import { readFileSync, writeFileSync } from 'node:fs';
const path = 'config/proofs/proofs-e-models.json';
const source = readFileSync(path, 'utf8');
const manifest = JSON.parse(source);
const cases = [
  [{ code: 'network' }, 'offline'], [{ message: 'request timed out' }, 'timeout'],
  [{ status: 401 }, 'signed_out'], [{ status: 429 }, 'rate_limit'],
  [{ code: 'insufficient_quota' }, 'quota'], [{ status: 503 }, 'unavailable'],
  [{ status: 403 }, 'permission'], [{ status: 404 }, 'not_found'],
  [{ code: 'ENOSPC' }, 'disk_full'], [{ status: 422 }, 'invalid'],
  [{ message: 'interrupted' }, 'interrupted'],
  [{ code: 'ownership_conflict', status: 409, message: 'Another device owns this chat, or a handoff is frozen. Open Devices and controls to request control.' }, 'device_control'],
  [{ message: 'Traceback\n File "engine.py", line 20\nRuntimeError: opaque details' }, 'crash'],
  [{ message: '{"nested":{"error":"unknown failure"}}' }, 'crash'],
  ['', 'crash'],
];
if (!manifest.actions.includes('errors.present')) manifest.actions.push('errors.present');
manifest.procedures = manifest.procedures.filter(row => row.id !== 'errors.model-procedure');
manifest.procedures.push({ id: 'errors.model-procedure', actions: cases.map(([input, kind]) => ({ module: 'error', function: 'presentError', args: [input], goals: [{ path: 'kind', value: kind }] })) });
writeFileSync(path, (JSON.stringify(manifest, null, 2) + '\n').replaceAll('\n', source.includes('\r\n') ? '\r\n' : '\n'));
const manual = 'manuals/cl/design.cl';
let text = readFileSync(manual, 'utf8');
if (!text.includes('"id":"errors.present"')) {
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const proof = { checkedAt: ['web/src/neyvia/next/nxErrorModel.js:presentError -> checkedProofsEModel', 'scripts/proofs-e-models.mjs:runProofsEModels'], claim: 'Every common error kind maps to a short plain title, sentence and action. Original diagnostics are bounded and redacted separately; inline, panel, chat and toast notices hide them behind selectable copyable Details. Network read recovery never replays writes.', id: 'errors.present', impact: ['All web error notices and Claude Code mod error guidance'], phase: 'post' };
  text = text.replace(eol, eol + '-- @proof ' + JSON.stringify(proof) + eol);
  writeFileSync(manual, text);
}
const guidance = 'Errors in Neyvia and the Claude Code mod use a short human title, one sentence about the impact, and one available recovery action. Keep provider diagnostics, HTTP codes, JSON and tracebacks behind Details and Copy details. A dropped connection is Reconnecting, not a red failure; retry only reads, never resend uncertain work.';
if (!text.includes(guidance)) {
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const keys = text.split(/\r?\n/).filter(line => line.startsWith('-- @record ')).map(line => JSON.parse(line.slice(11))).filter(row => row.chapter === 'copy' && row.section === 'guidance').map(row => Number(row.key)).filter(Number.isFinite);
  text += eol + '-- @record ' + JSON.stringify({ chapter: 'copy', data: guidance, key: String(Math.max(-1, ...keys) + 1), section: 'guidance' }) + eol + `M design ${JSON.stringify(guidance)} src:"authored manual" state:verified` + eol;
  writeFileSync(manual, text);
}
const parityPath = 'plugins/neyvia/parity.json';
const paritySource = readFileSync(parityPath, 'utf8'), parity = JSON.parse(paritySource);
// Existing registered routes missing from the baseline declaration prevented the scratch mod from starting.
for (const name of ['agents.work_adopt','design.preview.action','design.preview.close','design.preview.image','design.preview.observe','design.preview.open','design.review','devices.controls','devices.handoff','devices.ownership','image.directions','manual.rollback','maturity.status','permissions.check','permissions.propose','permissions.status','program.journey','program.journey.status']) if (!parity.tools.includes(name)) parity.tools.push(name);
parity.tools.sort();
parity.errorPresentation = { manual: 'design/copy', contract: 'errors.present', diagnosticAction: 'Details / Copy details', retryBoundary: 'Read-only connection recovery; never replay uncertain writes' };
writeFileSync(parityPath, (JSON.stringify(parity, null, 2) + '\n').replaceAll('\n', paritySource.includes('\r\n') ? '\r\n' : '\n'));
