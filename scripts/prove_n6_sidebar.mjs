// Executable CL acceptance cases, never a second implementation of state rules.
import assert from 'node:assert/strict';
import { liveWork, inlineQuestion } from '../web/src/neyvia/next/nxLiveWorkModel.js';
import { calmLanes } from '../web/src/neyvia/next/nxCalmSidebarModel.js';
import { runningRows } from '../web/src/neyvia/next/nxAgentsOverviewModel.js';
const now=Date.parse('2026-11-06T12:00:00Z');
const stamp=delta=>new Date(now-delta).toISOString();
const row=(id,patch={})=>({id,title:id,status:'idle',updated_at:stamp(1000),workObservedAt:now,attention:{relevant:false},...patch});
const leaf=session=>({session,place:{group:'project',project:'Atlas',path:'/projects/Atlas'},state:'ok'});
const old=Array.from({length:5},(_,i)=>row(`old-${i}`,{status:'waiting_input',updated_at:stamp(7*86400000)}));
const asked=row('real-question',{status:'waiting_input',attention:{relevant:true,requestId:'q',text:'Which device?'}});
const stale=row('old-plan-choice',{status:'waiting_input',attention:{relevant:false,reason:'A newer turn replaced this request.'},loadedThread:{pendingRequest:{requestId:'old'}}});
const working=row('new-working',{status:'working',updated_at:'2026-11-06T12:58:00+01:00',run:{state:'running',updatedAt:stamp(1000),startedAt:stamp(60000),workObservedAt:now}});
const pinned=row('pinned',{pinned:true,status:'working'});
const done=row('done',{last_run_state:'completed'});
const tree={pinned:[leaf(pinned)],needsYou:[leaf(asked)],projects:[{name:'Atlas',sessions:[...old,stale,working,done].map(leaf)}],noFolder:{images:[],quick:[],other:[]}};
const lanes=calmLanes(tree,{now});
assert.deepEqual(lanes.needsYou.map(l=>l.session.id),['real-question']);
assert.deepEqual(lanes.working.map(l=>l.session.id),['new-working']);
assert.deepEqual(lanes.pinned.map(l=>l.session.id),['pinned']);
assert.deepEqual(lanes.done.map(l=>l.session.id),['done']);
assert.equal(lanes.projects.flatMap(p=>p.sessions).length,6);
assert.equal(liveWork(stale,null,stale.loadedThread,{now}).kind,'idle');
// A newer inventory poll cannot override a fresh run's earlier actual event clock.
assert.equal(liveWork({status:'idle',status_since:new Date(now+1000).toISOString(),workObservedAt:now},
 {state:'running',updatedAt:new Date(now-1000).toISOString(),workObservedAt:now},null,{now}).kind,'working');
assert.equal(liveWork(row('race',{workObservedAt:now+100}),working.run,null,{now}).moving,true);
assert.equal(liveWork(row('stop',{status:'working'}),{state:'cancelled',updatedAt:stamp(100),workObservedAt:now},null,{now}).moving,false);
assert.equal(liveWork(row('quiet',{status:'working',inventory_stale:true}),null,null,{now}).label,'Updates delayed');
const running=runningRows({nodes:[...old.map(s=>({id:s.id,state:'waiting',lastActivityAt:s.updated_at})),
 {id:'q',state:'waiting',requestOpen:true,lastActivityAt:stamp(1000)}, {id:'r',state:'working',lastActivityAt:stamp(1000)},
 {id:'stale',state:'waiting',requestOpen:false,attention:{relevant:false}}]},now);
assert.equal(running.counts.needs,1);assert.equal(running.counts.olderNeeds,0);assert.equal(running.counts.working,1);
// Same provider clocks expressed in different offsets, numeric epochs and turn items sort by actual time.
const ordered=calmLanes({pinned:[],needsYou:[],projects:[{name:'Atlas',sessions:[
 row('a',{status:'working',updated_at:'2026-11-06T12:30:00+01:00'}),
 row('b',{status:'working',updated_at:'2026-11-06T11:45:00Z'}),
 row('c',{status:'working',updated_at:'2026-11-06T10:00:00Z',loadedThread:{items:[{at:'2026-11-06T11:50:00Z'}]}})
].map(leaf)}],noFolder:{images:[],quick:[],other:[]}},{now});
assert.deepEqual(ordered.working.map(l=>l.session.id),['c','b','a']);
console.log(JSON.stringify({ok:true,contracts:['sidebar.activity.ordering'],checks:['five old idle chats never wait','real request first','stale plan demoted','pinned first and once','quiet chats keep project','done from real completion','poll cannot end a run','stop has no working grace','failed observations are delayed','older needs count zero','event clocks order across offsets']},null,2));

assert.equal(liveWork(row('external-next',{status:'working',last_user_at:stamp(100)}),
  {state:'completed',updatedAt:stamp(2000),workObservedAt:now},null,{now}).moving,true);

const attention={relevant:true,kind:'question',requestId:'current'};
const request={kind:'question',requestId:'current'};
assert.equal(inlineQuestion(attention,request),request);
assert.equal(inlineQuestion({...attention,relevant:false},request),null);
assert.equal(inlineQuestion(attention,{...request,requestId:'superseded'}),null);
assert.equal(inlineQuestion({...attention,kind:'approval'},{...request,kind:'approval'}),null);

const {openWindow,placeWindow,moveBubble,closeWindow,windowKey}=await import('../web/src/neyvia/next/nxPlacementModel.js');
const original={type:'pane',kind:'agents',target:''};
const question={type:'pane',kind:'question',target:JSON.stringify({sessionId:'chat',requestId:'current'})};
let windows=openWindow([],original);windows=openWindow(windows,question,{placement:'bubble'});
const key=windowKey(question);assert.equal(windows.length,2);assert.equal(windows.find(w=>w.id===key).peek,true);
windows=openWindow(windows,question);assert.equal(windows.length,2);
windows=moveBubble(windows,key,0,.5);assert.equal(windows.find(w=>w.id===key).desc.target,question.target);
windows=placeWindow(windows,key,'side');assert.equal(windows.find(w=>w.id===key).desc.target,question.target);
windows=closeWindow(windows,key);assert.equal(windows.length,1);assert.equal(windows[0].desc.kind,'agents');
