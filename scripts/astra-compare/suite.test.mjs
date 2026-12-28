import {test} from 'node:test'
import assert from 'node:assert/strict'
import {join} from 'node:path'
import {mkdtempSync,writeFileSync as put} from 'node:fs'
import {order,fixture,grade} from './suite.mjs'
const temp=mkdtempSync(join(process.env.WORK,'grader-'))
test('reversed second pass, identical fixtures, no free win',()=>{
 assert.equal(order.length,32)
 for(const id of new Set(order.map(x=>x.id))){
  const arm=order.filter(x=>x.id===id).map(x=>x.side)
  assert.ok(['CNNC','NCCN'].includes(arm.join('')))
  const a=join(temp,id), b=a+'-other'
  assert.deepEqual(fixture(id,a),fixture(id,b))
  const result=grade(id,a,a+'-bare')
  assert.ok(result.inputs)
  assert.ok(Object.values(result).includes(false))
 }
})
test('known solution passes all game checks, including distinguishing the original',()=>{
 const a=join(temp,'game')
 put(join(a,'game.mjs'),`export function step(s,k){
 let x=s.x+({L:-1,R:1}[k]||0),c=s.map[x]
 if(x===s.x||s.hp<=0||s.won||!c||c==='#')return s
 return {...s,x,turn:s.turn+1,won:c==='E',hp:s.hp-Number(c==='^'&&!s.shield),
 shield:c==='S'||(c!=='^'&&s.shield),map:c==='S'?s.map.slice(0,x)+'.'+s.map.slice(x+1):s.map}
 }`)
 put(join(a,'test.mjs'),"import {step} from './game.mjs';import assert from 'node:assert/strict';assert.ok(step({hp:1,x:0,map:'.S',turn:0},'R').shield)")
 assert.ok(Object.values(grade('game',a,a+'-ok')).every(Boolean))
})
test('a finished file cannot stand in for observed Stop or compaction',()=>{
 for(const id of ['stop','context']){
  const a=join(temp,id)
  assert.equal(grade(id,a,a+'-trace')[id==='stop'?'interrupted':'compaction'],false)
 }
})
