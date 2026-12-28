"""LAYA video adapter on the shared Scene core (plan 28).

brief (CL spec) -> edit decision list (edl.json) -> HyperFrames composition -> headless
render -> transcribe the rendered file -> shared judge -> named EDL fixes -> keep only
strict improvements (scene_core.improve) -> episodes.

Every fact is measured from the rendered MP4 (decoded frames and PCM), the composition's
own DOM (caption boxes, fonts) read in the same headless Chrome that renders it, local OCR of
keyframes, local Whisper speech-to-text and the LAYA screenshot glance of each source
capture. The EDL supplies only stable node ids and declared intent (planned cut times,
designed holds); a predicate never fires on the plan alone. What a missing tool kept from
being measured is None (unknown) and named in the scene's ``unobserved``, never an empty list.

One video stack (reconciled 7 Oct from track/video and track/laya-video): this module is the
only ``video`` adapter and judge. ``video_hyperframes`` (free-form EDL editing behind the
``neyvia.video.*`` tools), ``laya_video_edit`` (pre-render ``video-edit`` checks) and
``video_contracts`` (fast outcome contracts) were written on track/laya-video and now render
with this module's toolchain and judge with this module's vocabulary. Whisper word timings
(start and end per word) follow track/laya-video's speech reader.
"""
from __future__ import annotations

import bisect
import copy
import glob
from contextvars import ContextVar
import hashlib
from html import escape
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import unquote

import numpy as np

from . import laya_video_audio as audio
from .runs_root import runs_root

ROOT = Path(__file__).resolve().parents[2]
MANUAL = ROOT / 'manuals/cl/laya-video.cl'
DESIGN_W = 1920  # films are designed this wide; how high follows from their shape
TOOLS_DIR = Path(os.environ.get('NEYVIA_VIDEO_TOOLS') or runs_root() / 'video/track-video')
CACHE = Path(os.environ.get('NEYVIA_VIDEO_CACHE', str(TOOLS_DIR / 'cache')))
analysis_cache = ContextVar("video_analysis_cache", default=CACHE)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PREVIEW = {'scale': 1 / 3, 'fps': 12, 'quality': 'draft'}
MASTER = {'scale': 1.0, 'fps': int(os.environ.get('NEYVIA_VIDEO_MASTER_FPS', '60')), 'quality': 'standard'}
_LOCK = threading.Lock()
FROZEN_DIFF = 0.15  # mean |frame - run anchor| on 160x90 grey thumbnails, of 255
ANALYSIS_VERSION = 'video-facts-27-a-push-is-one-cut'
SCREEN_KINDS = ('capture', 'layout')  # shots that put product imagery on screen
STOCK = ('seamless', 'unlock', 'ai-powered', 'streamline', 'supercharge', 'revolution', 'game-changer', 'game changer',
         'effortless', 'next-level', 'next level', 'cutting-edge', 'cutting edge', 'introducing', 'leverage')  # track/laya-video's list


# --------------------------------------------------------------------------- tools

def _first(*candidates):
    for c in candidates:
        if c and Path(c).is_file():
            return str(Path(c))
    return None


def _program(name, *settings):
    """A command-line tool: the person's own setting, the PATH, then Homebrew's folders, which a Mac app
    started from the Dock does not have on its PATH."""
    return _first(*(os.environ.get(key) for key in settings), shutil.which(name), f'/opt/homebrew/bin/{name}', f'/usr/local/bin/{name}')


def _headless_shells():
    """The chrome-headless-shell builds for this computer in Puppeteer's folder, the best one first.

    Each system has its own folder name (chrome-headless-shell-win64, -mac-arm64, -mac-x64, -linux64) and
    only Windows adds .exe. Versions are compared as numbers: 140 is newer than 99."""
    system = {'darwin': 'mac', 'win32': 'win'}.get(sys.platform, 'linux')
    arm = platform.machine().lower() in ('arm64', 'aarch64')
    home = Path(os.environ.get('PUPPETEER_CACHE_DIR') or Path.home() / '.cache/puppeteer')
    found = []
    for path in home.glob('chrome-headless-shell/*/chrome-headless-shell-*/chrome-headless-shell*'):
        build = path.parent.name.removeprefix('chrome-headless-shell-')
        if path.stem != 'chrome-headless-shell' or path.suffix not in ('', '.exe') or not build.startswith(system) or (build.endswith('arm64') and not arm):
            continue
        version = [int(v) for v in re.findall(r'\d+', path.parents[1].name.rpartition('-')[2])]
        found.append((build.endswith('arm64'), version, str(path)))
    return [path for _, _, path in sorted(found, reverse=True)]


def tools():
    """Resolve the headless toolchain. All paths are overridable; nothing is downloaded."""
    ffmpeg = _program('ffmpeg', 'NEYVIA_FFMPEG')
    beside = ffmpeg and Path(ffmpeg).with_name('ffprobe' + Path(ffmpeg).suffix)
    modules = TOOLS_DIR / 'hf-cli/node_modules'
    built_font = sorted((ROOT / 'web/dist/assets').glob('inter-latin-wght-normal-*.woff2'))  # the installed app has no node_modules
    return {'ffmpeg': ffmpeg, 'ffprobe': _first(os.environ.get('NEYVIA_FFPROBE'), beside) or _program('ffprobe'),
            'node': _program('node'),
            'hyperframes': _first(os.environ.get('NEYVIA_HYPERFRAMES_CLI'), modules / 'hyperframes/bin/hyperframes.mjs'),
            'gsap': _first(os.environ.get('NEYVIA_GSAP'), modules / 'gsap/dist/gsap.min.js', ROOT / 'node_modules/gsap/dist/gsap.min.js'),
            'font': _first(os.environ.get('NEYVIA_VIDEO_FONT'), ROOT / 'node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2', *built_font),
            'headless': _first(os.environ.get('NEYVIA_HEADLESS_SHELL'), *_headless_shells())}


_NPM = f'npm install --prefix "{TOOLS_DIR / "hf-cli"}" hyperframes@0.8.138 gsap'
HOW_TO_ADD = {
    'ffmpeg': ('ffmpeg', 'Mac: brew install ffmpeg; Windows: winget install Gyan.FFmpeg; or set NEYVIA_FFMPEG'),
    'ffprobe': ('ffprobe', 'it comes with ffmpeg; or set NEYVIA_FFPROBE'),
    'node': ('Node.js', 'nodejs.org'),
    'hyperframes': ('HyperFrames, which renders the film', _NPM + '; or set NEYVIA_HYPERFRAMES_CLI'),
    'gsap': ('GSAP, which moves the pictures', _NPM + '; or set NEYVIA_GSAP'),
    'font': ('the Inter font', 'set NEYVIA_VIDEO_FONT to an Inter .woff2 file'),
    'headless': ('Chrome headless shell', 'npx puppeteer browsers install chrome-headless-shell; or set NEYVIA_HEADLESS_SHELL')}


def need(*names):
    """The toolchain, or one plain message with every tool that is missing and how to add it."""
    found = tools()
    missing = [name for name in names if not found[name]]
    if missing:
        raise RuntimeError('This film step needs tools that are not on this computer. Nothing is downloaded for you; add them and ask again:\n'
                           + '\n'.join(f'- {HOW_TO_ADD[name][0]} ({HOW_TO_ADD[name][1]})' for name in missing))
    return found


def _run(args, *, cwd=None, env=None, timeout=1800, binary=False):
    proc = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        tail = (proc.stderr or b'')[-1500:].decode('utf-8', 'replace')
        raise RuntimeError(f'{Path(args[0]).name} failed ({proc.returncode}): {tail}')
    return proc.stdout if binary else proc.stdout.decode('utf-8', 'replace')


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


# --------------------------------------------------------------------------- brief

BRIEF_DEFAULTS = {
    'length': {'min': 30, 'max': 60, 'target': 40},
    'aspect': {'width': 1920, 'height': 1080},
    'music': {'bpm': 120, 'sync': True, 'lufs': -14},
    'captions': {'maxWords': 6, 'safe': 0.9, 'minHeightFrac': 0.035, 'minContrast': 4.5},
    'pacing': {'medianShotS': [1.5, 4.0]},
    'brand': {'stage': '#0d1612', 'ink': '#e9eef0', 'accent': '#46b077', 'font': 'Inter'}}
BRIEF_ALWAYS = {'music': ('bpm',), 'pacing': ('medianShotS',), 'brand': ('stage', 'ink', 'accent', 'font')}  # read without a fallback further on
BRIEF_NUMBERS = {'length': {'min': 30, 'max': 60, 'target': 40}, 'aspect': {'width': 1920, 'height': 1080}, 'music': {'bpm': 120, 'lufs': -14, 'tailS': 2.0},
                 'captions': {'maxWords': 6, 'safe': 0.9, 'minHeightFrac': 0.035, 'minContrast': 4.5}}
BRIEF_ABOVE_ZERO = ('max', 'target', 'width', 'height', 'bpm', 'safe')
BRIEF_SHARES = ('safe', 'minHeightFrac')  # parts of the picture: 90 for 90% would switch the check off


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and bool(np.isfinite(value))


def _check_brief(name, spec):
    """A wrong value is named here, with the line to write instead, and not by an error in the middle of the work."""
    def need(ok, key, example):
        if not ok:
            raise ValueError(f'{name}: "S {key}" needs a value such as S {key} {json.dumps(example)}')
    for key, numbers in BRIEF_NUMBERS.items():
        for part, example in numbers.items():
            value = spec[key].get(part, example)
            if value is None and part == 'lufs':  # no loudness is asked for
                continue
            if not _is_number(value) or (part in BRIEF_ABOVE_ZERO and value <= 0):
                raise ValueError(f'{name}: "S {key}" needs {part} as a number{" above 0" if part in BRIEF_ABOVE_ZERO else ""}, such as {example}, not {value!r}')
            if part in BRIEF_SHARES and not 0 <= value <= 1:
                raise ValueError(f'{name}: "S {key}" needs {part} as a share of the picture between 0 and 1, such as {example}, not {value!r}')
    need(spec['length']['min'] <= spec['length']['max'], 'length', BRIEF_DEFAULTS['length'])
    pace = spec['pacing']['medianShotS']
    need(isinstance(pace, list) and len(pace) == 2 and all(map(_is_number, pace)) and pace[0] <= pace[1], 'pacing', BRIEF_DEFAULTS['pacing'])
    need(all(isinstance(spec['brand'].get(k) or '', str) for k in ('stage', 'font', 'name', 'logo')), 'brand', {**BRIEF_DEFAULTS['brand'], 'name': 'Your name', 'logo': 'logo.png'})
    for key in ('freezeMinS', 'allowBlackHeadTailS'):
        need(_is_number(spec.get(key, 0)), key, 1.5)
    for key, example in (('must', ['home', 'list']), ('onPurpose', ['clipping'])):
        if key in spec:
            if isinstance(spec[key], str):  # names without brackets are names, not letters
                spec[key] = [x for x in re.split(r'\s*,\s*', spec[key]) if x]
            need(isinstance(spec[key], list) and all(isinstance(x, str) for x in spec[key]), key, example)
    end = spec.get('end', {})
    need(isinstance(end, dict) and isinstance(end.get('line', ''), str), 'end', {'line': 'See you soon.'})
    swaps = spec.get('alternates', {})
    need(isinstance(swaps, dict) and all(isinstance(v, list) for v in swaps.values()), 'alternates', {'home': ['list']})
    try:
        re.compile(spec.get('bans', ''))
    except (re.error, TypeError) as exc:
        raise ValueError(f'{name}: "S bans" needs a text pattern such as S bans "draft|internal" ({exc})') from exc


class _Facts(dict):
    """The facts a check asks for, and which of them nobody has."""
    def __init__(self, facts):
        super().__init__(facts)
        self.missing = []

    def get(self, key, default=None):
        if super().get(key) is None:
            self.missing.append(key)
        return super().get(key, default)


def _holds(line, facts):
    """Does one C line of a brief hold: C <name>: video.durationS <= 20 -- <what for>."""
    from .cl_skill import _Expr
    return bool(_Expr(line[2:].split(' -- ')[0].partition(':')[2].strip(), {'video': facts}, {}).run())


class _AnyFact(dict):
    """Stands in for the film, and for every fact of it, until one is measured: it can be compared with anything."""
    __lt__ = __le__ = __gt__ = __ge__ = __contains__ = lambda self, other: True
    __len__ = lambda self: 1

    def get(self, key, default=None):
        return _AnyFact()


def _check_line(name, number, line):
    """A C line that asks nothing of the film would hold for every film: a word alone is only a word to the expression reader."""
    from .cl_skill import KEYWORDS, _tokens
    try:
        what, colon, check = line[2:].split(' -- ')[0].partition(':')
        if line.startswith('C:') or not colon or not what.strip():
            raise ValueError('it has no name and colon')
        tokens, asks = _tokens(check), False
        for before, (kind, word), after in zip([('', ''), *tokens], tokens, tokens[1:]):
            if kind != 'name' or word in KEYWORDS or before == ('punct', '.'):
                continue
            if word == 'video' and after == ('punct', '.'):
                asks = True
            elif (word, after) != ('len', ('punct', '(')):
                raise ValueError(f'{word!r} is neither a fact of the film, such as video.durationS, nor a text in quotes')
        if not asks:
            raise ValueError('it asks for no fact of the film, such as video.durationS')
        _holds(line, _AnyFact())
    except Exception as exc:  # noqa: BLE001 - whatever stops it here would stop it for every film
        raise ValueError(f'{name}, line {number}: this check cannot be read ({exc}). Write it such as: C brief length: video.durationS <= 20 -- no longer than that') from exc


def brief_checks(lines, video):
    """(the C lines of a brief that do not hold for this film, a sentence for each that could not be decided)."""
    broken, unsure = [], []
    for line in lines:
        facts, says, problem = _Facts(video), line[2:].strip(), None
        try:
            held = _holds(line, facts)
        except Exception as exc:  # noqa: BLE001 - a number that was not measured, or a comparison that makes no sense
            held, problem = None, exc
        unknown = [key for key in facts.missing if key not in video]
        if unknown:
            unsure.append(f"The brief's line {says!r} was not checked: this film has no fact named {', '.join(unknown)}.")
        elif facts.missing:
            unsure.append(f"The brief's line {says!r} was not checked: {', '.join(facts.missing)} was not measured.")
        elif problem:
            unsure.append(f"The brief's line {says!r} was not checked: it cannot be worked out with what was measured ({problem}).")
        elif not held:
            broken.append(says)
    return broken, unsure


def read_brief(path):
    """A brief is a CL file: `S key <json>` spec lines and `C` must-hold checks on the measured film.
    Pictures named without a full path are looked for beside the brief."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f'There is no brief at {path}.')
    text = path.read_text(encoding='utf-8-sig')
    spec, checks, name = {}, [], path.stem
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith('L '):
            name = line[2:].split(' -- ')[0].split()[0]
        elif line.startswith('S '):
            key, _, body = line[2:].partition(' ')
            body = body.split(' -- ')[0].strip() if not body.strip().startswith(('{', '[', '"')) else body.strip()
            if body.startswith(('{', '[', '"')):
                # A JSON value may be followed by ' -- gloss'.
                decoder = json.JSONDecoder()
                try:
                    value, _ = decoder.raw_decode(body)
                except json.JSONDecodeError as exc:
                    raise ValueError(f'{path.name}, line {number}: the value after "S {key}" is not valid JSON ({exc.msg}, character {exc.pos + 1}).') from exc
            else:
                value = json.loads(body) if re.fullmatch(r'-?\d+(\.\d+)?|true|false', body) else body
            spec[key] = value
        elif line.startswith(('C ', 'C:')):
            _check_line(path.name, number, line)
            checks.append(line)
    for key, default in BRIEF_DEFAULTS.items():
        value = spec.setdefault(key, copy.deepcopy(default))
        if not isinstance(value, dict) or (key == 'length' and not {'min', 'max'} <= value.keys()) or (key == 'aspect' and not {'width', 'height'} <= value.keys()):
            raise ValueError(f'{path.name}: "S {key}" needs a value such as S {key} {json.dumps(default)}')
        spec[key] = {**{k: copy.deepcopy(default[k]) for k in BRIEF_ALWAYS.get(key, ())}, **value}
    for key in ('ink', 'accent'):  # measured against the film's pixels, so they must be numbers
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', str(spec['brand'][key])):
            raise ValueError(f'{path.name}: "S brand" needs {key} as #rrggbb, such as {BRIEF_DEFAULTS["brand"][key]}, not {spec["brand"][key]!r}')
    _check_brief(path.name, spec)
    folder = path.resolve().parent
    beside = lambda name: str(Path(name).expanduser()) if Path(name).expanduser().is_absolute() else str(folder / name)
    pattern = lambda name: str(Path(name).expanduser()) if Path(name).expanduser().is_absolute() else str(Path(glob.escape(str(folder))) / name)
    if spec['brand'].get('logo'):
        spec['brand']['logo'] = beside(spec['brand']['logo'])
    sources, story = spec.setdefault('sources', []), spec.setdefault('story', [])
    if not isinstance(sources, list) or not all(isinstance(row, str) or (isinstance(row, dict) and isinstance(row.get('glob'), str)) for row in sources):
        raise ValueError(f'{path.name}: "S sources" needs a list such as S sources [{{"glob":"pictures/*.png"}}]')
    if not isinstance(story, list) or not all(isinstance(beat, dict) for beat in story):
        raise ValueError(f'{path.name}: "S story" needs a list such as S story [{{"surface":"home","caption":"Open the app."}}]')
    spec['sources'] = [pattern(row) if isinstance(row, str) else {**row, 'glob': pattern(row['glob'])} for row in sources]
    for number, beat in enumerate(story, 1):
        layout = beat.get('layout') or {'layers': []}
        layers = layout.get('layers') if isinstance(layout, dict) else None
        if not isinstance(beat.get('caption') or '', str) or not isinstance(beat.get('surface') or '', str):
            raise ValueError(f'{path.name}: beat {number} of "S story" needs its surface and caption as text, such as {{"surface":"home","caption":"Open the app."}}')
        if not isinstance(layers, list) or not all(isinstance(layer, dict) and isinstance(layer.get('src'), str) and isinstance(layer.get('box'), list)
                                                   and len(layer['box']) == 4 and all(map(_is_number, layer['box'])) for layer in layers):
            raise ValueError(f'{path.name}: every layer in beat {number} of "S story" needs a picture and its place (left, top, width, height), '
                             'such as "layout":{"layers":[{"src":"home.png","box":[80,80,900,600]}]}')
        for layer in layers:
            layer['src'] = beside(layer['src'])
    return {'name': name, 'path': str(path.resolve()), 'spec': spec, 'checks': checks,
            'sha256': hashlib.sha256(text.encode()).hexdigest()}


def brief_from(value, meta=None):
    """A brief from a CL path, a small dict (track/laya-video's contract briefs: duration, width/height or
    aspect "16:9", freezeMinS, safeArea, allowBlackHeadTail, maxCaptionWords, lufs) or nothing (a file
    judged on its own: no length, pacing, sync, brand or must-include expectations)."""
    if isinstance(value, (str, Path)) and str(value).strip():
        return read_brief(value)
    value = dict(value or {})
    fps = (meta or {}).get('fps') or 30
    if not 0 <= float(value.get('safeArea', 0.05)) < 0.5:
        raise ValueError(f'The safeArea of a brief is the share of the picture kept free at each edge, from 0 to 0.5, such as 0.05, not {value["safeArea"]!r}.')
    spec = {'sources': [], 'story': [], 'must': [],
            'length': {'min': 0.0, 'max': 1e9}, 'pacing': {'medianShotS': [0.0, 1e9]},
            'music': {'bpm': 120, 'sync': False, 'tailS': 0.0, 'expectSound': bool(value.get('expectSound', False))},
            'captions': {'maxWords': int(value.get('maxCaptionWords', 99)), 'safe': round(1 - 2 * float(value.get('safeArea', 0.05)), 4),
                         'minHeightFrac': 0.0, 'minContrast': 4.5},
            'brand': {'stage': '#0d1612', 'ink': '#e9eef0', 'accent': '#46b077', 'font': 'Inter'},
            'freezeMinS': float(value.get('freezeMinS', 1.5)), 'allowBlackHeadTailS': float(value.get('allowBlackHeadTail', 0.0)),
            'brandChecks': False}
    if value.get('duration'):
        d = float(value['duration'])
        spec['length'] = {'min': d - 1.0 / fps, 'max': d + 1.0 / fps, 'target': d}
    if value.get('aspect'):
        shape = re.fullmatch(r'\s*([1-9]\d*)\s*:\s*([1-9]\d*)\s*', str(value['aspect']))
        if not shape:
            raise ValueError(f'The aspect of a brief is written as width:height, such as 16:9, not {value["aspect"]!r}.')
        a, b = (int(v) for v in shape.groups())
        spec['aspect'] = {'width': a * 120, 'height': b * 120}
    else:
        spec['aspect'] = {'width': int(value.get('width', (meta or {}).get('width', 1920))),
                          'height': int(value.get('height', (meta or {}).get('height', 1080)))}
    if value.get('lufs') is not None:
        spec['music']['lufs'] = float(value['lufs'])
    if value.get('bans'):
        spec['bans'] = str(value['bans'])
    return {'name': value.get('name', 'file'), 'path': None, 'spec': spec, 'checks': [],
            'sha256': hashlib.sha256(_canonical(value).encode()).hexdigest()}


# --------------------------------------------------------------------------- capture library

_INDEX = {}


def library_for(brief):
    """The brief's capture library, indexed again when a picture was added, changed or taken away."""
    sources = brief['spec']['sources']
    key, state = _canonical(sources), []
    for source in sources:
        for path in sorted(glob.glob(source if isinstance(source, str) else source['glob'])):
            stat = os.stat(path)
            state.append((path, stat.st_size, stat.st_mtime_ns))
    if _INDEX.get(key, (None,))[0] != state:
        _INDEX[key] = (state, capture_index(sources))
    return _INDEX[key][1]


