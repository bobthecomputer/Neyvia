"""Small allowlist for both JSON-RPC paths. No raw streams, account or reasoning logs."""
import hashlib, json, time, re
from pathlib import Path

def safe(text,n=400):
    text=str(text or '')
    if re.search(r'(?i)bearer |api[_-]?key|auth\.json|password|access.token|sk-[A-Za-z0-9]{10}',text):
        return '[omitted]'
    return re.sub(r'/private/var/folders/[^\s"\']+/project','PROJECT',text)[:n]

def record(path,event):
    m=event.get('method','')
    p=event.get('params') or {}
    d={'at':round(time.time(),3),'event':m}
    if m in ('thread/start','thread/resume','turn/start'):
        d.update(model=p.get('model'),effort=p.get('effort'),sandbox=p.get('sandbox'),
                 compact=(p.get('config') or {}).get('model_auto_compact_token_limit'))
    elif m=='thread/tokenUsage/updated':
        u=p.get('tokenUsage') or {}
        d.update(thread=p.get('threadId'),total=u.get('total'),last=u.get('last'),window=u.get('modelContextWindow'))
    elif m in ('turn/started','turn/completed','turn/failed'):
        turn=p.get('turn') or {}
        d.update(thread=p.get('threadId'),turn=turn.get('id'),status=turn.get('status'))
        if turn.get('error'): d['error']=safe(turn['error'].get('message'))
    elif m=='item/completed':
        i=p.get('item') or {}
        t=i.get('type')
        d.update(type=t,status=i.get('status'),id=i.get('id'))
        if t=='agentMessage':
            d.update(phase=i.get('phase'),text=safe(i.get('text'),8000))
        elif t in ('commandExecution','mcpToolCall','dynamicToolCall','fileChange'):
            args=i.get('arguments') or {}
            result=i.get('result') or {}
            if not isinstance(args,dict):args={}
            cmd=i.get('command') or args.get('command') or args.get('lines') or args.get('code')
            output=i.get('aggregatedOutput') or i.get('error') or result
            d.update(tool=i.get('tool'),command=safe(cmd,2000),exit=i.get('exitCode'),
                     output=safe(output,500),digest=hashlib.sha256(str(output).encode()).hexdigest())
        elif t!='contextCompaction':return
    elif m=='mcpServer/startupStatus/updated' and p.get('name')=='neyvia':
        d.update(status=p.get('status'))
    elif m=='error':
        d.update(error=safe((p.get('error') or {}).get('message')),retry=p.get('willRetry'))
    elif m not in ('thread/compacted','model/rerouted'):return
    with Path(path).open('a') as f: print(json.dumps(d,ensure_ascii=True),file=f)
