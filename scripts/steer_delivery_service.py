"""Disposable production backend, real adapters, local JSON-RPC fixture only."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import threading

parser = argparse.ArgumentParser()
parser.add_argument('--root', required=True)
parser.add_argument('--build', required=True)
parser.add_argument('--port', type=int, required=True)
parser.add_argument('--timings', action='store_true')
parser.add_argument('--faults', action='store_true')
args = parser.parse_args()
repo = Path(__file__).resolve().parents[1]
root = Path(args.root).resolve()
if args.port == 47881 or not root.is_relative_to(repo / '.agent_control/proofs'):
    raise ValueError('Use disposable state and a separate port')
os.environ.pop('NEYVIA_UI_STATE_ROOT', None)
os.environ.pop('NEYVIA_UI_BACKEND_URL', None)
os.environ.update(CODEX_HOME=str(root / 'codex'), NEYVIA_CODEX_DETACHED='0',
                  FAKE_CODEX_WORLD=str(root / 'world.json'), FAKE_CODEX_LOG=str(root / 'rpc.jsonl'),
                  FAKE_CODEX_GATE=str(root / 'release-tool'),
                  FAKE_CODEX_REFUSE_STEER=str(root / 'refuse-next-steer'))
sys.path.insert(0, str(repo / 'src'))
from grant_agent.proof_credential_guard import install
install(root)
from grant_agent.connected_sessions.codex import CodexAdapter
from grant_agent.connected_sessions import broker as brokers
from grant_agent.connected_sessions.broker import ConnectedBroker
from grant_agent.external_chat_inventory import _host
from grant_agent.web_backend import FluxioWebBackend, _HandshakeSafeThreadingHTTPServer, make_handler
from grant_agent import web_backend as web_http
from grant_agent.ui_command_bus import bus_for
from grant_agent.neyvia_onboarding import save_state

bus_for(root).put('settings', {'localOnly': False})
save_state(root, {'completed': True})
adapter = CodexAdapter(command=[sys.executable, str(repo / 'tests/fixtures/fake_codex_app_server.py')],
                       device={'deviceId': _host()['deviceId'], 'deviceName': 'This PC'}, list_ttl=0)
(root / 'fixture.json').write_text(json.dumps({'sessions': {name: adapter._sid('steer-' + name) for name in ('desktop', 'phone')}}))
print('Constructing disposable backend', flush=True)
backend = FluxioWebBackend(root, Path(args.build))
print('Constructing disposable broker', flush=True)
broker = ConnectedBroker(root, backend=backend, adapters={'codex': adapter}, load_defaults=False, autostart=False, list_ttl=0)
print('Loading local JSON-RPC fixture', flush=True)
assert adapter.available()[0]
listed = broker.list_sessions(observe=False)
assert listed['sessions'], listed['sources']
brokers._BROKERS[os.path.normcase(str(root))] = broker
if args.timings:
    # Local proof instrumentation only. Never enabled in the installed service.
    timing_context = threading.local()
    timing_rows = []
    def measure(owner, name, label):
        original = getattr(owner, name)
        def recorded(*values, **options):
            previous = getattr(timing_context, 'active', False)
            if owner is broker and name == 'steer':
                timing_context.active = True
            watched = getattr(timing_context, 'active', False) or (name == 'dispatch' and values[0] == 'connected_session_steer_command')
            start = time.perf_counter()
            try:
                if args.faults and watched and owner is broker and name == '_persist':
                    marker = root / 'fail-steer-snapshot'
                    if marker.exists():
                        marker.unlink()
                        raise OSError('Simulated local receipt write failure')
                return original(*values, **options)
            finally:
                if watched or owner is adapter:
                    timing_rows.append({'stage': label, 'ms': round((time.perf_counter() - start) * 1000, 1)})
                timing_context.active = previous
        setattr(owner, name, recorded)
    measure(adapter, 'steer', 'providerAcknowledgement')
    measure(broker, 'steer', 'brokerSteer')
    measure(backend, 'dispatch', 'backendDispatch')
    for name in ['get_run', '_turn_options', '_persist', '_publish_run_state']:
        measure(broker, name, name)
    from grant_agent.connected_sessions import authors
    measure(authors, 'admit', 'admitAuthor')
    measure(authors, 'confirm_steer', 'confirmSteer')
    measure(backend, 'authenticated_session', 'authenticate')
    measure(backend.web_auth_sessions, 'lookup', 'sessionLookup')
    original_read = web_http._read_json_body
    def traced_read(handler, *values, **options):
        body = original_read(handler, *values, **options)
        if isinstance(body, dict) and body.get('command') == 'connected_session_steer_command':
            timing_context.active = True
        return body
    web_http._read_json_body = traced_read
handler_type = make_handler(backend)
if args.timings:
    class TimedHandler(handler_type):
        def do_POST(self):
            started = time.perf_counter()
            try:
                super().do_POST()
            finally:
                if getattr(timing_context, 'active', False):
                    timing_rows.append({'stage': 'httpRequest', 'ms': round((time.perf_counter() - started) * 1000, 1)})
                    # Flush only after sending the HTTP response.
                    rows, timing_rows[:] = list(timing_rows), []
                    with (root / 'steer-timings.jsonl').open('a', encoding='utf-8') as stream:
                        stream.write(''.join(json.dumps(row) + '\n' for row in rows))
                timing_context.active = False
    handler_type = TimedHandler
server = _HandshakeSafeThreadingHTTPServer(('127.0.0.1', args.port), handler_type)
print('Disposable steering service ready', flush=True)
try:
    server.serve_forever()
finally:
    broker.close()
    server.server_close()
