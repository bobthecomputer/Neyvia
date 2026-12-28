"""CL observers for the d19 trust boundaries; headless, no audio or real accounts.

The UI consumes responses made by production backend functions on disposable state.
Speech and auth transports are finite fixtures, never microphone/provider calls.
"""
from __future__ import annotations

import tempfile
from .runs_root import runs_root
import copy
import json
import os
import shutil
import subprocess
import time
from contextlib import contextmanager
from urllib.request import ProxyHandler, build_opener
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
SHOTS = Path(tempfile.gettempdir()) / 'neyvia-proof-shots/trust-misc'
UI_PORT = os.environ.get('NEYVIA_PROOF_UI_PORT', '1455')  # 1455 is also where an OpenAI sign-in answers, so a worker names its own
ORIGIN = 'http://127.0.0.1:' + UI_PORT


def require(value, detail):
    if not value:
        raise ValueError(detail)


def computer_fixture(root):
    from . import laya_ledger
    rows = [
        {'id': 'refused', 'tool': 'launch_app', 'by': 'agent', 'status': 'refused', 'result': {'effect': 'refused'}},
        {'id': 'denied', 'tool': 'click', 'by': 'paul', 'status': 'denied'},
        {'id': 'laya', 'tool': 'click', 'by': 'laya', 'status': 'ok', 'result': {'effect': 'confirmed'}, 'ms': 10},
        {'id': 'paul', 'tool': 'type_text', 'by': 'paul', 'status': 'ok', 'result': {'effect': 'confirmed'}, 'ms': 20},
        {'id': 'timeout', 'tool': 'click', 'by': 'agent', 'status': 'failed', 'result': {'effect': 'unverifiable'},
         'preservation': {'foregroundPreserved': False, 'cursorPreserved': True}},
        {'id': 'partial', 'tool': 'click', 'by': 'agent', 'status': 'ok', 'result': {'effect': 'partial', 'delivery': {'delivered_count': 1}}},
        {'id': 'unknown', 'tool': 'scroll', 'by': 'agent', 'status': 'ok'},
    ]
    folder = Path(root) / '.neyvia/cua'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'receipts.jsonl').write_text('\n'.join(json.dumps(row) for row in rows + [rows[2]]), encoding='utf-8')
    with patch.object(laya_ledger, '_driver', return_value={'available': False, 'name': 'proof fixture'}):
        return laya_ledger.computer_use(root)


def check_computer(value):
    expected = {'attempts': 7, 'actions': 2, 'dispatched': 3, 'byAgent': 1, 'byPerson': 1,
                'refused': 2, 'failed': 1, 'uncertain': 3, 'disturbances': 1, 'avgMs': 15}
    require(all(value.get(key) == count for key, count in expected.items()),
            'Refused/uncertain effects counted as completed, LAYA actor lost, or duplicate receipt counted')


