"""Focused self-checks for media/native tool boundaries; no service or desktop input."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def check_ocr(base):
    from PIL import Image, ImageDraw, ImageFont
    from .laya_glance_image import _recognize, _image_box
    import numpy as np
    image = Image.new('RGBA', (1920, 220), '#111314')
    draw = ImageDraw.Draw(image)
    fonts = ('C:/Windows/Fonts/segoeui.ttf', '/System/Library/Fonts/Supplemental/Arial.ttf',
             '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')  # a plain letter this system carries
    font = ImageFont.truetype(next((name for name in fonts if Path(name).is_file()), fonts[0]), 46)
    draw.text((101, 34), 'A little space.', font=font, fill='white')
    draw.text((101, 104), 'A lot to grow.', font=font, fill='white')
    image.save(base / 'ocr-caption.png')
    observed = []
    for label, im, factor in [('native', image, 1), ('scaled', image.resize((960, 110)), .5)]:
        lines = _recognize(im)
        assert len(lines) == 2, lines
        ink = np.asarray(im.convert('RGB')).min(axis=2) > 190
        for text, words in lines:
            x0, y0 = min(w[1] for w in words), min(w[2] for w in words)
            x1, y1 = max(w[1]+w[3] for w in words), max(w[2]+w[4] for w in words)
            # Native OCR approximates glyph bounds. Its transformed boxes must
            # overlap the actual corresponding ink, not the next line/background.
            expected = 44*factor if 'little' in text else 114*factor
            assert abs(y0-expected) < 14*factor, (label, text, y0, expected)
            region = ink[max(0,int(y0)):int(y1)+1, max(0,int(x0)):int(x1)+1]
            assert region.any(), (label, text)
        observed.append({'input': label, 'size': im.size, 'lines': lines})
    assert _image_box((10,20,30,40), None, 200, 100) == (10,20,30,40)
    assert all(abs(a-b)<1e-8 for a,b in zip(_image_box((10,20,30,40),90,200,100),(90,-40,40,30)))
    assert _image_box((-10,0,20,20),0,200,100)[0] == -10  # no hiding edge evidence
    from unittest.mock import patch
    from .laya_video import _glance_identity
    with patch('grant_agent.laya_glance.load_calibration', return_value=None):
        try:_glance_identity()
        except RuntimeError as exc:assert 'calibration' in str(exc)
        else:raise AssertionError('stale calibration must not yield approval/cache identity')
    with patch('grant_agent.laya_glance.load_calibration', return_value={'proof':{'tp':19}}):a=_glance_identity()
    with patch('grant_agent.laya_glance.load_calibration', return_value={'proof':{'tp':20}}):b=_glance_identity()
    assert a != b, 'changed measured calibration must invalidate glance and video facts'
    return observed


def check_frames(base):
    from . import craft_apps as C
    from PIL import Image
    ffmpeg, _ = C.media_tools()
    if not ffmpeg:
        raise FileNotFoundError("[Errno 2] No such file or directory: 'ffmpeg'")
    video = base / 'motion.mp4'
    subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=size=320x180:rate=10',
                    '-t','2','-pix_fmt','yuv420p',str(video)], check=True, capture_output=True, creationflags=C.NO_WINDOW)
    frames, sheet = C.frames(video, [i/10 for i in range(1,20)], base/'frames')
    assert len(frames)==19 and all(p.get('exists') and p.get('width')==320 and p.get('height')==180 for p in frames)
    with Image.open(sheet['path']) as im:
        assert im.size == (2560,1920), im.size
    rejected = []
    for value in ([],[0]*201,[-1],[float('nan')],[float('inf')],[True]):
        try:
            C.frames(video,value,base/'invalid')
        except C.CraftError:
            rejected.append(repr(value)[:60])
        else:
            raise AssertionError('invalid frame request admitted')
    assert not (base/'invalid').exists()
    manifest=json.loads((ROOT/'apps/filmcraft/neyvia.module.json').read_text())
    def find(value):
        if isinstance(value,dict):
            if value.get('name')=='neyvia.mod.filmcraft.frames':return value
            for v in value.values():
                if (got:=find(v)):return got
        elif isinstance(value,list):
            for v in value:
                if (got:=find(v)):return got
    assert find(manifest)['inputSchema']['properties']['at']['maxItems']==200
    manual=(ROOT/'manuals/cl/filmcraft.cl').read_text(encoding='utf-8')
    assert all('#1..200' in line for line in manual.splitlines() if line.startswith(('A neyvia.mod.filmcraft.frames(', 'P frames(')))
    return {'frames':frames,'sheet':sheet,'invalidRefused':rejected}


def check_title_guard(base):
    from types import SimpleNamespace
    from .neyvia_cua import CuaService
    service=object.__new__(CuaService)
    window={'windowId':17,'pid':123,'exe':'C:/Users/user/Projects/Neyvia/bin/blender.exe',
            'processName':'blender.exe','processStartTime':456,'title':'Neyvia garden.blend - Blender'}
    seen=[]
    session={'id':'proof','status':'active','allow':[{'app':'blender'}], '_windowPins':{17:dict(window)},
             '_processes':[SimpleNamespace(contains=lambda pid:pid==123)],
             '_resolveTarget':lambda identity:dict(window), '_targetGuard':lambda w:seen.append(w['windowId'])}
    assert service.target(session,{'window_id':17})['title']==window['title']
    assert seen==[17], 'private desktop guard must still run'
    processes=session['_processes'];session['_processes']=[SimpleNamespace(contains=lambda pid:False)]
    try:service.target(session,{'window_id':17})
    except ValueError as exc:assert str(exc)=='app_not_allowed'
    else:raise AssertionError('window outside the launch job admitted')
    session['_processes']=processes
    refused=[]
    for kind, change in [('foreign-pid',{'pid':999}),('reused-process',{'processStartTime':999}),
                         ('foreign-app',{'processName':'other.exe'}),('host',{'exe':'C:/Apps/neyvia.exe','processName':'neyvia.exe'})]:
        old=dict(window);window.update(change)
        try:
            service.target(session,{'window_id':17})
        except ValueError:
            refused.append(kind)
        else:
            raise AssertionError(kind+' admitted')
        window.clear();window.update(old)
    def private_refusal(w):raise RuntimeError('private_desktop_mismatch')
    session['_targetGuard']=private_refusal
    try:service.target(session,{'window_id':17})
    except RuntimeError as exc:assert str(exc)=='private_desktop_mismatch'
    else:raise AssertionError('desktop guard bypassed')
    # Exercise host exclusion independently of app/pin refusals, even if a
    # malformed session were to contain an otherwise matching host grant.
    window.update(exe='C:/Apps/neyvia.exe',processName='neyvia.exe')
    session.update(allow=[{'app':'neyvia'}],_windowPins={17:dict(window)},_targetGuard=lambda w:None)
    try:service.target(session,{'window_id':17})
    except ValueError as exc:assert str(exc)=='app_not_allowed'
    else:raise AssertionError('protected host admitted')
    return {'titleAccepted':'Neyvia garden.blend - Blender','refused':refused,'privateGuardEnforced':True,'jobGuardEnforced':True,
            'scope':'target resolver fixtures only; no native GUI launch or desktop action'}


def check_ellipsis(base):
    from PIL import Image, ImageDraw
    from .laya_glance_image import _Pixels, _detached_ellipses, _flat_text_surround
    import numpy as np
    im=Image.new('RGB',(200,80),'#111314')
    draw=ImageDraw.Draw(im)
    draw.rectangle((20,25,21,39),fill='white')
    for x in (36,40,44):draw.point((x,39),fill='white')
    im.save(base/'true-detached-ellipsis.png')
    positive=_detached_ellipses(_Pixels(np.asarray(im)))
    assert positive, 'real detached dots on a flat label must still fire'
    noise=np.random.default_rng(403).integers(0,256,(80,200,3),dtype=np.uint8)
    assert not _flat_text_surround(_Pixels(noise),20,25,50,40)
    return {'trueDetachedEllipsis':positive,'textureRejected':True,'thresholdUnchanged':.95}


def check_prompt_fidelity(base):
    from .laya_vision import scene_digest, _ui_prompt, answer_consistent, TYPES
    text='OCR coordinates: Windows returned deskewed boxes. Neyvia now maps them back to the original pixels. Native and half-size checks pass.'
    def scene(value):return {'nodes':[{'id':'proof','kind':'text','attributes':{'text':value,'bounds':{'x':0,'y':0,'w':1000,'h':30}},'measurements':{}}]}
    short=scene_digest(scene(text))[0]
    assert short['text']==text and short['textTruncatedForPrompt'] is False
    long=scene_digest(scene('x'*600))[0]
    assert len(long['text'])==512 and long['textTruncatedForPrompt'] is True
    poison='OCR_HINT_THAT_MUST_NOT_PREJUDGE_THE_PIXELS'
    assert poison not in _ui_prompt(scene(poison),{},'Look at the actual image','lens definitions')
    negative={'verdict':'fine','types':{t:0 for t in TYPES},'defects':[]}
    assert answer_consistent(negative)
    assert not answer_consistent({**negative,'verdict':'broken'})
    positive={'verdict':'broken','types':{**negative['types'],'clipped-text':1},'defects':[{'type':'clipped-text'}]}
    assert answer_consistent(positive)
    assert not answer_consistent({**positive,'verdict':'fine'})
    assert not answer_consistent({**positive,'defects':[]})
    return {'fullLinePreserved':short,'longExcerptExplicitlyMarked':long['textTruncatedForPrompt'],
            'modelCalls':0,'pixelFirst':True,'contradictoryAnswersRefused':True,
            'claim':'OCR hints do not enter the independent pixel review; contradictory labels cannot approve'}


def self_check(scratch=None):
    from .contract_gate import wants
    base=Path(scratch or tempfile.mkdtemp(prefix='tool-boundaries-'))
    base.mkdir(parents=True,exist_ok=True)
    cases=[]
    for identity, check in [('media.ocr.image-coordinates',check_ocr),('craft.frames.storyboard',check_frames),
                            ('cua.target.identity-not-title',check_title_guard),
                            ('media.ellipsis.text-surface',check_ellipsis),
                            ('laya.look.prompt-fidelity',check_prompt_fidelity)]:
        if not wants(identity):continue
        try:cases.append({'id':identity,'ok':True,'observed':check(base)})
        except Exception as error:  # a program this computer lacks sets its own case aside, not the others
            cases.append({'id':identity,'contracts':[identity],'ok':False,'error':f'{type(error).__name__}: {error}'})
    return {'ok':bool(cases) and all(case['ok'] for case in cases),'cases':cases,'scope':'local native OCR, real ffmpeg files, source target resolver fixtures; no service restart'}


if __name__=='__main__':
    print(json.dumps(self_check(),indent=2))
