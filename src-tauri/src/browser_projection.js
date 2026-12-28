(() => {
  if (window !== window.top || location.protocol==='about:') return;
  const core=globalThis.__neyviaProjection;
  // External WebView2 pages do not have the shell's privileged Tauri IPC. Their own native
  // web-message channel carries only browser events, bound to this tab by the host. On a Mac a website has no channel
  // to the shell at all: what this script has to say waits here, and the shell comes and asks for it (drain).
  const waiting=[],write=JSON.stringify.bind(JSON);
  const emit=event=>{
    if(window.chrome?.webview?.postMessage){window.chrome.webview.postMessage(JSON.stringify({neyviaBrowserEvent:event}));return Promise.resolve();}
    if(event.type==='user_input'&&waiting.some(e=>e.type==='user_input'))return Promise.resolve();
    // Only the newest of several pictures in a row; a picture never moves past an action's result.
    const last=waiting[waiting.length-1];
    if(event.type==='projection'&&!event.actionId&&last?.type==='projection'&&!last.actionId)waiting.pop();
    waiting.push(event);if(waiting.length>50)waiting.shift();
    return Promise.resolve();
  };
  const drain=()=>write(waiting.splice(0));
  const visible = e => { const r=e.getBoundingClientRect(), s=getComputedStyle(e); return r.width>0 && r.height>0 && s.visibility!=='hidden' && s.display!=='none'; };
  const secret = e => core.secret(e) || e.type==='hidden' || /password|cc-number|cc-csc|one-time-code/.test(e.autocomplete||'') || /password|secret|token|api.?key/i.test(e.name||'');
  let paused=true,grantEpoch=0;
  // Text Paul typed into a rich editor and has not sent keeps the tab awake (Search, Forms.swift): trusted input on up
  // to 40 editable elements is remembered; a field's own value is compared with its default when the tab would sleep.
  const typedIn=[];
  document.addEventListener('input',e=>{const t=e.target;if(e.isTrusted&&t&&t.isContentEditable&&typedIn.length<40&&!typedIn.some(r=>r.deref()===t))typedIn.push(new WeakRef(t));},true);
  const unsaved=()=>typedIn.some(r=>{const e=r.deref();return Boolean(e&&e.isConnected&&e.isContentEditable&&(e.textContent||'').trim());});
  const grant=request=>{grantEpoch=request.epoch;paused=!request.enabled;};
  const snapshot=()=>{
    const value=core.snapshot(), records={};
    try {for(let i=0;i<localStorage.length;i++){
      const key=localStorage.key(i);
      if(/^neyvia\.app-factory\.[A-Za-z0-9._-]+\.(items\.v1|capability-runs\.v2)$/.test(key)){
        const raw=localStorage.getItem(key);
        if(raw.length<=512000&&Array.isArray(JSON.parse(raw)))records[key]=raw;
      }
    }}catch{}
    return {...value,localAppStorage:records};
  };
  const observe=actionId=>emit({type:'projection',actionId,projection:snapshot()});
  const perform=async (request,readback=false)=>{
    const before=snapshot(),row=before.elements.find(e=>e.id===String(request.element));
    const finish=result=>readback?result:emit({type:'action',actionId:request.id,ok:result.ok,result});
    if(paused||request.grantEpoch!==grantEpoch)return finish({ok:false,status:'paused_by_user',dispatched:false});
    if(before.authentication.required)return finish({ok:false,status:'auth_required',needs:'owner',dispatched:false});
    if(before.revision!==request.revision)return finish({ok:false,status:'stale_projection',revision:before.revision,dispatched:false});
    if(!row||row.secret||!row.enabled||!row.actions.includes(request.action))return finish({ok:false,status:'action_unavailable',dispatched:false});
    try{
      core.verify(before,before,request);
      core.act(request);
      const deadline=performance.now()+2000;
      let after,verification;
      do{
        await new Promise(resolve=>setTimeout(resolve,20));
        after=snapshot();verification=core.verify(before,after,request);
        if(verification.verified)break;
      }while(performance.now()<deadline);
      verification.beforeRevision=before.revision;verification.afterRevision=after.revision;
      if(!readback)await emit({type:'projection',projection:after});
      return finish({ok:verification.verified,status:verification.verified?'verified':'effect_unconfirmed',action:request.action,element:String(request.element),verification,observation:after});
    }catch(error){return finish({ok:false,status:'page_action_failed',message:String(error)});}
  };
  const reader = (actionId,readback=false) => {
    const deliver=event=>readback?event:emit(event);
    // Read the same live document and revision as observe; never serialize or execute article HTML.
    const projection=snapshot();
    if(document.readyState!=='complete' || !document.body) {
      return deliver({type:'action',actionId,ok:false,error:'This page is still loading. Wait for it to finish, then try Reader again.'});
    }
    const readable=e=>visible(e)&&!e.closest('[hidden],[aria-hidden="true"],[data-private],[data-secret],[contenteditable]');
    // Search's reader guess (Reader.swift prose()/best(), MIT, Copyright (c) 2026 Office Commun): the box with the most
    // paragraph letters, discounted by the share of it that is link text; between a box and one it holds, the smaller
    // wins unless the larger scores a quarter more (so an article's comments stay out).
    const prose=el=>{const ps=el.querySelectorAll('p');if(ps.length<2)return 0;let letters=0;for(const p of ps)letters+=(p.innerText||'').length;if(letters<400)return 0;
      const whole=(el.textContent||'').length;if(!whole)return 0;let inside=0;for(const a of el.querySelectorAll('a'))inside+=(a.textContent||'').length;return letters*(1-Math.min(inside/whole,1));};
    const best=()=>{let top=null,mark=0;for(const el of document.querySelectorAll('article,main,[role="main"],.post,.entry,.article,.content,#content,div,section')){
      const score=prose(el);if(!score)continue;if(!top){top=el;mark=score;continue;}
      if(top.contains(el)){if(score*1.25>mark){top=el;mark=score;}}else if(el.contains(top)){if(score>mark*1.25){top=el;mark=score;}}else if(score>mark){top=el;mark=score;}}
      return top&&readable(top)?top:null;};
    const source=best()||[...document.querySelectorAll('article')].find(readable)||[...document.querySelectorAll('main,[role=main]')].find(readable)||document.body;
    if(!readable(source)) {
      return deliver({type:'action',actionId,ok:false,error:'Reader cannot extract a private, hidden or editable page root. Show the page or open a readable article, then try again.'});
    }
    const clone=source.cloneNode(true), originals=[source,...source.querySelectorAll('*')], copies=[clone,...clone.querySelectorAll('*')];
    originals.forEach((e,i)=>{if(e!==source && (!visible(e)||e.matches('script,style,noscript,nav,aside,footer,form,input,textarea,select,button,iframe,object,embed,[hidden],[aria-hidden="true"],[contenteditable],[data-private],[data-secret],[role="complementary"],[role="navigation"],[role="banner"]')))copies[i].remove();});
    // A short box inviting you to a newsletter, set in the middle of the text, goes too (Reader.swift).
    for(const box of clone.querySelectorAll('[class*="newsletter" i]'))if(box.querySelectorAll('p').length<3)box.remove();
    const secrets=[...document.querySelectorAll('input,textarea')].filter(secret).map(e=>e.value).filter(Boolean).sort((a,b)=>b.length-a.length);
    const clean=s=>secrets.reduce((v,p)=>v.split(p).join('[redacted]'),String(s||'')).replace(/\s+/g,' ').trim();
    const blocks=[];let remaining=40000,truncated=false;
    const add=(type,raw)=>{const text=clean(raw);if(!text)return;if(blocks.length>=200||remaining<=0){truncated=true;return;}const bounded=text.slice(0,Math.min(4000,remaining));if(bounded.length<text.length)truncated=true;blocks.push({type,text:bounded});remaining-=bounded.length;};
    const candidates=[...clone.querySelectorAll('h1,h2,h3,p,li,blockquote,pre')];
    for(const e of candidates){if(e.querySelector('h1,h2,h3,p,li,blockquote,pre'))continue;add(/^H[1-3]$/.test(e.tagName)?'h':'p',e.textContent);}
    if(!blocks.length)add('p',clone.textContent);
    // The headline often sits above the article box (Search takes the page's h1 too).
    const title=clean(clone.querySelector('h1')?.textContent||[...document.querySelectorAll('h1')].find(visible)?.textContent||document.title).slice(0,1000);
    const text=blocks.map(b=>b.text).join('\n');
    if(!text)return deliver({type:'action',actionId,ok:false,error:'This page has no readable article text. Show the page or open an article, then try Reader again.'});
    return deliver({type:'reader',actionId,projection,reader:{revision:projection.revision,title,url:projection.url,blocks,paragraphs:blocks.filter(b=>b.type==='p').map(b=>b.text),text,truncated}});
  };
  const verifyNavigation=async (request,readback=false)=>{
    const after=snapshot();
    const verification=core.verify({revision:request.revision},after,request);
    verification.beforeRevision=request.revision;verification.afterRevision=after.revision;
    const result={ok:verification.verified,status:verification.verified?'verified':'effect_unconfirmed',verification,observation:after};
    if(readback)return result;
    await emit({type:'projection',projection:after});
    return emit({type:'action',actionId:request.id,ok:verification.verified,result});
  };
  const dom = request => {
    const current=snapshot();
    const values=[...document.querySelectorAll(request.selector)].slice(0,request.limit);
    const passwords=[...document.querySelectorAll('input')].filter(secret).map(e=>e.value).filter(Boolean);
    const mask=s=>passwords.reduce((v,p)=>v.split(p).join('[redacted]'),String(s||''));
    return {ok:true,revision:current.revision,url:location.href,elements:values.map(e=>({visible:visible(e),innerText:secret(e)?'[redacted]':mask(e.innerText).slice(0,40000),attributes:Object.fromEntries(request.attributes.map(a=>[a,secret(e)?'[redacted]':mask(e.getAttribute(a))]))}))};
  };
  const annotate = request => {
    const current=snapshot();
    if(paused || request.grantEpoch!==grantEpoch)return {ok:false,status:'paused_by_user'};
    if(current.revision!==request.revision)return {ok:false,status:'stale_projection'};
    const r=request.rectangle;
    if(!r || !['x','y','width','height'].every(k=>Number.isFinite(r[k]) && r[k]>=0 && r[k]<=100) || r.width<=0 || r.height<=0 || r.x+r.width>100 || r.y+r.height>100 || typeof request.comment!=='string' || request.comment.length>4000)return {ok:false,status:'invalid_annotation'};
    const overlay=document.createElement('div');
    overlay.setAttribute('data-neyvia-annotation-proof','true');
    Object.assign(overlay.style,{position:'fixed',zIndex:'2147483647',pointerEvents:'none',left:`${r.x}%`,top:`${r.y}%`,width:`${r.width}%`,height:`${r.height}%`,border:'3px solid #f2b84b',borderRadius:'8px',boxShadow:'0 0 0 9999px rgba(7,16,31,.34)',boxSizing:'border-box'});
    const label=document.createElement('span');label.textContent=request.comment.slice(0,120);
    Object.assign(label.style,{position:'absolute',left:'0',bottom:'100%',background:'#07101f',color:'#fff',padding:'6px 9px',font:'600 12px/1.35 system-ui'});
    overlay.appendChild(label);document.documentElement.appendChild(overlay);
    return {ok:true,rectangle:r,comment:request.comment};
  };
  // Paul's own marks on this page (plan 41 L4, view_marks.py): a tap marks one element, a drag draws a box; numbered
  // pins stay until he sends or clears them. Only his pane turns this on (an owner op). The page's own clicks and
  // scrolling by touch wait while marking is on; the wheel still scrolls. Nothing typed into a field is ever read.
  let marking=false,markHost=null,markLayer=null,markPins=null,markDraw=null,markStart=null,markList=[],markNext=1;
  const markPath=e=>{
    if(e.id&&document.querySelectorAll('#'+CSS.escape(e.id)).length===1)return '#'+CSS.escape(e.id);
    const test=e.getAttribute&&e.getAttribute('data-testid');
    if(test)return `[data-testid="${test.replace(/"/g,'\\"')}"]`;
    const parts=[];let node=e;
    while(node&&node.nodeType===1&&node!==document.documentElement&&parts.length<6){
      let part=node.tagName.toLowerCase();
      if(node.id&&document.querySelectorAll('#'+CSS.escape(node.id)).length===1){parts.unshift('#'+CSS.escape(node.id));break;}
      const parent=node.parentElement;
      if(parent){const same=[...parent.children].filter(c=>c.tagName===node.tagName);if(same.length>1)part+=`:nth-of-type(${same.indexOf(node)+1})`;}
      parts.unshift(part);node=parent;
    }
    return parts.join(' > ');
  };
  const markWords=e=>secret(e)?'':String(e.getAttribute('aria-label')||e.getAttribute('alt')||e.innerText||e.textContent||'').replace(/\s+/g,' ').trim();
  const markInfo=e=>{const r=e.getBoundingClientRect();return {tag:e.tagName.toLowerCase(),text:secret(e)||/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName)?'':String(e.innerText||e.textContent||'').replace(/\s+/g,' ').trim().slice(0,160),
    id:e.id||'',testId:e.getAttribute('data-testid')||'',role:e.getAttribute('role')||'',ariaLabel:e.getAttribute('aria-label')||'',alt:e.getAttribute('alt')||'',href:e.getAttribute('href')||'',
    classes:[...(e.classList||[])].slice(0,6),selector:markPath(e),rect:{x:Math.round(r.left),y:Math.round(r.top),w:Math.round(r.width),h:Math.round(r.height)}};};
  const markUnder=(x,y)=>{markLayer.style.pointerEvents='none';const e=document.elementFromPoint(x,y);markLayer.style.pointerEvents='auto';
    return e&&e!==document.documentElement&&e!==document.body&&e!==markHost?e:null;};
  const markCovered=area=>{
    markLayer.style.pointerEvents='none';
    const inside=[...document.querySelectorAll('a,button,input,select,textarea,img,svg,h1,h2,h3,h4,h5,h6,p,li,label,td,th,figcaption,blockquote,[role=button],[role=link],[role=img]')].filter(e=>{
      const r=e.getBoundingClientRect();return visible(e)&&r.left>=area.x-2&&r.top>=area.y-2&&r.right<=area.x+area.w+2&&r.bottom<=area.y+area.h+2;});
    const outer=inside.filter(e=>!inside.some(o=>o!==e&&o.contains(e)));
    const labels=[];outer.forEach(e=>{const w=markWords(e).slice(0,80);if(w&&!labels.includes(w)&&labels.length<8)labels.push(w);});
    let holder=outer[0]||null;while(holder&&!outer.every(e=>holder.contains(e)))holder=holder.parentElement;
    if(!holder||holder===document.body||holder===document.documentElement){const m=document.elementFromPoint(area.x+area.w/2,area.y+area.h/2);holder=m&&m!==document.body&&m!==document.documentElement&&m!==markHost?m:null;}
    markLayer.style.pointerEvents='auto';
    return {labels,element:holder};
  };
  // Where a mark is now (the page may have scrolled or reflowed): kept at the same place on its element.
  const markNow=m=>{
    const live=m.node&&m.node.isConnected,r=live?m.node.getBoundingClientRect():null;
    const point=live&&r.width&&r.height?{x:r.left+m.rel.x*r.width,y:r.top+m.rel.y*r.height}:{x:m.page.x-scrollX,y:m.page.y-scrollY};
    const area=m.area?(live&&m.areaRel&&r.width&&r.height?{x:r.left+m.areaRel.x*r.width,y:r.top+m.areaRel.y*r.height,w:m.areaRel.w*r.width,h:m.areaRel.h*r.height}
      :{x:m.area.x-scrollX,y:m.area.y-scrollY,w:m.area.w,h:m.area.h}):null;
    return {n:m.n,kind:m.kind,point,...(area?{area}:{}),scroll:{x:scrollX,y:scrollY},viewport:{w:innerWidth,h:innerHeight},
      element:live?markInfo(m.node):m.element,covered:m.covered,found:live?'element':'spot',url:location.href,title:document.title};
  };
  const markRender=()=>{
    if(!markPins)return;markPins.textContent='';
    markList.forEach(m=>{const now=markNow(m),at=now.area||now.point;
      if(now.area){const f=document.createElement('div');Object.assign(f.style,{position:'absolute',left:`${now.area.x+scrollX}px`,top:`${now.area.y+scrollY}px`,width:`${now.area.w}px`,height:`${now.area.h}px`,border:'2px solid #e8781e',borderRadius:'4px',background:'rgba(232,120,30,.08)'});markPins.appendChild(f);}
      const pin=document.createElement('div');pin.textContent=String(m.n);
      Object.assign(pin.style,{position:'absolute',left:`${at.x+scrollX}px`,top:`${at.y+scrollY}px`,width:'22px',height:'22px',margin:'-11px 0 0 -11px',borderRadius:'50%',background:'#e8781e',color:'#fff',border:'2px solid #fff',boxShadow:'0 1px 4px rgba(0,0,0,.35)',font:'700 12px/18px system-ui,sans-serif',textAlign:'center'});
      markPins.appendChild(pin);});
  };
  const markSetup=()=>{
    markHost=document.createElement('div');markHost.setAttribute('data-neyvia-marks','true');
    Object.assign(markHost.style,{position:'absolute',left:'0',top:'0',width:'0',height:'0',zIndex:'2147483647'});
    const root=markHost.attachShadow({mode:'closed'});
    markPins=document.createElement('div');Object.assign(markPins.style,{position:'absolute',left:'0',top:'0',pointerEvents:'none'});
    markLayer=document.createElement('div');Object.assign(markLayer.style,{position:'fixed',inset:'0',cursor:'crosshair',touchAction:'none',display:'none',background:'transparent'});
    markDraw=document.createElement('div');Object.assign(markDraw.style,{position:'fixed',border:'2px dashed #e8781e',background:'rgba(232,120,30,.10)',borderRadius:'4px',display:'none',pointerEvents:'none'});
    root.append(markPins,markLayer,markDraw);document.documentElement.appendChild(markHost);
    const box=(a,b)=>({x:Math.min(a.x,b.x),y:Math.min(a.y,b.y),w:Math.abs(a.x-b.x),h:Math.abs(a.y-b.y)});
    markLayer.addEventListener('pointerdown',e=>{e.preventDefault();markStart={x:e.clientX,y:e.clientY};markLayer.setPointerCapture(e.pointerId);});
    markLayer.addEventListener('pointermove',e=>{if(!markStart)return;const a=box(markStart,{x:e.clientX,y:e.clientY});Object.assign(markDraw.style,{display:'block',left:`${a.x}px`,top:`${a.y}px`,width:`${a.w}px`,height:`${a.h}px`});});
    markLayer.addEventListener('pointercancel',()=>{markStart=null;markDraw.style.display='none';});
    markLayer.addEventListener('wheel',e=>{markLayer.style.pointerEvents='none';const under=document.elementFromPoint(e.clientX,e.clientY);markLayer.style.pointerEvents='auto';
      e.preventDefault();(under&&under.closest('[style*="overflow"],*')||document.scrollingElement).scrollBy({left:e.deltaX,top:e.deltaY});scrollBy({left:0,top:0});},{passive:false});
    markLayer.addEventListener('pointerup',e=>{
      if(!markStart)return;const end={x:e.clientX,y:e.clientY},start=markStart;markStart=null;markDraw.style.display='none';
      if(markList.length>=12)return;
      const moved=Math.hypot(end.x-start.x,end.y-start.y)>10;
      if(moved){
        const area=box(start,end),found=markCovered(area),node=found.element,r=node&&node.getBoundingClientRect();
        markList.push({n:markNext++,kind:'area',node,element:node?markInfo(node):null,covered:found.labels,page:{x:area.x+area.w/2+scrollX,y:area.y+area.h/2+scrollY},
          rel:r&&r.width&&r.height?{x:(area.x+area.w/2-r.left)/r.width,y:(area.y+area.h/2-r.top)/r.height}:{x:.5,y:.5},
          area:{x:area.x+scrollX,y:area.y+scrollY,w:area.w,h:area.h},areaRel:r&&r.width&&r.height?{x:(area.x-r.left)/r.width,y:(area.y-r.top)/r.height,w:area.w/r.width,h:area.h/r.height}:null});
      }else{
        const node=markUnder(end.x,end.y);if(!node)return;const r=node.getBoundingClientRect();
        markList.push({n:markNext++,kind:'point',node,element:markInfo(node),covered:[],page:{x:end.x+scrollX,y:end.y+scrollY},
          rel:{x:r.width?(end.x-r.left)/r.width:.5,y:r.height?(end.y-r.top)/r.height:.5}});
      }
      markRender();
    });
    addEventListener('scroll',()=>{if(markList.length)markRender();},{passive:true});
    addEventListener('resize',()=>{if(markList.length)markRender();});
  };
  const marks=request=>{
    const mode=request&&request.mode;
    if(mode==='on'){if(!markHost)markSetup();marking=true;markLayer.style.display='block';}
    else if(mode==='off'){marking=false;if(markLayer)markLayer.style.display='none';}
    else if(mode==='clear'){markList=[];markNext=1;if(markPins)markPins.style.display='';markRender();}
    else if(mode==='remove'){markList=markList.filter(m=>m.n!==request.n);markRender();}
    // bare: the picture taken next shows the page itself; Neyvia draws its own numbered pin on the crop.
    else if(mode==='show'){if(markPins)markPins.style.display=request.bare?'none':'';const m=markList.find(x=>x.n===request.n);if(m&&m.node&&m.node.isConnected)m.node.scrollIntoView({block:'center',inline:'center',behavior:'instant'});else if(m)scrollTo({left:Math.max(0,m.page.x-innerWidth/2),top:Math.max(0,m.page.y-innerHeight/2),behavior:'instant'});markRender();}
    else if(mode!=='read')return {ok:false,status:'invalid_marks_mode'};
    return {ok:true,on:marking,url:location.href,title:document.title,scroll:{x:scrollX,y:scrollY},viewport:{w:innerWidth,h:innerHeight},marks:markList.map(markNow)};
  };
  const canEvaluate=request=>!paused&&request.grantEpoch===grantEpoch&&request.revision===snapshot().revision;
  Object.defineProperty(window,'__neyviaBrowser',{value:Object.freeze({observe,reader,perform,grant,verifyNavigation,snapshot,dom,annotate,marks,canEvaluate,unsaved,drain}),writable:false,configurable:false});
  let timer;
  const changed=()=>{clearTimeout(timer);timer=setTimeout(()=>observe(),60);};
  const ready=()=>{
    observe();
    const watch=doc=>{new MutationObserver(changed).observe(doc.documentElement,{subtree:true,childList:true,attributes:true,characterData:true});doc.addEventListener('input',changed,true);doc.addEventListener('change',changed,true);
      for(const frame of Array.from(doc.querySelectorAll('iframe'))){frame.addEventListener('load',()=>{try{if(frame.contentDocument)watch(frame.contentDocument);}catch(_){}changed();});try{if(frame.contentDocument?.documentElement)watch(frame.contentDocument);}catch(_){}}
      for(const type of ['pointerdown','keydown','wheel','drop'])doc.addEventListener(type,e=>{if(e.isTrusted){paused=true;emit({type:'user_input'});}},true);
    };watch(document);
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
})();
