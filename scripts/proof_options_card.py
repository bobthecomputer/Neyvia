"""Render the real chat component and persist choices through its real command handler.

The disposable HTTP fixture supplies only session ownership/lookup. No running service,
provider or private conversation is used. Layout checks reuse opencode_page_check.
"""
from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
from grant_agent.better_options import prepare, finish, metrics
from grant_agent.proofs_better_options import sample, fenced
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs
from grant_agent.connected_sessions.api import handle_connected_command
from grant_agent.opencode_page_check import PROBE, SCROLL_THROUGH, SIZES


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else 'D:/NeyviaRuns/opencode-coach/options-card').resolve()
    out.mkdir(parents=True, exist_ok=True)
    root = out / 'workspace'
    root.mkdir(exist_ok=True)
    subprocess.run(['git', 'init', str(root)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    cases = []
    if '--resume' in sys.argv:
        packets = [json.loads(p.read_text()) for p in (root / '.agent_control/options').glob('*.json')]
        for slot in range(6):
            packet = next(p for p in packets if p.get('sessionId') == 'card-' + str(slot))
            value = packet['options']
            cases.append({'text': fenced(value), 'options': value})
    else:
        for slot in range(6):
            packet, _ = prepare("Let's use a JSON file for concurrent shop orders", root=root, session_id='card-' + str(slot))
            value = sample(packet['id'])
            finish(fenced(value), packet, root=root)
            cases.append({'text': fenced(value), 'options': value})
    cases.extend([
        {'text': 'Reused the shared queue instead of an in-memory list so jobs survive restarts.', 'options': None},
        {'text': 'Implemented the requested shared queue.', 'options': None},
        {'text': 'Kept the requested approach.\n```neyvia-options\n' + json.dumps({**cases[0]['options'], 'recommendation': 'original'}) + '\n```'},
    ])
    for disposition in ('reuse', 'original'):
        cases.append({'text': 'Completed the requested work.\n```neyvia-options\n'
                      + json.dumps({'id': cases[0]['options']['id'], 'disposition': disposition}) + '\n```'})
    print('Card fixtures ready', flush=True)
    entry = ('import React from "react"; import {createRoot} from "react-dom/client"; '
             'import Card from ' + json.dumps((REPO / 'web/src/neyvia/next/NxOptionsCard.jsx').as_posix()) + ';'
             'const query=new URLSearchParams(location.search);'
             'document.getElementById("stage").dataset.nxTheme=query.get("theme")||"dark";'
             'fetch("/case?slot="+(query.get("slot")||"0")).then(r=>r.json()).then(data=>'
             'createRoot(document.getElementById("mount")).render(React.createElement(Card,{data,sessionId:"proof-session",revealKey:"proof"})));')
    builder = "import {build} from 'esbuild'; await build(" + json.dumps({
        'stdin': {'contents': entry, 'resolveDir': str(REPO), 'loader': 'jsx'},
        'bundle': True, 'format': 'iife', 'jsx': 'automatic', 'outfile': str(out / 'card.js'),
        'define': {'import.meta.env': '{"DEV":false}'}, 'logLevel': 'warning', 'minify': True}) + ');'
    subprocess.run(['node', '--input-type=module', '-e', builder], cwd=REPO, check=True,
                   capture_output=True, **hidden_windows_subprocess_kwargs())
    print('Real card component bundled', flush=True)
    theme = '\n'.join((REPO / 'web/src/neyvia/next' / name).read_text(encoding='utf-8') for name in ('nxTokens.css', 'nxThemes.css'))
    (out / 'theme.css').write_text(theme, encoding='utf-8')
    (out / 'card.html').write_text('''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Options card — isolated acceptance journey</title><link rel="stylesheet" href="/theme.css"><link rel="stylesheet" href="/card.css">
<style>body{margin:0}.nx{min-height:100vh;background:var(--nx-bg);color:var(--nx-text);font-family:var(--nx-font);padding:32px;box-sizing:border-box}.stage{max-width:880px;margin:auto}.stage h1{font-size:22px}.stage>p{color:var(--nx-muted)}@media(max-width:600px){.nx{padding:16px}}</style>
<div id="stage" class="nx"><main class="stage"><h1>A dependable order store</h1><p>Chat · comparing approaches</p><div id="mount"></div></main></div><script src="/card.js"></script></html>''', encoding='utf-8')
    backend = SimpleNamespace(root=root)
    fail_next = {'value': False}
    requests = []
    def cwd(session):
        if session != 'proof-session':
            raise ValueError('Unknown fixture session')
        return str(root)
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def do_GET(self):
            if self.path.startswith('/case?'):
                from urllib.parse import parse_qs, urlparse
                slot = int(parse_qs(urlparse(self.path).query)['slot'][0])
                self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers()
                self.wfile.write(json.dumps(cases[slot]).encode())
            else:
                super().do_GET()
        def do_POST(self):
            started = time.perf_counter()
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            try:
                if body['command'] != 'connected_session_options_command':
                    raise ValueError('Unexpected command')
                if fail_next['value'] and body['payload'].get('choice'):
                    fail_next['value'] = False
                    raise ValueError('Fixture write unavailable; try again')
                result = handle_connected_command(backend, body['command'], {**body['payload'], '_operatorIdentity': 'fixture-owner'})
                response, status = {'ok': True, 'data': result}, 200
            except Exception as error:
                response, status = {'ok': False, 'error': str(error)}, 409
            requests.append({'choice': body['payload'].get('choice'), 'status': status,
                             'durationMs': round((time.perf_counter() - started) * 1000, 2)})
            self.send_response(status); self.send_header('Content-Type', 'application/json'); self.end_headers()
            self.wfile.write(json.dumps(response).encode())
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(out)))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    broker_patch = patch('grant_agent.connected_sessions.broker.broker_for', return_value=SimpleNamespace(session_cwd=cwd))
    broker_patch.start()
    from playwright.sync_api import sync_playwright
    reports, interactions = [], []
    try:
        started = time.perf_counter()
        handle_connected_command(backend, 'connected_session_options_command', {'id': 'proof-session', 'optionsId': cases[0]['options']['id']})
        setup_ms = round((time.perf_counter() - started) * 1000, 2)
        worker.start()
        with sync_playwright() as play:
            browser = play.chromium.launch(headless=True, channel='chrome')
            page = browser.new_page()
            page.set_default_timeout(120000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            for theme in ('light', 'dark'):
                for view, (width, height) in SIZES.items():
                    page.set_viewport_size({'width': width, 'height': height})
                    page.goto(f'http://127.0.0.1:{server.server_port}/card.html?theme={theme}&slot=0')
                    try:
                        page.get_by_role('button', name=re.compile('^Keep yours')).wait_for()
                    except Exception:
                        page.screenshot(path=str(out / 'failure.png'), full_page=True)
                        (out / 'failure.json').write_text(json.dumps({'errors': errors, 'html': page.content()}), encoding='utf-8')
                        raise
                    page.wait_for_timeout(150)
                    page.evaluate(SCROLL_THROUGH)
                    report = page.evaluate(PROBE)
                    shot = out / f'card-{theme}-{view}.png'
                    page.screenshot(path=str(shot), full_page=True)
                    reports.append({'theme': theme, 'view': view, 'screenshot': str(shot), **report})
                    assert not report['overflow'] and not report['cut'], (theme, view, report)
            for slot, (label, expected) in enumerate([('Keep yours', 'original'), ('Use ', 'practical'), ('Mix them', 'combine'), ('Dismiss options', 'dismiss')], 1):
                page.goto(f'http://127.0.0.1:{server.server_port}/card.html?theme=dark&slot={slot}')
                saved_before = json.loads((root / '.agent_control/options' / (cases[slot]['options']['id'] + '.json')).read_text()).get('choice')
                if not saved_before:
                    page.get_by_role('button', name=re.compile('^' + label)).first.click()
                page.get_by_role('status').filter(has_text='Remembered for future work').wait_for()
                page.reload()
                page.get_by_role('status').filter(has_text='Remembered for future work').wait_for()
                saved = json.loads((root / '.agent_control/options' / (cases[slot]['options']['id'] + '.json')).read_text())
                assert saved['choice'] == expected
                interactions.append({'action': label, 'choice': expected, 'reloadReadback': True, 'clickedThisRun': not saved_before})
            page.goto(f'http://127.0.0.1:{server.server_port}/card.html?theme=light&slot=5')
            fail_next['value'] = True
            page.get_by_role('button', name=re.compile('^Keep yours')).click()
            page.get_by_role('alert').filter(has_text='Fixture write unavailable').wait_for()
            page.get_by_role('button', name=re.compile('^Keep yours')).click()
            page.get_by_role('status').filter(has_text='Remembered for future work').wait_for()
            interactions.append({'action': 'failed save then retry', 'savedAfterRetry': True})
            for slot, label in [(6, 'reuse'), (7, 'best'), (8, 'legacy-original'), (9, 'typed-reuse'), (10, 'typed-original')]:
                before = len(requests)
                page.goto(f'http://127.0.0.1:{server.server_port}/card.html?theme=dark&slot={slot}')
                page.locator('#mount').filter(has_text=cases[slot]['text'].split('\n')[0]).wait_for()
                assert page.locator('.nx-options').count() == 0
                page.reload()
                page.locator('#mount').filter(has_text=cases[slot]['text'].split('\n')[0]).wait_for()
                assert page.locator('.nx-options').count() == 0 and len(requests) == before
                page.screenshot(path=str(out / (label + '-no-card.png')), full_page=True)
                interactions.append({'action': label, 'noCardAfterReload': True, 'choiceRequests': 0})
            browser.close()
    finally:
        if worker.is_alive():
            server.shutdown()
        server.server_close()
        broker_patch.stop()
    result = {'ok': True, 'reports': reports, 'interactions': interactions, 'metrics': metrics(root),
              'coldCommandSetupMs': setup_ms, 'requests': requests,
              'boundary': 'Real component and command/persistence; disposable session-ownership fixture, no live service'}
    (out / 'receipt.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'ok': True, 'receipt': str(out / 'receipt.json'), 'screenshots': [r['screenshot'] for r in reports]}))


if __name__ == '__main__':
    main()
