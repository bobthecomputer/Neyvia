"""Neyvia Eyes tools and automatic delivered-artifact review for every route."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import threading
import time
from urllib.parse import quote, unquote, urlsplit

from PIL import Image

from .eyes_contract import blocks, cl_line, finding, report

TEXT={"type":"string"}
RECT={"type":"object","properties":{k:{"type":"number"} for k in ("x","y","w","h")},"required":["x","y","w","h"]}
REGION={"type":"object","properties":{
    "id":{"type":"string","description":"Your name for it; the findings use it."},
    "role":{"type":"string","description":"text (its contrast and cut letters are measured) or control (its size is measured). Anything else is only checked for its place."},
    "bounds":{**RECT,"required":[],"description":"Where it is, in pixels of the picture itself, not of the page."},
    "expectedContent":{"type":"boolean","description":"true: something must be drawn here, so one flat colour is a finding."},
    "contrastLimit":{"type":"number","description":"The lowest contrast allowed for this text. 4.5 when left out; 3 is usual for large text."},
    "scale":{"type":"number","description":"Pixels of the picture for each pixel of the page: 2 for a screenshot of a Retina screen. 1 when left out."}}}
DEFINITIONS=[
    ("eyes.check","Look at a delivered file, rendered page or measured screen without a model or desktop window; return broken/unusual findings as CL lines, source and unknown coverage.",
     {"path":TEXT,"url":TEXT,"scene":{"type":"object"},"render_path":TEXT,"medium":{"enum":["screen","image","video","model3d"]},
      "width":{"type":"integer","minimum":64,"maximum":4096},"height":{"type":"integer","minimum":64,"maximum":4096},
      "on_purpose":{"type":"array","items":TEXT},"regions":{"type":"array","items":REGION,"description":"Parts of the picture to look at one by one, with what each of them is."},
      "text_tracks":{"type":"array","items":{"type":"object"}},"moves":{"type":"array","items":{"type":"object"}},
      "effects":{"type":"boolean"},"causes":{"type":"array","items":{"type":"object"}},
      "protected":{"type":"array","items":{"type":"object"}},"gradient_regions":{"type":"array","items":{"type":"object"}}},[]),
    ("eyes.changed","Compare delivered before/after frames; report nothing changed or change away from the action's target, with changed rectangles in pixels.",
     {"before":TEXT,"after":TEXT,"target":RECT,"expected":{"type":"boolean"},"on_purpose":{"type":"array","items":TEXT}},["before","after"]),
]

IMAGES={'.png','.jpg','.jpeg','.webp','.bmp','.gif','.tif','.tiff'}
VIDEOS={'.mp4','.m4v','.webm','.mov','.mkv','.avi'}
PAGES={'.html','.htm','.svg','.pdf'}
MODELS={'.glb','.gltf','.obj','.fbx','.blend','.stl'}
VISIBLE=IMAGES|VIDEOS|PAGES|MODELS
_WORKER=ThreadPoolExecutor(max_workers=1,thread_name_prefix='eyes-headless')
_BROWSER=None
_LOCK=threading.RLock()
_CACHE={}
_CHANGES={}


def _allowed(path):
    path=Path(path).resolve()
    if any(p.casefold() in {'secrets','vault','credentials','.ssh','.aws'} for p in path.parts) or path.name.startswith('.env'):
        raise PermissionError('Eyes never reads credential or key files')
    if path.suffix.lower() not in VISIBLE:
        raise ValueError('Supply an exported visual file or its rendered delivery frame')
    return path


def _silenced(args):
    names=list(args.get('on_purpose') or ())
    if args.get('sessionId'):
        try:
            from .intent_brief import load
            brief=load(args['sessionId'])
            names.extend((brief or {}).get('onPurpose') or ())
        except ImportError:
            pass
    return names


def _rendered(path, url, width, height):
    """Render on the worker. Launch has its own budget: a cold Chrome/Edge start
    on a busy Windows PC can exceed 10 s by itself (13 Nov planted run), which
    used to fail the first page check of every process."""
    def cold():
        # Playwright objects belong to the worker thread; check them there.
        fresh=_BROWSER is None or not _BROWSER.is_connected()
        _launch();return fresh
    fresh=_WORKER.submit(cold).result(timeout=60)
    from contextvars import copy_context
    return _WORKER.submit(copy_context().run,_render_page,path,url,width,height).result(timeout=15 if fresh else 8)


class NoBrowser(RuntimeError):
    """This computer has nothing that can draw a page, so no page can be looked at, however good it is."""
    def __init__(self):
        super().__init__('This computer has no browser that Neyvia can look at pages with, so nobody has looked at this page. '
                         'Say so in your answer.')


def _launch():
    """A private headless browser; never attaches to the user's browser profile."""
    global _BROWSER
    if _BROWSER is None or not _BROWSER.is_connected():
        from .installed_browser import NoInstalledBrowser,sync_playwright
        pw=sync_playwright().start()
        executable=os.environ.get('NEYVIA_EYES_CHROMIUM')
        if not executable and os.name!='nt':
            import shutil
            from .chromium_review import mac_browsers
            executable=shutil.which('chromium') or next((str(path) for path in mac_browsers() if path.is_file()),None)
        if not executable and os.name=='nt':
            for base in ('PROGRAMFILES','PROGRAMFILES(X86)','LOCALAPPDATA'):
                for app in ('Google/Chrome/Application/chrome.exe','Microsoft/Edge/Application/msedge.exe'):
                    candidate=Path(os.environ.get(base,''))/app
                    if candidate.is_file():executable=str(candidate);break
                if executable:break
        try:
            _BROWSER=pw.chromium.launch(headless=True,executable_path=executable,
                args=['--mute-audio','--no-first-run'])
        except NoInstalledBrowser as exc:raise NoBrowser() from exc
        except Exception as exc:
            pw.stop()  # left running, it would fail every later look with a message about something else
            if not executable and "executable doesn't exist" in str(exc).lower():raise NoBrowser() from exc
            raise
    return _BROWSER


