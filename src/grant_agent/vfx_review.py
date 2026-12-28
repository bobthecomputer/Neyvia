"""Measure exported effect clips and expose visible event envelopes for the ears.

No model or intended source animation is inspected. Optional causes/regions come
from event receipts and observed delivery coordinates. An absent causal ledger
is unknown, never proof that an effect is uncaused.
"""
from __future__ import annotations

import time
import numpy as np

from .eyes_contract import finding, report
from .perception_video import decode


def _envelopes(clip):
    frames,times=clip['frames'],clip['times']
    baseline=frames[0].astype(np.float32)
    energy=np.mean(np.abs(frames.astype(np.float32)-baseline),axis=(1,2,3))
    active=energy>max(.7,float(energy.max())*.04)
    spans=[];start=None
    dt=float(np.median(np.diff(times))) if len(times)>1 else .04
    for i,is_active in enumerate(list(active)+[False]):
        if is_active and start is None:start=i
        elif not is_active and start is not None:
            peak=start+int(np.argmax(energy[start:i]))
            spans.append(dict(name=f'visible-event-{len(spans)+1}',start=float(times[start]),peak=float(times[peak]),
                end=float(times[i]) if i<len(times) else float(times[-1]+dt),where='delivered frame'))
            start=None
    return spans,energy


def events(path):
    """[{name,start,peak,end,where}], all times seconds on the exported timeline.

    This bounded API raises for an incomplete decode, so the ears can fall back
    to their motion/cut detector instead of accepting a partial event ledger.
    """
    clip=decode(path,timeout=30)
    if not clip['complete']:raise ValueError('Event extraction exceeded the frame budget; full timeline is unknown')
    return _envelopes(clip)[0]


