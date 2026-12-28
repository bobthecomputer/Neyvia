"""Rebuild and measure Eyes on exported planted faults (no test framework).

    PYTHONPATH=src python -m grant_agent.eyes_planted --samples /tmp/neyvia-eyes --count 100 --rows docs/research/intent/T5.jsonl

Labels live only in manifest.json, outside checker inputs. Temporal sidecars
contain event receipts and observed text regions, not expected findings.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

SCREEN=('overlap','off-screen','text-overflow','contrast','empty-content','broken-image','small-control')
VIDEO=('frozen-frames','duplicated-frame','blank-frame','flash','jump-cut','text-too-brief','text-leaves-frame','judder')
EFFECTS=('effect-timing','effect-peak-timing','effect-end-timing','effect-obscures','unsafe-flashing','effect-pop',
         'gradient-banding','effect-edge-cut','uncaused-effect','effect-no-variation')


def _page(kind,rng):
    x,y=rng.randrange(16,30),rng.randrange(16,30)
    font=rng.randrange(14,21)
    text='A readable line of content'
    pstyle=f'left:{x}px;top:{y}px;width:260px;height:28px;'
    button=f'left:{x}px;top:90px;width:120px;height:36px;'
    cover='';content='Expected content is here'
    image='data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="60" height="40"%3E%3Crect width="60" height="40" fill="navy"/%3E%3C/svg%3E'
    if kind=='overlap':cover=f'<div style="position:absolute;left:{x+10}px;top:{y}px;width:120px;height:30px;background:#fff;z-index:9"></div>'
    if kind=='off-screen':button='position:fixed;left:315px;top:90px;width:100px;height:36px;'
    if kind=='text-overflow':pstyle+=f'width:{rng.randrange(25,80)}px;overflow:hidden;white-space:nowrap;'
    if kind=='contrast':pstyle+='color:#aaa;background:#fff;'
    if kind=='empty-content':content=''
    if kind=='broken-image':image='not-a-real-image.png'
    if kind=='small-control':button=f'left:{x}px;top:90px;width:12px;height:14px;padding:0;border:0;'
    return f'''<!doctype html><meta charset="utf-8"><style>
body{{margin:0;background:#fff;color:#111;font:{font}px Arial}} p,button,img,section{{position:absolute;margin:0;box-sizing:border-box}}
</style><p id="copy" style="{pstyle}">{text}</p>{cover}
<button id="control" style="{button}">{'x' if kind=='small-control' else 'Continue'}</button>
<img id="picture" src='{image}' width="60" height="40" style="left:190px;top:88px">
<section id="expected" data-content-expected style="left:18px;top:160px;width:280px;height:55px">{content}</section>'''


def _font(size=12):
    # A system font is used if present; no asset or model is downloaded.
    for name in ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf','C:/Windows/Fonts/arial.ttf'):
        if Path(name).is_file():return ImageFont.truetype(name,size)
    return ImageFont.load_default(size=size)


def _video(kind,rng):
    w,h,n=rng.randrange(192,216),rng.randrange(112,128),rng.randrange(60,70)
    base=np.zeros((h,w,3),dtype=np.uint8)
    base[:]=rng.randrange(18,35)
    base[5:8,12:w-12]=70
    frames=[];font=_font(rng.randrange(10,14))
    subject_w,subject_h=rng.randrange(14,21),rng.randrange(18,24)
    text='Read this short line'
    start,end=(.72,.92) if kind=='text-too-brief' else (0,n*.04)
    bounds=[]
    for i in range(n):
        a=Image.fromarray(base.copy());d=ImageDraw.Draw(a)
        x=12+i*2
        if kind=='judder' and i%4==2:x+=18
        d.rectangle((x,25,x+subject_w,25+subject_h),fill=(rng.randrange(190,220),150,90))
        t=i*.04
        if start<=t<end:
            tx=12 if kind!='text-leaves-frame' else 12+max(0,i-12)*7
            d.text((tx,78),text,font=font,fill='white')
            bounds.append(dict(at=t,x=tx,y=78,w=d.textlength(text,font=font),h=14))
        frames.append(a)
    if kind=='frozen-frames':
        for i in range(20,31):frames[i]=frames[19].copy()
    if kind=='duplicated-frame':frames[30]=frames[28].copy()
    if kind=='blank-frame':frames[30]=Image.new('RGB',(w,h),'black')
    if kind=='flash':frames[30]=Image.new('RGB',(w,h),'white')
    if kind=='jump-cut':
        for i in range(30,n):frames[i]=Image.fromarray(255-np.asarray(frames[i]))
    return frames,dict(moves=[dict(start=0,end=n*.04)],text_tracks=[dict(text=text,start=start,end=end,bounds=bounds)])


def _effects(kind,rng):
    w,h,n=192,112,75
    bg=np.full((h,w,3),rng.randrange(16,30),dtype=np.float32)
    im=Image.fromarray(bg.astype('uint8'));d=ImageDraw.Draw(im)
    d.text((20,82),'A protected subject',font=_font(11),fill='white')
    bg=np.asarray(im).astype(np.float32)
    yy,xx=np.mgrid[:h,:w]
    cx=2 if kind=='effect-edge-cut' else rng.randrange(84,105)
    radius=rng.uniform(14,18)
    glow=np.exp(-((xx-cx)**2+(yy-40)**2)/(2*radius**2))[:,:,None]*np.array([rng.randrange(180,220),130,60])
    begin=rng.randrange(9,12);peak=begin+rng.randrange(9,12);end=peak+rng.randrange(11,14)
    causes=[] if kind=='uncaused-effect' else [dict(name='hit',at=begin*.04,peak=peak*.04,end=end*.04)]
    if kind=='effect-timing':begin+=7;peak+=7;end+=7
    if kind=='effect-peak-timing':peak+=7;end+=7
    if kind=='effect-end-timing':end+=20
    frames=[]
    for i in range(n):
        envelope=max(0,min((i-begin)/max(1,peak-begin),(end-i)/max(1,end-peak)))
        if kind=='effect-pop':envelope=1 if 15<=i<31 else 0
        if kind=='effect-no-variation':
            j=i%24;envelope=max(0,min((j-4)/6,(18-j)/8))
            causes=[dict(name='hit',at=j*.04) for j in (4,28,52)]
        a=np.clip(bg+glow*envelope,0,255)
        if kind=='effect-obscures':
            a[80:101,18:150]=bg[80:101,18:150]*(1-envelope)+230*envelope
        if kind=='unsafe-flashing' and 15<=i<34:
            a[:]=240 if i%2 else 20
        if kind=='gradient-banding':
            gradient=np.floor(np.linspace(0,176,152)/16)*16
            a[8:32,20:172]=bg[8:32,20:172]*(1-envelope)+gradient[None,:,None]*envelope
        frames.append(Image.fromarray(a.astype(np.uint8)))
    return frames,dict(effects=True,causes=causes,protected=[dict(id='caption',bounds=dict(x=18,y=80,w=132,h=21))],
        gradient_regions=[dict(x=20,y=8,w=152,h=24)])


def generate(folder,count=100,seed=51031):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    manifest=[]
    for medium,kinds in [('screen',SCREEN),('video',VIDEO),('effects',EFFECTS)]:
        for kind in (*kinds,'clean'):
            target=folder/medium/kind;target.mkdir(parents=True,exist_ok=True)
            for i in range(count):
                # Stable independent seed per sample, independent of process hash randomisation.
                token=int(hashlib.sha256(f'{seed}/{medium}/{kind}/{i}'.encode()).hexdigest()[:12],16)
                rng=random.Random(token)
                path=target/f'{i:03d}{".html" if medium=="screen" else ".png"}'
                if medium=='screen':
                    path.write_text(_page(kind,rng),encoding='utf-8');options=dict(width=320,height=240)
                else:
                    frames,options=(_video if medium=='video' else _effects)(kind,rng)
                    frames[0].save(path,save_all=True,append_images=frames[1:],duration=40,loop=0,disposal=0,blend=0)
                path.with_suffix('.eyes.json').write_text(json.dumps(options),encoding='utf-8')
                manifest.append(dict(path=str(path.relative_to(folder)),medium=medium,kind=kind,planted=kind!='clean'))
    (folder/'manifest.json').write_text(json.dumps(dict(seed=seed,count=count,samples=manifest),indent=2),encoding='utf-8')
    return manifest


def checker(path):
    from .eyes import check
    path=Path(path)
    options=json.loads(path.with_suffix('.eyes.json').read_text())
    if path.suffix=='.png':
        from .perception_video import decode
        from .motion_review import review_frames
        from .vfx_review import review_frames as effects
        clip=decode(path)
        if options.pop('effects',False):return effects(clip,**options)
        return review_frames(clip,**options)
    return check(path,**options)


def run_planted(checker,samples_dir,*,media=None):
    """Fallback matching scoreboard.run_planted's public result shape, with per-kind FP."""
    folder=Path(samples_dir)
    manifest=json.loads((folder/'manifest.json').read_text())
    result=dict(kinds={},clean=0,falseAlarms=0,byMedium={},failures=[],eyesMissingKind=0)
    for sample in manifest['samples']:
        if media and sample['medium'] not in media:continue
        at=time.perf_counter()
        try:
            review=checker(folder/sample['path'])
            rows=review['findings']
            result['eyesMissingKind']+=sum(r.get('kind') not in {'broken','unusual'} for r in rows)
            assert all(r['kind'] in {'broken','unusual'} and set(('check','where','value','limit','medium','at'))<=r.keys() for r in rows)
            observed={r['check'] for r in rows if not r.get('silenced')}
            error=None
        except Exception as exc:
            observed=set();error=f'{type(exc).__name__}: {exc}'
            result['failures'].append(dict(path=sample['path'],error=error))
        seconds=time.perf_counter()-at
        medium=sample['medium'];cohort=result['byMedium'].setdefault(medium,dict(clean=0,falseAlarms=0))
        if sample['planted']:
            key=medium+'/'+sample['kind']
            row=result['kinds'].setdefault(key,dict(planted=0,caught=0,missed=0,falseAlarms=0,seconds=0))
            row['planted']+=1;row['caught']+=sample['kind'] in observed;row['missed']+=sample['kind'] not in observed
            row['seconds']+=seconds
        else:
            cohort['clean']+=1;result['clean']+=1
            cohort['falseAlarms']+=bool(observed or error);result['falseAlarms']+=bool(observed or error)
            for name in observed:
                row=result['kinds'].setdefault(medium+'/'+name,dict(planted=0,caught=0,missed=0,falseAlarms=0,seconds=0))
                row['falseAlarms']+=1
    return result