def _render_page(path, url, width, height):
    """One page in a fresh private context of the headless browser."""
    browser=_launch()
    context=browser.new_context(viewport={'width':width,'height':height},device_scale_factor=1,
        accept_downloads=False,service_workers='block',
        **({'web_sockets':False} if getattr(browser,'engine','')=='installed-browser' else {}))
    page=context.new_page()
    # Managed Chromium can disable file://. Fulfil a private loopback origin
    # directly; no listener, external request or user profile is involved.
    target=url or ('http://127.0.0.1/__neyvia_eyes__/'+quote(path.name))
    def allowed(request):
        if request.method not in {'GET','HEAD'}:return False
        parsed=urlsplit(request.url)
        if parsed.scheme in {'data','blob'}:return True
        if path:return False
        return bool(url and parsed.scheme in {'http','https'} and
                    (parsed.scheme,parsed.netloc)==(urlsplit(url).scheme,urlsplit(url).netloc))
    def route_request(route):
        parsed=urlsplit(route.request.url)
        if path and parsed.netloc=='127.0.0.1' and parsed.path.startswith('/__neyvia_eyes__/'):
            candidate=(path.parent/unquote(parsed.path[len('/__neyvia_eyes__/'):])).resolve()
            extensions=VISIBLE|{'.css','.js','.mjs','.woff','.woff2','.ttf','.ico'}
            try:
                candidate.relative_to(path.parent)
                if candidate.suffix.lower() not in extensions or any(p.casefold() in {'secrets','vault','credentials'} for p in candidate.parts):
                    return route.abort()
                return route.fulfill(path=str(candidate)) if candidate.is_file() else route.fulfill(status=404,body='')
            except (ValueError,OSError):return route.abort()
        route.continue_() if allowed(route.request) else route.abort()
    context.route('**/*',route_request)
    if hasattr(context,'route_web_socket'):
        context.route_web_socket('**/*',lambda socket:socket.close())
    try:
        # Bounds catch a hung page, not normal latency: rendering these pages has a
        # median of 0.44 s on Paul's PC, with a tail up to 1.9 s (13 Nov planted run).
        from .local_browser_authority import only_allowed_requests
        with only_allowed_requests(page):
            page.goto(target,wait_until='load',timeout=4000)
            page.evaluate('() => document.fonts.ready')
            source=Path(__file__).with_name('perception_eyes.js').read_text(encoding='utf-8')
            scene=page.evaluate(source)
            # The snapshot's coordinate system is the delivered viewport, scale 1.
            png=page.screenshot(timeout=2000)
        return scene,png
    finally:
        context.close()


