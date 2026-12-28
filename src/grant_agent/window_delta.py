"""Spatial deltas in client pixels. Analysis uses an integer grid; OCR uses the original crop."""
from __future__ import annotations

import json
import math
import threading
from collections import Counter

import numpy as np
from scipy import ndimage


def boxes(mask):
    labels, _ = ndimage.label(mask)
    return [(x.start, y.start, x.stop, y.stop) for y, x in ndimage.find_objects(labels)]


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def union(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def at(box):
    x, y, right, bottom = box
    return f"{x},{y},{right-x},{bottom-y}"


class ChangedText:
    """One pending image, coalesced dirty rectangles. No OCR work on the capture thread."""

    def __init__(self, emit):
        self.emit = emit
        self.condition = threading.Condition()
        self.pending = None
        self.closed = False
        self.words = {}
        self.serial = 0
        threading.Thread(target=self.run, name="watch-region-ocr", daemon=True).start()

    def submit(self, pixels, regions, stamp):
        if not regions:
            return
        with self.condition:
            if self.closed:
                return
            if self.pending and self.pending[0].shape == pixels.shape:
                regions = [*self.pending[1], *regions]
            merged = []
            for box in regions:
                adjacent = [old for old in merged if overlap(box, old)]
                for old in adjacent:
                    box = union(box, old)
                    merged.remove(old)
                merged.append(box)
            self.pending = pixels, merged, stamp
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.closed = True
            self.pending = None
            self.condition.notify()

    def run(self):
        from PIL import Image
        from .laya_glance_image import _recognize
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.closed or self.pending)
                    if self.closed:
                        return
                    pixels, regions, stamp = self.pending
                    self.pending = None
                height, width = pixels.shape[:2]
                for box in regions:
                    # Include whole prior lines if a small edit touched them.
                    for old, _ in self.words.values():
                        if overlap(box, old):
                            box = union(box, old)
                    x, y, right, bottom = box
                    x, y = max(x-16, 0), max(y-10, 0)
                    crop = pixels[y:min(bottom+10, height), x:min(right+16, width)]
                    if not crop.size:
                        continue
                    previous = {k for k, (old, _) in self.words.items() if overlap(old, box)}
                    # A moving solid sprite or the edge of a flat health bar has
                    # at most two transitions per scanline. Recheck old lines
                    # even in a now-empty crop so their disappearance is emitted.
                    if not previous:
                        scan = crop[::3, ::2, :3].astype(np.int16)
                        edges = np.any(np.abs(np.diff(scan, axis=1)) > 35, axis=2)
                        if not np.any(edges.sum(axis=1) >= 3):
                            continue
                    image = Image.frombytes("RGBA", (crop.shape[1], crop.shape[0]), crop.tobytes(), "raw", "BGRA")
                    lines = []
                    for text, words in _recognize(image):
                        line = (x+min(v[1] for v in words), y+min(v[2] for v in words),
                                x+max(v[1]+v[3] for v in words), y+max(v[2]+v[4] for v in words))
                        line = tuple(round(v) for v in line)
                        if not overlap(line, box):
                            continue
                        same = next((k for k in previous if self.words[k][1] == text and overlap(self.words[k][0], line)), None)
                        if same:
                            previous.remove(same)
                            self.words[same] = line, text
                        else:
                            self.serial += 1
                            self.words[self.serial] = line, text
                            lines.append(f'D text t{self.serial} appeared {json.dumps(text, ensure_ascii=False)} at={at(line)}')
                    for k in sorted(previous):
                        _, text = self.words.pop(k)
                        lines.append(f'D text t{k} vanished {json.dumps(text, ensure_ascii=False)}')
                    if lines:
                        self.emit(stamp, lines)
        except Exception as exc:
            self.emit(stamp if 'stamp' in locals() else 0, [f'X OCR stopped {exc}'])
            self.stop()


