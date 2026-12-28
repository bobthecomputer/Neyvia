"""Exercise Apply against a real disposable backend, with a labelled test chat adapter.

No provider, installed state, live port or installer is used. A frozen main runtime
is replaced by this checkout, then a deliberately broken candidate must roll back.
"""
from __future__ import annotations

import json
import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent import neyvia_apply as update
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs as hidden


def wait(predicate, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.3)
    raise AssertionError("Disposable journey timed out")


def fixture_hook(backend: Path, data: Path):
    # Only the provider is a deterministic fixture. HTTP, broker, durable runs,
    # update worker, freezer, launcher, health checks and browser are production.
    entry = backend / "scripts/run_web_backend.py"
    helper = backend / "scripts/update_chat_fixture.py"
    helper.write_text('''
import os, sys, time
from pathlib import Path
sys.path.insert(0, TESTS)
from connected_sessions_fakes import FakeAdapter, summary
from grant_agent.connected_sessions import broker as b

class HeldAdapter(FakeAdapter):
    def _wait(self, event, timeout=600):
        until = time.monotonic() + timeout
        while time.monotonic() < until and not (event.is_set() or self.interrupted.is_set()):
            time.sleep(.05)
    def start_turn(self, session_id, message, options, **kwargs):
        if "Neyvia restarted its service" in message:
            Path(STATE, "continued.txt").write_text("Confirmed continuation through the real broker")
            self.mode = "stream"
        return super().start_turn(session_id, message, options, **kwargs)

original = b.broker_for
def broker_for(root, backend=None):
    key = os.path.normcase(str(Path(root).resolve()))
    with b._BROKERS_LOCK:
        if key not in b._BROKERS:
            adapter = HeldAdapter(sessions=[summary("claude-code", "apply-check", title="Update check (test adapter)", cwd=STATE)])
            adapter.mode = "hold"
            if Path(STATE, "resume-unavailable").exists():
                adapter.availability = (False, "The test provider is unavailable after restart.")
            b._BROKERS[key] = b.ConnectedBroker(root, backend=backend, adapters={"claude-code": adapter}, load_defaults=False)
    return original(root, backend)
b.broker_for = broker_for
'''.replace('TESTS', repr(str(REPO / 'tests'))).replace('STATE', repr(str(data))), encoding='utf-8')
    text = entry.read_text(encoding='utf-8')
    if 'import update_chat_fixture' not in text:
        entry.write_text(text.replace('from grant_agent.web_backend import main',
                                     'import update_chat_fixture\nfrom grant_agent.web_backend import main'), encoding='utf-8')