def check(path=None, *, scene=None, url=None, render_path=None, width=1280, height=720,
          medium=None, on_purpose=(), regions=(), effects=False, text_tracks=(), moves=(),
          causes=None, protected=(), gradient_regions=()):
    from .laya_glance_eyes import check_scene,check_pixels
    started=time.perf_counter()
    if scene is not None:
        return check_scene(scene,on_purpose=on_purpose)
    if url:
        parsed=urlsplit(url)
        if parsed.scheme not in {'http','https'} or parsed.hostname not in {'127.0.0.1','localhost','::1'} or parsed.username:
            raise ValueError('Eyes renders local delivery URLs; supply a captured screen for another origin')
    if not path and not url:
        raise ValueError('Supply a file, local delivery URL or measured screen scene; no desktop is opened')
    path=_allowed(path) if path else None
    if path and path.suffix.lower() in MODELS:
        if not render_path:
            return report([finding('delivery-render-missing',str(path),'3D source has no delivered render','exported frame',
                medium='model3d',on_purpose=on_purpose)],source='unobserved',complete=False,
                unknown=['A mesh is not what the viewer sees; supply render_path at delivery size'])
        result=check(render_path,medium='model3d',on_purpose=on_purpose,regions=regions)
        result['sourceArtifact']=str(path);return result
    if url or path.suffix.lower() in {'.html','.htm','.svg'}:
        scene,png=_rendered(path,url,width,height)
        result=check_scene(scene,on_purpose=on_purpose) if scene.get('nodes') else check_pixels(
            io.BytesIO(png),regions=regions,on_purpose=on_purpose,medium='screen')
        result.update(seconds=round(time.perf_counter()-started,6),deliverySize={'width':width,'height':height},
                      renderedSha256=hashlib.sha256(png).hexdigest())
        return result
    if path.suffix.lower()=='.pdf':
        # Review the rendered delivery page, not PDF source text. No OCR/model. pypdfium2 comes with Neyvia.
        from .pdf_compat import render
        from .laya_glance_eyes import check_pixels
        drawn=io.BytesIO();render(path,fit=(width,height)).save(drawn,'PNG');drawn.seek(0)
        result=check_pixels(drawn,regions=regions,on_purpose=on_purpose)
        result['unknown'].append('Only the first delivered PDF page was reviewed');result['complete']=False;result['passed']=False
        return result
    if path.suffix.lower() in VIDEOS or (path.suffix.lower() in {'.gif','.webp','.png','.tiff'} and (_animated(path) or effects)):
        # Decoding runs in a short-lived child process: frames and decoder memory never stay in the service.
        from .child_run import call as in_child
        result=in_child('grant_agent.eyes','video_check',dict(path=str(path),text_tracks=list(text_tracks or ()),moves=list(moves or ()),
            on_purpose=list(on_purpose or ()),effects=bool(effects),causes=causes,protected=list(protected or ()),
            gradient_regions=list(gradient_regions or ())),timeout=VIDEO_SECONDS+180)
        result['seconds']=round(time.perf_counter()-started,6)
        return result
    return check_pixels(path,regions=regions,on_purpose=on_purpose,medium=medium or 'image')


VIDEO_SECONDS=300.0


def video_check(path, *, text_tracks=(), moves=(), on_purpose=(), effects=False, causes=None, protected=(), gradient_regions=()):
    """The video part of check, run in a child process (child_run) so no frame stays in the service's memory."""
    path=Path(path)
    from .motion_review import review_video
    # Every delivered frame, streamed window by window; only a time budget or a stopped decoder leaves a tail.
    result=review_video(path,text_tracks=text_tracks,moves=moves,on_purpose=on_purpose,seconds=VIDEO_SECONDS)
    if effects:
        from .perception_video import decode
        from .vfx_review import review_frames as vfx
        # Effect envelopes still read the decoded prefix; vfx says so in unknown when the clip is longer.
        extra=vfx(decode(path,timeout=30),causes=causes,protected=protected,gradient_regions=gradient_regions,on_purpose=on_purpose)
        result=report(result['findings']+extra['findings'],source='decoded-pixels',
            complete=result['complete'] and extra['complete'],unknown=result['unknown']+extra['unknown'],events=extra['events'],
            **{k:result[k] for k in ('frames','deliverySize','observedSeconds','durationSeconds','windows','wholeVideo','textTracks') if k in result})
    return result


