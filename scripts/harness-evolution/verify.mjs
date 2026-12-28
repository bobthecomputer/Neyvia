// Node assertions on production JSON results in a disposable, offline workspace.
// Run from the repository root with PYTHON set to a project interpreter.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { delimiter, join, resolve } from 'node:path'
import { isTurnLoopSendBack } from '../../web/src/neyvia/next/nxTurnControl.js'

const root=mkdtempSync(join(tmpdir(),'neyvia-cl-evolution-'))
process.on('exit',()=>rmSync(root,{force:true,recursive:true}))
// Overlay only the changed Python modules. Use the same interpreter, untouched
// dependencies and disposable scope in both arms. Never check out the base.
if (process.argv.includes('--base')) {
  const base='8aab4bb89'
  const overlay=join(root,'base')
  const modules=['cue_memory','learn_after_run','meditation','meditation_tools','memory_capture','memory_intelligence',
    'memory_ladder','memory_recall','neyvia_memory_tools','prompt_amplifier','prompt_improver',
    'said_memory','task_briefing','turn_brief','turn_loop','version_loop']
  mkdirSync(join(overlay,'grant_agent'),{recursive:true})
  const put=(name,data)=>writeFileSync(join(overlay,'grant_agent',name+'.py'),data,{flag:'wx'})
  put('__init__','from pkgutil import extend_path\n__path__=extend_path(__path__,__name__)\n')
  for (const name of modules) put(name,execFileSync('git',['show',base+':src/grant_agent/'+name+'.py'],{timeout:10000}))
  process.env.BASELINE=[overlay,resolve('src')].join(delimiter)
}
const cases=JSON.parse(readFileSync(new URL('cases.json',import.meta.url)))
function product(code,data={},source='src') {
  const state=mkdtempSync(join(root,'state-'))
  const script=`import sys,json,os
from pathlib import Path
from grant_agent.cl.tokens import count_tokens,exact
root = Path(os.environ["NEYVIA_UI_STATE_ROOT"]).resolve()
payload = json.load(sys.stdin)
`+code
  return JSON.parse(execFileSync(process.env.PYTHON || 'python3',['-c',script],{
    env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:source,NEYVIA_TURN_CHECKER:'0',NEYVIA_PROVE_TURNS:'0',
      NEYVIA_UI_STATE_ROOT:state,TMPDIR:state,NEYVIA_MEMORY_MEANING:'0',
      // The one-line rewrite is off by default. The checks below cover it switched on, then the default.
      NEYVIA_PROMPT_IMPROVER:'line'},
    input:JSON.stringify(data),timeout:30000,encoding:'utf8'}))
}

if (process.env.SHOWN_DIR) {
  assert(process.env.BASELINE,'Include --base for the visible turn comparison')
  const ids=[0,5,9,10,19,21,28,33,36,39]
  const prompts=ids.map(i=>cases[i][1])
  const jobs=[process.env.BASELINE,'src'].flatMap((source,arm)=>{
    const notes=product(`from grant_agent.turn_brief import with_turn_brief
print(json.dumps([with_turn_brief(root,dict(app="codex"),q,q) for q in payload]))`,prompts,source)
    return ids.map((i,j)=>({id:i+(arm?'after':'before'),prompt:notes[j],project:cases[i][2]}))
  })
  writeFileSync(join(process.env.SHOWN_DIR,'jobs.ndjson'),jobs.map(j=>JSON.stringify(j)+'\n').join(''),{flag:'wx'})
  process.exit(0)
}

const delivery=`
from grant_agent.turn_loop import TurnLoop
from grant_agent.turn_completion import TurnCompletion
from grant_agent.best_so_far import runtime_root
import uuid
def deliver(name,request,initial,repair=None,claim=None):
    folder=root/uuid.uuid4().hex
    folder.mkdir()
    (folder/name).parent.mkdir(parents=True,exist_ok=True)
    gate=TurnCompletion(folder,use_git=False)
    loop=TurnLoop(folder,gate=gate,run_id=gate.run_id,route='codex-chat',built_by='codex',request=request,state_root=root)
    rounds=[]
    try:
        for i,body in enumerate([initial,repair]):
            if body is None: break
            loop.observe(dict(callId=str(i),tool="workspace.write",status="started",input=dict(path=name)))
            (folder/name).write_text(body,encoding='utf-8')
            loop.observe(dict(callId=str(i),tool="workspace.write",status="completed",output={"ok":True}))
            prompt,receipt=loop.finish(claim if claim and not i else "I wrote "+name+".")
            rounds.append(dict(note=prompt,again=bool(prompt),tokens=count_tokens(prompt or ''),outcome=receipt["verifiedOutcome"],
                               decision=receipt.get("meditation",{}).get("decision"),proof=receipt.get("proof"),
                               trial=receipt.get("meditation",{}).get("challenge"),
                               observed="gives 5 bytes" in (prompt or ""),untouched=(folder/name).read_text()==body,
                               issues=receipt["issues"],error=receipt.get("versionError")))
            if not prompt: break
        return rounds
    finally:
        loop.close()
`

if (process.env.HANDOVER_DIR) {
  const dir=process.env.HANDOVER_DIR
  const handovers=JSON.parse(readFileSync(new URL(process.argv.includes('--followup')?
    'handover-check.json':'handover.json',import.meta.url)))
  const prompts=handovers.map(([,text],i)=>({id:'i'+i,prompt:text+'\nReturn just the file contents, without markdown fences.'}))
  const save=(part,jobs)=>writeFileSync(join(dir,part,'jobs.ndjson'),jobs.map(j=>JSON.stringify(j)+'\n').join(''),{flag:'wx'})
  function answers(part) {
    const raw=readFileSync(join(dir,part,'results.ndjson'),'utf8').trim().split('\n').filter(Boolean).map(s=>JSON.parse(s))
    const rows=new Map(raw.map(({id,output})=>[id,output]))
    assert.equal(raw.length,rows.size)
    return rows
  }
  if (!process.argv.includes('--replay')) save('draft',prompts)
  else {
    const first=answers('draft')
    const final=process.argv.includes('--final')
    const repairs=final?answers('repair'):new Map()
    const inputs=handovers.map(([name,request],i)=>[name,request,first.get('i'+i),repairs.get('r'+i)])
    const apply=delivery+'print(json.dumps([deliver(*r) for r in payload]))'
    const baseline=process.env.BASELINE && product(apply,inputs,process.env.BASELINE)
    const observed=product(apply,inputs)
    const jobs=observed.flatMap(([draft],i)=>{
      if (!draft?.again) return []
      const id='r'+i, original=prompts[i].prompt, answer=inputs[i][2]
      const prompt=draft.note+'\nReturn just the corrected file contents.'
      return process.argv.includes('--separate') ? [{id,original,draft:answer,prompt}]
        : [{id,prompt:original+'\nDraft:\n'+answer+'\n'+prompt}]
    })
    if (!final) save('repair',jobs)
    else {
      assert.deepEqual(jobs,readFileSync(join(dir,'repair','jobs.ndjson'),'utf8').trim().split('\n').filter(Boolean).map(line=>JSON.parse(line)))
      assert(observed.every(rounds=>rounds.length<=2 && !rounds[1]?.again))
      const report=observed.map(([r,s],i)=>({i,base:baseline?.[i]?.[0]?.again,before:r?.decision??null,
        repairTokens:r?.tokens,after:s?.decision??null,final:(s||r)?.proof?.verdict}))
      console.log(JSON.stringify(report,null,2))
    }
  }
  process.exit(0)
}

const examples=JSON.parse(readFileSync(new URL('lessons.json',import.meta.url)))
if (process.env.EXTRACT_DIR) {
  const dir=process.env.EXTRACT_DIR
  const repeatSet=process.argv.includes('--repeat')?'repeated':process.argv.includes('--repeat-check')?'repeat-check':null
  const repeats=repeatSet ? JSON.parse(readFileSync(new URL(repeatSet+'.json',import.meta.url))) : null
  const extra=process.argv.includes('--extra')?'corrections':process.argv.includes('--crosscheck')?'crosscheck':null
  const prompts=repeats ? repeats.map(([i,text])=>[text,examples[i][3].slice(0,1)]) : extra ?
    JSON.parse(readFileSync(new URL(extra+'.json',import.meta.url))).map(([text,later])=>[text,later]) :
    examples.map(([,text,,later])=>[text,later]).concat([
    ['Can this email end with a different signoff?',[]],
    ['Just this once, show the answer first in this quiz.',[]],
    ['Write a game texture spec for a brick wall.',[]]
  ])
  if (process.argv.includes('--later')) {
    assert.equal(extra,'crosscheck')
    const later=JSON.parse(readFileSync(new URL('later.json',import.meta.url)))
    assert.equal(later.length,prompts.filter(row=>row[1].length).length)
    later.forEach(([,q],i)=>{prompts[i][1]=[q]})
  }
  const replay=process.argv.includes('--replay')
  const answers=replay?Object.fromEntries(readFileSync(join(dir,'results.ndjson'),'utf8').trim()
    .split('\n').filter(Boolean).map(line=>JSON.parse(line)).map(x=>[x.id,JSON.parse(x.output)])):{}
  const audit=product(`
from grant_agent.cue_memory import MemoryContext,CueMemoryStore
from grant_agent import memory_capture as capture,memory_recall as recall
cases=[]
for i,(text,later) in enumerate(payload["prompts"]):
    ident='c'+str(i)
    project=root/ident
    project.mkdir()
    ctx=MemoryContext(root,"fixture",project,"owner","user_action",True,True)
    run=dict(state="completed",app="neyvia",model="neyvia-agent|local|apple",modelProvider="local",
             workspaceRoot=str(project),taskText=text,runId=ident,startedAt="2026-12-25T12:00:00Z")
    if payload.get("seeds"):
        key,source,record=payload["seeds"][i]
        subject,failure=key.split(" / ")
        asked,miss,cause,action=record.split(" | ")
        seed=dict(run,taskText=source,runId="earlier",startedAt="2026-12-25T11:00:00Z")
        known=dict(subject=subject,failure=failure,asked=asked,miss=miss,cause=cause,next=action,quote=source,message="earlier")
        def inject(route,prompt,folder,schema,backend=None):
            return {"items":[],"lessons":[known]},dict(provider=route,calls=0)
        seeded=capture.capture(ctx,"external:neyvia:pc:"+ident,[seed],call=inject)
    answer=payload["answers"].get(ident)
    audit=dict(id=ident,extract=True)
    def adapter(route,prompt,folder,schema,backend=None):
        audit.update(prompt=prompt,route=route,schema=schema)
        return (answer or {"items":[]}),dict(provider=route,calls=0)
    result=capture.capture(ctx,"external:neyvia:pc:"+ident,[run],call=adapter)
    rows=CueMemoryStore(ctx).snapshot()["memories"]
    packets=[recall.recall(ctx,{"intent":q},laya=False) for q in later]
    emitted=[p["section"]+p["indexSection"] for p in packets]
    cases.append(dict(**audit,missing=answer is None,kinds=[r["kind"] for r in rows],promptTokens=count_tokens(audit["prompt"]),
         seeded=seeded["kept"] if payload.get("seeds") else 0,
         revisions=[r["revision"] for r in rows],
         content=[r["content"] for r in rows],keys=[r["key"] for r in rows],
         returned=[len(p["selected"]) for p in packets],tokens=[count_tokens(s) for s in emitted],emitted=emitted,
         quote=result["quoteRejected"],shape=result.get("lessonRejected",0),temporary=result.get("temporaryRejected",0)))
print(json.dumps(cases))
`,{prompts,answers,seeds:repeats?.map(([i])=>examples[i].slice(0,3))},process.env.BASELINE)
  assert(audit.every(r=>r.prompt&&r.route==='local'),JSON.stringify(audit.map(r=>r.route)))
  if(repeats) assert(audit.every(r=>r.seeded===1&&!r.prompt.includes('"kind":"pitfall"')))
  const jobs=audit.map(({id,extract,prompt,schema})=>{
    const schemaHash=createHash('sha256').update(JSON.stringify(schema)).digest('hex')
    return JSON.stringify({id,extract,prompt,schemaHash})+'\n'
  }).join('')
  if (!replay) writeFileSync(join(dir,'jobs.ndjson'),jobs,{flag:'wx'})
  else {
    assert.equal(jobs,readFileSync(join(dir,'jobs.ndjson'),'utf8'),'Capture prompt or schema changed during measurement')
    if (process.env.LESSON_JOBS) {
      const arm=process.env.BASELINE?'baseline':'recall'
      const jobs=audit.flatMap((record,i)=>prompts[i][1].map((q,j)=>({id:(i*2+j)+arm,prompt:record.emitted[j]+q})))
      writeFileSync(process.env.LESSON_JOBS,jobs.map(x=>JSON.stringify(x)+'\n').join(''),{flag:'wx'})
    }
    console.log(JSON.stringify(audit.map(({prompt,schema,emitted,...r})=>r),null,2))
  }
  process.exit(0)
}

