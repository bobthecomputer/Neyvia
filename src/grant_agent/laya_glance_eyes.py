"""Delivered screen checks: painted DOM facts when available, pixels otherwise.

Pixels cannot reveal a wholly hidden object or its intended hit target. Regions
are optional caller expectations, never fault labels; unsupported facts stay unknown.
"""
from __future__ import annotations

import time
import numpy as np

from .eyes_contract import finding, report

CHECKS = ("overlap", "off-screen", "text-overflow", "contrast", "empty-content", "broken-image", "small-control")

OUTSIDE = '"{}" lies wholly outside the window. LAYA cannot tell whether it should show'


def unusual(row):
    """Worth a look, but no fault by itself: an icon a little off centre, a control that waits wholly outside the window,
    or two boxes that cross while nobody measured how much of a text or control is hidden."""
    check = row.get('check', row.get('predicate', row.get('type')))
    m = (row.get('evidence') or {}).get('measurements') or {}
    if check == 'outside-viewport':
        px, b = row['px'], row['bounds']
        return max(px['left'], px['right']) >= b['w'] or max(px.get('top', 0), px.get('bottom', 0)) >= b['h']
    return check == 'off-centre-icon' or (check == 'overlap' and not (
        m.get('coveredBy') or (m.get('coveredFraction') or 0) > .12 or (row.get('px') or {}).get('width', 0) > 2))


def legacy_result(value, *, on_purpose=()):
    """Preserve LAYA's public fields while giving old findings the SPEC contract."""
    import json
    from .eyes_contract import blocks, cl_line
    def convert(row):
        check=row.get('check',row.get('predicate',row.get('type','visual-observation')))
        evidence=row.get('evidence') or {}
        normalized=finding(check,row.get('node','screen'),json.dumps(row.get('px',evidence),default=str)[:512],None,
            kind='unusual' if unusual(row) else 'broken',source='pixels' if str(row.get('node','')).startswith('px:') else 'measured-scene',
            on_purpose=on_purpose)
        return {**row,**normalized}
    rows=[convert(r) for r in value.get('findings',[])]
    value={**value,'findings':rows,'cl':'\n'.join(map(cl_line,rows))}
    if 'bugs' in value:
        value['bugs']=[convert(b) for b in value['bugs'] if any(blocks(r) and r.get('node')==b.get('node') and r['check']==b['type'] for r in rows)]
    if 'advisory' in value:value['advisory']=[convert(r) for r in value['advisory']]
    if value.get('broken') is not None:value['broken']=any(map(blocks,rows))
    return value


def check_scene(scene, *, on_purpose=()):
    started = time.perf_counter()
    rows, unknown = [], []
    if scene.get("schema") != "neyvia.eyes-screen.v1":
        return report([], source="unobserved", started=started, complete=False, unknown=[
            "Nothing was checked: this scene was not measured by perception_eyes.js. Give a perception scene to laya.glance, "
            "a layout scene to laya.layout.check, or a path or url here"])
    if not scene.get("nodes"):
        unknown.append("Nothing of the page was measured: it is empty, or it was not drawn yet")
    for node in scene.get("nodes", []):
        m, a = node.get("measurements", {}), node.get("attributes", {})
        b = a.get("bounds") or {}
        where = node.get("id", "screen")
        def add(check, value, limit, kind="broken"):
            rows.append(finding(check, where, value, limit, kind=kind, source="rendered-dom", on_purpose=on_purpose))
        if m.get("coveredFraction", 0) > .12 and (a.get("text") or m.get("control")):
            add("overlap", round(m["coveredFraction"], 3), .12, "unusual" if m.get("intentional") else "broken")
        # A link that skips the menu waits wholly outside until it is focused, and words for screen readers wait there on the
        # left or sit in a box of one pixel. What else lies there may be lost, or belong to a menu that is closed.
        # Where a person can scroll nothing is outside, and a cut text stays cut.
        parked = b and not m.get("inView") and m.get("outside", 0) > 2
        if m.get("outside", 0) > 2:
            add("off-screen", round(m["outside"], 2), 2, "unusual" if parked else "broken")
            if parked and not m.get("skipLink") and (m.get("control") or b["x"] > 0):
                unknown.append(OUTSIDE.format((a.get("text") or where)[:60]))
        if a.get("text") and not parked and max(b.get("w", 0), b.get("h", 0)) >= 4 and max(m.get("textClip", 0), m.get("textOverflow", 0)) > 2:
            add("text-overflow", round(max(m.get("textClip", 0), m.get("textOverflow", 0)), 2), 2)
        if m.get("contrastRatio") is not None and m["contrastRatio"] + .01 < m.get("contrastLimit", 4.5):
            add("contrast", round(m["contrastRatio"], 3), m.get("contrastLimit", 4.5))
        if m.get("expectedContent") and m.get("empty"):
            add("empty-content", "no painted content in expected region", "content")
        if m.get("brokenImage"):
            add("broken-image", "decoded width 0", ">0")
        if m.get("control") and m.get("inView") and min(b.get("w", 0), b.get("h", 0)) < 24:
            # The size alone is no fault: links in a sentence and the browser's own tick boxes are this small, and space around counts.
            add("small-control", round(min(b.get("w", 0), b.get("h", 0)), 2), 24, "unusual")
        if m.get("pixelUnknown"):
            unknown.append(where + ": canvas pixels unavailable")
        if a.get("text") and m.get("inView") and m.get("contrastRatio") is None:
            unknown.append(where + ": contrast needs painted pixels")
    if scene.get("truncated"):
        unknown.append("DOM was truncated")
    return report(rows, source="rendered-dom", started=started, complete=not unknown, unknown=unknown)


