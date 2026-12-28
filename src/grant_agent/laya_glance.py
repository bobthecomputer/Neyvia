"""UI adapter for the shared Scene core.

Two transcription sources feed ONE vocabulary (manuals/cl/laya-glance.cl):
  * the perception layer (DOM/accessibility graph plus computed style facts),
    optionally fused with the screenshot's pixels for facts CSS cannot settle;
  * a plain screenshot, read by local OCR plus pixel measurement
    (``laya_glance_image``).

Instant learning (plan 21): labelled screenshots are episodes. Per-type
calibration counts are updated on every labelled write, so the very next glance
uses them. Node-level corrections ("this finding is fine", "this node is
clipped") are episodes too and change the next answer immediately. No training.

The answer is broken, fine or unknown. "Fine" needs a page whose every fact was
measured and, when a screenshot is given, a picture that was read and that shows
all the words of the page and no others. "Broken" needs a fault that cannot be the
intent of the page: on pages that are not Neyvia's own, one that the picture
confirms. Whatever was not seen or not read is named in ``unknownReasons``, and a
screenshot alone never proves a screen fine.
"""
from __future__ import annotations

import hashlib
from collections import OrderedDict
from contextlib import contextmanager
from threading import Lock
import json
from pathlib import Path
import re
import time

from .laya_glance_words import WORDLESS, compare, drawn, expected, words

REPO = Path(__file__).resolve().parents[2]
DOMAIN = 'ui-glance'
NODE_DOMAIN = 'scene:ui-node'
TYPES = ('see-through', 'clipped-text', 'raw-error', 'encoded-path', 'internal-id',
         'blank-render', 'overlap', 'unreadable-contrast', 'off-screen-control')
LEVEL = 0.95
BOUNDARY = 'Not broken means that no known drawing fault, code or English error text was seen. LAYA does not understand what the texts say.'

# Browser-side measurement only: no model, OCR, product mutation or CSS repair.
LAYOUT_PROBE = r"""() => {
  const box = e => { const r=e.getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; };
  const visible = e => {const s=getComputedStyle(e),r=e.getBoundingClientRect();
    return s.display!=='none' && s.visibility!=='hidden' && Number(s.opacity)!==0 && r.width>0 && r.height>0;};
  const all=[...document.querySelectorAll('body *')].filter(visible);
  // What a person can scroll to is neither cut nor lost, but only in the direction that scrolls.
  const scrollsX=e=>/auto|scroll/.test(getComputedStyle(e).overflowX)&&e.scrollWidth>e.clientWidth+1;
  const scrollsY=e=>/auto|scroll/.test(getComputedStyle(e).overflowY)&&e.scrollHeight>e.clientHeight+1;
  // What is fixed to the window does not move with the area around it.
  const sideways=e=>{for(let a=e;a&&getComputedStyle(a).position!=='fixed';a=a.parentElement)if(a!==e&&scrollsX(a))return true;return false;};
  const nodes=[];
  for(const e of all) {
    const b=box(e),s=getComputedStyle(e),control=e.matches('button,input,textarea,select,a[href],[role="button"]');
    const onScreen=b.x<innerWidth && b.y<innerHeight && b.x+b.w>0 && b.y+b.h>0;
    if(!onScreen && !control) continue;
    const text=[...e.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent).join('').trim();
    if(!text && !control) continue;
    const n={id:'layout-'+nodes.length,kind:control?'control':'text',attributes:{
      text:(e.getAttribute('aria-label')||text||e.getAttribute('placeholder')||'').slice(0,240),bounds:b},
      measurements:{source:'dom',onScreen,scrollsSideways:sideways(e),skipLink:e.matches('a[href^="#"]:not([href="#"]):not([href^="#/"])'),verticalVisible:b.y<innerHeight && b.y+b.h>0,fixed:s.position==='fixed',control}};
    if(control && onScreen) {
      const x=Math.max(0,Math.min(innerWidth-1,b.x+b.w/2)),y=Math.max(0,Math.min(innerHeight-1,b.y+b.h/2));
      const hit=document.elementFromPoint(x,y);
      if(hit && hit!==e && !e.contains(hit) && !hit.contains(e)) {
        const h=box(hit); n.measurements.coveredBy={tag:hit.tagName,bounds:h,
          overlapWidth:Math.max(0,Math.min(b.x+b.w,h.x+h.w)-Math.max(b.x,h.x)),
          overlapHeight:Math.max(0,Math.min(b.y+b.h,h.y+h.h)-Math.max(b.y,h.y))};
      }
      const icons=[...e.querySelectorAll('svg,img,[data-icon],.icon')].filter(visible);
      // A leading icon beside a label is not meant to be centred in its button.
      if(icons.length===1 && !e.innerText.trim() && !e.matches('input,textarea,select')) {
        const i=box(icons[0]); n.measurements.iconOffset={dx:(i.x+i.w/2)-(b.x+b.w/2),dy:(i.y+i.h/2)-(b.y+b.h/2)};
      }
    }
    if(text && onScreen) {
      const range=document.createRange(); range.selectNodeContents(e);
      const clip={left:0,right:0,top:0,bottom:0};
      let shown=[...range.getClientRects()].map(t=>[t,{...clip}]);
      for(let a=e,x=true,y=true;a && a!==document.body && (x || y);a=a.parentElement) {
        const cs=getComputedStyle(a),r=box(a);
        if(a!==e) {x=x && !scrollsX(a);y=y && !scrollsY(a);}
        const cx=x && /hidden|clip/.test(cs.overflowX),cy=y && /hidden|clip/.test(cs.overflowY);
        // Only a row cut through its letters is a fault. A row that is hidden whole (a closed answer, a text kept to two
        // rows, words for screen readers in a box of one pixel) and an end marked with dots are meant that way.
        shown=shown.filter(([t])=>!((cx || cy) && r.w<4 && r.h<4 || cx && (t.right<=r.x || t.left>=r.x+r.w) || cy && (t.bottom<=r.y+1 || t.top>=r.y+r.h-1)));
        for(const [t,cut] of shown) {
          if(cx) {cut.left=Math.max(cut.left,r.x-t.left); if(cs.textOverflow!=='ellipsis') cut.right=Math.max(cut.right,t.right-r.x-r.w);}
          if(cy) {cut.top=Math.max(cut.top,r.y-t.top);cut.bottom=Math.max(cut.bottom,t.bottom-r.y-r.h);} }
      }
      for(const [,cut] of shown) for(const side in clip) clip[side]=Math.max(clip[side],cut[side]);
      n.measurements.textClip=clip;
    }
    nodes.push(n);
  }
  return {schema:'neyvia.layout.v1',viewport:{width:innerWidth,height:innerHeight},nodes,
    truncated:false,source:'rendered DOM geometry; scroll content below the fold is not an off-screen defect'};
}"""