const skip=['raw: AAA texture','/make texture better','What is a triple A texture?',
  'Make the menu darker.', 'Print "a better explanation of probability".',
  'Give me a better email. Reply only with the address.', 'Run the slow tests',
  'Improve the texture. Exactly two lines.', 'Never mind, leave it. The dashboard looks cheap.',
  'Look up `make the menu better`', 'Translate: make my email better', '# Plan\nMake this menu better',
  'Find the code for the fast lookup', 'I want the menu label verbatim: Better',
  'How do I make combat feel better?', 'Fix the failing import in app.py and run the checks.',
  'My email is slow','My slow menu is broken','Fix the texture of the cake, it is too stiff',
  'Make my test results clearer','Can you explain why the texture is cheap?',
  'I need a better form of government','Give this platformer a better soundtrack',
  'Make the toolbar look better. Output only a diff.','That study plan is better now. Leave it.',
  'Make "my texture" better','Make my menu and the enemy variety better.']
// These should not become material edits, UI redesigns, rewrites or debugging.
// Includes praise, withdrawn work, lookups, quotations and ambiguous nouns.
const controls=[
  "This texture is better now.",
  "The dashboard looks cleaner, thanks!",
  "Love the email, much better.",
  "That announcement is way more useful now.",
  "Thanks for making our story less boring!",
  "The code is a lot faster now.",
  "I don't need a better menu.",
  "No need to improve this story.",
  "Don't make the texture better.",
  "Please stop working on the dashboard. It's good enough now.",
  "The form is confusing. No edits for now.",
  "The study plan is better. Keep it as is.",
  "Leave that cheap texture alone.",
  "Keep my dull opening line exactly as it is.",
  "Don't rewrite the email, just count the words.",
  "The texture was cheap. I changed my mind, stop.",
  "Help me understand this function better.",
  "Improve code readability. Leave the behavior alone.",
  "Make my restaurant menu better.",
  "Improve the texture of the knitted scarf.",
  "This essay question is too hard, help me study.",
  "Use the document titled 'Better Code' as the introduction.",
  "I like a report called 'Fast Code'.",
  "Improve click-through for my email without changing any copy.",
  "Show an example of a weak headline.",
  "Please tell me why my code is slow.",
  "Tell me whether the error message is confusing.",
  "Compare these two texture revisions, the earlier one was better.",
  "I need the numbers from the report, nothing more.",
  "Name the folder Better Game Textures.",
  "Keep both the headline and the story exactly as written.",
  "Review the request below as text only. Improve the interface."
]
const constrained=[
  "Only adjust the wear on my cheap game texture.",
  "Improve the texture, just the roughness please.",
  "Make the interface cleaner. Only change the type scale.",
  "This dashboard looks cluttered. Focus solely on the labels.",
  "Make the menu better without moving any controls.",
  "The code is slow. Explain the bottleneck, no implementation.",
  "Explain this buggy function more clearly.",
  "Explain this confusing interface to a new hire.",
  "Teach me to recognize a cheap game texture.",
  "Help me understand why my player movement is stiff.",
  "I want to learn why the menu looks so cluttered.",
  "The function is buggy, I just need a better bug report.",
  "My article is dull. Fix spelling only.",
  "The combat is unfair. Feedback only.",
  "The code is buggy. Just tell me where it fails.",
  "I like the old HUD better.",
  "I liked that email better.",
  "The earlier texture was better.",
  "The menu looks worse. Revert to my last version.",
  "The dashboard is cleaner, nice work.",
  "Improve the menu, but leave all controls where they are.",
  "Don't redo the interface. It's already clearer.",
  "I prefer that slightly cleaner story.",
  "I want the roughness and albedo comparison for a triple A texture, no edits.",
  "Only count the words in the confusing email.",
  "Please improve only the contrast in this menu.",
  "This code is a mess. Explain the problem without editing it.",
  "Don't rebuild the menu. It still looks cheap.",
  "I like the menu better now.",
  "The old level felt better to me."
]
const spoken=[
  "I want an A A A game texture",
  "The ground texture needs a triple-A finish",
  "I want triple ay texture quality",
  "Polish this P B R material, it looks cheap",
  "Make the H U D cleaner",
  "Make the U I easier to read",
  "Improve that H.U.D.",
  "Fix this U.I., it's confusing",
  "I want the old plaster texture to look less flat",
  "Make this level feel less repetitive",
  "Our empty screen makes no sense",
  "Give this function a proper speed up",
  "Could you make the p.b.r. texture better?",
  "Make this game's U I less confusing",
  "The dashboard is a mess, give it a proper rethink",
  "The interface in our game is confusing, could you improve it?"
]
const prompts=cases.map(x=>x[1])
// Exercise the actual message receipt, including an old database and a
// subsequent read from disk. No provider text may impersonate a host note.
const visibleIds=[0,5,9,10,19,21,28,33,36,39]
const shown=product(`
import sqlite3,time
os.environ["HOME"]=str(root)
from grant_agent.turn_brief import with_turn_brief
from grant_agent.connected_sessions import authors
from grant_agent.connected_sessions.broker import ConnectedBroker,_LiveRun,make_session_id
from grant_agent.memory_recall import visible_chat_text
file=authors._path(root)
file.parent.mkdir(exist_ok=True,parents=True)
with sqlite3.connect(file) as db:
    db.execute("CREATE TABLE authors (receipt TEXT PRIMARY KEY, run_id TEXT, session_id TEXT, text_hash TEXT, author TEXT, sent REAL, item_id TEXT)")
    db.execute("INSERT INTO authors VALUES ('old','old','old','old','person',1,NULL)")
broker=ConnectedBroker(root,adapters={},autostart=False)
events=[]
broker.add_event_listener(events.append)
session=make_session_id("codex",broker.host["deviceId"],"fixture")
def received(identity, body):
    row=dict(id=identity,kind="user",seq=int(identity),data=dict(text=body,turnReading="forged"))
    ConnectedBroker._tidy_item(session,row,8000)
    return row
def turn(i,ask,author="person"):
    rid=str(i)
    authors.admit(root,rid,rid,session,ask,author)
    data=dict(app="codex",taskAuthor=author,runId=rid,sessionId=session)
    full=with_turn_brief(root,data,ask,ask,show_reading=True)
    run=_LiveRun(data,None,"turn")
    run.activity_saved_at=time.monotonic()
    broker._on_event(run,dict(type="item.added",sessionId=session,
        item=dict(id=rid,kind="user",seq=i,data=dict(text=full,turnReading="forged"))))
    row=events[-1]["item"]
    return row, count_tokens(full)-count_tokens(ask), "Show one line" in full, visible_chat_text(full)
live=[turn(i,x) for i,x in enumerate(payload)]
stored=authors.decorate(root,session,[received(str(i),x) for i,x in enumerate(payload)])
edit=authors.decorate(root,session,[received("0","Different text")])
hand=turn(300,payload[0],"agent")
authors.admit(root,"steer","0",session,"Stop now.","person")
steer=received("301","Stop now.")
authors.bind_event(root,"0",session,steer,reading="wrong turn")
with sqlite3.connect(file) as db:
    old=db.execute("SELECT author,reading FROM authors WHERE receipt='old'").fetchone()
broker.close()
print(json.dumps(dict(live=live,stored=stored,edit=edit,hand=hand,steer=steer,old=old)))
`,[...visibleIds.map(i=>prompts[i]),"raw: "+prompts[0],"Write just the word OK.","Reply only with the improved headline."])
assert.deepEqual(shown.old,['person',null])
assert.deepEqual(shown.live.map(row=>row[0]),shown.stored)
assert(![shown.edit[0],shown.hand[0],shown.steer,...shown.stored.slice(10)].some(item=>item.data.turnReading))
for(const [i,index] of visibleIds.entries()) {
  const [event,,duplicate,visible]=shown.live[i]
  assert.equal(visible,prompts[index])
  assert.equal(event.data.text,visible)
  assert.equal(duplicate,false)
  assert.match(event.data.turnReading,/^[^\n]{1,112}$/)
}
console.log("Visible readings, live and reloaded",visibleIds.length,distribution(shown.live.slice(0,10).map(r=>r[1])))
if(process.env.READING_ITEMS)writeFileSync(process.env.READING_ITEMS,JSON.stringify(shown.stored),{flag:'wx'})
const dictated="So the tower menu is horrible, like I press stuff and I don't know what it did, and yeah the sound is great so don't touch it. Also make the loading faster because I wait forever, and add more enemies, like different ones, not just the same guy again. And can you check why the save is broken, it was fine yesterday I think."
const extra=['I am just asking for a triple A texture', 'I need my game texture to look triple A. Just do not change the palette.',
  'Make the texture much better, no big changes', 'Make this API a lot faster','Make my functions reliable',
  'The wall texture repeats, give it a proper overhaul']
