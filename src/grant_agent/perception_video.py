"""Decode one explicitly requested video frame with an already installed FFmpeg."""
import hashlib
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


def decode(path, *, max_frames=240, max_bytes=192_000_000, timeout=4):
    """Decode delivered pixels and presentation timestamps; never resize or interpolate.

    Bounded prefixes are explicitly incomplete. Single-frame faults in an
    unobserved suffix are unknown, never certified clean by sparse sampling.
    """
    import json
    import numpy as np
    from PIL import Image
    path = Path(path)
    if path.suffix.lower() in {'.gif', '.webp', '.png', '.tiff'}:
        frames, times, now = [], [], 0.0
        with Image.open(path) as im:
            width, height = im.size
            count = getattr(im, 'n_frames', 1)
            limit = min(max_frames, max_bytes // max(1,width*height*3))
            for i in range(min(count,limit)):
                im.seek(i);times.append(now)
                frames.append(np.asarray(im.convert('RGB')))
                now += float(im.info.get('duration', 100))/1000
        if not frames:raise ValueError('No frames fit within the decode budget')
        return dict(frames=np.stack(frames),times=np.array(times),duration=now,
                    complete=len(frames)==count,width=width,height=height)
    from .motion_review import ffmpeg
    executable, probe = ffmpeg(), shutil.which('ffprobe')
    if executable and not probe:
        candidate=Path(executable).with_name('ffprobe.exe' if os.name=='nt' else 'ffprobe')
        if candidate.is_file():probe=str(candidate)
    if not executable or not probe:
        raise RuntimeError('Eyes video checks need installed ffmpeg and ffprobe; nothing was inferred')
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    meta=subprocess.run([probe,'-v','error','-protocol_whitelist','file,pipe','-select_streams','v:0',
        '-show_entries','stream=width,height,avg_frame_rate,nb_frames,duration:format=duration','-of','json',str(path)],
        capture_output=True,timeout=timeout,creationflags=flags)
    if meta.returncode:raise ValueError('Cannot read the delivered video')
    data=json.loads(meta.stdout);stream=data['streams'][0]
    width,height=int(stream['width']),int(stream['height'])
    limit=min(max_frames,max_bytes//max(1,width*height*3))
    if limit<1:raise ValueError('A delivered frame exceeds the decode budget')
    raw=subprocess.run([executable,'-nostdin','-v','error','-threads','1','-protocol_whitelist','file,pipe',
        '-i',str(path),'-map','0:v:0','-frames:v',str(limit),'-fps_mode','passthrough',
        '-f','rawvideo','-pix_fmt','rgb24','-threads','1','pipe:1'],capture_output=True,timeout=timeout,creationflags=flags)
    if raw.returncode:raise ValueError('Cannot decode the delivered video')
    frames=np.frombuffer(raw.stdout,dtype=np.uint8).reshape(-1,height,width,3)
    if not len(frames):raise ValueError('The delivered file has no video frames')
    stamps=subprocess.run([probe,'-v','error','-protocol_whitelist','file,pipe','-select_streams','v:0',
        '-read_intervals',f'%+#{len(frames)+1}','-show_frames','-show_entries',
        'frame=best_effort_timestamp_time,pkt_duration_time','-of','json',str(path)],
        capture_output=True,timeout=timeout,creationflags=flags)
    if stamps.returncode:raise ValueError('Cannot read delivered presentation timestamps')
    observed=json.loads(stamps.stdout)['frames']
    times=np.array([float(r['best_effort_timestamp_time']) for r in observed[:len(frames)]])
    if len(times)!=len(frames):raise ValueError('Missing frame timestamps; cadence is unknown')
    times-=times[0]
    duration=float(stream.get('duration') or data.get('format',{}).get('duration') or 0)
    complete=len(observed)<=len(frames)
    return dict(frames=frames,times=times,duration=duration,complete=complete,width=width,height=height)


def _wide_pipe():
    """A 16 MB pipe on Windows: the default 4 KB pipe made reading decoded frames six times slower than decoding
    (measured 23 Nov: 791 MB in 7.4 s against 1.2 s). Returns (reader, child's write fd), or (None, PIPE)."""
    if os.name!='nt':return None,subprocess.PIPE
    import _winapi,msvcrt
    read,write=_winapi.CreatePipe(None,16<<20)
    return os.fdopen(msvcrt.open_osfhandle(read,os.O_RDONLY),'rb',buffering=0),msvcrt.open_osfhandle(write,0)


SHOWINFO=re.compile(rb'\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:(-?[0-9.e+-]+)')


FRAME_PIXELS = 8192 * 4320  # the largest film format (8K); a pass holds at least three frames, about 300 MB at this size


def _refuse_huge(width, height):
    if width * height > FRAME_PIXELS:
        raise ValueError(f"The frames are {width}x{height}, larger than 8K film; reading them would fill this computer's memory")


def stream(path, *, status, window_bytes=120_000_000, seconds=300.0, max_width=None):
    """Yield the WHOLE video as consecutive windows of delivered frames, each with its presentation time.

    One decoder pass (ffmpeg showinfo gives every output frame's own timestamp), never sampled. max_width explicitly requests scaled review pixels.
    Memory stays at one window. `status` is filled as it goes: frames, observedSeconds, duration, complete, and
    `unobserved` (why a tail was left unchecked: the time budget or the decoder stopping), so a caller can never
    mistake a stopped pass for a whole one.
    """
    import threading
    import numpy as np
    from PIL import Image
    path=Path(path)
    status.update(frames=0,observedSeconds=0.0,complete=False,unobserved=None)
    began=time.perf_counter()
    if path.suffix.lower() in {'.gif','.webp','.png','.tiff'}:
        with Image.open(path) as im:
            width,height=im.size;count=getattr(im,'n_frames',1)
            _refuse_huge(width,height)
            per=max(3,window_bytes//max(1,width*height*3))
            status.update(width=width,height=height)
            frames,times,now=[],[],0.0
            for i in range(count):
                if time.perf_counter()-began>seconds:
                    status['unobserved']=f'Decode time budget ({seconds:g} s) ended at frame {i} of {count}: the rest is unchecked';break
                im.seek(i);times.append(now);frames.append(np.asarray(im.convert('RGB')))
                now+=float(im.info.get('duration',100))/1000
                if len(frames)==per or i==count-1:
                    status['duration']=now
                    window=dict(frames=np.stack(frames),times=np.array(times),width=width,height=height,index=status['frames'])
                    status['frames']+=len(frames);status['observedSeconds']=float(times[-1]);frames,times=[],[]
                    yield window
            else:
                status['complete']=status['frames']>0
        if not status['frames']:raise ValueError('No frames fit within the decode budget')
        return
    from .motion_review import ffmpeg
    import json
    executable,probe=ffmpeg(),shutil.which('ffprobe')
    if executable and not probe:
        candidate=Path(executable).with_name('ffprobe.exe' if os.name=='nt' else 'ffprobe')
        if candidate.is_file():probe=str(candidate)
    if not executable or not probe:
        raise RuntimeError('Eyes video checks need installed ffmpeg and ffprobe; nothing was inferred')
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    meta=subprocess.run([probe,'-v','error','-protocol_whitelist','file,pipe','-select_streams','v:0',
        '-show_entries','stream=width,height,duration:stream_side_data=rotation:format=duration','-of','json',str(path)],
        capture_output=True,timeout=min(30, seconds),creationflags=flags)
    if meta.returncode:raise ValueError('Cannot read the delivered video')
    data=json.loads(meta.stdout);info=data['streams'][0]
    width,height=int(info['width']),int(info['height'])
    _refuse_huge(width,height)
    duration=float(info.get('duration') or data.get('format',{}).get('duration') or 0)
    rotation = next((side['rotation'] for side in info.get('side_data_list', []) if 'rotation' in side), 0)
    if abs(rotation) % 180 == 90:
        width, height = height, width
    delivery = width, height
    filters = []
    if max_width and width > max_width:
        height = max(1, round(height * max_width / width))
        width = max_width
        filters.append(f"scale={width}:{height}:flags=area")
    filters.append("showinfo=checksum=0")
    size=width*height*3;per=max(3,window_bytes//size)
    status.update(width=delivery[0],height=delivery[1],duration=duration,videoDuration=float(info.get('duration') or 0))
    out,write_end=_wide_pipe()
    proc=subprocess.Popen([executable,'-nostdin','-hide_banner','-nostats','-v','info','-threads','2',
        '-protocol_whitelist','file,pipe','-i',str(path),'-map','0:v:0','-vf',','.join(filters),'-fps_mode','passthrough',
        '-f','rawvideo','-pix_fmt','rgb24','pipe:1'],stdin=subprocess.DEVNULL,stdout=write_end,
        stderr=subprocess.PIPE,creationflags=flags,bufsize=0 if out else size)
    if out:os.close(write_end)
    else:out=proc.stdout
    stamps,ended,lock=[],[False],threading.Condition()
    def read_stamps():
        for line in proc.stderr:
            hit=SHOWINFO.search(line)
            if hit:
                with lock:stamps.append(float(hit.group(3)));lock.notify_all()
        with lock:ended[0]=True;lock.notify_all()
    def stop():
        status['unobserved']=f'Decode time budget ({seconds:g} s) ended at {status["observedSeconds"]:.1f} s of {duration:.1f} s: the rest is unchecked'
        proc.kill()
    reader=threading.Thread(target=read_stamps,daemon=True);reader.start()
    timer=threading.Timer(max(0, seconds - (time.perf_counter() - began)),stop);timer.daemon=True;timer.start()
    index=0
    try:
        while True:
            # Read straight into the window's own array: no joined copy of a 100 MB chunk.
            buf=np.empty(per*size,dtype=np.uint8);view=memoryview(buf);got=0
            while got<len(buf):
                count=out.readinto(view[got:])
                if not count:break
                got+=count
            n=got//size
            if not n:break
            with lock:lock.wait_for(lambda:len(stamps)>=index+n or ended[0],timeout=30)
            if len(stamps)<index+n:raise ValueError('Missing frame timestamps; cadence is unknown')
            times=np.array(stamps[index:index+n])-stamps[0]
            frames=buf[:n*size].reshape(n,height,width,3)
            del view
            status['frames']=index+n;status['observedSeconds']=float(times[-1])
            yield dict(frames=frames,times=times,width=width,height=height,index=index)
            index+=n
            if n<per:break
        code=proc.wait(timeout=30)
    finally:
        timer.cancel()
        if proc.poll() is None:proc.kill();proc.wait(timeout=10)
        reader.join(timeout=5)
        out.close()
    if not index and status['unobserved']:
        raise TimeoutError(status['unobserved'])
    if not index:raise ValueError('The delivered file has no video frames' if not code else 'Cannot decode the delivered video')
    if status['unobserved'] is None and code:
        status['unobserved']=f'The decoder stopped (exit {code}) at {status["observedSeconds"]:.1f} s of {duration:.1f} s: the rest is unchecked'
    status['complete']=status['unobserved'] is None
    status['seconds']=round(time.perf_counter()-began,3)


def observed_text_tracks(clip, state=None, *, timeline=False):
    """Track burned-in text runs at delivery resolution without a model.

    Use the existing installed Windows OCR once per new line when available.
    Otherwise report a glyph-space word estimate explicitly; it is not an OCR
    transcript. Moving text is associated by row and size, including edge exits.
    """
    if timeline:
        from .video_timeline import read_text_window
        return read_text_window(clip, state)
    import numpy as np
    from PIL import Image
    from .laya_glance_image import _text_runs, _recognize
    # state carries tracks, the OCR budget and the frame step from one streamed window to the next.
    state={} if state is None else state
    if 'tracks' not in state:
        state.update(tracks=[],ocr=0,began=time.perf_counter(),
                     dt=float(np.median(np.diff(clip['times']))) if len(clip['times'])>1 else .04)
    tracks,began,dt=state['tracks'],state['began'],state['dt']
    for frame,at in zip(clip['frames'],clip['times']):
        for x,y,x1,y1 in _text_runs(frame):
            w,h=x1-x,y1-y
            hit=next((t for t in reversed(tracks) if at-t['end']<dt*1.6 and abs(t['bounds'][-1]['y']-y)<h*.6
                      and abs(t['bounds'][-1]['w']-w)<max(w*.6,24)),None)
            if hit is None:
                crop=Image.fromarray(frame[max(0,y-2):y1+2,max(0,x-2):x1+2]).convert('RGBA')
                try:
                    if state['ocr']>=4 or time.perf_counter()-began>.7:raise RuntimeError('Local OCR budget ended')
                    state['ocr']+=1
                    lines=_recognize(crop);text=' '.join(t for t,_ in lines)
                except (ImportError,RuntimeError,OSError,subprocess.TimeoutExpired):text=''
                if text:
                    words=len(text.split());source='installed Windows OCR' if os.name=='nt' else 'installed Tesseract OCR'
                else:
                    patch=frame[y:y1,x:x1].mean(axis=2)
                    bg=np.median(np.concatenate((patch[0],patch[-1])))
                    ink=(np.abs(patch-bg)>20).any(axis=0)
                    gaps=[];begin=None
                    for j,free in enumerate(list(~ink)+[False]):
                        if free and begin is None:begin=j
                        elif not free and begin is not None:
                            if begin>0 and j<len(ink):gaps.append(j-begin)
                            begin=None
                    words=1+sum(g>=max(3,h*.28) for g in gaps);source='glyph-space estimate'
                hit=dict(text=text,wordCount=words,wordCountSource=source,start=float(at),end=float(at+dt),bounds=[])
                tracks.append(hit)
            hit['end']=float(at+dt)
            hit['bounds'].append(dict(at=float(at),x=x,y=y,w=w,h=h,
                cut=x<=0 or y<=0 or x1>=clip['width'] or y1>=clip['height']))
    return tracks


def extract_frame(path, scratch, frame):
    if type(frame) is not int or not 0 <= frame <= 100000:
        raise ValueError('Video frame must be 0..100000')
    if path.stat().st_size > 20_000_000:
        raise ValueError('Video exceeds 20 MB observation limit')
    executable = shutil.which('ffmpeg')
    if not executable:
        # Playwright ships a small decoder for its own WebM recordings.
        candidate = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local') / 'ms-playwright/ffmpeg-1011/ffmpeg-win64.exe'
        executable = str(candidate) if candidate.is_file() else None
    if not executable:
        raise RuntimeError('No installed FFmpeg; supply decoded frames or install a decoder separately')
    scratch.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix='frame-', dir=scratch)) / 'frame.png'
    result = subprocess.run([executable, '-nostdin', '-hide_banner', '-loglevel', 'error',
        '-protocol_whitelist', 'file,pipe', '-i', str(path), '-vf',
        f"select=eq(n\\,{frame}),scale=1600:1600:force_original_aspect_ratio=decrease",
        '-frames:v', '1', str(target)], capture_output=True, timeout=45,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode or not target.is_file():
        raise RuntimeError('Installed decoder cannot read this video/frame; no visual state inferred')
    return target, {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'frame': frame,
                    'bytes': path.stat().st_size, 'decoder': Path(executable).name,
                    'frontier': ['Only this selected frame was observed; audio and unsampled motion are unknown.']}


def at_time(path, seconds):
    """Seek native pixels using the half-millisecond rounding interval of timeline CL."""
    import math
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Timeline time must be finite and nonnegative")
    executable = shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError("Timeline inspection requires local FFmpeg")
    result = subprocess.run([executable, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
        "-format_whitelist", "mov,matroska,webm,avi,mpeg,mpegts,flv,ogg,asf,gif,apng,webp_pipe",
        "-max_pixels", "32000000", "-ss", str(max(0., seconds - .0005)), "-i", str(path), "-map", "0:v:0", "-frames:v", "1",
        "-f", "image2pipe", "-vcodec", "png", "pipe:1"], capture_output=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode or not result.stdout:
        raise ValueError("No decodable video frame at this timeline time")
    return result.stdout