def connection_fixture(root):
    from . import neyvia_connections as c
    spec = next(row for row in c.SPECS if row['id'] == 'opencode')
    # Exercise the real safe inventory parser and real card mapper, without launching any CLI.
    from . import harness_auth_inventory as auth
    with patch.object(auth, '_run', return_value=(0, 'openai configured')), \
         patch.object(c, '_run', return_value=(0, 'opencode 1.0 fixture')), \
         patch.object(c, '_which', return_value='fixture/opencode'):
        card = c._harness_card(spec, Path(root), {})
    require(card['state'] == 'configured' and card['authenticatedLive'] is False,
            'OpenCode configuration promoted to observed sign-in')
    receipt = {'id': card['id'], 'at': c._now(), 'ok': True, 'route': 'opencode fixture default',
               'steps': [{'step': 'tool call', 'ok': True, 'detail': 'controlled fixture'},
                         {'step': 'answer', 'ok': True, 'detail': 'controlled fixture'}],
               'binding': c.proof_binding(card)}
    require(c.current_proof(card, receipt) is receipt, 'Fresh route-bound receipt rejected')
    rejected = []
    for name, changed in [('identity', {'accountIdentity': 'different-account'}),
                          ('route', {'route': {**card['route'], 'providers': ['openrouter']}}),
                          ('runtime', {'version': 'opencode 2.0'}),
                          ('unknown-account re-probe', {'authObservedAt': 'new observation'})]:
        require(c.current_proof({**card, **changed}, receipt) is None, name + ' reused test')
        rejected.append(name)
    for name, bad in [('legacy provider-id receipt', {'id': card['id'], 'ok': True}),
                      ('expired', {**receipt, 'at': (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()}),
                      ('future', {**receipt, 'at': (datetime.now(timezone.utc) + timedelta(minutes=6)).isoformat()})]:
        require(c.current_proof(card, bad) is None, name + ' reused test')
        rejected.append(name)
    for bad in [{**card, 'state': 'connected'}, {**card, 'proof': {'id': card['id'], 'ok': True}}]:
        try:
            c.check_cards([bad])
        except ValueError:
            pass
        else:
            raise ValueError('Old shadow card passed the production invariant')
    return card, receipt, rejected


def lab_fixture(root):
    from .capability_service import CapabilityService
    from .proofs_a_capabilities import _fixture_root
    service = CapabilityService(_fixture_root(Path(root) / 'lab'))
    service.runs.create({'planId': 'trust-misc-observed-run', 'goal': 'Observed scratch run without a twin or authored tool'},
                        permission_summary={'approvalRequired': False})
    return service.snapshot()


def dictation_fixture(root):
    from . import neyvia_dictation as d
    from . import neyvia_dictation_providers as p
    with patch.object(p, '_local_only', return_value=True), patch.object(p, 'openai_key', return_value=''), \
         patch.object(p, 'codex_binary', return_value=''), patch.object(d, '_get', return_value=None), \
         patch.object(d, '_engine_dir', return_value=None), patch.object(d, '_engine_python', return_value=None), \
         patch.object(d, '_qwen_up', return_value=False):
        wanted = d.read_settings(root)
        # Persist only public dictation preferences; never start/probe a speech engine.
        with patch.object(d, 'read_settings', return_value={**wanted, 'provider': 'browser'}):
            selected = d.status(root)
        with patch.object(d, 'read_settings', return_value={**wanted, 'provider': 'local'}), \
             patch.object(d, '_get', return_value={'state': 'error', 'error': 'Controlled local engine failure'}):
            failed = d.status(root)
    browser = next(row for row in selected['providers'] if row['id'] == 'browser')
    require(browser['available'] is False and 'local speech engine' in browser['reason'],
            'Local-only browser vendor route is available')
    from . import neyvia_settings, local_network_policy
    from .neyvia_workspace_tools import WorkspaceTools
    service = WorkspaceTools(Path(root) / "policy")
    policies = {}
    try:
        for enabled in (False, True):
            service.bus.put("settings", {"revision": 1, "localOnly": enabled})
            with patch.object(local_network_policy, "install"), patch.object(local_network_policy, "status", return_value={"localOnly": enabled}):
                policies[str(enabled)] = neyvia_settings.get(service)
    finally:
        service.close()
    return selected, failed, policies


def _vite_ready():
    try:
        # Bypass system proxies; this probe never addresses the live PC service.
        with build_opener(ProxyHandler({})).open(ORIGIN + '/@vite/client', timeout=2) as response:
            return response.status == 200 and b'createHotContext' in response.read()
    except (OSError, ValueError):
        return False


@contextmanager
def _vite_server():
    """Serialize mounted proofs and own the complete lifetime of their module server."""
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    scratch = runs_root() / "d16/trust-misc/vite"
    scratch.mkdir(parents=True, exist_ok=True)
    lock = scratch / 'browser-case.lock'
    deadline = time.monotonic() + 120
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            require(time.monotonic() < deadline, 'Another mounted proof still owns the Vite lock')
            time.sleep(.2)
    process = None
    try:
        if not _vite_ready():
            node = shutil.which('node')
            require(node, 'Node is required for the production Vite module server')
            env = {**os.environ, 'FLUXIO_WEB_BACKEND_URL': 'http://127.0.0.1:9'}  # nothing answers there
            with (scratch / 'vite.log').open('w', encoding='utf-8') as log:
                process = subprocess.Popen([node, str(REPO / 'node_modules/vite/bin/vite.js'),
                    '--config', str(REPO / 'vite.config.mjs'), '--port', UI_PORT, '--strictPort'],
                    cwd=REPO / 'web', env=env, stdout=log, stderr=subprocess.STDOUT,
                    **hidden_windows_subprocess_kwargs())
                deadline = time.monotonic() + 45
                while not _vite_ready():
                    require(process.poll() is None and time.monotonic() < deadline,
                            'Vite failed to serve production modules: ' + (scratch / 'vite.log').read_text(encoding='utf-8')[-2000:])
                    time.sleep(.2)
        yield {'origin': ORIGIN, 'cwd': str(REPO / 'web'), 'ownedPid': process.pid if process else None}
    finally:
        try:
            if process and process.poll() is None:
                # Kill only this Popen's tree, never another agent's module server.
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                        **hidden_windows_subprocess_kwargs())
                else:
                    process.terminate()
                process.wait(timeout=10)
        finally:
            lock.rmdir()


