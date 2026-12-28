"""Disposable fixture service for the asset audit (proof/n6-cloud/assets): production HTTP, broker and UI with
seeded chats whose context reports are shaped exactly like each app's real reports.

  python scripts/n6_assets_service.py --root /tmp/nx-assets --port 48500 [--repo /path/to/checkout]

--repo serves another checkout's backend and web/dist (the "before" build) with the same fixtures. Fixed rows are
fixtures, never evidence of a provider run.
"""
from pathlib import Path
import argparse
from datetime import datetime, timezone, timedelta
import json
import os
import subprocess
import sys

parser = argparse.ArgumentParser()
parser.add_argument('--root', default='/tmp/nx-assets')
parser.add_argument('--port', type=int, default=48500)
parser.add_argument('--repo', default=str(Path(__file__).resolve().parents[1]))
args = parser.parse_args()
repo = Path(args.repo).resolve()
sys.path.insert(0, str(repo / 'src'))
root = Path(args.root).resolve()
if not str(root).startswith('/tmp/nx-') or args.port == 47881:
    raise ValueError('Use /tmp/nx-* disposable state and a scratch port')
os.environ.update(NEYVIA_UI_STATE_ROOT=str(root), NEYVIA_NO_NETWORK_JOIN='1', NEYVIA_TOOL_AUTO_UPDATE='0', NEYVIA_COORDINATOR_AUTOSTART='0',
                  FLUXIO_WATCHDOG_AUTOSTART='0', NEYVIA_SUMMARY_FILL='0', FLUXIO_LOCAL_SESSION_BOOTSTRAP='1', NEYVIA_CODEX_DETACHED='0')
from grant_agent.web_backend import FluxioWebBackend, _HandshakeSafeThreadingHTTPServer, make_handler
from grant_agent.connected_sessions import broker as bm
from grant_agent.connected_sessions.broker import ConnectedBroker, _LiveRun
from grant_agent.connected_sessions.model import SessionSummary, Capabilities, Item, ItemsPage, ContextUsage
from grant_agent.connected_sessions.registry import make_session_id
from grant_agent.proofs_local_session_fixture import LocalTransport
from grant_agent.external_chat_inventory import _host
from grant_agent.ui_command_bus import bus_for


def iso(seconds=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


def context(**fields):
    """ContextUsage with parts when this checkout has them (the before build has none and ignores them)."""
    try:
        return ContextUsage(**fields)
    except TypeError:
        fields.pop('parts', None)
        return ContextUsage(**fields)


def cache(**tokens):
    return [{'group': 'cache', 'id': key, 'tokens': value, 'estimated': False} for key, value in tokens.items()]


def content(**tokens):
    return [{'group': 'content', 'id': key, 'tokens': value, 'estimated': key != 'conversation'} for key, value in tokens.items()]


host = _host()['deviceId']
ids = {}
project_base = Path(__file__).resolve().parents[2] / 'n6-assets-projects'  # chats in temp folders are hidden as test runs
for name in ['Atlas', 'Checkout', 'Field notes']:
    directory = project_base / name
    directory.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '--quiet', str(directory)], check=True)

MODELS = {'claude-code': 'claude-opus-4-6', 'codex': 'gpt-6', 'neyvia': 'gpt-6', 'opencode': 'qwen3-coder'}


class Rows(LocalTransport):
    def __init__(self, app):
        super().__init__(root, app)
        self.items, self.contexts = {}, {}

    def add(self, key, title, status, ctx, age=0, project='Atlas', text='The saved report is ready.'):
        sid = make_session_id(self.app, host, 'n6-assets-' + key)
        ids[key] = sid
        at = iso(age)
        self.sessions[sid] = SessionSummary(id=sid, app=self.app, title=title, status=status, updated_at=at, created_at=iso(age + 60),
            cwd=str(project_base / project), project=project, git_branch='proof', model=MODELS[self.app],
            last_user_at=iso(age + 60), last_assistant_at=at, status_since=at,
            category='hybrid' if self.app == 'neyvia' else 'connected', runtime='codex' if self.app == 'neyvia' else None,
            capabilities=Capabilities(questions=True))
        self.items[sid] = [Item(id=key + '-u', seq=1, kind='user', at=iso(age + 60), data={'text': 'Check the report and keep the result.'}),
                           Item(id=key + '-a', seq=2, kind='assistant', at=at, data={'text': text})]
        self.contexts[sid] = ctx
        return sid

    def read(self, sid, **kwargs):
        return ItemsPage(self.sessions[sid], self.items[sid], self.contexts[sid])

    def live_status(self):
        return {sid: (s.status, 'app') for sid, s in self.sessions.items() if s.status == 'working'}

    def running_sessions(self):
        return [s for s in self.sessions.values() if s.status == 'working']


claude, native, codex, open_code = Rows('claude-code'), Rows('neyvia'), Rows('codex'), Rows('opencode')
# Neyvia run: Neyvia counted its instructions, manuals and tools; the provider reported cached vs fresh.
native.add('native', 'Field notes · Comparing the sources', 'idle', context(
    used_tokens=74_000, window_tokens=200_000, auto_compact_tokens=170_000, source='provider-usage', window_source='models.dev-cache',
    updated_at=iso(30), parts=content(instructions=6_200, manuals=3_100, tools=9_400, conversation=55_300) + cache(cached=60_000, fresh=14_000)),
    age=30, project='Field notes', text='Both sources agree on the dates; the comparison is saved.')