def _upright(im):
    """A photo the way a browser shows it: turned as its note says."""
    from PIL import ImageOps
    return ImageOps.exif_transpose(im)


PICTURES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'}  # what the browser that renders can show


def _of_surface(rows, surface):
    """The pictures of a surface: first the file of exactly that name (map-full.png is map-full), then its variants."""
    exact = [row for row in rows if '-'.join(filter(None, (row['surface'], row['variant']))) == surface]
    return exact + [row for row in rows if row['surface'] == surface and row not in exact]


def capture_index(sources):
    """Real app captures. A source is a glob string or {glob, surface}; the tour names files
    <surface>-<variant>.png, other folders declare their surface."""
    rows, seen = [], set()
    known = ('bubble-peek-isolated-phone', 'bubble-peek-isolated', 'bubble-peek-phone', 'bubble-peek', 'side-floating',
             'side-left', 'side-phone', 'bubble-phone', 'full-phone', 'main-phone', 'bubble', 'full', 'main', 'side', 'dragging')
    for source in sources:
        pattern, surface_override = (source, None) if isinstance(source, str) else (source['glob'], source.get('surface'))
        crop = None if isinstance(source, str) else source.get('crop')
        for p in sorted(glob.glob(pattern)):
            p = str(Path(p).resolve())
            if Path(p).suffix.lower() not in PICTURES or not Path(p).is_file():
                continue
            if crop:
                p = derive_crop(p, crop)
            if p in seen:
                continue
            seen.add(p)
            stem = Path(p).stem
            if surface_override:
                surface, variant = surface_override, Path(p).parent.name + '/' + stem
            else:
                variant = next((v for v in known if stem.endswith('-' + v)), '')
                surface = stem[:-(len(variant) + 1)] if variant else stem
            rows.append({'path': p, 'surface': surface, 'variant': variant, 'sha256': sha_file(p)})
    return rows


def derive_crop(path, crop):
    """Crop a source to its objects with the PhotoCraft engine (headless CLI), cached by content.
    Falls back to Pillow only when PhotoCraft is not built; the sidecar JSON says which ran."""
    digest = hashlib.sha256((sha_file(path) + _canonical(crop)).encode()).hexdigest()[:20]
    out = CACHE / 'derived' / f'{Path(path).stem}-crop-{digest}.png'
    if out.is_file():
        return str(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cli = os.environ.get('NEYVIA_PHOTOCRAFT_CLI') or str(TOOLS_DIR / 'target/photocraft/release/photocraft-cli.exe')
    rect = {k: int(crop[k]) for k in ('x', 'y', 'width', 'height')}
    if Path(cli).is_file():
        _run([cli, 'run', str(path), '--cmd', 'image.crop', '--params', json.dumps(rect), '--out', str(out)])
        engine = 'photocraft-cli image.crop'
    else:
        from PIL import Image
        with Image.open(path) as im:
            _upright(im).crop((rect['x'], rect['y'], rect['x'] + rect['width'], rect['y'] + rect['height'])).save(out)
        engine = 'pillow'
    out.with_suffix('.json').write_text(json.dumps({'source': str(path), 'crop': rect, 'engine': engine}), encoding='utf-8')
    return str(out)


def _ui_text_patterns():
    """The UI vocabulary's own text regexes (raw-error, encoded-path, internal-id) from laya-glance.cl."""
    found = {}

    def walk(node, kind):
        if isinstance(node, dict):
            if node.get('field') == 'text' and node.get('op') == 'matches':
                found.setdefault(kind, []).append(node['value'])
            for v in node.values():
                walk(v, kind)
        elif isinstance(node, list):
            for v in node:
                walk(v, kind)
    for line in (ROOT / 'manuals/cl/laya-glance.cl').read_text(encoding='utf-8').splitlines():
        if line.startswith('-- @bug '):
            row = json.loads(line[8:])
            if row['type'] in ('raw-error', 'encoded-path', 'internal-id'):
                walk(row['predicate'], row['type'])
    return found


# "Why a plant cannot grow in the shade" is no error: these words are a reason to look, and only a line that calls itself an error is one.
# "Error: 5 %" and "Exception: open on Sunday" may be ordinary, too, unless they go on like an error.
ERROR_LINE = r"^\W*(?:error|fatal)\s*:.*[^\W\d_]{2}"
ERROR_LABEL = r"^\W*(?:error|fatal|exception)\s*:"
ERROR_STATE = r"\b(?:is not running|failed to|unavailable|could not|cannot|can't|not found)\b"
EMPTY_STATE = (r"\bno \w+(?: \w+)? (?:yet|here|recorded)\b|\bnothing (?:here|yet|to show)\b|\bget started\b|\bis empty\b|"
               r"\bwhen an agent uses\b|\bhas been recorded yet\b|\bstart (?:a|your) first\b")
DEBUG_LABEL = r"[a-z]{2,}(?:[-\u2010-\u2015\u2022\u00b7\ufffd][a-z]{2,})+"  # any dash or dot OCR returns


def _audit_lines(rgba, scale=2):
    """Local OCR on the capture upscaled 2x (small UI text), word boxes mapped back to source pixels."""
    from PIL import Image
    from .laya_glance_image import _recognize
    big = rgba.resize((rgba.width * scale, rgba.height * scale), Image.LANCZOS)
    return [(text, [(w[0], w[1] / scale, w[2] / scale, w[3] / scale, w[4] / scale) for w in words])
                  for text, words in _recognize(big)]


def _unread_runs(gray, lines):
    """Text-like ink that continues a recognised line but that OCR did not read (paths, ids, code).

    Scans outward from a line's first and last recognised word along the line's band: ink columns
    joined by gaps under 1.2 line heights, with text-like texture (many ink/background transitions)."""
    runs = []
    H, W = gray.shape
    covered = np.zeros(gray.shape, dtype=bool)  # ink OCR did read, on any line, is not unread text
    for _, words in lines:
        for _, x, y, w, h in words:
            covered[int(max(0, y - 2)):int(min(H, y + h + 2)), int(max(0, x - 2)):int(min(W, x + w + 2))] = True
    for text, words in lines:
        if not any(len(t) >= 4 and t.isalpha() for t in text.split()):
            continue  # a stray OCR fragment is not a line of copy
        y0 = int(max(0, min(w[2] for w in words)))
        y1 = int(min(H, max(w[2] + w[4] for w in words)))
        h = max(y1 - y0, 4)
        band = gray[y0:y1]
        if band.size == 0:
            continue
        ink = (np.abs(band - np.median(band)) > 35) & ~covered[y0:y1]
        cols = ink.any(axis=0)
        x_left = int(min(w[1] for w in words))
        x_right = int(max(w[1] + w[3] for w in words))
        # Inside the line: a wide gap between two read words that holds text-like ink
        # (a path between an icon and a button label, for instance).
        ordered = sorted(words, key=lambda w: w[1])
        for a, b in zip(ordered, ordered[1:]):
            lo, hi = int(a[1] + a[3]) + 2, int(b[1]) - 2
            if hi - lo < max(6 * h, 120):
                continue
            seg = ink[:, lo:hi + 1]
            if not seg.any():
                continue
            filled = np.flatnonzero(seg.any(axis=0))
            width = int(filled[-1] - filled[0]) if len(filled) else 0
            transitions = np.abs(np.diff(seg.astype(int), axis=1)).sum() / max(seg.shape[0], 1)
            if width >= max(6 * h, 120) and transitions / max(width, 1) >= 0.12:
                runs.append({'line': text[:80], 'side': 'inside', 'widthPx': width, 'lineHeightPx': int(h)})
        for side, start, step in (('right', x_right + 1, 1), ('left', x_left - 1, -1)):
            x, last, end = start, start, start
            while 0 <= x < W and abs(x - last) <= 1.2 * h:
                if cols[x]:
                    last = end = x
                x += step
            lo, hi = sorted((start, end))
            width = hi - lo
            if width < max(6 * h, 120):  # paths and ids run long; icons and badges do not
                continue
            seg = ink[:, lo:hi + 1]
            transitions = np.abs(np.diff(seg.astype(int), axis=1)).sum() / max(seg.shape[0], 1)
            if transitions / max(width, 1) >= 0.12:
                runs.append({'line': text[:80], 'side': side, 'widthPx': int(width), 'lineHeightPx': int(h)})
    return runs


def unread_path_blocks(gray, lines):
    """Free-standing text OCR never read at all (a path in an input, a footer path): a line-shaped
    ink block 6-22 px tall and >= 100 px wide, untouched by any OCR word, with text-like texture
    and almost no word spaces (< 1.2 spaces per 100 px; sentences measure about 2)."""
    from scipy import ndimage
    H, W = gray.shape
    covered = np.zeros(gray.shape, dtype=bool)
    for _, words in lines:
        for _, x, y, w, h in words:
            covered[int(max(0, y - 3)):int(min(H, y + h + 3)), int(max(0, x - 3)):int(min(W, x + w + 3))] = True
    ink = np.abs(gray - ndimage.uniform_filter(gray, 25)) > 30
    labels, _ = ndimage.label(ndimage.binary_dilation(ink, structure=np.ones((1, 7))))
    blocks = []
    for sl in ndimage.find_objects(labels):
        hh, ww = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if not (6 <= hh <= 22 and ww >= 100) or covered[sl].mean() >= 0.1:
            continue
        cols = ink[sl].any(axis=0)
        fill = ink[sl].mean()
        texture = np.abs(np.diff(cols.astype(int))).sum() / ww
        gaps, run = 0, 0
        for c in cols:
            if not c:
                run += 1
            else:
                gaps += run >= max(3, 0.35 * hh)
                run = 0
        if 0.08 <= fill <= 0.55 and texture > 0.12 and gaps * 100 / ww < 1.2:
            blocks.append({'x': int(sl[1].start), 'y': int(sl[0].start), 'widthPx': int(ww), 'heightPx': int(hh),
                           'spacesPer100px': round(gaps * 100 / ww, 2)})
    return blocks


def largest_flat_rect(gray, b=24):
    """Fraction of the frame covered by the largest axis-aligned rectangle of flat 24px blocks:
    an undrawn page, an empty viewport or an empty terminal leave one big flat rectangle."""
    h, w = gray.shape
    flat = gray[:h // b * b, :w // b * b].reshape(h // b, b, w // b, b).std(axis=(1, 3)) < 2.0
    rows, cols = flat.shape
    best, heights = 0, np.zeros(cols, int)
    for r in range(rows):
        heights = np.where(flat[r], heights + 1, 0)
        stack = []
        for c in range(cols + 1):
            height = heights[c] if c < cols else 0
            start = c
            while stack and stack[-1][1] >= height:
                s0, h0 = stack.pop()
                best = max(best, h0 * (c - s0))
                start = s0
            stack.append((start, height))
    return round(best / max(rows * cols, 1), 4)


WORD_FACTS = ('errorCopy', 'errorWording', 'internalIds', 'emptyStateCopy', 'debugLabels', 'unreadTextRuns')


def _either(parts):
    """Everything found in any part; None when nothing was found and a part could not be looked at."""
    found = [x for part in parts for x in part or []]
    return found if found or None not in parts else None


def source_audit(path):
    """Observed facts about a source capture beyond the UI glance: unread text runs, error and
    empty-state copy, debug labels and how much of the screen is blank. Cached by content.
    When the words could not be read, every fact about words is None: not read is not empty."""
    digest = sha_file(path)
    cache = analysis_cache.get() / 'audit' / (ANALYSIS_VERSION + '-' + digest + '.json')
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))
    from PIL import Image
    with Image.open(path) as im:
        rgba = _upright(im).convert('RGBA')
    gray = np.asarray(rgba.convert('L'), dtype=float)
    b = 32
    h, w = gray.shape
    blocks = gray[:h // b * b, :w // b * b].reshape(h // b, b, w // b, b)
    pixels = {'blankFraction': round(float((blocks.std(axis=(1, 3)) < 2.5).mean()), 4), 'largestFlatRect': largest_flat_rect(gray), 'ocrScale': 2}
    try:
        lines = _audit_lines(rgba)
    except Exception:  # no text reader, or it failed: ask again next time instead of remembering it
        return {**dict.fromkeys(('text', *WORD_FACTS)), **pixels}
    texts = [t for t, _ in lines]
    patterns = _ui_text_patterns()
    says = lambda rx, t: re.search(rx, t, re.I)
    worded = [t for t in texts if says(ERROR_STATE, t) or says(ERROR_LABEL, t)]
    error = [t for t in texts if any(re.search(rx, t, re.I) for kind in ('raw-error', 'encoded-path') for rx in patterns.get(kind, []))
             or says(ERROR_LINE, t) or says(ERROR_LABEL, t) and says(ERROR_STATE, t)]
    internal = [t for t in texts if any(re.search(rx, t, re.I) for rx in patterns.get('internal-id', []))]
    row = {'text': ' | '.join(texts)[:4000], 'errorCopy': error[:10] or (None if worded else []), 'errorWording': worded[:10], 'internalIds': internal[:10],
           'emptyStateCopy': [t for t in texts if re.search(EMPTY_STATE, t, re.I)][:10],
           'debugLabels': [t for t in texts if re.fullmatch(DEBUG_LABEL, t.strip())][:10],
           'unreadTextRuns': (_unread_runs(gray, lines) + unread_path_blocks(gray, lines))[:10], **pixels}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(row), encoding='utf-8')
    return row


def capture_flags(path, brief):
    """Every known reason a capture should not be in the film (glance, audit, banned text). [] is a capture that was
    read and in which nothing was found: fit to show instead of a faulty one, although no picture proves a screen fine.
    None is one that could not be read, or in which a fault is only suspected: by the glance, or by a sentence that may be an error."""
    a, words, g = source_audit(path), source_text(path), glance_capture(path, brief.get('root'))
    flags = list(g['trusted'] or [])
    if a['errorCopy'] or a['internalIds']:
        flags.append('error-copy')
    if a['unreadTextRuns']:
        flags.append('unreadable-text')
    if len(set(a['debugLabels'] or [])) >= 2:  # a contact sheet labels several rows; one id is not a sheet
        flags.append('debug-sheet')
    if (a['emptyStateCopy'] and a['blankFraction'] > 0.6) or a['blankFraction'] > 0.85 or a['largestFlatRect'] > 0.7:
        flags.append('empty-state')
    if _banned((a['text'] or '') + ' ' + (words or ''), brief):
        flags.append('banned-text')
    return flags or (None if g['advisory'] or g['failed'] or None in (a['text'], a['errorCopy'], words) else [])


def _banned(text, brief):
    """The words of a picture that the brief does not want in the film ("S bans"). Without that line no word is banned."""
    return sorted({found[0].casefold() for found in re.finditer(brief['spec'].get('bans') or '$^', text, re.I) if found[0]})[:10]