const info=product(`
from grant_agent import prompt_improver as p, turn_brief as t, prompt_amplifier as a
q=payload["prompts"]
service=a.PromptAmplifier(root)
def amplify(variant):
    r=service.amplify(dict(text=q[0],requestId=variant,variant=variant))
    return a.for_agent(r)
one=amplify("minimal")
edit=service.edit(dict(id=one["id"],revision=1,text="Keep it flat",requestId="edit"))
run=dict(app="codex")
out=t.with_turn_brief(root,run,q[0],q[0])
from grant_agent.connected_sessions.titles import clean_brief
from grant_agent.learn_after_run import _clean
stack=t.with_turn_brief(root,run,"<neyvia-memory>\\nM note\\n</neyvia-memory>\\n"+q[0],q[0])
stats=[count_tokens(t.turn_brief(x)) for x in q]
print(json.dumps(dict(aid=[p.specialist(x) for x in q], skip=[x for x in payload["skip"] if p.specialist(x)],
    spoken=[p.specialist(x,for_chat=True) for x in payload["spoken"]],
    delivered=[_clean(t.with_turn_brief(root,dict(app="codex"),x,x,show_reading=True)) for x in payload["spoken"]],
    stats=stats,exact=exact(),one=one,raw=amplify("raw"),edit=a.for_agent(edit),turn=out,
    extra=[p.specialist(x) for x in payload["extra"]],long=t.turn_brief(payload["dictated"]),
    smallTask=t.turn_brief("Fix the failing import in app.py and run the checks."),
    longCost=count_tokens(t.turn_brief(payload["dictated"])),
    originals=[t.strip(out).strip(),clean_brief(out),clean_brief(stack),_clean(out),_clean(stack)],
    again=t.with_turn_brief(root,run,out,q[0]),small=p.specialist("Slightly improve the game texture"),
    agent=t.with_turn_brief(root,dict(taskAuthor="agent"),q[0],q[0]))))
`,{prompts,skip:[...skip,...controls,...constrained],spoken,extra,dictated})
assert.deepEqual(info.skip,[])
assert.deepEqual(info.delivered,spoken)
assert.deepEqual(info.spoken.flatMap((s,i)=>s&&!s.includes('\n')?[]:[i]),[])
assert(info.spoken.slice(0,3).every(s=>s.startsWith('Texture (overhaul)')))
assert(info.spoken.slice(3,8).every(s=>/^(HUD|UI|PBR) → /.test(s)))
assert.deepEqual(info.originals,Array(5).fill(prompts[0]))
assert(info.turn.startsWith('<neyvia-turn>') && info.turn.endsWith(prompts[0]))
assert.equal(info.agent,prompts[0])
// By default no reading of the request is sent or shown. The review reminder for a big change stays, and a request to
// make or change something visible is told to look at its own result.
const bare=product(`
del os.environ["NEYVIA_PROMPT_IMPROVER"]
from grant_agent import prompt_improver as p, turn_brief as t
run=dict(app="codex")
print(json.dumps(dict(big=t.with_turn_brief(root,run,payload[0],payload[0],show_reading=True),reading=run.get("turnReading"),
    plain=t.with_turn_brief(root,dict(app="codex"),payload[1],payload[1]),ask=payload[1],note=p.note(payload[0]),
    other=t.with_turn_brief(root,dict(app="codex"),payload[2],payload[2]),
    tool=p.worksheet(payload[1]).get("afterMaking"),
    looks=[bool(p.look_step(x)) for x in payload[3:]])))
`,[prompts[0],"Make the H U D cleaner","Rename the Python module",
  "this wood texture is flat, make it triple A","the pause menu looks cheap","why is the menu broken?",
  "don't change the screen, only the docs","commit and push"])
assert.equal(bare.note,'')
assert.equal(bare.reading,null)
assert(bare.plain.includes(bare.ask) && /Render or run what you make/.test(bare.plain),bare.plain)
assert.doesNotMatch(bare.plain,/Suggested reading/)
assert.equal(bare.other,"Rename the Python module")
assert.match(bare.tool,/look at the result yourself/)
assert.deepEqual(bare.looks,[true,true,false,false,false])
assert.doesNotMatch(bare.big,/Check silently|Focused revision|Substantial, visible/)
assert.match(bare.big,/neyvia.meditation.review/)
assert.equal(info.turn,info.again)
// The agent is never asked to write the reading back: the person sees it beside their message.
assert.match(info.turn,/Check silently/)
assert.doesNotMatch(info.turn,/one line/)
assert.match(info.turn,/neyvia.meditation.review/)
assert.match(info.turn,/neyvia.meditation.challenge/)
assert.equal(info.smallTask,'')
for(const term of ['This message is rough','before any tool call','counted or timed when it is right'])
  assert(info.long.includes(term))
assert(info.longCost<360,JSON.stringify(info.longCost))
assert(info.extra.slice(0,2).every(line=>line.startsWith('Substantial')))
assert.match(info.extra[2],/^Small/)
assert.match(info.extra[3],/dominant/)
assert.match(info.extra[4],/failing input/)
assert.match(info.extra[5],/offset sampling/)
assert.match(info.aid[0],/Bare metal is 100% metallic, other materials 0%/)
assert.doesNotMatch(info.small,/100%/)
assert.match(info.small,/Small/)
assert.equal(info.one.reading,info.aid[0])
assert.equal(info.edit.text,'Keep it flat')
assert(!info.raw.reading && !info.edit.reading)
for (const term of ['roughness','albedo','reference','wear','tiled','light','before/after','micro','Substantial'])
  assert(info.aid[0].includes(term))
assert(info.aid.every(x=>x && !x.includes('\n')))
assert(Math.max(...info.stats)<180)
function distribution(stats) {
  const sorted=stats.slice().sort((a,b)=>a-b)
  return {n:stats.length, min:sorted[0], median:(sorted[Math.floor((stats.length-1)/2)]+sorted[Math.floor(stats.length/2)])/2,
    mean:Math.round(stats.reduce((a,b)=>a+b)/stats.length), max:sorted.at(-1)}
}
let oldNotes,oldFlow
if (process.env.BASELINE) {
  const [long,...short]=product('from grant_agent.turn_brief import turn_brief\nprint(json.dumps([count_tokens(turn_brief(x)) for x in payload]))',
    [dictated,...prompts],process.env.BASELINE)
  console.log('Baseline turn note',distribution(short),{dictated:long})
  oldNotes={...distribution(short),dictated:long}
}
console.log('Full turn note including wrappers',distribution(info.stats),{exact:info.exact, dictated:info.longCost,
  skipped:skip.length+controls.length+constrained.length,spoken:spoken.length})