def browser_case(kind, envelopes):
    """Mount real components in Vite; all /api requests are intercepted before the proxy."""
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(parents=True, exist_ok=True)
    preamble = '''import RefreshRuntime from '/@react-refresh';
RefreshRuntime.injectIntoGlobalHook(window); window.$RefreshReg$=()=>{}; window.$RefreshSig$=()=>t=>t;
window.__vite_plugin_react_preamble_installed__=true;
'''
    modules = '''
import React from '/@id/react';
import ReactDOM from '/@id/react-dom/client'; const {createRoot}=ReactDOM;
import '/src/neyvia/next/nxTokens.css'; import '/src/neyvia/next/nxThemes.css';
import '/src/neyvia/next/nxShell.css'; import '/src/neyvia/next/nxToolShared.css';
import '/src/neyvia/next/nxToolScreens.css';
'''
    setup = {
        'dictation': '''import {useDictation,MicButton,DictationStrip} from '/src/neyvia/next/NxDictation.jsx';
import * as speech from '/src/neyvia/next/nxDictation.js';
import {os} from '/src/neyvia/next/nxOsStore.js';
window.os=os;window.speech=speech;
window.counts={constructed:0,started:0,aborted:0,mic:0,finals:0};
window.SpeechRecognition=class{constructor(){counts.constructed++}start(){counts.started++;this.onstart?.()}stop(){this.onend?.()}abort(){counts.aborted++}};
navigator.mediaDevices.getUserMedia=async()=>{counts.mic++;return new AudioContext().createMediaStreamDestination().stream}; // silence
function App(){const d=useDictation({onText:()=>counts.finals++});return React.createElement('section',null,
React.createElement('h2',null,'Dictation privacy contract'),React.createElement(MicButton,{dictation:d}),
React.createElement(DictationStrip,{dictation:d}),React.createElement('span',{role:'status',hidden:true},d.state.message))}
window.mount=()=>root.render(React.createElement(App));''',
        'lab': '''import {NeyviaLabSurface} from '/src/neyvia/next/NxLibrarySurfaces.jsx';
window.mount=()=>root.render(React.createElement(NeyviaLabSurface));''',
        'computer': '''import {LayaDetail} from '/src/neyvia/next/NxLaya.jsx';
window.mount=async()=>{const r=await fetch('/api/ui/laya').then(r=>r.json());root.render(React.createElement(LayaDetail,{report:r.data}))};''',
        'connections': '''import {NxConnections} from '/src/neyvia/next/NxConnections.jsx';
import * as model from '/src/neyvia/next/nxConnectionsModel.js';window.model=model;
window.mount=()=>root.render(React.createElement(NxConnections));''',
    }[kind]
    html = '<!doctype html><html><head><title>Trust contract</title></head><body data-theme="forest"><main class="nx" data-nx-theme="forest" data-nx-density="calm" style="display:block;padding:32px;min-height:100vh"><div id="root"></div></main>'
    html += '<script type="module">' + preamble + '</script><script type="module">' + modules + setup
    html += '\nconst root=createRoot(document.getElementById("root"));window.ready=true;window.mount();</script></body></html>'
    observed = {'kind': kind, 'screenshots': [], 'boundary': 'Mounted production UI; backend code on scratch state, finite external transport fixtures; no real audio/account/live-service mutation'}
    with _vite_server() as server, sync_playwright() as p:
        executable = os.environ.get("NEYVIA_PROOF_BROWSER_EXECUTABLE")
        if executable:
            browser = p.chromium.launch(headless=True, executable_path=executable)
        else:
            # The installed Playwright Chromium (any build, as kernel_helpers does); system Chrome needs a real profile home.
            from .kernel_helpers import _installed_chromium
            installed = _installed_chromium()
            browser = (p.chromium.launch(headless=True, executable_path=str(installed)) if installed
                       else p.chromium.launch(headless=True, channel="chrome"))
        try:
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            if kind == 'connections':
                page.clock.install()
            errors = []
            loading = []
            pending = set()
            page.on('request', lambda request: pending.add(request.url))
            page.on('requestfinished', lambda request: pending.discard(request.url))
            page.on('requestfailed', lambda request: pending.discard(request.url))
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('requestfailed', lambda request: loading.append(f'{request.url}: {request.failure}'))
            page.on('console', lambda message: loading.append(message.text) if message.type == 'error' else None)
            page.on('response', lambda response: loading.append(f'HTTP {response.status}: {response.url}') if response.status >= 400 else None)
            observed['moduleServer'] = server
            state = {'policy': True, 'broken': False, 'selected': True, 'proof': False, 'changed': False}
            calls = []

            def route_request(route):
                request = route.request
                url = request.url
                if url == ORIGIN + '/__trust_misc__':
                    route.fulfill(body=html, content_type='text/html'); return
                if '/api/' in url:
                    calls.append(url)
                    body = request.post_data_json if request.method == 'POST' else {}
                    command = (body or {}).get('command')
                    data = {}
                    if command == 'settings_get_command':
                        data = envelopes['policies'][str(state['policy'])]
                    if 'dictation' in str(command) or '/api/ui/dictation/status' in url:
                        data = envelopes['selected' if state['selected'] else 'failed']
                    if command == 'get_capability_os_snapshot_command':
                        data = {} if state['broken'] else envelopes['snapshot']
                    if '/api/ui/laya' in url:
                        data = envelopes['report']
                    if '/api/ui/connections' in url:
                        card = copy.deepcopy(envelopes['card'])
                        from .neyvia_connections import current_proof
                        if state['changed']:
                            card['version'] = 'opencode changed-runtime'
                        card['proof'] = current_proof(card, envelopes['proof']) if state['proof'] else None
                        if state['proof'] and not card['proof']:
                            card['proofNote'] = 'Previous test no longer applies to this observation; test this route again.'
                        data = {'ok': True, 'cards': [card], 'summary': {'connected': 0, 'configured': 1, 'total': 1, 'pending': 0, 'proven': int(bool(card['proof']))}}
                    route.fulfill(json={'ok': True, 'data': data}); return
                if url.startswith(ORIGIN + '/'):
                    route.continue_()
                else:
                    route.abort()

            page.route('**/*', route_request)
            try:
                # The mounted application's readiness is the gate. Waiting for
                # every module/asset to finish loading can deadlock Vite's cold
                # dependency scan before this explicit readiness observer runs.
                page.goto(ORIGIN + '/__trust_misc__', wait_until='commit', timeout=15000)
                page.wait_for_function('window.ready === true', timeout=60000)
            except Exception as error:
                detail = errors + loading + ['Pending: ' + ', '.join(sorted(pending)[:30])]
                raise ValueError('UI did not mount: ' + '; '.join(detail)[-4000:]) from error

            def shot(name):
                path = SHOTS / (name + '.png')
                page.screenshot(path=str(path), full_page=True)
                observed['screenshots'].append(str(path))

            if kind == 'dictation':
                for name, selected in [('selected-browser', True), ('engine-failure', False)]:
                    state['selected'] = selected
                    with page.expect_response(lambda response: '/api/ui/dictation/status' in response.url):
                        page.get_by_role('button', name='Dictate', exact=False).click()
                    page.wait_for_function("document.querySelector('[role=status]')?.textContent.includes('Local-only is on')")
                    require(page.evaluate('counts.constructed+counts.started+counts.finals') == 0,
                            name + ' reached browser recognition')
                    shot('dictation-' + name)
                state['policy'] = False
                page.evaluate('window.browserStates=[]; window.capture=speech.startBrowserDictation({onState:s=>browserStates.push(s),onPartial:()=>{},onFinal:()=>counts.finals++,note:"Controlled fixture"})')
                page.wait_for_function('counts.started === 1')
                state['policy'] = True
                page.evaluate('os.setPrefs({revision:2,settings:{localOnly:true},network:{localOnly:true}})')
                page.wait_for_function('counts.aborted === 1')
                require(page.evaluate('counts.finals') == 0, 'Cancellation inserted text')
                observed['counts'] = page.evaluate('counts')
                observed['refusalRoutes'] = ['selected-browser', 'engine-error-fallback']
                observed['refusedBeforeRecognition'] = True
            elif kind == 'lab':
                page.get_by_role('button', name='What is connected', exact=False).click()
                page.get_by_text('Observed scratch run', exact=False).first.wait_for()
                adapters = envelopes['snapshot']['catalog']['adapters']['adapters']
                text = page.locator('.nx-app').inner_text()
                require(f'{len(adapters)} set up' in text and 'Observed scratch run' in text and 'No active run' not in text,
                        'Real nested adapter rows or observed run lost')
                shot('lab-observed')
                state['broken'] = True
                page.get_by_role('button', name='More for the lab').click()
                page.get_by_role('menuitem', name='Read it again').click()
                page.get_by_text('Not known: the PC answered', exact=False).wait_for()
                require('0 set up' not in page.locator('body').inner_text(), 'Schema mismatch fabricated zero')
                shot('lab-unknown')
            elif kind == 'computer':
                page.get_by_role('heading', name='Computer use', exact=True).wait_for()
                text = page.locator('[aria-label="Computer use"]').inner_text()
                require('7' in text and '1 / 1' in text and '2 refused before dispatch' in text and '3 effects uncertain' in text,
                        'Computer-use UI hid refused/uncertain effects or LAYA actor')
                shot('laya-computer-use')
            else:
                # A row says its state; what it tested, when and as whom is inside it.
                row = page.locator('[data-connection=opencode]')

                def open_row():
                    row.locator('.nx-page-row-main').first.click()
                    row.locator('.nx-cn-facts').wait_for()

                page.get_by_text('Not tested yet', exact=True).wait_for()
                require('Signed in' not in page.locator('body').inner_text(), 'An untested route appears signed in')
                shot('connections-configured')
                state['proof'] = True
                page.reload(); page.get_by_text('Connected', exact=True).wait_for(); open_row()
                require('Account identity unknown' in page.locator('body').inner_text() and 'opencode fixture default' in page.locator('body').inner_text(),
                        'Test route/time or unknown identity hidden')
                bad = copy.deepcopy(envelopes['card']); bad['proof'] = envelopes['proof']; bad['version'] = 'changed'
                require(page.evaluate('(c)=>model.mergeProof(c)', bad) is None, 'UI reused a different runtime receipt')
                shot('connections-tested-route')
                page.clock.fast_forward(300100)
                page.wait_for_function("document.querySelector('[data-connection=opencode]')?.dataset.proven === 'no'")
                require('last test is out of date' in page.locator('body').inner_text(),
                        'An idle mounted card retained success after receipt expiry')
                shot('connections-expired')
                state['changed'] = True
                page.reload(); page.get_by_text('Not tested yet', exact=True).wait_for(); open_row()
                require(page.locator('[data-proven=yes]').count() == 0 and 'Previous test no longer applies' in page.locator('body').inner_text(),
                        'Changed runtime kept a tested label in the mounted card')
                shot('connections-invalidated')
            require(not errors, 'Mounted UI error: ' + '; '.join(errors))
            require(not any('/stream' in url for url in calls), 'Proof sent audio')
            observed['apiRequests'] = len(calls)
        finally:
            browser.close()
    (SHOTS / (kind + '-receipt.json')).write_text(json.dumps(observed, indent=2), encoding='utf-8')
    return observed


def computer_case(root):
    value = computer_fixture(Path(root) / 'computer')
    check_computer(value)
    for bad in [{**value, 'actions': 7}, {**value, 'byAgent': 0}]:
        try:
            check_computer(bad)
        except ValueError:
            pass
        else:
            raise ValueError('Shadow computer-use accounting accepted')
    report = {'computerUse': value, 'totals': {}, 'service': None}
    return browser_case('computer', {'report': report})


def connections_case(root):
    card, proof, rejected = connection_fixture(root)
    observed = browser_case('connections', {'card': card, 'proof': proof})
    return {**observed, 'rejected': rejected}


def dictation_case(root):
    selected, failed, policies = dictation_fixture(root)
    return browser_case('dictation', {'selected': selected, 'failed': failed, 'policies': policies})


def lab_case(root):
    return browser_case('lab', {'snapshot': lab_fixture(root)})
