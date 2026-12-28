/* Facts from the delivered viewport. No repairs, model, window, or inferred intent. */
() => {
  const box = r => ({x:r.x,y:r.y,w:r.width,h:r.height});
  const intersect = (a,b) => ({x:Math.max(a.x,b.x),y:Math.max(a.y,b.y),
    w:Math.max(0,Math.min(a.x+a.w,b.x+b.w)-Math.max(a.x,b.x)),
    h:Math.max(0,Math.min(a.y+a.h,b.y+b.h)-Math.max(a.y,b.y))});
  const viewport={x:0,y:0,w:innerWidth,h:innerHeight}, nodes=[];
  const color = s => (s.match(/[\d.]+/g)||[]).map(Number);
  const luminance = c => c.slice(0,3).map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4;})
    .reduce((sum,x,i)=>sum+x*[.2126,.7152,.0722][i],0);
  // What a person can scroll to is neither cut nor lost, but only in the direction that scrolls.
  const scrollsX=e=>/auto|scroll/.test(getComputedStyle(e).overflowX)&&e.scrollWidth>e.clientWidth+1;
  const scrollsY=e=>/auto|scroll/.test(getComputedStyle(e).overflowY)&&e.scrollHeight>e.clientHeight+1;
  for(const e of [...document.querySelectorAll('body *')].slice(0,4000)) {
    const s=getComputedStyle(e), b=box(e.getBoundingClientRect());
    if(s.display==='none'||s.visibility!=='visible'||+s.opacity===0||!b.w||!b.h) continue;
    if(e.matches('script,style,meta,link')) continue;
    const control=e.matches('button,input:not([type=hidden]),select,textarea,[role=button],a[href]') && !e.disabled;
    const textNodes=[...e.childNodes].filter(n=>n.nodeType===3&&n.textContent.trim());
    const text=textNodes.map(n=>n.textContent).join(' ').trim();
    const expected=e.hasAttribute('data-content-expected')||e.hasAttribute('data-eyes-content');
    const image=e.tagName==='IMG';
    if(!text&&!control&&!expected&&!image) continue;
    const visible=intersect(b,viewport), inView=visible.w>0&&visible.h>0;
    // Scrolled reading content is valid. Horizontal overflow, fixed UI and explicitly
    // viewport-bound deliverables have a measurable viewport contract.
    const viewportBound=s.position==='fixed'||e.hasAttribute('data-eyes-viewport');
    const node={id:e.id||`eyes-${nodes.length}`,kind:control?'control':image?'image':expected?'content':'text',
      attributes:{text:e.matches('input[type=password]')?'':text.slice(0,512),bounds:b},
      measurements:{source:'rendered-dom',control,inView,viewportBound,expectedContent:expected,
        intentional:!!e.closest('[data-eyes-on-purpose~="overlap"],[data-on-purpose~="overlap"]')}};
    const m=node.measurements;
    // limit: where the text may lie; shown: what of it can be seen before anybody scrolls.
    const all={x:-1e8,y:-1e8,w:2e8,h:2e8};let limit=viewportBound?viewport:all,shown=viewport,x=true,y=true;
    for(let a=e;a&&a!==document.body;a=a.parentElement) {
      const cs=getComputedStyle(a),ab=box(a.getBoundingClientRect());
      const across={...all,x:ab.x+a.clientLeft,w:a.clientWidth},down={...all,y:ab.y+a.clientTop,h:a.clientHeight};
      x=x&&!scrollsX(a);y=y&&!scrollsY(a);
      if(/hidden|clip|auto|scroll/.test(cs.overflowX)) {shown=intersect(shown,across);if(x)limit=intersect(limit,cs.textOverflow==='ellipsis'?{...across,w:1e8}:across);}  // an end marked with dots is meant
      if(/hidden|clip|auto|scroll/.test(cs.overflowY)) {shown=intersect(shown,down);if(y)limit=intersect(limit,down);}
      if(cs.position==='fixed')break;
    }
    if(x) limit=intersect(limit,{...all,x:0,w:innerWidth});
    m.skipLink=e.matches('a[href^="#"]:not([href="#"]):not([href^="#/"])');
    m.outside=Math.max(0,x?-b.x:0,x?b.x+b.w-innerWidth:0,viewportBound?-b.y:0,viewportBound?b.y+b.h-innerHeight:0);
    if(!inView&&!viewportBound&&b.y>=innerHeight) continue;
    let clipped=0,overflow=0,covered=0,sampled=0;
    for(const tn of textNodes) {
      const range=document.createRange();range.selectNodeContents(tn);
      for(const r of range.getClientRects()) {
        clipped=Math.max(clipped,limit.x-r.x,r.right-limit.x-limit.w,limit.y-r.y,r.bottom-limit.y-limit.h);
        overflow=Math.max(overflow,b.x-r.x,s.textOverflow==='ellipsis'?0:r.right-b.x-b.w,b.y-r.y,r.bottom-b.y-b.h);
        const rb=intersect(box(r),shown);
        if(!rb.w||!rb.h) continue;
        for(let x=rb.x+Math.min(2,rb.w/2);x<rb.x+rb.w;x+=Math.max(3,rb.w/24)) {
          const y=rb.y+rb.h/2;
          const hit=document.elementsFromPoint(x,y).find(h=>h!==e&&!e.contains(h)&&!h.contains(e));
          sampled++;
          if(hit) {
            const hs=getComputedStyle(hit), fill=color(hs.backgroundColor);
            // A behind-element sibling and a transparent hit plane hide no content.
            const stack=document.elementsFromPoint(x,y), front=stack.indexOf(hit)<stack.indexOf(e);
            if(front&&(+hs.opacity)>.1&&((fill[3]??1)>.15||hit.innerText?.trim()||hit.matches('img,canvas,svg'))) {
              covered++;
              if(hit.closest('[data-eyes-on-purpose~="overlap"],[data-on-purpose~="overlap"]')) m.intentional=true;
            }
          }
        }
      }
    }
    const open=intersect(b,shown);
    if(control&&open.w&&open.h) {
      const hit=document.elementFromPoint(open.x+open.w/2,open.y+open.h/2);
      if(hit&&hit!==e&&!e.contains(hit)&&!hit.contains(e)) {covered++;sampled++;}
    }
    m.textClip=Math.max(0,clipped);m.textOverflow=Math.max(0,overflow);
    m.coveredFraction=sampled?covered/sampled:0;
    if(image) m.brokenImage=e.complete&&e.naturalWidth===0;
    if(expected) m.empty=!e.innerText?.trim()&&!e.querySelector('img,svg,video,canvas')&&e.tagName!=='CANVAS';
    if(e.tagName==='CANVAS') {
      try {const a=e.getContext('2d')?.getImageData(0,0,e.width,e.height).data;
        if(a?.length) {let lo=255,hi=0;for(let i=0;i<a.length;i+=4){const v=(a[i]+a[i+1]+a[i+2])/3;lo=Math.min(lo,v);hi=Math.max(hi,v);}m.empty=hi-lo<3;}
      } catch {m.pixelUnknown=true;}
    }
    if(text&&inView) {
      let bg=[255,255,255],layers=[],unknown=false;
      for(let a=e;a;a=a.parentElement) {const cs=getComputedStyle(a);layers.unshift(color(cs.backgroundColor));
        if(cs.backgroundImage!=='none'||+cs.opacity<1)unknown=true;}
      for(const c of layers) {const alpha=c[3]??1;bg=bg.map((v,i)=>v*(1-alpha)+(c[i]||0)*alpha);}
      let fg=color(s.color);const alpha=fg[3]??1;fg=bg.map((v,i)=>v*(1-alpha)+(fg[i]||0)*alpha);
      if(!unknown) {const a=luminance(fg),c=luminance(bg);m.contrastRatio=(Math.max(a,c)+.05)/(Math.min(a,c)+.05);}
      m.contrastLimit=e.closest(':disabled,[aria-disabled="true"]')?0:parseFloat(s.fontSize)>=24||(parseFloat(s.fontSize)>=18.66&&parseInt(s.fontWeight)>=700)?3:4.5;
    }
    nodes.push(node);
  }
  return {schema:'neyvia.eyes-screen.v1',viewport:{width:innerWidth,height:innerHeight},nodes,
    truncated:document.querySelectorAll('body *').length>4000,source:'rendered-dom'};
}
