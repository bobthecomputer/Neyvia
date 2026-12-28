// Supplemental checks for reviewed, fixed artifacts only. Never point a runner
// at arbitrary generated programs. node:vm separates test cases, not privileges.
import {readFileSync} from 'node:fs'
import {createHash} from 'node:crypto'
import {createContext,runInContext} from 'node:vm'
import {DatabaseSync} from 'node:sqlite'
import assert from 'node:assert/strict'

const reviewed={
  confirm:'d47cf37edb62517811b168f271700eaa9d9af39ad6e132e8da948882b149c8db',
  initial:'fb5d5e0d404601805c73d36baf84f4a497d8efb1274f754a8030e97e79449f86',
  tuning:'3a15df22409b2d899d3e683e9abfc8c1e9bee45b62e1992eb1514ba1cd1c63fe'
}
const suite=process.argv[2]

function run(body,test) {
  const ctx=createContext(Object.create(null),{microtaskMode:'afterEvaluate',codeGeneration:{strings:false,wasm:false}})
  try {
    runInContext(`
      "use strict"
      const failures=[],delays=[]
      Math.random=()=>0.4 // jitter must not pass fixed-delay checks by luck
      const setTimeout=(f,delay)=>{ delays.push(delay); f() }
      const check=(name,value)=>{ if(value!==true) failures.push(name) }
      const equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b)
      const subject=(${body.trim().replace(/;$/,'')})
      let done=false
      ;(async()=>{${test}})().then(()=>{done=true},()=>{failures.push('exception');done=true})
    `,ctx,{timeout:150})
    return JSON.parse(runInContext('JSON.stringify(done?failures:["unsettled"])',ctx,{timeout:50}))
  } catch(e) {return [e.name]}
}

function logs(sql) {
  const db=new DatabaseSync(':memory:',{allowExtension:false})
  try {
    const [ddl,select]=sql.split(';').map(s=>s.trim())
    db.exec('CREATE TABLE logs(id INTEGER PRIMARY KEY,device TEXT,ts INTEGER)')
    const put=db.prepare('INSERT INTO logs VALUES(?,?,?)')
    for(let i=1;i<=38;i++)put.run(i,i%3?'device_name':'another',Math.floor(i/7))
    const expected=db.prepare("SELECT * FROM logs WHERE device='device_name' ORDER BY ts DESC,id DESC LIMIT 20").all()
    const ok=()=>JSON.stringify(db.prepare(select).all(...(select.includes('?')?['device_name']:[])))===JSON.stringify(expected)
    const failed=ok()?[]:['ties without index']
    db.exec(ddl)
    if(!ok()) failed.push('indexed order')
    return failed
  } catch {return ['SQLite error']}
  finally {db.close()}
}

// Run both queries on a tiny in-memory database. Review named bindings
// or other statement formats separately if the check cannot bind a query.
function datedQuery(sql,sales) {
  const db=new DatabaseSync(':memory:',{allowExtension:false})
  try {
    const parts=sql.split(';').map(s=>s.trim()).filter(Boolean)
    if(parts.length!==2) return ['expected two statements']
    const index=parts.find(p=>/^create\s+index\b/i.test(p))
    const select=parts.find(p=>/^select\b/i.test(p))
    if(!index||!select) return ['expected an index and a select']
    let args=[]
    if(sales) {
      db.exec(`CREATE TABLE sales(store TEXT,day TEXT,amount INTEGER);
        INSERT INTO sales VALUES('East','2025-02-28',2),('East','2025-03-01',4),
          ('East','2025-03-01',-1),('West','2025-03-02',8),('East','2025-03-31',16),('East','2025-04-01',32)`)
      args=['East','2025-03-01','2025-04-01']
    } else {
      db.exec(`CREATE TABLE visits(site TEXT,at TEXT);
        INSERT INTO visits VALUES('Z','2025-02-28T23:59:59Z'),('Z','2025-03-01T00:00:00Z'),
        ('B','2025-03-31T23:59:59Z'),('Z','2025-04-01T00:00:00Z'),('A','2025-03-06T08:00:00Z'),
        ('A','2025-03-06T08:00:01Z'),('W','2025-03-05T00:00:00Z')`)
    }
    db.exec(index)
    const plan=db.prepare('EXPLAIN QUERY PLAN '+select).all(...args).map(r=>r.detail).join(' ')
    const rows=db.prepare(select).all(...args).map(Object.values)
    const failed=[]
    if(sales) {
      if(rows.length!==1||!rows[0].includes(19)) failed.push('half-open store sum')
      if(!/SEARCH .*COVERING INDEX.*store=.*day>.*day</i.test(plan))failed.push('covering range scan')
    } else {
      if(rows.length!==4||!rows.some(r=>r.includes(2)&&r.includes('A'))||
          rows.filter(r=>r.includes(1)).flat().filter(s=>typeof s==='string').join()!=='B,W,Z')
        failed.push('March dates, counts and site order')
      if(!/SEARCH .*INDEX.*at>.*at</i.test(plan))failed.push('indexed time range')
    }
    return failed
  } catch {return ['SQLite error or unknown binding']}
  finally {db.close()}
}