def _shared_layout(folder):
    """T1's run_planted wants one file per sample in clean/ and planted/<finding check>/. Eyes samples carry
    .eyes.json sidecars, so the shared runner gets one reference file per manifest sample instead."""
    folder=Path(folder);view=folder/'.shared-runner'
    import shutil;shutil.rmtree(view,ignore_errors=True)
    for index,sample in enumerate(json.loads((folder/'manifest.json').read_text())['samples']):
        target=view/('planted/'+sample['kind'] if sample['planted'] else 'clean')/f'{index:05d}.ref'
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(str((folder/sample['path']).resolve()),encoding='utf-8')
    return view


def _by_reference(path):
    return checker(Path(Path(path).read_text(encoding='utf-8')))


def measure(folder,rows_path=None,*,media=None):
    # T1 may not have merged yet. Its helper must consume the same checker and
    # actual sample folder; our detailed loop remains the per-kind FP receipt.
    external=None
    try:
        from .scoreboard import run_planted as shared
    except ImportError:shared=None
    if shared is not None and not media:external=shared(_by_reference,_shared_layout(folder))
    result=run_planted(checker,folder,media=media)
    if media and (Path(folder)/'measurement.json').is_file():
        previous=json.loads((Path(folder)/'measurement.json').read_text())
        previous['kinds']={k:v for k,v in previous['kinds'].items() if k.split('/')[0] not in media}
        previous['kinds'].update(result['kinds']);previous['byMedium'].update(result['byMedium'])
        previous['failures']=[f for f in previous['failures'] if f['path'].split('/')[0] not in media]+result['failures']
        previous['clean']=sum(m['clean'] for m in previous['byMedium'].values())
        previous['falseAlarms']=sum(m['falseAlarms'] for m in previous['byMedium'].values())
        result=previous
    result['runner']='scoreboard.run_planted + detailed per-kind loop' if external else 'same-shape fallback'
    if external is not None:result['shared']=external
    return write_results(result,folder,rows_path)


