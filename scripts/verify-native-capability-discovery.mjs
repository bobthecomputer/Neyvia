import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {resolveNeyviaPython} from './resolve-neyvia-python.mjs';

const root = mkdtempSync(path.join(tmpdir(), 'neyvia-native-capability-'));
try {
  const result = spawnSync(resolveNeyviaPython().python, ['-c', String.raw`
import asyncio,json,os,sys
from pathlib import Path
from agents import RunConfig, RunContextWrapper
from grant_agent.neyvia_agent import NeyviaAgentConfig, build_neyvia_agent, door_tools
from grant_agent.neyvia_mcp_stdio import CompactNeyviaMCPServer
from grant_agent.native_access import access_context

root=Path(sys.argv[1]).resolve()
custom='  operator prompt bytes stay authored\r\nSecond line.  '
def build(mode, suffix):
 config=NeyviaAgentConfig(root=root,session_id='capability-'+suffix,permission_mode=mode,enable_specialists=False)
 return build_neyvia_agent(config,provider=None,instructions=custom)[0]

full=build('full-access','full')
readonly=build('read-only','readonly')
def tool(agent,name):
 return next(item for item in agent.tools if getattr(item,'name','')==name)
names=lambda agent:[getattr(item,'name','') for item in agent.tools]
def invoke(agent,name,arguments):
 ctx=RunContextWrapper(None);ctx.tool_name=name;ctx.run_config=RunConfig(tracing_disabled=True)
 output=asyncio.run(tool(agent,name).on_invoke_tool(ctx,json.dumps(arguments)))
 return json.loads(output) if isinstance(output,str) and output[:1]=='{' else output
def command(text,**extra):
 return {'command':"print('"+text+"')",'shell':'python','cwd':str(root),'timeoutMs':60000,'maxOutputChars':2000,**extra}
def exact(agent,text,action):
 return invoke(agent,'neyvia_native_call',{'tool_id':'terminal.exec','arguments_json':json.dumps(command(text)),'action_id':action})
facts={mode:invoke(agent,'neyvia_access_context',{}) for mode,agent in (('full',full),('readonly',readonly))}
described=invoke(full,'neyvia_tools_describe',{'tool_id':'terminal.exec'})
checks={
 'doorsAndExactCallAtStart': all(set(door_tools())|{'neyvia_native_call','neyvia_tools_search','neyvia_tools_describe','neyvia_access_context'}<=set(names(agent)) for agent in (full,readonly)),
 'terminalSchemaOnRequestNotAtStart': 'neyvia_terminal_exec' not in names(full) and all(key in str(described) for key in ('command','shell','cwd','timeoutMs','maxOutputChars')),
 'accessFactsNameModeAndWorkspace': all(token in json.dumps(facts['full']) for token in ('full-access',json.dumps(str(root))[1:-1])),
 'accessFactsSeparateAvailabilityAndPermission': facts['readonly']['capabilities']['commandExecutionPermitted'] is False and facts['readonly']['capabilities']['pythonAvailable'] is True and facts['full']['capabilities']['commandExecutionPermitted'] is True,
 # The operator's own text comes first, unchanged; Neyvia's checklist and manual notes follow it.
 'customPromptPreserved': all(agent.instructions.startswith(custom.rstrip()+'\n\n') for agent in (full,readonly)),
}
output=exact(full,'NEYVIA_TERMINAL_EXEC_OK','native-capability-echo')
checks['sdkExactCallRunsBenignCommand']=bool(output.get('ok')) and 'NEYVIA_TERMINAL_EXEC_OK' in json.dumps(output)
door=invoke(full,'run',command('NEYVIA_DOOR_OK'))
checks['sdkDoorRunsBenignCommand']=bool(door.get('ok')) and 'NEYVIA_DOOR_OK' in json.dumps(door)
denied=exact(readonly,'SHOULD_NOT_RUN','native-capability-denied');denied_door=invoke(readonly,'run',command('SHOULD_NOT_RUN'))
checks['sdkReadOnlyIsRefusedOnBothRoutes']=all(row.get('status')=='approval_required' and not row.get('ok') for row in (denied,denied_door))

def mcp(mode,suffix):
 return CompactNeyviaMCPServer(root,permission_mode=mode,session_id='mcp-'+suffix)
full_mcp=mcp('full-access','full')
ro_mcp=mcp('read-only','readonly')
full_environment=full_mcp._gateway().call_native('runtime.environment',{})
ro_environment=ro_mcp._gateway().call_native('runtime.environment',{})
full_access=access_context('full-access',environment=full_environment,granted_tools=full_mcp.native_mutation_tools,mutations_allowed=True)
ro_access=access_context('read-only',environment=ro_environment,granted_tools=ro_mcp.native_mutation_tools,mutations_allowed=False)
ro_route=next(row for row in ro_access['toolRoutes'] if row.get('toolId')=='terminal.exec')
checks['accessContextSeparatesRuntimeFromPermission']=full_access['effectiveAccess']['localCommandExecution'] and ro_access['capabilities']['commandExecutionPermitted'] is False and ro_access['capabilities']['pythonCommands'] is False and ro_access['capabilities']['pythonAvailable'] is True and ro_route['available'] is False and ro_route['runtimeAvailable'] is True and ro_route['executionPermitted'] is False
def listed(server):
 return server.handle({'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}})['result']['tools']
full_tools=listed(full_mcp);ro_tools=listed(ro_mcp)
checks['mcpStartsWithDoorsNotTheShell']=all('neyvia.run' in [x['name'] for x in rows] and 'neyvia.terminal.exec' not in [x['name'] for x in rows] for rows in (full_tools,ro_tools))
# The shell itself is listed only for a Codex chat that was given it, and only with the grant.
os.environ['NEYVIA_CODEX_SHELL']='prefer'
checks['mcpShellListedOnlyWithTheGrant']='neyvia.terminal.exec' in [x['name'] for x in listed(full_mcp)] and 'neyvia.terminal.exec' not in [x['name'] for x in listed(ro_mcp)]
del os.environ['NEYVIA_CODEX_SHELL']
full_call=full_mcp.handle({'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'neyvia.terminal.exec','arguments':{'command':"print('NEYVIA_MCP_ECHO_OK')",'shell':'python','cwd':str(root),'timeoutMs':10000,'maxOutputChars':2000,'actionId':'mcp-capability-echo'}}})
ro_call=ro_mcp.handle({'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'neyvia.terminal.exec','arguments':{'command':"print('SHOULD_NOT_RUN')",'shell':'python','cwd':str(root),'timeoutMs':10000,'maxOutputChars':2000,'actionId':'mcp-capability-denied'}}})
checks['mcpWrapperRunsBenignCommand']='NEYVIA_MCP_ECHO_OK' in json.dumps(full_call)
checks['mcpWrapperPreservesReadOnlyDenial']='approval_required' in json.dumps(ro_call)
print(json.dumps({'checks':checks,'sdkExecution':output,'denial':denied,'mcpExecution':full_call,'mcpDenial':ro_call}))
`, root], {env: {...process.env, PYTHONPATH: path.resolve('src')}, encoding: 'utf8', timeout: 60000});
  assert.equal(result.status, 0, result.stderr || result.error?.message || result.stdout);
  const report = JSON.parse(result.stdout);
  for (const [name, passed] of Object.entries(report.checks)) assert.equal(passed, true, name);
  console.log(JSON.stringify({status: 'verified', checks: report.checks, boundary: 'Production SDK and MCP wrappers with disposable workspace receipts; benign local Python commands only; no provider calls.'}));
} finally {
  if (path.dirname(path.resolve(root)) === path.resolve(tmpdir()) && path.basename(root).startsWith('neyvia-native-capability-')) rmSync(root, {recursive: true, force: true});
}
