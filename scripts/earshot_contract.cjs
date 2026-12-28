// ASR admission contract only. No model downloads, model inference, or ASR changes.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const http = require('node:http');
const path = require('node:path');

// Earshot 1.0 (venv-1.0) first, the older 0.2 venv as fallback; NEYVIA_EARSHOT_HOME names another install folder.
const fs = require('node:fs');
const home = process.env.NEYVIA_EARSHOT_HOME || path.resolve(__dirname, '../.agent_control/earshot');
const python = ['venv-1.0', 'venv'].map(v => path.join(home, v, 'Scripts', 'python.exe')).find(p => fs.existsSync(p))
  || path.join(home, 'venv', 'Scripts', 'python.exe');
function guard(origin) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-c', 'from earshot.models.device import priority; priority("cuda"); print("admitted")'], {
      env: {...process.env, EARSHOT_ASR_URLS: origin}, windowsHide: true,
    });
    let stdout = '', stderr = '';
    child.stdout.on('data', data => { stdout += data; });
    child.stderr.on('data', data => { stderr += data; });
    child.once('error', reject);
    child.once('close', code => resolve({code, stdout, stderr}));
  });
}

test('GPU review yields to ASR and fails closed on unknown health', async () => {
  let state = {device: 'cuda', state: 'ready'};
  const server = http.createServer((req, res) => {
    assert.equal(req.url, '/v1/health');
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify(state));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  try {
    let result = await guard(origin);
    assert.notEqual(result.code, 0);
    assert.match(result.stderr, /ASR has GPU priority/);
    state = {device: 'cuda', state: 'off'};
    result = await guard(origin);
    assert.equal(result.code, 0, result.stderr);
    assert.equal(result.stdout.trim(), 'admitted');
    state = {}; // An unknown live service must not be treated as idle.
    result = await guard(origin);
    assert.notEqual(result.code, 0);
    state = {device: null, state: 'loading'}; // Real Phonon health before CUDA weights load.
    result = await guard(origin);
    assert.notEqual(result.code, 0);
    assert.match(result.stderr, /ASR has GPU priority/);
    result = await guard('https://example.com');
    assert.notEqual(result.code, 0);
    assert.match(result.stderr, /loopback HTTP origins/);
  } finally {
    await new Promise(resolve => server.close(resolve));
  }
  // On Windows a closed loopback port returns refusal after about 2 seconds.
  // It must admit only a real refusal, not a timeout from an unresponsive server.
  const stopped = await guard(origin);
  assert.equal(stopped.code, 0, stopped.stderr);
  const stalled = http.createServer(() => {});
  await new Promise(resolve => stalled.listen(0, '127.0.0.1', resolve));
  try {
    const unknown = await guard(`http://127.0.0.1:${stalled.address().port}`);
    assert.notEqual(unknown.code, 0);
    assert.match(unknown.stderr, /ASR priority status unknown/);
  } finally {
    stalled.closeAllConnections();
    await new Promise(resolve => stalled.close(resolve));
  }
});