def _animated(path):
    with Image.open(path) as im:return getattr(im,'n_frames',1)>1


def call(workspace,name,args):
    root=Path(workspace.bus.root).resolve()
    data=dict(args)
    from .neyvia_perception import confined
    for key in ('path','before','after','render_path'):
        if data.get(key):data[key]=str(_allowed(confined(root,data[key])))
    data['on_purpose']=_silenced(data)
    data.pop('sessionId',None)
    if name=='eyes.changed':
        from .visible_change import compare
        return compare(**data)
    if name=='eyes.check':return check(**data)
    raise ValueError('Unknown Eyes tool')


def _paths(value, root, *, depth=0):
    if depth>7:return []
    out=[]
    if isinstance(value,dict):
        for key,item in value.items():
            if key in {'path','out','outputPath','preview','render','renderPath','render_path','modelPath','screenshot','frame','sheet','png','svg','pdf','video','image','file','outputPaths','outputs','artifacts','renders','artifact','result'}:
                out.extend(_paths(item,root,depth=depth+1))
    elif isinstance(value,list):
        for item in value:out.extend(_paths(item,root,depth=depth+1))
    elif isinstance(value,(str,Path)) and not str(value).startswith(('http:','https:','data:')):
        from .caller_paths import on_other_server, own_places
        path=Path(root or '.')/value
        # A result can name any place, also one that came from a web page. Only looking at another computer signs in there.
        if on_other_server(path,lambda:own_places(root) if root else ()):return []
        try:
            path=_allowed(path)
            if path.is_file():out.append(path)
        except (OSError,ValueError,PermissionError):pass
    return list(dict.fromkeys(out))


def _is_action(name):
    name=name.removeprefix('neyvia.')
    if name == 'video.review':
        return False  # The film is the observer's input, never a new delivery.
    return not name.startswith(('eyes.','perception.','manual.','laya.','scene.')) and (
        name in {'artifact.publish','workspace.write','workspace.edit','cua.action','cua.flow'} or
        name.startswith(('image.','video.','mod.','render.','model3d.')) and not name.endswith(
            ('.get','.read','.info','.status','.list','.receipt','.check','.commands','.history','.state','.inspect')))


def _look(path,args):
    # Review exact current bytes; cache cannot let a changed output reuse a pass.
    with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    names=_silenced(args)
    options={k:args[k] for k in ('width','height','effects','render_path','text_tracks','moves','regions','causes','protected','gradient_regions') if k in args}
    options['on_purpose']=names
    render_digest=None
    if options.get('render_path'):
        rendered=_allowed(options['render_path'])
        if rendered.is_file():
            with rendered.open('rb') as stream:render_digest=hashlib.file_digest(stream,'sha256').hexdigest()
    key=(str(path),digest,render_digest,json.dumps(options,sort_keys=True,default=str))
    with _LOCK:cached=_CACHE.get(key)
    if cached is not None:return cached
    try:
        result=check(path,**options)
    except NoBrowser as exc:
        # Nothing the agent changes in the page can repair this: it is said, it does not hold the work back, and it
        # is not remembered, so a browser installed later is used at once.
        result=report([finding('delivery-unobserved',str(path),'no browser on this computer','rendered delivery',
            kind='unusual',on_purpose=names)],source='unobserved',complete=False,unknown=[str(exc)],noBrowser=True)
        return {**result,'path':str(path),'sha256':digest}
    except Exception as exc:
        result=report([finding('delivery-unobserved',str(path),type(exc).__name__,'rendered delivery required',
            medium='video' if path.suffix.lower() in VIDEOS else 'image',on_purpose=names)],source='unobserved',complete=False,
            unknown=[str(exc)[:200]])
    result={**result,'path':str(path),'sha256':digest}
    with _LOCK:
        if len(_CACHE)>=32:_CACHE.pop(next(iter(_CACHE)))
        _CACHE[key]=result
    return result


