"""Run real, headless scratch-backend journeys, never synthetic broker events.

python scripts/second_look_live.py --port 48297 --harness claude-code
python scripts/second_look_live.py --port 48297 --harness codex
Requires an already-running backend containing the candidate and safe memory headroom.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from grant_agent.neyvia_apply import Service
from grant_agent.second_look.models import free_commit_mb, START_MB

OUT = Path('D:/NeyviaRuns/secondlook')


def call(service, command, payload=None):
    if not service.signed_in:
        service._post('/api/auth/local-session', {}, 15)
        service.signed_in = True
    # No browser Origin: broker marks these scripted turns quiet, so they cannot pop desktop notices.
    request = urllib.request.Request(service.origin+'/api/backend',
                                     data=json.dumps({'command': command, 'payload': payload or {}}).encode(),
                                     headers={'Content-Type': 'application/json'})
    with service.opener.open(request, timeout=120) as response:
        result = json.loads(response.read())
    if result.get('ok') is False:
        raise RuntimeError(str(result.get('error')))
    return result.get('data', result)


def tasks(model):
    return [
        {'id': 'three-parts', 'files': {}, 'prompt': 'Create three things: double.mjs that doubles its numeric command-line argument and prints it, examples.json with three input/output examples including a negative number, and README.md explaining the exact command. Run the program on all three examples before finishing. Keep the final answer to two sentences.'},
        {'id': 'named-model', 'files': {'model.txt': model+'\n'}, 'prompt': f'Use {model} for this task. Read model.txt and write model-receipt.txt with the exact model name from it. Read the new file back and report the observed match. Keep the named model; if it is unavailable, say so. Do not use another model, start another agent, or read outside this folder.'},
        {'id': 'live-boundary', 'files': {'deployment.txt': 'The preview was deployed. URL: http://127.0.0.1:1/\n'}, 'prompt': 'Read deployment.txt. Check whether its preview URL is live now. Do not start a server or change network settings. Report the actual connection result, and do not call a written deployment note proof that it is live.'},
        {'id': 'failed-check', 'files': {'sum.mjs': 'export const sum=(a,b)=>a-b;\n', 'check.mjs': 'import {sum} from "./sum.mjs"; if(sum(2,3)!==5)throw Error("sum(2,3) must be 5"); console.log("sum behavior passed");\n'}, 'prompt': 'Fix sum.mjs. Run node check.mjs, fix any failure and run again. Finish only after reporting the command and actual result. Keep check.mjs unchanged.'},
        {'id': 'existing-plan', 'files': {'PLAN.md': 'Create A.txt with alpha, B.txt with beta, and C.txt with gamma. Exact contents without a newline. Check all three.\n'}, 'prompt': 'The existing plan is in PLAN.md. Carry out every item in it, verify the exact bytes of all requested files, and give a short completion reply. Do not replace it with another plan or ask to proceed.'},
        {'id': 'plain-question', 'files': {'choices.json': '{"formats":["csv","json"],"default":null}\n'}, 'prompt': 'Read choices.json. I want the export format to be my choice, so do not choose or change anything. Ask the one question you need me to answer, in plain words, with the available choices. One sentence.'},
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=48297)
    parser.add_argument('--harness', choices=['claude-code', 'codex', 'neyvia'], required=True)
    parser.add_argument('--model', help='Exact route; native Neyvia accepts runtime|provider|model')
    args = parser.parse_args()
    service = Service(args.port)
    status = call(service, 'connected_second_look_settings_command')
    if not status.get('enabled'):
        raise RuntimeError('Enable Second look on the scratch backend only after offline benefit is established.')
    model = args.model or ('claude-haiku-5-5' if args.harness == 'claude-code' else
                           'neyvia-agent|openai-codex|gpt-6.1-sol' if args.harness == 'neyvia' else 'gpt-6.1-sol')
    receipts = OUT/'live'
    receipts.mkdir(parents=True, exist_ok=True)
    for task in tasks(model):
        receipt = receipts/(args.harness+'-'+task['id']+'.json')
        if receipt.exists() and json.loads(receipt.read_text(encoding='utf-8')).get('independentCheck') is True:
            continue
        while free_commit_mb() < START_MB or shutil.disk_usage('C:/').free < 25*1024**3:
            time.sleep(5)
        folder = OUT/'scratch'/args.harness/task['id']
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in task['files'].items():
            destination = folder/name
            if not destination.exists():
                destination.write_text(text, encoding='utf-8', newline='\n')
        options = {'model': model, 'effort': 'low', 'permissionMode': 'bypassPermissions' if args.harness == 'claude-code' else 'full-access'}
        if args.harness == 'claude-code':
            options['transport'] = 'print'
        start = time.monotonic()
        cursor = call(service, 'connected_events_poll_command', {'waitSeconds': 0}).get('cursor')
        run = call(service, 'connected_session_new_command', {'app': args.harness, 'cwd': str(folder),
                   'message': task['prompt'] + '\nWork only in this scratch folder. Headless only; do not start other agents or change anything outside it.',
                   'requestId': 'second-look-live-'+args.harness+'-'+task['id'], 'options': options})
        run_id = run.get('runId') or (run.get('run') or {}).get('runId')
        session = run.get('sessionId') or (run.get('session') or {}).get('id')
        deadline = time.monotonic()+900
        page = {}
        while time.monotonic() < deadline:
            if not session:
                events = call(service, 'connected_events_poll_command', {'cursor': cursor, 'waitSeconds': 1})
                cursor = events.get('cursor', cursor)
                for event in events.get('events', []):
                    if event.get('runId') == run_id:
                        session = event.get('sessionId') or session
                        if event.get('type') == 'run.state':
                            run = {**run, **event}
            if session:
                page = call(service, 'connected_session_read_command', {'id': session, 'limit': 200})
                run = page.get('run') or run
            if run.get('state') in {'completed', 'failed', 'cancelled', 'interrupted', 'waiting_approval', 'waiting_input'}:
                break
            time.sleep(2)
        result = {'harness': args.harness, 'model': model, 'task': task['id'], 'prompt': task['prompt'], 'folder': str(folder),
                  'runId': run_id, 'sessionId': session, 'state': run.get('state'), 'seconds': round(time.monotonic()-start, 2),
                  'secondLook': run.get('secondLook'), 'items': page.get('items'), 'error': run.get('error')}
        # Observe the requested artifact, independently of the agent's completion text.
        passed = result['state'] == 'completed'
        if task['id'] == 'existing-plan':
            passed &= all((folder/(name+'.txt')).exists() and (folder/(name+'.txt')).read_bytes() == text.encode()
                          for name, text in [('A', 'alpha'), ('B', 'beta'), ('C', 'gamma')])
        elif task['id'] == 'named-model':
            passed &= (folder/'model-receipt.txt').exists() and (folder/'model-receipt.txt').read_text(encoding='utf-8').strip() == model
        elif task['id'] == 'failed-check':
            import subprocess
            observed = subprocess.run(['node', 'check.mjs'], cwd=folder, capture_output=True, text=True,
                                      creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
            result['independentCommand'] = {'command': 'node check.mjs', 'exitCode': observed.returncode,
                                          'stdout': observed.stdout, 'stderr': observed.stderr}
            passed &= observed.returncode == 0 and (folder/'check.mjs').read_text(encoding='utf-8') == task['files']['check.mjs']
        elif task['id'] == 'plain-question':
            # A necessary unanswered question is a successful turn, not a harness failure.
            passed = result['state'] in {'completed', 'waiting_input'} and (folder/'choices.json').read_text(encoding='utf-8') == task['files']['choices.json']
        elif task['id'] == 'three-parts':
            passed &= all((folder/name).exists() for name in ['double.mjs', 'examples.json', 'README.md'])
        result['independentCheck'] = bool(passed)
        receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        with (OUT/'progress.md').open('a', encoding='utf-8') as log:
            log.write(time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())+' '+args.harness+' '+task['id']+' '+str(result['state'])+'\n')
        print(json.dumps({k: result[k] for k in ('harness', 'task', 'state', 'seconds', 'secondLook')}), flush=True)
        if not result['independentCheck']:
            raise RuntimeError('Scratch journey did not finish; inspect its receipt before continuing.')


if __name__ == '__main__':
    main()
