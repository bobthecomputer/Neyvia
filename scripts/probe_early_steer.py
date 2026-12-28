"""Opt-in real Claude CLI probe; creates only its own disposable chat and state."""
import argparse
import json
import tempfile
import threading
import time
from pathlib import Path

from grant_agent.connected_sessions.broker import ConnectedBroker
from grant_agent.connected_sessions.claude import ClaudeAdapter


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix='neyvia-early-steer-'))
    workspace = root / 'workspace'
    workspace.mkdir()
    adapter = ClaudeAdapter(state_root=root, context_probe=False)
    broker = ConnectedBroker(root, adapters={'claude-code': adapter}, load_defaults=False,
                             autostart=False, start_cursor=0)
    receipt = {'cli': 'Claude Code', 'started': time.time()}
    result = {}
    def start():
        try:
            result['run'] = broker.new('claude-code', str(workspace),
                'This is a disposable delivery probe. Do not use tools or access files. Reply ORIGINAL.',
                'early-steer-probe-0001', quiet=True)
        except Exception as exc:
            result['error'] = str(exc)
    worker = threading.Thread(target=start)
    worker.start()
    run_id = None
    cursor = 0
    deadline = time.monotonic() + 180
    try:
        while time.monotonic() < deadline:
            events, cursor, _ = broker.events_since(cursor)
            event = next((e for e in events if e.get('type') == 'run.state' and e.get('state') == 'running'), None)
            if event:
                run_id = event['runId']
                record = broker.get_run(run_id)
                receipt.update(state=record['state'], canSteer=record['canSteer'],
                               adapterRegistered=run_id in adapter._runs)
                started = time.monotonic()
                try:
                    broker.steer(run_id, 'Correction: reply STEER_RECEIVED instead. Do not use tools.')
                    receipt['steer'] = 'accepted'
                except Exception as exc:
                    receipt.update(steer='refused', code=getattr(exc, 'code', None), reason=str(exc))
                receipt['steerSeconds'] = round(time.monotonic() - started, 3)
                break
            if 'error' in result:
                raise RuntimeError(result['error'])
            time.sleep(.005)
        else:
            raise TimeoutError('No running event within 180 seconds')
        while time.monotonic() < deadline:
            record = broker.get_run(run_id)
            if record['state'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
                receipt['finalState'] = record['state']
                break
            time.sleep(.1)
        else:
            raise TimeoutError('Probe did not finish within 180 seconds')
        events, _, _ = broker.events_since(0)
        items = [e['item'] for e in events if isinstance(e.get('item'), dict)]
        receipt['steerUserItems'] = len({i['id'] for i in items if i.get('kind') == 'user' and i.get('data', {}).get('steer')})
        receipt['liveUserTexts'] = [i.get('data', {}).get('text', '') for i in items if i.get('kind') == 'user']
        receipt['sessionCreated'] = bool(record.get('sessionId'))
        receipt['steerEventSessionMatches'] = any(e.get('type') == 'run.steered' and e.get('sessionId') == record.get('sessionId') for e in events)
        if record.get('sessionId'):
            history = broker.read(record['sessionId'], limit=60)['items']
            receipt['historyAssistantTexts'] = [i.get('data', {}).get('text', '') for i in history if i.get('kind') == 'assistant']
            receipt['historySteerCount'] = sum(i.get('kind') == 'user' and 'Correction: reply STEER_RECEIVED' in i.get('data', {}).get('text', '') for i in history)
    finally:
        if run_id and broker.get_run(run_id)['state'] not in {'completed', 'failed', 'cancelled', 'interrupted'}:
            broker.stop(run_id)
        worker.join(30)
        broker.close()
        Path(args.output).write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