def finalize(root,name,args,result):
    """Called at tool completion, before the result is returned to any agent route."""
    if not isinstance(result,dict) or not _is_action(name) or result.get('ok') is False or 'eyes' in result:return result
    paths=_paths(result,root) or _paths({k:v for k,v in args.items() if k in {'out','path','outputs'}},root)
    if not paths:return result
    reviews=[_look(path,{**args,**({'render_path':_paired_render(path,paths)} if path.suffix.lower() in MODELS and not args.get('render_path') else {})}) for path in paths]
    rows=[row for review in reviews for row in review['findings']]
    result={**result,'eyes':{'looked':all(r['source']!='unobserved' for r in reviews),
        'findings':rows,'reviews':reviews,'cl':'\n'.join(r['cl'] for r in reviews)}}
    result['cl']=(str(result.get('cl') or '')+'\n'+result['eyes']['cl']).strip()
    if any(map(blocks,rows)):
        result['visualPassed']=False
        # Keep the actual output and tool success; callers see that completion
        # requires a repair. Unusual or silenced findings never change success.
    else:result['visualPassed']=True if result['eyes']['looked'] else None  # None: nobody has looked
    return result


def invoke(root,name,args,operation):
    """Keep before pixels when an action overwrites a visible output, then look."""
    if not _is_action(name):return operation()
    native=None
    if name.removeprefix('neyvia.')=='cua.action' and args.get('tool') in {
            'click','double_click','right_click','type_text','press_key','hotkey','scroll','drag','set_value','invoke_menu'}:
        native=_native_frame(root,args)
    before={}
    for path in ([] if name.removeprefix('neyvia.')=='artifact.publish' else _paths({k:v for k,v in args.items() if k in {'out','path','outputs'}},root)):
        if path.suffix.lower() in IMAGES|{'.html','.htm','.svg'}:before[str(path)]=_pixels(path,args)
    result=finalize(root,name,args,operation())
    if native is not None and isinstance(result,dict) and result.get('ok') is not False:
        from .visible_change import compare
        after=_native_frame(root,args)
        if native.get('pixels') is not None and after.get('pixels') is not None:
            change=compare(native['pixels'],after['pixels'],target=native.get('target'),on_purpose=_silenced(args))
        else:
            row=finding('visible-change-unobserved','authorized background window',
                (native.get('error') or after.get('error') or 'capture missing'),'before and after pixels',on_purpose=_silenced(args))
            change=report([row],source='unobserved',complete=False)
        result['visibleChange']=[change]
        result['cl']=(str(result.get('cl') or '')+'\n'+change['cl']).strip()
        if any(map(blocks,change['findings'])):result['visualPassed']=False
    if isinstance(result,dict) and before and 'visibleChange' not in result and name.removeprefix('neyvia.')!='artifact.publish':
        from .visible_change import compare
        outputs={str(p) for p in _paths(result,root)}
        changes=[]
        for path,old in before.items():
            if path not in outputs or not Path(path).is_file():continue
            new=_pixels(Path(path),args)
            failed=next((value for value in (old,new) if isinstance(value,str)),None)
            if failed is None:
                change=compare(old,new,target=args.get('target') if isinstance(args.get('target'),dict) else None,
                               on_purpose=_silenced(args))
            else:
                change=report([finding('visible-change-unobserved',path,failed,'before and after pixels',kind='unusual',
                    on_purpose=_silenced(args))],source='unobserved',complete=False)
            changes.append(change)
            with Path(path).open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            with _LOCK:
                if len(_CHANGES)>=32:_CHANGES.pop(next(iter(_CHANGES)))
                _CHANGES[(path,digest)]=change['findings']
        result['visibleChange']=changes
        result['cl']=(str(result.get('cl') or '')+'\n'+'\n'.join(r['cl'] for r in changes)).strip()
        if any(blocks(row) for change in changes for row in change['findings']):result['visualPassed']=False
    return result