def main():
    for name in ("NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL"):
        os.environ.pop(name, None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reuse-release', type=Path)
    parser.add_argument('--reuse-state', type=Path)
    parser.add_argument('--fail-resume', action='store_true', help='Refuse continuation through the disposable provider')
    args = parser.parse_args()
    if bool(args.reuse_release) != bool(args.reuse_state):
        parser.error('Reuse requires both a release and its disposable state')
    base = args.reuse_state.resolve().parent if args.reuse_state else Path(tempfile.mkdtemp(prefix="apply-reliability-", dir=REPO / ".agent_control/proofs"))
    base.relative_to(REPO / '.agent_control/proofs')
    data = base / 'state'
    data.mkdir(parents=True, exist_ok=True)
    # Reset only this fixture's failure flag when repeating with disposable state.
    (data / 'resume-unavailable').unlink(missing_ok=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    assert port not in {47880, 47881}
    os.environ.update({
        'NX_MAIN_TREE': str(REPO), 'NEYVIA_PC_SERVICE_PORT': str(port),
        'NEYVIA_C7_RUN_ROOT': str(base),
        'NEYVIA_PROOF_CREDENTIAL_GUARD': '1', 'NEYVIA_PROOF_ALLOWED_PORTS': json.dumps([port]),
        'NEYVIA_TOOL_AUTO_UPDATE': '0', 'FLUXIO_RUNTIME_AUTO_UPDATE': '0',
        'NEYVIA_COORDINATOR_AUTOSTART': '0', 'FLUXIO_WATCHDOG_AUTOSTART': '0',
        'NEYVIA_LAYA_AUTOSTART': '0', 'NEYVIA_NO_COMPONENT_SYNC': '1', 'NEYVIA_NO_NETWORK_JOIN': '1',
        'FLUXIO_LOCAL_SESSION_BOOTSTRAP': '1', 'NEYVIA_MANAGED_RUNTIME_ROOT': str(data / 'runtime'),
        'NEYVIA_ADDONS_ROOT': str(data / 'addons'),
    })
    def progress(stage, message, **fields):
        print(stage + ': ' + message, flush=True)
    freeze = update.build_service
    if args.reuse_release:
        first = args.reuse_release.resolve()
        first.relative_to(update.releases_dir(REPO))
        manifest = update.read_json(first / 'release.json')
        assert manifest['source'] == str(REPO)
        fixture_hook(first / 'backend', data)
    else:
        first = update.releases_dir(REPO) / time.strftime('%Y%m%d-%H%M%S')
        first.mkdir(parents=True, exist_ok=False)
        freeze(REPO, first, progress)
        # This is genuinely the prior main implementation, not an invented diff.
        name = 'src/grant_agent/neyvia_apply.py'
        before = subprocess.run(['git', 'show', 'origin/main:' + name], cwd=REPO, capture_output=True, check=True, **hidden()).stdout
        (first / 'backend' / name).write_bytes(before)
        fixture_hook(first / 'backend', data)
        update.build_interface(REPO, first / 'web-release', progress)
        inventory = update._fresh_source_hashes(REPO)
        inventory[name] = update._sha(before)
        manifest = {'stamp': first.name, 'entry': str(first / 'backend/scripts/run_web_backend.py'),
                    'staticRoot': str(first / 'web-release'), 'source': str(REPO), 'sourceHashes': inventory,
                    'parts': {'service': first.name, 'interface': first.name}}
        update.save(first / 'release.json', manifest)
    from grant_agent.neyvia_onboarding import save_state
    save_state(data, {'dismissed': True})
    promote = update._promote(REPO)
    supervisor = update.supervisor_dir(port)
    process = None
    result = {'port': port, 'origin': f'http://127.0.0.1:{port}', 'prior': first.name,
              'provider': 'deterministic test adapter; no real model call'}
    output = REPO / 'docs/proof/reliable-apply-update'
    if args.fail_resume:
        output = output / 'resume-failure'
    output.mkdir(parents=True, exist_ok=True)
    try:
        with (base / 'backend.log').open('wb') as log:
            process = subprocess.Popen([sys.executable, manifest['entry'], '--root', str(data), '--host', '127.0.0.1',
                                        '--port', str(port), '--static-root', manifest['staticRoot'],
                                        '--skip-proof-self-check', '--skip-runtime-auto-update'],
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log, **hidden())
        print('Starting isolated backend on port ' + str(port), flush=True)
        wait(lambda: promote._healthy(port), seconds=240)
        service = update.Service(port)
        session = wait(lambda: next((row['id'] for row in service.call('connected_sessions_list_command', {'includeHarness': True})['sessions']
                                    if row['title'] == 'Update check (test adapter)'), None))
        assert promote._active_turn_children(promote._port_owner(port)) == [], 'The service must not wait on itself'
        run = service.call('connected_session_send_command', {'id': session, 'message': 'Wait for the update test.',
                           'requestId': 'apply-check-start-' + str(time.time_ns()), 'options': {'model': 'm1', 'effort': 'low'}})
        wait(lambda: update.working_chats(data))
        assert not update.working_chats(REPO), 'This journey must never include checkout/live chats'
        assert update.live(REPO, port, service)['dataRoot'] == str(data)
        print('Working test chat in separate state: ' + run['runId'], flush=True)
        if args.fail_resume:
            (data / 'resume-unavailable').write_text('Only the replacement test provider refuses new turns.')
        def frozen_with_fixture(*args, **kwargs):
            value = freeze(*args, **kwargs)
            fixture_hook(args[1] / 'backend', data)
            return value
        update.build_service = frozen_with_fixture
        update.prune = lambda *_, **__: []  # never prune another task's releases
        update.GAME_PROCESSES = frozenset()  # this isolated service does not own the person's games
        code = update.run(REPO, port=port, resume_now=True)
        job = update.read_json(update.state_dir(REPO, port) / 'apply.json')
        assert code == (1 if args.fail_resume else 0), job
        assert job['stage'] == 'done' and job['result'] == 'applied', job
        if not args.fail_resume:
            wait(lambda: (data / 'continued.txt').is_file())
        assert job['resume']['state'] == ('failed' if args.fail_resume else 'resumed') and len(job['resume']['chats']) == 1
        assert job['resume']['chats'][0]['options'] == {'model': 'm1', 'effort': 'low'}
        result['applied'] = job['target']
        frozen_manifest = update.read_json(update.releases_dir(REPO) / job['target'] / 'release.json')
        result['serviceSourceSha256'] = update._sha((REPO / 'src/grant_agent/neyvia_apply.py').read_bytes())
        assert frozen_manifest['sourceHashes']['src/grant_agent/neyvia_apply.py'] == result['serviceSourceSha256']
        result['productCommit'] = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=REPO, check=True,
                                                 capture_output=True, text=True, **hidden()).stdout.strip()
        result['chatResumed'] = not args.fail_resume
        result['resumeState'] = job['resume']['state']
        result['checks'] = {'live': update.read_json(update.releases_dir(REPO) / job['target'] / 'live-check.json')}
        service = update.Service(port)
        status = service.call('neyvia_update_apply_status_command')
        assert status['canRollBack'] and status['history'][-1]['stamp'] == job['target'], status
        result['rollbackAvailable'] = True
        service.call('neyvia_update_live_command', {'op': 'status'})
        cookies = [{'name': c.name, 'value': c.value, 'url': service.origin} for c in service.cookies]
        capture = subprocess.run([shutil.which('node'), str(REPO / 'scripts/verify_apply_update_screens.mjs'), str(port), str(output),
                                  *(['--resume-failed'] if args.fail_resume else [])],
                                 input=json.dumps(cookies), text=True, cwd=REPO, capture_output=True, **hidden())
        assert capture.returncode == 0, capture.stderr
        result['screens'] = json.loads(capture.stdout.strip().splitlines()[-1])
        # Poison a stale pointer with a candidate that truly cannot start.
        broken = base / 'broken'
        entry = broken / 'scripts/run_web_backend.py'
        entry.parent.mkdir(parents=True)
        entry.write_text('raise RuntimeError("Deliberate isolated startup failure")')
        broken_manifest = {**manifest, 'stamp': 'broken-candidate', 'entry': str(entry)}
        update.save(broken / 'release.json', broken_manifest)
        update.save(supervisor / 'release.json', broken_manifest)
        reports = []
        assert promote.serve(broken, port=port, state_dir=supervisor, timeout=60,
                             report=lambda stage, fields: reports.append({'stage': stage, **fields})) == 3
        assert reports[-1]['rollback'] == 'restored'
        assert reports[-1]['servingStamp'] not in {None, 'None'}
        assert update.live(REPO, port, update.Service(port))['code'] == job['target']
        result['rollback'] = {'healthy': promote._healthy(port), 'outcome': reports[-1]['rollback']}
        result['ok'] = True
        update.save(output / 'verification.json', result)
        print(json.dumps(result), flush=True)
    finally:
        # Only handles acknowledged for this unique port and owned state folder.
        ready = update.read_json(supervisor / 'supervisor-ready.json')
        if ready.get('pid'):
            import psutil
            owner = psutil.Process(ready['pid'])
            assert abs(owner.create_time() - ready['startedAt']) < 2
            assert str(supervisor) in ' '.join(owner.cmdline())
            promote._stop(owner.pid)
        if process and process.poll() is None:
            promote._stop(process.pid)
        if process:
            process.wait(timeout=15)
        print('Disposable files: ' + str(base), flush=True)


if __name__ == '__main__':
    main()