class Scene:
    def __init__(self):
        self.prev = None
        self.tracks = {}
        self.serial = Counter()

    def sample(self, pixels, stamp):
        height, width = pixels.shape[:2]
        step = max(1, math.ceil(max(width, height) / 384))
        grid = pixels[::step, ::step, :3].astype(np.int16)
        if self.prev is None or self.prev.shape != grid.shape:
            changed = np.ones(grid.shape[:2], dtype=bool)
            self.tracks = {}
        else:
            changed = np.any(abs(grid - self.prev) >= 16, axis=2)
        self.prev = grid
        raw_boxes = boxes(ndimage.maximum_filter(changed, size=3))
        if not raw_boxes:
            stopped = {k: dict(obj, velocity=(0, 0), stamp=stamp)
                       for k, obj in self.tracks.items() if obj['velocity'] != (0, 0)}
            self.tracks = {**self.tracks, **stopped}
            return [f"D {obj['kind']} {k} v=0,0 at={at(obj['rect'])}" for k, obj in stopped.items()], [], self.tracks
        if len(raw_boxes) > 48:
            # Merge fine-grained changes without producing thousands of lines.
            raw_boxes = boxes(ndimage.maximum_filter(changed, size=13))
        def scale(b):
            return b[0]*step, b[1]*step, min(width, b[2]*step), min(height, b[3]*step)
        regions = [scale(b) for b in raw_boxes]
        lines = ['D region at=' + at(b) for b in regions[:32]]
        if len(regions) > 32:
            lines.append(f'X region detail truncated total={len(regions)}')

        # Flat HUD tracks and sprites separate from a dominant local backdrop.
        # Motion also admits objects over textured backgrounds.
        samples = grid[::12, ::12].reshape(-1, 3)
        color = np.median(samples, axis=0).astype(np.int16)
        fg = np.any(abs(grid - color) >= 22, axis=2)
        candidates = []
        for x, y, r, b in boxes(fg):
            w, h = r-x, b-y
            if min(w, h) < 2 or w*h > fg.size * 0.30:
                continue
            if w >= h*4 and w*step >= 40:
                row = grid[(b+y)//2, x:r]
                # Length of left fill before it changes to the empty track.
                edge = np.flatnonzero(np.any(abs(row-row[0]) >= 30, axis=1))
                fill = int(edge[0]) if edge.size else w
                if fill < 1 or fg[y:b, x:r].mean() < .75:
                    continue
                candidates.append(('bar', scale((x,y,r,b)), round(fill/w,3), tuple(row[0])))
            elif w*step >= 12 and h*step >= 12 and fg[y:b,x:r].mean() >= .5:
                candidates.append(('blob', scale((x,y,r,b)), None, ()))
        if self.tracks and not changed.all():
            for rect in regions:
                if any(overlap(rect, obj[1]) for obj in candidates):
                    continue
                x,y,r,b = rect
                if not fg[y//step:math.ceil(b/step), x//step:math.ceil(r/step)].any():
                    continue
                if 16 <= r-x <= width/5 and 16 <= b-y <= height/5:
                    candidates.append(('blob', rect, None, ()))
        current = {}
        for kind, rect, ratio, tint in candidates[:64]:
            x,y,r,b = rect
            mid = ((x+r)/2, (y+b)/2)
            matches = []
            for k, obj in self.tracks.items():
                if obj['kind'] != kind or k in current:
                    continue
                dt = min(stamp-obj['stamp'], .25)
                dx,dy = obj['velocity']
                px,py = obj['mid']
                distance = math.hypot(mid[0]-px-dt*dx, mid[1]-py-dt*dy)
                if distance <= max(32, min(width,height)*.09):
                    matches.append((distance, k))
            key = min(matches)[1] if matches else None
            old = self.tracks.get(key)
            if not old:
                self.serial[kind] += 1
                key = ('b' if kind == 'bar' else 'm') + str(self.serial[kind])
            vel = (0,0)
            if old:
                dt = max(.001, stamp-old['stamp'])
                vel = tuple(round((a-b)/dt) for a,b in zip(mid, old['mid']))
                if kind == 'bar' and ratio == 1 and np.max(np.abs(np.array(tint)-old['tint'])) >= 30:
                    ratio, tint = 0, old['tint']
            current[key] = dict(kind=kind, rect=rect, mid=mid, velocity=vel, stamp=stamp, fill=ratio, tint=tint)
            if not old or rect != old['rect'] or ratio != old['fill'] or vel != old['velocity']:
                value = f'fill={ratio:.3f}' if kind == 'bar' else f'v={vel[0]},{vel[1]}'
                lines.append(f'D {kind} {key} {value} at={at(rect)}')
        for k in self.tracks.keys() - current.keys():
            lines.append(f"D {self.tracks[k]['kind']} {k} vanished")
        self.tracks = current
        return lines, regions, current