def source_text(path):
    """Full-resolution OCR of a source capture (cached by content); None when it could not be read."""
    digest = sha_file(path)
    cache = analysis_cache.get() / 'ocr' / (digest + '.json')
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))['text']
    try:
        text = ' | '.join(l['text'] for l in ocr_lines(path))
    except Exception:  # no text reader, or it failed: unknown words, not an empty screen
        return None
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({'text': text}), encoding='utf-8')
    return text


def _glance_identity(root=None):
    from .laya_glance import load_calibration, transcriber_version, REPO
    calibration = load_calibration(root or REPO)
    if calibration is None:
        raise RuntimeError('LAYA Glance has no calibration here: no pictures were labelled for this version')
    return transcriber_version() + '-' + hashlib.sha256(_canonical(calibration).encode()).hexdigest()[:16]


def _glance_basis(root):
    """What a glance rests on in this workspace: the reader and its rules, and what the person has labelled so far.
    Nobody has labelled anything on a new computer. The glance still looks there, but it vouches for nothing."""
    from .laya_glance import _node_lessons, transcriber_version
    try:
        basis = _glance_identity(root)
    except RuntimeError:
        basis = transcriber_version() + '-uncounted'
    lessons = sorted(row['id'] for rows, _ in _node_lessons(root).values() for row in rows)
    return basis + ('-' + hashlib.sha256(_canonical([str(root), lessons]).encode()).hexdigest()[:16] if lessons else '')


def glance_capture(path, root=None):
    """LAYA screenshot glance of a source capture, cached by content (lenses apply inside glance).
    `trusted` holds the defects LAYA vouches for, or None when it could not vouch for the screen at all; `why` says why."""
    digest = sha_file(path)
    cache = analysis_cache.get() / 'glance' / (ANALYSIS_VERSION + '-' + _glance_basis(root) + '-' + digest + '.json')
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))
    from .laya_craft import read_glance
    from .laya_glance import glance
    started = time.perf_counter()
    try:
        result = glance(screenshot=str(path), root=root, record=False)
        trusted, review = read_glance(result)
    except Exception as exc:  # a glance that broke says nothing, and is asked again next time
        return {'sha256': digest, 'trusted': None, 'advisory': [], 'admitted': False, 'why': [str(exc)[:200] or type(exc).__name__], 'failed': True}
    row = {'sha256': digest, 'trusted': trusted, 'advisory': review, 'why': result.get('unknownReasons', []),
           'failed': bool((result.get('textReader') or {}).get('error')),
           'admitted': bool(result.get('admitted')), 'ms': round((time.perf_counter() - started) * 1000, 1)}
    if row['failed']:  # the text reader broke: not an answer to remember
        return row
    try:
        from .scene_core import lenses  # plan 24 registry (VISION); present once merged
        row['lenses'] = sorted(getattr(lenses, 'registered', lambda: [])())
    except Exception:
        row['lenses'] = []
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(row), encoding='utf-8')
    return row


# --------------------------------------------------------------------------- assembly (first draft)

def assemble(brief, library, *, out_dir, replace=False):
    """First draft straight from the brief: one shot per story beat, reading-time durations,
    captures as found, subtitles in a generic bottom position, the bed at unity gain.
    No judgement is applied here; the loop finds and fixes what is wrong.
    A cut that is already in the folder may hold the person's edits: it is never overwritten, and with
    replace=True it is kept beside the new one under the name in the new cut's notes."""
    spec = brief['spec']
    cut = Path(out_dir) / 'edl.json'
    if cut.exists() and not replace:
        raise FileExistsError(f'{cut} already holds a cut, perhaps with your edits, so nothing was written. '
                              'Choose another folder, or ask to replace it: the old cut is then kept beside the new one.')
    if not spec['story']:
        raise ValueError('The brief says no story. Add a line such as: S story [{"surface":"home","caption":"Open the app."}]')
    if not all(beat.get('surface') for beat in spec['story']):
        raise ValueError('Every beat of "S story" names a surface, such as {"surface":"home","caption":"Open the app."}')
    if not spec['sources'] and not all(beat.get('layout') for beat in spec['story']):
        raise ValueError('The brief names no pictures. Add a line such as: S sources [{"glob":"pictures/*.png"}]')
    shots, captions, t = [], [], 0.0
    for i, beat in enumerate(spec['story']):
        if beat.get('layout'):
            # A designed composition of real media (a sheet beside its turntable render, phones in a
            # device frame); its layers are product imagery like a capture, judged layer by layer.
            gone = [layer['src'] for layer in beat['layout']['layers'] if not Path(layer['src']).is_file()]
            if gone:
                raise ValueError(f"The story beat {beat['surface']} shows a picture that is not there: {'; '.join(gone)}.")
            words = len((beat.get('caption') or '').split())
            duration = round(1.6 + 0.35 * words, 3)
            sid = f's{i + 1:02d}'
            shots.append({'id': sid, 'kind': 'layout', 'surface': beat['surface'], 'variant': beat['layout'].get('name', 'layout'),
                          'layers': beat['layout']['layers'], 'start': round(t, 3), 'duration': duration, 'motion': None,
                          'focus': [0.5, 0.5]})
            if beat.get('caption'):
                captions.append({'id': f'c{i + 1:02d}', 'shot': sid, 'text': beat['caption'], 'offset': 0.25,
                                 'duration': round(duration - 0.4, 3), 'x': 96, 'bottom': 40, 'size': 34,
                                 'weight': 600, 'color': '#ffffff', 'font': 'Segoe UI', 'scrim': False})
            t += duration
            continue
        options = _of_surface(library, beat['surface'])
        if beat.get('variant'):
            options = [r for r in options if r['variant'] == beat['variant']] or options
        if not options:
            looked = [row if isinstance(row, str) else row['glob'] for row in spec['sources']]
            raise ValueError(f"No capture for story beat: {beat['surface']}. A picture belongs to a beat by its file name, so this one is {beat['surface']}.png. "
                             f"Looked in: {'; '.join(looked)}. Found there: {', '.join(sorted({row['surface'] for row in library})[:20]) or 'no pictures (PNG, JPEG, WebP, GIF or BMP)'}.")
        cap = options[0]
        words = len((beat.get('caption') or '').split())
        duration = round(1.6 + 0.35 * words, 3)
        sid = f's{i + 1:02d}'
        shots.append({'id': sid, 'kind': 'capture', 'capture': cap['path'], 'surface': beat['surface'],
                      'variant': cap['variant'], 'start': round(t, 3), 'duration': duration, 'motion': None,
                      'focus': beat.get('focus', [0.5, 0.45])})
        if beat.get('caption'):
            captions.append({'id': f'c{i + 1:02d}', 'shot': sid, 'text': beat['caption'], 'offset': 0.25,
                             'duration': round(duration - 0.4, 3), 'x': 96, 'bottom': 40, 'size': 34,
                             'weight': 600, 'color': '#ffffff', 'font': 'Segoe UI', 'scrim': False})
        t += duration
    line = spec.get('end', {}).get('line', '')
    if line or spec['brand'].get('name') or spec['brand'].get('logo'):  # the person's own words, name and logo; without any there is nothing to end on
        shots.append({'id': 'end', 'kind': 'card', 'start': round(t, 3), 'duration': 3.0, 'motion': None,
                      'surface': 'brand', 'line': line, 'hold': True})
        t += 3.0
    aspect = spec['aspect']
    edl = {'schema': 'neyvia.video.cut.v1', 'brief': brief['path'], 'name': brief['name'],
           'size': {'width': aspect['width'], 'height': aspect['height']},
           'stage': spec['brand']['stage'], 'brand': spec['brand'], 'shots': shots, 'captions': captions,
           'music': {'bpm': spec['music']['bpm'], 'gainDb': 0.0, 'coverS': round(t, 3), 'seed': 7},
           'library': [{k: r[k] for k in ('path', 'surface', 'variant')} for r in library]}
    cut.parent.mkdir(parents=True, exist_ok=True)
    if cut.exists():
        kept = cut.with_name(time.strftime('edl-%Y%m%d-%H%M%S') + f'-{time.time_ns() % 1000000:06d}.json')
        cut.rename(kept)
        edl['notes'] = [{'fix': 'draft', 'previous': kept.name}]
    cut.write_text(json.dumps(edl, indent=1), encoding='utf-8')
    return edl


def total_seconds(edl):
    return round(max(s['start'] + s['duration'] for s in edl['shots']), 4)


# --------------------------------------------------------------------------- compile to HyperFrames

def _design_height(edl):
    """The film's height in the pixels it is designed in, where it is 1920 wide: 1080 for a wide film, 3413 for an upright one."""
    return DESIGN_W * edl['size']['height'] / edl['size']['width']


def _caption_layout(c, size, edl):
    """Design-space (1920-wide) caption box: left/top from the caption's own declared intent."""
    H = _design_height(edl)
    line_h = round(c['size'] * 1.25)
    pad = round(c['size'] * 0.35) if c.get('scrim') else 0
    if 'top' in c:
        top = c['top']
    else:
        top = H - c['bottom'] - line_h - 2 * pad
    return {'left': c['x'], 'top': top, 'lineH': line_h, 'pad': pad, 'designH': H}


def _css(value):
    """One CSS value from a brief or an EDL, without the characters that end a declaration, an attribute or a tag."""
    return re.sub(r'[^\w\s#%.,()+/-]', '', str(value))


def _plain(edl):
    """Ids and times go into a page and a script, so an edited EDL may only hold plain ones."""
    for row in [*edl['shots'], *edl['captions']]:
        if not re.fullmatch(r'[\w-]+', str(row.get('id'))):
            raise ValueError(f"{row.get('id')!r} cannot be a shot or caption id: use letters, digits, - and _ only.")
        numbers = {**{k: row[k] for k in ('start', 'duration', 'offset', 'x', 'bottom', 'top', 'size', 'weight') if k in row},
                   **{k: v for k, v in (row.get('motion') or {}).items() if k in ('from', 'to')},
                   **{f'mediaStart of layer {i + 1}': layer['mediaStart'] for i, layer in enumerate(row.get('layers', [])) if layer.get('mediaStart')}}
        for key, value in numbers.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{row['id']}: {key} must be a number, not {value!r}.")


def _film_size(edl, scale=1.0):
    """(width, height) of the film that is rendered: even numbers, as the encoder needs them."""
    return tuple(int(round(edl['size'][side] * scale / 2) * 2) for side in ('width', 'height'))


def compile_project(edl, project, *, scale, fps):
    """Write a deterministic HyperFrames project for this EDL. Returns the project file map."""
    _plain(edl)
    tl = need('gsap', 'font')
    project = Path(project)
    for sub in ('assets', 'fonts', 'vendor', 'audio'):
        (project / sub).mkdir(parents=True, exist_ok=True)
    width, height = _film_size(edl, scale)
    k = width / DESIGN_W  # design (1920-wide) -> output pixels
    total = total_seconds(edl)
    shutil.copyfile(tl['gsap'], project / 'vendor/gsap.min.js')
    shutil.copyfile(tl['font'], project / 'fonts/inter.woff2')
    for name in os.listdir(project / 'assets'):
        if name.startswith('cap-'):
            (project / 'assets' / name).unlink()
    music = edl['music']
    bed, _ = audio.synth_bed(music['bpm'], total, seed=music.get('seed', 7), gain_db=music.get('gainDb', 0.0),
                             cover_s=music.get('coverS', total))
    audio.write_wav(project / 'audio/bed.wav', bed)
    css, body, js, later = [], [], [], []
    brand = edl['brand']
    css.append('@font-face{font-family:"Inter";src:url("fonts/inter.woff2") format("woff2");font-weight:100 900;}')
    css.append(f'html,body{{margin:0;width:{width}px;height:{height}px;background:#000;overflow:hidden}}')
    css.append('#root{position:relative;width:100%;height:100%;overflow:hidden}')
    css.append('.clip{position:absolute;inset:0;overflow:hidden}')
    css.append(f'.stage{{position:absolute;inset:0;background:{_css(edl["stage"])}}}')
    css.append('.shot>img{position:absolute;left:0;top:0;transform-origin:0 0}')
    css.append('.cap{position:absolute;white-space:nowrap;line-height:1.25;font-feature-settings:"tnum" 1}')
    for shot in edl['shots']:
        sid = shot['id']
        body.append(f'<div id="sh-{sid}" class="clip shot" data-start="{shot["start"]}" data-duration="{shot["duration"]}" data-track-index="0"><div class="stage"></div>')
        if shot['kind'] == 'capture':
            src = Path(shot['capture'])
            digest = sha_file(src)[:16]
            name = f'cap-{digest}{src.suffix.lower()}'
            if not (project / 'assets' / name).exists():
                try:
                    os.link(src, project / 'assets' / name)
                except OSError:
                    shutil.copyfile(src, project / 'assets' / name)
            from PIL import Image
            with Image.open(src) as im:
                iw, ih = _upright(im).size
            # Cover-fit the frame (UI fills the frame; cinetic: no small floating cards).
            fit = max(width / iw, height / ih)
            w, h = iw * fit, ih * fit
            x0, y0 = (width - w) / 2, (height - h) / 2
            body.append(f'<img id="im-{sid}" src="assets/{name}" style="width:{w:.2f}px;height:{h:.2f}px">')
            motion = shot.get('motion')
            fx, fy = shot.get('focus', [0.5, 0.5])
            if motion:
                s0, s1 = motion.get('from', 1.0), motion.get('to', 1.06)
                # Scale about the focus point so the meaningful part stays framed.
                px, py = x0 + fx * w, y0 + fy * h
                ax0, ay0 = px - (px - x0) * s0, py - (py - y0) * s0
                ax1, ay1 = px - (px - x0) * s1, py - (py - y0) * s1
                js.append(f'tl.fromTo("#im-{sid}",{{x:{ax0:.3f},y:{ay0:.3f},scale:{s0}}},{{x:{ax1:.3f},y:{ay1:.3f},scale:{s1},duration:{shot["duration"]},ease:"none"}},{shot["start"]});')
            else:
                js.append(f'tl.set("#im-{sid}",{{x:{x0:.3f},y:{y0:.3f},scale:1}},{shot["start"]});')
        elif shot['kind'] == 'layout':
            later.extend(_compile_layout(shot, project, k, width, height, body, js))
        elif shot['kind'] == 'card':
            name, logo = str(brand.get('name') or ''), brand.get('logo')
            if logo and not Path(logo).is_file():
                raise ValueError(f'The logo of the brand is not there: {logo}. Name another picture in "S brand", or leave the logo out.')
            body.append(f'<div id="card-{sid}" style="position:absolute;left:0;top:0;width:{width}px;height:{height}px;display:flex;flex-direction:column;align-items:center;justify-content:center">'
                        f'<div style="display:flex;align-items:center;gap:{round(28 * k)}px">'
                        + (f'<img id="mk-{sid}" src="{_link_asset(project, logo)}" style="height:{round(150 * k)}px;max-width:{round(DESIGN_W * 0.6 * k)}px;object-fit:contain">' if logo else '')
                        + (f'<div id="wm-{sid}" class="brandtext" style="font-family:\'Inter\';font-weight:600;font-size:{round(118 * k)}px;letter-spacing:-0.03em;color:{_css(brand["ink"])}">{escape(name)}</div>' if name else '')
                        + '</div>'
                        + (f'<div id="ln-{sid}" class="brandtext" style="margin-top:{round(30 * k)}px;font-family:\'Inter\';font-weight:450;font-size:{round(46 * k)}px;color:{_css(brand["ink"])};opacity:.82">{escape(str(shot["line"]))}</div>' if shot.get('line') else '')
                        + '</div>')
            if logo:
                js.append(f'tl.fromTo("#mk-{sid}",{{scale:0.86,opacity:0}},{{scale:1,opacity:1,duration:0.7,ease:"expo.out"}},{shot["start"] + 0.05});')
            if name:
                js.append(f'tl.fromTo("#wm-{sid}",{{x:{round(-24 * k)},opacity:0}},{{x:0,opacity:1,duration:0.6,ease:"expo.out"}},{shot["start"] + 0.25});')
            if shot.get('line'):
                js.append(f'tl.fromTo("#ln-{sid}",{{y:{round(14 * k)},opacity:0}},{{y:0,opacity:0.82,duration:0.5,ease:"power3.out"}},{shot["start"] + 0.6});')
            js.append(f'tl.fromTo("#card-{sid}",{{scale:1}},{{scale:1.03,duration:{shot["duration"]},ease:"none"}},{shot["start"]});')
        body.append('</div>')
    body.extend(later)  # timed <video> layers sit at the root, above the shot they belong to
    shots = {s['id']: s for s in edl['shots']}
    for c in edl['captions']:
        shot = shots.get(c['shot'])
        if not shot:
            continue
        start = round(shot['start'] + c['offset'], 4)
        duration = round(min(c['duration'], shot['start'] + shot['duration'] - start), 4)
        lay = _caption_layout(c, None, edl)
        scrim = f'background:rgba(13,22,18,.78);padding:{round(lay["pad"] * k)}px {round(lay["pad"] * 1.5 * k)}px;border-radius:{round(10 * k)}px;' if c.get('scrim') else ''
        font = _css(c.get('font', brand['font']))
        body.append(f'<div id="cp-{c["id"]}" class="clip" data-start="{start}" data-duration="{duration}" data-track-index="2">'
                    f'<div id="ct-{c["id"]}" class="cap" style="left:{c["x"] * k:.2f}px;top:{lay["top"] * k:.2f}px;font-family:\'{font}\';font-size:{c["size"] * k:.2f}px;font-weight:{c.get("weight", 600)};color:{_css(c["color"])};{scrim}">{escape(c["text"])}</div></div>')
        js.append(f'tl.fromTo("#ct-{c["id"]}",{{opacity:0,y:{round(12 * k)}}},{{opacity:1,y:0,duration:0.35,ease:"power3.out"}},{start});')
    body.append(f'<audio id="bed" src="audio/bed.wav" data-start="0" data-duration="{total}" data-track-index="4"></audio>')
    html = ('<!doctype html><html><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width={width}, height={height}">'
            '<style>' + '\n'.join(css) + '</style><script src="vendor/gsap.min.js"></script></head><body>'
            f'<div id="root" data-composition-id="main" data-start="0" data-duration="{total}" data-fps="{fps}" data-width="{width}" data-height="{height}">'
            + '\n'.join(body) + '</div>\n<script>\nwindow.__timelines=window.__timelines||{};\n'
            'const tl=gsap.timeline({paused:true});\n' + '\n'.join(js) + f'\ntl.set({{}},{{}},{total});\nwindow.__timelines["main"]=tl;\n</script></body></html>')
    (project / 'index.html').write_text(html, encoding='utf-8')
    (project / 'edl.json').write_text(json.dumps(edl, indent=1), encoding='utf-8')
    return {'width': width, 'height': height, 'fps': fps, 'total': total}