def layout_glance(scene, *, tolerance_px=2, on_purpose=()):
    """Cheap, exact geometry findings. Not a beauty score or pixel inspection.

    Only icon-only controls are centre-checked. Normal scroll content is excluded
    from viewport findings; clipped/covered visible controls are not. A link to
    skip the menu waits wholly outside until it is focused. Of another control
    there, a lost "Save" or one in a closed menu, the answer is not known.
    """
    if not isinstance(scene, dict) or scene.get('schema') != 'neyvia.layout.v1':
        raise ValueError('Expected a measured neyvia.layout.v1 observation')
    from .laya_glance_eyes import OUTSIDE, legacy_result, unusual
    started = time.perf_counter()
    width, height = scene['viewport']['width'], scene['viewport']['height']
    findings, unknown = [], ['The page was recorded only in part'] if scene.get('truncated') else []

    def add(node, kind, px):
        findings.append({'type': kind, 'node': node['id'], 'text': node['attributes'].get('text', ''),
                         'px': {k: round(float(v), 2) for k, v in px.items()}, 'bounds': node['attributes']['bounds']})

    for node in scene['nodes']:
        m, b = node['measurements'], node['attributes']['bounds']
        offset = m.get('iconOffset')
        if offset and max(abs(offset['dx']), abs(offset['dy'])) > tolerance_px:
            add(node, 'off-centre-icon', offset)
        clip = m.get('textClip', {})
        if clip and max(clip.values()) > tolerance_px:
            add(node, 'clipped-text', clip)
        cover = m.get('coveredBy')
        if cover and min(cover['overlapWidth'], cover['overlapHeight']) > tolerance_px:
            add(node, 'overlap', {'width': cover['overlapWidth'], 'height': cover['overlapHeight']})
        if m.get('control') and not m.get('scrollsSideways') and (m.get('onScreen') or m.get('fixed') or m.get('verticalVisible')):
            overflow = {'left': max(0, -b['x']), 'right': max(0, b['x'] + b['w'] - width)}
            if m.get('fixed'):
                overflow.update(top=max(0, -b['y']), bottom=max(0, b['y'] + b['h'] - height))
            if max(overflow.values()) > tolerance_px:
                add(node, 'outside-viewport', overflow)
                if unusual(findings[-1]) and not m.get('skipLink'):
                    unknown.append(OUTSIDE.format(findings[-1]['text'][:60]))
    certain = any(not unusual(f) and f['type'] not in on_purpose for f in findings)
    return legacy_result({'schema': 'neyvia.layout-glance.v1', 'ok': True, 'broken': None if unknown and not certain else certain,
            'complete': not unknown, 'findings': findings, 'unknown': unknown,
            'glanceMs': round((time.perf_counter() - started) * 1000, 3),
            'boundary': 'Rendered DOM geometry only; no model or screenshot tokens; not a visual-quality verdict.'}, on_purpose=on_purpose)


def _is_scene_nodes(rows):
    return bool(rows) and all(isinstance(r, dict) and 'measurements' in r and 'kind' in r for r in rows)


def _own_picture(scene):
    """The screenshot a scene was read from. A caller can write any path into a scene, so the file is opened only when
    its content is the picture the scene names."""
    source = scene.get('provenance') or {}
    path = Path(str(source.get('screenshotPath') or ''))
    if not source.get('screenshotSha256') or not path.is_file():
        return None
    with path.open('rb') as stream:
        return path.resolve() if hashlib.file_digest(stream, 'sha256').hexdigest() == source['screenshotSha256'] else None


def _lensed(scene):
    """Plan 24: run the registered program lenses on a pixel scene (no-op without any)."""
    if isinstance(scene, dict) and scene.get('measured') == 'approximate' and _own_picture(scene):
        from .scene_core.lenses import apply
        apply(scene)
    return scene


_pixel_scenes = OrderedDict()
_pixel_lock = Lock()


def _observed_pixels(image):
    """Reuse only raw observations. Lenses, calibration and lessons run on every visit."""
    from . import laya_glance_image as pixels
    path = Path(image).resolve()
    if not path.is_file():  # a device or a pipe never ends
        raise ValueError('There is no picture file at ' + str(path))
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    key = (str(path), digest, pixels.OCR_IDENTITY, pixels.SECOND_PASS_ENABLED)
    with _pixel_lock:
        saved = _pixel_scenes.get(key)
        if saved is not None:
            _pixel_scenes.move_to_end(key)
    if saved is not None:
        return json.loads(saved)
    scene = pixels.transcribe_image(path)
    provenance = scene['provenance']
    if not provenance['ocrError'] and not scene['metrics'].get('secondPassError') and provenance['screenshotSha256'] == digest:
        saved = json.dumps(scene, ensure_ascii=False).encode()
        if len(saved) <= 512 * 1024:
            with _pixel_lock:
                _pixel_scenes[key] = saved
                if len(_pixel_scenes) > 8:
                    _pixel_scenes.popitem(last=False)
    return scene


def _transcribe(observation):
    from .laya_ui_fix import is_tree_source
    if is_tree_source(observation):  # a web source tree + state: build, render privately, observe
        from .laya_ui_fix import transcribe as tree_scene
        return tree_scene(observation)
    if isinstance(observation, dict) and observation.get('image') and not observation.get('nodes'):
        scene = _observed_pixels(observation['image'])
        if observation.get('surface'):
            scene['surface'] = observation['surface']
        return _lensed(scene)
    value = observation
    while isinstance(value, dict) and 'state' in value and 'nodes' not in value:
        value = value['state']
    value = value.get('scene', value)
    if value.get('domain') == 'ui' and value.get('schema') == 'neyvia.scene.v1':
        return {**{k: v for k, v in value.items() if k != 'cutShort'}, 'truncated': value['cutShort']} if 'cutShort' in value else value
    if _is_scene_nodes(value.get('nodes')):
        return _lensed(value)  # already Scene-shaped (pixel transcription or a fused DOM scene)
    model = isinstance(value.get('text'), list)
    rows = value.get('nodes', value.get('elements', []))
    if model:
        rows = [{'id': f'{kind}-{i}', 'role': kind, 'text': r.get('text', r.get('description', '')),
                 'bounds': r.get('bounds'), 'certainty': r.get('certainty', 'uncertain')}
                for kind in ('text', 'layout', 'objects') for i, r in enumerate(value.get(kind, []))]
    nodes = []
    for i, r in enumerate(rows):
        facts = dict(r.get('facts', {}))
        if not model:
            facts.setdefault('source', 'dom')
        nodes.append({'id': str(r.get('id', i)), 'kind': r.get('role', 'unknown'),
                      'attributes': {'text': r.get('text', r.get('name', '')), 'bounds': r.get('bounds')},
                      'measurements': facts, 'relations': {'parent': r.get('parent')},
                      'certainty': r.get('certainty', 'observed')})
    scene = {'surface': value.get('surface', value.get('title', 'screenshot' if model else 'ui')),
             'layer': value.get('layer', 'image' if model else 'app'), 'nodes': nodes,
             'viewport': value.get('viewport'), 'truncated': bool(value.get('truncated')),
             'modelTranscription': model or value.get('modelTranscription', False),
             'provenance': value.get('source', value.get('provenance', {})) or {}, 'metrics': value.get('metrics', {})}
    if value.get('measured'):
        scene['measured'] = value['measured']
    if value.get('unknown'):
        scene['blindSpots'] = list(value['unknown'])  # what this observer says it cannot see
    return scene


def _for_every_judge(observation):
    """The shared judge knows only "truncated". Without it, a page with blind spots counts as completely seen there."""
    scene = _transcribe(observation)
    return {**scene, 'truncated': True, 'cutShort': bool(scene.get('truncated'))} if scene.get('blindSpots') else scene


def _vocabulary():
    path = REPO / 'manuals/cl/laya-glance.cl'
    rules = [json.loads(line.removeprefix('-- @bug ')) for line in path.read_text(encoding='utf-8').splitlines()
             if line.startswith('-- @bug ')]

    def condition(v):
        if 'field' in v:
            field = v['field']
            return {**v, 'field': field.replace('facts.', 'measurements.', 1) if field.startswith('facts.') else 'attributes.' + field}
        return {k: [condition(c) for c in values] for k, values in v.items()}
    from .laya_ui_fix import library_actions
    from .scene_core.lenses import with_branches

    def fix(r):
        # Named fix patterns in preference order (CL @bug "actions"), then recorded library
        # patches for this predicate. With none registered, the fix stays a review proposal.
        actions = list(r.get('actions', [])) + library_actions(r['type'])
        return {'action': actions[0] if r.get('actions') else 'ui.review-fix',
                'alternatives': actions[1:] if r.get('actions') else actions,
                'arguments': {'pattern': r['type'], 'instruction': r['fix']}}
    return with_branches([{'id': r['type'], 'condition': condition(r['predicate']), 'severity': 'error', 'means': r.get('means', ''),
             'evidence': ['attributes.text', 'attributes.bounds', 'measurements'], 'fix': fix(r)} for r in rules])