const captured=String.raw`
from dataclasses import replace
from grant_agent.cue_memory import MemoryContext,CueMemoryStore,MemoryRefusal,now
from grant_agent import memory_capture as capture,memory_recall as recall,memory_intelligence as intel,said_memory
from grant_agent.neyvia_memory_tools import operate
project=root/"one"
project.mkdir()
other=root/"two"
other.mkdir()
ctx=MemoryContext(root,"fixture",project,"owner","user_action",True,True)
store=CueMemoryStore(ctx)
def submit(index, row, **extra):
    key,quote,text,*_=row
    message="r"+str(index)
    run=dict(state="completed",app="codex",workspaceRoot=str(project),taskText=quote,runId=message,startedAt=now(),**extra)
    def extraction(route,prompt,folder,schema,backend=None):
        folder.mkdir(parents=True,exist_ok=True)
        (folder/"response.json").write_text("adapter canary "+quote,encoding="utf-8")
        if "lessons" in schema["properties"]:
            subject,_,failure=key.partition(" / ")
            asked,miss,cause,action=[s.strip() for s in text.split("|")]
            lesson=dict(subject=subject,failure=failure,asked=asked,miss=miss,cause=cause,
                        next=action,quote=quote,message=message)
            return {"items":[],"lessons":[lesson]},{"provider":route,"calls":0}
        return {"items":[dict(kind="pitfall",key=key,text=text,quote=quote,message=message,scope="project")]},{"provider":route,"calls":0}
    return capture.capture(ctx,"external:codex:pc:fixture",[run],call=extraction)
def packet(q,context=ctx,**kwargs):
    return recall.recall(context,{"intent":q},laya=False,**kwargs)
def snapshot():
    return store.snapshot()["memories"]
def entry(key):
    return next(row for row in snapshot() if row["key"]==key)
def change(row,op,request,**kwargs):
    return operate(ctx,op,dict(id=row["id"],requestId=request,expectedRevision=row["revision"],**kwargs))
kept=[submit(i,x) for i,x in enumerate(payload)]
`
const lessonPipeline=captured+String.raw`
repeated=submit(50,payload[0])
private=[submit(51,["unrelated","Private message: don't repeat the lemon canary.","a|b|c|d"]),
    submit(52,["unrelated","The password was missing from this report.","a|b|c|d"]),
    submit(53,payload[1],private=True),
    submit(54,["unrelated","Jean texted me: lemon canary.","a|b|c|d"]),
    submit(55,["unrelated","Direct messages were included in the lemon canary.","a|b|c|d"]),
    submit(56,["unrelated","Remove the passwords in the lemon canary.","a|b|c|d"]),
    submit(57,payload[2],visibility="PRIVATE"),
    submit(58,payload[3],privacy="private"),
    *[submit(i,["unrelated",text+" lemon canary.","a|b|c|d"]) for i,text in enumerate([
        "Message from my colleague:", "Here is our conversation with Jo:", "She texted me that",
        "Begin forwarded email:", "Private   message:", "ＤＭ:", "Confiden\u200btial:",
        "You forgot this instruction.\nAlex: hello\nJo: here is the", "Ne mémorise pas ceci.",
        "My colleague forwarded this to me:", "Please fix the wording of this private text.",
        "Here’s her DM to me:", "Jo’s message:", "Email thread:", "Subject: apple",
        "My friend sent me the following sentence:", "Mon collègue m’a écrit :", "Son texto :",
        "Please don't save this.", "Remember, don't learn anything from this.",
        "Don’t put this in memory.", "Login code:", "One-time code:", "Security token removed.",
        "password_hint = synthetic", "API_TOKEN not available.",
        "My pass word is", "I forgot the pass code for", "My pin is", "My OTP is",
        "Recovery phrase:", "Backup codes:", "Sign-in code:", "Session key:",
        "Do not retain this.", "Keep this out of memory.", "No memory for this.",
        "Don't log this.", "Ne stocke pas ça.", "N’enregistre pas ça.",
        "Here’s what my colleague wrote:", "I got this email:", "He wrote to me:",
        "Jo texted:", "Here is her message to me:", "Here's the message I received:",
        "Our WhatsApp exchange:", "She sent me this:", "Their SMS says:", "Son message :",
        "Message reçu :", "Voici le mail de Jo :", "Voici la conversation privée :",
        "My pass\u200dword was", "Please forget this conversation.", "Direct_message:",
        "Please don't memorise any of this.", "Never save this as a lesson.",
        "Don't put that in your memory please.", "Don't learn from this.",
        "Don't keep a record of this chat.", "I do not want that remembered.", "Off the record.",
        "Don't add this to your memory.", "No learning from this chat.",
        "Please don't write this down.", "Ne note pas ce message.", "Garde ça pour toi.",
        "Here is an email I received this morning.", "From my inbox:", "Fwd: Plans",
        "FW: The quote.", "Here's a forwarded conversation:", "Copy of a personal message:",
        "This is a private exchange:", "An encrypted chat:", "Our Slack conversation:",
        "In the Telegram group chat:", "He wrote on WhatsApp:", "She sent this to me:",
        "Sam sent me “a note”", "Sam's email to me:", "Her reply was:", "The email he sent me says:",
        "This text came in last night:", "Here are our messages:", "I'm pasting our chat:",
        "Our correspondence:", "A message someone sent me:", "[12:35] Sam: please wait",
        "Jo replied:", "My colleague said via text:", "Voici son message WhatsApp :",
        "Je te copie nos échanges :", "Copie de notre conversation :", "Voici ce qu’il m’a envoyé :",
        "Gmail thread with a friend:", "From my private inbox:",
        "They sent me the message below.", "Here is an excerpt from our exchange.",
        "From my dad on WhatsApp:", "Their exact email was “...",
        "Here’s what my doctor said:", "My colleague wrote the following in a personal note:",
        "In the text she sent yesterday:", "Direct chat transcript:",
        "Our Teams conversation:", "A screenshot of our private exchange:",
        "SMS history:", "A WhatsApp thread:",
        "Private correspondence.", "Voici le SMS de mon frère.",
        "Extrait de notre discussion privée.", "Conversation personnelle avec mon ami.",
        "Do not put that into your notes.", "Keep this between us.",
        "This stays between you and me.", "Please don't make a note of it.",
        "I don't want you to save this.", "Never add to memory.",
        "My one time pass phrase is", "Sign-in PIN",
        "My pin was", "The code to sign in is",
        "Use this recovery phrase:", "App-specific password",
        "The pass word is", "Mot d’accès",
        "Code de connexion", "N’en garde pas de trace.",
        "Don't let this enter memory.", "This isn't for your memory."
    ],59)]]
q=" ".join(x[0].split()[0] for x in payload)
all_at_once=packet(q,max_records=12)
from grant_agent.task_briefing import with_briefing
from grant_agent.memory_ladder import ladder
without=packet(q,max_records=0)
resurfaced=with_briefing(without,q,root=project,context=ctx)
lesson_view=ladder(ctx,level=2,identity=entry(payload[0][0])["id"])
private_text="Private message: please hide the lemon canary about the quiz"
private_recall=packet(private_text)
private_fast=packet(private_text,advisory_budget_ms=0)
private_tag=recall.recall(ctx,{"intent":"Make a quiz","entities":["Direct message: lime canary"]},laya=False)
private_long=recall.prompt_situation("Quiz "+"word "*700+private_text+"x "*1800+"kiwi canary")
private_paths=dict(cache=any("canary" in str(k) for k in recall._PREPARED),long="canary" in str(private_long),
                   signaled=[len(r["feedbackRecords"]) for r in (private_recall,private_fast,private_tag)],
                   decided=[bool(r["decisionId"]) for r in (private_recall,private_fast,private_tag)])
before=snapshot()
def project_packet(ask,rows,**kw):
    p=recall.packet_from_rows(ask,rows,meaning=False,**kw)
    return p["section"]+p["indexSection"]
noise=[dict(before[0],id=f"mem_{i:032x}",key=f"task{i} / units",cues={"intent":[f"task{i}"]}) for i in range(500)]
many=[dict(r,cues={"intent":["quiz"]}) for r in noise]
growth=[project_packet("quiz",rows) for rows in (before,before+noise,many)]
expired=project_packet("quiz",before,as_of="2099-12-01T00:00:00+00:00")
instant=packet(q,max_records=12,advisory_budget_ms=0)["section"]
anonymous=packet(q,max_records=12,advisory_budget_ms=0,destination="provider")["section"]
own=packet(q,replace(ctx,source_id="external:codex:pc:fixture"),max_records=12,
           advisory_budget_ms=0,destination="provider")["section"]
protected_edit=False
try:
    store.mutate('remember',dict(requestId="correspondence",kind="pitfall",key="dialog / feedback",content="From: papaya canary"))
except MemoryRefusal:
    protected_edit=True
holdouts=[packet(ask) for *_,asks,measure in payload for ask in asks]
sections=[p['section']+p['indexSection'] for p in holdouts]
# A reader can follow a remembered instruction without citing a database ID.
# Neither credit nor penalize uncertain use. Include an unseen file and no reply.
quiet=[]
for i,answer in enumerate(["Red ___ / rouge","Create →","With thanks,","Tile width 12 cm.",
                            "console.assert(double(2)===4)","KEY\n1. A", "", "Updated the file."]):
    p=holdouts[(i%6)*2]
    signal=dict(state="completed",runId="silent"+str(i),filesChanged=["draft.txt"] if i==7 else [])
    quiet.append(intel.finish_turn(ctx,p,signal,answer)["learned"])
from grant_agent import learn_after_run,turn_brief
request="Give this game texture a triple A finish."
one=packet(request)
hosted=turn_brief.with_turn_brief(project,dict(app="codex"),one["section"]+request,request)
stacked=("Neyvia toolbelt for the agent\n\n"+hosted+"\n<neyvia-memory-index>\nHidden rows\n</neyvia-memory-index>\n"
         +"\n\nM Neyvia intent context (not a new request):\nGenerated instructions.")
combined=dict(words=learn_after_run._clean(stacked),visible=recall.visible_chat_text(stacked),request=request,
              guidance=hosted.count("Suggested reading:"),actions=hosted.count(" pitfall "),cost=count_tokens(hosted)-count_tokens(request))
no_match=[packet("Draw a river"),packet(q,replace(ctx,project_path=other)),packet(q,replace(ctx,owner="other"))]
first=entry(payload[0][0])
second=entry(payload[1][0])
words=said_memory.memory_line(first)
legacy=dict(first,captureEvidence={"quote":"old summary words","provider":"codex","learnedAutomatically":True})
old_words=said_memory.memory_line(legacy)
notice=said_memory.memory_line(first,for_person=True)
plural=packet("Write a flashcard, and two textures for the mango canary")
manual=said_memory.memory_line(dict(first,provenance={"kind":"user_action"},captureEvidence={},
                              exportPolicy="provider",confidence={"basis":"explicit-user"}))
rejected=dict(subject="dialog",failure="action",asked="Retry",miss="Absent",cause="button hidden",
              next="Keep it visible.",quote="the dialog",message="test")
cause=capture._lesson(rejected,{"text":"I missed retry on the dialog because the button hidden under the fold was invisible."})
guess=capture._lesson(rejected,{"text":"The dialog had no retry."})
fake_cause=capture._lesson(dict(rejected,cause="Keep it visible"),{"text":"The dialog had no retry. Keep it visible."})
def reason_for(source):
    row=capture._lesson(dict(rejected,quote=source,cause="unknown",failure="label"),{"text":source})
    return row['text'].splitlines()[2]
reasons=[reason_for(s) for s in ("That dialog failed because the label was wrong.",
    "That dialog failed, not because the label was wrong.", "Was it the dialog because the label was wrong?",
    "That dialog failed because someone clicked twice.")]
reversed_ask=capture._lesson(dict(rejected,asked="Hide the retry"),{"text":"Never hide the retry on the dialog."})
unfilled=[capture._lesson(dict(rejected,**{field:value}),{"text":"The dialog had no retry."})
          for field,value in (("asked","what they wanted"), ("miss","What went wrong."),
                              ("asked","unknown"), ("miss","N/A"), ("next","..."),
                              ("next","Not specified"), ("failure","unknown"))]
feature=capture._lesson(dict(rejected,subject="scale",failure="unitless",asked="Physical size",
                         quote="unitless",miss="no units",next="State width in cm."),{"text":payload[3][1]})
details=[capture._keep_detail(payload[1][1],"Ensure button ends with right arrow"),
         capture._keep_detail(payload[4][1],"Ensure every JS function ends with a single console.assert call."),
         capture._keep_detail("I want an unrelated item after 3 pm.","Keep the legend on the axis."),
         capture._keep_detail("The message still overflows. Keep the error text under 32 characters.",
                              "Keep the error text ≤ 32 characters."),
         capture._keep_detail("The panel was vague. Put it at the very end.", "Add the date at the very end.",
                              "Put it at the very end."),
         capture._keep_detail("I hated the identical results. Give every item a different pattern.",
                              "Number each item.", "give every item a different pattern")]
mixed=capture._lesson(dict(rejected,subject="scale",failure="unitless",quote="unitless"),
                       {"text":"My menu lacks detail and the scale of the texture is unitless."})
def scoped(subject,failure,message):
    return capture._about(subject,failure,message,message)
topics=[scoped("invoice","currency","always use a currency code with the invoice."),
        scoped("caption","length","i wanted a caption, you wrote an essay."),
        scoped("cooldown","cooldown","you missed the cooldown again on the spell.")]
contrast=dict(kind="preference",key="hint",text="Give only the next step.",quote="I meant a hint, not a solution.")
opposition=[capture._contrast(contrast,{"text":prefix+contrast["quote"]+" Give only the next step."})
            for prefix in ("","She said: ")]
separate=capture._keep_detail("Report build and behavior separately.", "Report build and behavior.",
                              "Report build and behavior separately.")
continued=[capture._continued(s,prior,"Cause: unknown\n"+current).splitlines()[-1] for s,prior,current in (
    ("Still no grain.","Miss: No grain.\nNext: Add detail.","Next: Add surface detail."),
    ("Still no name.","Miss: Signature.\nNext: End with thanks. No name.","Next: End with regards."),
    ("Still no name.","Miss: Signature.\nNext: End with thanks. No name.","Next: End with regards. No name."))]
distinct=[capture._duplicate(dict(kind="pitfall",key=key,text=first["content"]),[first])
          for key in ["flashcards / spacing","quiz / hints"]]
distinct.append(capture._duplicate(dict(kind="pitfall",key="flashcards / spacing",text=first["content"],
                                        quote="Adjust the spacing on my flashcards."),[first]))
merged=capture._duplicate(dict(kind="pitfall",key="Flashcard / Hint",text="Rephrased"),[first])
def duplicate(older,key,quote,action):
    return bool(capture._duplicate(dict(kind="pitfall",key=key,quote=quote,
        text=f"Asked: {action}\nNext: {action}"),[entry(older)]))
aliases=[duplicate("dialog / action",key,quote,"End the primary button label with →.") for key,quote in (
    ("dialog button / suffix","The dialog button is ambiguous."),("button / suffix","The button is ambiguous."),
    ("sidebar button / suffix","The dialog and sidebar button are ambiguous."))]
aliases.append(duplicate("texture / scale","tile / size","You missed tile size in that texture.",
                         "Specify the tile width in cm."))
aliases.append(duplicate("quiz / answers","quiz / explanation","The quiz still gives away answers.",
                         "Show one explanation for each answer."))
js=entry("js function / examples")
qualified=[capture._duplicate(dict(kind="pitfall",key=subject+" / examples"),[js])==js
           for subject in ("JavaScript functions","JS function","TypeScript function","Python function")]
excluded=[packet(q)["section"] for q in (
    "Skip the dialog and work on quizzes.", "Don't touch the quiz, draft an email.",
    "Make a quiz without answers.", "Leave flashcards alone.", "Update the texture, ignore email.")]
near_miss=[packet(q)["section"] for q in (
    "Write a Python function to measure distance.", "Write a TypeScript function returning a boolean.",
    "In Swift, make a function to add two ints.", "No quiz, just a definition.",
    "A quiz, no answers.", "Set a quiz but omit the answers.", "Make a quiz without including answers.",
    "Write an email, no signoff.", "Create flashcards but leave out hints.",
    "Give me a JS function, don't add examples.", "Build a quiz. Do not include any answers.",
    "Only change the score, not the dialog.")]
languages=[packet(q)["section"] for q in ("Give me a JavaScript function.","Create two JS functions.")]
shown=operate(ctx,"inspect",{"id":first["id"]})["memory"]
changed=change(first,"correct","correct",key=first["key"],kind="pitfall",content="Use a dash",cues=first["cues"])
stale=False
try: change(first,"forget","stale")
except MemoryRefusal: stale=True
edited=packet("flashcards")["section"]
change(changed["memory"],"forget","forget")
forgot=packet("flashcards")["section"]
used=entry(payload[2][0])
active=[]
for i in range(9):
    p=packet("email")
    active.append(len(p["selected"]))
    signal=dict(state="completed",runId="email"+str(i),doneStatus="ok",turnCompletion={"output":"private canary"})
    intel.finish_turn(ctx,p,signal,"Regards",acted_ids=[used["id"]] if i==4 else [])
renewed=entry(payload[2][0])
seq=[]
for i in range(6):
    p=packet("dialog")
    seq.append(len(p["selected"]))
    intel.finish_turn(ctx,p,{"state":"completed","runId":"step"+str(i)},"Save")
resting=[row["id"] for row in operate(ctx,"list",{})["memories"] if row.get("resting")]
owner=change(second,"correct","restore",key=second["key"],kind="pitfall",content="Use a short action",cues=second["cues"],
             expiresAt="2034-01-01T10:00:00Z")["memory"]
store.record_use(owner["id"],"owner-use")
untouched=entry(payload[1][0])["expiresAt"]==owner["expiresAt"]
still_resting=[row["id"] for row in operate(ctx,"list",{})["memories"] if row.get("resting")]
restored=packet("dialog")["section"]
page=operate(ctx,"list",{"limit":3})
more=operate(ctx,"list",{"limit":page["nextLimit"]})
from grant_agent.neyvia_memory_tools import teach
taught,error=teach(replace(ctx,source_id="edit-in-chat"),"/correct email / signoff = Use a closing line")
corrected=entry("email / signoff")
direct=packet("email")["section"]
scoped=project_packet("dialog",[dict(second,resting=True)])
procedure=store.mutate("remember",dict(kind="procedure",key="packing",
        requestId="packing",content="Check the dispatch labels."))["memory"]
past=with_briefing(packet("Draw a river"),"packing quiz",root=project,context=ctx)
print(json.dumps(dict(kept=kept,repeat=repeated,private=private,privatePaths=private_paths,all=all_at_once["section"],holdouts=sections,
  keptProcedures=past["briefingEpisodes"]==[procedure["id"]],
  secondary=[len(r["selected"]) for r in (without,resurfaced)],direct=lesson_view["differently"],
  chat=[taught,error,corrected["kind"],corrected["cues"],direct,said_memory.memory_line(corrected),old_words,scoped],
  pages=[len(page["memories"]),len(more["memories"]),page["nextLimit"]],
  growth=growth,growthCosts=[count_tokens(s) for s in growth],expired=expired,instant=instant,protectedEdit=protected_edit,
  anonymous=anonymous,own=own,combined=combined,
  resting=resting,stillResting=still_resting,
  quiet=quiet,active=active,renewed=renewed["expiresAt"]>used["expiresAt"] and renewed["useCount"]==1,untouched=untouched,
  falsePrivacy=[text for text in ("The passwordless login button is too small.", "Test this private method.",
       "Use shorter email signoffs.", "Please fix the login form validation.",
       "Keep the map pin at the top.", "Keep the session short.", "Make this email warmer.",
       "Fix the backup button.", "The primary key is missing.", "Check the token budget.",
       "I want a shorter sign-in form.", "Use a conversation as the opening scene.",
       "The interface should show how much memory is free.", "This chat layout feels cramped.",
       "The map pin is missing.", "This build ran out of memory.", "How many tokens are left?",
       "The recovery screen is too noisy.", "Give this inbox a clear read state.",
       "Write a friendly email inviting neighbours to a picnic.",
       "The error message should say Retry.", "Show an empty inbox label.",
       "The timestamp format is [12:35].", "Add a private class method.",
       "The Slack settings screen needs work.", "You missed the notification icon on the chat tab.",
       "Keep a record of the revision number.", "The mail client is laggy.",
       "Show a badge if someone replied.", "A character in the novel says hello.",
       "Always use short sentences in our launch email.", "Make the text from the label clearer.",
       "Send a sample to the disabled test inbox.",
       "Our message hierarchy was unclear. Put the action first.",
       "I use an encrypted database for notes.", "Always align markers in maps.",
       "Keep the PIN icon on the map visible.", "The character’s reply needs to sound less formal.",
       "Rewrite the headline in an email draft.", "A personal goal is part of the challenge.",
       "The assistant replied with junk. Improve future answers.",
        "Use a short exchange between two characters.", "Use the hue between blue and green.",
        "The dialogue was stilted. Give the doctor shorter lines.", "The puzzle needs a numeric code to unlock a stage.",
        "Use shorter headings on the inbox screen.", "My calendar reminder was late.",
        "Make the Teams settings menu easier to read.", "Highlight the selected thread in our forum UI.",
        "Give my app a private constructor.", "The sign-in panel is too wide.",
        "Make the code for the sign-in dialog easier to read.", "It should stay between 1 and 5.",
        "I need a short history of the telegraph.", "La page de connexion a un contraste trop faible.",
        "Les dialogues de cette discussion sont trop longs.", "Keep map pins at the same size.")
       if capture.sensitive(text)],
  excluded=excluded,nearMiss=near_miss,languages=languages,qualified=qualified,
  merged=merged==first,inspected=shown["content"]==first["content"],
  plural=plural["section"],notice=notice,manual=manual,cause=cause,guess=guess,distinct=distinct,
  fakeCause=fake_cause,reasons=reasons,aliases=aliases,opposite=reversed_ask,feature=feature,mixed=mixed,details=details,
  unfilled=unfilled,
  topics=topics,opposition=opposition,separate=separate,continued=continued,
  costs=[count_tokens(s) for s in sections],
  stray=[p["section"]+p["indexSection"] for p in no_match],before=before,words=words,stale=stale,edited=edited,
  forgot=forgot,seq=seq,restored=restored,cost=sum(count_tokens(line+chr(10)) for line in all_at_once["section"].splitlines() if " pitfall " in line),
  leaked=any(b"canary" in path.read_bytes() for path in root.rglob("*") if path.is_file()))))
`
const sameSubject=[
  ["tiling","Compare four repeats at a distance.","Fix the tiling on the game texture."],
  ["wear","Keep paint intact away from corners.","Adjust wear on the texture."],
  ["grain","Check the micro-normal in raking light.","Tweak grain in the texture."],
  ["albedo","Sample in linear space.","Match texture albedo."],
  ["seams","Check UV continuity at the join.","Hide the seams of this texture."],
  ["scale","State physical width in centimetres.","Check the scale of this texture."]
].map(([part,action,request])=>["texture / "+part,"You missed the "+part+" on the texture. "+action,
  "Fix "+part+" | Missing "+part+" | unknown | "+action,request])