def _link_asset(project, src, prefix='cap'):
    src = Path(src)
    name = f'{prefix}-{sha_file(src)[:16]}{src.suffix.lower()}'
    target = Path(project) / 'assets' / name
    if not target.exists():
        try:
            os.link(src, target)
        except OSError:
            shutil.copyfile(src, target)
    return 'assets/' + name


def _compile_layout(shot, project, k, width, height, body, js):
    """Layers in design (1920-wide) pixels: images (optionally inside a drawn phone frame) in the shot's
    own clip, timed <video> layers returned for the root. Optional push on the whole layout; the first image is there at the cut, later layers rise in."""
    sid, start, dur = shot['id'], shot['start'], shot['duration']
    motion = shot.get('motion') or {}
    s0, s1 = motion.get('from', 1.0), motion.get('to', 1.0)
    cx, cy = width / 2, height / 2
    later = []
    body.append(f'<div id="ly-{sid}" style="position:absolute;left:0;top:0;width:{width}px;height:{height}px;transform-origin:50% 50%">')
    for j, layer in enumerate(shot['layers']):
        x, y, w, h = (v * k for v in layer['box'])
        radius = round(layer.get('radius', 18) * k)
        lid = f'{sid}-{j}'
        if layer.get('kind', 'image') == 'video':
            rel = _link_asset(project, layer['src'], 'clip')
            media = f' data-media-start="{layer["mediaStart"]}"' if layer.get('mediaStart') else ''
            later.append(f'<video id="vd-{lid}" class="clip layer" src="{rel}" data-start="{start}" data-duration="{dur}" data-track-index="1"{media} muted playsinline '
                         f'style="position:absolute;left:{x:.2f}px;top:{y:.2f}px;width:{w:.2f}px;height:{h:.2f}px;object-fit:cover;border-radius:{radius}px;'
                         f'box-shadow:0 {round(30 * k)}px {round(90 * k)}px rgba(0,0,0,.45);transform-origin:{cx - x:.2f}px {cy - y:.2f}px"></video>')
            # A designed entrance (fade and rise) instead of a pop: a timed <video> shows its first frame a
            # frame or two after the cut, which read as a second, late cut.
            js.append(f'tl.fromTo("#vd-{lid}",{{opacity:0,y:{round(36 * k)}}},{{opacity:1,y:0,duration:0.6,ease:"expo.out"}},{round(start + 0.08 + 0.14 * j, 4)});')
            if s0 != s1:
                js.append(f'tl.fromTo("#vd-{lid}",{{scale:{s0}}},{{scale:{s1},duration:{dur},ease:"none"}},{start});')
            continue
        rel = _link_asset(project, layer['src'])
        if layer.get('frame') == 'phone':
            bez, rad = round(13 * k), round(56 * k)
            island_w, island_h = round(104 * k), round(30 * k)
            # The capture has no status bar: a strip in the app's own top colour sits under the island,
            # so the island never covers the app's header.
            from PIL import Image
            with Image.open(layer['src']) as im:
                top = '#%02x%02x%02x' % _upright(im).convert('RGB').getpixel((4, 4))
            strip = round(40 * k)
            body.append(f'<div id="lr-{lid}" style="position:absolute;left:{x - bez:.2f}px;top:{y - bez:.2f}px;width:{w + 2 * bez:.2f}px;height:{h + 2 * bez:.2f}px;'
                        f'border-radius:{rad}px;background:#040605;box-shadow:0 0 0 {max(1, round(2 * k))}px #33413a,0 {round(40 * k)}px {round(110 * k)}px rgba(0,0,0,.6)">'
                        f'<div style="position:absolute;left:{bez}px;top:{bez}px;width:{w:.2f}px;height:{h:.2f}px;border-radius:{rad - bez}px;overflow:hidden;background:{top}">'
                        f'<img src="{rel}" style="position:absolute;left:0;top:{strip}px;display:block;width:100%;height:{h - strip:.2f}px;object-fit:cover;object-position:top"></div>'
                        f'<div style="position:absolute;top:{bez + round(9 * k)}px;left:50%;margin-left:{-island_w / 2:.1f}px;width:{island_w}px;height:{island_h}px;border-radius:{island_h}px;background:#000"></div></div>')
        else:
            fit = _css(layer.get('fit', 'cover'))
            body.append(f'<div id="lr-{lid}" style="position:absolute;left:{x:.2f}px;top:{y:.2f}px;width:{w:.2f}px;height:{h:.2f}px;border-radius:{radius}px;overflow:hidden;'
                        f'background:{_css(layer.get("background", "#101b16"))};box-shadow:0 {round(30 * k)}px {round(90 * k)}px rgba(0,0,0,.45)">'
                        f'<img src="{rel}" style="display:block;width:100%;height:100%;object-fit:{fit};object-position:{_css(layer.get("position", "center"))}"></div>')
        # The first image layer is on screen at the cut, so the cut itself lands on the beat; later layers
        # rise in after it. When every layer rose in, a layout cut from a dark screen measured 177 ms late
        # (the biggest change came with the layers, not the cut).
        if layer.get('enter', 'cut' if j == 0 else 'rise') == 'rise':
            js.append(f'tl.fromTo("#lr-{lid}",{{y:{round(36 * k)},opacity:0}},{{y:0,opacity:1,duration:0.6,ease:"expo.out"}},{round(start + 0.08 + 0.14 * j, 4)});')
    body.append('</div>')
    if s0 != s1:
        js.append(f'tl.fromTo("#ly-{sid}",{{scale:{s0}}},{{scale:{s1},duration:{dur},ease:"none"}},{start});')
    return later


def project_hash(project, params):
    h = hashlib.sha256(_canonical(params).encode())
    for path in sorted(Path(project).rglob('*')):
        if path.is_file() and 'renders' not in path.parts and path.name != 'edl.json':
            h.update(path.relative_to(project).as_posix().encode())
            h.update(sha_file(path).encode())
    return h.hexdigest()


def render(project, *, fps, quality, workers=4):
    """Headless HyperFrames render (own throwaway browser profile, no window), cached by content."""
    params = {'fps': fps, 'quality': quality, 'engine': 'hyperframes'}
    key = project_hash(project, params)
    out = CACHE / 'renders' / (key + '.mp4')
    if out.is_file():
        return out, {'cached': True, 'seconds': 0.0, 'key': key}
    tl = need('ffmpeg', 'ffprobe', 'node', 'hyperframes', 'headless')
    out.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = TOOLS_DIR / 'tmp'  # renders write large temp files
    temp_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'TEMP': str(temp_dir), 'TMP': str(temp_dir), 'TMPDIR': str(temp_dir), 'HYPERFRAMES_NO_TELEMETRY': '1', 'HYPERFRAMES_SKIP_SKILLS': '1',
           'HYPERFRAMES_BROWSER_PATH': tl['headless'], 'PRODUCER_HEADLESS_SHELL_PATH': tl['headless'],
           'PATH': os.environ.get('PATH', '') + os.pathsep + str(Path(tl['ffmpeg']).parent)}
    temp = Path(project) / 'renders' / (key + '.mp4')
    temp.parent.mkdir(exist_ok=True)
    started = time.perf_counter()
    _run([tl['node'], tl['hyperframes'], 'render', str(project), '-o', str(temp), '--sdr', '--quality', quality,
          '--fps', str(fps), '--workers', str(workers), '--no-browser-gpu', '--quiet',
          '--frames-cache-dir', str(CACHE / 'frames'), '--video-frame-format', 'png'], cwd=str(project), env=env, timeout=3600)
    shutil.move(str(temp), out)
    return out, {'cached': False, 'seconds': round(time.perf_counter() - started, 2), 'key': key}


# --------------------------------------------------------------------------- measurement

def _rate(text):
    """Pictures a second, written as 30000/1001; 0/0 means that the film does not say."""
    top, _, bottom = str(text or '0/0').partition('/')
    return float(top) / float(bottom) if float(bottom or 1) else 0.0


def _seconds(text):
    """A length written as 12.5 or as 00:00:12.500; 0 when there is none."""
    try:
        total = 0.0
        for part in str(text or 0).split(':'):
            total = total * 60 + float(part)
        return total if np.isfinite(total) else 0.0
    except ValueError:
        return 0.0


def probe(mp4):
    """What the file says about itself. A film recorded by a browser stores no length and sometimes no picture rate: then
    its pictures are decoded and counted. What stays unknown is 0."""
    tl = need('ffprobe')
    data = json.loads(_run([tl['ffprobe'], '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(mp4)]))
    # The cover picture of a song is listed as a video stream; it is not a film.
    video = next((s for s in data['streams'] if s['codec_type'] == 'video' and not (s.get('disposition') or {}).get('attached_pic')), None)
    if video is None:
        raise ValueError(f'{Path(mp4).name} has no picture track, so there is no film to judge.')
    average, nominal, frames = _rate(video.get('avg_frame_rate')), _rate(video.get('r_frame_rate')), int(video.get('nb_frames') or 0)
    length = _seconds(data.get('format', {}).get('duration')) or _seconds(video.get('duration')) or _seconds((video.get('tags') or {}).get('DURATION'))
    if nominal > 240:  # a browser writes the ticks of its clock, 1000 a second
        fps = steady = average or 30.0
    elif average and abs(average - nominal) * (length or 3600) <= 1.5:
        fps, steady = average, 0.0
    else:  # A screen recording stores a picture only when something moves. ffmpeg fills the gaps up to the nominal rate, so the times are counted in that rate.
        fps = steady = nominal or average
    if not (fps and length):
        frames = len(decode_gray(mp4, rate=steady, kind=np.uint8))
        if not frames:
            raise ValueError(f'No picture of {Path(mp4).name} could be decoded.')
        length = length or (frames / fps if fps else 0.0)
        fps = fps or (frames / length if length else 0.0)
    turn = next((row['rotation'] for row in video.get('side_data_list') or [] if 'rotation' in row), (video.get('tags') or {}).get('rotate')) or 0
    width, height = int(video['width']), int(video['height'])
    if round(float(turn)) % 180:  # an upright phone film is stored lying down, with a note to turn it
        width, height = height, width
    return {'width': width, 'height': height, 'fps': fps, 'steadyFps': steady, 'durationS': length, 'frames': frames,
            'hasAudio': any(s['codec_type'] == 'audio' for s in data['streams']),
            'pixFmt': video.get('pix_fmt'), 'codec': video.get('codec_name')}


def decode_gray(mp4, w=160, h=90, *, rate=0.0, kind=np.float32):
    """Every picture of a film, small and grey. `rate` is the even rate for a film whose own rate varies (steadyFps of probe)."""
    tl = need('ffmpeg')
    even = f'fps={rate:.6f},' if rate else ''
    raw = _run([tl['ffmpeg'], '-v', 'error', '-i', str(mp4), '-vf', f'{even}scale={w}:{h}:flags=area,format=gray',
                '-f', 'rawvideo', '-'], binary=True)
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(kind, copy=False)


def _frame_levels(gray):
    """(change from the picture before, mean, spread) of every picture, worked out in parts: as numbers with a fraction, all
    the pictures of a long film do not fit in memory."""
    n = len(gray)
    diffs, means, stds = np.full(n, 255.0), np.zeros(n), np.zeros(n)
    for at in range(0, n, 256):
        part = gray[max(at - 1, 0):at + 256].astype(np.float32)
        own = part[1 if at else 0:]
        means[at:at + len(own)], stds[at:at + len(own)] = own.mean(axis=(1, 2)), own.std(axis=(1, 2))
        diffs[max(at, 1):at + len(own)] = np.abs(np.diff(part, axis=0)).mean(axis=(1, 2))
    return diffs, means, stds


def _alike(steps, i, reach):
    """The changes that follow each other before and after a change and are about as large, two on each side at most. Repeated
    and still pictures, up to `reach` pictures from one change to the next, are passed over."""
    row = []
    for way in (-1, 1):
        at, last = i, steps[i]
        for _ in range(2):
            ahead = range(at + way, min(max(at + way * (reach + 1), -1), len(steps)), way)
            at = next((j for j in ahead if steps[j] >= last / 3), None)
            if at is None:
                break
            last = steps[at]
            row.append(last)
    return row


def _slid(a, b):
    """How far (down, right) a page scrolled if what is new in a picture was in the one before it, only higher, lower, or further
    to a side; None if it was not. Half a picture at most: further than that, too little is left of the old one to be sure.
    A page seldom moves by whole pixels of these small pictures, so they are blurred, and half a pixel is tried as well."""
    from scipy import ndimage
    a, b = (ndimage.uniform_filter(x.astype(np.float32), 3) for x in (a, b))
    closest, moved = 0.2, None
    for before, after, way in ((a, b, (1, 0)), (a[::-1], b[::-1], (-1, 0)), (a.T, b.T, (0, 1)), (a.T[::-1], b.T[::-1], (0, -1))):
        new = np.abs(after - before)
        changed = new > 4  # what stands still beside the page (a menu, a header) says nothing
        between = (before[1:] + before[:-1]) / 2
        for by in range(1, len(a) // 2):
            there = changed[:-by]
            if there.sum() < max(1, 0.4 * changed.sum()):
                continue
            for far, old in ((by, before[by:]), (by - 0.5, between[by - 1:])):
                off = np.abs(after[:-by] - old)[there].mean() / new[:-by][there].mean()
                if off < closest:
                    closest, moved = off, (way[0] * far, way[1] * far)
    return moved


def _scrolled(gray, diffs, a, b, *, whole=True):
    """How far a page scrolled from picture a to picture b, added up from parts of the way; None if it did anything else. The
    whole way is never compared at once: two pages can look alike by chance, but not also halfway from one to the other."""
    moved = None if whole else _slid(gray[a], gray[b])
    if moved or b - a < 2:
        return moved
    done = np.cumsum(diffs[a + 1:b + 1])
    half = min(a + 1 + int(np.searchsorted(done, done[-1] / 2)), b - 1)
    first = _scrolled(gray, diffs, a, half, whole=False)
    rest = first and _scrolled(gray, diffs, half, b, whole=False)
    return rest and (first[0] + rest[0], first[1] + rest[1])


def _last_step(steps, at, way, far, reach, still):
    """Where the movement at a step ends, forwards or backwards: before `reach` pictures without a step larger than `still`."""
    for j in range(at + way, min(max(at + way * (far + 1), -1), len(steps)), way):
        if steps[j] > still:
            at = j
        elif abs(j - at) >= reach:
            break
    return at


def _shot_changes(diffs, fps, gray):
    """The pictures that start a new shot, each with the last picture of the old shot and the first whole one of the new.

    A cut is a change far above the usual change of the second around it (never fewer than 24 pictures). Three or more such
    changes alike in a row are one movement. Where it leads to another picture (a push, a short dissolve, a scroll of a whole
    page) it is one cut, at its largest step; where part of the page is still there (a flick of the wheel) or the picture is much
    the same it is none. A fade to black ends no shot, and the fade out of it starts the next. The first step of a quick scroll and a cut into a moving picture both stand out from the steps after
    them, and a scroll of two steps looks like two cuts; there the pictures say whether the page only slid.

    A film of 24 pictures a second in a file of 60, or a filled-up screen recording, repeats its pictures. Beside a repeat
    every step of a scroll would stand out like a cut, so a repeat between two steps counts as much as the smaller step.
    Pictures that keep changing for half of that second or more are not looked at: a slow dissolve or a long scroll is no cut."""
    from scipy import ndimage
    steps = diffs[1:]
    if not len(steps):
        return []
    level = ndimage.grey_closing(steps, size=int(fps / 5) | 1, mode='nearest')
    usual = np.where(steps < 0.1 * level, level, steps)
    half, reach = max(12, round(fps / 2)), max(1, round(fps / 10))
    faint = min(0.5, 15 / fps)  # a movement takes smaller steps the more pictures a second there are, and on a dark page
    cuts, moving = [], []
    for i in np.flatnonzero(steps > faint).tolist():
        if steps[i] > 4 * np.median(usual[max(0, i - half):i + half]):
            row = _alike(steps, i, reach)
            if len(row) >= 2 and steps[i] < 2 * max(row):
                moving.append(i)
            elif steps[i] > 6 and not (row and _slid(gray[i], gray[i + 1])):
                cuts.append((i + 1, i, i + 1))
    changes, end = list(cuts), -1
    for i in moving:
        if i <= end:
            continue
        seen = end
        still = max(faint, steps[i:i + half].max() / 20)
        first, end = _last_step(steps, i, -1, half, reach, still), _last_step(steps, i, 1, 2 * half, reach, still)
        if first <= seen or any(first < cut <= end + 1 for cut, _, _ in cuts):  # the last small steps of a movement, or of a cut
            continue
        before, after = gray[first].astype(np.float32), gray[end + 1].astype(np.float32)
        if after.mean() < 12 and after.std() < 6 or first < fps and gray[:first + 1].mean(axis=(1, 2)).max() < 12:
            continue  # a fade out, or a film that opens with less than a second of black
        if np.abs(after - before).mean() > 6 and _ncc(before, after) < 0.75:
            moved = _scrolled(gray, diffs, first, end + 1)
            if not moved or any(abs(far) > 0.85 * side for far, side in zip(moved, before.shape)):
                changes.append((first + 1 + int(np.argmax(steps[first:end + 1])), first, end + 1))
    return sorted(changes)


def decode_audio(mp4):
    tl = need('ffmpeg')
    raw = _run([tl['ffmpeg'], '-v', 'error', '-i', str(mp4), '-vn', '-ac', '2', '-ar', str(audio.SR), '-f', 'f32le', '-'], binary=True)
    return np.frombuffer(raw, np.float32).reshape(-1, 2)


def frames_at(mp4, times, out_dir, *, rate=0.0):
    """The pictures of a film (PNG) at the given times; None where it gives none. In a film whose rate varies the next stored
    picture may be seconds away, so there the picture that still shows is taken (`rate`, as for decode_gray)."""
    tl = need('ffmpeg')
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, t in enumerate(times):
        path = out_dir / f'f{i:03d}-{t:.3f}.png'
        for at in (t, max(0.0, t - 0.1)):  # the last picture starts a little before the film ends
            if not path.is_file():
                where = ['-i', str(mp4), '-vf', f'fps={rate:.6f},trim=start={at:.4f}'] if rate else ['-ss', f'{at:.4f}', '-i', str(mp4)]
                _run([tl['ffmpeg'], '-v', 'error', *where, '-frames:v', '1', '-y', str(path)])
        paths.append(path if path.is_file() else None)
    return paths


def _ncc(a, b):
    """Layout similarity of two frames. A flat frame (black, a fade) has no layout to repeat,
    so it never makes a jump cut; black frames have their own predicate."""
    if a.std() < 2 or b.std() < 2:
        return 0.0
    # Compare the coarse layout (5x5 block means of the 160x90 thumbnails): a re-framed copy of
    # the same screen (a 7% push) stays similar, fine UI detail does not decide it.
    h, w = a.shape
    a = a[:h // 5 * 5, :w // 5 * 5].reshape(h // 5, 5, w // 5, 5).mean(axis=(1, 3))
    b = b[:h // 5 * 5, :w // 5 * 5].reshape(h // 5, 5, w // 5, 5).mean(axis=(1, 3))
    a = a - a.mean()
    b = b - b.mean()
    d = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / d)


def _speech_missing():
    """What keeps this computer from listening to speech, or None. Quick: nothing is loaded."""
    if importlib.util.find_spec('whisper') is None:
        return 'openai-whisper is not installed'
    if not (Path.home() / '.cache/whisper/base.pt').is_file():
        return 'local Whisper base model is not cached (no download attempted)'
    return None


def speech(pcm):
    """Local Whisper (base, CPU) with word timestamps, cached by audio content. Words carry start and
    end (track/laya-video's reader); segments Whisper marks as non-speech are dropped. The model must
    already be cached locally: nothing is downloaded."""
    digest = hashlib.sha256(pcm.astype(np.float32).tobytes()).hexdigest()
    cache = analysis_cache.get() / 'speech' / ('v2-' + digest + '.json')
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))
    missing = _speech_missing()
    if missing:
        return {'available': False, 'reason': missing, 'segments': [], 'words': [], 'model': None}
    import whisper
    started = time.perf_counter()
    from scipy import signal as sig
    mono = sig.resample_poly(pcm.mean(axis=1), 1, 3).astype(np.float32)  # 48k -> 16k
    model = whisper.load_model('base', device='cpu')
    result = model.transcribe(mono, word_timestamps=True, fp16=False, condition_on_previous_text=False, language='en')
    segments = [{'start': round(s['start'], 2), 'end': round(s['end'], 2), 'text': s['text'].strip(),
                 'noSpeechProb': round(s.get('no_speech_prob', 0), 3), 'avgLogprob': round(s.get('avg_logprob', 0), 3),
                 'words': [{'word': w['word'].strip(), 'start': round(w['start'], 2), 'end': round(w['end'], 2)} for w in s.get('words', [])]}
                for s in result.get('segments', [])]
    # Instrumental music makes Whisper invent text; keep only segments it believes are speech.
    kept = [s for s in segments if s['noSpeechProb'] < 0.5 and s['avgLogprob'] > -1.0]
    row = {'available': True, 'model': 'whisper-base-local', 'segments': kept, 'rejected': len(segments) - len(kept),
           'words': [w for s in kept for w in s['words']], 'text': ' '.join(s['text'] for s in kept),
           'seconds': round(time.perf_counter() - started, 2)}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(row), encoding='utf-8')
    return row


def ocr_lines(png):
    from PIL import Image
    from .laya_glance_image import _recognize
    with Image.open(png) as im:
        lines = _recognize(_upright(im).convert('RGBA'))
    out = []
    for text, words in lines:
        x0 = min(w[1] for w in words); y0 = min(w[2] for w in words)
        x1 = max(w[1] + w[3] for w in words); y1 = max(w[2] + w[4] for w in words)
        out.append({'text': text, 'box': [round(x0, 1), round(y0, 1), round(x1 - x0, 1), round(y1 - y0, 1)]})
    return out


DOM_PROBE = r"""<script>(async () => {
 const {ids, times, prefix} = __ASK__;
 let out;
 try {
  try { await document.fonts.load('600 40px "Inter"'); } catch (e) {}
  const tl = window.__timelines && window.__timelines.main;
  if (!tl) throw new Error('the composition has no timeline');
  const captions = {};
  for (let i = 0; i < ids.length; i++) {
    tl.seek(times[i], false);
    const el = document.getElementById(prefix + ids[i]);
    if (!el) { captions[ids[i]] = null; continue; }
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    captions[ids[i]] = {x: r.left, y: r.top, w: r.width, h: r.height, color: cs.color, background: cs.backgroundColor, text: el.textContent,
                   fontFamily: cs.fontFamily, fontSize: parseFloat(cs.fontSize),
                   fontLoaded: document.fonts.check(cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily)};
  }
  const fams = new Set();
  document.querySelectorAll('.cap,.brandtext,.caption,.text').forEach(e => fams.add(getComputedStyle(e).fontFamily));
  out = {captions, families: [...fams], viewport: [innerWidth, innerHeight]};
 } catch (e) { out = {error: String(e)}; }
 const pre = document.createElement('pre');
 pre.id = 'laya-probe';
 pre.textContent = encodeURIComponent(JSON.stringify(out));
 document.documentElement.appendChild(pre);
})();</script>"""


def dom_facts(project, captions, times, prefix='ct-'):
    """Caption boxes, text and fonts from the composition's own page, in the headless Chrome that renders the
    film. The page and its assets are opened from disk in a throwaway profile: no server, no port, no network."""
    shell = need('headless')['headless']
    project = Path(project).resolve()
    html = (project / 'index.html').read_text(encoding='utf-8')
    ask = json.dumps({'ids': [c['id'] for c in captions], 'times': times, 'prefix': prefix}).replace('<', '\\u003c')
    head, tag, tail = html.partition('<head>')
    if not tag:
        raise RuntimeError('the composition page has no <head>')
    body, end, rest = tail.rpartition('</body>')
    body, end = (body, end) if end else (rest, '')
    page = f'{head}{tag}<base href="{project.as_uri()}/">{body}{DOM_PROBE.replace("__ASK__", ask)}{end}{rest if end else ""}'
    with tempfile.TemporaryDirectory(prefix='laya-dom-', ignore_cleanup_errors=True) as folder:
        target = Path(folder) / 'probe.html'  # beside nothing: the project folder's own bytes key the render cache
        target.write_text(page, encoding='utf-8')
        dump = _run([shell, '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--disable-extensions',
                     '--disable-background-networking', '--mute-audio', '--hide-scrollbars', '--force-device-scale-factor=1',
                     '--host-resolver-rules=MAP * ~NOTFOUND', '--allow-file-access-from-files', f'--user-data-dir={Path(folder) / "profile"}',
                     '--virtual-time-budget=20000', '--dump-dom', target.as_uri()], timeout=120)
    answer = re.search(r'<pre id="laya-probe">([^<]*)</pre>', dump)
    if not answer:
        raise RuntimeError('the browser gave no answer about the captions')
    facts = json.loads(unquote(answer.group(1)))
    if facts.get('error'):
        raise RuntimeError(facts['error'])
    return facts


def page_size(project):
    """(width, height) of a composition page, or None: there is no page, or it does not say."""
    page = Path(project) / 'index.html'
    size = page.is_file() and re.search(r'data-width="(\d+)" data-height="(\d+)"', page.read_text(encoding='utf-8'))
    return (int(size[1]), int(size[2])) if size else None


def _in_film(dom, size, meta):
    """Caption boxes in the pixels of the film. The same page may have been rendered larger or smaller."""
    size = size or (meta['width'], meta['height'])
    k = meta['width'] / size[0]
    if abs(size[1] * k - meta['height']) > 0.01 * meta['height'] + 1:
        raise RuntimeError(f"the page is {size[0]}x{size[1]} and the film {meta['width']}x{meta['height']}, so it is not the page of this film")
    if k != 1:
        dom['captions'] = {key: box and {**box, **{side: box[side] * k for side in ('x', 'y', 'w', 'h')}} for key, box in dom['captions'].items()}
    return dom


def _rgb(css):
    m = re.findall(r'[\d.]+', css or '')
    return tuple(float(v) for v in m[:3]) if len(m) >= 3 else None


def _hex(value):
    value = value.lstrip('#')
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _lab(rgb):
    c = np.array(rgb, dtype=float) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    x, y, z = (m @ c) / np.array([0.95047, 1.0, 1.08883])
    f = lambda v: np.cbrt(v) if v > 0.008856 else 7.787 * v + 16 / 116
    return (116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z)))