def _pixels(path,args):
    """The picture of a file, or in words why there is none: a look that fails never stops the action it watches."""
    import numpy as np
    try:
        if path.suffix.lower() not in IMAGES:return _page_pixels(path,args)
        with Image.open(path) as image:
            if image.width*image.height>40_000_000:raise ValueError('Image exceeds the 40 megapixel decode limit')
            return np.asarray(image.convert('RGBA'))
    except Exception as exc:return type(exc).__name__+': '+str(exc)[:160]


def _page_pixels(path,args):
    import numpy as np
    _,png=_rendered(path,None,args.get('width',1280),args.get('height',720))
    return np.asarray(Image.open(io.BytesIO(png)).convert('RGB'))


def feedback_invoke(root,name,args,operation):
    from .ui_visibility import invoke as feedback
    return invoke(root,name,args,lambda:feedback(root,name,args,operation))


def _native_frame(root,args):
    """Capture only the already-authorized background window; never focus/open it."""
    import numpy as np
    inner=args.get('args') or {}
    window=inner.get('window_id',inner.get('windowId',(inner.get('target') or {}).get('window_id')))
    if window is None or not args.get('sessionId'):
        return {'error':'The action did not identify a capturable background window'}
    try:
        from .neyvia_cua import service_for,native_request,canonical_client,NATIVE_CLIENT
        service=service_for(root)
        client=canonical_client(NATIVE_CLIENT.get() or {'chatId':'native','app':'neyvia'})
        native_request(service,'cua.capture',dict(sessionId=args['sessionId'],window_id=window),client)
        frame=service.frames.get((args['sessionId'],str(window)))
        if not frame:return {'error':'Background provider returned no delivered frame'}
        target=None
        snapshot=service.snapshots.get((args['sessionId'],str(window)),{}).get('data',{})
        token=inner.get('element_token')
        selected=next((e for e in snapshot.get('elements',[]) if token and e.get('element_token')==token),{})
        b=selected.get('screenshot_frame')
        if b and args.get('tool') in {'type_text','set_value'}:
            target=dict(x=b['x'],y=b['y'],w=b.get('width',b.get('w',0)),h=b.get('height',b.get('h',0)))
        return dict(pixels=np.asarray(Image.open(io.BytesIO(frame['raw'])).convert('RGB')),target=target)
    except (ImportError,ValueError,RuntimeError,OSError,KeyError,TimeoutError) as exc:
        return {'error':type(exc).__name__+': background capture unavailable'}


def browser_action(sessions,args):
    """Before/after observation on an already owned headless perception session.

    The action still runs through its existing freshness/permission checks. A
    screenshot comparison cannot grant authority or turn a stale action into success.
    """
    from .visible_change import compare
    import numpy as np
    sid=args['browserId']
    def capture():
        page=sessions.sessions[sid]['page']
        image=page.screenshot(timeout=800)
        from .perception_browser import DOM
        current=page.evaluate(DOM)
        selected=next((e for e in current.get('elements',[]) if e['id']==args['element']),None)
        b=(selected or {}).get('bounds') or (selected or {}).get('frame')
        target=None
        if isinstance(b,dict):
            target=dict(x=b.get('x',0),y=b.get('y',0),w=b.get('w',b.get('width',0)),h=b.get('h',b.get('height',0)))
            if min(target['w'],target['h'])<=0:target=None
        return np.asarray(Image.open(io.BytesIO(image)).convert('RGB')),target
    before,target=sessions.worker.submit(capture).result(timeout=2)
    result=sessions.run('action',sid,args['revision'],args['element'],args['action'],args.get('value',''))
    if result.get('ok') is False:return result
    after,_=sessions.worker.submit(capture).result(timeout=2)
    # Clicks can update another named pane; use an explicit action target when
    # supplied, otherwise report the observed relationship to the control.
    aim=args.get('target') or (target if args.get('action')=='fill' else None)
    change=compare(before,after,target=aim,on_purpose=_silenced(args))
    change['actionControl']=target
    result.update(visibleChange=change,cl=change['cl'])
    return result


# Images a measuring tool drew about someone's work (art.judge's overlay: thirds, eye rings, a heat map with labels)
# are diagnostics, not deliveries. 8 Dec: done() looked at that overlay as a shipped screen and refused every
# art.judge with an overlay on "contrast" and "text-overflow" in its labels. Resolved paths, newest kept.
_DIAGNOSTIC={}


