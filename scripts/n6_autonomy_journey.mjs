// Owned local journey: real production components and backend; never contacts the live service.
import { build } from 'esbuild';
import { chromium } from 'playwright';
import { mkdir, writeFile, readdir } from 'node:fs/promises';
import { resolve, dirname, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const base = process.argv[2] || 'http://127.0.0.1:48500';
if (!/^http:\/\/127\.0\.0\.1:4850[01]$/.test(base)) throw Error('Only the autonomy scratch ports are allowed');
const proof = resolve(process.argv[3] || 'proof/n6-cloud/autonomy');
const allowed = resolve(repo, 'proof/n6-cloud');
const inside = path => { const rel = relative(allowed, resolve(path)); return rel && rel !== '..' && !rel.startsWith('..' + sep) && !resolve(rel).startsWith('\\\\'); };
if (!inside(proof)) throw Error('Proof must stay under proof/n6-cloud');
await mkdir(proof, { recursive: true });
const posix = path => resolve(repo, path).replaceAll('\\', '/');
const entry = `
import React from 'react'; import {createRoot} from 'react-dom/client';
import '${posix('web/src/neyvia/next/nxTokens.css')}';
import '${posix('web/src/neyvia/next/nxThemes.css')}';
import '${posix('web/src/neyvia/next/nxShell.css')}';
import {NxNightShift} from '${posix('web/src/neyvia/next/NxNightShift.jsx')}';
import {NxNewChat} from '${posix('web/src/neyvia/next/NxNewChat.jsx')}';
import {WelcomeStep} from '${posix('web/src/neyvia/next/NxOnboardingWelcome.jsx')}';
import '${posix('web/src/neyvia/next/nxOnboarding.css')}';
import {NxAgentsOverview} from '${posix('web/src/neyvia/next/NxAgentsOverview.jsx')}';
import {NxSidebar} from '${posix('web/src/neyvia/next/NxSidebar.jsx')}';
import {seedFromSnapshot} from '${posix('web/src/neyvia/next/nxOsStore.js')}';
import {loadList} from '${posix('web/src/neyvia/next/nxStore.js')}';
let root; window.n6Load = loadList; window.n6Seed=seedFromSnapshot;
window.n6Mount = kind => {
  root?.unmount(); root=createRoot(document.querySelector('#owned'));
  const no=()=>{};
  const component=kind==='welcome'?React.createElement(WelcomeStep,{basePack:null,onStatus:no,firstRun:false}):kind==='agents'?React.createElement(NxAgentsOverview,{onOpenChat:no}):kind==='board'?React.createElement(NxNightShift,{folders:[]}):kind==='new'?React.createElement(NxNewChat,{onStarted:id=>window.n6Started=id}):React.createElement(NxSidebar,{onSelect:no,onNewChat:no,onHome:no,onAction:no});
  root.render(component);
};`;
const built = await build({stdin:{contents:entry,resolveDir:repo,loader:'js'},outdir:resolve(proof,'bundle'),bundle:true,write:false,format:'iife',platform:'browser',target:'chrome120',jsx:'automatic',define:{'process.env.NODE_ENV':'"production"','import.meta.env':'{"DEV":false,"PROD":true,"MODE":"production"}'},logLevel:'silent'});
const js = built.outputFiles.find(file=>file.path.endsWith('.js')).text;
const css = built.outputFiles.find(file=>file.path.endsWith('.css'))?.text || '';
const browser = await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH || '/usr/bin/chromium',args:['--no-sandbox']});
const context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
const page=await context.newPage(); page.setDefaultTimeout(90000);
const report={base,startedAt:new Date().toISOString(),engine:'Production components on owned scratch backend, no API mocks',checks:[],errors:[]};
page.on('pageerror',error=>report.errors.push(String(error.stack || error)));
const save=()=>writeFile(resolve(proof,process.argv.includes('--failure')?'failure-path.json':'journey.json'),JSON.stringify(report,null,2));
const command = async(command,payload={})=>{
  const response=await context.request.post(`${base}/api/backend`,{data:{command,payload},timeout:180000});
  const body=await response.json(); if(!response.ok()||body.ok===false)throw Error(`${command}: ${JSON.stringify(body)}`);
  return body.data??body;
};
try {
 await page.goto(`${base}/api/health`,{timeout:60000});
 const login=await context.request.post(`${base}/api/auth/local-session`,{data:{}});
 if(!login.ok())throw Error(`Scratch local session refused: ${login.status()}`);
 await page.setContent(`<html><head><meta charset="utf-8"><style>${css}</style><style>html,body{margin:0}#owned{height:100vh;background:var(--nx-bg);color:var(--nx-text);overflow:auto}</style></head><body><main id="owned" class="nx" data-nx-theme="dark"></main></body></html>`);
 await page.evaluate(url=>{window.__FLUXIO_BACKEND_URL__=url;},base);
 await page.addScriptTag({content:js});
 if(process.argv.includes('--failure')) {
   await page.evaluate(()=>window.n6Mount('new'));
   await page.getByRole('button',{name:'No project',exact:true}).click();
   await page.getByRole('textbox',{name:'First message'}).fill('Write a short greeting.');
   await page.getByText(/Choose a writable project folder before sending/).waitFor();
   for(const theme of ['light','dark','star']) {
     await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
     await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`no-project-unavailable-${theme}.png`)});
   }
   report.checks.push({name:'pre-send-storage-failure',ok:await page.getByRole('button',{name:'Start chat',exact:true}).isDisabled(),text:await page.locator('#owned').innerText()});
 } else {
 await page.evaluate(()=>window.n6Mount('board'));
 const form=page.getByRole('form',{name:'What should be done next'});
 await form.waitFor();
 await form.getByRole('button',{name:'When it starts'}).click();
 await page.getByRole('menu').getByText('Tonight from 23:00',{exact:true}).click();
 for(const theme of ['light','dark','star']) {
   await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
   await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`handoff-${theme}.png`)});
 }
 report.checks.push({name:'handoff-choice',ok:(await form.innerText()).includes('Tonight from 23:00'),text:await form.innerText()}); await save();
 await page.getByRole('button',{name:'More for this list'}).click();
 await page.getByRole('menuitem',{name:'Limits and quiet hours'}).click();
 for(const theme of ['light','dark','star']) {
   await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
   await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`budget-${theme}.png`)});
 }
 await page.evaluate(()=>{localStorage.removeItem('nx.new.folder');window.n6Mount('new');});
 await page.getByRole('button',{name:'No project',exact:true}).click();
 await page.getByRole('textbox',{name:'First message'}).fill('N6 no-project chat: reply with one short greeting. Do not run tools, read credentials, or change files.');
 await page.getByRole('button',{name:'Start chat',exact:true}).waitFor();
 for(const theme of ['light','dark','star']) {
   await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
   await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`no-project-new-${theme}.png`)});
 }
 report.checks.push({name:'folderless-send-enabled',ok:await page.getByRole('button',{name:'Start chat',exact:true}).isEnabled()}); await save();
 if(process.argv.includes('--run')) {
   await page.getByRole('button',{name:'Start chat',exact:true}).click();
   try{await page.waitForFunction(()=>window.n6Started,{timeout:180000});report.nativeUiChat=await page.evaluate(()=>window.n6Started);}
   catch(error){report.nativeUiStartError=String(error);report.nativeUiText=await page.locator('#owned').innerText();}
   await save();
 }
 await page.evaluate(()=>window.n6Load({query:'',fresh:true}));
 const stateResponse=await context.request.get(`${base}/api/ui/state`); const snapshot=await stateResponse.json();
 await page.evaluate(snapshot=>window.n6Seed(snapshot.data||snapshot),snapshot);
 await page.evaluate(()=>window.n6Mount('sidebar'));
 await page.getByText('Pocket notes (setup only)',{exact:true}).first().waitFor();
 for(const theme of ['light','dark','star']) {
   await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
   await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`no-project-lanes-${theme}.png`)});
 }
 const clear=page.getByRole('button',{name:'Clear',exact:true});
 if(await clear.count())await clear.click();
 await page.getByText('No project',{exact:true}).first().waitFor();
 for(const theme of ['light','dark','star']) {
   await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
   await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`no-project-sidebar-${theme}.png`)});
 }
 report.checks.push({name:'real-projectless-sidebar',ok:!(await page.locator('#owned').innerText()).toLowerCase().includes('no chats yet'),text:await page.locator('#owned').innerText()}); await save();
 for(const kind of ['welcome','agents']) {
   await page.evaluate(kind=>window.n6Mount(kind),kind);
   await page.waitForTimeout(1500);
   if(kind==='agents')await page.getByRole('heading',{name:'What needs you and what’s working'}).waitFor();
   for(const theme of ['light','dark','star']) {
     await page.locator('#owned').evaluate((node,theme)=>node.dataset.nxTheme=theme,theme);
     await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,`${kind}-${theme}.png`)});
   }
 }
 report.providerOptions={};
 for(const app of ['neyvia','codex','claude-code','opencode']) {
   try{const options=await command('connected_provider_options_command',{app});report.providerOptions[app]={models:options.models?.map(({id,label})=>({id,label})),permissionModes:options.permissionModes,transports:options.transports,noProject:options.noProject,unavailable:options.unavailable};}
   catch(error){report.providerOptions[app]={error:String(error)};}
   await save();
 }
 }
 report.completedAt=new Date().toISOString();
} catch(error) {report.failure=String(error.stack||error);await page.waitForTimeout(350);
     await page.screenshot({path:resolve(proof,'journey-failure.png')}).catch(()=>{});}
finally {await save();await browser.close();}
console.log(JSON.stringify(report));
if(report.failure||report.errors.length||report.checks.some(check=>!check.ok))process.exitCode=1;