def delta_e(a, b):
    return float(np.linalg.norm(np.array(_lab(a)) - np.array(_lab(b))))


def _lum(rgb):
    c = np.array(rgb, dtype=float) / 255
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return float(c @ [0.2126, 0.7152, 0.0722])


def pixel_text_colours(png, box):
    """Measured (text, background) colours inside a caption box: the background is the box's
    dominant colour, the text the pixels farthest from it."""
    from PIL import Image
    with Image.open(png) as im:
        rgb = np.asarray(im.convert('RGB'), dtype=float)
    x0, y0 = max(0, int(box['x'])), max(0, int(box['y']))
    x1, y1 = min(rgb.shape[1], int(box['x'] + box['w'])), min(rgb.shape[0], int(box['y'] + box['h']))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    patch = rgb[y0:y1, x0:x1].reshape(-1, 3)
    bg = np.median(patch, axis=0)
    dist = np.linalg.norm(patch - bg, axis=1)
    cut = np.percentile(dist, 92)
    text = patch[dist >= cut].mean(axis=0) if cut > 8 else bg
    contrast = (max(_lum(text), _lum(bg)) + 0.05) / (min(_lum(text), _lum(bg)) + 0.05)
    return {'text': [round(v) for v in text], 'background': [round(v) for v in bg], 'contrast': round(contrast, 2)}


def _layer_frame(path, t, out_dir):
    """One decoded frame of a video layer's own source file (what the layer shows mid-shot)."""
    out = Path(out_dir) / f'{sha_file(path)[:16]}-{t:.2f}.png'
    out.parent.mkdir(parents=True, exist_ok=True)
    for at in (t, 0.0):  # the source may be shorter than the time it is on screen
        if not out.is_file():
            _run([need('ffmpeg')['ffmpeg'], '-v', 'error', '-y', '-ss', f'{at:.3f}', '-i', str(path), '-frames:v', '1', str(out)])
    return out


def _empty_audit():
    return {**{key: [] for key in WORD_FACTS}, 'blankFraction': 0.0, 'largestFlatRect': 0.0}


def _pictures(shot, keyframe):
    """The picture files a shot puts on screen: its capture, each layer (a video layer through one of its own frames), or for
    a segment of a file its keyframe, which is None when the film gave none. A card shows none."""
    if shot['kind'] == 'capture':
        return [shot['capture']]
    if shot['kind'] in ('frame', 'clip'):
        return [keyframe]
    return [_layer_frame(layer['src'], float(layer.get('auditAt', 1.0)), analysis_cache.get() / 'layer-frames') if layer.get('kind', 'image') == 'video' else layer['src']
            for layer in shot.get('layers', [])]


def _shot_audit(shot, keyframe):
    """Source audit of what a shot puts on screen. A capture is its source file; a layout is each layer
    (a video layer through one of its own frames); a free file's segment is its rendered keyframe.
    Placeholder measures (blank, flat rectangle) apply to UI imagery only: a turntable render or a sketch
    sheet on a plain backdrop is not an empty screen. Text measures apply to every layer."""
    if shot['kind'] == 'capture':
        return source_audit(shot['capture'])
    if shot['kind'] in ('frame', 'clip'):
        return source_audit(keyframe) if keyframe else dict.fromkeys(_empty_audit())
    out = _empty_audit()
    for layer, src in zip(shot.get('layers', []), _pictures(shot, keyframe)):
        a = source_audit(src)
        for key in WORD_FACTS:
            out[key] = _either([out[key], a[key]])
        if layer.get('ui', True):
            out['blankFraction'] = max(out['blankFraction'], a['blankFraction'])
            out['largestFlatRect'] = max(out['largestFlatRect'], a['largestFlatRect'])
    return out


def _shot_glance(shot, keyframe, root):
    """LAYA glance of each UI image a shot shows (non-UI art such as sheets and renders is not glanced)."""
    if shot['kind'] == 'capture':
        return glance_capture(shot['capture'], root)
    srcs = _pictures(shot, keyframe)
    if None in srcs:
        return {'trusted': None, 'advisory': [], 'why': ['The film gave no picture of a shot'], 'failed': False}
    rows = [glance_capture(src, root) for src, layer in zip(srcs, shot.get('layers') or [{}]) if layer.get('ui', True)]
    trusted = _either([row['trusted'] for row in rows])
    return {'trusted': trusted and sorted(set(trusted)), 'advisory': sorted({x for row in rows for x in row['advisory']}),
            'why': [line for row in rows for line in row['why']], 'failed': any(row['failed'] for row in rows)}


def analyse(mp4, edl, brief, project, *, fast=False, speech_off=False):
    """All measured facts for one rendered cut, with what the ears heard in it. The ears are a tool like the others:
    when they cannot listen, the sound faults are unknown and the rest of the film is still judged."""
    from .sfx_review import listen_video
    facts = _measured(mp4, edl, brief, project, fast=fast, speech_off=speech_off)
    ffmpeg = tools()['ffmpeg']
    if ffmpeg and not shutil.which('ffmpeg'):  # the ears look for it by name only, and a Mac app does not have Homebrew's folder on its PATH
        folders = os.environ.get('PATH', '').split(os.pathsep)
        os.environ.update(NEYVIA_FFMPEG=ffmpeg, PATH=os.pathsep.join(dict.fromkeys([*filter(None, folders), str(Path(ffmpeg).parent)])))
    try:
        return listen_video(lambda *_: facts)(mp4, edl, brief)
    except Exception as exc:
        facts['ears'] = None
        facts['video'].update(sfxReport=None, sfxBroken=None, sfxUnusual=None)
        facts['unobserved'].append(f'The sound was not checked for faults: {str(exc)[:300] or type(exc).__name__}')
        return facts


