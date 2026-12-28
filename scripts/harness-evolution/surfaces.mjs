// Offline CPU preview. Only validated numeric controls enter the page.
import {readFileSync,writeFileSync} from 'node:fs'
const [,,dir,suite='materials']=process.argv
if (!['materials','surfaces','transfer'].includes(suite)) throw Error('Use materials, surfaces or transfer')
const cases=JSON.parse(readFileSync(new URL(suite+'.json',import.meta.url)))
const pairs=JSON.parse(readFileSync(dir+'/blind.json'))
function knobs(text) {
  try {
    const p=JSON.parse(text)
    if(Array.isArray(p)&&p.length===8&&p.every(n=>Number.isInteger(n)&&n>=0&&n<=100)) return p
  } catch {}
  return null
}
const settings=cases.map(([kind,q,,before,reference,tint,title],i)=>{
  const {A,B}=pairs[i]
  if(pairs[i].q!==q) throw Error('Wrong material')
  return {kind,title,reference,tint,columns:[before,knobs(A),knobs(B)]}
})

// Canvas only, no libraries or external assets. Fixed seed and relief for all columns.
function sheet(rows) {
  const mix=(a,b,t)=>a+(b-a)*t
  const clip=x=>Math.max(0,Math.min(x,1))
  const smooth=x=>x*x*(3-2*x)
  function noise(x,y,n,wrap) {
    x*=n; y*=n
    const i=Math.floor(x), j=Math.floor(y), u=smooth(x-i), v=smooth(y-j)
    function at(a,b) {
      if(wrap){a%=n; b%=n}
      const h=Math.imul(a+111,734927)^Math.imul(b+1211,721973)
      const t=Math.imul(h^(h>>>16),73244475)
      return ((t^(t>>>16))>>>0)/4294967296
    }
    return mix(mix(at(i,j),at(i+1,j),u),mix(at(i,j+1),at(i+1,j+1),u),v)
  }
  function preview({kind,tint},p,size,tiles,grazing) {
    const canvas=document.createElement('canvas')
    canvas.width=canvas.height=size
    const ctx=canvas.getContext('2d'), frame=ctx.createImageData(size,size)
    const [albedo,intact,worn,metal,broad,wear,grain,breakup]=p.map(n=>n/100)
    const plaster=kind==='plaster'
    function tap(x,y,n){
      return mix(noise(x,y,n,true),noise(x+13,y+21,n,false),breakup)
    }
    function surface(x,y) {
      const border=Math.min(Math.abs(x-Math.round(x)),Math.abs(y-Math.round(y)))
      const seam=plaster?0:clip(1-border/.027)
      const m=.67*tap(x,y,4)+.33*tap(x,y,10)
      const chips=.62*tap(x,y,31)+.38*tap(x,y,82)
      const fine=tap(x,y,128)-.5
      const edge=plaster?0:clip(1-border/.14)
      const exposed=clip((m*.54+chips*.46+.23*edge+wear*.51-1.025)*22)*clip(wear*8)
      const h=(broad*.027*(m-.5)+wear*.007*(chips-.5)+grain*.004*fine
        -.006*Math.pow(seam,1.4)-wear*.002*exposed)
      return {exposed,h,seam,shade:1+1.6*broad*(m-.5)+grain*.27*fine}
    }
    for(let i=0;i<size*size;i++) {
      const u=(i%size+.5)/size,v=(Math.floor(i/size)+.5)/size
      const x=u*tiles+.356,y=v*tiles+.183,d=tiles/size
      const {exposed,h,seam,shade}=surface(x,y)
      const a=(h-surface(x+d,y).h)/d, b=(h-surface(x,y+d).h)/d
      const len=Math.hypot(a,b,1)
      const lx=(grazing?2.45:.25)-u*.64, ly=-.14-v*.52, ll=Math.hypot(lx,ly,1)
      const ndl=clip((a*lx+b*ly+1)/(len*ll))
      const ndh=clip((a*lx+b*ly+1+ll)/(len*Math.hypot(lx,ly,1+ll)))
      const rough=Math.max(.08,mix(intact,worn,exposed))
      const spec=Math.pow(ndh,2/rough**3)*(.24/rough**2)
      const metallic=metal*exposed
      for(let k=0;k<3;k++){
        const base=mix(albedo*tint[k],.54,metallic)*shade*(1-seam*.69)
        const light=base*(.23+ndl*.69*(1-metallic)) + mix(.04,base,metallic)*spec*ndl
        frame.data[i*4+k]=255*clip(light)**(1/2.2)
      }
      frame.data[i*4+3]=255
    }
    ctx.putImageData(frame,0,0)
    return canvas
  }
  const label=(el,tag,text)=>{const entry=document.createElement(tag);entry.textContent=text;el.append(entry)}
  const titles={paint:'01   Teal powder coat on steel',plaster:'02   Weathered chalk plaster',clay:'03   Fired-clay paving'}
  for(const row of rows) {
    label(document.body,'h2',row.title||titles[row.kind])
    const section=document.createElement('section')
    document.body.append(section)
    row.columns.forEach((p,i)=>{
      const part=document.createElement('article')
      section.append(part)
      label(part,'b',['Original','A','B'][i])
      if(!p) return label(part,'p','No valid settings')
      const delta=row.reference.map((n,k)=>n===null?null:Math.abs(p[k]-n)).filter(n=>n!==null)
      label(part,'small','Mean swatch error  '+(delta.reduce((a,b)=>a+b)/delta.length).toFixed(1)+' pp')
      const stack=document.createElement('div')
      stack.append(preview(row,p,198,1.25,true),preview(row,p,98,1.25,false),preview(row,p,98,4,false))
      part.append(stack)
      label(part,'output',p.join('  ·  '))
    })
  }
  document.documentElement.dataset.ready='true'
}
writeFileSync(dir+'/surfaces.html',`<!doctype html><meta charset="utf-8"><title>Material trials</title>
<style>
body{margin:0 auto;width:952px;background:#13161a;color:#fff;font:14px -apple-system,system-ui;padding:20px}
h1{font-size:27px;letter-spacing:-.7px;margin:0 0 6px}p,small,output{color:#bfc7d1;margin:0}
h2{font-size:16px;margin:23px 0 11px;color:#f5dbc0}
section{display:flex;justify-content:space-between}article{width:298px}small{float:right}
div{display:grid;grid-template-columns:198px 98px;gap:2px;margin:7px 0}
canvas:first-child{grid-row:span 2}output{font:12px ui-monospace,monospace}
</style><h1>One surface, three settings</h1>
<p>Left · raking light &nbsp; / &nbsp; Right · frontal light, then four repeats &nbsp; / &nbsp; Same camera and seed throughout</p>
<script>(${sheet})(${JSON.stringify(settings)})</script>`,{flag:'wx'})