def mark_diagnostic(path):
    with _LOCK:
        _DIAGNOSTIC[str(Path(str(path)).expanduser().resolve())]=time.time()
        while len(_DIAGNOSTIC)>500:_DIAGNOSTIC.pop(next(iter(_DIAGNOSTIC)))


def mark_assets(folder,since):
    """Mark the images an asset maker just wrote into folder (and one level below) as not screens: texture maps and
    effect sheets have their own checks (texture.check, vfx.check in the G line). 8 Dec: done() ran its screen
    lenses on stone maps ("contrast", "text-overflow" in 27 regions) and refused every one-call texture.make."""
    root=Path(str(folder)).expanduser()
    try:
        for path in [*root.glob('*'),*root.glob('*/*')]:
            if path.suffix.lower() in IMAGES and path.is_file() and path.stat().st_mtime>=since-2:
                mark_diagnostic(path)
    except OSError:
        pass


def _diagnostic(path):
    try:return str(Path(str(path)).resolve()) in _DIAGNOSTIC
    except (OSError,ValueError):return False


def done_checks(root,paths,session_id=None):
    """CL done(): a delivered artifact has been looked at before completion."""
    paths=_paths(list(paths),root)
    results=[_look(path,{'sessionId':session_id,**({'render_path':_paired_render(path,paths)} if path.suffix.lower() in MODELS else {})}) for path in paths]
    unseen=[result for result in results if result.get('noBrowser')]
    if unseen:  # neither passed nor refused: nobody can look on this computer
        rest=[result for result in results if not result.get('noBrowser')]
        return _delivery_checks(rest)+[{'name':'eyes-delivery-unseen','passed':None,'observed':False,
            'goal':'visible work is looked at before it is called done','findings':[f for r in unseen for f in r['findings']],
            'comparisons':[],'cl':'\n'.join(dict.fromkeys(line for r in unseen for line in r['cl'].splitlines()))}]
    return _delivery_checks(results)


def _delivery_checks(results):
    if not results:return []
    rows=[f for result in results for f in result['findings']]
    with _LOCK:
        for result in results:rows.extend(_CHANGES.get((result['path'],result['sha256']),[]))
    return [{'name':'eyes-delivery','passed':not any(map(blocks,rows)),'observed':all(r['source']!='unobserved' for r in results),
             'goal':'visible work is looked at before it is called done','findings':rows,
             'comparisons':[dict(passed=False,expression='eyes.check(delivery)',reason=r['check'],where=r['where']) for r in rows if blocks(r)],
             'cl':'\n'.join(dict.fromkeys([line for r in results for line in r['cl'].splitlines()]+[cl_line(r) for r in rows]))}]


def _paired_render(model,paths):
    renders=[p for p in paths if p.suffix.lower() in IMAGES]
    same=[p for p in renders if p.stem==model.stem or p.stem.startswith(model.stem+'-')]
    if len(same)==1:return str(same[0])
    if len(renders)==1:return str(renders[0])
    # A LAYA 3D build (forge.model3d) names its own rendered preview beside the model in receipt.json.
    try:
        receipt=json.loads((model.parent/'receipt.json').read_text(encoding='utf-8'))
        preview=Path(str(receipt.get('preview') or ''))
        from .caller_paths import on_other_server
        if any(on_other_server(receipt.get(key),lambda:[model.parent]) for key in ('model','preview')):return None
        if (receipt.get('schema')=='neyvia.laya3d-model/1' and Path(str(receipt.get('model') or '')).resolve()==model.resolve()
                and preview.suffix.lower() in IMAGES and preview.is_file()):
            return str(preview)
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    return None