def ui_adapter():
    from .scene_core import Adapter

    def pixels(scene):
        path = _own_picture(scene)
        return (DOMAIN, {'image': str(path)}) if path else None
    from . import laya_ui_fix
    # Fixes act only on tree sources (a web source tree + rendered state); a perception
    # scene or screenshot has nothing to edit, so improve proposes for those.
    return Adapter(transcribe=_for_every_judge, vocabulary=_vocabulary, episode_input=pixels,
                   fixes=laya_ui_fix.fixes(), checkpoint=laya_ui_fix.checkpoint, restore=laya_ui_fix.restore)


def transcribe(observation, *, surface=None):
    from .scene_core import transcribe as shared
    scene = shared('ui', observation)
    if surface:
        scene = shared('ui', {**scene, 'surface': surface})
    return scene


# --- screenshot fusion for DOM scenes --------------------------------------

UNSEEN = ('canvas', 'iframe', 'frame', 'embed', 'object', 'video')  # what they paint is not reported by a page's observer


def _letters(node):
    """((left, top, right, bottom) of a DOM text's letters, is that exact?), or None when its size is not known. Fields and
    buttons are wider than their text, so its alignment and padding narrow the box. Of several rows, or of one row
    somewhere in a tall box, only the box around them is known."""
    m, b = node['measurements'], node['attributes'].get('bounds')
    natural, font = m.get('naturalTextWidth'), m.get('fontSize')
    if not b or not natural or not font:
        return None
    width, middle = min(natural, b['w']), b['y'] + b['h'] / 2
    left, right = b['x'] + (m.get('paddingLeft') or 0), b['x'] + b['w'] - (m.get('paddingRight') or 0)
    several = natural > right - left + 1 or b['h'] > 2.2 * font
    align = m.get('textAlign') or 'start'
    if align in ('center', '-webkit-center'):
        left = (left + right - width) / 2
    elif align in ('right', 'end'):
        left = right - width
    if several:
        return (left, b['y'], left + width, b['y'] + b['h']), False
    return (left, middle - 0.55 * font, left + width, middle + 0.65 * font), True


def _covered_fraction(one, two):
    """How much of the smaller of two DOM texts lies on the other, or None when that is not known: the letters may be
    elsewhere in their boxes, and a background may hide one of the two."""
    if not (drawn(one) and drawn(two)) or one['measurements'].get('transparentText') or two['measurements'].get('transparentText'):
        return 0.0
    areas = _letters(one), _letters(two)
    if None in areas:
        return None
    (a, sure), (b, certain) = areas
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    if not sure or not certain or any(n['measurements'].get('backgroundAlpha') != 0 for n in (one, two)):
        return None
    return w * h / min((r[2] - r[0]) * (r[3] - r[1]) for r in (a, b))


def _spaces_filled(node, box, px, sx, sy):
    """Is there ink where this text has its spaces? Alone on a flat ground a text leaves a free column at each of them, in
    every type face; above the baseline no underline fills them. Nor do letters leave a wide blank, as an icon beside a
    shorter text does. A single word has no space that could show it."""
    import numpy as np
    spaces = len(str(node['attributes']['text']).split()) - 1
    (left, top, right, bottom), font = box, node['measurements']['fontSize']
    X0, Y0, X1, Y1 = px.clamp_box(left * sx, (top + .3 * font) * sy, right * sx, (top + .7 * font) * sy)
    rows = px.distance(px.rgb[Y0:Y1, X0:X1], px.background(left * sx, top * sy, right * sx, bottom * sy)) > 40
    inked = np.flatnonzero(rows[rows.mean(axis=1) < .9].any(axis=0))
    if not len(inked) or not spaces:
        return False
    free = np.diff(np.concatenate(([-1], inked, [X1 - X0]))) - 1
    return free.max() < .6 * font * sx and 2 * (free[1:-1] >= .2 * font * sx).sum() <= spaces


def _both_painted(one, two, px, sx, sy):
    """Does the picture show the letters of both texts on each other? The page alone cannot tell that from two sides of a
    card, of which it draws one, and edges alone can be a photo or an icon. So each text must have ink where the other
    has none, the spaces between the words of both must be filled, and the ink must begin and end where these two do: a
    third text that lies on both has another length."""
    import numpy as np
    (a, _), (b, _) = _letters(one), _letters(two)
    if not _spaces_filled(one, a, px, sx, sy) or not _spaces_filled(two, b, px, sx, sy):
        return False
    left, right, top, bottom, font = min(a[0], b[0]), max(a[2], b[2]), min(a[1], b[1]), max(a[3], b[3]), one['measurements']['fontSize']
    X0, Y0, X1, Y1 = px.clamp_box((left - font) * sx, top * sy, (right + font) * sx, bottom * sy)
    column = (px.distance(px.rgb[Y0:Y1, X0:X1], px.background(left * sx, top * sy, right * sx, bottom * sy)) > 40).any(axis=0)
    at = (X0 + np.arange(X1 - X0) + .5) / sx
    if not column[abs(at - left) < .3 * font].any() or not column[abs(at - right) < .3 * font].any():
        return False
    if column[(at < left - .3 * font) | (at > right + .3 * font)].any():
        return False

    def ink(x0, y0, x1, y1):
        X0, Y0, X1, Y1 = px.clamp_box(x0 * sx, y0 * sy, x1 * sx, y1 * sy)
        if x1 <= x0 or y1 <= y0 or X1 - X0 < 2 or Y1 <= Y0:
            return False
        return (np.abs(np.diff(px.rgb[Y0:Y1, X0:X1].astype(int), axis=1)).max(axis=2) > 60).sum() >= 4  # edges of letters, not a colour gradient
    return all(ink(l, t, min(r, L - 1), d) or ink(max(l, R + 1), t, r, d) or ink(l, t, r, min(d, T - 1)) or ink(l, max(t, D + 1), r, d)
               for (l, t, r, d), (L, T, R, D) in ((a, b), (b, a)))


MEDIA = {'img', 'image', 'picture', 'svg', *UNSEEN}