def write_results(result,folder,rows_path=None):
    """Persist measured counts in the repository's recalculable ledger schema."""
    # Older receipts already asserted every returned kind; failed extraction
    # leaves the coverage unknown rather than manufacturing a zero.
    result.setdefault('eyesMissingKind',0 if not result['failures'] else None)
    rows=[];stamp=datetime.now(timezone.utc).strftime('%Y%m%d')
    receipt_path=Path(rows_path).with_suffix('.measurement.json') if rows_path else Path(folder)/'measurement.json'
    receipt_path.parent.mkdir(parents=True,exist_ok=True)
    receipt_path.write_text(json.dumps(result,indent=2),encoding='utf-8')
    digest=hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    for name,counts in result['kinds'].items():
        medium,kind=name.split('/',1);clean=result['byMedium'][medium]['clean']
        seconds=counts['seconds']/max(1,counts['planted'])
        print(f'{name}: caught={counts["caught"]} missed={counts["missed"]} planted={counts["planted"]} falseAlarms={counts["falseAlarms"]}/{clean} seconds/check={seconds:.5f}',flush=True)
        ci={'method':'not-estimable','reason':'Deterministic synthetic development families, not held-out real-world prevalence.'}
        rows.append(dict(schema='neyvia.efficiency-result.v1',id=f'eyes-planted-recall-{stamp}-{medium}-{kind}',
            study='T5 delivered visual planted faults',metric='eyes-planted-recall',evidence_status='aggregate-only',
            method='Seeded code renders HTML in headless Chromium and exports APNG clips; checker reads delivered pixels/DOM. Labels are outside checker inputs. '+result['runner'],
            models=['none: deterministic DOM/numpy/Pillow, zero model calls'],tasks=dict(description=name,repetitions=counts['planted'],independent_unit='seeded synthetic sample'),
            receipts=[dict(id='measurement',path=str(receipt_path),sha256=digest,kind='aggregate')],
            cost=dict(seconds_per_check=seconds,model_calls=0,paid_calls=0),failures=dict(missed=counts['missed'],falseAlarms=counts['falseAlarms'],clean=clean),
            metrics=[dict(name=k,value=v,unit='seconds' if k=='seconds_per_check' else 'count',ci=ci,ci_request=ci,
                calculation=({'op':'divide','args':[{'receipt':'measurement','pointer':'/kinds/'+name.replace('/','~1')+'/seconds'},
                    {'receipt':'measurement','pointer':'/kinds/'+name.replace('/','~1')+'/planted'}]} if k=='seconds_per_check' else
                    {'receipt':'measurement','pointer':('/byMedium/'+medium+'/clean') if k=='clean' else '/kinds/'+name.replace('/','~1')+'/'+k}))
                     for k,v in dict(planted=counts['planted'],caught=counts['caught'],missed=counts['missed'],
                                    falseAlarms=counts['falseAlarms'],clean=clean,seconds_per_check=seconds).items()],
            limitations=['Same synthetic families used during development; no claim of 90% recall on arbitrary screenshots.',
                        'Video text regions and effect cause/protected regions in this cohort are synthetic observed receipts.',
                        'Pixel-only hidden overlap, wholly offscreen content and broken-image semantics remain unknown without structure or expectations.']))
    if rows_path:
        path=Path(rows_path);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows),encoding='utf-8')
    (Path(folder)/'measurement.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=Path,required=True);parser.add_argument('--count',type=int,default=100)
    parser.add_argument('--seed',type=int,default=51031);parser.add_argument('--rows',type=Path)
    parser.add_argument('--reuse',action='store_true')
    parser.add_argument('--media',nargs='+',choices=['screen','video','effects'],help='Recheck selected media, retaining other measured cohorts')
    args=parser.parse_args()
    if not args.reuse:generate(args.samples,args.count,args.seed)
    result=measure(args.samples,args.rows,media=args.media)
    return int(bool(result['failures']) or any(r['caught']<.9*r['planted'] or r['falseAlarms']>5 for r in result['kinds'].values()))


if __name__=='__main__':raise SystemExit(main())
