import test from 'node:test'
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {readFileSync} from 'node:fs'
import {inspectPages} from './pages.mjs'

test('original full-output digests show compaction boundaries in both live traces',()=>{
  for(const [key,expected] of [['04-context-C1',[3,6,8]],['05-context-N1',[3,6]]]){
    const trace=new URL('../../../proof/astra-compare/endurance/runs/'+key+'.jsonl',import.meta.url)
    const events=readFileSync(trace,'utf8').trim().split('\n').map(s=>JSON.parse(s))
    assert.deepEqual(inspectPages({id:'context'},events),{expected:8,full:[1,2,3,4,5,6,7,8],compactionsAfter:expected})
  }
})
test('a command or the final reading alone cannot demonstrate a full page',()=>{
  const meta={id:'pressure',deliveries:Array.from({length:11},(_,i)=>({events:['a','b'],payload:{batch:i+1}}))}
  const event=(text,exit=0)=>({type:'commandExecution',command:'node feed.mjs take 1',exit,
    digest:createHash('sha256').update(text).digest('hex')})
  const body='a\nb\n{"batch":1}\n'
  const events=[event(body.slice(4)),event(body,1),event(body),{event:'thread/compacted'},event(body)]
  assert.deepEqual(inspectPages(meta,events),{expected:11,full:[1,1],compactionsAfter:[1]})
})