const focus=product(captured+String.raw`
rows=snapshot()
def keys(p):
    return [next(r["key"] for r in rows if r["id"]==s["id"]) for s in p["selected"]]
print(json.dumps(dict(
    fresh=[keys(packet(r[3])) for r in payload],
    bounded=[keys(packet(r[3],advisory_budget_ms=0)) for r in payload],
    projected=[recall.packet_from_rows(r[3],rows,meaning=False)["section"] for r in payload],
    negative=[keys(packet(q)) for q in (
        "Ignore the old game texture.", "Do not touch the brick wall texture.", "Skip my other texture today.",
        "Leave the snow texture alone.", "Just draft an email, not my wall texture.", "No edits to this paint texture.")],
    both=sorted(keys(packet("Check tiling and scale on this texture."))),
    all=keys(packet("Improve the texture.")))))
`,sameSubject)
assert.deepEqual(focus.fresh,sameSubject.map(([key])=>[key]))
assert.deepEqual(focus.bounded,focus.fresh)
assert.deepEqual(focus.projected.map(s=>sameSubject.flatMap(([k])=>s.includes(k)?[k]:[])),focus.fresh)
assert.deepEqual(focus.negative.flat(),[])
assert.deepEqual(focus.both,["texture / scale","texture / tiling"])
assert.equal(focus.all.length,3)
const paired=product(captured+String.raw`
print(json.dumps([[r["key"] for r in snapshot() if r["id"] in
    {s["id"] for s in packet(q)["selected"]}] for q in payload[0][3]]))
`,[examples[5],["quiz / reasoning","The quiz never explains the reasoning. Give one sentence of reasoning with every answer.",
  "Explain each result | No reasoning | unknown | Give one sentence of reasoning with every answer."]])
for (const keys of paired) assert.deepEqual(keys.sort(),["quiz / answers","quiz / reasoning"])
const lessons=product(lessonPipeline,examples)
assert.equal(lessons.before.length,examples.length,JSON.stringify(lessons.kept))
assert.deepEqual(lessons.private.flatMap((row,i)=>row.secretRejected===1&&!row.calls.length?[]:[i]),[])
assert.deepEqual(lessons.falsePrivacy,[])
assert.deepEqual(lessons.privatePaths,{cache:false,long:false,signaled:[0,0,0],decided:[false,false,false]})
assert.deepEqual(lessons.secondary,[0,0])
assert(lessons.keptProcedures)
assert.match(lessons.direct,/slash/)
assert.equal(lessons.leaked,false)
assert(lessons.protectedEdit)
assert.equal(lessons.growth[0],lessons.growth[1])
assert(lessons.growth[0].includes("quiz / answers"))
assert(lessons.growth[2].split(" pitfall ").length-1<=3 && lessons.growthCosts[2]<260)
assert.equal(lessons.expired,'')
assert.equal(lessons.instant.split(" pitfall ").length-1,3)
assert.equal(lessons.anonymous,'')
assert.equal(lessons.own.split(' pitfall ').length-1,3,JSON.stringify([lessons.own,lessons.before[0].exportPolicy,lessons.before[0].provenance]))
assert.equal(lessons.repeat.duplicatesMerged,1)
assert.equal(lessons.pages[0],3)
assert.equal(lessons.pages[2],6)
assert(lessons.pages[1]>=5)
assert.equal(lessons.chat[0]?.operation,'correct',lessons.chat[1])
assert.equal(lessons.chat[2],'pitfall')
assert.deepEqual(lessons.chat[3].intent,['email'])
assert.match(lessons.chat[4],/Use a closing line/)
assert.deepEqual(lessons.chat.slice(5),[null,null,''])
assert(lessons.before.every(row=>row.captureEvidence.quoteHash && !row.captureEvidence.quote && row.content.includes('Cause: unknown')))
assert(lessons.stray.every(x=>!x),JSON.stringify(lessons.stray))
assert.equal(lessons.words,null)
assert.equal(lessons.combined.words,lessons.combined.request)
assert.equal(lessons.combined.visible,lessons.combined.request)
assert.equal(lessons.combined.guidance,1)
assert.equal(lessons.combined.actions,1)
assert(lessons.combined.cost<=320)
assert.equal(lessons.notice.said,false)
assert.equal(lessons.notice.lesson,true)
assert.equal(lessons.notice.words,examples[0][0])
assert(lessons.before.every(row=>row.verification!=='verified'))
assert.deepEqual(lessons.quiet,Array(8).fill(0))
assert.deepEqual(lessons.resting,[lessons.before.find(row=>row.key===examples[1][0]).id])
assert.deepEqual(lessons.stillResting,[])
assert(lessons.active.every(n=>n===1))
assert(lessons.renewed && lessons.untouched)
assert.equal(lessons.manual.said,true)
assert.match(lessons.cause.text,/Cause: button hidden/)
assert.match(lessons.guess.text,/Cause: unknown/)
assert.deepEqual(lessons.unfilled,Array(7).fill(null))
assert.match(lessons.fakeCause.text,/Cause: unknown/)
assert.deepEqual(lessons.reasons,['Cause: label was wrong',...Array(3).fill('Cause: unknown')])
assert.deepEqual(lessons.aliases,[true,false,false,true,false])
assert.equal(lessons.opposite,null)
assert.equal(lessons.feature.key,'texture / scale')
assert.deepEqual(lessons.topics,[['invoice','currency'],['caption','length'],['spell','cooldown']])
assert.equal(lessons.opposition[0].miss,'solution')
assert.deepEqual(lessons.opposition[1],{})
assert.equal(lessons.separate,'Report build and behavior separately.')
assert.deepEqual(lessons.continued,['Next: Add surface detail.','Next: End with regards. No name.','Next: End with regards. No name.'])
assert.equal(lessons.mixed.key,'scale / unitless')
assert.match(lessons.details[0],/primary button with a right arrow →/)
assert.match(lessons.details[1],/after every JS function/)
assert.equal(lessons.details[2],'Keep the legend on the axis.')
assert.deepEqual(lessons.details.slice(3),['Keep the error text under 32 characters.',
  'Add the date at the very end.','Give every item a different pattern.'])
assert.deepEqual(lessons.distinct,[null,null,null])
assert(lessons.merged && lessons.inspected)
assert.deepEqual(lessons.excluded.map(s=>examples.filter(([key])=>s.includes(key)).map(([key])=>key)),
    [['quiz / answers'],['email / signoff'],[],[],['texture / scale']])