def _measured(mp4, edl, brief, project, *, fast, speech_off):
    """All measured facts for one rendered cut (cached by render + EDL content). fast=True (outcome
    contracts) skips speech, keyframe OCR, glance and source audit; everything else is measured.
    What was not measured is None, with one sentence in `unobserved`; `observers` lists what really ran."""
    root = brief.get('root')
    vision_key = "fast" if fast else _glance_basis(root)
    identity = ANALYSIS_VERSION + vision_key + ("no-speech" if speech_off else "" if fast else _speech_missing() or "speech") + sha_file(mp4)
    page = Path(project) / 'index.html' if project else None  # the caption boxes are read from it
    key = hashlib.sha256((identity + _canonical(edl) + brief["sha256"] + (sha_file(page) if page and page.is_file() else '')).encode()).hexdigest()
    cache = analysis_cache.get() / 'facts' / (key + '.json')
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))
    started = time.perf_counter()
    timing = {}
    unobserved, failed = [], False  # failed: a tool was missing or broke, so the next run asks it again
    spec = brief['spec']
    meta = probe(mp4)
    fps = meta['fps']
    if not (fps and meta['durationS']):
        raise ValueError(f'{Path(mp4).name} says neither how long it is nor how many pictures a second it has, so its shots and freezes cannot be timed. '
                         'Convert it to MP4 and ask again.')
    t0 = time.perf_counter()
    even = {'rate': meta['steadyFps']} if meta.get('steadyFps') else {}
    gray = decode_gray(mp4, kind=np.uint8, **even)
    timing['frames'] = time.perf_counter() - t0
    n = len(gray)
    diffs, means, stds = _frame_levels(gray)
    black = (means < 12) & (stds < 6)
    t0 = time.perf_counter()
    try:
        pcm = decode_audio(mp4) if meta['hasAudio'] else np.zeros((int(meta['durationS'] * audio.SR), 2), np.float32)
        level, measured_beats = audio.measure(pcm), audio.beats(pcm)
    except (RuntimeError, ValueError) as exc:  # sound that cannot be decoded is unknown, and the pictures are still judged
        failed, pcm = True, None
        level = {**dict.fromkeys(('integratedLufs', 'truePeakDbtp', 'clippedSamples')), 'silentRuns': None}
        measured_beats = {'tempoBpm': None, 'beatTimes': None}
        unobserved.append(f'The sound of this film could not be measured: {str(exc)[-300:] or type(exc).__name__}')
    timing['audio'] = time.perf_counter() - t0
    t0 = time.perf_counter()
    listen = meta['hasAudio'] and pcm is not None and not fast and not speech_off
    stt = {'segments': [], 'words': [], 'model': None, 'available': False,
           'reason': 'fast contracts' if fast else 'disabled' if speech_off else 'no audio stream' if pcm is not None else 'the sound could not be decoded'}
    if listen:
        try:
            stt = speech(pcm)
        except Exception as exc:  # a broken speech reader is not a fault of the film
            failed = True
            stt['reason'] = str(exc)[:300] or type(exc).__name__
        if not stt.get('available', bool(stt.get('model'))):
            unobserved.append(f"What is said in the film was not listened to: {stt['reason']}.")
    timing['speech'] = time.perf_counter() - t0
    duration = meta['durationS']
    beats_s = np.array(measured_beats['beatTimes']) if measured_beats['beatTimes'] else np.array([])
    shots = sorted(edl['shots'], key=lambda s: s['start'])
    shot_facts, cut_facts = {}, {}
    planned = [round(s['start'] * fps) for s in shots[1:]]
    measured_cuts = _shot_changes(diffs, fps, gray)
    allow = spec.get('allowBlackHeadTailS', 0.0)
    counted_black = black.copy()
    if allow:
        head, tail = int(round(allow * fps)), int(round((duration - allow) * fps))
        counted_black[:head] = False
        counted_black[tail:] = False
    for idx, shot in enumerate(shots):
        a = int(round(shot['start'] * fps))
        b = int(round((shots[idx + 1]['start'] if idx + 1 < len(shots) else duration) * fps))
        window = range(max(a, 0), min(b, n))
        # A freeze is a run of frames that stay within FROZEN_DIFF of the run's first frame. Comparing with
        # the anchor (not the previous frame) makes a slow push at 60 fps, which moves sub-pixel per frame,
        # leave the run within ~0.1 s, while encoder settling on a held frame (< 0.1 of 255) stays inside it.
        # Black frames have their own predicate and never count as a freeze.
        frozen, frozen_at, anchor = 0, None, None
        for i in window:
            if black[i]:
                anchor = None
                continue
            if anchor is None or np.abs(gray[i].astype(np.float32) - gray[anchor]).mean() >= FROZEN_DIFF:
                anchor = i
            if i - anchor + 1 > frozen:
                frozen, frozen_at = i - anchor + 1, anchor
        bl = [i for i in window if counted_black[i]]
        shot_facts[shot['id']] = {
            'startS': round(a / fps, 3), 'endS': round(b / fps, 3), 'durationS': round((b - a) / fps, 3),
            'blackFrames': len(bl), 'blackStartS': round(bl[0] / fps, 3) if bl else None,
            'frozenRunMaxS': round(frozen / fps, 3) if frozen > 1 else 0.0,
            'frozenStartS': round(frozen_at / fps, 3) if frozen else None,
            'motionMean': round(float(diffs[a + 1:b].mean()) if b - a > 1 else 0.0, 3)}
    for idx in range(1, len(shots)):
        before, after = shots[idx - 1], shots[idx]
        f = planned[idx - 1]
        near = [change for change in measured_cuts if abs(change[0] - f) <= 2]
        cut_frame, old, new = max(near, key=lambda change: diffs[change[0]]) if near else (f, f - 1, f)
        cut_time = cut_frame / fps
        sim = _ncc(gray[max(old, 0)], gray[min(new, n - 1)]) if n else 0.0
        off = float(np.min(np.abs(beats_s - cut_time)) * 1000) if len(beats_s) else None
        cut_facts[f'{before["id"]}>{after["id"]}'] = {
            'timeS': round(cut_time, 3), 'measured': bool(near), 'similarity': round(sim, 3),
            'changeMean': round(float(diffs[min(cut_frame, n - 1)]), 2), 'offBeatMs': round(off, 1) if off is not None else None,
            'sameSurface': before.get('surface') == after.get('surface')}
    # Keyframes: one exact frame per shot (mid), OCR for on-screen text.
    t0 = time.perf_counter()
    mids = [((sf['startS'] + sf['endS']) / 2) for sf in shot_facts.values()]
    frame_dir = analysis_cache.get() / 'keyframes' / key[:16]
    keyframes = frames_at(mp4, mids, frame_dir, **even)
    gone = [f'{sid} ({mid:.1f} s)' for sid, mid, png in zip(shot_facts, mids, keyframes) if png is None]
    if gone:
        unobserved.append(f"The film gave no picture for these shots, so what they show was not looked at: {', '.join(gone[:5])}.")
    for (sid, sf), png in zip(shot_facts.items(), keyframes):
        if fast or png is None:
            sf['onScreenText'], sf['framePathText'] = None, None
            continue
        try:
            sf['onScreenText'] = ' | '.join(l['text'] for l in ocr_lines(png))[:400]
            patterns = _ui_text_patterns().get('encoded-path', [])
            sf['framePathText'] = [t for t in sf['onScreenText'].split(' | ') if any(re.search(rx, t, re.I) for rx in patterns)][:5]
        except Exception as exc:  # OCR unavailable is unknown text, not empty text.
            sf['onScreenText'] = None
            sf['framePathText'] = None
            sf['ocrError'] = str(exc)[:200] or type(exc).__name__
    timing['keyframes'] = time.perf_counter() - t0
    t0 = time.perf_counter()
    keyframe_of = {sid: png and str(png) for sid, png in zip(shot_facts, keyframes)}
    screens = [s for s in shots if s['kind'] in SCREEN_KINDS + ('frame', 'clip')]  # a card shows no screen, so it has no screen defects
    glances = {s['id']: {'trusted': None, 'advisory': None} if fast else _shot_glance(s, keyframe_of[s['id']], root) for s in screens}
    if fast:
        unobserved.append('This was the fast check: speech, words on screen and the screens themselves were not looked at.')
    elif any(row['trusted'] is None for row in glances.values()):
        failed = failed or any(row['failed'] for row in glances.values())
        why = list(dict.fromkeys(line for row in glances.values() if row['trusted'] is None for line in row['why']))
        unobserved.append('LAYA Glance could not vouch for every screen, so screen defects are unknown there. ' + ' '.join(line.rstrip('.') + '.' for line in why[:3]))
    for s in shots:
        if fast:
            shot_facts[s['id']].update({**dict.fromkeys(('sourceText', 'bannedText', 'errorCopy', 'errorWording', 'emptyStateCopy', 'debugLabels', 'unreadTextRuns',
                                                         'blankFraction', 'largestFlatRect')), 'audited': False})
            continue
        # A card has no source capture: its source text is observed to be empty.
        texts = [source_text(x) if x else None for x in _pictures(s, keyframe_of[s['id']])]
        shot_facts[s['id']]['sourceText'] = None if None in texts else ' | '.join(texts)[:2000]
        banned = _banned(' | '.join(filter(None, texts)), brief)
        shot_facts[s['id']]['bannedText'] = banned or (None if None in texts and spec.get('bans') else [])
        audit = _shot_audit(s, keyframe_of[s['id']])
        labels, runs = audit['debugLabels'], audit['unreadTextRuns']
        shot_facts[s['id']].update({'errorCopy': _either([audit['errorCopy'], audit['internalIds']]), 'errorWording': audit['errorWording'], 'emptyStateCopy': audit['emptyStateCopy'],
                                    'debugLabels': labels if labels is None or len(set(labels)) >= 2 else [],
                                    'unreadTextRuns': None if runs is None else len(runs),
                                    'blankFraction': audit['blankFraction'], 'largestFlatRect': audit['largestFlatRect']})
        if shot_facts[s['id']]['errorCopy'] is None and audit['errorWording']:
            unobserved.append(f"Shot {s['id']} says {audit['errorWording'][0]!r}, which may be an error message or an ordinary sentence. Look at it.")
    unread = sorted({sf['ocrError'] for sf in shot_facts.values() if sf.get('ocrError')})
    if unread or (not fast and any(shot_facts[s['id']]['sourceText'] is None and None not in _pictures(s, keyframe_of[s['id']]) for s in shots)):
        failed = True
        unobserved.append(f"The words on screen could not be read, so nothing is said about them ({'; '.join(unread) or 'the text reader failed on a source picture'}).")
    timing['glance'] = time.perf_counter() - t0
    # Captions: exact DOM boxes, measured pixel colour/contrast at the caption's mid frame.
    caps = edl['captions']
    by_shot = {s['id']: s for s in shots}
    cap_times = []
    for c in caps:
        if 'start' in c:  # it has a time of its own, and may stand across a cut
            cap_times.append((c['start'], min(c['start'] + c['duration'], duration)))
            continue
        s = by_shot[c['shot']]
        start = s['start'] + c['offset']
        end = min(start + c['duration'], s['start'] + s['duration'])
        cap_times.append((start, end))
    t0 = time.perf_counter()
    dom, brand_type = None, bool(spec.get('brandChecks', True))
    if project and (caps or brand_type):
        try:
            dom = _in_film(dom_facts(project, caps, [min(e - 0.05, s + 0.6) for s, e in cap_times], prefix=edl.get('domPrefix', 'ct-')), page_size(project), meta)
        except Exception as exc:  # no browser, or it failed: the boxes are unknown, which is not a caption fault
            failed = True
            unobserved.append(f'The captions were not measured on the page: {str(exc)[:500]}')
    elif caps or brand_type:
        unobserved.append('Caption boxes and brand fonts were not measured: there is no composition page beside this file.')
    timing['dom'] = time.perf_counter() - t0
    cap_frames = frames_at(mp4, [min(e - 0.05, s + 0.6) for s, e in cap_times], frame_dir / 'cap', **even) if caps else []
    W, H = meta['width'], meta['height']
    safe = spec['captions'].get('safe', 0.9)
    mx, my = W * (1 - safe) / 2, H * (1 - safe) / 2
    brand = spec['brand']
    palette = [_hex(brand['ink']), _hex(brand['accent'])]
    cap_facts = {}
    for c, (start, end), png in zip(caps, cap_times, cap_frames):
        box = (dom or {}).get('captions', {}).get(c['id'])
        words = len(c['text'].split())
        path_rx = _ui_text_patterns().get('encoded-path', []) + _ui_text_patterns().get('internal-id', [])
        fact = {'startS': round(start, 3), 'holdS': round(end - start, 3), 'words': words,
                'pathText': bool(any(re.search(rx, c['text'], re.I) for rx in path_rx)),
                'minHoldS': round(0.6 + 0.1 * words, 2), 'maxWords': spec['captions'].get('maxWords', 99),
                'stockPhrase': sorted(s for s in STOCK if s in c['text'].lower()),
                'notRendered': (not box or not box.get('w') or not box.get('h') or ''.join(box['text'].split()) != ''.join(c['text'].split())) if dom else None}
        if box:
            colours = pixel_text_colours(png, box) if png else None
            fact.update({'box': {k: round(box[k], 1) for k in ('x', 'y', 'w', 'h')},
                         'heightFrac': round(box['h'] / H, 4) if box['h'] else 0.0,
                         'outsideSafe': bool(box['x'] < mx - 0.5 or box['y'] < my - 0.5 or box['x'] + box['w'] > W - mx + 0.5 or box['y'] + box['h'] > H - my + 0.5),
                         'fontFamily': box['fontFamily'], 'fontLoaded': box['fontLoaded'],
                         'contrastRatio': colours['contrast'] if colours else None,
                         'textColour': colours['text'] if colours else None,
                         'brandDeltaE': round(min(delta_e(colours['text'], p) for p in palette), 1) if colours else None})
        cap_facts[c['id']] = fact
    ids = list(cap_facts)
    for i, a_id in enumerate(ids):
        overlaps, unboxed = [], False
        for b_id in ids:
            if a_id == b_id:
                continue
            a, b = cap_facts[a_id], cap_facts[b_id]
            if 'box' not in a or 'box' not in b:
                unboxed = True
                continue
            same_time = a['startS'] < b['startS'] + b['holdS'] and b['startS'] < a['startS'] + a['holdS']
            ba, bb = a['box'], b['box']
            inter = ba['x'] < bb['x'] + bb['w'] and bb['x'] < ba['x'] + ba['w'] and ba['y'] < bb['y'] + bb['h'] and bb['y'] < ba['y'] + ba['h']
            if same_time and inter:
                overlaps.append(b_id)
        cap_facts[a_id]['overlaps'] = overlaps or (None if unboxed else [])
    # Video-level facts.
    lengths = sorted(sf['durationS'] for sid, sf in shot_facts.items() if by_shot[sid]['kind'] in SCREEN_KINDS + ('frame', 'clip'))
    median_shot = float(np.median(lengths)) if lengths else 0.0
    length = spec['length']
    pace = spec['pacing']['medianShotS']
    tail = spec['music'].get('tailS', 2.0)
    # Dead air only where the brief expects sound (a brief-less file or a silent fixture expects none).
    dead = [e - s for s, e in level['silentRuns'] or [] if s < duration - tail] if spec['music'].get('expectSound', True) else []
    must = spec.get('must', [])
    if 'onScreen' in edl:  # a timeline of clips: a picture counts for as long as it shows, whatever lies beside or over it
        covered = {name for name, runs in edl['onScreen'].items() if any(min(end, duration) - start >= 0.999 for start, end in runs)}
    else:
        covered = {s.get('surface') for s in shots if s['kind'] in SCREEN_KINDS and shot_facts[s['id']]['durationS'] >= 1.0}
    missing = [m for m in must if m not in covered]
    if missing and not edl.get('onScreen') and not any(s.get('surface') for s in shots):  # a film alone: its pictures have no names
        missing = None
        unobserved.append(f"Nothing says which picture of this film is which, so nobody looked for {', '.join(must)}.")
    families = [f.split(',')[0].strip().strip('"\'') for f in (dom or {}).get('families', [])]
    off_brand = [] if not brand_type else sorted({f for f in families if f.lower() != brand['font'].lower()}) if dom else None
    expected_frames = int(round(duration * fps))
    target_lufs = spec['music'].get('lufs')
    aspect_target = spec['aspect']['width'] / spec['aspect']['height']
    video = {'durationS': round(duration, 3), 'width': W, 'height': H, 'fps': round(fps, 3), 'frames': n, 'hasAudio': meta['hasAudio'],
             'aspectError': round(abs(W / H - aspect_target) / aspect_target, 4),
             'durationOutsideBrief': not (length['min'] <= duration <= length['max']),
             'medianShotS': round(median_shot, 3), 'pacingOutsideBrief': not (pace[0] <= median_shot <= pace[1]),
             'integratedLufs': level['integratedLufs'], 'truePeakDbtp': level['truePeakDbtp'],
             'clippedSamples': level['clippedSamples'], 'deadAirMaxS': None if pcm is None else round(max(dead), 2) if dead else 0.0,
             'tempoBpm': measured_beats['tempoBpm'], 'beatsMeasured': None if pcm is None else len(measured_beats['beatTimes']),
             'syncRequested': bool(spec['music'].get('sync')), 'missingMustInclude': missing,
             'fontFamiliesOffBrand': off_brand, 'speechSegments': len(stt['segments']) if stt.get('available') else None,
             'speechWords': sum(len(s['words']) for s in stt['segments']) if stt.get('available') else None, 'blackFramesTotal': int(black.sum()),
             'measuredCuts': len(measured_cuts), 'plannedCuts': len(planned),
             # A recording whose rate varies promises no number of pictures; a composition that was rendered does.
             'expectedFrames': expected_frames, 'frameCountOff': abs((meta['frames'] or n if even else n) - expected_frames) > 1 and (not even or bool(project)),
             'targetLufs': target_lufs, 'loudnessOff': None if pcm is None and target_lufs is not None else bool(target_lufs is not None and level['integratedLufs'] is not None
                                                             and meta['hasAudio'] and abs(level['integratedLufs'] - target_lufs) > 2.0),
             'freezeMinS': spec.get('freezeMinS', 1.5), 'speechAvailable': bool(stt.get('available', bool(stt.get('model'))))}
    from .laya_glance_image import OCR_IDENTITY
    observers = ['ffmpeg decode', *(['BS.1770', 'onset beats'] if meta['hasAudio'] and pcm is not None else []), *([stt['model']] if stt.get('available') else []),
                 *([f'local text reading ({OCR_IDENTITY})'] if any(sf.get('onScreenText') is not None for sf in shot_facts.values()) else []),
                 *(['headless Chrome caption boxes'] if dom else []), *(['LAYA glance'] if any(row.get('failed') is False for row in glances.values()) else [])]
    facts = {'meta': meta, 'video': video, 'shots': shot_facts, 'cuts': cut_facts, 'captions': cap_facts,
             'glance': glances, 'speech': stt, 'beats': measured_beats, 'level': {k: v for k, v in level.items() if k != 'silentRuns'},
             'silentRuns': level['silentRuns'], 'domFamilies': (dom or {}).get('families', []), 'observers': observers, 'unobserved': unobserved,
             'timing': {k: round(v, 2) for k, v in timing.items()}, 'analysisSeconds': round(time.perf_counter() - started, 2),
             'keyframes': [str(p) for p in keyframes if p]}
    facts = json.loads(json.dumps(facts))  # one representation, fresh or cached
    if not failed:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(facts), encoding='utf-8')
    return facts


# --------------------------------------------------------------------------- Scene

def scene_from(facts, edl, brief, *, engine=None, delivered=None):
    """The measured facts as a Scene. `engine` names the renderer only when this module made the file. `delivered` are the facts
    in which the finished film differs from this file: the C lines of a brief are about the finished film."""
    spec = brief['spec']
    broken, unsure = brief_checks(brief['checks'], {**facts['video'], **(delivered or {})})
    unobserved = [*facts['unobserved'], *unsure]
    nodes = [{'id': 'video', 'kind': 'video', 'attributes': {'brief': brief['name'], 'engine': engine},
              'measurements': {**facts['video'], 'brokenChecks': broken or (None if unsure else [])}, 'relations': {'shots': [s['id'] for s in edl['shots']]}}]
    by_shot = {s['id']: s for s in edl['shots']}
    for sid, sf in facts['shots'].items():
        shot = by_shot[sid]
        g = facts['glance'].get(sid) or {'trusted': [], 'advisory': []}
        nodes.append({'id': 'shot:' + sid, 'kind': 'shot',
                      'attributes': {'surface': shot.get('surface'), 'variant': shot.get('variant'), 'designedHold': bool(shot.get('hold')),
                                     'motion': bool(shot.get('motion')), 'sourceKind': shot['kind']},
                      'measurements': {**{k: v for k, v in sf.items() if k != 'ocrError'},
                                       'frozenOverLimit': sf['frozenRunMaxS'] > spec.get('freezeMinS', 1.5),
                                       'screenDefects': g['trusted'], 'screenAdvisory': g['advisory']},
                      'relations': {}})
    for cid, cf in facts['cuts'].items():
        incoming = by_shot.get(cid.split('>')[1], {})
        nodes.append({'id': 'cut:' + cid, 'kind': 'cut', 'attributes': {'syncRequested': bool(spec['music'].get('sync')),
                                                                     'transition': incoming.get('transitionIn', 'none')},
                      'measurements': cf, 'relations': {'between': cid.split('>')}})
    for cid, cf in facts['captions'].items():
        caption = next(c for c in edl['captions'] if c['id'] == cid)
        minimum = spec['captions']
        nodes.append({'id': 'caption:' + cid, 'kind': 'caption', 'attributes': {'text': caption['text']},
                      'measurements': {**cf, 'minHeightFrac': minimum.get('minHeightFrac', 0.035),
                                       'tooSmall': None if cf.get('heightFrac') is None else cf['heightFrac'] < minimum.get('minHeightFrac', 0.035),
                                       'lowContrast': None if cf.get('contrastRatio') is None else cf['contrastRatio'] < minimum.get('minContrast', 4.5),
                                       'tooBrief': cf['holdS'] < cf['minHoldS'], 'tooLong': cf['words'] > cf.get('maxWords', 99)},
                      'relations': {'shot': caption['shot']}})
    missing = facts['video']['missingMustInclude']
    return {'surface': 'video:' + brief['name'], 'nodes': nodes, 'truncated': bool(unobserved), 'unobserved': unobserved,
            'metrics': {'mustIncludeCoverage': None if missing is None else round(1 - len(missing) / max(len(spec.get('must', [])), 1), 4), 'captionCount': len(facts['captions']),
                        'shotCount': len(facts['shots']),
                        # Captions per capture shot: a fix may ripple-delete a shot with its caption,
                        # but may not shed captions to escape a caption finding.
                        'captionCoverage': round(len(facts['captions']) / max(sum(s['kind'] in SCREEN_KINDS for s in edl['shots']), 1), 4)},
            'provenance': {'engine': engine, 'observers': facts['observers'], 'renderSha256': facts.get('renderSha256'), 'briefSha256': brief['sha256']}}


