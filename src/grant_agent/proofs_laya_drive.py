"""Owning drive contracts on fresh native browser and private desktop effects."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
import uuid

BROWSER = ('laya-drive.exact', 'laya-drive.owner-wall', 'laya-drive.postcheck',
           'browser-drive.fresh', 'browser-drive.watch', 'browser-drive.accounting', 'browser-drive.goal')
CUA = tuple('cua.drive.' + name for name in ('semantic-state', 'fresh-action', 'postcheck',
            'rollback', 'owner-wall', 'takeover', 'agent-watch', 'state-race', 'task-effect', 'three-runs'))
REPO = Path(__file__).resolve().parents[2]


class Unavailable(RuntimeError):
    """This computer cannot run the proof: nothing was tested, so nothing failed and nothing passed."""


def browser(root):
    from .browser_obscura import ENGINE_MISSING, engine_present
    if not engine_present():  # also when the record of the admitted engine is not part of this copy
        raise Unavailable(ENGINE_MISSING)
    from .neyvia_browser import BrowserService, _SERVICES
    from .browser_drive import begin, state, step
    from .browser_site_manuals import fresh_observation
    from .laya_drive import autonomous
    from .proof_ports import proof_port
    from .cl.browser_effects import snapshot_for, checks_for
    from .laya_instant import store
    backend, engine = proof_port(48461), proof_port(48462)
    changed = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            label = 'Changed control' if changed.is_set() else 'Show preview'
            body = ('<!doctype html><meta charset=utf-8><title>Owned drive contract</title>'
                    '<main><label for=line>Line</label><input id=line>'
                    f'<button id=apply>{label}</button><p id=result>Ready</p></main>'
                    '<script>document.querySelector("#apply").onclick=()=>'
                    'document.querySelector("#result").textContent="Shown: "+document.querySelector("#line").value;</script>').encode()
            self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *_): pass
    server = ThreadingHTTPServer(('127.0.0.1', backend), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    previous = os.environ.get('NEYVIA_BROWSER_PROOF_PORTS')
    os.environ['NEYVIA_BROWSER_PROOF_PORTS'] = f'{backend},{engine}'
    service = BrowserService(root)
    _SERVICES[str(service.root)] = service
    tab_id = None
    def request(op, args): return service.request(op, args, owner=True)
    def observe(): return fresh_observation(service, tab_id, True)
    def task(value):
        return {'tabId': tab_id, 'goal': 'Show line ' + value, 'inputs': {'line': value},
                'requirements': ['Shown: ' + value], 'checks': [{'path': '/text', 'contains': 'Shown: ' + value}],
                'allowModel': False, 'maxActions': 4}
    try:
        native = request('headless.start', {'port': engine, 'assignedPorts': [backend, engine], 'allowLocalFixtures': True})
        assert native['connected'] and native['engine'] == 'obscura' and native['stealth'] is False
        url = f'http://127.0.0.1:{backend}/'
        tab_id = request('tab.open', {'url': url, 'engine': 'obscura'})['tabId']
        request('tab.grant', {'tabId': tab_id, 'enabled': True})
        first_args = task('first line')
        driver = begin(service, first_args)
        # These are actual ordinary agent calls. Native verification determines
        # whether watching admits them; no synthetic effect receipt is supplied.
        taught = []
        for selector, verb, value in (('line', 'fill', 'first line'), ('apply', 'click', None)):
            before = observe()
            element = next(e for e in before['elements'] if e.get('domId') == selector or
                           e.get('name') == ('Line' if selector == 'line' else 'Show preview'))
            args = {'tabId': tab_id, 'revision': before['revision'], 'element': element['id'], 'action': verb}
            if value is not None: args['value'] = value
            result = service.request('action', args, owner=False)
            assert result['verification']['verified'], json.dumps(result)
            taught.append(result)
        assert driver.summary()['totalSteps'] == 2 and all(r['verified'] for r in driver.rows)
        rows = store(str(root)).rows
        assert len([r for r in rows if r['domain'] == driver.domain]) >= 2
        request('tab.navigate', {'tabId': tab_id, 'url': url})
        request('tab.grant', {'tabId': tab_id, 'enabled': True})
        assert state(driver, observe()).get('identity'), 'The browser adapter does not hand over the address, title and text, so nothing is repeated'
        protocol = SimpleNamespace(gateway=SimpleNamespace(root=root))
        before_effect = snapshot_for(protocol, 'neyvia.browser.task.run', first_args)
        replay = service.request('task.run', first_args, owner=False)
        assert replay['status'] == 'done' and replay['drive']['layaSteps'] == replay['drive']['totalSteps'] == 2, json.dumps(replay)
        effects = checks_for(protocol, 'neyvia.browser.task.run', first_args)
        assert effects and all(check['check'](first_args, replay, before_effect) for check in effects)
        persisted = json.loads((service.directory / 'state.json').read_text())
        assert next(t for t in persisted['tabs'] if t['id'] == tab_id)['drive']['layaSteps'] == 2
        assert all(r['latencyMs'] >= 0 and r['tokens'] == 0 and isinstance(r['tokensKeptOut'], int) and r['tokensCounted']
                   for r in replay['drive']['steps'] if r['dispatched'])
        assert all(r['tokens'] is None for r in driver.rows), 'Ordinary agent token use must remain explicitly unknown'
        # The same page with another line is another task: LAYA enters and presses nothing.
        request('tab.navigate', {'tabId': tab_id, 'url': url})
        request('tab.grant', {'tabId': tab_id, 'enabled': True})
        other = service.request('task.run', task('different line'), owner=False)
        assert other['status'] != 'done' and other['drive']['totalSteps'] == 0 and 'Shown:' not in observe()['text'], json.dumps(other)
        # A fresh scene mutation cannot acquire the witnessed action by a close match.
        request('tab.navigate', {'tabId': tab_id, 'url': url})
        race_driver = begin(service, first_args)
        proposal_scene = observe()
        changed.set(); request('tab.navigate', {'tabId': tab_id, 'url': url})
        request('tab.grant', {'tabId': tab_id, 'enabled': True})
        race = step(service, tab_id, race_driver, proposal_scene, owner=False)
        assert race['route'] == 'escalate' and race['row']['dispatched'] is False
        third = service.request('task.run', first_args, owner=False)
        assert third['status'] != 'done' and 'Shown:' not in observe()['text']
        # Revocation and stale observations refuse before the native action seam.
        request('tab.grant', {'tabId': tab_id, 'enabled': False})
        try:
            service.request('task.run', task('forbidden'), owner=False)
        except ValueError as error:
            assert getattr(error, 'code', '') == 'tab_not_granted' or 'grant' in str(error).lower()
        else: raise AssertionError('Revoked tab dispatched')
        assert all(not autonomous({'action': 'click', 'target': {'role': role, 'name': label}}, {'href': url + 'x'}, url)
                   for role in ('button', 'link', 'tab')
                   for label in ('Refund', 'Open Long', 'Sign in', 'Payment', 'Send', 'Delete', 'Buy', 'Transfer', 'Supprimer', 'Envoyer', 'Bezahlen', ''))
        # On the real native field, a deliberately wrong independent postcheck
        # rejects learning and invalidates the exact witnessed pre-state.
        changed.clear(); request('tab.navigate', {'tabId': tab_id, 'url': url})
        request('tab.grant', {'tabId': tab_id, 'enabled': True})
        failed_driver = begin(service, task('different line'))
        before = observe()
        element = next(e for e in before['elements'] if e.get('domId') == 'line' or e.get('name') == 'Line')
        taught_again = service.request('action', {'tabId': tab_id, 'revision': before['revision'],
            'element': element['id'], 'action': 'fill', 'value': 'different line'}, owner=False)
        assert taught_again['verification']['verified']
        request('tab.navigate', {'tabId': tab_id, 'url': url})
        request('tab.grant', {'tabId': tab_id, 'enabled': True})
        failed_driver = begin(service, task('different line'))
        before = observe(); semantic = state(failed_driver, before)
        decision = failed_driver.ask(semantic)
        assert decision['route'] == 'laya'
        decision['action']['expect'] = {'path': '/text', 'contains': 'Impossible postcondition'}
        result = failed_driver.execute(semantic, decision, allowed=lambda _: True,
            dispatch=lambda action: service.request('action.batch', {'tabId': tab_id, 'revision': observe()['revision'],
                'steps': [{'target': action['target'], 'action': action['action'], 'value': action.get('value', '')}]}, owner=False),
            postcheck=lambda action, effect: action['expect']['contains'] in observe()['text'])
        assert not result['ok'] and result['route'] == 'escalate' and not result['learned']['learned']
        assert failed_driver.ask(semantic)['route'] == 'escalate', 'Failed replay retained its episode'
        return {'ok': True, 'teaching': taught, 'replay': replay, 'otherInput': other, 'changedScene': third, 'stateRace': race,
                'failedPostcheck': result, 'nativeEngine': 'obscura', 'providerCalls': 0}
    finally:
        try:
            if tab_id: request('tab.close', {'tabId': tab_id})
        finally:
            if service.headless: request('headless.stop', {})
            server.shutdown(); server.server_close(); thread.join(2)
            _SERVICES.pop(str(service.root), None)
            if previous is None: os.environ.pop('NEYVIA_BROWSER_PROOF_PORTS', None)
            else: os.environ['NEYVIA_BROWSER_PROOF_PORTS'] = previous


def desktop(root):
    if os.name != 'nt':
        raise Unavailable('Windows only: this proof drives a Windows program on a private desktop')
    try:
        source = json.loads((REPO / 'docs/evidence/laya-cua-drive.json').read_text(encoding='utf-8'))
    except FileNotFoundError:  # a public copy leaves it out
        raise Unavailable('The recorded lesson this proof starts from is not part of this copy of Neyvia') from None
    proof = REPO / source['proof']
    if not proof.is_file():
        raise Unavailable('The recorded lesson this proof starts from is not part of the repository: ' + str(source['proof']))
    assert hashlib.sha256(proof.read_bytes()).hexdigest() == source['proofSha256']
    retained = json.loads(proof.read_text(encoding='utf-8'))
    assert retained['ok'] and retained['ownedProcessesStopped'] and len(retained['runs']) == 3
    teaching = retained['runs'][0]['steps']
    assert len(teaching) == 2 and all(r['verified'] and r['decidedBy'] == 'claude-haiku-5-5' for r in teaching)
    spec = importlib.util.spec_from_file_location('drive_native_proof', REPO / 'scripts/prove_laya_cua_drive.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    result = module.run(root, teaching=[{'action': r['action'], 'receipt': r['modelReceipt']} for r in teaching])
    assert result['ok'], result.get('error', 'Native drive contract failed')
    assert result['ownedProcessesStopped'] and result['independentGuard']['ok']
    assert result['contracts']['ok'] and len(result['runs']) == 3
    result['retainedTeaching'] = {'path': str(proof), 'sha256': source['proofSha256'], 'providerCallsThisRun': 0}
    return result


def memory_retention(root):
    """Append-only SQLite revisions remain durable; only effective episodes occupy RAM."""
    import numpy as np
    from unittest.mock import patch
    from .laya_instant import Episodes, canonical, latest_episodes
    from . import laya_instant_ingest as ingest
    local = Episodes(root)
    row = dict(kind='learn', domain='retention', input={'text': 'scratch'}, key='key', vector=[1., 0.],
               encoder='fixed-proof', label=False, source='scratch-source', user='', layer='corrective',
               weight=1, evidence={}, split='train', at=0)
    curve = []
    for batch in range(4):
        records = [{**row, 'label': bool(i % 2), 'at': batch * 256 + i} for i in range(256)]
        with local.connect() as db:
            db.executemany('INSERT INTO events(body) VALUES (?)', [(canonical(r),) for r in records])
        local.refresh()
        curve.append({'archiveEvents': local.version, 'cachedEpisodes': len(local.rows),
                      'cachedVectorElements': sum(len(r['vector']) for r in local.rows)})
        assert len(local.rows) == 1 and local.rows[0]['label'] is True
    with local.connect(read_only=True) as db:
        assert db.execute('SELECT count(*) FROM events').fetchone()[0] == 1024
    # A holdout revision retires train; a tombstone retires every cached revision.
    local.append({**row, 'label': True, 'split': 'holdout'})
    assert latest_episodes(local.rows)[0]['split'] == 'holdout'
    local.forget('scratch-source')
    assert not local.rows
    inbox = root / 'labels'
    inbox.mkdir(parents=True)
    values = [{'domain': 'retention', 'input': {'text': 'same'}, 'label': label, 'layer': 'corrective'}
              for label in (False, True, False, True)]
    (inbox / 'revisions.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in values))
    with patch.dict(os.environ, {'NEYVIA_INSTANT_VOTES': str(root / 'absent'), 'NEYVIA_INSTANT_LABELS': str(inbox)}), \
            patch.object(ingest, 'store', return_value=local), \
            patch('grant_agent.laya_instant.encode', return_value=(np.array([1., 0.]), 'fixed-proof')):
        first = ingest.ingest(root)
        version = local.version
        second = ingest.ingest(root)
    assert first['learned'] == 1 and second['learned'] == 0 and local.version == version
    assert len(local.rows) == 1 and local.rows[0]['label'] is True
    return {'ok': True, 'curve': curve, 'archivePreserved': True, 'holdoutAndForget': True,
            'firstImport': first, 'repeatImport': second, 'repeatImportAddedEvents': local.version - version}


def self_check(scratch):
    from .browser_obscura import ENGINE_MISSING
    from .contract_gate import wants
    cases, skipped = [], []
    for family, identities, operation in (('browser', BROWSER, browser), ('desktop', CUA, desktop), ('memory', ('runtime.memory-retention',), memory_retention)):
        if not wants(identities): continue
        root = Path(scratch) / (family + '-' + uuid.uuid4().hex); root.mkdir(parents=True)
        try:
            observed = operation(root)
            cases.append({'id': family + '.drive', 'contracts': list(identities), 'ok': True, 'observed': observed})
        except Exception as error:
            if isinstance(error, Unavailable) or ENGINE_MISSING in str(error):
                skipped += [{'contract': identity, 'status': 'skipped', 'reason': str(error)} for identity in identities]
                continue
            import traceback
            cases.append({'id': family + '.drive', 'contracts': list(identities), 'ok': False,
                          'error': type(error).__name__ + ': ' + str(error), 'traceback': traceback.format_exc(), 'logs': str(root)})
    return {'ok': bool(cases) and all(r['ok'] for r in cases), 'cases': cases, 'skipped': skipped,
            'contracts': [identity for row in cases if row['ok'] for identity in row['contracts']]}