# Claude Code near its compaction point: cache read / cache write / fresh, as Anthropic usage reports them.
claude.add('claude', 'Checkout · Reviewing the phone layout', 'idle', context(
    used_tokens=158_000, window_tokens=200_000, auto_compact_tokens=167_000, source='claude-cli', updated_at=iso(20),
    parts=cache(cached=146_500, cache_write=7_800, fresh=3_700)), age=20, project='Checkout', text='The checkout layout fits at 375 px now.')
# Codex: cached / fresh input plus the last reply, which Codex counts inside its total.
codex.add('codex', 'Atlas · Comparing reconnect logs', 'idle', context(
    used_tokens=30_900, window_tokens=272_000, auto_compact_tokens=244_800, source='codex-app-server', updated_at=iso(10),
    parts=cache(cached=24_000, fresh=6_000, output=900)), age=10, text='Both reconnect logs show the same timeout.')
# A window the next request cannot fit, with no compaction reported: the only red case.
codex.add('full', 'Atlas · Very long migration log', 'idle', context(
    used_tokens=272_000, window_tokens=272_000, source='codex-app-server', updated_at=iso(50),
    parts=cache(cached=250_000, fresh=21_000, output=1_000)), age=50, text='The log is too long to read in one go.')
# OpenCode reports only a total and no window: one honest arc and "breakdown not reported".
open_code.add('opencode', 'Field notes · Draft summary', 'idle', context(used_tokens=12_000, source='opencode', updated_at=iso(70)),
              age=70, project='Field notes', text='Here is the draft summary.')

# Plan windows through the real recorders: Claude Code's stream reading and a Codex rollout reading.
import time as _time
from grant_agent.connected_sessions import plan_limits
now_s = int(_time.time())
plan_limits.record_claude({'rateLimitType': 'five_hour', 'utilization': 0.42, 'resetsAt': now_s + 7200}, root)
plan_limits.record_claude({'rateLimitType': 'seven_day', 'utilization': 0.18, 'resetsAt': now_s + 4 * 86400}, root)
_codex_plan = plan_limits.codex_windows({'primary': {'used_percent': 61, 'window_minutes': 300, 'resets_at': now_s + 5400},
                                         'secondary': {'used_percent': 23, 'window_minutes': 10080, 'resets_at': now_s + 3 * 86400}}, iso())
plan_limits.codex_limits = lambda *a, **k: plan_limits.limit_rows(_codex_plan)
from grant_agent.connected_sessions import live_limits
live_limits.existing_service = lambda *_: None  # serve the recorded readings, not a live CLI refresh

from grant_agent import connected_story_summary
connected_story_summary.summary = lambda *a, **k: {'sentences': [], 'state': 'ready', 'complete': False}
backend = FluxioWebBackend(root, repo / 'web/dist')
broker = ConnectedBroker(root, backend=backend, adapters={'codex': codex, 'claude-code': claude, 'neyvia': native, 'opencode': open_code},
                         load_defaults=False, autostart=False, list_ttl=.5)
bm._BROKERS[os.path.normcase(str(root))] = broker
bus = bus_for(root)
bus.update('projects', {str(project_base / p): {'name': p, 'path': str(project_base / p)} for p in ['Atlas', 'Checkout', 'Field notes']})


def record(key, usage):
    """A finished turn with the app's own usage receipt, so the popover has a turn's spend to show beside context."""
    sid = ids[key]
    rid = f'n6-assets-{key}-{os.getpid()}'
    adapter = {'native': native, 'claude': claude, 'codex': codex}[key]
    data = {'runId': rid, 'sessionId': sid, 'app': sid.split(':')[1], 'state': 'completed', 'startedAt': iso(120), 'updatedAt': iso(30),
            'pendingRequest': None, 'canStop': False, 'canSteer': False, 'taskText': 'Check the report', 'model': MODELS[adapter.app], 'usage': usage}
    live = _LiveRun(data, adapter, 'send')
    broker.store.claim(data, rid, None, is_free=lambda _: True, register=lambda: broker._live.__setitem__(rid, live), unregister=lambda: None)
    broker.store.save(data)
    broker._live.pop(rid, None)


record('native', {'totalTokens': 228_000, 'inputTokens': 221_000, 'cachedInputTokens': 168_000, 'outputTokens': 7_000})
record('claude', {'totalTokens': 486_300, 'inputTokens': 474_000, 'cachedInputTokens': 452_000, 'cacheCreationInputTokens': 12_400,
                  'outputTokens': 12_300, 'costUsd': 0.61})
record('codex', {'totalTokens': 30_900, 'inputTokens': 30_000, 'cachedInputTokens': 24_000, 'outputTokens': 900})
(root / 'n6-assets-fixture.json').write_text(json.dumps({'sessions': ids, 'repo': str(repo),
    'boundary': 'Fixed cross-provider rows shaped like real context reports; not provider-run evidence.'}, indent=2))
server = _HandshakeSafeThreadingHTTPServer(('127.0.0.1', args.port), make_handler(backend))
print('Scratch assets service ready', flush=True)
try:
    server.serve_forever()
finally:
    broker.close()
    server.server_close()