def done_review(host,checks,prior_text):
    # The language gate discovers text deliverables only. Read the same scoped done() file set with visual
    # suffixes: what the CL actions wrote, plus the bounded sweep of the chat folder for terminal exports.
    # It never walks the service root (7 Dec: that walk, twice per done(), took 2-4 min under protocol.lock).
    if hasattr(host,'done_files'):
        visuals,complete=host.done_files(VISIBLE)
    else:
        from .cl.host import ARTIFACT_SCOPE
        from .neyvia_language import task_artifacts
        folder=ARTIFACT_SCOPE.get() or host.task_root or host.root
        visuals,complete=task_artifacts(folder,host.started,suffixes=VISIBLE) if folder else ([],True)
    # First-look drafts are Neyvia's own runtime output, written by whichever chat ran first_look; with
    # parallel chats in one root they land inside this call's time window and were blamed on unrelated
    # actions (helper.start came back "refused" for another chat's SVG drafts, 4 Dec).
    try:
        from .intent_brief import runtime_root
        drafts=[(base/'intent'/'drafts').resolve() for base in (runtime_root(host.root),Path(host.root))]
        visuals=[p for p in visuals if not any(Path(p).resolve().is_relative_to(d) for d in drafts)]
    except Exception:
        pass
    host.output_paths=list(dict.fromkeys([*host.output_paths,*map(str,visuals)]))
    observed=done_checks(host.root,[p for p in host.output_paths if not _diagnostic(p)],getattr(host,'session_id',None))
    source_files=[Path(p) for p in host.output_paths if Path(p).suffix.lower() in {'.jsx','.tsx','.vue','.svelte','.css','.scss'}]
    deliveries=[Path(p) for p in host.output_paths if Path(p).suffix.lower() in (IMAGES|VIDEOS|PAGES)]
    if source_files and not deliveries:
        row=finding('delivery-render-missing','; '.join(str(p) for p in source_files[:4]),
            'UI source changed without a delivered frame','rendered page or exported frame',medium='screen',
            on_purpose=_silenced({'sessionId':getattr(host,'session_id',None)}))
        observed.append(dict(name='eyes-delivery-source',passed=not blocks(row),observed=True,findings=[row],cl=cl_line(row),
            comparisons=[dict(passed=not blocks(row),expression='eyes.check(delivered-frame)',reason=row['check'])]))
    if not complete:
        # Every file a CL action wrote is in the set above and was looked at; only the time-boxed sweep of the
        # chat folder for out-of-band exports stopped early, so this is said, not a refusal of every done().
        row=finding('delivery-scan-incomplete','task artifacts','chat folder sweep hit its time or entry limit','complete delivered artifact scan',kind='unusual')
        observed.append(dict(name='eyes-delivery-scan',passed=True,observed=True,findings=[row],cl=cl_line(row)))
    # An undecided row is told in the text and leaves the answer to the other checks.
    host.unseen_delivery=any(r['passed'] is None for r in observed)
    return (checks+[r for r in observed if r['passed'] is not None],
            prior_text+'\n'.join(r['cl'] for r in observed)+'\n' if observed else prior_text)


def complete_media(path,rule,receipt):
    """Bridge the existing media watcher without dropping its public fields."""
    names=rule.get('on_purpose',rule.get('onPurpose',()))
    rows=[]
    for old in receipt.get('findings',[]):
        advisory=old['level']!='error' or old['check'].startswith(('story','near-still','repeated still')) or old['check']=='frozen frames'
        new=finding(old['check'],str(path),old.get('message',''),None,
            kind='unusual' if advisory else 'broken',medium='video' if receipt.get('probe',{}).get('video') else 'sound',
            at=old.get('at'),source='existing-media-measurement',on_purpose=names)
        rows.append({**old,**new,'level':'error' if blocks(new) else 'warning'})
    if receipt.get('probe',{}).get('video'):
        try:
            review=check(path,on_purpose=names,text_tracks=rule.get('text_tracks',()),moves=rule.get('moves',()),
                effects=bool(rule.get('effects')),causes=rule.get('causes'),protected=rule.get('protected',()))
            rows.extend({**r,'level':'error' if blocks(r) else 'warning','message':r['check']+': '+str(r['value'])} for r in review['findings'])
            receipt['eyes']=review
        except Exception as exc:
            row=finding('delivery-unobserved',str(path),type(exc).__name__,'decoded delivery',medium='video',on_purpose=names)
            rows.append({**row,'level':'error','message':'Eyes could not observe the delivered video'})
    from .eyes_contract import cl_line
    receipt.update(findings=rows,errors=sum(map(blocks,rows)),warnings=sum(r['kind']=='unusual' and not r.get('silenced') for r in rows),
                   ok=not any(map(blocks,rows)),cl='\n'.join(map(cl_line,rows)))
    return receipt
