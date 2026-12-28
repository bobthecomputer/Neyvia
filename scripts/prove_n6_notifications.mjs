// Real service-worker handler (notification-worker.js, shared by both workers) in a confined event harness; no OS notification proof claimed.
import vm from 'node:vm';
import fs from 'node:fs';
import assert from 'node:assert/strict';
import {notificationReply, notificationActions} from '../web/src/neyvia/next/nxNotificationReplyModel.js';
const packet={sessionId:'chat',runId:'run',requestId:'current',questionId:'device',choices:['Phone','Desktop']};
assert.equal(notificationReply(packet,'question-choice-1').response.answers.device,'Desktop');
assert.equal(notificationReply(packet,'question-choice-9'),null);assert.equal(notificationReply(null,'question-choice-0'),null);
assert.deepEqual(notificationActions(packet).map(row=>row.title),['Phone','Desktop']);
const handlers={},posted=[],notices=[],messages=[];let opened=0,focused=0,fail=false;
const clients={matchAll:async()=>[{postMessage:value=>messages.push(value),focus:()=>{focused++},navigate:()=>{opened++}}],openWindow:()=>{opened++}};
const context={self:{addEventListener:(name,fn)=>{handlers[name]=fn},registration:{scope:'https://neyvia.local/',showNotification:async(...args)=>notices.push(args)},clients},clients,
  URL,console,caches:{},fetch:async(url,options)=>{posted.push({url,...JSON.parse(options.body),credentials:options.credentials});return{ok:!fail,json:async()=>fail?{ok:false,error:'The run that asked has ended.'}:{ok:true,data:{state:'running'}}}}};
vm.runInNewContext(fs.readFileSync(new URL('../web/public/notification-worker.js',import.meta.url),'utf8'),context);
async function click(action,reply=packet){let task;handlers.notificationclick({action,notification:{data:{reply,url:'/control'},close(){}},waitUntil:value=>{task=value}});await task;}
await click('question-choice-0');assert.equal(posted.length,1);assert.equal(posted[0].command,'connected_session_answer_command');assert.equal(posted[0].payload.requestId,'current');assert.equal(posted[0].payload.response.answers.device,'Phone');assert.equal(posted[0].credentials,'include');assert.equal(opened+focused,0);assert.equal(messages[0].type,'neyvia:question-answered');
fail=true;await click('question-choice-1');assert.equal(notices.at(-1)[0],'Answer wasn’t sent');assert.match(notices.at(-1)[1].body,/has ended/);assert.equal(opened+focused,0);
await click('question-choice-7');assert.equal(posted.length,2,'Unknown choice must not send any answer');assert.equal(opened+focused,0);
console.log(JSON.stringify({ok:true,boundary:'Original service-worker handler, confined platform and network interfaces; native OS delivery is not exercised',checks:['exact question identity and chosen text','one authenticated answer command','no app window opened or focused','successful reply informs existing windows','stopped-run reply reports rejection','unknown choice sends nothing']},null,2));