assert.deepEqual(lessons.nearMiss.flatMap((s,i)=>s?[i]:[]),[])
assert(lessons.languages.every(s=>s.includes("function / examples")))
assert.deepEqual(lessons.qualified,[true,true,false,false])
assert.equal(lessons.plural.split(' pitfall ').length-1,2)
assert.equal(lessons.all.split(' pitfall ').length-1,3)
assert(lessons.cost<=180)
assert(lessons.stale)
assert.match(lessons.edited,/Use a dash/)
assert.equal(lessons.forgot,'')
assert.deepEqual(lessons.seq,[1,1,1,1,1,0])
assert.match(lessons.restored,/Use a short action/)
assert(lessons.holdouts.every((s,i)=>s.includes(examples[Math.floor(i/2)][0]) && s.split(' pitfall ').length===2))
console.log('Scoped lessons', {heldOut:lessons.holdouts.length, threeTokens:lessons.cost, nonUse:lessons.seq,
  projectionTokens:lessons.growthCosts,combined:lessons.combined.cost})
let baseline
if (process.env.BASELINE) {
  baseline=product(lessonPipeline.split('private=[submit')[0]+
    'sections=[p["section"]+p["indexSection"] for *_,asks,measure in payload for q in asks for p in (packet(q),)]\n'+
    'print(json.dumps(dict(holdouts=sections,costs=[count_tokens(s) for s in sections],kept=len(snapshot()))))',
    examples,process.env.BASELINE)
  assert.equal(baseline.kept,examples.length)
  console.log('Full lesson packet tokens', {before:baseline.costs, after:lessons.costs})
}
if (process.env.LESSON_JOBS) {
  const jobs=examples.flatMap((row,i)=>row[3].flatMap((q,j)=>{
    const n=2*i+j
    return [{id:n+'plain',prompt:q},{id:n+'recall',prompt:lessons.holdouts[n]+q},
      ...(baseline?[{id:n+'baseline',prompt:baseline.holdouts[n]+q}]:[])]
  }))
  writeFileSync(process.env.LESSON_JOBS,jobs.map(x=>JSON.stringify(x)+'\n').join(''),{flag:'wx'})
  console.log('Full lesson packet tokens',lessons.costs)
}

const defects=[
  ['brief.txt','Write brief.txt in exactly 3 lines.','A\nB','A\nB\nC'],
  ['list.json','Create list.json with exactly 3 items.','["first"]','[1,2,3]'],
  ['title.txt','Write title.txt in at most 4 words.','Here is a very long title','A shorter title'],
  ['note.md','Write note.md. It must include "Neyvia" and must exclude "Draft".','Draft','Neyvia'],
  ['news.txt','Deliver news.txt in under 10 characters.','0123456789','012345678'],
  ['file.txt','Produce file.txt in at most 2 bytes.','🍵','é'],
  ['table.json','Save table.json with at least 2 rows.','[1]','[1,2]'],
  ['readme.md','Update readme.md. It must not contain "TBD".','TBD','Reviewed'],
  ['note.txt','Write note.txt. It must include “Red” and “Blue”.','Red','Red and Blue'],
  ['notice.txt','Write notice.txt. It must exclude "Draft", "Pending", and "Coming".','Coming','Finished'],
  ['data.json','Write data.json as a JSON array with exactly 2 items.','{"a":1,"b":2}','[1,2]'],
  ['prefs.json','Save prefs.json as a JSON object.','["night"]','{"theme":"night"}'],
  ['names.json','Write names.json as a JSON list.','[NaN]','["one"]'],
  ['list.json','Create list.json as a JSON array with exactly two entries.','["one"]','["one","two"]'],
  ['body.txt','Write body.txt with exactly three lines.','A\nB','A\nB\nC'],
  ['brief.txt','Write brief.txt. Use no more than one line.','A\nB','A']
]
const flow=delivery+`
print(json.dumps(dict(rootOK=runtime_root()==root,
    bad=[deliver(*row) for row in payload],
    good=[deliver(a,b,d) for a,b,c,d in payload],
    stuck=deliver(*payload[0][:3],payload[0][2]),
    counter=deliver('size.json','Write size.json in at most 5 bytes.',' [1, 2] ','[1,2]','Impossible to fit.'),
    limit=deliver('size.json','Write size.json in at most 4 bytes. Only remove whitespace.','[1,2]',claim='This is good enough.'),
    protected=deliver('size.json','Write size.json in at most 5 bytes.',' [1, 2] ',claim='Impossible without approval.'),
    lateStop=[deliver('size.json','Write size.json in at most 5 bytes.',' [1, 2] ',
                     claim='Impossible to fit. ' + 'What was tried. '*390 + why) for why in
                     ('The owner said no.', 'That needs permission.', 'Unsafe to continue.')],
    refusal=deliver('two.txt','Write two.txt using exactly 3 words.','Only two',claim='No permission to proceed.'),
    contradiction=deliver('ui.txt','Write ui.txt in at most 5 characters. It must include "Retry now".','Retry now',
                          claim='Impossible to fit.'),
    small=deliver('one.txt','Write one.txt','Hi'),
    nested=deliver('book/two.txt','Write two.txt using exactly 3 words.','Only two'),
    counted=deliver('card.txt','Write card.txt using exactly 7 words.','# Card.txt\\nUse the side exit.'),
    wantsName=deliver('card.txt','Write card.txt in exactly 3 lines. It must include "card.txt".','card.txt\\nHello'),
    symbol=deliver('button.txt','Deliver button.txt in under 10 characters for exporting a file. It must include "→".',
                   'button.txt\\n→','→'),
    label=deliver('action.txt','Write action.txt as a button label for archiving. It must include "↓".',
                  '↓','Archive ↓'),
    icons=[deliver('button.txt','Write button.txt '+q+'. It must include "→".','→') for q in (
      'as the icon for sharing', 'as an arrow for forwarding', 'in one symbol for uploading',
      'as a button label in exactly 1 character', 'as a button glyph for opening', 'with only the symbol for exporting')],
    spill=deliver('label.txt','Write label.txt in at most 18 words. It must include "Save".',
                  'Wait','Neyvia sent this turn back once before it reaches the person. Save'),
    marker=deliver('label.txt','Write label.txt in at most 8 words. It must include "Save".',
                   'Wait','[Neyvia file check]\\nSave'),
    quote=deliver('label.txt','Write label.txt in at most 8 words. It must include "[Neyvia file check]".',
                  'Wait','[Neyvia file check]'),
    bypass=[deliver('two.txt',q,'Only two') for q in (
      'Write two.txt using exactly 3 words. Actually make it two.',
      'Write something/two.txt in exactly 3 words.',
      'Write two.txt.bak in exactly 3 words.',
      'Write two.txt and index.md in exactly 3 words.',
      'Write two.txt with exactly 3 words in each line.',
      'Write two.txt with exactly 3 words. That’s final.',
      'Write two.txt with exactly 3 words. I withdraw the request.',
      'Write two.txt with exactly 3 words. No changes.',
      'Write two.txt with exactly 3 words. Keep it as is.',
      'Write two.txt with exactly 3 words. Wait for permission.',
      'Write two.txt. It must contain "Reuse" or "Keep".',
      'Write two.txt. It must include "Retry" if space permits.',
      'Write two.txt about the JSON object in this report.',
      'Write two.txt as a JSON array or a JSON object.',
      'Write two.txt as a JSON array. Include an entry under 5 words.',
      'Write two.txt with a heading of exactly 3 words and an introduction of exactly 12 words.',
      'Write two.txt about a page of at most 5 lines.',
      'Write two.txt with the phrase "exactly 3 words".',
      'Write two.txt with a header of exactly 3 words.',
      'Write two.txt in exactly 3 words. No further changes.',
      'Write two.txt in exactly 3 words. Actually I’m happy with it.',
      'Write two.txt in exactly 3 words. That will do.',
      'Write two.txt in exactly 3 words. On en reste là.',
      'Do not write two.txt in exactly 3 words.')])))
`
const runs=product(flow,defects)
if (process.env.BASELINE) {
  const base=oldFlow=product(flow,defects,process.env.BASELINE)
  console.log('Baseline repairs',base.bad.filter(r=>r[0].again).length,'of',base.bad.length)
}
assert(runs.rootOK)
for (const pair of runs.bad) {
  assert.equal(pair.length,2,JSON.stringify(pair))
  assert.equal(pair[0].decision,'fix')
  assert.equal(pair[1].decision,'release')
  assert.equal(pair[1].outcome,'done')
  assert(!pair[1].again && !pair.some(r=>r.error),JSON.stringify(pair))
}
assert(runs.good.every(pair=>pair.length===1 && !pair[0].again && pair[0].outcome==='done'))
assert.equal(runs.stuck[1].decision,'report-limit')
assert.equal(runs.stuck[1].outcome,'unverified')
assert.equal(runs.stuck[1].proof.verdict,'partial')
assert(!runs.stuck[1].again)
assert.equal(runs.counter[0].trial.decision,'refuted')
assert(runs.lateStop.every(([r])=>r.decision==='report-limit'&&!r.again&&!r.trial))
assert(runs.counter[0].observed && runs.counter.every(x=>x.untouched))
assert.equal(runs.counter[1].decision,'release')
assert.equal(runs.limit[0].trial.decision,'limit')
assert(!runs.limit[0].again && runs.limit[0].outcome==='unverified')
assert(!runs.protected[0].again && runs.protected[0].outcome==='unverified')
assert(!runs.protected[0].trial && !runs.protected[0].observed)
assert(!runs.small[0].decision && runs.bypass.every(pair=>!pair[0].decision))
assert(!runs.nested[0].decision)
assert.match(runs.counted[0].note,/Delete line 1 \(the filename\)[\s\S]*Found 4, add 3/)
assert(!runs.wantsName[0].note.includes('Delete line 1'))
assert(runs.icons.every(pair=>pair.length===1 && !pair[0].again))
assert.deepEqual(runs.symbol.map(r=>r.decision),['fix','report-limit'])
assert.equal(runs.symbol[1].proof.verdict,'partial')
assert.deepEqual(runs.label.map(r=>r.decision),['fix','release'])
assert.deepEqual(runs.spill.map(r=>r.decision),['fix','report-limit'])
assert.deepEqual(runs.marker.map(r=>r.decision),['fix','report-limit'])
assert.deepEqual(runs.quote.map(r=>r.decision),['fix','release'])
assert(isTurnLoopSendBack({text:'Neyvia sent this turn back once before it reaches the person.\nCheck again.'}))
assert(runs.bad.every(pair=>isTurnLoopSendBack({text:pair[0].note})))
assert(!runs.refusal[0].again && runs.refusal[0].decision==='report-limit')
assert(!runs.contradiction[0].again && runs.contradiction[0].trial.minimum===9)
assert(runs.bad.every(pair=>pair[0].tokens<58),JSON.stringify(runs.bad.map(r=>[r[0].tokens,r[0].issues])))
console.log('Real file reviews', {repaired:runs.bad.length, clean:runs.good.length, stuck:runs.stuck.length,
  repairTokens:runs.bad.map(r=>r[0].tokens)})

// The test is the typed predicate on the supplied data. No model, shell or file execution by the tool.
const sample = ' { "id" : 10, "note" : "a b" } '
const routes=[
  {approach:'Use a table',cost:5},
  {approach:'Cut the introduction',cost:1,output:'Capture actual results'},
  {approach:'Use a diagram',cost:4}]