def _empty_media(nodes, px, sx, sy):
    """The pictures, charts and frames of the page whose inside is one flat colour in the screenshot: a file that did not
    load, a chart that was never drawn. Icons and spacers are too small to say so."""
    import numpy as np
    empty = []
    own = [n['attributes']['bounds'] for n in nodes if drawn(n) and not n['measurements'].get('transparentText')]
    for node in nodes:
        b = node['attributes'].get('bounds')
        if node['kind'] not in MEDIA or node['attributes'].get('text') or not b:
            continue
        # Round corners and a frame are not the content.
        X0, Y0, X1, Y1 = px.clamp_box((b['x'] + .15 * b['w']) * sx, (b['y'] + .15 * b['h']) * sy, (b['x'] + .85 * b['w']) * sx, (b['y'] + .85 * b['h']) * sy)
        if X1 - X0 < 28 * sx or Y1 - Y0 < 28 * sy:
            continue
        keep = np.ones((Y1 - Y0, X1 - X0), bool)
        # Nor are the texts that the page writes on it, and the small sign that Chrome paints in the corner of a missing picture.
        # A text whose box holds the whole picture stands beside it.
        texts = [o for o in own if o['x'] > b['x'] or o['y'] > b['y'] or o['x'] + o['w'] < b['x'] + b['w'] or o['y'] + o['h'] < b['y'] + b['h']]
        for o in [{'x': b['x'], 'y': b['y'], 'w': 20, 'h': 20}, *texts]:
            x0, y0, x1, y1 = (int(v) for v in ((o['x'] - 2) * sx - X0, (o['y'] - 2) * sy - Y0, (o['x'] + o['w'] + 2) * sx - X0 + 1, (o['y'] + o['h'] + 2) * sy - Y0 + 1))
            keep[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = False
        inside = px.rgb[Y0:Y1, X0:X1][keep]
        if len(inside) >= .1 * keep.size and np.ptp(inside, axis=0).max() <= 8:
            empty.append(node)
    return empty


def _other_size(scene, width, height):
    """A picture of the whole window, or of a page longer than the window, does not lie on the page: every text would be
    looked up at the wrong place, where a dark neighbour makes an invisible one look readable."""
    view = scene.get('viewport') or {}
    if not view.get('width') or not view.get('height'):
        return False
    tall = view['height'] * width / view['width']  # as high as the page is at the width of the picture
    return abs(tall - height) > max(2, .01 * height)


def fuse_pixels(raw, screenshot):
    """Hold the page against its painted pixels. A text of the page whose whole box is one flat colour in the
    picture is covered, or the picture shows something else; a flat picture or chart may never have been drawn.
    Texts that cross are looked up in the picture."""
    import numpy as np
    from .laya_glance_image import _Pixels, load_rgb
    scene = _transcribe(raw)
    scene = {**scene, 'nodes': [{**n, 'measurements': dict(n['measurements'])} for n in scene['nodes']]}
    digest = hashlib.sha256(Path(screenshot).read_bytes()).hexdigest() if Path(screenshot).is_file() else None
    px = _Pixels(np.asarray(load_rgb(screenshot)[0]))
    view = scene.get('viewport') or {}
    if _other_size(scene, px.w, px.h):
        return _not_fully_seen(scene, f'The screenshot ({px.w} x {px.h}) does not have the shape of the page ({view["width"]:g} x {view["height"]:g}), so the two '
                               'were not compared. Give a picture of the page area alone, without the window around it')
    sx = px.w / float(view.get('width') or px.w)
    sy = px.h / float(view.get('height') or px.h)
    unseen = []
    for node in filter(drawn, scene['nodes']):
        m, b = node['measurements'], node['attributes']['bounds']
        X0, Y0, X1, Y1 = px.clamp_box(b['x'] * sx, b['y'] * sy, (b['x'] + b['w']) * sx, (b['y'] + b['h']) * sy)
        if (min(X1 - X0, Y1 - Y0) >= 8 and not m.get('transparentText')
                and (not m.get('scrolledOut') or expected(node, len(words(node['attributes']['text'])), view)[0] > 0)
                and np.ptp(px.rgb[Y0 + 2:Y1 - 2, X0 + 2:X1 - 2], axis=(0, 1)).max() <= 8):
            unseen.append(str(node['attributes']['text'])[:60])
    by_id = {n['id']: n for n in scene['nodes']}
    for node in scene['nodes']:
        met = [i for i in node['measurements'].get('overlap') or [] if i in by_id and _covered_fraction(node, by_id[i])]
        if met:
            node['measurements']['crossesInPicture'] = [i for i in met if _both_painted(node, by_id[i], px, sx, sy)]
    if unseen:
        _not_fully_seen(scene, f'{len(unseen)} text(s) of the page are not visible in the screenshot, first: "{unseen[0]}". '
                               'Something may cover them, or the picture shows another moment')
    empty = _empty_media(scene['nodes'], px, sx, sy)
    if empty:
        b = empty[0]['attributes']['bounds']
        _not_fully_seen(scene, f'{len(empty)} picture(s), chart(s) or frame(s) of the page are empty in the screenshot, first at '
                               f'x {b["x"]:.0f}, y {b["y"]:.0f}. LAYA cannot tell whether something should show there')
    scene['provenance'] = {**(scene.get('provenance') or {}), 'screenshotPath': str(Path(screenshot).resolve()), 'screenshotSha256': digest}
    return scene


def _not_fully_seen(scene, *reasons):
    """A scene with a part nobody looked at may show a fault, but it can never be called fine."""
    scene['truncated'] = True
    scene['unknownReasons'] = list(scene.get('unknownReasons', [])) + list(reasons)
    return scene


# --- calibration and instant node corrections ------------------------------

def _calibration_path(root):
    return Path(root) / '.neyvia/laya/calibration/ui-glance.json'


def pixel_version():
    """Identity of the pixel transcriber alone (scene caches key on this): its code, whatever the line endings of this
    copy, and the text reader of this computer. Counts made with one reader say nothing about another."""
    from . import laya_glance_image, laya_glance_ocr
    digest = hashlib.sha256(laya_glance_image.reader_version().encode())
    for module in (laya_glance_image, laya_glance_ocr):
        digest.update(Path(module.__file__).read_bytes().replace(b'\r\n', b'\n'))
    return digest.hexdigest()[:16] + ('-ocr2' if laya_glance_image.SECOND_PASS_ENABLED else '')


def transcriber_version():
    """Pixel transcriber plus vocabulary: calibration counts are valid only for both.

    Only what decides firing is bound (each predicate's type and condition, plus adopted lenses);
    fix actions, wording and means do not change which screenshots fire, so editing them must not
    orphan the shipped calibration (it did when @bug lines gained fix actions on track/laya-core)."""
    bugs = ''.join(json.dumps([r['type'], r['predicate']], sort_keys=True)
                   for r in (json.loads(l[len('-- @bug '):]) for l in (REPO / 'manuals/cl/laya-glance.cl').read_text(encoding='utf-8').splitlines()
                             if l.startswith('-- @bug ')))
    from .scene_core.lenses import identity
    return hashlib.sha256((pixel_version() + bugs + identity('screenshot')).encode()).hexdigest()[:16]


def conformal_lower(k, n):
    """Finite-sample conservative rate: k/(n+1). 19/19 correct -> 0.95."""
    return k / (n + 1) if n else 0.0


def calibration_from_counts(counts):
    out = {}
    for t, c in counts.items():
        tp, fp, tn, fn = c.get('tp', 0), c.get('fp', 0), c.get('tn', 0), c.get('fn', 0)
        out[t] = {**c, 'precisionLower': conformal_lower(tp, tp + fp), 'npvLower': conformal_lower(tn, tn + fn)}
    return out


SHIPPED_CALIBRATION = REPO / 'config/laya_glance_calibration.json'


def load_calibration(root, *, own_screens=False):
    """Per-predicate counts from the screenshots labelled in this root, for the reader and rules in use now.

    Counts say how often a rule was right on the screens that were labelled. Counts shipped with Neyvia would come
    from Neyvia's own screens, so they are used only for those (``own_screens``); on other pages "setup.exe" is
    usually ordinary content. None is shipped today: the last file matched no build since its transcriber changed."""
    version = transcriber_version()
    for path in ([_calibration_path(root)] if root else []) + ([SHIPPED_CALIBRATION] if own_screens else []):
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('transcriber') == version:
            return calibration_from_counts(data['counts'])
    return None


def _all_words(node):
    return re.sub(r'[\W_]+', ' ', str(node['attributes'].get('text') or '').lower()).strip()


def node_text(node):
    return _all_words(node)[:200]


def node_domain(predicate):
    return NODE_DOMAIN + ':' + predicate


def node_key(node, predicate):
    """The lesson input is the node's visible words only (the predicate is the
    domain), so similarity is not inflated by shared JSON keys. Of a long text it is
    the beginning, with a number that stands for all of it."""
    full = _all_words(node)
    return full if len(full) <= 200 else full[:200] + ' ' + str(int(hashlib.sha256(full.encode()).hexdigest()[:16], 16))


LESSON_RADIUS = 0.8  # cosine similarity of hashed word/bigram vectors (OCR-noise tolerant)
# Text-keyed lessons only for defects intrinsic to the words or the element.
# See-through, off-screen and blank renders depend on the surrounding layout:
# the same hero text is fine on home and wrong under a translucent panel.
LESSON_TYPES = ('clipped-text', 'raw-error', 'encoded-path', 'internal-id', 'overlap', 'unreadable-contrast')
WORDING = ('raw-error', 'encoded-path', 'internal-id')


def _extent(node, predicate, by_id):
    """How bad a fault of the paint is here (more is worse), or None when nobody measured it. "Fine" on a pale "Save"
    says nothing about an invisible one."""
    m, b = node['measurements'], node['attributes'].get('bounds')
    if predicate == 'unreadable-contrast' and m.get('contrastRatio') is not None:
        return -m['contrastRatio']
    if predicate == 'clipped-text' and b and (m.get('naturalTextWidth') or 0) > b['w'] and 1 <= b['h'] / (m.get('fontSize') or 1e9) <= 2.2:
        return m['naturalTextWidth'] - b['w']  # one row; how many rows of a longer text are cut is not reported
    if predicate == 'overlap' and m.get('source') != 'dom':
        return m.get('coveredFraction')
    if predicate == 'overlap':
        shares = [_covered_fraction(node, by_id[i]) if i in by_id else None for i in m.get('overlap') or [None]]
        return None if None in shares else max(shares)
    return None


def _node_lessons(root):
    """Latest explicit node lessons, grouped by predicate, with frozen vectors."""
    if not root:
        return {}
    import numpy as np
    from .laya_instant import store, latest_episodes
    local = store(str(root))
    local.refresh()
    lessons = {}
    for row in latest_episodes(local.rows):
        if row['domain'].startswith(NODE_DOMAIN + ':') and row['split'] != 'holdout':
            lessons.setdefault(row['domain'].rsplit(':', 1)[1], []).append(row)
    return {p: (rows, np.asarray([r['vector'] for r in rows], dtype=np.float32)) for p, rows in lessons.items()}


def learn_node(root, scene, node_id, predicate, label, reason, source, *, user='', layer='corrective', split=None):
    """Instant node lesson: 'broken' adds the finding to similar nodes, 'fine'
    suppresses it. Effective on the next glance; no training."""
    if label not in {'broken', 'fine'} or predicate not in LESSON_TYPES or not reason.strip():
        raise ValueError('A broken/fine label, a text-intrinsic predicate (%s) and a reason are required' % ', '.join(LESSON_TYPES))
    node = next(n for n in scene['nodes'] if n['id'] == node_id)
    if not node_text(node):
        raise ValueError('Node lessons need visible text')
    from .laya_instant import store
    return store(str(root)).learn(node_domain(predicate), node_key(node, predicate), label, source, user=user, layer=layer,
                                  split=split, evidence={'reason': reason, 'sceneSha256': scene.get('sha256'), 'node': node_id,
                                                         'text': node['attributes'].get('text'),
                                                         'extent': _extent(node, predicate, {n['id']: n for n in scene['nodes']})})


def _lesson_for(lessons, predicate, node):
    """The newest lesson taught on exactly these words, else the nearest similar one: (row, similarity, same words?).
    The words decide, not the key of the lesson: earlier versions left other alphabets out of the key."""
    entry = lessons.get(predicate)
    if not entry or not node_text(node):
        return None
    import numpy as np
    from .laya_instant import encode
    rows, matrix = entry
    text = str(node['attributes']['text']).split()
    same = [row for row in rows if str((row.get('evidence') or {}).get('text')).split() == text]
    if same:
        return max(same, key=lambda row: row['id']), 1.0, True
    vector, _ = encode(node_key(node, predicate), node_domain(predicate))
    if matrix.ndim != 2 or matrix.shape[1] != len(vector):  # lessons kept without a vector answer only for their own words
        return None
    sims = matrix @ vector
    i = int(np.argmax(sims))
    if sims[i] < LESSON_RADIUS:
        return None
    # Newest lesson among equally near ones wins (a correction supersedes).
    best = max((k for k in range(len(rows)) if sims[k] >= sims[i] - 1e-6), key=lambda k: rows[k]['id'])
    return rows[best], float(sims[best]), False


def _apply_lessons(result, scene, lessons):
    """'Fine' takes a finding away only on the very words it was taught on: "exit code 0" says nothing about
    "exit code 137". A fault of the paint must also be no worse than the one that was called fine. 'Broken' adds a
    finding where the page paints the text; on words that are only similar it asks for a look."""
    if not lessons:
        return result
    by_id = {n['id']: n for n in scene['nodes']}
    kept, learned = [], []
    for f in result['findings']:
        node = by_id.get(f['node'])
        hit = _lesson_for(lessons, f['predicate'], node) if node else None
        if hit and hit[2] and hit[0]['label'] == 'fine':
            then, now = (hit[0].get('evidence') or {}).get('extent'), _extent(node, f['predicate'], by_id)
            holds = f['predicate'] in WORDING or then is not None and now is not None and now <= then + .02 * max(1, abs(then))
            learned.append({'predicate': f['predicate'], 'node': f['node'], 'lesson': hit[0]['id'], 'similarity': 1.0,
                            'effect': 'suppressed' if holds else 'asks'})
            if holds:
                continue
            f = {**f, 'learned': 'fine elsewhere'}
        kept.append(f)
    seen = {(f['predicate'], f['node']) for f in kept}
    for predicate in lessons:
        for node in scene['nodes']:
            m = node['measurements']
            if (predicate, node['id']) in seen or m.get('userContent') or m.get('source') == 'dom' and not drawn(node):
                continue
            hit = _lesson_for(lessons, predicate, node)
            if hit and hit[0]['label'] == 'broken':
                told = hit[2] and not str(hit[0]['source']).startswith('model-look:')  # a model's look is an opinion, not a person's word
                kept.append({'predicate': predicate, 'node': node['id'], 'severity': 'error', 'learned': 'same words' if told else 'similar words',
                             'evidence': {'attributes.text': node['attributes'].get('text'), 'measurements': m, 'lesson': hit[0]['id'],
                                          'similarity': round(hit[1], 3), 'reason': (hit[0].get('evidence') or {}).get('reason')},
                             'fix': {'action': 'ui.review-fix', 'arguments': {'pattern': predicate}}})
                seen.add((predicate, node['id']))
                learned.append({'predicate': predicate, 'node': node['id'], 'lesson': hit[0]['id'], 'similarity': round(hit[1], 3), 'effect': 'added'})
    return {**result, 'findings': kept, 'lessons': learned}


def quotes(text):
    """Quoted UI strings in a review finding or label note ('PT-5. ...', "Ho ...")."""
    found = re.findall(r"[‘'\"“]([^'\"’”]{2,80})[’'\"”]", text or '')
    return [q for q in found if re.search(r'[A-Za-z]{2}', q)]


def locate_quote(scene, quote):
    """Text node that shows a quoted string (token overlap; OCR-noise tolerant)."""
    want = [t for t in re.findall(r'[a-z0-9]+', quote.lower()) if len(t) >= 2]
    if not want:
        return None
    best, score = None, 0.0
    for node in scene['nodes']:
        if node['kind'] != 'text':
            continue
        have = set(re.findall(r'[a-z0-9]+', node_text(node)))
        hit = sum(t in have for t in want) / len(want)
        if hit > score:
            best, score = node, hit
    return best['id'] if best is not None and score >= (1.0 if len(want) == 1 else 0.6) else None


# --- the glance --------------------------------------------------------------

def _apart(one, two):
    """Do no two words of these texts lie on each other, as the picture was read?"""
    return not any(min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > 0 and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > .25 * min(a[3], b[3])
                   for a in one for b in two)


def _plain(text):
    return all(word.raw.isascii() for word in words(text))


def _nothing_else_there(pair, nodes, found):
    """The ink where two unread texts cross is theirs only when nothing else of the page has its box there. And that a
    reader failed says something only about letters that every reader knows: other letters read there are a third text's."""
    others = [tuple(n['attributes']['bounds'][k] for k in 'xywh') for n in nodes if n not in pair and (drawn(n) or n['kind'] in MEDIA and n['attributes'].get('bounds'))]
    others += [box for row in found['foreign'] for box, text in row.items() if not _plain(text)]
    return _apart([(l, t, r - l, d - t) for (l, t, r, d), _ in map(_letters, pair)], others) and all(_plain(n['attributes']['text']) for n in pair)


def _picture_contrast(m, seen):
    """Settle the contrast of a text with that of its own words in the picture, [ratio or None]. The page may not know it,
    or may give the text the colour of its ground: then the real ground, a photo beside it perhaps, is not reported. A
    low contrast that the page measured stays. A good one does not when most of the words are pale in the picture. The
    same holds for a text in a transparent colour, which a gradient or a canvas paints."""
    known, pale = m.get('contrastRatio'), sorted(s or 0 for s in seen)[len(seen) // 2] < 3
    if (known is None or known < 1.5) and None not in seen and min(seen) >= 4.5:
        m.update(contrastRatio=min(seen), contrastSource='pixels')
    elif known is not None and known >= 4.5 and pale:
        m.update(contrastRatio=None, contrastSource='the page and the picture differ')
    elif m.get('transparentText') and pale:
        m['transparentText'] = False  # it shows, so its contrast is a question


def _cut_through(node, read):
    """Which of these words, [(word, (top, bottom) of its ink, foot of its line)], show only a part of their letters?

    Capitals, digits and letters like "h" are at least .55 of the letter size high, in nearly every type face .65; only the
    digits of a few old faces are as low as an "x". A single row also stands in the middle of its box: then ink that ends
    short of the usual line, above or below, settles it. And the tails of "g" and "y" reach below the other words of their line."""
    font, b, area = node['measurements'].get('fontSize'), node['attributes']['bounds'], _letters(node)
    if not font:
        return []
    middle, cut = b['y'] + b['h'] / 2, []
    for word, ink, foot in read:
        if not ink:
            continue
        top, bottom = ink
        digit = re.search(r'\d', word) or re.fullmatch(r'[IOlo]+', word)  # a reader takes "10" for "Io"
        high = not digit and re.search(r'[A-Zbdfhkl]', word)
        short = area and area[1] and (bottom < middle + .2 * font or high and top > middle - .2 * font)
        if (high or digit) and bottom - top < (.62 if short else .48 if high else .42) * font \
                or re.search(r'[gjpqy]', word) and foot is not None and bottom - foot < .05 * font:
            cut.append(word)
    return cut


def cross_check(raw, pixel_scene):
    """Merge a pixel transcription into a DOM scene.

    The picture must show every word of the page and no others; if not, something
    covers the page, or a frame, a closed shadow root or a canvas painted words that
    its observer cannot report, and the scene cannot certify a clean screen. The same
    holds when the picture could not be read, or has text-like places without words.
    Pixel text nodes are added with ``px:`` ids so pixel-only defects are still seen.
    The contrast of a text is taken from its own words in the picture where the page
    does not know it.
    """
    view, pv = raw.get('viewport') or {}, pixel_scene.get('viewport') or {}
    if _other_size(raw, pv.get('width') or 1, pv.get('height') or 1):
        return raw  # fuse_pixels has said so
    nodes = [{**n, 'measurements': dict(n['measurements'])} for n in raw['nodes']]
    sx = (view.get('width') or pv.get('width') or 1) / float(pv.get('width') or 1)
    sy = (view.get('height') or pv.get('height') or 1) / float(pv.get('height') or 1)
    error = (pixel_scene.get('provenance') or {}).get('ocrError')
    lines, contrast, ink = [], {}, {}
    for n in pixel_scene['nodes']:
        if n['kind'] == 'text' and n['attributes'].get('wordBounds'):
            a = n['attributes']
            boxes = [(x * sx, y * sy, w * sx, h * sy) for x, y, w, h in a['wordBounds']]
            lines.append(list(zip(a['words'], boxes)))
            contrast.update(zip(boxes, a['wordContrast']))
            rows = [at and (at[0] * sy, at[1] * sy) for at in a['wordInk']]
            # Where the words without a tail end. An underline can only lower that, so the highest one counts.
            foot = min((at[1] for word, at in zip(a['words'], rows) if at and re.fullmatch(r'[A-PR-Za-fhik-or-xz.]+', word)), default=None)
            ink.update((box, (word, at, foot)) for word, box, at in zip(a['words'], boxes, rows))
    found = compare(nodes, lines, view)
    merged = {**{k: v for k, v in raw.items() if k != 'blindSpots'}, 'nodes': nodes + [{**n, 'id': 'px:' + n['id']} for n in pixel_scene['nodes']]}
    merged['metrics'] = {**(raw.get('metrics') or {}), 'pixelLines': len(lines), 'pixelMs': pixel_scene['metrics'].get('totalMs'),
                         'domCoverageOfPixelText': None if error or not lines else round(1 - len(found['foreign']) / len(lines), 3)}
    for node in filter(drawn, nodes):
        m, read = node['measurements'], found['boxes'][node['id']]
        cut = _cut_through(node, [ink[box] for box in dict.fromkeys(read)])
        if cut and node['id'] not in found['partial']:
            found['partial'].add(node['id'])
            found['hidden'].append((node, ' '.join(cut)))
        m['readInPicture'] = bool(read) and node['id'] not in found['partial']
        if m['readInPicture']:
            _picture_contrast(m, [contrast[box] for box in read])
    if error:
        return _not_fully_seen(merged, f'The text in the screenshot could not be read, so the page was not cross-checked ({error})')
    by_id = {n['id']: n for n in nodes}
    for node in nodes:
        m, key = node['measurements'], node['id']
        if m.get('overlap') and key in found['boxes']:
            boxes, whole = found['boxes'], found['boxes'].keys() - found['partial']
            m['readApart'] = [i for i in m['overlap'] if {key, i} <= whole and _apart(boxes[key], boxes[i])]
            m['crossesInPicture'] = [i for i in m.get('crossesInPicture', []) if {key, i} <= found['partial']
                                     and _nothing_else_there((node, by_id[i]), nodes, found)]
    # Bullets of a password, stars and the like: the page has a text there, but no words. Icons beside a label look
    # like short text too; a word is more than twice as wide as it is high.
    wordless = [n['attributes']['bounds'] for n in nodes if n['attributes'].get('bounds') and not words(n['attributes'].get('text'))
                and (n['attributes'].get('text') or n['kind'] in WORDLESS)]
    unread = [u for u in pixel_scene.get('unread', []) if u['w'] > 2 * u['h'] and not any(
        b['x'] - 4 <= (u['x'] + u['w'] / 2) * sx <= b['x'] + b['w'] + 4 and b['y'] - 4 <= (u['y'] + u['h'] / 2) * sy <= b['y'] + b['h'] + 4
        and b['h'] <= 4 * u['h'] * sy for b in wordless)]
    if unread:
        _not_fully_seen(merged, f'{len(unread)} place(s) in the screenshot look like text that could not be read, '
                                f'first at x {unread[0]["x"]}, y {unread[0]["y"]}')
    if found['foreign']:
        longest = max((' '.join(row.values()) for row in found['foreign']), key=len)
        _not_fully_seen(merged, f'The screenshot shows text that the page does not report: "{longest[:80]}"')
    hidden = [(str(node['attributes']['text']), lost) for node, lost in found['hidden'] if not node['measurements'].get('transparentText')]
    unpainted = [str(node['attributes']['text']) for node, _ in found['hidden'] if node['measurements'].get('transparentText')]
    if unpainted:
        _not_fully_seen(merged, f'"{unpainted[0][:60]}" is on the page in a transparent colour and was not found whole in the screenshot, '
                                'so perhaps nobody sees it. LAYA cannot tell whether it should show')
    if hidden:
        text, lost = hidden[0]
        _not_fully_seen(merged, f'{len(hidden)} text(s) of the page were not found whole in the screenshot, first: "{text[:60]}"'
                                + (f', where "{lost[:60]}" is missing' if lost else '') + '. Something may cover it, or the letters could not be read')
    if not lines and not found['hidden']:
        _not_fully_seen(merged, 'No words were found in the screenshot or in the page, so nothing shows that the page is drawn')
    return merged


# Each rule was written for Neyvia's own screens. On another page what it finds can be the intent: setup.exe in a
# download list, a course about "TypeError: ...", a text cut after two rows with "Read more", a dialog whose frame is
# transparent, white words on a photo that the page's observer does not connect with them.
def _doubt(finding, scene, calibration, own_screens, blind):
    """Why this finding alone may not call the screen broken, or None when it may."""
    from .laya_glance_eyes import unusual
    predicate, learned = finding['predicate'], finding.get('learned')
    evidence = finding.get('evidence') or {}
    text = str(evidence.get('attributes.text') or '')[:60]
    if learned == 'fine elsewhere':
        return f'"{text}" was marked as fine, but here {predicate} is worse, or was not measured'
    if scene.get('modelTranscription'):
        return 'a model described this screen; nothing was measured'
    if learned:
        # The lesson is about words. Whether another place with them is cut or covered was not measured here.
        if learned != 'same words' or predicate not in WORDING:
            return f'"{text}" resembles a text that was marked as {predicate}'
        m = evidence['measurements']
        if m.get('source') != 'dom' or m.get('readInPicture', own_screens or not blind):
            return None
        return f'"{text}" was marked as {predicate}, but ' + (
            'it was not found whole in the screenshot' if 'readInPicture' in m else 'only a screenshot of the page can show whether something covers it')
    if unusual(finding):
        return f'"{text}" touches another text, and how much of it is hidden was not measured' + (
            '' if 'readApart' in (evidence.get('measurements') or {}) else '. A screenshot of the page can show it')
    if finding['node'].startswith('px:') or scene.get('measured') == 'approximate':
        if (calibration or {}).get(predicate, {}).get('precisionLower', 0) >= LEVEL:
            return None
        return f'The picture may show {predicate}' + (f' in "{text}"' if text else '') + ', but no labelled pictures prove that LAYA recognises this reliably here'
    if not own_screens and predicate != 'overlap':  # an overlap comes this far only when the picture confirms it
        return (f'"{text}"' if text else 'A part without words') + f' looks like {predicate}, but it can be ' + (
            'ordinary content of this page' if predicate in WORDING else 'the intent of this page')
    return None


def _open(questions, where, by_id, scene, told):
    """What could not be settled about the page, in plain words."""
    said = []
    for predicate in sorted(questions):
        nodes = [by_id[i] for i in where.get(predicate, []) if i in by_id and not i.startswith('px:')]
        node = next((n for n in nodes if n['attributes'].get('text')), None)
        text = f'"{str(node["attributes"]["text"])[:60]}"' if node else 'a part without words'
        if node and node['measurements'].get('opacity') == 0:
            said.append(f'{text} is on the page but fully transparent, so nobody sees it. LAYA cannot tell whether it should show')
        elif predicate == 'unreadable-contrast':
            said.append(f'The contrast of {text} could not be measured')
        else:
            said.append(f'Whether {text} has the fault {predicate} could not be measured')
    if scene.get('truncated') and not told:
        said.append('The page was recorded only in part')
    if scene.get('modelTranscription'):
        said.append('A model described this screen; nothing was measured')
    if not scene['nodes']:
        said.append('Nothing of the page was recorded')
    return said


def _settle_overlaps(findings, scene):
    """The collector reports crossing boxes. That is an overlap only when letters cross: the boxes of two labels in a row
    often touch while their words do not, and of two texts at one place the page may draw only one."""
    by_id, kept = {n['id']: n for n in scene['nodes']}, []
    for f in findings:
        node = by_id.get(f['node'])
        m = node['measurements'] if node else {}
        if f['predicate'] == 'overlap' and not f.get('learned') and m.get('source') == 'dom' \
                and m.get('coveredFraction') is None and not m.get('coveredBy'):
            others = {i: by_id[i] for i in m['overlap'] if i in by_id}
            shares = {i: 0.0 if i in m.get('readApart', []) else _covered_fraction(node, other) for i, other in others.items()}
            if len(others) == len(m['overlap']) and not any(share is None or share for share in shares.values()):
                continue
            # Certain when the picture was read, has letters of both at that place, and neither text could be read whole.
            seen = [shares[i] for i in m.get('crossesInPicture', []) if 'readApart' in m]
            f = {**f, 'evidence': {**f['evidence'], 'measurements': {**m, 'coveredFraction': round(max(seen), 3) if seen else None}}}
        kept.append(f)
    return kept


def glance(scene=None, *, root=None, screenshot=None, fuzzy=False, calibration=None, user='', lessons=None, record=True,
           on_purpose=(), own_screens=False):
    """Judge one UI observation.

    * screenshot only: the pixels are transcribed (OCR + measured facts). A finding
      is admitted through per-predicate calibration; a clean answer never is, since
      hidden controls and covered text do not show in a picture;
    * DOM scene: exact predicates; a clean answer needs complete coverage;
    * DOM scene + screenshot: the pixel transcription is merged in, so the
      screenshot cross-checks the DOM and settles contrast that CSS cannot.
      Of a page that is not Neyvia's own, only an overlap that the picture confirms
      is a certain fault; the rest is listed in ``advisory`` for a look.
      Pixel-only findings count as defects only where calibration trusts that
      predicate at 0.95; otherwise they make the verdict uncertain.
    ``own_screens`` says that the page is Neyvia's own, which every rule was written
    for; there technical wording or a cut text is always a fault. ``fuzzy`` is accepted for
    older callers and does nothing: no rule or lesson can settle a page's quality. Returns the judge
    verdict plus ``bugs`` [{type,node,evidence,fix}], ``broken`` (True/False/None),
    ``unknownReasons`` in plain words and timing.
    """
    if isinstance(scene, dict) and scene.get('schema') == 'neyvia.layout.v1':
        return layout_glance(scene, on_purpose=on_purpose)
    if isinstance(scene, dict) and scene.get('image') and not scene.get('nodes'):
        raise ValueError('Give the picture as "screenshot": a scene holds what was observed, not a file to open')
    from .laya_glance_eyes import legacy_result
    from .scene_core import admit_approximate, judge, vocabulary
    started = time.perf_counter()
    pictured = _transcribe({'image': screenshot}) if screenshot else None
    if scene is None:
        if not screenshot:
            raise ValueError('Supply a scene or a screenshot')
        raw = pictured
    elif screenshot:
        raw = cross_check(fuse_pixels(scene, screenshot), pictured)
    else:
        raw = _transcribe(scene)
    # Unless a picture is read, nobody looked where the page's observer cannot: in frames and canvases, and at what covers a text.
    compared = 'pixelLines' in (raw.get('metrics') or {})  # not when the picture has another shape than the page
    blind = [] if compared or raw.get('measured') == 'approximate' else list(raw.get('blindSpots', [])) + sorted(
        {n['kind'] + ' content' for n in raw['nodes'] if n['kind'] in UNSEEN})
    scene = transcribe({k: v for k, v in raw.items() if k != 'blindSpots'})
    reasons = list(raw.get('unknownReasons', []))
    if blind:
        reasons.append('Not seen without reading a screenshot of the page: ' + '; '.join(str(b) for b in blind[:6]))
    rules = vocabulary('ui')
    approximate = scene.get('measured') == 'approximate'
    mixed = any(n['id'].startswith('px:') for n in scene['nodes'])
    if calibration is None and (approximate or mixed):
        calibration = load_calibration(root, own_screens=own_screens)
    result = judge(scene, rules, record=False, calibration=calibration, level=LEVEL)
    by_id = {n['id']: n for n in scene['nodes']}
    result = _apply_lessons(result, scene, _node_lessons(root) if lessons is None else lessons)
    findings = _settle_overlaps(result['findings'], scene)
    doubts = [None if f['predicate'] in on_purpose else _doubt(f, scene, calibration, own_screens, blind) for f in findings]
    certain = [f for f, doubt in zip(findings, doubts) if doubt is None and f['predicate'] not in on_purpose]
    doubtful = [f for f, doubt in zip(findings, doubts) if doubt]
    # Pixel predicates are evaluated on pixel nodes too; only the DOM's own unknowns block a clean answer.
    unknown = result['unknown'] if not mixed else sorted(
        p for p, ids in result['unknownNodes'].items() if any(not i.startswith('px:') for i in ids))
    complete = bool(scene['nodes']) and not unknown and not scene.get('truncated') and not scene.get('modelTranscription') and not blind
    admitted = bool(certain) or (complete and not doubtful and not approximate)
    if not certain:
        reasons += dict.fromkeys(d for d in doubts if d)
        reasons += [] if approximate else _open(unknown, result['unknownNodes'], by_id, scene, bool(raw.get('unknownReasons')))
    result.update(unknown=unknown, complete=complete, admitted=admitted, unknownReasons=reasons,
                  escalation=None if admitted else result.get('escalation') or {'kind': 'one-model-look', 'maxCalls': 1, 'maxScreenshots': 1, 'tour': False})
    if approximate:
        # Everything that fired stays listed here; admission.trustedFired names what the counts support.
        result.update({k: v for k, v in admit_approximate(findings, rules, calibration, LEVEL).items() if k in ('confidence', 'confidenceMeaning', 'admission')},
                      findings=findings, confidenceKind='calibrated-episodes' if calibration else 'uncalibrated')
        if any(f.get('learned') for f in certain):
            result.update(confidence=1.0, confidenceKind='explicit-lesson')
        error, unread = raw.get('provenance', {}).get('ocrError'), raw.get('metrics', {}).get('unreadPlaces')
        if error:
            reasons.append(f'The text in the screenshot could not be read ({error})')
        elif unread and not certain:
            reasons.append(f'{unread} place(s) in the screenshot look like text that could not be read')
        if not findings:
            reasons.append('A screenshot alone cannot prove a screen fine: hidden controls and covered text do not show in it')
    else:
        silenced = [f for f in findings if f['predicate'] in on_purpose]
        by_count = [f for f in certain if f['node'].startswith('px:') and not f.get('learned')]
        result.update(findings=certain + silenced, advisory=doubtful)
        result.update(confidence=1.0 if admitted else 0.0,
                      confidenceKind=('calibrated-episodes' if by_count and len(by_count) == len(certain) else 'observed-predicate') if admitted else 'uncalibrated')
    if pictured:
        seen = pictured.get('provenance') or {}
        result['textReader'] = {'name': seen.get('ocr'), 'error': seen.get('ocrError') or pictured['metrics'].get('secondPassError'), 'unreadPlaces': pictured['metrics'].get('unreadPlaces')}
    bugs = [{'type': f['predicate'], 'node': f['node'], 'evidence': f['evidence'], 'fix': f['fix']} for f in result['findings']]
    unknown_texts = {p: [str(by_id[i]['attributes'].get('text') or i)[:40] for i in ids if i in by_id and not (mixed and i.startswith('px:'))]
                     for p, ids in result.get('unknownNodes', {}).items()}
    verdict = legacy_result({**result, 'bugs': bugs, 'broken': bool(certain) if admitted else None, 'unknownTexts': unknown_texts,
            'transcriptionMs': scene.get('transcriptionMs'), 'sceneMetrics': scene.get('metrics', {}),
            'glanceMs': (time.perf_counter() - started) * 1000, 'layer': scene.get('layer'), 'boundary': BOUNDARY}, on_purpose=on_purpose)
    if root and record and admitted and not approximate and not mixed:
        from .scene_core import episode
        try:
            verdict['episode'] = episode(root, scene, 'broken' if verdict['broken'] else 'fine', 'Observed predicate outcome',
                                         'judge:' + scene['sha256'] + ':' + result['vocabularySha256'], weight=.25)
        except (OSError, ImportError) as exc:  # remembering is extra; the answer stands without it
            verdict['episodeNotSaved'] = str(exc)
    return verdict


@contextmanager
def kept_picture(root, screenshot, suffix='.png'):
    """The copy of a labelled screenshot that stays beside its lesson. When nothing is learned, no copy of the
    person's screen stays behind."""
    raw = Path(screenshot).read_bytes()
    frozen = Path(root) / '.neyvia/laya/glance-images' / (hashlib.sha256(raw).hexdigest() + suffix)
    frozen.parent.mkdir(parents=True, exist_ok=True)
    new = not frozen.exists()
    if new:
        frozen.write_bytes(raw)
    try:
        yield frozen.resolve()
    except BaseException:
        if new:
            frozen.unlink(missing_ok=True)
        raise


def learn(root, screenshot, label, reason, source, *, surface='', split=None, types=None, fired=None):
    """Write one labelled screenshot episode. ``types`` (dict type->0/1) also
    updates per-type calibration counts immediately (instant admission).
    ``fired`` (predicates the pixel glance raised) skips re-transcription."""
    if label not in {'broken', 'fine'} or not reason.strip():
        raise ValueError('A broken/fine label and a reason are required')
    from .laya_instant import store
    with kept_picture(root, screenshot) as frozen:
        result = store(str(root)).learn(DOMAIN, {'image': str(frozen)}, label, source,
                                        evidence={'reason': reason, 'surface': surface, 'sourceScreenshot': str(screenshot),
                                                  **({'types': types} if types else {})}, split=split)
    if types and split != 'holdout':
        if fired is None:
            verdict = glance(screenshot=str(frozen), root=root, calibration={}, lessons={}, record=False)
            reader = verdict['textReader']
            if reader['error'] or reader['unreadPlaces']:
                # Rules that found nothing in unread text were not right about it.
                return {**result, 'calibration': None, 'notCounted': reader['error'] or f"{reader['unreadPlaces']} place(s) look like text that could not be read"}
            fired = {f['type'] for f in verdict['bugs']}
        result['calibration'] = update_calibration(root, source, set(fired), types)
    return result


def update_calibration(root, source, fired, types):
    """Idempotent per source: replace this screenshot's contribution, then save."""
    path = _calibration_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    version = transcriber_version()
    data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if data.get('transcriber') != version:
        data = {'transcriber': version, 'level': LEVEL, 'sources': {}}
    data['sources'][source] = {t: [int(t in fired), int(bool(types.get(t)))] for t in TYPES if t in types}
    counts = {t: {'tp': 0, 'fp': 0, 'tn': 0, 'fn': 0} for t in TYPES}
    for rows in data['sources'].values():
        for t, (f, y) in rows.items():
            counts[t]['tp' if f and y else 'fp' if f else 'fn' if y else 'tn'] += 1
    data['counts'] = counts
    data['updatedAt'] = time.time()
    path.write_text(json.dumps(data, indent=1), encoding='utf-8')
    return {t: {k: counts[t][k] for k in ('tp', 'fp', 'tn', 'fn')} for t in TYPES}