def vocabulary():
    rules = [json.loads(line[14:]) for line in MANUAL.read_text(encoding='utf-8').splitlines() if line.startswith('-- @predicate ')]
    return [rule for rule in rules if rule.get('kind') != 'unusual' and rule.get('delegatedTo') != 'ears']


def load_edl(project):
    path = Path(project) / 'edl.json'
    if not path.is_file():
        raise ValueError(f'There is no cut in {project} yet. Draft one from a brief first.')
    edl = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(edl, dict) or edl.get('clips') is not None or not isinstance(edl.get('shots'), list):
        raise ValueError(f'{project} is not a cut that was drafted from a brief, so LAYA cannot render or improve it here. '
                         'Render it with its own tool (neyvia.video.render) and judge the finished film together with this folder.')
    return edl


def save_edl(project, edl):
    (Path(project) / 'edl.json').write_text(json.dumps(edl, indent=1), encoding='utf-8')


def _keyed(clip, prop, t):
    """The value of a keyframed property at a time of the film: the renderer's own until the first key, then from key to key."""
    keys = sorted((k['at'], k['value']) for k in clip.get('keyframes') or [] if k['property'] == prop)
    at = max(t - clip['start'], 0.0)
    if not keys or at < keys[0][0]:
        return 1.0 if prop in ('scale', 'opacity') else 0.0
    return float(np.interp(at, *zip(*keys)))


def _key_times(clip):
    """The times at which keyframes change how a picture shows. A movement is looked at in parts of half a second at most."""
    times = []
    for prop in ('scale', 'x', 'y', 'opacity'):
        keys = sorted((k['at'], k['value']) for k in clip.get('keyframes') or [] if k['property'] == prop)
        times += [at for at, _ in keys]
        for (a, was), (b, value) in zip(keys, keys[1:]):
            if was != value:
                times += np.linspace(a, b, int(np.ceil((b - a) / 0.5)) + 1).tolist()
    return [clip['start'] + at for at in times if 0 < at < clip['duration']]


def _size_of(clip, films):
    """((width, height), see-through parts) of a picture, or None. `films` keeps it: many moments and many clips show the same file."""
    from PIL import Image
    key = clip['kind'], clip['src']
    if key not in films:
        films[key] = None
        try:
            if clip['kind'] == 'image':
                with Image.open(clip['src']) as im:
                    clear = im.mode in ('RGBA', 'LA', 'PA') or 'transparency' in im.info
                    films[key] = im.size, np.asarray(im.convert('RGBA').getchannel('A').resize((64, 36), Image.BOX)) if clear else None
            else:
                meta = probe(clip['src'])
                films[key] = (meta['width'], meta['height']), None
        except Exception:  # noqa: BLE001 - moved, or of a kind that cannot be read here
            pass
    return films[key]


def _place(clip_edl, clip, films, t):
    """(where a picture of a timeline shows at a time, where it hides what lies below it), as the parts of a frame of 64x36 parts.
    A picture that cannot be opened is taken to fill its place."""
    from .video_hyperframes import DEFAULT_STYLE, layout_box
    width, height, full = clip_edl['width'], clip_edl['height'], np.ones((36, 64), bool)
    if clip['kind'] == 'text':
        return full, ~full
    left, top, w, h = 0.0, 0.0, float(width), float(height)  # the renderer fits a video into the whole frame
    if clip['kind'] == 'image':
        left, top, w, h = layout_box({**clip_edl, 'style': {**DEFAULT_STYLE, **(clip_edl.get('style') or {})}}, clip)
    known = _size_of(clip, films)
    size, alpha = known or ((w, h), None)
    scale = (max if clip.get('fit') == 'cover' else min)(w / size[0], h / size[1])
    if known and clip['kind'] == 'image':
        scale *= float(clip.get('scale', 1.0))
    scale *= abs(_keyed(clip, 'scale', t))
    opacity = _keyed(clip, 'opacity', t)
    left, top = left + (w - size[0] * scale) / 2 + _keyed(clip, 'x', t), top + (h - size[1] * scale) / 2 + _keyed(clip, 'y', t)
    w, h = size[0] * scale, size[1] * scale
    if opacity < 0.05 or min(w, h) < 1 or left >= width or top >= height or left + w <= 0 or top + h <= 0:
        return ~full, ~full
    x, y = ((np.arange(64) + 0.5) * width / 64 - left) / w, ((np.arange(36) + 0.5) * height / 36 - top) / h
    if not ((x >= 0) & (x < 1)).any():  # narrower than a part of the frame
        x = np.where(np.arange(64) == np.abs(x - 0.5).argmin(), 0.5, -1)
    if not ((y >= 0) & (y < 1)).any():
        y = np.where(np.arange(36) == np.abs(y - 0.5).argmin(), 0.5, -1)
    shows = np.outer((y >= 0) & (y < 1), (x >= 0) & (x < 1))
    hides = shows
    if alpha is not None:
        there = alpha[np.ix_((np.clip(y, 0, 0.999) * 36).astype(int), (np.clip(x, 0, 0.999) * 64).astype(int))]
        shows, hides = shows & (there > 8), shows & (there > 247)
    return shows, hides if opacity > 0.95 else ~full


def _showing(clips, places):
    """The clips a viewer sees, from the lowest to the highest, each with its parts of the frame. One that is hidden for four fifths is not seen."""
    seen, covered = [], np.zeros((36, 64), bool)
    for clip in reversed(clips):
        shows, hides = places[clip['id']]
        visible = shows & ~covered
        if shows.any() and visible.sum() >= 0.2 * shows.sum():
            seen.append((clip, visible))
        covered = covered | hides
    return seen[::-1]


def _goes_on(first, second):
    """The second half of a split: the same picture, or the same film from where the first half stopped."""
    return (second.get('src') and second['src'] == first.get('src') and second['id'].startswith(first['id'])
            and (second['kind'] != 'video' or abs(second.get('mediaStart', 0) - first.get('mediaStart', 0) - second['start'] + first['start']) < 0.05))


def _cut_view_of_clips(clip_edl, project):
    """track/laya-video's free-form EDL (neyvia.video.edl.v1, edited by neyvia.video.*) seen as a cut.
    A shot lasts as long as the same large pictures show; which show follows from their place, their size and what lies above
    them. The change between two shots is a cut when most of what was on screen makes way for something else. A picture that is
    only laid over the others, or taken away from them, is an 'overlay'; a small one (a logo) starts no shot. Every picture is
    looked at in the shot in which it comes on. Images are captures, videos clips, and a title is a card while no large picture
    shows. A picture that keyframes fade, move or resize counts, part by part, as it stands in the middle of each part; its shot
    starts when it begins to show, and the change is a cut only if the screen changes at once. Caption clips are captions
    (caption DOM ids 'ct-<id>' inside the timed row 'c-<id>'). Planned intent only: every fact is still measured from the rendered file."""
    order = sorted((c for c in clip_edl['clips'] if c['kind'] in ('image', 'video', 'text')), key=lambda c: (c['track'], c['start']))
    pictures, titles = [c for c in order if c['kind'] != 'text'], [c for c in order if c['kind'] == 'text']
    films = {}
    still = {c['id']: _place(clip_edl, c, films, c['start']) for c in order if not c.get('keyframes') or c['kind'] == 'text'}
    ends = lambda c: c['start'] + c['duration']
    on = lambda clips, t: [c for c in clips if c['start'] <= t + 1e-3 and ends(c) > t + 1e-3]
    share = lambda rows: np.logical_or.reduce([visible for _, visible in rows]).sum() if rows else 0
    known = lambda c, rows: any(c is other or _goes_on(other, c) or _goes_on(c, other) for other, _ in rows)

    def seen(t, at):
        """(the pictures that show, the large ones) of the clips that are on at `t`, as they stand at `at`"""
        clips = on(pictures, t)
        now = _showing(clips, {c['id']: still.get(c['id']) or _place(clip_edl, c, films, at) for c in clips})
        large = [row for row in now if row[1].mean() >= 0.1]
        if not large and on(titles, t):
            large = [(c, still[c['id']][0]) for c in on(titles, t)[-1:]]
        return now, large or now

    def turned(old, new):
        """(the large pictures that came, those that went). A picture that keyframes made large has come, though it was there."""
        came = [row for row in new[1] if not known(row[0], old[1] if row[0]['id'] not in still and row[1].mean() >= 0.1 else [*old[0], *old[1]])]
        return came, [row for row in old[1] if not known(row[0], [*new[0], *new[1]])]

    shots, on_screen, looked = [], {}, set()
    before, large_before = [], []
    edges = sorted({moment for c in order for moment in (c['start'], ends(c))})
    moments = list(edges)
    for moment in sorted({moment for c in pictures for moment in _key_times(c)}):
        at = bisect.bisect(moments, moment)
        if at and moment - moments[at - 1] > 2e-3 and (at == len(moments) or moments[at] - moment > 2e-3):
            moments.insert(at, moment)
    for t, until in zip(moments, moments[1:]):
        now, large = seen(t, (t + until) / 2)
        if not large:
            continue
        for tag, clip in ((tag, c) for c, _ in now for tag in c.get('tags') or ()):
            runs = on_screen.setdefault(tag, [])
            if runs and runs[-1][1] > t - 1e-3:
                runs[-1][1] = max(runs[-1][1], until)
            else:
                runs.append([t, until])
        came, gone = turned((before, large_before), (now, large))
        new = [c for c, _ in now if c['id'] not in looked and not known(c, before)]
        last, first = seen(t - 2e-3, t - 1e-3), seen(t, t)  # what the change at this very moment is, without the movement before and after it
        at_once = turned(last, first)
        # Below a picture that has just come fully into place, or beside one that has just moved out, no new shot begins.
        settled = shots and gone and not came and not any(at_once) and any(c['id'] == shots[-1]['clip'] for c, _ in large)
        changed = not shots or bool(came or gone) and not settled
        starts = [c for c, _ in came if c['start'] > t - 1e-3]
        if changed and shots and not starts and edges[bisect.bisect(edges, t + 1e-6)] - t < 0.25:  # a glimpse of what lies below, between two pictures
            continue
        if changed:
            c = (starts or [c for c, _ in came] or [c for c, _ in large])[-1]
            fades = [edge for edge in [*(c.get('transitionIn') for c in starts), *(old.get('transitionOut') for old, _ in gone if abs(ends(old) - t) < 1e-3)]
                     if edge and edge.get('kind', 'none') != 'none' and edge.get('seconds', 0) > 0]
            replaced = not shots or (at_once[0] and share(at_once[0]) >= 0.5 * share([*first[0], *first[1]])
                                     and share(at_once[1]) >= 0.5 * share([*last[0], *last[1]]))
            again = sum(shot['clip'] == c['id'] for shot in shots)
            shots.append({'id': c['id'] + (f'_{again + 1}' if again else ''), 'clip': c['id'], 'kind': {'image': 'capture', 'video': 'clip', 'text': 'card'}[c['kind']],
                          'start': t, 'duration': round(ends(c) - t, 4), 'surface': (c.get('tags') or [None])[0], 'variant': c.get('intent'),
                          'motion': bool(c.get('keyframes')) or None, 'hold': bool(c.get('hold')),
                          'transitionIn': fades[0]['kind'] if fades else 'none' if replaced else 'overlay', 'src': c.get('src'), 'clips': []})
            if c['kind'] != 'text' and c not in new:
                new = [row for row, _ in now if row is c or row in new]
        shot = shots[-1]
        shot['clips'] += [(c, any(c is row for row, _ in large)) for c in new]
        looked |= {c['id'] for c in new}
        before, large_before = now, large
    for shot in shots:
        layers = shot.pop('clips')
        if len(layers) > 1 or layers and shot['kind'] == 'card':  # a logo is no screen: that it is plain says nothing
            shot.update(kind='layout', layers=[{'src': p['src'], 'kind': p['kind'], 'auditAt': round(p.get('mediaStart', 0) + p['duration'] / 2, 3),
                                                **({} if large else {'ui': False})} for p, large in layers])
        elif shot['kind'] == 'capture':
            shot['capture'] = shot['src']
    captions = []
    for c in sorted((c for c in clip_edl['clips'] if c['kind'] == 'caption'), key=lambda c: c['start']):
        owner = max((s for s in shots if s['start'] <= c['start'] + 1e-3), key=lambda s: s['start'], default=shots[0] if shots else None)
        if owner is None:
            continue
        captions.append({'id': c['id'], 'shot': owner['id'], 'text': c['text'], 'start': c['start'], 'duration': c['duration']})
    return {'schema': 'neyvia.video.cut.view', 'shots': shots, 'captions': captions, 'domPrefix': 'ct-', 'onScreen': on_screen,
            'size': {'width': clip_edl['width'], 'height': clip_edl['height']}}


def _cut_view_of_file(mp4, meta):
    """A file with no project: shots are the measured scene cuts, each judged on its rendered keyframe."""
    gray = decode_gray(mp4, kind=np.uint8, **({'rate': meta['steadyFps']} if meta.get('steadyFps') else {}))
    n = len(gray)
    fps = meta['fps'] or 30
    cuts = [0] + [cut for cut, _, _ in _shot_changes(_frame_levels(gray)[0], fps, gray)]
    shots = [{'id': f'seg{j + 1:02d}', 'kind': 'frame', 'start': round(a / fps, 4),
              'duration': round(((cuts[j + 1] if j + 1 < len(cuts) else n) - a) / fps, 4), 'surface': None, 'motion': None}
             for j, a in enumerate(cuts)]
    return {'schema': 'neyvia.video.cut.view', 'shots': shots, 'captions': [], 'size': {'width': meta['width'], 'height': meta['height']}}


def observe_file(source):
    """source = {video, project?, brief?, fast?, root?}: judge a rendered file with the same observers.
    What the person labelled for LAYA Glance in the workspace `root` counts for the screens of the film.
    The project (either EDL schema) only supplies node ids, planned shot windows and caption DOM."""
    mp4 = Path(source['video'])
    meta = probe(mp4)
    project = Path(source['project']) if source.get('project') else None
    edl_file = project / 'edl.json' if project else None
    dom_project = None
    if edl_file and edl_file.is_file():
        raw = json.loads(edl_file.read_text(encoding='utf-8'))
        if raw.get('clips') is None:  # the preview and the master have a page each: the one of the film's own size is its page
            pages = {build: page_size(build) for build in (project / 'build-master', project / 'build-preview')}
            pages = {build: size for build, size in pages.items() if size}
            dom_project = next((build for build, size in pages.items() if size == (meta['width'], meta['height'])), next(iter(pages), None))
            if dom_project and (dom_project / 'edl.json').is_file():  # the cut the page was made from: the project's own may have been edited since
                raw = load_edl(dom_project)
        if raw.get('clips') is not None:
            edl = _cut_view_of_clips(raw, project)
            dom_project = project if (project / 'index.html').is_file() else None
        else:
            edl = raw
        brief = brief_from(source.get('brief') or raw.get('brief'), meta)
    else:
        edl = _cut_view_of_file(mp4, meta)
        brief = brief_from(source.get('brief'), meta)
    edl.setdefault('size', {'width': meta['width'], 'height': meta['height']})
    brief['root'] = source.get('root')
    facts = analyse(mp4, edl, brief, dom_project, fast=bool(source.get('fast')), speech_off=source.get('speech') == 'off')
    facts['renderSha256'] = sha_file(mp4)
    source['_latest'] = {'mp4': str(mp4), 'facts': facts}
    scene = scene_from(facts, edl, brief)
    if source.get("manifestPath"):
        scene["manifestPath"] = source["manifestPath"]
    return scene


def _engine():
    """The renderer and its installed version."""
    package = Path(tools()['hyperframes']).parents[1] / 'package.json'
    version = json.loads(package.read_text(encoding='utf-8')).get('version') if package.is_file() else None
    return ' '.join(['hyperframes', *([version] if version else []), 'headless'])


def observe(source):
    """source = {project, quality:'preview'|'master', root?}; the EDL in project/edl.json is the editable state.
    A source with 'video' judges that rendered file instead (observe_file)."""
    if source.get('video'):
        return observe_file(source)
    with _LOCK:
        need('ffmpeg', 'ffprobe', 'node', 'hyperframes', 'gsap', 'font', 'headless')  # say everything that is missing at once, before minutes of work
        project = Path(source['project'])
        edl = load_edl(project)
        brief = {**read_brief(edl['brief']), 'root': source.get('root')}
        mode = MASTER if source.get('quality') == 'master' else PREVIEW
        build = project / ('build-' + source.get('quality', 'preview'))
        compile_project(edl, build, scale=mode['scale'], fps=mode['fps'])
        mp4, info = render(build, fps=mode['fps'], quality=mode['quality'], workers=source.get('workers', 4))
        facts = analyse(mp4, edl, brief, build)
        facts['renderSha256'] = sha_file(mp4)
        source.setdefault('_renders', []).append({'mp4': str(mp4), **info, 'analysisSeconds': facts['analysisSeconds']})
        source['_latest'] = {'mp4': str(mp4), 'facts': facts}
        width, height = _film_size(edl)  # the preview is a third of the size at 12 pictures a second; the master is what is asked for
        delivered = None if mode is MASTER else {'width': width, 'height': height, 'fps': MASTER['fps'], 'frames': None, 'expectedFrames': None}
        return scene_from(facts, edl, brief, engine=_engine(), delivered=delivered)


# --------------------------------------------------------------------------- fixes (each edits only edl.json)

def _beat(edl):
    return 60.0 / edl['music']['bpm']


