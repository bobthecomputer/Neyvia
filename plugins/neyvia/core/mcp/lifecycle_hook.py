"""Passive Grok hooks: report observed lifecycle without changing permissions."""
import json
import os
from pathlib import Path
import runpy
import sys


def main():
    event=json.loads(sys.stdin.buffer.read().decode('utf-8','replace'))  # sent as UTF-8; Windows would read its code page
    pack=Path(sys.argv[1])
    config=json.loads((pack/'adapter.json').read_text())
    session=str(event.get('sessionId') or os.environ.get('GROK_SESSION_ID') or '')
    if not session: raise ValueError('Grok did not provide a session id')
    os.environ['NEYVIA_HARNESS']=config['harness']
    os.environ['NEYVIA_UI_BACKEND_URL']=config['backend']
    os.environ['NEYVIA_PACK_SESSION']='grok-'+__import__('hashlib').sha256(session.encode()).hexdigest()[:32]
    cwd=event.get('cwd') or event.get('workspaceRoot')
    if cwd: os.chdir(cwd)
    server=runpy.run_path(str(pack/'mcp/pack_server.py'))
    backend=server['Backend']()
    kind=event.get('hookEventName') or os.environ.get('GROK_HOOK_EVENT')
    failed=kind=='StopFailure'
    done=kind in {'Stop','StopFailure','SessionEnd'}
    answer=event.get('lastAssistantMessage') or event.get('message')
    if not isinstance(answer,str) or not answer:
        answer='Grok '+str(kind)+('; last tool: '+str(event.get('toolName')) if event.get('toolName') else '')+'. No final text or check result was supplied by this event.'
    result=backend.request('/api/ui/harness-mods/session',{'harness':config['harness'],'session':os.environ['NEYVIA_PACK_SESSION'],'cwd':os.getcwd(),'operation':'report','state':'error' if failed else 'idle' if done else 'working','answer':answer[:20000]})
    if not result.get('ok'): raise ValueError(result.get('error','Neyvia report failed'))
    return 0


if __name__=='__main__':
    try: raise SystemExit(main())
    except (ValueError,OSError) as exc:
        print('Neyvia report unavailable: '+str(exc),file=sys.stderr)
        raise SystemExit(1)