def review_frames(clip, *, causes=None, protected=(), gradient_regions=(), on_purpose=()):
    started=time.perf_counter()
    frames,times=clip['frames'],clip['times']
    spans,energy=_envelopes(clip)
    rows=[];unknown=[]
    dt=float(np.median(np.diff(times))) if len(times)>1 else .04
    gray=frames[...,0].astype(np.float32)*.2126+frames[...,1].astype(np.float32)*.7152+frames[...,2].astype(np.float32)*.0722
    def index(at):return int(np.argmin(np.abs(times-at)))
    def add(check,at,value,limit,kind='broken',where='delivered effect'):
        rows.append(finding(check,where,value,limit,kind=kind,medium='video',at=at,
                            source='decoded-pixels',on_purpose=on_purpose))
    # Count full luminance cycles in sliding one-second windows, requiring a
    # large changed area and a reversal. A single cut is not rapid flashing.
    if len(frames)>2:
        channels=frames.mean(axis=(1,2))
        channel=int(np.argmax(np.ptp(channels,axis=0)))
        means=np.diff(channels[:,channel])
        areas=np.array([(np.abs(b.astype(np.int16)-a.astype(np.int16)).max(axis=2)>35).mean()
                        for a,b in zip(frames,frames[1:])])
        significant=np.where((np.abs(means)>25)&(areas>=.25))[0]
        for start in significant:
            window=[j for j in significant if times[start]<=times[j]<times[start]+1]
            signs=np.sign(means[window]);reversals=int(np.sum(signs[1:]!=signs[:-1]))
            if reversals>=6:
                add('unsafe-flashing',float(times[start+1]),round((reversals+1)/2,2),3);break
    for event in spans:
        a,p,z=index(event['start']),index(event['peak']),index(event['end'])
        if causes is not None:
            nearest=min(causes,key=lambda c:abs(c['at']-event['start'])) if causes else None
            if nearest is None or abs(nearest['at']-event['start'])>.75:
                add('uncaused-effect',event['start'],'no causing event within 0.75 s',.75)
            else:
                offset=event['start']-nearest['at']
                if offset>max(.12,dt*1.5) or offset<max(-.05,-dt*1.5):
                    add('effect-timing',event['start'],round(offset,4),'[-0.05,0.12] s after cause')
                if nearest.get('peak') is not None and abs(event['peak']-nearest['peak'])>max(.12,dt*1.5):
                    add('effect-peak-timing',event['peak'],round(event['peak']-nearest['peak'],4),.12)
                if nearest.get('end') is not None and abs(event['end']-nearest['end'])>max(.12,dt*1.5):
                    add('effect-end-timing',event['end'],round(event['end']-nearest['end'],4),.12)
        # A temporal discontinuity at the envelope boundary, relative to its
        # own peak: smooth fast hits may peak quickly but must not teleport.
        peak=max(float(energy[p]),.01)
        entry=float(energy[a])/peak
        exit_=float(energy[max(a,z-1)])/peak
        if entry>.65 or (z<len(times) and exit_>.65):
            add('effect-pop',event['start'] if entry>.65 else event['end'],round(max(entry,exit_),3),.65)
        mask=np.max(np.abs(frames[p].astype(np.int16)-frames[0].astype(np.int16)),axis=2)>25
        edge=float(np.concatenate((mask[0],mask[-1],mask[:,0],mask[:,-1])).mean())
        if edge>.025:
            add('effect-edge-cut',event['peak'],round(edge,4),.025)
        for region in protected:
            b=region.get('bounds',region);x,y,w,h=(int(b[k]) for k in ('x','y','w','h'))
            before=gray[0,max(0,y):max(0,y+h),max(0,x):max(0,x+w)]
            after=gray[p,max(0,y):max(0,y+h),max(0,x):max(0,x+w)]
            if before.size and before.std()>3:
                # Peak hides detail: variance and edge energy collapse. A colour
                # shift that preserves the subject's shape is not occlusion.
                detail=lambda a:float(np.mean(np.abs(np.diff(a,axis=1)))) if a.shape[1]>1 else 0
                loss=1-detail(after)/max(.01,detail(before))
                if loss>.7:
                    add('effect-obscures',event['peak'],round(loss,4),.7,where=region.get('id','protected text/subject'))
    # Gradient strips are supplied as observed regions. Looking for large plateaus
    # followed by visible steps avoids treating ordinary flat artwork as banding.
    candidates=gradient_regions or [dict(x=0,y=0,w=clip['width'],h=clip['height'])]
    for region in candidates:
        b=region.get('bounds',region);x,y,w,h=(int(b[k]) for k in ('x','y','w','h'))
        for at in sorted({index(e['peak']) for e in spans} or {0}):
            patch=gray[at,max(0,y):max(0,y+h),max(0,x):max(0,x+w)]
            if min(patch.shape,default=0)<16:continue
            for profile in (np.median(patch,axis=0),np.median(patch,axis=1)):
                d=np.diff(profile);steps=np.abs(d)
                nonzero=d[steps>1]
                monotone=len(nonzero)>2 and max((nonzero>0).mean(),(nonzero<0).mean())>.95
                if monotone and np.ptp(profile)>40 and (steps<.5).mean()>.65 and (steps>=7).sum()>=3:
                    add('gradient-banding',float(times[at]),int((steps>=7).sum()),'no repeated >=7/255 steps');break
            else:continue
            break
    if len(spans)>=3:
        signatures=[]
        for e in spans:
            a,z=index(e['start']),index(e['end'])
            signatures.append((round(e['end']-e['start'],3),
                np.array([frames[min(len(frames)-1,a+int((max(1,z-a)-1)*q))] for q in (0,.25,.5,.75,1)])))
        for i in range(2,len(signatures)):
            duration,pictures=signatures[i]
            if all(abs(duration-d)<dt*1.1 and np.mean(np.abs(pictures.astype(float)-p.astype(float)))<.5
                   for d,p in signatures[i-2:i]):
                add('effect-no-variation',spans[i]['peak'],'3 identical effect envelopes','variation','unusual');break
    if causes is None:unknown.append('No causal event receipts: timing and causation unknown')
    if not protected:unknown.append('No observed text/subject regions: peak obstruction unknown')
    if not clip.get('complete',True):unknown.append('Decode budget ended: unobserved suffix unchecked')
    return report(rows,source='decoded-pixels',started=started,complete=not unknown,unknown=unknown,
        events=spans,deliverySize={'width':clip['width'],'height':clip['height']})


def review(path, *, causes=None, protected=(), gradient_regions=(), on_purpose=()):
    return review_frames(decode(path,timeout=30),causes=causes,protected=protected,
                         gradient_regions=gradient_regions,on_purpose=on_purpose)