def _relayout(edl):
    t = 0.0
    for shot in sorted(edl['shots'], key=lambda s: s['start']):
        shot['start'] = round(t, 4)
        t += shot['duration']
    edl['music']['coverS'] = round(max(edl['music'].get('coverS', 0), 0), 4)


def fix_snap_cuts(edl, finding, brief):
    beat = _beat(edl)
    for shot in edl['shots']:
        beats = max(2, round(shot['duration'] / beat))
        shot['duration'] = round(beats * beat, 4)
    _relayout(edl)
    edl['music']['coverS'] = total_seconds(edl)
    _fit_captions(edl)


def _fit_captions(edl):
    shots = {s['id']: s for s in edl['shots']}
    for c in edl['captions']:
        s = shots[c['shot']]
        c['duration'] = round(max(0.5, min(c['duration'], s['duration'] - c['offset'] - 0.05)), 4)


def fix_add_motion(edl, finding, brief):
    for shot in edl['shots']:
        if shot['kind'] in SCREEN_KINDS and not shot.get('motion') and not shot.get('hold'):
            shot['motion'] = {'kind': 'push', 'from': 1.0, 'to': 1.07 if shot['kind'] == 'capture' else 1.04}


def fix_card_motion(edl, finding, brief):
    for shot in edl['shots']:
        if shot['kind'] == 'card':
            shot['hold'] = True


def _clean_captures(rows, brief):
    """The captures in which nothing was found, and whether any other was only doubted or could not be read."""
    flags = [(row, capture_flags(row['path'], brief)) for row in rows]
    return [row for row, found in flags if found == []], any(found is None for _, found in flags)


def _swap_one(edl, shot, brief):
    """Replace one shot's capture with a clean capture of its surface, else of a brief alternate.
    True: swapped. False: every candidate is known to be faulty. None: one could not be fully looked at."""
    used = {s.get('capture') for s in edl['shots']}
    library = library_for(brief)
    usable = lambda rows: sorted([r for r in rows if r['path'] not in used and not r['variant'].endswith('phone')],
                                 key=lambda r: (r['variant'] != shot.get('variant'), r['variant'] != 'full', r['path']))
    unknown = False
    for surface in [shot['surface'], *brief['spec'].get('alternates', {}).get(shot['surface'], [])]:
        clean, unsure = _clean_captures(usable(_of_surface(library, surface)), brief)
        if clean:
            shot.update(capture=clean[0]['path'], surface=surface, variant=clean[0]['variant'])
            return True
        unknown = unknown or unsure
    return None if unknown else False


def fix_swap_capture(edl, finding, brief):
    """House rule: every shot whose source capture LAYA flags or doubts (or shows banned text) gets a clean
    capture of the same surface, else of a brief alternate. A shot nobody could fully look at, or whose
    replacements could not be, is left as found, and only a known fault may delete a shot."""
    swapped, dropped = [], []
    must = set(brief['spec'].get('must', []))
    for shot in sorted(edl['shots'], key=lambda s: s['start']):
        if shot['kind'] != 'capture':
            continue
        flags = capture_flags(shot['capture'], brief)
        if not flags and not glance_capture(shot['capture'], brief.get('root'))['advisory']:
            continue
        done = _swap_one(edl, shot, brief)
        if done:
            swapped.append(shot['id'])
        elif done is False and flags and shot.get('surface') not in must:
            # No clean capture and the brief does not require this surface: ripple-delete the shot.
            dropped.append(shot['id'])
    if dropped:
        edl['shots'] = [s for s in edl['shots'] if s['id'] not in dropped]
        edl['captions'] = [c for c in edl['captions'] if c['shot'] not in dropped]
        _relayout(edl)
        edl['music']['coverS'] = total_seconds(edl)
    if swapped or dropped:  # with neither, the re-observed cut is unchanged and the core reverts the step
        edl.setdefault('notes', []).append({'fix': 'edl.swap_capture', 'swapped': swapped, 'dropped': dropped, **({
            'look': 'LAYA found nothing wrong in the new pictures, but a picture does not prove a screen fine: look at them.'} if swapped else {})})


def fix_separate(edl, finding, brief):
    a, b = finding['node'].split(':', 1)[1].split('>')
    order = sorted(edl['shots'], key=lambda s: s['start'])
    ids = [s['id'] for s in order]
    j = ids.index(b)
    if j + 1 < len(order) and order[j + 1]['kind'] in SCREEN_KINDS:
        order[j], order[j + 1] = order[j + 1], order[j]
    else:
        fix_swap_capture(edl, {'node': 'shot:' + b}, brief)
        return
    t = 0.0
    for s in order:
        s['start'] = round(t, 4)
        t += s['duration']


def fix_close_gap(edl, finding, brief):
    _relayout(edl)


def fix_retime(edl, finding, brief):
    spec = brief['spec']
    beat = _beat(edl)
    caps = [s for s in edl['shots'] if s['kind'] in SCREEN_KINDS]
    fixed = sum(s['duration'] for s in edl['shots'] if s['kind'] not in SCREEN_KINDS)
    target = spec['length'].get('target', (spec['length']['min'] + spec['length']['max']) / 2)
    lo, hi = spec['pacing']['medianShotS']
    per = min(max((target - fixed) / max(len(caps), 1), lo), hi)
    for s in caps:
        s['duration'] = round(max(2, round(per / beat)) * beat, 4)
    _relayout(edl)
    edl['music']['coverS'] = total_seconds(edl)
    _fit_captions(edl)


def fix_insert_shot(edl, finding, brief):
    missing = finding['evidence'].get('measurements.missingMustInclude') or []
    beat = _beat(edl)
    end = [s for s in edl['shots'] if s['kind'] == 'card']
    for surface in missing:
        row = next((r for r in _of_surface([*edl['library'], *library_for(brief)], surface) if Path(r['path']).is_file()), None)
        if not row:
            continue
        sid = 'm-' + re.sub(r'[^\w-]+', '-', surface)
        insert_at = min((s['start'] for s in end), default=total_seconds(edl))
        for s in edl['shots']:
            if s['start'] >= insert_at:
                s['start'] = round(s['start'] + 4 * beat, 4)
        edl['shots'].append({'id': sid, 'kind': 'capture', 'capture': row['path'], 'surface': surface, 'variant': row['variant'],
                             'start': round(insert_at, 4), 'duration': round(4 * beat, 4),
                             'motion': {'kind': 'push', 'from': 1.0, 'to': 1.07}, 'focus': [0.5, 0.45]})
        # The brief's own line for this surface comes back with it, in the cut's caption style.
        line = next((b.get('caption') for b in brief['spec'].get('story', []) if b.get('surface') == surface and b.get('caption')), None)
        if line and edl['captions']:
            style = {k: v for k, v in edl['captions'][0].items() if k not in {'id', 'shot', 'text', 'offset', 'duration'}}
            edl['captions'].append({**style, 'id': 'c-' + sid[2:], 'shot': sid, 'text': line, 'offset': 0.25,
                                    'duration': round(4 * beat - 0.4, 4)})
    edl['music']['coverS'] = total_seconds(edl)


def fix_normalize(edl, finding, brief):
    ev = finding['evidence']
    target = brief['spec']['music'].get('lufs', -14)
    lufs, peak = ev.get('measurements.integratedLufs'), ev.get('measurements.truePeakDbtp')
    gain = edl['music'].get('gainDb', 0.0)
    delta = min(target - lufs if lufs is not None else -6.0, -1.5 - peak if peak is not None else -6.0)
    edl['music']['gainDb'] = round(gain + delta, 2)


def fix_extend_bed(edl, finding, brief):
    edl['music']['coverS'] = total_seconds(edl)


def fix_move_into_safe(edl, finding, brief):
    safe = brief['spec']['captions'].get('safe', 0.9)
    H = _design_height(edl)
    for c in edl['captions']:
        margin_y = H * (1 - safe) / 2 + 24
        margin_x = DESIGN_W * (1 - safe) / 2 + 24
        c['bottom'] = max(c.get('bottom', 0), round(margin_y))
        c['x'] = max(c['x'], round(margin_x))
        c.pop('top', None)


def fix_restyle(edl, finding, brief):
    minimum = brief['spec']['captions'].get('minHeightFrac', 0.035)
    size = int(np.ceil(minimum * _design_height(edl) / 1.25 * 1.12))
    ink = brief['spec']['brand']['ink']
    for c in edl['captions']:
        c['size'] = max(c['size'], size)
        c['scrim'] = True
        # Legible on the dark scrim: a caption darker than the brand ink takes the ink.
        if _lum(_hex(c['color'])) < _lum(_hex(ink)) * 0.5:
            c['color'] = ink


def fix_restack(edl, finding, brief):
    cid = finding['node'].split(':', 1)[1]
    c = next(x for x in edl['captions'] if x['id'] == cid)
    others = finding['evidence'].get('measurements.overlaps') or []
    for other in edl['captions']:
        if other['id'] in others and other['id'] > cid:
            other['bottom'] = other.get('bottom', 40) + round(other['size'] * 1.6 + 24)


def fix_extend_caption(edl, finding, brief):
    shots = {s['id']: s for s in edl['shots']}
    for c in edl['captions']:
        need = 0.6 + 0.1 * len(c['text'].split())
        s = shots[c['shot']]
        room = s['duration'] - c['offset'] - 0.05
        if c['duration'] < need:
            c['duration'] = round(min(need + 0.2, room), 4)
            if c['duration'] < need:
                c['offset'] = round(max(0.05, s['duration'] - need - 0.1), 4)
                c['duration'] = round(need + 0.05, 4)


def fix_brand(edl, finding, brief):
    brand = brief['spec']['brand']
    edl['brand'] = brand
    for c in edl['captions']:
        c['font'] = brand['font']
        c['color'] = brand['ink']


def fix_aspect(edl, finding, brief):
    aspect = brief['spec']['aspect']
    edl['size'] = {'width': aspect['width'], 'height': aspect['height']}


FIXES = {'edl.snap_cuts': fix_snap_cuts, 'edl.add_motion': fix_add_motion, 'edl.swap_capture': fix_swap_capture,
         'edl.separate': fix_separate, 'edl.close_gap': fix_close_gap, 'edl.retime': fix_retime,
         'edl.insert_shot': fix_insert_shot, 'audio.normalize': fix_normalize, 'audio.extend_bed': fix_extend_bed,
         'caption.move_into_safe': fix_move_into_safe, 'caption.restyle': fix_restyle, 'caption.restack': fix_restack,
         'caption.extend': fix_extend_caption, 'brand.apply_tokens': fix_brand, 'render.set_aspect': fix_aspect,
         'edl.hold_card': fix_card_motion}


def apply_fix(source, finding):
    project = Path(source['project'])
    edl = load_edl(project)
    brief = {**read_brief(edl['brief']), 'root': source.get('root')}
    told = len(edl.get('notes', []))
    FIXES[finding['fix']['action']](edl, finding, brief)
    save_edl(project, edl)
    source.setdefault('_fixes', []).append({'action': finding['fix']['action'], 'node': finding['node']})
    changed = {key: [sid for note in edl.get('notes', [])[told:] for sid in note.get(key, [])] for key in ('swapped', 'dropped')}
    return {'action': finding['fix']['action'], 'node': finding['node'], **{key: ids for key, ids in changed.items() if ids}}


def checkpoint(source):
    return (Path(source['project']) / 'edl.json').read_bytes()


def restore(source, snapshot):
    path = Path(source['project']) / 'edl.json'
    path.write_bytes(snapshot)
    if path.read_bytes() != snapshot:
        raise RuntimeError('EDL restore did not reproduce the checkpoint')


def episode_input(scene):
    """Frozen representation for episodes: the measured facts per node kind, no ids or paths."""
    rows = []
    for n in scene['nodes']:
        m = {k: v for k, v in n.get('measurements', {}).items() if isinstance(v, (int, float, bool))}
        rows.append({'kind': n['kind'], 'measurements': m})
    return 'scene:video', {'nodes': rows}


def make_adapter():
    from .scene_core import Adapter
    return Adapter(transcribe=observe, vocabulary=vocabulary, fixes={k: apply_fix for k in FIXES},
                   checkpoint=checkpoint, restore=restore, episode_input=episode_input)


# --------------------------------------------------------------------------- the improve loop

GUARDS = {'mustIncludeCoverage': 'min', 'captionCoverage': 'min'}


def improve_cut(project, root, state, *, workspace=None, save=lambda state: None, max_rounds=24, max_seconds=300, only=None, log=print):
    """Rounds of scene_core.improve (one named EDL fix, kept only on a strict finding reduction with no
    guarded metric regression, else edl.json and the re-observed Scene are restored exactly) until no
    fix applies. A round over the core's time budget is retried once from the render cache; an action
    that fails twice is retired for this cut. state['rounds'] records every round with its receipt; the answer holds the
    rounds and failures of this call, and `max_rounds` counts only those. `only` names the fixes that may be tried.
    `root` is where the rounds are kept; `workspace` is the person's folder, whose labelled pictures count for the screens."""
    from . import scene_core
    project = Path(project)
    # A rejected action is retired only for the cut it failed on (keyed by the EDL's hash): once another
    # fix is kept, the cut has changed and the action may be tried again. Retiring it for the whole run
    # left v3 at 27.5 s (under the brief's 30 s) because edl.retime had failed on the 36-finding draft.
    raw = state.get('excluded', {})
    excluded = raw if isinstance(raw, dict) else {a: 'legacy' for a in raw}
    edl_sha = lambda: hashlib.sha256((project / 'edl.json').read_bytes()).hexdigest()
    look = {'project': str(project), 'root': str(workspace or root)}
    rounds, failures = state.setdefault('rounds', []), state.setdefault('failures', [])
    before, failed, unobserved = len(rounds), len(failures), []
    while len(rounds) - before < max_rounds:
        source = dict(look)
        scene = scene_core.transcribe('video', source)
        unobserved = scene.get('unobserved', [])
        verdict = scene_core.judge(scene, record=False)
        current = edl_sha()
        allowed = sorted({f['fix']['action'] for f in verdict['findings']} - {a for a, sha in excluded.items() if sha == current} - {'review'})
        allowed = [action for action in allowed if not only or action in only]
        if not allowed:
            break
        started = time.perf_counter()
        before_bytes = (project / 'edl.json').read_bytes()
        source = dict(look)
        try:
            result = scene_core.improve('video', source, {'max_steps': 1, 'max_seconds': max_seconds, 'allowed_fixes': allowed,
                                                          'guards': GUARDS}, root=root)
        except Exception as exc:  # the core restored edl.json before re-raising; record and retry once
            failures.append({'error': type(exc).__name__ + ': ' + str(exc)[:300], 'edlRestoredExact': (project / 'edl.json').read_bytes() == before_bytes,
                             'seconds': round(time.perf_counter() - started, 1)})
            save(state)
            log('round failed', failures[-1])
            if len(failures) - failed > 3:
                break
            continue
        seconds = time.perf_counter() - started
        if not result['steps']:
            break
        step = result['steps'][0]
        row = {'round': len(rounds) + 1, 'action': step['finding']['fix']['action'], 'predicate': step['finding']['predicate'],
               'node': step['finding']['node'], 'status': step['status'], 'seconds': round(seconds, 1),
               'findingsBefore': len(verdict['findings']), 'findingsAfter': len(result['verdict']['findings']),
               'sceneBefore': step.get('before'), 'sceneAfter': step.get('after'),
               'renders': source.get('_renders', []), 'receipt': result['receipt'], 'analysis': ANALYSIS_VERSION}
        if step['status'] == 'kept':  # a shot that got another picture, or was taken out, is named
            row.update({key: ids for key, ids in (step.get('fix') or {}).items() if key in ('swapped', 'dropped')})
        if step['status'] != 'kept':
            # The core already re-observed the restored cut and compared its Scene sha256 with the one
            # before the fix (it raises otherwise); the EDL bytes are checked here as well.
            row['edlRestoredExact'] = (project / 'edl.json').read_bytes() == before_bytes
            row['sceneRestoredExact'] = step['status'] == 'reverted'
            retried = state.setdefault('retried', [])
            key = row['action'] + '@' + current
            if seconds > max_seconds and key not in retried:
                retried.append(key)
                row['retry'] = 'over budget; one retry with the cached render'
            else:
                excluded[row['action']] = current
        rounds.append(row)
        state['excluded'] = excluded
        save(state)
        log('round', row['round'], row['action'], row['status'], row['findingsBefore'], '->', row['findingsAfter'], row['seconds'], 's')
    return {**state, 'rounds': rounds[before:], 'failures': failures[failed:], 'unobserved': unobserved}


def contact_sheet(video, out, *, count=24, cols=6, width=320, label=''):
    """Evenly spaced decoded frames of a video in one PNG (track/laya-video's sheet, on this toolchain)."""
    from PIL import Image, ImageDraw
    meta = probe(video)
    times = [meta['durationS'] * (i + 0.5) / count for i in range(count)]
    frames = frames_at(video, times, analysis_cache.get() / 'sheets' / sha_file(video)[:16])
    height = int(round(width * meta['height'] / meta['width']))
    rows = (count + cols - 1) // cols
    sheet = Image.new('RGB', (cols * width, rows * (height + 18)), (10, 15, 12))
    draw = ImageDraw.Draw(sheet)
    for i, (t, png) in enumerate(zip(times, frames)):
        with Image.open(png) as im:
            sheet.paste(im.convert('RGB').resize((width, height)), ((i % cols) * width, (i // cols) * (height + 18)))
        draw.text(((i % cols) * width + 4, (i // cols) * (height + 18) + height + 2), f'{t:.2f}s {label}', fill=(200, 210, 200))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return str(out)


# --------------------------------------------------------------------------- taste (plan 28 Build 4)

def vote(root, scene_a, scene_b, winner, *, user, reason, source):
    """A/B vote on two cuts -> two personal episodes (winner 'preferred', loser 'not-preferred').

    Personal labels need a user (plan 21). The episode input is the measured cut facts,
    so the next similar edit retrieves the preference locally."""
    if winner not in ('a', 'b') or not user:
        raise ValueError('A vote needs winner a|b and the voting user')
    from .scene_core import episode
    out = []
    for side, scene in (('a', scene_a), ('b', scene_b)):
        label = 'preferred' if side == winner else 'not-preferred'
        out.append(episode(root, scene, label, reason, f'{source}:{side}', user=user, layer='personal'))
    return out
