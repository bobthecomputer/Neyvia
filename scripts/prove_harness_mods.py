"""Capture real installed-pack MCP/command calls and native client config checks.

No model or paid provider is invoked. Requires the scratch Neyvia backend.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
from grant_agent import harness_mods as mods
from grant_agent.worker_wall import own_service


def protocol(pack, identity, project, backend):
    process=subprocess.Popen([sys.executable,str(pack/'mcp/pack_server.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,cwd=project,
        env={**os.environ,'NEYVIA_UI_BACKEND_URL':backend,'NEYVIA_MCP':'1','NEYVIA_HARNESS':identity,'NEYVIA_PACK_SESSION':'proof-'+identity+'-'+__import__('hashlib').sha256(str(project).encode()).hexdigest()[:10]})
    replies=queue.Queue()
    def read():
        for line in process.stdout: replies.put(json.loads(line))
    threading.Thread(target=read,daemon=True).start()
    records=[]
    def call(method,params):
        message={'jsonrpc':'2.0','id':len(records)+1,'method':method,'params':params}
        process.stdin.write(json.dumps(message)+'\n');process.stdin.flush()
        while True:
            row=replies.get(timeout=60)
            if row.get('id')==message['id']:break
        records.append({'request':message,'response':row})
        if 'error' in row or row.get('result',{}).get('isError'):raise ValueError(str(row)[:1200])
        return row['result']
    try:
        call('initialize',{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'neyvia-pack-proof','version':'1'}})
        tools=call('tools/list',{})['tools']
        if len(tools)<800:raise ValueError('Lost the reviewed tool catalog')
        call('tools/call',{'name':'pack_context','arguments':{'query':'Verify the installed pack context and CL checks'}})
        call('tools/call',{'name':'cl_describe','arguments':{'primer':True}})
        call('tools/call',{'name':'memory_list','arguments':{'limit':2}})
        call('tools/call',{'name':'pack_report','arguments':{'state':'idle','answer':f'Installed pack; listed {len(tools)} tools, read scoped context, the live CL primer and real project memory.'}})
        return records,{'harness':identity,'tools':len(tools),'context':True,'clPrimer':True,'memoryList':True,'report':True}
    finally:
        process.stdin.close()
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:process.kill();process.wait()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend',default='http://127.0.0.1:48500')
    parser.add_argument('--home',type=Path,default=Path('/tmp/n6-config-home'))
    parser.add_argument('--out',type=Path,default=REPO/'proof/n6-cloud/harness-mods')
    args=parser.parse_args();args.backend=own_service(args.backend)
    home=args.home.resolve();home.mkdir(parents=True,exist_ok=True)
    project=home/'project';project.mkdir(exist_ok=True)
    out=args.out;out.mkdir(parents=True,exist_ok=True)
    configs=out/'configs';configs.mkdir(exist_ok=True)
    summary=[];protocols=[]
    for identity in mods.specs():
        receipt=mods.install(identity,home=home,project=project,backend=args.backend)
        surface=mods.adapter(identity)
        item={'harness':identity,'transport':mods.capabilities(identity)['transport'],'files':len(receipt['files']),'docs':surface['docs'],'runtimeProof':'native built-in' if surface.get('native') else 'local proof required'}
        if surface.get('config'):
            path=(project if surface.get('project') else home)/surface['config']
            text=path.read_text();value=mods.config_value(text,surface['kind'],surface['key'])
            if value==mods.ABSENT:raise ValueError('Missing generated config: '+identity)
            target=configs/(identity+path.suffix);target.write_bytes(path.read_bytes())
            item.update(config=str(target.relative_to(out)),parsed=True)
        if identity=='codex':
            hook=home/'.codex/hooks.json'
            parsed=json.loads(hook.read_text())
            if not parsed['hooks']['UserPromptSubmit']:raise ValueError('Missing documented Codex prompt hook')
            (configs/'codex-hooks.json').write_bytes(hook.read_bytes());item['hookConfigParsed']=True
            event={'hook_event_name':'UserPromptSubmit','session_id':'protocol-codex-hook','cwd':str(project),'prompt':'Verify Neyvia context before this prompt'}
            result=subprocess.run([sys.executable,str(Path(receipt['pack'])/'mcp/codex_hook.py'),receipt['pack']],input=json.dumps(event),capture_output=True,text=True,timeout=30)
            observed=json.loads(result.stdout)
            if not observed['hookSpecificOutput']['additionalContext']:raise ValueError('Codex hook omitted context')
            (out/'codex-hook-protocol.json').write_text(json.dumps({'event':event,'output':observed,'exitCode':result.returncode,'scope':'Documented hook protocol; actual Codex hook trust was not bypassed'},indent=2)+'\n')
        if identity=='grok-build':
            hook=home/'.grok/hooks/neyvia.json'
            parsed=json.loads(hook.read_text())
            if not all(event in parsed['hooks'] for event in ('SessionStart','Stop','PostToolUse')): raise ValueError('Missing documented Grok hook events')
            (configs/'grok-build-hooks.json').write_bytes(hook.read_bytes());item['hookConfigParsed']=True
        if identity=='opencode':
            plugin=home/'.config/opencode/plugins/neyvia.ts'
            result=subprocess.run(['node','--experimental-strip-types','-e',"import(require('node:url').pathToFileURL(process.argv[1]).href).catch(error=>{console.error(error);process.exit(1)})",str(plugin)],capture_output=True,text=True,timeout=30)
            if result.returncode: raise ValueError(result.stderr)
            (configs/'opencode-plugin.ts').write_bytes(plugin.read_bytes());item['pluginSyntaxChecked']=True
        if identity=='cursor':
            rule=project/'.cursor/rules/neyvia.mdc'
            if not rule.read_text().startswith('---\ndescription:') or 'alwaysApply: true' not in rule.read_text():raise ValueError('Invalid Cursor rule frontmatter')
            (configs/'cursor-rule.mdc').write_bytes(rule.read_bytes());item['ruleFrontmatterChecked']=True
        if surface.get('bridge'):
            result=subprocess.run([sys.executable,str(Path(receipt['pack'])/'client.py'),'context','--query','Verify the installed command bridge'],cwd=project,
                env={**os.environ,'NEYVIA_PACK_SESSION':'proof-'+identity+'-'+__import__('hashlib').sha256(str(project).encode()).hexdigest()[:10]},capture_output=True,text=True,timeout=60)
            (out/(identity+'-command.json')).write_text(result.stdout)
            if result.returncode:raise ValueError(identity+': '+result.stderr+result.stdout[:800])
            item['commandBridgeCall']=True
        if identity in {'codex','opencode'}:
            records,facts=protocol(Path(receipt['pack']),identity,project,args.backend)
            (out/(identity+'-mcp.json')).write_text(json.dumps(records,indent=2)+'\n');protocols.append(facts)
            if identity=='codex':
                binary=shutil.which('codex');argv=['mcp','list','--json'];env={**os.environ,'CODEX_HOME':str(home/'.codex')}
            else:
                binary=shutil.which('opencode') or str(REPO/'node_modules/.bin/opencode');argv=['mcp','list']
                env={**os.environ,'OPENCODE_CONFIG':str(home/'.config/opencode/opencode.json'),'OPENCODE_CONFIG_DIR':str(home/'.config/opencode'),'XDG_CONFIG_HOME':str(home/'.config'),'XDG_DATA_HOME':str(home/'.local/share')}
            if binary and Path(binary).is_file():
                result=subprocess.run([binary,*argv],cwd=project,env=env,capture_output=True,text=True,timeout=60)
                (out/(identity+'-cli.'+('json' if identity=='codex' else 'txt'))).write_text(result.stdout)
                if result.returncode or (identity=='opencode' and 'connected' not in result.stdout):raise ValueError(identity+' config failed: '+result.stderr+result.stdout)
                item['runtimeProof']='native CLI configuration plus real MCP client list/calls'
            else:item['runtimeProof']='real MCP client list/calls; native CLI not installed'
        summary.append(item)
    (out/'config-validation.json').write_text(json.dumps(summary,indent=2)+'\n')
    (out/'protocol-summary.json').write_text(json.dumps(protocols,indent=2)+'\n')
    print(json.dumps({'ok':True,'harnesses':len(summary),'protocols':protocols,'commandBridges':sum(bool(r.get('commandBridgeCall')) for r in summary)}))
    return 0


if __name__=='__main__':raise SystemExit(main())