def _room(rgb, x0, y0, a, distance, slip):
    """Where in its box the text stands: the pixels inside of a frame, of a line along an edge and of round corners, and for each
    side the pixels just inside. For left and right also the pixels within the thickness of a line, where letters end that a
    border in the colour of the button cuts, and whether a frame shows there. True at the end: a block lies along an edge, too
    thick for a line, and may cover letters."""
    from scipy.ndimage import binary_dilation, distance_transform_edt, label
    h, w = distance.shape
    ground = label(distance <= 8)[0]
    corner = np.zeros((h, w), bool)
    for y, down in ((0, -slip-1), (h-1, slip+1)):  # further away than a line is thick
        for x, right in ((0, -slip-1), (w-1, slip+1)):
            here, beside = (y0+y, x0+x), (y0+y+down, x0+x+right)
            if ground[y,x] and ground[y,x] != np.bincount(ground[ground > 0]).argmax():
                outer = ground == ground[y,x]  # outside of a round frame, in the colour of its inside
                if max(outer[y].sum(), outer[:,x].sum()) <= 2*min(outer[y].sum(), outer[:,x].sum())+1:  # no strip below an underline
                    corner |= outer
            elif not ground[y,x] and min(beside) >= 0 and beside[0] < rgb.shape[0] and beside[1] < rgb.shape[1] \
                    and np.abs(rgb[here].astype(int)-rgb[beside]).max() <= 8:
                page = label(np.abs(a-a[y,x]).max(axis=2) <= 8)[0]
                corner |= page == page[y,x]  # the page goes on outside of the box
    # Both sides of a button are alike, letters that one side cuts are not; a box may begin between two pixels.
    corner &= binary_dilation(corner[:,::-1], iterations=slip)
    deep = min(slip, h//2, w//2)
    if corner[[deep, h-1-deep, h//2, h//2], [w//2, w//2, deep, w-1-deep]].any():
        corner[:] = False  # no corner reaches the middle of a side
    depth = distance_transform_edt(np.pad(~corner, 1))[1:-1,1:-1].astype(int)
    rows, columns = np.indices((h, w))
    nearest = np.argmin([rows, h-1-rows, columns, w-1-columns], axis=0)
    room = ~binary_dilation(corner, np.ones((3, 3)), 2)  # the pixels beside a corner are mixed with it
    inside, near, block = [], [], False
    for side in range(4):  # top, bottom, left, right
        of, first, last = nearest == side, 1, None
        for k in range(1, slip*3//2+3):
            ring = distance[of & (depth == k)]
            level = np.median(ring) if ring.size else 0
            if last and level < last/2:
                first = k if level <= 8 else k+1  # the last pixels of a line can be mixed with the ground, too
                break
            if not ring.size or np.quantile(ring, .2) <= 8:
                break
            last = level
        else:  # a slow change of colour is a ground, a step is the end of something that lies there
            block |= bool((np.abs(np.diff(np.median(a, axis=1 if side < 2 else 0), axis=0)) > 8).any())
        room &= ~of | (depth >= first)
        framed = side > 1 and (first > 1 or corner.any())  # letters keep a distance from a frame, but not from an underline
        inside.append(of & (depth >= first) & (depth <= first+framed))
        near.append((of & (depth >= first) & (depth <= first+slip), first > 1))
    return room, inside, near[2:], block


def check_pixels(path, *, regions=(), on_purpose=(), medium="image"):
    from .laya_glance_image import _contrast, _text_runs, load_rgb
    started = time.perf_counter()
    rgb = np.asarray(load_rgb(path)[0])
    h, w = rgb.shape[:2]
    rows, unknown = [], []
    def add(check, where, value, limit, kind="broken"):
        rows.append(finding(check, where, value, limit, kind=kind, medium=medium,
                            source="pixels", on_purpose=on_purpose))
    guessed = not regions  # places that look like text; nobody said that they are, or how much room they have
    if guessed:
        unknown.append("Pixel-only: hidden content, hit targets and intended boxes need region expectations or a DOM observation")
        regions = [{"role": "text", "bounds": dict(x=x0,y=y0,w=x1-x0,h=y1-y0)}
                   for x0,y0,x1,y1 in _text_runs(rgb)]
    for i, region in enumerate(regions):
        b = region.get("bounds", region)
        x,y,rw,rh = (float(b.get(k, b.get(name, 0))) for k,name in (("x","left"),("y","top"),("w","width"),("h","height")))
        # A browser paints a box on whole pixels: each side goes to the nearest one.
        x0,y0,x1,y1 = max(0,int(x+.5)),max(0,int(y+.5)),min(w,int(x+rw+.5)),min(h,int(y+rh+.5))
        where = region.get("id", f"region-{i}")
        if min(rw,rh) <= 0:
            unknown.append(where+": not checked, it needs bounds {x,y,w,h} in pixels of the picture")
            continue
        if region.get("role") not in ("text","control") and not region.get("expectedContent"):
            unknown.append(where+': only its place was checked; say role "text" or "control", or expectedContent true')
        outside = max(0,-x,-y,x+rw-w,y+rh-h)
        if outside > 2:
            add("off-screen", where, round(outside,2), 2)
        if x1<=x0 or y1<=y0:
            continue
        a = rgb[y0:y1,x0:x1].astype(float)
        if region.get("role") == "control" and min(rw,rh) < 24*region.get("scale",1):
            add("small-control", where, min(rw,rh), 24*region.get("scale",1), "unusual")
        inner = a[2:-2,2:-2] if min(a.shape[:2])>6 else a
        if np.max(np.ptp(inner,axis=(0,1))) < 3:
            if region.get("expectedContent"):
                add("empty-content",where,"uniform expected content region","content")
            elif region.get("role") == "control":
                unknown.append(where+": nothing is painted there; the control may be covered or absent")
        if region.get("role") != "text":
            continue
        # The ground of the text, from the middle of each edge: round corners show the page behind, and a line may run along an edge.
        th,tw,n = a.shape[0]//3,a.shape[1]//3,max(3,min(a.shape[:2])//4)
        bg = np.percentile(np.concatenate([part.reshape(-1,3) for part in (a[:n,tw:tw*2+1],a[-n:,tw:tw*2+1],a[th:th*2+1,:n],a[th:th*2+1,-n:])]),
                           50,axis=0,method="lower")  # no mixture where half of it is covered
        distance = np.abs(a-bg).max(axis=2)
        room, inside, near, block = _room(rgb,x0,y0,a,distance,max(1,round(2*region.get("scale",1))))
        if block and not guessed:
            unknown.append(where+": something lies along an edge of the text and may cover a part of it")
        distance[~room] = 0
        ink = distance > max(3,float(np.max(distance))*.5)
        if ink.any():
            fg = np.median(a[distance >= .8*np.max(distance)],axis=0)  # the edges of thin letters are mixed with the ground
            contrast = _contrast(fg,bg)
            if contrast < region.get("contrastLimit",4.5):
                add("contrast",where,round(contrast,3),region.get("contrastLimit",4.5),"unusual" if guessed else "broken")
            if guessed or block:
                continue
            # Ink entering the expected text box's edge is measured truncation.
            edges = max((ink & part).any(axis=side//2).mean() for side,part in enumerate(inside))
            if edges > .08:
                add("text-overflow",where,round(float(edges),3),.08)
                continue
            # Words that end right beside the edge of a visible box are cut by a border nobody sees, or the box is tight: both look alike.
            for (part,framed),beyond in zip(near,(x0-2,x1+1)):
                shows = framed or not 0 <= beyond < w or np.abs(rgb[y0+th:y0+th*2+1,beyond]-bg).max(axis=1).min() > 8
                if shows and (ink & part).any(axis=1).mean() > .08:
                    unknown.append(where+": the text ends right at the edge of its box and may be cut")
                    break
        else:
            unknown.append(where+": no readable ink; content may be occluded or absent")
    return report(rows, source="pixels", started=started, complete=not unknown, unknown=unknown,
                  deliverySize={"width":w,"height":h})