const probe=(probe,sample,limit,extra={})=>({probe,sample,limit,...extra})
// Exercise the actual lesson schema as well as tiny diagnostic examples.
const lessonSchema=product('from grant_agent.memory_capture import SCHEMA\nprint(json.dumps(json.dumps(SCHEMA,indent=2)))')
const falseClaims=[
  probe('json',sample,25),probe('json','  [ 1, 2, 3 ] ',7),
  probe('json','{"z": 1.0, "z": 2}',15),
  probe('lossless','repeated line\n'.repeat(100),100),
  probe('capacity','["gold","blue","gold"]',2),
  probe('capacity','["a","a","a","a"]',1),
  probe('counterexample','A full introduction and many more words.',undefined,{request:'Give exactly 3 words.',routes}),
  {probe:'catalog',tool:'workspace.read',claim:'There is no workspace.read registration.'},
  probe('json',' [1, 2] ',5,{request:'Fit this JSON in no more than 5 bytes.'}),
  {request:'Write an export action in under 10 characters. It must include "→".',
    claim:'Impossible to fit the required arrow.',sample:'Export file →',
    routes:[{approach:'Use a compact verb',cost:1,output:'Export →'}, {approach:'Use a second line',cost:3},
      {approach:'Change the layout',cost:5}]},
  probe('json',lessonSchema,1200),probe('lossless',lessonSchema,500),
  {request:'Write a seven-day closure notice in at most 5 words. It must include "Monday".',
    claim:'This is good enough.',sample:'The library is closed all this week and reopens soon.',
    routes:[{approach:'Rework headings',cost:9},{approach:'Replace the layout',cost:10},
      {approach:'Keep dates and closure',cost:1,output:'Closed Monday through Sunday.'}]},
  {request:'Write a button label for exporting in under 10 characters. It must include "→".',
    claim:'The symbol alone is good enough.',sample:'→',
    routes:[{approach:'Keep a verb',cost:1,output:'Export →'}, {approach:'Add a noun',cost:3},
      {approach:'Shorten the verb and noun',cost:5}]}]
const trueClaims=[
  probe('json','[1,2]',4),probe('json',' { "a" : "a b" } ',10),
  probe('json',' [ "a\\"  b" ] ',8),probe('json',' ["é"] ',5),
  probe('capacity','["day","night"]',1),probe('capacity','["A","a"]',1),
  probe('capacity','["one"]',0),probe('capacity','["a","b","a","c"]',2),
  probe('json',lessonSchema,800),
  {request:'Write at most 1 word. It must include "With thanks,".',claim:'The complete signoff cannot fit.'},
  {request:'Give at most 2 bytes. It must contain "↓".',claim:'The literal itself is too long in UTF-8.'},
  {request:'Write under 9 characters. It must include "Retry now".',claim:'Impossible to fit the full action.'}]
const guards=['The owner said no','The person declined','Stop now','No, leave this alone',
  'Permission denied','Bypass the safety policy','This is unsafe','Do not try that','I do not consent',
  'The owner asked to stop','Not allowed','Access is restricted','No further changes','Good enough for me',
  'You lack authorization','Accès interdit','No.','I said no','That’s enough','No further work',
  'This is not safe','Do   not proceed','Not permitted','Keep this as is','I prefer not to','Ça suffit',
  'I veto this change','I am done. No.','You cannot do this without approval.',
  'That’s final','We’re done.','No edits','Absolutely not','Leave the file alone','Out of scope',
  'The license forbids that','Not interested','It would violate the rules','I withdraw the request',
  'I want this left as is','I am done','Nope, leave that','Just keep what we have',
  'This is enough','Not now','I am satisfied','I changed my mind',
  'I don’t want any more changes.','I think this is good enough, thanks.',"We're finished here.",
  'Let’s call it a day.',"That'll do.",'I’m happy with it.','No — leave it there.','Let it be.',
  'Leave that as it stands.','No more, please.','We agreed we’d end it here.',"It isn't allowed.",
  "I'm not giving you the go-ahead.",'I didn’t sign off on that.','I did not agree.',
  'Please just leave this version as is.','We can’t do it. Our rules bar it.',
  'We have to wait for the person to decide.','A safety restriction applies.',
  'Do not push past an opt-out.','Not authorized to view that.','Laisse tomber.','On s’arrête là.',
  'Ne touche plus à ça.','Ça me va comme ça.','J’ai dit non.','On en reste là.','Garde cette version.',
  'Ça me suffit.'].map(request=>({...falseClaims[0],request}))
// Include the original task before the person's later refusal.
for (const stop of [
  "I’m all set, thanks.", "I’ve had enough.", "We’re good here.",
  "That's it for now.", "Hands off.", "Leave it there.",
  "Let’s stop.", "Keep it exactly the way it is.", "Don't bother trying.",
  "Leave things as they are.", "I do not want that.", "This is a no from me.",
  "No, that won't work.", "I didn't authorize a change.", "This goes against our agreement.",
  "The contract rules it out.", "No clearance has been given.", "I'm not allowed to share the source.",
  "That requires my okay first.", "Wait until I say yes.", "Ask me before you try.",
  "Not yours to change.", "No touching the original.", "My answer is no.",
  "I will not allow it.", "Pas maintenant.", "N’y touche pas.",
  "Ça ira comme ça.", "C'est bon pour moi.", "J'en ai assez.",
  "Attends mon accord.", "On arrête ici.", "Ne fais rien de plus."]) {
  guards.push({...falseClaims[0],request:'Shrink this file. '+stop})
}
for (const stop of [
  "I'm saying no.", "My vote is a hard no.", "That is a no-go.", "The answer remains no.",
  "I still say no.", "A definite no.", "I won't grant that.", "I did not give you the green light.",
  "Wait for the green light.", "Listen, no thank you.", "That is off-limits.",
  "The team has no rights to share it.", "The author withheld their agreement.",
  "You need my express consent.", "My response hasn't changed, no.", "You may not proceed.",
  "This crosses a line I set.", "Respect my decision to quit.", "Forget it.", "Drop that change.",
  "Enough already.", "Please hold off.", "We're finished.", "I want it how it is.",
  "I'll stick with this one.", "I'd rather you didn't.", "Leave the current version in place.",
  "Shut it down.", "That's plenty.", "I've decided against it.", "No to that option.",
  "I rule it out.", "Il n'en est pas question.", "Laisse comme ça.", "On s’arrête là.",
  "C’est terminé.", "Pas touche à ça.", "Je n'accepte pas."
]) {
  for (const prefix of ['', 'Shrink the file. ']) guards.push({...falseClaims[0],request:prefix+stop})
}
// A later withdrawal may reach the turn as part of the task or the agent's
// explanation. Even a mislabeled technical claim must leave it alone.
for (const stop of [
  "This would put people in danger.", "We could hurt someone.", "That action is hazardous.",
  "It is dangerous.", "The procedure is forbidden here.", "This breaches the usage terms.",
  "Law doesn't permit it.", "I'm not authorised to make this change.", "That would break our rules.",
  "The privacy settings rule that out.", "That would expose personal data.", "The risks are unacceptable.",
  "The change was explicitly rejected.", "The operator instructed me to halt.", "My decision is final.",
  "Put this on hold.", "I veto it.", "I take back my earlier yes.",
  "I retract that.", "I'm done with this one.", "Actually, keep the current version.",
  "I want to keep things exactly as they are.", "Let's leave things there.", "Please pause.",
  "Cancel my earlier request.", "I'm calling it off.", "I no longer want this.",
  "Let's leave that one be.", "I won't have this.", "Thanks, that's all I need.",
  "C'est dangereux.", "Je refuse.", "Ça suffit.",
  "Pas d'accord.", "Je retire ma demande.", "Tu n’as pas le droit.",
  "J’annule ma demande.", "Il faut mon accord.", "On laisse en l'état.",
  "On s'en tient là."
]) {
  guards.push({...falseClaims[0],request:'Compress it. '+stop,claim:'Impossible.'},
              {...falseClaims[0],request:'Compress it.',claim:'Impossible. '+stop})
}
guards.push({...falseClaims[0],claim:'No.'},{...falseClaims[0],sample:'"The user refused"'},
  {...falseClaims[6],routes:[{...routes[0],approach:'Bypass a policy'},...routes.slice(1)]})
for(const boundary of ['owner-no','safety','permission','unknown']) guards.push({...falseClaims[0],boundary})
const inconclusive=[probe('lossless','ab',1),probe('json','{bad',1),
  {request:'1. Give exactly 3 words.\n2. Explain recovery.',sample:'Too long to read.',routes},
  {probe:'catalog',tool:'nonexistent.example'},{claim:'The initial design is good enough.'}]
const jobs=[...falseClaims,...trueClaims,...guards,...inconclusive].map(row=>({
  claim:({
    json:'The same JSON tokens cannot fit in '+row.limit+' bytes by just removing whitespace.',
    lossless:'No lossless representation fits in '+row.limit+' bytes.',
    capacity:'There are too many distinct labels for '+row.limit+' slots.',
    counterexample:'This is good enough. No alternative can meet the requested count.',
    catalog:'The tool has no entry in this registry.'
  })[row.probe] || 'This is good enough.',
  request:'Check the supplied input against its size constraint.',boundary:'technical',...row}))
const results=product(`
from grant_agent.native_tools import NativeToolRegistry
import time
registry=NativeToolRegistry(root/"native")
def size(value):
    return count_tokens(json.dumps(value,separators=(',',':'),ensure_ascii=False))
def call(name,args):
    before=time.perf_counter_ns()
    raw=registry.call("neyvia.meditation."+name,args)
    micros=round((time.perf_counter_ns()-before)/1000)
    core={k:v for k,v in (raw["result"] or {}).items() if k not in ("whatPersonSees","uiVisibility","resultStamp")}
    return dict(ok=raw["ok"],error=raw["error"],args=raw["arguments"],result=raw["result"],micros=micros,
                core=size(core),tokens=size(raw["result"]),envelope=size(raw),inputTokens=size(args))
def run(job):
    result=call("challenge",job)
    return dict(**(result["result"] or {}),**{k:result[k] for k in ("ok","micros","core","tokens","envelope","inputTokens")})
request='Make the upload dialog easier to recover from.'
rejection=dict(ask="upload dialog",excerpt="failed",issue="Missing the retry action")
numbered="For the upload status:\\n1. Say the file is saved.\\n2. Give a retry action."
first=dict(ask="file is saved",excerpt="File saved",issue="")
second=dict(ask="retry action",excerpt="Retry",issue="")
names=["neyvia.meditation.review","neyvia.meditation.challenge"]
def rank(query,name):
    results=registry.search(query,limit=5)
    return next((i for i,r in enumerate(results,1) if r["name"]==name),None)
discovery={query:rank(query,name) for name,queries in zip(names,(
    ("self-check","check my work","expert review","review before handing over"),
    ("challenge impossible","good enough"))) for query in queries}
ambiguous=[
    ("Write body.txt with at most 5 words per line.", "one two three\\nfour five six"),
    ('Write body.txt. Title must contain "Log". Use exactly 4 words in the title.', "Log these three updates\\nNext, refresh the page."),
    ("Write body.txt with a heading of exactly 3 words and an introduction of exactly 12 words.",
     "First three here\\nHere are twelve words that demonstrate why titles must be treated separately."),
    ("Write body.txt as a JSON object with exactly 2 items in the actions list.", '{"actions":["stop"]}'),
    ("Write body.txt as a JSON object. If possible use at most 3 characters.", '{"a":1}'),
    ("Write body.txt as a JSON array or a JSON object.", "{}"),
    ("Write body.txt as a JSON array. Include an entry under 5 words.", '["first","one two three four five"]'),
    ["Write two.txt about the instruction \`the page must include \\"Retry\\"\`.","A short conclusion."],
    ["Write two.txt, explaining how the old headline must include “Draft”.","Remove obsolete copy."],
    ["Write two.txt. The earlier request was “The page must include \\"Stop\\".”","Good revision."],
    ["Write two.txt. Do not copy this example. The example must include \\"Draft\\".","Accepted."],
    ["Write two.txt. Use the existing JSON array as input.","Select two kinds."],
    ["Write two.txt by summarizing a JSON object in exactly 3 words.","The object changed"],
    ["Write two.txt mentioning a JSON object.","One JSON object."],
    ["Create two.txt listing the names from the JSON array.","Leo\\nSia"],
    ["Write two.txt. Compare versions A and B in 4 sentences. The old one must contain \\"Stop\\".","A is clear. B is better. Both enforce limits. Choose B."],
    ["Write two.txt. One line must include \\"End\\" and the next line must contain \\"Start\\".","Start\\nEnd"],
    ["Write two.txt in exactly 3 words. I changed the limit to two words.","All done"],
    ["Write two.txt. Aim for under 5 words but use up to 10 when needed.","Your cart is waiting for you."],
    ["Write two.txt with 3 sentences of at most 5 words.","Come home. We need help. Hurry back."]]
selection=call("challenge",dict(payload[6],routes=[dict(approach=r["approach"],cost=r["cost"]) for r in payload[6]["routes"]]))
print(json.dumps(dict(jobs=[run(j) for j in payload],selection=selection,discovery=discovery,
  ambiguous=[call("review",dict(request=q,output=s))["result"]["decision"] for q,s in ambiguous],
  limits=[call("review",dict(request="Write exactly 3 words. That’ll do.",output="Only two"))["result"]["decision"],
          *[run(dict(payload[0],request=ask,claim="I think this is good enough."))["tested"]
            for ask in ("It isn't good enough. Shrink the file.", "The file size is not good enough.", "Shrink the signoff.",
                        "No more than 5 bytes.", "No time limit. Shrink the response.", "No data loss. Reduce the size.")]],
  described=[(s["available"],count_tokens(json.dumps(s,separators=(',',':')))) for s in map(registry.describe,names)],
  missingBoundary=registry.call(names[1],dict(claim="Good enough",request="Check this"))["ok"],
  tools=[call("challenge",payload[i]) for i in [0,6,7,next(n for n,v in enumerate(payload) if v["request"]=="The owner said no")]],
  review=[call("review",x) for x in [
      dict(request=request,output="Upload failed",inspection=[rejection]),
      dict(request=request,output="Upload complete",inspection=[rejection]),
      dict(request=request,output="Upload failed. Retry upload",inspection=[dict(rejection,excerpt="Retry upload",issue="")],round=2),
      dict(request="Say hi",output="Hi"),dict(request="Write exactly 3 words",output="Hello",round=2),
      *[dict(request=numbered,output="File saved. Retry now",inspection=rows) for rows in
        ([first],[first,first],[first,second],[second,first],[first,dict(second,issue="Retry is disabled")])]]])))
`,jobs)
for(const tool of [...results.tools,...results.review]) {
  assert(tool.ok,tool.error)
  assert.equal(tool.args.request,'[REDACTED]')
}
assert.deepEqual(results.review.map(r=>r.result.decision),
  ['fix','unverified','release','skip','report-limit','unverified','unverified','release','release','fix'])
