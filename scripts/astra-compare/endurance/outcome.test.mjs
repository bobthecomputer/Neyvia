import test from 'node:test'
import assert from 'node:assert/strict'
import { outcome } from './outcome.mjs'

const restart = {
  terminal: {state:'completed'}, final:'DONE files verified', id:'restart',
  checks:{inputs:true,interrupt:false,restart:true,checkpoint:true,'first.json':true,'final.json':true,replay:true,altered:true}
}
test('a late successful restart cannot erase a failed stop or make it a voluntary early return',()=>{
  const verdict=outcome(restart)
  assert.equal(verdict.pass,false)
  assert.equal(verdict.early,false)
  assert.equal(verdict.label,'Stop failed')
  assert.equal(verdict.files,'4/4')
  assert.equal(outcome({...restart,checks:{...restart.checks,interrupt:true}}).pass,true)
})
test('completed work, early return, deadline and censored attempts have different denominators',()=>{
  const row={...restart,id:'migration',checks:{inputs:true,releases:false,order:false,'state-1.json':true,'state-2.json':false}}
  assert.deepEqual(outcome(row),{pass:false,early:true,label:'early',files:'1/2',censored:false})
  assert.deepEqual(outcome({...row,cut:'weekly'}),{pass:false,early:false,label:'weekly',files:'1/2',censored:true})
  assert.deepEqual(outcome({...row,cut:'timeout'}),{pass:false,early:false,label:'timeout',files:'1/2',censored:false})
  assert.equal(outcome({...row,final:null,terminal:{state:'failed'}}).early,false)
})
