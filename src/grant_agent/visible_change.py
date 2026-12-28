"""Compare the actual before/after pictures, including the action's target."""
from __future__ import annotations

import time
import numpy as np
from PIL import Image
from scipy import ndimage

from .eyes_contract import finding, report


def _rgb(value):
    if isinstance(value, np.ndarray):
        if value.shape[-1]!=4:return value[...,:3].astype(np.int16)
        value=Image.fromarray(value.astype(np.uint8),'RGBA')
    if isinstance(value,Image.Image):
        background=Image.new('RGBA',value.size,'white');background.alpha_composite(value.convert('RGBA'))
        return np.asarray(background.convert('RGB'),dtype=np.int16)
    with Image.open(value) as image:
        if image.width*image.height > 40_000_000:
            raise ValueError("Image exceeds the 40 megapixel decode limit")
        background=Image.new('RGBA',image.size,'white');background.alpha_composite(image.convert('RGBA'))
        return np.asarray(background.convert("RGB"),dtype=np.int16)


def compare(before, after, *, target=None, expected=True, on_purpose=(), threshold=8):
    """Target is an {x,y,w,h} rectangle in delivered pixels, not source coordinates.

    A target match requires at least half the changed pixels to lie there. Tiny
    codec/antialias noise (under 8/255 or fewer than four pixels) is ignored.
    """
    started=time.perf_counter()
    a,b=_rgb(before),_rgb(after)
    h,w=max(a.shape[0],b.shape[0]),max(a.shape[1],b.shape[1])
    aa=np.full((h,w,3),-256,dtype=np.int16);bb=aa.copy()
    aa[:a.shape[0],:a.shape[1]]=a;bb[:b.shape[0],:b.shape[1]]=b
    mask=np.abs(aa-bb).max(axis=2)>threshold
    count=int(mask.sum());changed=count>=4
    regions=[]
    if changed:
        labels,_=ndimage.label(ndimage.maximum_filter(mask,size=3))
        for sl in ndimage.find_objects(labels):
            if sl is None or int(mask[sl].sum())<4:continue
            yy,xx=np.where(mask[sl]);regions.append(dict(x=int(xx.min()+sl[1].start),
                y=int(yy.min()+sl[0].start),w=int(np.ptp(xx)+1),h=int(np.ptp(yy)+1)))
    at_target=None;fraction=None
    if target is not None:
        x,y,tw,th=(float(target[k]) for k in ("x","y","w","h"))
        if tw<=0 or th<=0:raise ValueError("Action target must have positive width and height")
        inside=mask[max(0,int(y)):max(0,min(h,int(y+th))),max(0,int(x)):max(0,min(w,int(x+tw)))]
        fraction=float(inside.sum()/count) if count else 0.0
        at_target=changed and fraction>=.5
    rows=[]
    if expected and not changed:
        rows.append(finding("nothing-changed","delivered frame",0,">=4 changed pixels",medium="image",on_purpose=on_purpose))
    elif expected and at_target is False:
        rows.append(finding("something-else-changed","; ".join(str(r) for r in regions[:8]),
                            round(fraction,5),">=0.5 changed pixels at target",medium="image",on_purpose=on_purpose))
    return report(rows,source="pixels",started=started,changed=changed,regions=regions,
                  atTarget=at_target,targetFraction=fraction,changedPixels=count,
                  alphaBackdrop='white; use composited delivery captures for another backdrop',
                  deliverySize={"width":w,"height":h})


changed=compare
