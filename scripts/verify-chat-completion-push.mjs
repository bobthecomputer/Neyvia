import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {resolveNeyviaPython} from './resolve-neyvia-python.mjs';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const result=spawnSync(resolveNeyviaPython(root).python,['-c',`
import json, tempfile, time, types, sys
from pathlib import Path
from grant_agent import delivery_receipt as d
calls=[]
def transport(**kwargs):
    calls.append(kwargs)
sys.modules['pywebpush']=types.SimpleNamespace(webpush=transport,WebPushException=Exception)
sys.modules['py_vapid']=types.SimpleNamespace(Vapid=None)
d._web_push_public_key=lambda root,**kwargs:'test-public'
d._web_push_private_key=lambda root,**kwargs:'test-private'
d._web_push_dependency_available=lambda:True
with tempfile.TemporaryDirectory(prefix='neyvia-push-check-') as folder:
    root=Path(folder)
    sub={'endpoint':'https://push.example.invalid/test','keys':{'auth':'test','p256dh':'test'}}
    d.record_web_push_subscription(root,subscription=sub)
    d.record_web_push_subscription(root,subscription=sub)
    assert len(d.load_web_push_subscriptions(root))==1
    from grant_agent.neyvia_notify import notifier
    def settled(count):
        until=time.monotonic()+20
        while time.monotonic()<until:
            rows=notifier(root).feed(0)['events']
            if len(rows)==count and all(row.get('delivery') and row['delivery']['status'] not in {'pending','sending'} for row in rows): return rows
            time.sleep(.05)
        raise AssertionError(rows)
    # A finished answer is a line in the bell, once, with a link to its chat; it does not ring the phone.
    first=d.send_chat_completion_web_push(root,turn_id='turn-1',session_id='chat-1')
    assert first['status']=='queued' and first['event']['interrupt'] is False
    assert 'chatSessionId=chat-1' in first['event']['href'] and 'surface=agent' in first['event']['href']
    assert d.send_chat_completion_web_push(root,turn_id='turn-1',session_id='chat-1')=={'status':'not_applicable','event':None}
    assert settled(1)[0]['delivery']=={'status':'skipped','reason':'progress_in_bell'} and calls==[]
    assert d.send_chat_completion_web_push(root,turn_id='cancelled',status='cancelled')['status']=='not_applicable'
    assert d.send_chat_completion_web_push(root,turn_id='')['status']=='not_applicable'
    # An answer that stopped does ring it: once, with the same link.
    stopped=d.send_chat_completion_web_push(root,turn_id='turn-2',session_id='chat-1',status='failed')
    assert stopped['event']['interrupt'] is True and settled(2)[1]['delivery']['status']=='sent' and len(calls)==1
    d.send_chat_completion_web_push(root,turn_id='turn-2',session_id='chat-1',status='failed'); notifier(root).deliver(stopped['event'])
    assert len(calls)==1
    payload=json.loads(calls[0]['data'])
    assert 'chatSessionId=chat-1' in payload['url'] and 'surface=agent' in payload['url']
    assert calls[0]['timeout']==2
    d.record_web_push_subscription(root,subscription=sub,status='unsubscribed')
    assert d.load_web_push_subscriptions(root)==[]
    d.send_chat_completion_web_push(root,turn_id='turn-3',status='failed')
    assert settled(3)[2]['delivery']['status']=='skipped' and len(calls)==1
    print(json.dumps({'ok':True,'transport':'offline test double','deduplicated':True,'unsubscribeHonored':True,'bellOnlyWhenFinished':True,'failureRingsOnce':True,'deepLink':True,'cancelledSkipped':True}))
`],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')},encoding:'utf8',timeout:30000});
assert.equal(result.status,0,result.stderr||String(result.error));
console.log(result.stdout.trim());