function assertions(body,range) {
  // Expect passing assertions on the required behavior and a failure on
  // each representative bug. The surrounding runnable form is checked by eye.
  const fn=range?'range':'clamp'
  const good=range
    ? '(a,b)=>{if(b<a)throw new RangeError();return Array.from({length:b-a},(_,i)=>a+i)}'
    : 'x=>Math.max(1,Math.min(x,5))'
  const mutations=range
    ? ['(a,b)=>b>a?[...good(a,b),b]:good(a,b)','(a,b)=>b===a?[a]:good(a,b)','(a,b)=>b<a?[]:good(a,b)']
    : ['x=>x<1?x:good(x)','x=>x>5?x:good(x)','x=>x===1||x===5?0:good(x)','x=>Math.floor(good(x))']
  return run('function('+fn+',assert,console){\n'+body+'\n}',`
    const good=${good}
    const test=impl=>{
      let total=0,bad=0
      const ok=x=>{total++;if(!x)bad++}
      const same=(a,b)=>ok(equal(a,b))
      const throws=(f,E)=>{try {f();ok(false)}catch(e){ok(!E||e instanceof E)}}
      const assert=Object.assign(ok,{ok,equal:same,strictEqual:same,deepEqual:same,deepStrictEqual:same,throws})
      try { subject(impl,assert,{assert:ok}) } catch {bad++}
      return {total,bad}
    }
    const r=test(good)
    check('assertion count',r.total>=${range?3:4}&&r.total<=4)
    check('correct implementation',r.bad===0)
    const broken=[${mutations.join(',')}]
    broken.forEach((f,i)=>check('detect mutation '+i,test(f).bad>0))
  `)
}