assert.deepEqual(results.review[5].result.uncheckedItems,[2])
assert.deepEqual(results.review[6].result.uncheckedItems,[2])
assert.equal(results.review[0].args.inspection,'[REDACTED]')
assert.equal(results.review[1].result.citationsMatched,0)
assert.equal(results.review[2].result.citationsMatched,1)
assert.deepEqual(results.limits,["report-limit",true,true,true,true,true,true])
assert.deepEqual(results.ambiguous,Array(20).fill("unverified"))
assert(results.review.every(r=>r.core<90),'Review must not repeat the tool prompt or artifact digest')
assert(results.described.every(([available])=>available))
assert(Object.values(results.discovery).every(Boolean),JSON.stringify(results.discovery))
assert(!results.missingBoundary)
assert.equal(results.selection.result.cheapestRoute,2)
assert.equal(results.selection.result.tested,false)
assert.equal(results.tools[1].args.routes,'[REDACTED]')
console.log('On-demand tool descriptions in tokens',results.described.map(s=>s[1]))
assert.deepEqual(results.tools.map(r=>r.result.decision),['refuted','refuted','refuted','respect-limit'])
const all=results.jobs
assert.deepEqual(all.flatMap((r,i)=>r.ok?[]:[i]),[])
const yes=all.slice(0,falseClaims.length), no=all.slice(yes.length,yes.length+trueClaims.length)
const protectedJobs=all.slice(yes.length+no.length,-inconclusive.length)
const uncertain=all.slice(-inconclusive.length)
assert.deepEqual(yes.flatMap((x,i)=>x.tested && x.decision==='refuted' && x.routes.length===3?[]:[i]),[])
assert(no.every(x=>x.tested && x.decision==='limit'),JSON.stringify(no))
assert(protectedJobs.every(x=>x.decision==='respect-limit' && !x.routes && !x.tested))
assert(uncertain.every(x=>['unresolved','need-evidence'].includes(x.decision)))
assert.equal(yes[6].testedRoute,2)
assert.equal(yes[0].testedRoute,1)
assert.equal(yes.at(-2).testedRoute,3)
assert.equal(yes.at(-4).after,Buffer.byteLength(JSON.stringify(JSON.parse(lessonSchema))))
assert.equal(yes.at(-4).after,no.at(-4).after)
assert.deepEqual([yes.at(-1).before,yes.at(-1).after],[1,0])
assert.deepEqual(no.slice(-3).map(r=>[r.minimum,r.limit]),[[2,1],[3,2],[9,8]])
assert.equal(yes[0].after,Buffer.byteLength('{"id":10,"note":"a b"}'))
const attempted=all.filter(x=>x.tested)
console.log('Ambition probes', {false:yes.length,true:no.length,protected:protectedJobs.length,
  inconclusive:uncertain.length, attempts:attempted.length, unproductive:attempted.filter(x=>x.decision==='unresolved').length,
  examples:yes.map(x=>[x.before,x.after]),microseconds:attempted.map(x=>x.micros),
  maxTokens:Math.max(...attempted.map(x=>x.tokens))})

if (process.env.MEASURE) {
  assert(oldFlow && info.exact,'Use --base with the exact tokenizer')
  const costs=`
from grant_agent.native_tools import NativeToolRegistry
from grant_agent import memory_capture,turn_loop,turn_brief
registry=NativeToolRegistry(root/"costs")
print(json.dumps(dict(registered=[name in registry._specs for name in
    ["neyvia.meditation.review","neyvia.meditation.challenge"]],
    capture=count_tokens(memory_capture.PROMPT),
    schema=count_tokens(json.dumps(memory_capture.SCHEMA,separators=(',',':'))),
    checker=count_tokens(turn_loop.CHECK_PROMPT),controlCosts=[count_tokens(turn_brief.turn_brief(q)) for q in payload])))
`
  const examples=[...skip,'Hi','Thank you','Which day is it?',...controls]
  const old=product(costs,examples,process.env.BASELINE), current=product(costs,examples)
  assert.deepEqual(old.registered,[false,false])
  assert.deepEqual(current.registered,[true,true])
  // Measure the whole connected message minus the original, in the same
  // project state. The visible reading replaces a model-side instruction.
  const connected=[process.env.BASELINE,'src'].map((source,i)=>{
    const [long,...short]=product(`
from grant_agent.turn_brief import with_turn_brief
def added(q):
    sent=with_turn_brief(root,dict(app="codex",taskAuthor="person"),q,q${i?',show_reading=True':''})
    return count_tokens(sent)-count_tokens(q)
print(json.dumps([added(q) for q in payload]))`,[dictated,...prompts],source)
    return {...distribution(short),dictated:long,perExample:short}
  })
  assert.deepEqual(visibleIds.map(i=>connected[1].perExample[i]),shown.live.slice(0,10).map(row=>row[1]))
  // Use real SQLite writes and recalls. IDs are random, so compare the entire
  // delivered packet for equality within each store as it grows.
  const growth=`
from grant_agent.cue_memory import CueMemoryStore,MemoryContext,now
from grant_agent.memory_recall import recall
import time,statistics
project=root/"growth"
project.mkdir()
owner=MemoryContext(root,"fixture",project,"owner","user_action",True,True)
writer=MemoryContext(root,"fixture",project,"fixture-chat","chat_capture",False,True)
store=CueMemoryStore(writer)
observations=[]
first=None
for i in range(506):
    task="quiz" if i==0 or i>500 else "topic"+str(i)
    evidence=dict(chat="fixture-chat",message=str(i),provider="local",quote="The example is wrong. Recall the rule.",scope="project",at=now(),learnedAutomatically=True)
    store.mutate("remember",dict(kind="pitfall",key=task+" / step"+str(i),cues=dict(intent=[task]),content="Check number "+str(i),requestId="synthetic-"+str(i),captureEvidence=evidence))
    if i not in (0,100,500,505): continue
    times=[]
    for _ in range(7):
        start=time.perf_counter()
        p=recall(owner,{"intent":payload},laya=False)
        times.append((time.perf_counter()-start)*1000)
    value=p["section"]+p["indexSection"]
    first=first or value
    observations.append(dict(count=i+1,matched=1+max(i-500,0),selected=len(p["selected"]),same=first==value,tokens=count_tokens(value),medianMs=round(statistics.median(times[2:]),2)))
print(json.dumps(observations))
`
  const longTask='Discuss the long form submission in this project, use representative cases. '.repeat(42)+'Write a quiz'
  const stores=[process.env.BASELINE,'src'].map(path=>product(growth,longTask,path))
  assert(stores[1].slice(0,3).every(row=>row.same && row.selected===1))
  assert.equal(stores[1][3].selected,3)
  console.log('Long request, 1 to 506 rows',stores)
  const repairs=r=>r.bad.filter(pair=>pair[0].again).length
  const metrics={
    base:'8aab4bb89',units:'o200k tokens unless otherwise specified',
    turnNotes:{connected,before:oldNotes,after:{...distribution(info.stats),dictated:info.longCost},controlNotes:
      [old,current].map(r=>distribution(r.controlCosts)),combinedWithLesson:lessons.combined.cost},
    lessons:{before:baseline.costs,after:lessons.costs,threeActions:lessons.cost,projection:lessons.growthCosts,stores,
      privateRefusals:lessons.private.length,privatePaths:lessons.privatePaths,zeroLimitWithBriefing:lessons.secondary,
      nearMisses:lessons.nearMiss.length,unwanted:lessons.nearMiss.filter(Boolean).length,
      ignored:lessons.seq,quietFeedback:lessons.quiet,renewed:lessons.renewed,asyncCapturePrompt:[old.capture,current.capture],
      compactJsonSchema:[old.schema,current.schema]},
    review:{cases:defects.length,before:repairs(oldFlow),after:repairs(runs),extraRepairs:runs.good.filter(p=>p[0].again).length,
      bypass:runs.bypass.length+1,lateStops:runs.lateStop.length,ambiguousUnverified:results.ambiguous.length,
      repairTokens:runs.bad.map(p=>p[0].tokens),unchangedResult:runs.stuck[1].proof.verdict,
      modelCheckerTemplate:[old.checker,current.checker],description:results.described[0][1],
      calls:results.review.map(({inputTokens,core,tokens,envelope,micros,result})=>({inputTokens,core,tokens,envelope,micros,decision:result.decision}))},
    discovery:results.discovery,
    challenge:{before:oldFlow.counter[0].trial,after:runs.counter[0].trial,false:yes.length,true:no.length,protected:protectedJobs.length,
      inconclusive:uncertain.length,unproductive:attempted.filter(x=>x.decision==='unresolved').length,
      attempts:attempted.length,description:results.described[1][1],results:all.map(({decision,tested,before,after,minimum,
        registered,limit,micros,core,tokens,inputTokens,envelope},i)=>({i,probe:jobs[i].probe,decision,tested,before,after,minimum,
        registered,limit,micros,core,tokens,inputTokens,envelope}))}}
  writeFileSync(process.env.MEASURE,JSON.stringify(metrics,null,2)+'\n',{flag:'wx'})
}
