// Real NxShell and backend, an opaque frame and trusted input. Disposable only.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { createServer } from 'vite';
import { chromium } from 'playwright';
delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = path.resolve(import.meta.dirname, '..'),
  port = 48861,
  front = 48862,
  base = `http://127.0.0.1:${front}`;
const before = process.argv.includes('--before'),
  proof = path.join(repo, 'docs/proof/mobile-studio-input');
fs.mkdirSync(proof, {
  recursive: true
});
const receipt = {
  mode: before ? 'before' : 'after',
  checks: [],
  screenshots: [],
  environment: 'Disposable production backend and headless Chromium'
};
process.env.FLUXIO_WEB_BACKEND_URL = `http://127.0.0.1:${port}`;
process.env.NEYVIA_PC_SERVICE_PORT = String(port);
fs.mkdirSync('.agent_control/proofs', {
  recursive: true
});
const root = fs.mkdtempSync(path.resolve('.agent_control/proofs/mobile-input-'));
const game = path.join(root, 'Input track');
fs.mkdirSync(game);
fs.writeFileSync(path.join(game, 'package.json'), JSON.stringify({
  name: 'Input track'
}));
fs.writeFileSync(path.join(game, 'index.html'), `<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><link rel="stylesheet" href="game.css"><h1>Input track</h1><p>Sample game</p><canvas width="360" height="280" aria-label="Track"></canvas><button id="retry">Tap to retry</button><button id="pause">Pause race</button><p id="state"></p><p>Arrows steer · C changes camera</p><script src="game.js"></script>`);
fs.writeFileSync(path.join(game, 'game.css'), `*{box-sizing:border-box}body{margin:0;padding:65px 12px 25px;background:#082822;color:#eaf3ec;font:16px system-ui;text-align:center}h1{font-size:24px;margin:0}p{margin:12px 0}button{font:inherit;padding:12px 10px;margin:6px 2px;border:0;border-radius:8px;background:#d2e8d9;color:#102a21}canvas{display:block;background:#142e2d;width:100%;height:280px;touch-action:none}#state{font-weight:600}`);
fs.writeFileSync(path.join(game, 'game.js'), `let runs=0,paused=false,camera=1,steer=0;window.events=[];for(const type of ['pointerdown','pointerup','touchstart','touchend','click','keydown'])document.addEventListener(type,e=>events.push({type,target:e.target.id||e.target.tagName,key:e.key,trusted:e.isTrusted}),true);function paint(){document.querySelector('#state').textContent=(runs?'Racing '+runs:'Crashed')+(paused?' · paused':'')+' · camera '+camera+' · steer '+steer;let c=document.querySelector('canvas').getContext('2d');c.fillStyle='#142e2d';c.fillRect(0,0,360,280);c.fillStyle='#436057';c.fillRect(65,0,230,280);c.fillStyle='#e7ede8';for(let y=0;y<280;y+=50)c.fillRect(178,y,4,24);c.fillStyle='#ffda7f';c.fillRect(165+steer*12,200,28,55)}retry.onclick=()=>{runs++;paint()};pause.onclick=()=>{paused=!paused;paint()};document.addEventListener('keydown',e=>{if(e.key.toLowerCase()==='c')camera++;if(e.key==='ArrowLeft')steer--;if(e.key==='ArrowRight')steer++;paint()});document.querySelector('canvas').addEventListener('pointerdown',()=>{steer++;paint()});paint();`);
const env = {
  ...process.env,
  PYTHONPATH: path.join(repo, 'src'),
  PYTHONUTF8: '1',
  NEYVIA_PROOF_CREDENTIAL_GUARD: '1',
  NEYVIA_COORDINATOR_AUTOSTART: '0',
  FLUXIO_WATCHDOG_AUTOSTART: '0',
  NEYVIA_LAYA_AUTOSTART: '0',
  NEYVIA_NO_COMPONENT_SYNC: '1',
  NEYVIA_NO_NETWORK_JOIN: '1',
  FLUXIO_RUNTIME_AUTO_UPDATE: '0',
  NEYVIA_CONNECTED_SERVICE_PORT: String(port),
  NEYVIA_WEB_PORT: String(port),
  FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1',
  NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port, front])
};
const log = fs.openSync(path.join(root, 'backend.log'), 'a');
const python = process.env.NEYVIA_TEST_PYTHON || (process.platform === 'win32' ? path.join(process.env.USERPROFILE, 'projects/Neyvia-Dogfood/.venv/Scripts/python.exe') : 'python3');
const backend = spawn(python, ['scripts/run_web_backend.py', '--root', root, '--host', '127.0.0.1', '--port', String(port), '--skip-runtime-auto-update', '--skip-proof-self-check'], {
  env,
  windowsHide: true,
  stdio: ['ignore', log, log]
});
fs.closeSync(log);
let vite, browser, page;
try {
  for (let n = 0; n < 90; n++) {
    try {
      if ((await fetch(`http://127.0.0.1:${port}/api/auth/status`)).ok) break;
    } catch {}
    ;
    if (backend.exitCode !== null) throw Error(fs.readFileSync(path.join(root, 'backend.log'), 'utf8').slice(-3000));
    await new Promise(r => setTimeout(r, 1000));
  }
  vite = await createServer({
    configFile: path.join(repo, 'vite.config.mjs'),
    cacheDir: path.join(repo, '.agent_control/mobile-input-vite-cache'),
    server: {
      port: front,
      strictPort: true
    }
  });
  await vite.listen();
  browser = await chromium.launch({
    headless: true
  });
  for (const [label, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    const context = await browser.newContext({
      viewport: {
        width,
        height
      },
      reducedMotion: 'reduce',
      hasTouch: true
    });
    await context.request.post(base + '/api/auth/local-session', {
      data: {}
    });
    const errors = [];
    page = await context.newPage();
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(base + '/control?ui=next', {
      waitUntil: 'domcontentloaded'
    });
    console.log('BOOT', await page.title());
    await page.locator('.nx-root').waitFor({
      timeout: 60000
    });
    const skip = page.getByRole('button', {
      name: 'Skip setup',
      exact: true
    });
    // Onboarding belongs only to this new disposable backend, never the installed app.
    await skip.waitFor({
      timeout: 30000
    });
    await skip.click();
    await page.getByRole('dialog', {
      name: 'Welcome to Neyvia'
    }).waitFor({
      state: 'hidden'
    });
    const tool = async (name, args) => {
      const r = await context.request.post(base + '/api/ui/tools/call', {
        data: {
          tool: 'neyvia.' + name,
          arguments: args,
          _expectedStateRoot: root
        }
      });
      const data = await r.json();
      fs.writeFileSync(path.join(root, name.replaceAll('.', '-') + '.json'), JSON.stringify(data, null, 2));
      if (data.ok === false) console.log('FAILED', JSON.stringify(data).slice(-4500));
      return data;
    };
    assert.notEqual((await tool('cl', {
      lines: `G: mobile.status(project=${JSON.stringify(game)})["preview"]["ready"] == True\nrun mobile-studio.preview-apple(project=${JSON.stringify(game)})`
    })).ok, false);
    const studio = page.getByRole('region', {
      name: 'Mobile Studio',
      exact: true
    });
    await studio.waitFor();
    const full = studio.getByRole('button', {
      name: 'Whole window',
      exact: true
    });
    if (await full.isVisible()) await full.click();
    await page.locator('iframe[title="Your app in the device frame"]').waitFor({
      timeout: 40000
    });
    const frame = page.frameLocator('iframe[title="Your app in the device frame"]');
    await frame.getByRole('button', {
      name: 'Tap to retry'
    }).waitFor();
    const box = await frame.getByRole('button', {
      name: 'Tap to retry'
    }).boundingBox();
    assert.ok(box?.width > 0 && box.height > 0);
    await frame.getByRole('button', {
      name: 'Tap to retry'
    }).click();
    assert.match(await frame.locator('#state').innerText(), /^Racing 1/);
    const b = await frame.getByRole('button', {
      name: 'Pause race'
    }).boundingBox();
    await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
    assert.match(await frame.locator('#state').innerText(), /paused/);
    await page.keyboard.press('c');
    await page.keyboard.press('ArrowRight');
    assert.match(await frame.locator('#state').innerText(), /camera 2 · steer 1/);
    await studio.locator('.nx-app-line').click({
      position: {
        x: 10,
        y: 10
      }
    });
    await page.keyboard.press('c');
    await page.waitForFunction(expected => document.querySelectorAll('.nx-cm-shield').length === expected, before ? 1 : 0);
    const retry = await frame.getByRole('button', {
      name: 'Tap to retry'
    }).boundingBox();
    await page.mouse.click(retry.x + retry.width / 2, retry.y + retry.height / 2);
    if (before) {
      await page.getByRole('dialog', {
        name: 'New comment'
      }).waitFor();
      assert.match(await frame.locator('#state').innerText(), /^Racing 1/);
    } else {
      assert.match(await frame.locator('#state').innerText(), /^Racing 2/);
      const fresh = await frame.getByRole('button', {
        name: 'Tap to retry'
      }).boundingBox();
      assert.equal(await page.evaluate(b => document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)?.tagName, fresh), 'IFRAME');
      await page.touchscreen.tap(fresh.x + fresh.width / 2, fresh.y + fresh.height / 2);
      assert.match(await frame.locator('#state').innerText(), /^Racing 3/);
      const track = await frame.locator('canvas').boundingBox();
      await page.touchscreen.tap(track.x + track.width / 2, track.y + track.height / 2);
      assert.match(await frame.locator('#state').innerText(), /steer 2/);
      await studio.getByRole('button', {
        name: 'Comment mode',
        exact: true
      }).click();
      await page.locator('.nx-cm-shield').waitFor();
      await page.keyboard.press('Escape');
      await page.locator('.nx-cm-shield').waitFor({
        state: 'detached'
      });
      await frame.getByRole('button', {
        name: 'Tap to retry'
      }).click();
      assert.match(await frame.locator('#state').innerText(), /^Racing 4/);
      await studio.getByRole('button', {
        name: 'Comment mode',
        exact: true
      }).click();
      await page.locator('.nx-cm-shield').waitFor();
      await studio.getByRole('button', {
        name: 'Play the app',
        exact: true
      }).click();
      await page.locator('.nx-cm-shield').waitFor({
        state: 'detached'
      });
      await page.keyboard.press('c');
      await page.keyboard.press('ArrowLeft');
      assert.match(await frame.locator('#state').innerText(), /camera 3 · steer 1/);
      for (const button of ['Reload the app']) {
        const rect = await studio.getByRole('button', {
          name: button,
          exact: true
        }).boundingBox();
        assert.ok(rect.x >= 0 && rect.x + rect.width <= width, `${button} outside ${width}px`);
      }
      const device = await studio.locator('.nx-ms-phone-box').boundingBox();
      assert.ok(device.x >= 0 && device.x + device.width <= width, JSON.stringify({
        device,
        width
      }));
    }
    const screenshot = `${receipt.mode}-${label}.png`;
    await page.screenshot({
      path: path.join(proof, screenshot)
    });
    receipt.screenshots.push(screenshot);
    const evidence = await frame.locator('#state').evaluate(element => ({
      text: element.textContent,
      events: window.events
    }));
    assert.ok(evidence.events.some(event => event.type === 'click' && event.trusted));
    assert.deepEqual(errors, []);
    const sandbox = await page.locator('iframe[title="Your app in the device frame"]').getAttribute('sandbox');
    assert.ok(!sandbox.includes('allow-same-origin'));
    receipt.checks.push({
      viewport: {
        width,
        height
      },
      retryBounds: box,
      ...evidence,
      sandbox,
      shields: await page.locator('.nx-cm-shield').count(),
      pageErrors: errors
    });
    console.log('PASS', label, evidence.text);
    await context.close();
    page = null;
  }
  fs.writeFileSync(path.join(proof, `${receipt.mode}.json`), JSON.stringify(receipt, null, 2) + '\n');
} finally {
  if (page) {
    console.log('AX-END', (await page.locator('body').ariaSnapshot()).slice(-10000));
    await page.screenshot({
      path: path.join(root, 'end.png')
    });
  }
  await browser?.close();
  await vite?.close();
  // Only the backend this process started, never a port lookup or an installed PID.
  if (backend.exitCode === null) {
    if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(backend.pid), '/T', '/F'], {
      windowsHide: true,
      stdio: 'ignore'
    });else backend.kill('SIGTERM');
  }
}
