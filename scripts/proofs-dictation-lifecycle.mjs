#!/usr/bin/env node
// CL self-check of production capture with finite microphone/transport boundaries.
// No speech inference: the fixture controls permission timing and PCM delivery.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";
const repo = fileURLToPath(new URL("../", import.meta.url));
const bundle = await build({ entryPoints: [repo + "web/src/neyvia/next/nxDictation.js"], bundle: true, write: false,
  format: "esm", platform: "node", plugins: [{ name: "finite-capture-boundaries", setup(build) {
    build.onResolve({ filter: /nxApi\.js$/ }, () => ({ path: "api", namespace: "capture-proof" }));
    build.onResolve({ filter: /nxOsStore\.js$/ }, () => ({ path: "os", namespace: "capture-proof" }));
    build.onLoad({ filter: /.*/, namespace: "capture-proof" }, ({path}) => ({ contents: path === "api"
      ? 'export const backendBase=()=>""; export const desktopService=()=>""; export const isDesktopApp=()=>false; export const callNx=()=>{throw Error("Unexpected command")};'
      : 'export const getOs=()=>({}); export const subscribeOs=()=>()=>{};' }));
  }}] });
const { startDictation, releaseMicNow } = await import("data:text/javascript;base64," + Buffer.from(bundle.outputFiles[0].text).toString("base64"));
const nodes = [], requests = [], cases = [];
let permission, rejectPermission, stoppedTracks = 0;
globalThis.window = globalThis;
globalThis.document = { hidden: true };
globalThis.requestAnimationFrame = callback => { callback(); return 1; };
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { mediaDevices: { getUserMedia: () => new Promise((resolve,reject) => { permission=resolve;rejectPermission=reject; }) } } });
globalThis.AudioContext = class {
  state = "running";
  audioWorklet = { addModule: async () => {} };
  createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
  resume() { return Promise.resolve(); }
  suspend() { return Promise.resolve(); }
  close() { return Promise.resolve(); }
};
globalThis.AudioWorkletNode = class {
  constructor() { nodes.push(this); }
  port = { onmessage: null, postMessage: () => this.port.onmessage?.({ data: {pcm: new Int16Array(),level:0,final:true} }) };
};
globalThis.fetch = async (url,options) => {
  requests.push({url,bytes:options.body.byteLength});
  return {ok:true,json:async()=>({ok:true,data:{text:"Kept words.",segments:[{type:"text",text:"Kept words."}],stable:"Kept words.",provisional:"",final:true}})};
};
const stream = () => ({ active:true, getTracks:()=>[{stop:()=>stoppedTracks++}] });
const tick = () => new Promise(resolve=>setImmediate(resolve));
function capture(states,finals) { return startDictation({status:Promise.resolve({state:"ready"}),onState:state=>states.push(state),onLevel:()=>{},onPartial:()=>{},onFinal:answer=>finals.push(answer)}); }
try {
  for(const denied of [false,true]) {
    const states=[],finals=[];
    const recording=capture(states,finals);
    const finishing=recording.stop();
    recording.cancel();
    const canceledAt=states.length;
    if(denied)rejectPermission(Object.assign(Error("denied"),{name:"NotAllowedError"}));else permission(stream());
    await finishing;await tick();
    assert.equal(states.length,canceledAt,"Canceled capture published a late state");
    assert.equal(states.at(-1).status,"idle");
    assert.equal(finals.length,0);assert.equal(nodes.length,0);assert.equal(requests.length,0);
    releaseMicNow();
    cases.push({id:denied?"permission-denied-after-cancel":"permission-granted-after-cancel",ok:true,lateStates:0,transcriptionRequests:0});
  }
  const states=[],finals=[];
  const next=capture(states,finals);permission(stream());await tick();
  nodes.at(-1).port.onmessage({data:{pcm:new Int16Array(320),level:.2,final:false}});
  await next.stop();
  assert.equal(finals[0].text,"Kept words.");assert.equal(states.at(-1).status,"idle");assert.equal(requests.filter(r=>r.url.includes("/finish")).length,1);
  releaseMicNow();assert.equal(stoppedTracks,2);
  cases.push({id:"next-dictation-recovers",ok:true,finals:finals.length,stoppedTracks});
  console.log(JSON.stringify({ok:true,contracts:["dictation.capture.cancel-pending"],cases,boundary:"Production startDictation; finite microphone permission and PCM/HTTP responses, no provider inference"},null,2));
} finally { releaseMicNow(); }
