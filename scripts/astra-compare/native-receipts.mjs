import {execFileSync} from 'node:child_process'
import {join,resolve} from 'node:path'
import {readFileSync as read, writeFileSync as write, readdirSync} from 'node:fs'
import assert from 'node:assert/strict'
const out=resolve(import.meta.dirname,'../../proof/astra-compare')
const data={}
for(const f of readdirSync(join(out,'runs')).filter(f=>f.endsWith('.json'))){
 const r=JSON.parse(read(join(out,'runs',f)))
 if(r.side!=='N')continue
 const file=join(process.env.WORK,r.key,'state','.agent_control','connected_chats.sqlite3')
 const sql=`select state,
 json_extract(data,'$.runId') as run,
 json_extract(data,'$.effort') as effort,
 json_extract(data,'$.model') as model,
 json_extract(data,'$.permissionMode') as permission,
 json_extract(data,'$.usage.totalTokens') as totalTokens,
 json_extract(data,'$.turnLoop.checkerSkipped') as skipped,
 json_extract(data,'$.turnLoop.checkerSeconds') as checkerSeconds,
 json_extract(data,'$.turnLoop.gateOverheadMs') as gateMs,
 json_extract(data,'$.turnLoop.sentBack') as sentBack,
 json_extract(data,'$.proof.verdict') as verdict,
 json_extract(data,'$.proof.line') as line,
 json_extract(data,'$.proof.notChecked') as missing
 from connected_session_runs order by rowid`
 const rows=JSON.parse(execFileSync('/usr/bin/sqlite3',['-json','file:'+file+'?immutable=1',sql]))
 assert.equal(rows.at(-1).run,r.terminal.runId)
 data[r.key]=rows
}
write(join(out,'broker.json'),JSON.stringify(data,null,2)+'\n')
