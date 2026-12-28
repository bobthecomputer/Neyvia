"""Read-only timing of real Codex history. Writes only aggregate proof and scratch state."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from threading import Event, RLock
import time
from types import SimpleNamespace

parser = argparse.ArgumentParser()
parser.add_argument('--source', required=True)
parser.add_argument('--root', required=True)
parser.add_argument('--output', required=True)
args = parser.parse_args()
repo = Path(__file__).resolve().parents[1]
root = Path(args.root).resolve()
if not root.is_relative_to(repo / '.agent_control/proofs') or (root.exists() and any(root.iterdir())):
    raise ValueError('Use a new disposable state root')
os.environ.pop('NEYVIA_UI_STATE_ROOT', None)
os.environ.pop('NEYVIA_UI_BACKEND_URL', None)
os.environ['NEYVIA_NO_NETWORK_JOIN'] = '1'
os.environ['NEYVIA_TOOL_AUTO_UPDATE'] = '0'
os.environ['NEYVIA_CODEX_DETACHED'] = '0'
sys.path.insert(0, str(Path(args.source).resolve() / 'src'))
from grant_agent.connected_sessions.codex import CodexAdapter
from grant_agent.connected_sessions.broker import ConnectedBroker
from grant_agent.neyvia_sidebar_projection import observe

adapter = CodexAdapter(state_root=root, detached=False)
rpc = adapter._rpc
counts = {}
def read_only(method, params=None, **kwargs):
    if method not in {'thread/list', 'thread/read', 'thread/turns/list', 'thread/items/list', 'project/list', 'config/read'}:
        raise RuntimeError('Read-only benchmark refused an RPC mutation')
    counts[method] = counts.get(method, 0) + 1
    return rpc(method, params, **kwargs)
adapter._rpc = read_only
broker = ConnectedBroker(root, adapters={'codex': adapter}, load_defaults=False, autostart=False)
service = SimpleNamespace(broker=lambda: broker, bus=SimpleNamespace(root=root, get=lambda key, default: default,
    emit=lambda *args: None), lock=RLock(), closed=Event())
try:
    started = time.perf_counter()
    result = observe(service, {'limit': 40})
    elapsed = round(time.perf_counter() - started, 3)
    receipt = {'seconds': elapsed, 'chats': len(result['sessions']), 'errors': len(result.get('errors', [])),
        'selectionHash': hashlib.sha256('\n'.join(row['id'] for row in result['sessions']).encode()).hexdigest(),
        'rpcCounts': counts, 'source': Path(args.source).name,
        'boundary': 'Real Codex history, read-only RPC allowlist, disposable Neyvia state; no live service calls'}
    Path(args.output).write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt))
finally:
    service.closed.set()
    broker.close()