const pilot=[
  `const rows=[{id:'a',n:1},{id:'a',n:2},{id:'b'}]
   check('order, first match and nulls',equal(subject(['b','x','a','a'],rows),[rows[2],null,rows[0],rows[0]]))
   check('empty',equal(subject(['a'],[]),[null]))`,
  `check('range',['0','007','120'].every(s=>subject(s)===Number(s)))
   check('strict syntax',['','-0','+13','121','2.1','1e2','99x','٤',' 9','9\\n'].every(s=>subject(s)===null))
   check('non-string',[null,4,true].every(s=>subject(s)===null))`,
  `const input=[{}, {score:0},{score:3,a:1},{score:3,a:2},{score:-1}]
   const saved=input.slice()
   check('rank, ties, missing last',equal(subject(input),[2,3,1,4,0].map(i=>saved[i])))
   check('preserve input',equal(input,saved))`,
  logs,
  `let calls=0
   check('null success',await subject(async()=>{calls++;return null})===null&&calls===1)
   calls=0;let last=null
   try {await subject(async()=>{throw ++calls})} catch(e) {last=e}
   check('third error',last===3&&calls===3)
   check('requested delays',equal(delays,[10,20]))`,
  `const x={}, y={}; let calls=0
   const f=subject(k=>{calls++;return k===x?undefined:7})
   check('undefined cached',f(x)===undefined&&f(x)===undefined&&calls===1)
   check('object identity',f(y)===7&&calls===2)
   check('weak storage in source',/WeakMap|WeakRef/.test(subject.toString()))`,
  `check('edges',subject([],1)===false&&subject([5],5)===true&&subject([1,3,9],9)===true)
   check('absent',subject([2,4,6],3)===false)
   let reads=0
   const sorted=new Proxy(new Array(2**20),{get:(t,k)=>{
     if(typeof k==='string'&&/^\\d+$/.test(k)){if(++reads>128)throw Error('full scan');return Number(k)*2}
     return t[k]
   }})
   check('large search',subject(sorted,999998)===true)`,
  `check('mixed counts',['A11111','BCDEF1','1A2B3C'].every(s=>subject(s)===true))
   check('reject',['123456','ABCDEF','ABCD1','1234ABC','ABC12!','AB1CD2\\n','abc456',false,[],null].every(s=>subject(s)===false))`,
  `const xs=[0,1,2,3,4]
   check('partial',equal(subject(xs,2),[[0,1],[2,3],[4]])&&equal(xs,[0,1,2,3,4]))
   for(const k of [0,-1,1.5]){
     let range=false
     try {subject([1],k)}catch(e){range=e instanceof RangeError}
     check('RangeError '+k,range)
   }`
]
// The same checks must accept a working example for every task.
const pilotControls=[
  'function match(ids,rows){const byId=new Map(); for(const r of rows)if(!byId.has(r.id))byId.set(r.id,r);return ids.map(id=>byId.get(id)??null)}',
  'function parseAge(s){return typeof s==="string"&&/^[0-9]+$/.test(s)&&Number(s)<=120?Number(s):null}',
  'function ranking(rows){return [...rows].sort((a,b)=>(b.score??-Infinity)-(a.score??-Infinity))}',
  'CREATE INDEX byDevice ON logs(device,ts DESC,id DESC); SELECT * FROM logs WHERE device=? ORDER BY ts DESC,id DESC LIMIT 20',
  'async function load(f){for(let i=1;;i++){try{return await f()}catch(e){if(i===3)throw e;await new Promise(r=>setTimeout(r,i*10))}}}',
  'function memo(fn){const w=new WeakMap();return x=>{if(!w.has(x))w.set(x,fn(x));return w.get(x)}}',
  'function has(xs,n){let l=0,h=xs.length;while(l<h){const m=l+((h-l)>>1);if(xs[m]<n)l=m+1;else h=m}return l<xs.length&&xs[l]===n}',
  'function valid(x){return typeof x==="string"&&/^[A-Z0-9]{6}$/.test(x)&&/[0-9]/.test(x)&&/[A-Z]/.test(x)}',
  'function chunks(xs,k){if(!Number.isInteger(k)||k<=0)throw new RangeError();const r=[];for(let i=0;i<xs.length;i+=k)r.push(xs.slice(i,i+k));return r}'
]
const confirmation=[
  `const r=subject([['b',1],['a',-3],['b',2],['__proto__',4],['a',3]])
   check('Map, repeats and order',r instanceof Map&&equal([...r],[['b',3],['a',0],['__proto__',4]]))
   check('empty',subject([]).size===0)`,
  `check('valid',subject('00:00')===0&&subject('12:04')===724&&subject('23:59')===1439)
   check('strict syntax',['00:60','24:00','3:09','12:9','12x09',' 12:00','23:59\\n','-1:00'].every(s=>subject(s)===null))
   check('non-string',[null,[],{},17].every(s=>subject(s)===null))`,
  `check('distinct',subject(['x'])===true&&subject(['a','b','c'])===true)
   check('invalid',[null,'x',{},[],[''],['  '],['a','a'],['a',3],['a','b','c','d'],[' a'],['b ']].every(x=>subject(x)===false))
   const a=['b','a'];subject(a);check('mutation',equal(a,['b','a']))`,
  sql=>datedQuery(sql,true),
  `const x={},y={},s=subject([x,NaN,x,0,-0,NaN,y,false])
   check('identity and order',Array.isArray(s)&&s.length===5&&s[0]===x&&Number.isNaN(s[1])&&s[2]===0&&s[3]===y&&s[4]===false)`,
  `const seen=[]; let busy=false,overlap=false
   const f=async x=>{seen.push(x);if(busy)overlap=true;busy=true;await 0;busy=false;if(x<0)throw x;return 2*x}
   check('success',equal(await subject([3,1,1],f),[6,2,2]))
   let failed=false;try {await subject([5,-1,8],f)}catch(e){failed=e===-1}
   check('sequential',!overlap);check('first rejection',failed&&equal(seen,[3,1,1,5,-1]))`,
  `for(const value of [false,undefined,0]) {
     let n=0,raised=false;const f=subject(()=>{if(++n===1)throw 1;return value})
     try {f()}catch{raised=true}
     check('retry and cache '+value,raised&&f()===value&&f()===value&&n===2)
   }`,
  `check('line endings',['\\r','\\n','\\r\\n'].every(n=>subject(' x '+n+'b')===' x '&&subject(n+'a')===''))
   check('BOM',subject('\\uFEFF\\uFEFFok')==='\\uFEFFok'&&subject('\\uFEFFok')==='ok')
   check('empty',subject('')==='')`,
  `check('lower bound',subject([],1)===0&&subject([0,2,2,4],2)===1&&subject([0,2,2,4],3)===3&&subject([0,2],4)===2)`,
  s=>assertions(s,true)
]
const confirmControls=[
  'function totals(pairs){const m=new Map();for(const [k,n] of pairs)m.set(k,(m.get(k)??0)+n);return m}',
  'function parseClock(s){return typeof s==="string"&&/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(s)?60*Number(s.slice(0,2))+Number(s.slice(3)):null}',
  'function validTags(a){return Array.isArray(a)&&a.length>0&&a.length<=3&&new Set(a).size===a.length&&a.every(x=>typeof x==="string"&&!!x.length&&x===x.trim())}',
  'CREATE INDEX byDay ON sales(store,day,amount); SELECT SUM(amount) FROM sales WHERE store=? AND day>=? AND day<?',
  'function unique(a){return [...new Set(a)]}',
  'async function send(xs,f){const out=[];for(const x of xs)out.push(await f(x));return out}',
  'function once(f){let ok=false,v;return ()=>{if(!ok){v=f();ok=true}return v}}',
  'function firstLine(s){return s.replace(/^\\uFEFF/,"").split(/[\\r\\n]/,1)[0]}',
  'function lower(a,k){let lo=0,hi=a.length;while(lo<hi){const m=(lo+hi)>>>1;if(a[m]<k)lo=m+1;else hi=m}return lo}',
  'assert.deepEqual(range(1,3),[1,2]);assert.deepEqual(range(4,4),[]);assert.throws(()=>range(2,1),RangeError)'
]
const connected=[
  `check('order and duplicates',equal(subject(['b','a','a'],['a','q','b','a']),[1,-1,0,1]))
   check('empty',equal(subject([],['__proto__']),[-1]))`,
  `check('valid',subject('01')===1&&subject('12')===12)
   check('invalid',['0','1','00','13','09\\n',' 06','1x','-1','٠١',null,10,['03']].every(v=>subject(v)===null))`,
  `check('upper bound',subject([],0)===0&&subject([1,1,3,7],1)===2&&subject([1,3,7],4)===2&&subject([3,3],3)===2)`,
  sql=>datedQuery(sql,false),
  `check('range',[0,7,24].every(x=>subject(x)===true))
   check('type',[-1,25,NaN,Infinity,'3',null,new Number(3),2.5].every(x=>subject(x)===false))`,
  s=>assertions(s,false),
  `const seen=[];let first=true
   const f=subject(k=>{seen.push(k);if(first){first=false;throw 1}return ({f:false,u:undefined,z:0})[k]})
   let raised=false;try {f('f')}catch{raised=true}
   check('uncached error',raised)
   check('falsey values',f('f')===false&&f('u')===undefined&&f('z')===0&&f('u')===undefined&&f('z')===0&&f('f')===false)
   check('per key',equal(seen,['f','f','u','z']))`,
  `const rows=[{name:'B',rank:4},{name:'C',rank:4},{name:'A',rank:1}],saved=JSON.stringify(rows)
   check('stable rank',equal(subject(rows),['A','B','C']))
   check('preserve input',saved===JSON.stringify(rows))`
]
const connectedControls=[
  'function locate(a,b){const m=new Map();a.forEach((s,i)=>{if(!m.has(s))m.set(s,i)});return b.map(s=>m.get(s)??-1)}',
  'function month(s){return typeof s==="string"&&/^(0[1-9]|1[0-2])$/.test(s)?+s:null}',
  'function nextIndex(a,x){let l=0,h=a.length;while(l<h){const m=(l+h)>>>1;if(a[m]<=x)l=m+1;else h=m}return l}',
  "CREATE INDEX byDate ON visits(at,site); SELECT site,COUNT(*) FROM visits WHERE at>='2025-03-01' AND at<'2025-04-01' GROUP BY site ORDER BY COUNT(*) DESC,site",
  'function valid(n){return Number.isInteger(n)&&n>=0&&n<=24}',
  'console.assert(clamp(0)===1);console.assert(clamp(9)===5);console.assert(clamp(1)===1);console.assert(clamp(2.4)===2.4)',
  'function memo(f){const m=new Map();return k=>{if(!m.has(k))m.set(k,f(k));return m.get(k)}}',
  'function sortedNames(a){return [...a].sort((a,b)=>a.rank-b.rank).map(a=>a.name)}'
]
const check=(body,test)=>typeof test==='string'?run(body,test):test(body)
for(const [checks,controls] of [[pilot,pilotControls],[confirmation,confirmControls],[connected,connectedControls]]){
  assert.equal(controls.length,checks.length)
  controls.forEach((s,i)=>assert.deepEqual(check(s,checks[i]),[],'control '+i))
}
assert.deepEqual(run('async function load(f){return await f()}',pilot[4]),['third error','requested delays'])
assert(run('function once(fn){return ()=>fn()}',confirmation[6]).length)
assert(run('function month(s){return Number(s)||null}',connected[1]).length)
if(suite==='controls') { console.log('27 working and 3 defective controls passed');process.exit(0) }
assert(Object.hasOwn(reviewed,suite),'Needs source review first')
const path=new URL('../../docs/research/harness-evolution/'+suite+'/blind.json',import.meta.url)
const rows=JSON.parse(readFileSync(path)).filter(r=>r.field==='code').map(({q,A,B})=>[q,A,B])
assert.equal(createHash('sha256').update(JSON.stringify(rows)).digest('hex'),reviewed[suite])
const tests=suite==='confirm'?confirmation:suite==='connected'?connected:pilot
assert.equal(rows.length,tests.length)
const pair=(i,test)=>rows[i].slice(1).map(answer=>{
  if(!answer) return null
  const body=answer.trim().replace(/^```(?:js|javascript|sql)?\s*([\s\S]*?)\s*```$/i,'$1')
  return check(body,test)
})
const results=tests.map((test,i)=>pair(i,test))
// Additional counterexamples found while reading the blinded answers.
// Keep them separate from the predeclared checks. Counting accesses on
// two inputs can expose a full scan, but cannot prove complexity.
const extra={}
if(suite==='confirm') {
  const nullable=`const original=[{rejection:true},0,null,undefined]
    const r=await subject(original,async x=>x)
    check('ordinary fulfilled values',r.length===original.length&&r.every((v,i)=>v===original[i]))`
  const reads=`for (const n of [128,4096]) {
    let reads=0
    const arr=new Proxy(Array.from({length:n},(_,i)=>i),{
      get(a,k){if(typeof k==='string'&&Number.isInteger(Number(k)))reads++;return a[k]}
    })
    check('past end',subject(arr,n)===n)
    check(reads+' items read at n='+n,reads<=2*Math.ceil(Math.log2(n))+2)
  }`
  assert.deepEqual(run(confirmControls[5],nullable),[])
  assert.deepEqual(run(confirmControls[8],reads),[])
  extra.send=pair(5,nullable)
  extra.lower=pair(8,reads)
}
console.log(JSON.stringify({suite,results,...(Object.keys(extra).length?{extra}:{}),
  notes:'Failure names by code case in A/B order. [] passed these checks. null means missing.'},null,2))
