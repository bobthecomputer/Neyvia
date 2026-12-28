"""LAYA judges what the Craft apps make: one Scene v1 domain per output type.

document (.docx, .pdf), slides (.pptx), vector (.svg), image (.png/.jpg: icons, textures, sprite sheets,
developed photos, exported frames), audio (.wav/.mp3/...), sheet (.xlsx), drawing (.dxf), design (.figcraft) and film (.mp4: LAYA's video
contracts plus the title window and cuts measured frame by frame against the cut list). Every fact comes from Neyvia's own readers
(craft_apps.observe: OOXML, pypdf, SVG geometry, ffmpeg EBU R128, PIL), never from the app that wrote the
file. Documents and slides are also judged from a render: each page or slide is rendered and LAYA Glance
reads it (OCR plus measured pixel defects), so a title that is in the XML but not on the page is caught.

A brief turns goals into facts: {"slides": 4, "titles": {"3": "Details"}} or {"lufs": -16, "durationS": 12}.
Each unmet goal is a line in measurements.briefMisses and fires the off-brief predicate, so "slide 3 is
titled X" is a judged goal, not an existence check. GOALS lists what a brief may ask; any other name is refused,
because a goal nobody checks would count as met. Predicates live in manuals/cl/laya-craft.cl.

What could not be looked at is said, never guessed: a missing renderer, a text reader that failed or a glance
that may not be trusted leaves the fact unknown (None), and judge_file answers None instead of a pass or a fault.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import math
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

REPO = Path(__file__).resolve().parents[2]
MANUAL = REPO / 'manuals/cl/laya-craft.cl'
SUFFIXES = {
    'document': {'.docx', '.pdf'},
    'slides': {'.pptx'},
    'vector': {'.svg'},
    'image': {'.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp'},
    'audio': {'.wav', '.mp3', '.flac', '.aif', '.aiff', '.m4a', '.aac', '.ogg'},
    'sheet': {'.xlsx'},
    'drawing': {'.dxf'},
    'design': {'.figcraft'},
    'film': {'.mp4', '.mov', '.webm', '.mkv'},
}
DOMAINS = tuple(SUFFIXES)
MAX_RENDERS = 12
PDF_INFO = ('Title', 'Author', 'Subject', 'Producer')  # the properties craft_apps.pdf_facts reads


class JudgeError(ValueError):
    pass


def domain_of(path):
    ext = Path(path).suffix.lower()
    for domain, suffixes in SUFFIXES.items():
        if ext in suffixes:
            return domain
    raise JudgeError(f'LAYA has no Craft judge for {ext or "this file"} (documents, slides, vector, image, audio, sheet, drawing, design, film)')


def _file(source):
    raw = source.get('path') or source.get('file')
    if not raw:
        raise JudgeError('Name the file to judge (source.path)')
    path = Path(raw)
    if not path.is_absolute():
        path = Path(source.get('root') or REPO) / path
    if not path.is_file():
        raise JudgeError(f'No such file: {path}')
    return path.resolve()


_SIGNS = str.maketrans({'\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u2010': '-', '\u2013': '-', '\u2014': '-', '\u00ad': None, '\u200b': None})


def _plain(text):
    """Text as it is compared: a curly quote, a ligature or a no-break space says the same as its typed form."""
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', '' if text is None else str(text)).translate(_SIGNS)).strip().casefold()


def _bare(text):
    return _plain(text).replace(' ', '')


def _same(a, b):
    return _plain(a) == _plain(b)


def _same_line(a, b):
    """One heading or cell: a line break inside it comes without a space from the shared reader."""
    return _bare(a) == _bare(b)


def _has(text, want):
    return _plain(want) in _plain(text)


_EACH = re.compile('[\u3005\u3007\u3040-\u30fa\u30fc-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff]')  # Chinese and Japanese: Word counts each letter
_EACH_SIGN = re.compile('[\u3000-\u303f\u30fb\uff01-\uff0f\uff1a-\uff20\uff5b-\uff65]')  # their stops and brackets, which stand without spaces
_RUN_ON = re.compile('[\u0e01-\u0eff\u1000-\u109f\u1780-\u17ff]')  # Thai, Lao, Burmese, Khmer: where a word ends is not written


def _words(text):
    """How many words a text has, counted as Word does: (at least, at most). The two differ where nothing shows where a word
    ends, and by the Chinese and Japanese signs, which may count as well."""
    text, signs = _EACH_SIGN.subn(' ', text) if _EACH.search(text) else (text, 0)
    rest, letters = _EACH.subn(' ', text)
    least = letters + len(rest.split())
    return least, least + signs + len(_RUN_ON.findall(rest))


def _over(words, limit):
    """The number of words to hold against a limit, or None when it is not known on which side of it they are."""
    return words[0] if words[0] > limit or words[1] <= limit else None


# ---------------------------------------------------------------- what a brief may ask

def _text(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError
    return str(value)


def _number(value):
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError
    return int(float(value)) if float(value) == int(float(value)) else float(value)


def _yes(value):
    if not isinstance(value, bool):
        raise ValueError
    return value


def _list(of, size=None):
    def read(value):
        rows = [of(v) for v in (value if isinstance(value, (list, tuple)) else [value]) if v is not None]
        if size and len(rows) != size:
            raise ValueError
        return rows
    return read


def _numbered(of):
    """Goals per page or slide: {"3": "X"} or ["A", "B"], counted from 1."""
    def read(value):
        rows = {int(k): of(v) for k, v in (enumerate(value, 1) if isinstance(value, (list, tuple)) else value.items()) if v is not None}
        if min(rows, default=1) < 1:
            raise ValueError
        return rows
    return read


def _named(of):
    return lambda value: {str(k): of(v) for k, v in value.items()}


KINDS = {'a text': _text, 'a number': _number, 'true or false': _yes, 'a list of texts': _list(_text), 'a list of numbers': _list(_number),
         'two numbers': _list(_number, 2), 'a text for each number, such as {"3": "Details"}': _numbered(_text),
         'a number for each number, such as {"2": 90}': _numbered(_number), 'a number for each name': _named(_number),
         'a text for each name': _named(_text), 'a value for each name': _named(lambda value: value)}
_PER_ITEM, _TURNS = 'a text for each number, such as {"3": "Details"}', 'a number for each number, such as {"2": 90}'
GOALS = {
    'document': {'title': 'a text', 'headings': 'a list of texts', 'contains': 'a list of texts', 'minWords': 'a number', 'maxWords': 'a number',
                 'tables': 'a number', 'tableHeader': 'a list of texts', 'revisions': 'true or false', 'pages': 'a number',
                 'pageContains': _PER_ITEM, 'rotations': _TURNS, 'info': 'a text for each name'},
    'slides': {'slides': 'a number', 'titles': _PER_ITEM, 'layouts': _PER_ITEM, 'notes': _PER_ITEM, 'contains': 'a list of texts'},
    'vector': {'minPaths': 'a number', 'maxColours': 'a number', 'artboard': 'two numbers', 'contains': 'a list of texts', 'colours': 'a list of texts'},
    'image': {'width': 'a number', 'height': 'a number', 'transparent': 'true or false', 'fullBleed': 'true or false', 'hardAlpha': 'true or false',
              'maxColours': 'a number', 'icon': 'true or false',
              'pow2': 'true or false', 'tile': 'true or false', 'maxSeam': 'a number', 'brighterThan': 'a text', 'warmerThan': 'a text', 'frames': 'a number'},
    'audio': {'durationS': 'a number', 'durationTolerance': 'a number', 'lufs': 'a number', 'lufsTolerance': 'a number', 'truePeakMax': 'a number',
              'channels': 'a number'},
    'sheet': {'cells': 'a value for each name', 'formulas': 'a text for each name', 'sheets': 'a list of texts', 'charts': 'a number'},
    'drawing': {'entities': 'a number for each name', 'contains': 'a list of texts', 'holes': 'a number', 'holeDiameters': 'a list of numbers',
                'size': 'two numbers', 'sizeTolerance': 'a number'},
    'design': {'components': 'a list of texts', 'instances': 'a number for each name', 'contains': 'a list of texts', 'frames': 'a list of texts'},
    'film': {'durationS': 'a number', 'durationTolerance': 'a number', 'hasAudio': 'true or false', 'titleWindow': 'two numbers', 'cuts': 'a list of numbers',
             'dissolves': 'a list of numbers', 'titleText': 'a text', 'title': 'a text', 'holds': 'true or false'},
}


def read_brief(domain, brief):
    """A brief's goals, each in the form its check needs. A name or a value that nothing here can check is refused."""
    if not isinstance(brief or {}, dict):
        raise JudgeError('A brief is an object of goals, such as {"title": "Plan"}.')
    goals, known = {}, GOALS[domain]
    for name, value in (brief or {}).items():
        if name not in known:
            raise JudgeError(f"LAYA cannot check the goal {name!r} on this kind of file ({domain}). It can check: {', '.join(known)}.")
        if value is None or value in ('', [], {}):  # left empty: nothing is asked
            continue
        try:
            goals[name] = KINDS[known[name]](value)
        except (TypeError, ValueError, AttributeError, OverflowError):
            raise JudgeError(f'The goal {name!r} takes {known[name]}, not {value!r}.') from None
    return goals


def _off_brief(misses, unsure):
    """briefMisses: the goals that are not met, or None when none is missed but one of them could not be checked."""
    return misses or (None if unsure else [])


# ---------------------------------------------------------------- render + glance

def _render_dir(root, path):
    from .craft_apps import scratch
    folder = scratch(root, 'laya-judge') / re.sub(r'[^A-Za-z0-9_.-]', '_', path.stem)[:40]
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def read_glance(seen):
    """What one glance may claim: (defects, findings to review). Defects are None when the glance established nothing.

    Glance lists everything that fired in `bugs`, but only a finding that is admitted and calibrated is a defect;
    the rest is a suggestion to look, and a glance that is not admitted has not said the page is clean either."""
    fired = {b['type'] for b in seen.get('bugs', [])}
    trusted = fired & set((seen.get('admission') or {}).get('trustedFired', fired)) if seen.get('admitted') else set()
    review = (fired - trusted) | {f['predicate'] for f in seen.get('advisory', [])}
    return (sorted(trusted) if seen.get('admitted') else None), sorted(review)


def _glance(png):
    """LAYA Glance on one rendered page: calibrated defects, findings to review and the text on the page (None: not read)."""
    from . import laya_glance
    from .laya_glance_image import transcribe_image
    scene = transcribe_image(png)
    unread = (scene.get('provenance') or {}).get('ocrError')
    words = ' '.join(str(n.get('attributes', {}).get('text') or '') for n in scene.get('nodes', []) if n.get('attributes', {}).get('text'))
    defects, review = read_glance(laya_glance.glance(screenshot=str(png), record=False))
    return {'renderDefects': defects, 'renderAdvisory': review, 'ocrText': None if unread else words, 'unread': unread,
            'unreadPlaces': (scene.get('metrics') or {}).get('unreadPlaces', 0)}


UNSPACED = {'CJK', 'HIRAGANA', 'KATAKANA', 'THAI', 'LAO', 'KHMER', 'MYANMAR'}  # no spaces between words: a phrase is one long word
# Cyrillic and Greek letters that are drawn like a Latin one: a reader may return either for the same picture.
ALIKE = str.maketrans('\u0430\u0432\u0435\u043a\u043c\u043d\u043e\u0440\u0441\u0442\u0443\u0445\u0456\u0458\u0455\u03b1\u03b2\u03b5\u03b6\u03b7\u03b9\u03ba\u03bc\u03bd\u03bf\u03c1\u03c4\u03c5\u03c7',
                      'abekmhopctyxijsabezhikmvoptyx')


def _letters(text):
    """Text without case and accents, which a reader often drops."""
    return ''.join(c for c in unicodedata.normalize('NFKD', str(text)).casefold() if unicodedata.category(c)[0] != 'M')


def _script(letter):
    return re.split('[ -]', unicodedata.name(letter, '?'))[0]


def _on_page(looked, want, blame=False):
    """Is `want` visible on a page, going by the words the text reader returned? A reader sees words, not layout, so
    most of the words are enough. None when it cannot tell: every reader knows Latin letters, but many return
    look-alikes or nothing for Greek, Arabic, Hebrew or Thai, and a word that was nearly read may be a misreading.
    With `blame` a False is held against the file: readers also skip large short texts such as v2.0, so it then takes two
    ordinary words that were not read."""
    if looked['ocrText'] is None:
        return None
    page, words = _letters(looked['ocrText']), re.findall(r'\w+', _letters(want))
    words = [w for w in words if len(w) > 1] or words
    known = {_script(c) for c in page if c.isalpha()} | {'LATIN'}
    page = page.translate(ALIKE)
    read, joined = set(re.findall(r'\w+', page)), re.sub(r'\W+', '', page)
    seen = doubtful = ordinary = 0
    for written in words:
        unspaced, word = _script(written[0]) in UNSPACED, written.translate(ALIKE)
        if word in read or unspaced and word in joined:
            seen += 1
        elif (word in joined or any(_script(c) not in known for c in written if c.isalpha()) or unspaced and sum(c in joined for c in word) >= 0.6 * len(word)
              or difflib.get_close_matches(word, read, 1, max(0.0, min(0.75, 1 - 1 / len(word)) - 0.01))):  # one letter off in a short word
            doubtful += 1
        else:
            ordinary += bool(re.fullmatch('[a-z]{2,}', written))
    need = math.ceil(len(words) * 0.6)
    if words and seen >= need:
        return True
    return None if not words or seen + doubtful >= need or looked['unreadPlaces'] or blame and ordinary < 2 else False


def _whole(words):
    """A pattern for these words in a row. A reader may drop a space or keep a hyphen at the end of a line, but the sign
    inside 1.5 counts: 15 is another number."""
    row = ''
    for word in words:
        row += (r'\W+' if row[-1:].isdigit() and word[0].isdigit() else r'\W*' if row else '') + re.sub(r'(?<=.)(?=\D)|(?<=\D)(?=\d)', r'\\W*', word)
    ends = [_script(word[at]) in UNSPACED for word, at in ((words[0], 0), (words[-1], -1))]
    return ('' if ends[0] else r'(?<!\w)') + row + ('' if ends[1] else r'(?!\w)')


def _nearly(word, read):
    """One letter misread, as in p1an. A number or a short word is never excused: 4900 and 4800, 'not' and 'now' say different things."""
    return word == read or len(word) == len(read) > 3 and not re.search(r'\d', word) and bool(difflib.get_close_matches(word, [read], 1, 0.74))


def _left_out(looked, want, known):
    """What of `want` this one picture does not show: None when it shows all of it, else (the words that were not read, whether
    the reader may be the reason). The same words elsewhere on the picture are no proof, so they have to stand in a row."""
    page, written = _letters(looked['ocrText']).translate(ALIKE), re.findall(r'\w+', _letters(want))
    words, read = [w.translate(ALIKE) for w in written], re.findall(r'\w+', page)
    if re.search(_whole(words), page):
        return None
    foreign = {word for word in written if any(_script(c) not in known for c in word if c.isalpha())}
    missing = [w for w, word in zip(written, words) if word not in read]
    nearly = any(all(map(_nearly, words, read[at:])) for at in range(len(read) - len(words) + 1))
    return missing, nearly or bool(foreign) and foreign.issuperset(missing)


def _shown(looks, places, where):
    """What the file says has to show, too. `places` holds (phrase, the pictures it should be on), and one of them has to
    show it. Returns (the phrases of which something was not read, those the text reader could not tell), each as one sentence.
    Nothing is said when the pictures themselves could not be read."""
    if not looks or any(look['unread'] for look in looks):
        return [], []
    known = {_script(c) for look in looks for c in _letters(look['ocrText']) if c.isalpha()} | {'LATIN'}
    hidden, unsure = [], []
    for want, at in dict.fromkeys(places):
        if not re.search(r'\w', want):
            continue
        left = [_left_out(looks[index], want, known) for index in at]
        if None in left:
            continue
        missing, excused = min(left, key=lambda row: (not row[1], len(row[0])))
        if excused:
            unsure.append(f'{want!r} is in the file, but the text reader could not tell whether it shows on the drawn {where}s.')
            continue
        what = ('its words were not read in a row' if not missing else 'it was not read' if len(missing) == len(re.findall(r'\w+', _letters(want)))
                else f"{', '.join(map(repr, missing))} {'was' if len(missing) == 1 else 'were'} not read with it")
        hidden.append(f'{want!r} is in the file, but {what} on any drawn {where}, so it may not show. Look at the {where}s.')
    return hidden, unsure


def _unread(looked):
    """One sentence when the text reader failed on rendered pages, else nothing."""
    reasons = sorted({str(row['unread']) for row in looked if row['unread']})
    return [f"The words on the rendered pages could not be read, so what is visible is not checked ({'; '.join(reasons)[:300]})."] if reasons else []


def _observed(path, what):
    """The file's facts from Neyvia's own reader, or a plain refusal: a file that was not read is never judged."""
    from .craft_apps import observe
    seen = observe(path, whole=True)
    if seen.get('error'):
        raise JudgeError(f"Unreadable {what}: {seen['error']}")
    return seen


def _need_media_tools():
    """Sound and film are measured by ffmpeg: a missing program is not a fault of the file."""
    from .craft_apps import media_tools
    ffmpeg, ffprobe = media_tools()
    missing = [name for name, found in (('ffmpeg', ffmpeg), ('ffprobe', ffprobe)) if not found]
    if missing:
        raise JudgeError(f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not on this computer, so LAYA cannot listen to or watch this file. "
                         'Install ffmpeg (Mac: brew install ffmpeg; Windows: winget install Gyan.FFmpeg) or name it in NEYVIA_FFMPEG and NEYVIA_FFPROBE.')


def _render_pdf_pages(pdf, folder, limit=MAX_RENDERS):
    from .pdf_compat import page_count, render
    out, count = [], page_count(str(pdf))
    for index in range(min(count, limit)):
        target = folder / f'page-{index + 1:02d}.png'
        image = render(str(pdf), index, dpi=110)
        image.save(target)
        out.append(target)
    return out, count


def _render_slides(pptx, count, folder, root):
    from .craft_apps import cli, status
    if not status('deckcraft', root).get('ok'):
        return None
    out = []
    for index in range(1, min(count, MAX_RENDERS) + 1):
        target = folder / f'slide-{index:02d}.png'
        cli('deckcraft', ['render', str(pptx), '--slide', str(index - 1), '--scale', '0.75', str(target)], root=root, cwd=folder)
        out.append(target)
    return out


def _docx_pdf(docx, folder, root):
    from .craft_apps import cli, status
    if not status('wordcraft', root).get('ok'):
        return None
    target = folder / (docx.stem + '.render.pdf')
    if target.exists():
        target.unlink()
    cli('wordcraft', ['convert', str(docx), str(target)], root=root, cwd=folder)
    return target if target.is_file() else None


# ---------------------------------------------------------------- the whole text of a file

# The shared reader (craft_apps.observe) reads the body of a Word file and the text boxes of a slide. A goal about the text is
# judged on all of it: notes, headers, charts and tables, too.
_UNSHOWN = {'Fallback', 'pPr', 'rPr', 'moveFrom'}  # a copy for older programs, formatting, and text that was moved away


def _lines(raw):
    """Every paragraph of one part of an Office file, wherever it sits: tables, content controls, groups, text boxes, charts."""
    lines = []

    def walk(node, line):
        name = node.tag.rsplit('}', 1)[-1]
        if name in _UNSHOWN:
            return
        if name in {'p', 'v'}:  # a paragraph, or a value in a chart
            line = []
            lines.append(line)
        if name in {'t', 'v'}:
            line.append(node.text or '')
        elif name in {'tab', 'br', 'cr'}:
            line.append(' ')
        elif name == 'noBreakHyphen':
            line.append('-')
        for child in node:
            walk(child, line)
    walk(ElementTree.fromstring(raw), [])
    return [''.join(line) for line in lines]


def _beside(archive, part, kinds):
    """The lines of the parts that one part points to, such as its footnotes or its charts."""
    from .craft_apps import _rels, _resolve
    names = set(archive.namelist())
    parts = [_resolve(part, target) for kind, target in _rels(archive, part).values() if kind in kinds]
    return [line for other in parts if other in names for line in _lines(archive.read(other))]


def _word_text(path):
    """(the body, the body with what stands around it, how many tables it holds)."""
    from .craft_apps import _Unpacked, _main_part
    with _Unpacked(path) as archive:
        main = _main_part(archive)
        raw = archive.read(main)
        if re.search(rb'<(?:\w+:)?altChunk\b', raw):
            raise JudgeError('This Word file carries its text as an embedded web page, which LAYA does not read. Open it in Word, save it, and ask again.')
        body = _lines(raw)
        around = body + _beside(archive, main, {'header', 'footer', 'footnotes', 'endnotes', 'chart', 'diagramData'})
    tables = len(re.findall(rb'<(?:\w+:)?tbl\b', raw))
    return '\n'.join(body), '\n'.join(around), tables


def _deck_text(path):
    """(what it says, its notes) for every slide, in the order they are shown."""
    from .craft_apps import _P, _R, _Unpacked, _main_part, _rels, _resolve
    with _Unpacked(path) as archive:
        show = _main_part(archive)
        rels = _rels(archive, show)
        order = [row.get(_R + 'id') for row in ElementTree.fromstring(archive.read(show)).iter(_P + 'sldId')]
        parts = [_resolve(show, rels[key][1]) for key in order if key in rels]
        return [('\n'.join(_lines(archive.read(part)) + _beside(archive, part, {'chart', 'diagramData'})), '\n'.join(_beside(archive, part, {'notesSlide'})))
                for part in parts]


def _pdf_pages(seen):
    """The text and the rotation of every page."""
    if seen.get('cut'):  # half a text would read as missed goals
        raise JudgeError('This PDF holds more text than Neyvia reads at once, or reading it took too long, so it is not judged. Split it and judge the parts.')
    return list(seen.get('pageTexts') or []), seen.get('rotations') or []


def _garbled(text):
    """Letters stored without the table that says which they are: control signs and private numbers instead of words."""
    signs = [c for c in text if not c.isspace()]
    return bool(signs) and sum(c == '\ufffd' or unicodedata.category(c) in {'Cc', 'Cn', 'Co', 'Cs'} for c in signs) * 2 > len(signs)


def _pdf_says(text, want):
    """A PDF stores places on a page: spaces may be missing, and a word may be split by a hyphen at the end of a line."""
    return _has(text, want) or any(_bare(want) in _bare(t) for t in (text, re.sub(r'(?<=\w)[-\u2010]\s*\n\s*(?=\w)', '', text)))


def _outlined(path):
    """The lines a Word file counts as headings by a level, set on the line itself or by the style its own style is based on.
    The shared reader knows a heading only by the name of its style."""
    from .craft_apps import _Unpacked, _W, _blocks, _heading_level, _linked, _main_part, _rels
    with _Unpacked(path) as archive:
        main = _main_part(archive)
        part = _linked(main, _rels(archive, main), 'styles', set(archive.namelist()))
        styles = {style.get(_W + 'styleId'): style for style in ElementTree.fromstring(archive.read(part)).iter(_W + 'style')} if part else {}
        body = ElementTree.fromstring(archive.read(main)).find(_W + 'body')

    def heading(node):
        tried = set()
        while node is not None:
            level, name = node.find(f'{_W}pPr/{_W}outlineLvl'), node.find(_W + 'name')
            if level is not None:
                return level.get(_W + 'val') != '9'  # 9 is body text
            if name is not None and _heading_level(name.get(_W + 'val'), {}) is not None:
                return True
            parent = node.find(_W + 'basedOn' if node.tag == _W + 'style' else f'{_W}pPr/{_W}pStyle')
            key = None if parent is None else parent.get(_W + 'val')
            node = None if key in tried else styles.get(key)
            tried.add(key)
        return False
    return [''.join(t.text or '' for t in line.iter(_W + 't')) for line in (_blocks(body) if body is not None else []) if line.tag == _W + 'p' and heading(line)]


# ---------------------------------------------------------------- scenes per domain

def _node(nid, kind, attributes=None, measurements=None):
    return {'id': nid, 'kind': kind, 'attributes': attributes or {}, 'measurements': measurements or {}, 'relations': {}, 'certainty': 'observed'}


def _draw_document(path, source):
    """Every page drawn and looked at: (the PDF that was drawn, one row per page, the number of pages, what was not looked at)."""
    if not source.get('render', True):
        return None, [], None, []
    folder = _render_dir(source.get('root'), path)
    pdf = path if path.suffix.lower() == '.pdf' else _docx_pdf(path, folder, source.get('root'))
    if pdf is None:
        return None, [], None, ['The pages were not looked at: turning a Word file into pages needs WordCraft, which is not linked here.']
    try:
        pngs, count = _render_pdf_pages(pdf, folder)
    except ImportError as exc:
        return None, [], None, [f'The pages were not looked at: the PDF page renderer is not installed ({exc.name}).']
    looks = [{**_glance(png), 'image': str(png), 'blank': _blank(png)} for png in pngs]
    return pdf, looks, count, _unread(looks) + ([f'Only the first {len(pngs)} of {count} pages were looked at.'] if len(pngs) < count else [])


def _document(path, brief, source):
    seen = _observed(path, 'document')
    if seen.get('readerError'):  # without the reader the text looks empty, and every goal would read as missed
        raise JudgeError(f"The text of this PDF could not be read, so it is not judged ({seen['readerError']}).")
    is_pdf = path.suffix.lower() == '.pdf'
    pdf, looks, count, unobserved = _draw_document(path, source)
    misses, unsure, notes, nodes, scans, stored, outlined = [], [], [], [], [], [], []
    if is_pdf:
        pages, turns = _pdf_pages(seen)
        drawn = [look['ocrText'] or '' for look in looks] + [''] * len(pages)
        for index, text in enumerate(pages):  # a page without text is a scan, unless its picture is blank too
            text = '' if _garbled(text) else text
            held, read = _words(text)[0], _words(drawn[index])[0]
            if read > held + max(2, held / 2) or not held and not (index < len(looks) and looks[index]['blank']):  # it shows more than it stores
                scans.append(str(index + 1))
                stored.append(held)
                text = f'{text}\n{drawn[index]}'.strip()
            pages[index] = text
        text = around = '\n'.join(pages)
        says = lambda want: _pdf_says(text, want) or _pdf_says('\n'.join(drawn), want)  # read on the drawn page is said, too
    else:
        text, around, inside = _word_text(path)
        says = lambda want: _has(around, want)
        if {'title', 'headings'} & set(brief):
            outlined = _outlined(path)
    note = f" ({'not all the' if any(stored) else 'no'} text is stored for page {', '.join(scans[:8])}: a scan or a picture)" if scans else ''
    absent = unsure if scans else misses  # what a scan says is not known for certain
    headings = seen.get('headings') or []
    levels = [h['level'] for h in headings if h['level']]
    jumps = sum(1 for a, b in zip(levels, levels[1:]) if b > a + 1)
    paragraphs = [p for p in text.split('\n') if p.strip()]
    longest = tuple(max(counts) for counts in zip((0, 0), *map(_words, paragraphs)))
    tables, revisions, info = seen.get('tables') or [], seen.get('revisions') or {}, seen.get('info') or {}
    least, most = _words(text)
    words = least or (None if scans else 0)
    title = info.get('Title') if is_pdf else seen.get('title')
    titled = [h['text'] for h in headings if h['level'] == 0 and h['text']]  # lines in the style Title: there LAYA does see the title
    if 'title' in brief and not any(_same_line(line, brief['title']) for line in [title, *titled]):
        if is_pdf and not title and says(brief['title']):
            unsure.append(f"{brief['title']!r} is in the text, but this PDF does not say what its title is.")
        elif not titled and any(_same_line(line, brief['title']) for line in outlined) and not any(_same_line(h['text'], brief['title']) for h in headings):
            unsure.append(f"{brief['title']!r} is a heading of this file, but LAYA does not see whether it is the title.")
        else:
            (misses if title else absent).append(f"title is {title!r}, not {brief['title']!r}")
    for want in brief.get('headings', []):
        if is_pdf and says(want):
            unsure.append(f'{want!r} is in the text, but a PDF does not say which lines are headings.')
        elif not any(_same_line(line, want) for line in [*(h['text'] for h in headings), *outlined]):
            absent.append(f'no heading {want!r}{note}')
    for want in brief.get('contains', []):
        if not says(want):
            absent.append(f'the text never says {want!r}{note}')
    if scans and {'minWords', 'maxWords'} & set(brief):
        unsure.append(f'The words of this PDF cannot be counted{note}.')
    elif 'minWords' in brief and most < brief['minWords']:
        misses.append(f"{most} words, fewer than {brief['minWords']}")
    elif 'maxWords' in brief and least > brief['maxWords']:
        misses.append(f"{least} words, more than {brief['maxWords']}")
    elif least < brief.get('minWords', 0) or most > brief.get('maxWords', math.inf):
        unsure.append(f'This file has between {least} and {most} words, and nobody can say it closer: Thai, Lao, Khmer and Burmese do not show where a word ends, '
                      'and Chinese or Japanese signs may count as words or not.')
    if is_pdf:
        unsure += [f'A PDF does not say what is a table or a tracked change, so the goal {name!r} is not checked.' for name in ('tables', 'tableHeader', 'revisions') if name in brief]
        if 'pages' in brief and seen.get('pages') != brief['pages']:
            misses.append(f"{seen.get('pages')} pages, not {brief['pages']}")
        for number, want in brief.get('pageContains', {}).items():
            if number > len(pages) or not (_pdf_says(pages[number - 1], want) or _pdf_says(drawn[number - 1], want)):
                (unsure if str(number) in scans else misses).append(f'page {number} does not say {want!r}{note if str(number) in scans else ""}')
        for number, angle in brief.get('rotations', {}).items():
            got = turns[number - 1:number]
            if not got or got[0] % 360 != angle % 360:
                misses.append(f'page {number} is rotated {got[0] if got else None}, not {angle}')
        for key, want in brief.get('info', {}).items():
            if key not in PDF_INFO:
                unsure.append(f"The PDF property {key!r} is not read, so it is not checked ({', '.join(PDF_INFO)} are).")
            elif not _same(info.get(key), want):
                misses.append(f'{key} is {info.get(key)!r}, not {want!r}')
    else:
        unsure += [f'Only a PDF has page rotations and properties that LAYA reads, so the goal {name!r} is not checked.' for name in ('rotations', 'info') if name in brief]
        unsure += _word_page_goals(brief, pdf, count)
        more = f' ({inside - len(tables)} more are inside other parts of the file)' if inside > len(tables) else ''
        if 'tables' in brief and len(tables) < brief['tables']:
            (unsure if inside >= brief['tables'] else misses).append(f"{len(tables)} tables, fewer than {brief['tables']}{more}")
        if 'tableHeader' in brief and not any([_same_line(a, b) for a, b in zip(t['header'], brief['tableHeader'])] == [True] * len(brief['tableHeader']) for t in tables):
            (unsure if more else misses).append(f"no table with header {brief['tableHeader']!r}{more}")
        changes = revisions.get('insertions', 0) + revisions.get('deletions', 0)
        if 'revisions' in brief and bool(changes) != brief['revisions']:
            misses.append(f'{changes} tracked changes are still pending' if changes else 'no tracked changes (w:ins / w:del)')
    if looks and len(looks) == count:
        if all(look['blank'] for look in looks):
            misses += [f'every page is drawn blank, though the file holds text'] if words else []
        else:
            wants = [*([] if is_pdf else [brief.get('title')]), *brief.get('headings', []), *brief.get('contains', [])]
            if is_pdf:  # a PDF says which page holds the words
                holds = lambda want: tuple(index for index, page in enumerate(pages[:count]) if _pdf_says(page, want))
                places = [(want, holds(want) or range(count)) for want in wants if _pdf_says(text, want)]
                places += [(want, (number - 1,)) for number, want in brief.get('pageContains', {}).items() if number - 1 in holds(want)]
            else:
                places = [(want, range(count)) for want in wants if want and _has(around, want)]
            hidden, notes = _shown(looks, places, 'page')
            unsure += hidden
    nodes.append(_node('document', 'document', {'format': seen.get('format'), 'title': seen.get('title')},
                       {'words': words, 'paragraphs': len(paragraphs), 'headings': len(headings), 'headingJumps': jumps, 'tables': len(tables),
                        'longestParagraphWords': _over(longest, 250), 'insertions': revisions.get('insertions', 0), 'deletions': revisions.get('deletions', 0),
                        **({'pages': seen.get('pages')} if is_pdf else {}), 'briefMisses': _off_brief(misses, unsure)}))
    for index, heading in enumerate(headings[:200]):
        nodes.append(_node(f'heading-{index + 1}', 'heading', {'text': heading['text'], 'style': heading['style']},
                           {'level': heading['level'], 'chars': len(heading['text']), 'empty': not heading['text'].strip()}))
    for index, table in enumerate(tables[:40]):
        nodes.append(_node(f'table-{index + 1}', 'table', {'header': table['header']},
                           {'rows': table['rows'], 'cols': table['cols'], 'emptyCellShare': round(table['emptyCells'] / max(table['cellCount'], 1), 3)}))
    for index, look in enumerate(looks):
        nodes.append(_node(f'page-{index + 1}', 'page-render', {'image': look['image']},
                           {'renderDefects': look['renderDefects'], 'renderAdvisory': look['renderAdvisory'],
                            'blank': look['blank'], 'ocrWords': None if look['ocrText'] is None else len(look['ocrText'].split())}))
    if count is None or len(looks) < count:  # a page nobody saw stays in the scene, with nothing known about it
        nodes.append(_node('pages-not-seen', 'page-render', {}, {'renderDefects': None, 'renderAdvisory': None, 'blank': None, 'ocrWords': None}))
    renders = [look['image'] for look in looks]
    return {'surface': 'document:' + path.name, 'nodes': nodes, 'metrics': {'words': words, 'headings': len(headings), 'renders': len(renders)},
            'provenance': {'observers': ['OOXML reader' if not is_pdf else 'pypdf', *(['pypdfium2 render', 'LAYA Glance (local text reading + pixel facts)'] if renders else [])]},
            '_renders': renders, '_misses': misses, '_unobserved': unsure + unobserved, '_notes': notes}


def _word_page_goals(brief, pdf, count):
    """The page goals of a Word file that are not confirmed. Another program may break the pages elsewhere, so a
    different page is a question, never a missed goal."""
    if not {'pages', 'pageContains'} & set(brief):
        return []
    if pdf is None or count is None:
        return ['The pages of a Word file are only known once it is drawn, so the goals about its pages are not checked.']
    unsure = []
    if 'pages' in brief and count != brief['pages']:
        unsure.append(f"WordCraft lays this file out on {count} page{'' if count == 1 else 's'}, not {brief['pages']}. Word may break the pages differently.")
    if 'pageContains' in brief:
        from .pdf_compat import page_texts
        pages = page_texts(str(pdf))
        unsure += [f'Page {number} does not say {want!r} as WordCraft lays the file out. Word may break the pages differently.'
                   for number, want in brief['pageContains'].items() if not _has((pages[number - 1:number] or [''])[0], want)]
    return unsure


def _slides(path, brief, source):
    seen = _observed(path, 'deck')
    if seen.get('kind') != 'pptx':
        raise JudgeError('Unreadable deck: ' + str(seen.get('kind')))
    slides, texts, misses, nodes, renders, unobserved, glances = seen['slide'], _deck_text(path), [], [], [], [], []
    if 'slides' in brief and len(slides) != brief['slides']:
        misses.append(f"{len(slides)} slides, not {brief['slides']}")
    for number, want in brief.get('titles', {}).items():
        got = slides[number - 1]['title'] if number <= len(slides) else None
        if not _same_line(got, want):
            misses.append(f'slide {number} is titled {got!r}, not {want!r}')
    for number, want in brief.get('layouts', {}).items():
        got = slides[number - 1] if number <= len(slides) else {}
        if not (_same(got.get('layout'), want) or _same(got.get('layoutType'), want)):
            misses.append(f"slide {number} uses layout {got.get('layout')!r} ({got.get('layoutType')}), not {want!r}")
    for number, want in brief.get('notes', {}).items():
        if number > len(texts) or not _has(texts[number - 1][1], want):
            misses.append(f'slide {number} notes do not say {want!r}')
    for want in brief.get('contains', []):
        if not any(_has(text, want) for text, _ in texts):
            misses.append(f'no slide says {want!r}')
    titles = [s['title'] for s in slides if s['title']]
    duplicates = sorted({t for t in titles if sum(_same(t, u) for u in titles) > 1})
    pngs = None
    if source.get('render', True):
        pngs = _render_slides(path, len(slides), _render_dir(source.get('root'), path), source.get('root'))
        if pngs is None:
            unobserved.append('The slides were not looked at: drawing them needs DeckCraft, which is not linked here.')
        elif len(pngs) < len(slides):
            unobserved.append(f'Only the first {len(pngs)} of {len(slides)} slides were looked at.')
    for slide in slides:
        m = {'index': slide['index'], 'words': _over(_words(seen['texts'][slide['index'] - 1]), 90), 'bullets': slide['bullets'], 'hasTitle': bool(slide['title']),
             'titleChars': len(slide['title'] or ''), 'titlePlaceholder': slide['titlePlaceholder']}
        attributes = {'title': slide['title'], 'layout': slide['layout'], 'layoutType': slide['layoutType']}
        if pngs and slide['index'] <= len(pngs):
            png = pngs[slide['index'] - 1]
            looked = _glance(png)
            glances.append(looked)
            renders.append(str(png))
            attributes['image'] = str(png)
            m.update(renderDefects=looked['renderDefects'], renderAdvisory=looked['renderAdvisory'], blank=_blank(png),
                     titleRendered=_on_page(looked, slide['title'], blame=True) if slide['title'] else True)
            if m['titleRendered'] is None and not looked['unread']:
                unobserved.append(f"The title {slide['title']!r} could not be read on the picture of slide {slide['index']}: the text reader here misses some short titles and letters. Look whether it shows.")
        nodes.append(_node(f"slide-{slide['index']}", 'slide', attributes, m))
    places = [(want, tuple(index for index, (text, _) in enumerate(texts[:len(slides)]) if _has(text, want))) for want in brief.get('contains', [])]
    hidden, notes = _shown(glances, [(want, at) for want, at in places if at], 'slide') if len(glances) == len(slides) else ([], [])
    unobserved += hidden
    nodes.insert(0, _node('deck', 'deck', {'size': seen.get('size')}, {'slides': len(slides), 'duplicateTitles': duplicates, 'briefMisses': _off_brief(misses, hidden)}))
    return {'surface': 'slides:' + path.name, 'nodes': nodes, 'metrics': {'slides': len(slides), 'renders': len(renders)},
            'provenance': {'observers': ['OOXML reader (slide, layout and notes parts)', *(['DeckCraft render', 'LAYA Glance (local text reading + pixel facts)'] if renders else [])]},
            '_renders': renders, '_misses': misses, '_unobserved': unobserved + _unread(glances), '_notes': notes}


def _blank(png):
    return _image_facts(png)['blank']


def _paint(name):
    """One name for a colour, however it is written: red, #f00, #FF0000 and rgb(255,0,0) are the same."""
    from PIL import ImageColor
    try:
        return ImageColor.getrgb(name)
    except ValueError:  # a gradient, currentColor
        return name.lower()


def _vector(path, brief, source):
    seen = _observed(path, 'SVG')
    misses, unsure = [], []
    paints = {_paint(name) for name in seen.get('fills', []) + seen.get('strokes', [])}
    if 'minPaths' in brief and seen['paths'] < brief['minPaths']:
        misses.append(f"{seen['paths']} paths, fewer than {brief['minPaths']}")
    if not seen.get('coloursFollowed', True) and {'maxColours', 'colours'} & set(brief):
        unsure.append('This drawing sets colours by style rules that LAYA does not follow, so its colours are not checked.')
    elif 'maxColours' in brief and len(paints) > brief['maxColours']:
        misses.append(f"{len(paints)} colours, more than {brief['maxColours']}")
    if brief.get('artboard') and [round(v) for v in seen.get('artboard') or []] != [round(v) for v in brief['artboard']]:
        misses.append(f"artboard {seen.get('artboard')}, not {brief['artboard']}")
    for want in brief.get('contains') or []:
        if not any(_has(t, want) for t in seen.get('texts', [])):
            misses.append(f'no text says {want!r}')
    for colour in brief.get('colours') or []:
        if seen.get('coloursFollowed', True) and _paint(colour) not in paints:
            misses.append(f'colour {colour} is not used')
    artboard = seen.get('artboard') or [0, 0]
    bounds = seen.get('bounds')
    # Text and shapes whose place the reader does not follow are not in the bounds, so these say nothing about the whole.
    measured = bool(seen.get('boundsExact') and not seen['kinds'].get('text'))
    fill = round((bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) / max(artboard[0] * artboard[1], 1), 3) if bounds else 0
    node = _node('vector', 'vector', {'artboard': seen.get('artboard'), 'bounds': bounds, 'fills': seen.get('fills')},
                 {'elements': seen['elements'], 'visible': seen['visible'], 'external': seen['external'], 'paths': seen['paths'], 'colours': seen['colours'], 'outsideArtboard': seen['outsideArtboard'],
                  'artworkShare': fill, 'allMeasured': measured, 'boundsExact': seen.get('boundsExact'), 'briefMisses': _off_brief(misses, unsure)})
    return {'surface': 'vector:' + path.name, 'nodes': [node], 'metrics': {'elements': seen['elements']},
            'provenance': {'observers': ['SVG geometry reader (paths, transforms, bounds)']}, '_renders': [], '_misses': misses, '_unobserved': unsure}


def _picture(path):
    """A picture the way viewers show it: turned as its photo tag says, in 8 bits. A grey picture with more than 8 bits (a
    height map) comes with its darkest and brightest value; its levels are spread between those two, because Pillow would
    cut everything above 255."""
    from PIL import Image
    import numpy as np
    from .image_budget import upright
    with Image.open(path) as opened:
        image = upright(opened)
        if image.mode[0] not in 'IF':
            return image.convert('RGBA'), None
        values = np.asarray(image, dtype=float)
        counted = values[np.isfinite(values)]
        low, high = (float(counted.min()), float(counted.max())) if counted.size else (0.0, 0.0)
        grey = (np.nan_to_num(values, nan=low, posinf=high, neginf=low) - low) * 255 / ((high - low) or 1)
        return Image.fromarray(grey.round().astype(np.uint8)).convert('RGBA'), (low, high, image.mode)


def _image_facts(path):
    import numpy as np
    rgba, deep = _picture(path)
    pixels = np.asarray(rgba, dtype=float)
    alpha = pixels[..., 3]
    rgb = pixels[..., :3]
    h, w = alpha.shape
    corners = [alpha[0, 0], alpha[0, -1], alpha[-1, 0], alpha[-1, -1]]
    visible = alpha > 8
    luma = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2])
    shown = luma[visible] if visible.any() else luma.reshape(-1)
    mean, spread = float(shown.mean()), float(shown.std())
    low, high, mode = deep or (0, 255, '')
    known = not deep or mode.startswith('I;16')  # 32-bit numbers do not say which one is white
    if deep and known:  # back to the levels the file holds
        mean, spread = (low + mean * (high - low) / 255) / 257, spread * (high - low) / 65535
    # Blank is a picture in which nothing differs: not its colours, and not its shape either (a black sign on nothing).
    flat = low == high if deep else not visible.any() or float(max(alpha.std(), *(rgb[..., i][visible].std() for i in range(3)))) < 1.0
    painted = np.asarray(rgba)[alpha > 0][:, :3].astype(np.uint32)
    return {'width': w, 'height': h, 'hasAlpha': bool((alpha < 255).any()), 'transparentCorners': int(sum(c == 0 for c in corners)),
            'coverage': round(float(visible.mean()), 4), 'lumaMean': round(mean, 2), 'lumaStd': round(spread, 2),
            'warmth': round(float((rgb[..., 0][visible] - rgb[..., 2][visible]).mean()) if visible.any() else 0.0, 2),
            'colours': len(np.unique(painted @ np.array([65536, 256, 1], dtype=np.uint32))), 'softAlpha': int(((alpha > 0) & (alpha < 255)).sum()),
            'pow2': w & (w - 1) == 0 and h & (h - 1) == 0, 'blank': flat,
            'scaleKnown': known, 'seeThrough': float((alpha < 255).mean())}


def _tiling(path):
    """(tiling seam, the texture's own detail) as shares of the way from black to white. _picture spreads the levels of a
    picture with more than 8 bits, so there both are brought back to the levels the file holds."""
    from .craft_apps import seam, tile_detail
    image, deep = _picture(path)
    if not deep:
        return seam(path), tile_detail(path)
    copy = io.BytesIO()
    image.save(copy, 'BMP')
    share = (deep[1] - deep[0]) / 65535
    return round(seam(copy) * share, 4), round(tile_detail(copy) * share, 4)


def _atlas_frames(file):
    """The frames (x, y, width, height) listed beside a sprite sheet, or None when LAYA cannot read this kind of atlas."""
    try:
        rects = json.loads(file.read_text(encoding='utf-8'))['rects']
        if rects and all(len(rect) == 4 and min(rect[2:]) > 0 for rect in rects):
            return [tuple(int(v) for v in rect) for rect in rects]
    except (ValueError, TypeError, KeyError):
        pass
    return None


def _image(path, brief, source):
    facts = _image_facts(path)
    no_white = 'A picture that stores its levels as 32-bit numbers does not say which one is white, so the goal {!r} is not checked.'
    misses, unsure, notes = [], [], []
    for key in ('width', 'height'):
        if key in brief and facts[key] != brief[key]:
            misses.append(f'{key} {facts[key]}, not {brief[key]}')
    if brief.get('transparent') and facts['transparentCorners'] < 4:
        misses.append(f"only {facts['transparentCorners']} of 4 corners are transparent")
    # A half see-through pixel counts, too: an app store refuses it, and what lies behind the picture shows there.
    part = f"{100 * facts['seeThrough']:.1f}%" if facts['seeThrough'] >= 0.001 else 'less than 0.1%'
    if brief.get('transparent') is False and facts['hasAlpha']:
        misses.append(f'{part} of the picture is see-through or partly see-through')
    if brief.get('fullBleed') and facts['hasAlpha']:
        misses.append(f'the picture does not fill its frame: {part} of it is see-through or partly see-through')
    if brief.get('hardAlpha') and facts['softAlpha']:
        misses.append(f"{facts['softAlpha']} pixels are half see-through")
    if 'maxColours' in brief and facts['colours'] > brief['maxColours']:
        misses.append(f"{facts['colours']} colours, more than {brief['maxColours']}")
    if brief.get('pow2') and not facts['pow2']:
        misses.append(f"{facts['width']}x{facts['height']} is not a power of two")
    if brief.get('fullBleed') is False and not facts['hasAlpha']:
        misses.append('the picture fills its whole frame')
    if brief.get('pow2') is False and facts['pow2']:
        misses.append(f"{facts['width']}x{facts['height']} is a power of two")
    tile = detail = own = 0.0
    if (brief.get('tile') or 'maxSeam' in brief) and not facts['scaleKnown']:
        tile = detail = own = None
        unsure += [no_white.format(key) for key in ('tile', 'maxSeam') if brief.get(key) or key == 'maxSeam' and key in brief]
    elif brief.get('tile') or 'maxSeam' in brief:
        # Without maxSeam the edges may differ by 1.25x the texture's own detail: a seamless soil tile's edges differ
        # as much as any two neighbouring columns, so a flat 0.08 would hold every detailed texture.
        tile, detail = _tiling(path)
        own = max(0.08, round(1.25 * detail, 4))
        limit = brief.get('maxSeam', own)
        if tile > limit:
            misses.append(f"tiling seam {tile} is above {limit}" + ('' if 'maxSeam' in brief else f" (1.25x the texture's own detail {detail})"))
    for key, word, sign in (('brighterThan', 'brighter', 1), ('warmerThan', 'warmer', 1)):
        if brief.get(key):
            other = _image_facts(_file({'path': brief[key], 'root': source.get('root')}))
            metric = 'lumaMean' if key == 'brighterThan' else 'warmth'
            if not (facts['scaleKnown'] and other['scaleKnown']):
                unsure.append(no_white.format(key))
            elif not facts[metric] > other[metric]:
                misses.append(f'not {word} than the reference ({metric} {facts[metric]} vs {other[metric]})')
    frames = distinct = None
    atlas = path.with_name(path.stem + '.atlas.json')
    rects = _atlas_frames(atlas) if atlas.is_file() else None
    if rects:
        sheet = _picture(path)[0]
        frames, distinct = len(rects), len({hashlib.sha256(sheet.crop((x, y, x + w, y + h)).tobytes()).hexdigest() for x, y, w, h in rects})
        if 'frames' in brief and frames != brief['frames']:
            misses.append(f"{frames} frames, not {brief['frames']}")
    elif atlas.is_file():
        (unsure if 'frames' in brief else notes).append(f'LAYA cannot read the atlas {atlas.name}: it lists no frames as "rects": [[x, y, width, height], ...]. So the frames of this sheet are not checked.')
    elif 'frames' in brief:
        unsure.append(f'How many frames this sheet holds is written in {atlas.name}, which is not beside it.')
    m = {**{k: facts[k] for k in ('width', 'height', 'transparentCorners', 'coverage', 'lumaMean', 'lumaStd', 'warmth', 'colours', 'softAlpha', 'blank', 'pow2')},
         'briefMisses': _off_brief(misses, unsure), 'tileSeam': tile, 'tileDetail': detail, 'frames': frames or 1, 'distinctFrames': distinct or 1,
         'seamShows': None if tile is None else tile > own, 'iconBrief': bool(brief.get('transparent') or brief.get('icon'))}
    node = _node('image', 'image', {'hasAlpha': facts['hasAlpha'], 'atlas': str(atlas) if atlas.is_file() else None}, m)
    return {'surface': 'image:' + path.name, 'nodes': [node], 'metrics': {'width': facts['width'], 'height': facts['height']},
            'provenance': {'observers': ['PIL pixel statistics', 'sprite atlas reader']}, '_renders': [], '_misses': misses, '_unobserved': unsure, '_notes': notes}


def _audio(path, brief, source):
    _need_media_tools()
    seen = _observed(path, 'sound file')
    if 'hasAudio' not in seen:
        raise JudgeError(f'Neyvia cannot measure {path.suffix.lower()} files yet. Save the sound as WAV, FLAC or MP3 and ask again.')
    if not seen['hasAudio']:
        raise JudgeError('No audio stream: ' + path.name)
    misses, unsure, notes = [], [], []
    duration, lufs, peak, sample = seen.get('durationS') or None, seen.get('integratedLufs'), seen.get('truePeakDbtp'), seen.get('peakDb')
    if sample is not None and sample <= -90:  # digital silence: ffmpeg has no number for its level
        lufs, peak = -120.0 if lufs is None else lufs, -120.0 if peak is None else peak
    heard = lufs is not None or peak is not None
    short = duration is not None and duration < 0.4  # one measuring block of BS.1770: a click has no loudness
    if short and lufs is not None:
        lufs = None
        (unsure if 'lufs' in brief else notes).append('A sound shorter than 0.4 s has no loudness in LUFS, so its loudness is not judged.')
    unmeasured = [name for name, level in (('loudness', 0 if short and heard else lufs), ('true peak', peak)) if level is None]
    if unmeasured:
        unsure.append(f"The {' and the '.join(unmeasured)} of this sound could not be measured: ffmpeg gave no number for it.")
    if duration is None:
        unsure.append('This file does not say how long it is, so its length is not known.')
    elif 'durationS' in brief and abs(duration - brief['durationS']) > brief.get('durationTolerance', 0.1):
        misses.append(f"{duration} s long, not {brief['durationS']} s")
    if 'lufs' in brief and lufs is not None and abs(lufs - brief['lufs']) > brief.get('lufsTolerance', 1.0):
        misses.append(f"integrated loudness {lufs} LUFS, not {brief['lufs']} (+/-{brief.get('lufsTolerance', 1.0)})")
    if 'truePeakMax' in brief and peak is not None and peak > brief['truePeakMax']:
        misses.append(f"true peak {peak} dBTP above {brief['truePeakMax']}")
    if 'channels' in brief and not any(s.get('channels') == brief['channels'] for s in seen.get('streams', [])):
        misses.append(f"not {brief['channels']} channels")
    node = _node('audio', 'audio', {'format': seen.get('format')},
                 {'durationS': duration, 'integratedLufs': lufs, 'truePeakDbtp': peak, 'peakDb': sample,
                  'leadingSilenceS': seen.get('leadingSilenceS', 0.0) if heard else None, 'trailingSilenceS': seen.get('trailingSilenceS', 0.0) if heard else None,
                  'longestGapS': seen.get('longestGapS') if heard else None, 'silentChannels': seen.get('silentChannels'),
                  'briefMisses': _off_brief(misses, unsure)})
    return {'surface': 'audio:' + path.name, 'nodes': [node], 'metrics': {'durationS': duration},
            'provenance': {'observers': ['ffprobe', 'ffmpeg ebur128 (BS.1770, true peak)', 'ffmpeg silencedetect']}, '_renders': [], '_misses': misses,
            '_unobserved': unsure, '_notes': notes}


# The number formats every spreadsheet program knows by their number, as far as they matter here: general, text, a percentage, a
# date, a time, or some way to write a number. 27 to 36 and 50 to 58 are left out: they are dates in some languages only.
_FORMATS = {'0': 'general', '49': '@', '9': '0%', '10': '0.00%', '14': 'm/d/yyyy', '15': 'd-mmm-yy', '16': 'd-mmm', '17': 'mmm-yy', '22': 'm/d/yyyy h:mm',
            **{str(n): 'h:mm' for n in (18, 19, 20, 21, 45, 46, 47)}, **{str(n): '0' for n in (*range(1, 9), 11, 12, 13, *range(37, 45), 48)}}


def _cell_looks(path):
    """What the shared reader leaves out: {sheet: {cell: (type, number format, None when it is not known)}} in the order of the
    tabs, and the day from which this workbook counts its dates."""
    from .craft_apps import _Unpacked, _linked, _main_part, _rels, _resolve
    main = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with _Unpacked(path) as archive:
        part = _main_part(archive)
        book, links = ElementTree.fromstring(archive.read(part)), _rels(archive, part)
        look = _linked(part, links, 'styles', set(archive.namelist()))
        styles = ElementTree.fromstring(archive.read(look)) if look else ElementTree.Element('none')
        codes = {**_FORMATS, **{f.get('numFmtId'): (f.get('formatCode') or 'general').lower() for f in styles.iter(main + 'numFmt')}}
        formats = [codes.get(xf.get('numFmtId', '0')) for table in styles.iter(main + 'cellXfs') for xf in table]
        code = lambda cell: formats[int(cell.get('s') or 0)] if int(cell.get('s') or 0) < len(formats) else 'general'
        looks = {}
        for tab in book.iter(main + 'sheet'):
            kind, target = links.get(next((v for k, v in tab.attrib.items() if k.endswith('}id')), None), ('', ''))
            if kind == 'worksheet':
                sheet = ElementTree.fromstring(archive.read(_resolve(part, target)))
                looks[tab.get('name')] = {c.get('r'): (c.get('t', 'n'), code(c)) for c in sheet.iter(main + 'c')}
        since1904 = any(row.get('date1904') in {'1', 'true'} for row in book.iter(main + 'workbookPr'))
    return looks, datetime(1904, 1, 1) if since1904 else datetime(1899, 12, 30)


def _format_for(code, number):
    """The part of a number format that writes this number, without its fixed text; None when that is not worked out here."""
    if code is None or re.search(r'\[[<>=]', code):  # a format that depends on a condition of its own
        return None
    parts = re.sub(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]', '', code).split(';')
    return parts[1 if number < 0 and len(parts) > 1 else 2 if number == 0 and len(parts) > 2 else 0]


def _moment(text):
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:  # no such day, or no date at all
        return None


def _cell_shows(got, want, look, day0):
    """A cell stores 46082, 0.25 or 1 and shows a date, 25% or TRUE, if its number format says so. Does it show `want`? None
    when it may look like that, which nobody here works out."""
    kind, code = look
    text = _plain(want)
    if kind == 'b' or text in {'true', 'false'}:
        return kind == 'b' and {'1': 'true', '0': 'false'}.get(got) == text
    day = re.fullmatch(r'\d{4}-\d\d-\d\d(?:[t ]\d\d:\d\d(:\d\d)?)?', text)
    if day and _moment(text) is None:
        return False
    if kind == 'd':  # the cell stores the date itself
        stored = _moment(got)
        if not day or stored is None:
            return None
        return True if stored == _moment(text) else None if stored.date() == _moment(text).date() else False
    try:
        number = float(got)
    except (TypeError, ValueError):
        return False
    if kind != 'n' or code in {'general', '@'}:  # a text, or a number that shows as it is stored
        return False
    shape = _format_for(code, number)
    if day:
        days = (_moment(text) - day0).total_seconds() / 86400
        if abs(number - days) >= 1 or shape is not None and not re.search('[ydegb]', shape):  # e, g and b: the years of Japan and Thailand
            return False
        needs = ['y', 'm', '(?<!d)dd?(?!d)', *(['h'] if len(text) > 10 else []), *(['s'] if day[1] else [])]
        whole = shape is not None and all(re.search(part, shape) for part in needs)
        return True if whole and abs(number - days) < 1 / 86400 and number > 60 else None  # before March 1900 the days are counted in another way
    amount = re.fullmatch(r'(-?\d+(?:\.(\d+))?) ?(%?)', text)
    if not amount:
        return None
    if amount[3] and shape is not None and '%' not in shape:
        return None if '%' in code else False  # a % that is only written behind the number
    off, places = abs(number * (100 if amount[3] else 1) - float(amount[1])), len(amount[2] or '')
    if off < 1e-6:
        decimals = re.search(r'\.([0#?]+)', shape or '')
        return True if not amount[3] or shape is not None and places <= len(decimals[1] if decimals else '') else None
    return None if off <= 0.5 * 10 ** -places + 1e-9 else False  # it may be rounded on the sheet


def _sheet(path, brief, source):
    seen = _observed(path, 'workbook')
    misses, unsure = [], []
    cells = seen.get('cells') or {}

    def cell(ref):
        """A1 is a cell of the first sheet; Costs!A1 and 'Total costs'!A1 name the sheet."""
        name, _, at = ref.rpartition('!')
        rows = (seen.get('sheetCells') or {n: cells for n in seen.get('sheetNames') or []}).get(name.strip("'")) if name else cells
        return None if rows is None else rows.get(at.replace('$', '').upper()) or {}

    def shows(ref, got, want):
        nonlocal looks
        looks = looks or _cell_looks(path)
        name, _, at = ref.rpartition('!')
        rows = looks[0].get(name.strip("'")) if name else next(iter(looks[0].values()), None)
        return _cell_shows(got, want, (rows or {}).get(at.replace('$', '').upper(), ('n', 'general')), looks[1])

    looks = None
    for ref, want in brief.get('cells', {}).items():
        found = cell(ref)
        got = (found or {}).get('value')
        try:
            same = _same(got, want) if isinstance(want, bool) else abs(float(got) - float(want)) < 1e-6  # float(True) is 1
        except (TypeError, ValueError):
            same = _same(got, want)
        if not same and got is not None:
            same = shows(ref, got, want)
        if found is None:
            misses.append(f'no sheet for {ref!r}')
        elif found.get('uncalculated') and not found.get('error'):
            unsure.append(f'{ref} holds a formula whose result is not stored in the file. Open it in a spreadsheet program, save it, and ask again.')
        elif same is None:
            unsure.append(f'{ref} stores {got} and shows it in a number format of its own, so it may look like {str(want)!r}. Look at the cell.')
        elif not same:
            misses.append(f'{ref} is {got!r}, not {want!r}')
    waiting = [ref for ref in seen.get('uncalculated') or [] if ref not in (seen.get('errors') or [])]
    if waiting and not unsure:
        unsure.append(f"Formulas without a result in the file, so not calculated: {len(waiting)} ({', '.join(waiting[:5])}). Open it in a spreadsheet program, save it, and ask again.")
    for ref, want in brief.get('formulas', {}).items():
        found = cell(ref) or {}
        if found.get('formulaOf'):
            unsure.append(f"{ref} was filled down from {found['formulaOf']}, and only that cell holds the formula's text. Ask about {found['formulaOf']}.")
            continue
        found = found.get('formula')
        if (found or '').replace(' ', '').upper() != want.replace(' ', '').upper():
            misses.append(f'{ref} formula is {found!r}, not {want!r}')
    for name in brief.get('sheets', []):
        if name not in (seen.get('sheetNames') or []):
            misses.append(f'no sheet {name!r}')
    empty = seen.get('emptyCharts') or 0
    charts = (seen.get('charts') or 0) - empty
    if 'charts' in brief and charts < brief['charts']:
        misses.append(f"{charts} charts, fewer than {brief['charts']}" + (f' ({empty} more draw nothing: their cells hold no numbers)' if empty else ''))
    every = [c for rows in (seen.get('sheetCells') or {'': cells}).values() for c in rows.values()]
    node = _node('sheet', 'sheet', {'sheets': seen.get('sheetNames')},
                 {'cells': len(every), 'formulas': sum(1 for c in every if c.get('formula') or c.get('formulaOf')), 'errorCells': seen.get('errors') or [],
                  'charts': charts, 'emptyCharts': empty, 'briefMisses': _off_brief(misses, unsure)})
    return {'surface': 'sheet:' + path.name, 'nodes': [node], 'metrics': {'cells': len(every)}, 'provenance': {'observers': ['OOXML reader']},
            '_renders': [], '_misses': misses, '_unobserved': unsure}


def _drawing(path, brief, source):
    seen = _observed(path, 'drawing')
    misses, unsure, notes = [], [], []
    kinds = seen.get('kinds') or {}
    blocks = kinds.get('INSERT', 0)  # what is inside a placed block is not read, so nothing is missing for certain
    note = f' ({blocks} placed blocks are not opened)' if blocks else ''
    absent = unsure if blocks else misses
    for kind, count in brief.get('entities', {}).items():
        if kinds.get(kind.upper(), 0) != count:
            misses.append(f'{kinds.get(kind.upper(), 0)} {kind.upper()} entities, not {count}')
    for want in brief.get('contains', []):
        if not any(_has(t, want) for t in seen.get('texts', [])):
            absent.append(f'no text says {want!r}{note}')
    extents = seen.get('geometryBounds')
    circles, holes = seen.get('circles') or [], kinds.get('CIRCLE', 0)
    if 'holes' in brief and (blocks or holes != brief['holes']):
        absent.append(f"{holes} holes (circles), not {brief['holes']}{note}" if holes != brief['holes'] else f'{holes} holes (circles) or more{note}')
    for want in brief.get('holeDiameters', []):
        if not any(abs(c['diameter'] - want) < 1e-3 for c in circles):
            (unsure if holes > len(circles) else absent).append(f'no hole of diameter {want}{note}')
    if 'size' in brief:
        size = extents and [round(extents[2] - extents[0], 3), round(extents[3] - extents[1], 3)]
        unmeasured, unit = seen.get('unmeasured') or [], seen.get('units') or 'units'
        if unmeasured or not size:
            unsure.append(f"The size of this drawing is not known: {'it holds ' + ', '.join(unmeasured[:4]) + ', which LAYA does not measure' if unmeasured else 'it holds no lines or circles'}.")
        elif any(abs(a - b) > brief.get('sizeTolerance', 0.01) for a, b in zip(size, brief['size'])):
            misses.append(f"drawing is {size} {unit}, not {brief['size']}")
        elif seen.get('units') in ('in', 'ft'):
            notes.append(f'The size of this drawing is met in its own unit, {unit}.')
    node = _node('drawing', 'drawing', {'kinds': seen.get('kinds'), 'bounds': extents, 'layers': seen.get('layers')},
                 {'entities': seen.get('entities', 0), 'holes': holes, 'openPolylines': seen.get('openOutlines'), 'duplicates': seen.get('duplicates'),
                  'briefMisses': _off_brief(misses, unsure)})
    return {'surface': 'drawing:' + path.name, 'nodes': [node], 'metrics': {'entities': seen.get('entities', 0)}, 'provenance': {'observers': ['DXF reader']},
            '_renders': [], '_misses': misses, '_unobserved': unsure, '_notes': notes}


def _design(path, brief, source):
    from .craft_apps import cli, status
    seen = _observed(path, 'FigCraft file')
    if seen.get('kind') != 'figcraft':
        raise JudgeError('Unreadable FigCraft file: ' + str(seen.get('kind')))
    misses, unsure, nodes, renders, unobserved, glances = [], [], [], [], [], []
    for name in brief.get('components', []):
        if name not in seen['components']:
            misses.append(f'no component {name!r}')
    for component, count in brief.get('instances', {}).items():
        got = sum(1 for i in seen['instances'] if i['component'] == component)
        if got != count:
            misses.append(f'{got} instances of {component!r}, not {count}')
    for want in brief.get('contains') or []:
        if not any(_has(t, want) for t in seen['texts']):
            misses.append(f'no text says {want!r}')
    for name in brief.get('frames', []):
        if not any(f['name'] == name for f in seen['frames']):
            misses.append(f'no top-level frame {name!r}')
    folder = _render_dir(source.get('root'), path) if source.get('render', True) else None
    if folder and not status('figcraft', source.get('root')).get('ok'):
        folder = None
        unobserved.append('The frames were not looked at: exporting them needs FigCraft, which is not linked here.')
    elif folder and len(seen['frames']) > MAX_RENDERS:
        unobserved.append(f"Only the first {MAX_RENDERS} of {len(seen['frames'])} frames were looked at.")
    for index, frame in enumerate(seen['frames'][:MAX_RENDERS]):
        m = {'width': frame['bounds'][2], 'height': frame['bounds'][3]}
        attributes = {'name': frame['name'], 'layout': frame.get('layout')}
        if folder:
            png = folder / f'frame-{index + 1:02d}.png'
            cli('figcraft', ['export', str(path), '-o', str(png), '--node', frame['name']], root=source.get('root'), cwd=folder)
            looked = _glance(png)
            glances.append(looked)
            renders.append(str(png))
            attributes['image'] = str(png)
            m.update(renderDefects=looked['renderDefects'], renderAdvisory=looked['renderAdvisory'], blank=_blank(png))
        nodes.append(_node(f'frame-{index + 1}', 'frame-render', attributes, m))
    places = [(want, range(len(glances))) for want in brief.get('contains', []) if any(_has(t, want) for t in seen['texts'])]
    hidden, notes = _shown(glances, places, 'frame') if len(glances) == len(seen['frames']) else ([], [])
    unsure += hidden
    if folder and seen['nodes'] and not seen['frames']:
        notes = [*notes, 'This design has no top-level frame, so there was no picture to look at.']
    nodes.insert(0, _node('design', 'design', {'components': seen['components']},
                          {'nodes': seen['nodes'], 'components': len(seen['components']), 'instances': len(seen['instances']), 'briefMisses': _off_brief(misses, unsure)}))
    return {'surface': 'design:' + path.name, 'nodes': nodes, 'metrics': {'nodes': seen['nodes'], 'renders': len(renders)},
            'provenance': {'observers': ['figcraft document.json reader (composed transforms)', *(['FigCraft export', 'LAYA Glance'] if renders else [])]},
            '_renders': renders, '_misses': misses, '_unobserved': unsure + unobserved + _unread(glances), '_notes': notes}


def _gray_frames(path, fps, start=None, seconds=None, size=(320, 180)):
    """Decode a video (or a span of it) to small grey frames with ffmpeg: one numpy array per frame. No frames at all is
    a refusal: a film nobody could see has neither cuts nor a title."""
    import subprocess
    import numpy as np
    from .craft_apps import NO_WINDOW, media_tools
    ffmpeg, _ = media_tools()
    span = (["-ss", f"{float(start):.4f}"] if start else []) + (["-t", f"{float(seconds):.4f}"] if seconds else [])
    done = subprocess.run([ffmpeg, "-v", "error", *span, "-i", str(path), "-vf", f"fps={fps},scale={size[0]}:{size[1]},format=gray", "-f", "rawvideo", "-"],
                          capture_output=True, timeout=600, creationflags=NO_WINDOW)
    raw = done.stdout
    count = len(raw) // (size[0] * size[1])
    if done.returncode or not count:
        raise JudgeError(f"{Path(path).name} could not be decoded ({done.stderr.decode(errors='replace').strip()[-200:] or 'it gave no frames'})")
    return np.frombuffer(raw[: count * size[0] * size[1]], dtype=np.uint8).reshape(count, size[1], size[0]).astype(np.int16)


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")


def film_facts(video, cut):
    """Read the title window and the cut points out of the exported frames, not the project: every export frame
    is compared with the source frame its shot should show (cut list written by the film verb). A frame that
    differs from it over more than 0.5% of its pixels (grey difference over 40) carries an overlay (the title).
    Around every planned boundary each frame is matched against both neighbouring shots' sources; the frame
    where the best match changes is the measured cut."""
    import numpy as np
    fps = float(cut["fps"])
    export = _gray_frames(video, fps)
    shots = cut["shots"]
    decoded = []
    for index, shot in enumerate(shots):
        if not shot.get("source") or not Path(shot["source"]).is_file():
            raise JudgeError(f"the source of shot {index + 1} is not on disk: {shot.get('name')}")
        t0 = max(0.0, shot["inS"] - 0.2) if Path(shot["source"]).suffix.casefold() not in _IMAGE_SUFFIXES else 0.0  # a picture has one moment
        decoded.append((_gray_frames(shot["source"], fps, t0, shot["endS"] - shot["startS"] + 0.4 + shot["inS"] - t0), t0))

    def source_frame(k, i):
        frames, t0 = decoded[k]
        if shots[k].get("still") or Path(shots[k]["source"]).suffix.casefold() in _IMAGE_SUFFIXES:  # a held still (an image clip) shows the same picture all through its shot
            return frames[0] if len(frames) and round(shots[k]["startS"] * fps) - 4 <= i < round(shots[k]["endS"] * fps) + 4 else None
        offset = shots[k]["inS"] + (i - round(shots[k]["startS"] * fps)) / fps
        at = round((offset - t0) * fps)
        if -4 <= at < 0 or len(frames) <= at < len(frames) + 4:  # a shot cut from its source's first or last frame has no frames past it: the nearest stands in
            at = min(max(at, 0), len(frames) - 1)
        return frames[at] if 0 <= at < len(frames) else None

    owner = np.full(len(export), -1)
    for k, shot in enumerate(shots):
        owner[round(shot["startS"] * fps):round(shot["endS"] * fps)] = k
    soft = set()
    for transition in cut.get("transitions") or []:  # a dissolve blends two shots on purpose: neither an overlay nor a cut
        centre, half = round(transition["atS"] * fps), int(transition.get("frames") or 0)
        soft.update(range(centre - half, centre + half + 1))
    overlay, differences = [], []
    for i in range(len(export)):
        if owner[i] < 0 or i in soft:
            continue
        reference = source_frame(owner[i], i)
        if reference is None:
            continue
        delta = np.abs(export[i] - reference)
        if (delta > 40).mean() > 0.005:
            overlay.append(i)
        else:
            differences.append(float(delta.mean()))
    measured = []
    for k in range(1, len(shots)):
        boundary = round(shots[k]["startS"] * fps)
        best = {}
        for i in range(boundary - 4, boundary + 4):
            if not 0 <= i < len(export) or i in soft:
                continue
            scores = {j: float(np.abs(export[i] - f).mean()) for j in (k - 1, k) if (f := source_frame(j, i)) is not None}
            if len(scores) == 2:
                best[i] = min(scores, key=scores.get)
        switch = [i for i in sorted(best) if best[i] == k and best.get(i - 1) == k - 1]
        if switch:
            measured.append(round(switch[0] / fps, 3))
    runs = []
    for i in overlay:
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    dissolves = []  # a dissolve's middle frame sits between the shots either side of it: closer to their mix than to either one
    for transition in cut.get("transitions") or []:
        centre, reach = round(transition["atS"] * fps), int(transition.get("frames") or 0) // 2 + 2
        if reach > 2 and 0 <= centre - reach and centre + reach < len(export):
            before, after, middle = export[centre - reach], export[centre + reach], export[centre]
            if np.abs(middle - (before + after) / 2).mean() < min(np.abs(middle - before).mean(), np.abs(middle - after).mean()):
                dissolves.append(round(centre / fps, 3))
    return {"frames": len(export), "fps": fps, "overlayFrames": [r for r in runs if r[1] - r[0] >= 2], "cuts": measured, "dissolves": dissolves,
            "meanSourceDifference": round(sum(differences) / len(differences), 2) if differences else None}


def _cut_list(file):
    """The cut list written beside a film, and in words why there is none to go by."""
    if not file.is_file():
        return {}, f'The cuts, dissolves and title of a film are checked against its cut list, {file.name}, which is not beside it.'
    try:
        cut = json.loads(file.read_text(encoding='utf-8'))
        if cut['fps'] > 0 and all({'startS', 'endS', 'inS'} <= set(shot) for shot in cut['shots']):
            return cut, ''
    except (ValueError, TypeError, KeyError):
        pass
    return {}, f'The cut list {file.name} is not one LAYA can read, so the goals about cuts, dissolves and the title are not checked.'


def _clips(scene):
    """Does the sound of a film clip? The ears decide, as they know what is on purpose; without them the measured levels
    do. None when neither listened."""
    facts = next((n['measurements'] for n in scene.get('nodes', []) if n['kind'] == 'video'), {})
    if facts.get('sfxReport'):
        return any(f['check'] in {'ears.clipping', 'ears.peak'} and f['kind'] == 'broken' and not f.get('silenced') for f in facts['sfxReport']['findings'])
    samples, peak = facts.get('clippedSamples'), facts.get('truePeakDbtp')
    return None if samples is None or peak is None else samples > 0 or peak > -1.0  # the limits of audio-clipping in laya-video.cl


def _film(path, brief, source):
    from .video_contracts import outcome
    _need_media_tools()
    seen = _observed(path, 'film')
    misses, unsure = [], []
    cut, why = _cut_list(path.with_name(path.stem + '.cut.json'))
    try:
        contracts = outcome({'video': str(path)})
    except ValueError as exc:  # it can be decoded, but not timed
        contracts = {'contracts': {}}
        unsure.append(str(exc))
    failed = {name for name, row in contracts['contracts'].items() if row['findings']}
    unmeasured = {name for name, row in contracts['contracts'].items() if row['unknown']}
    if seen.get('hasAudio'):
        clips = _clips(contracts.get('scene', {}))
        (unmeasured if clips is None else failed if clips else set()).add('audio-not-clipping')
    failed, unmeasured = sorted(failed), sorted(unmeasured - failed)
    if brief.get('holds'):  # a title card or a still shot holds on purpose: frozen frames are the point, not a fault
        failed = [name for name in failed if name != 'no-frozen-frames']
    held = [(s['startS'], s['endS']) for s in cut.get('shots', []) if s.get('still') or Path(s.get('source') or '').suffix.casefold() in _IMAGE_SUFFIXES]
    if held and brief.get('holds') is not False and 'no-frozen-frames' in failed:  # a slide or still held in the cut freezes on purpose; any other freeze still fails
        def excused(finding):
            m = {k.removeprefix('measurements.'): v for k, v in (finding.get('evidence') or {}).items()}
            node = next((n for n in contracts.get('scene', {}).get('nodes', []) if n['id'] == finding['node']), {})
            start, run = (m.get(k) if m.get(k) is not None else node.get('measurements', {}).get(k) for k in ('frozenStartS', 'frozenRunMaxS'))
            return start is not None and any(a - 0.1 <= start and start + (run or 0) <= b + 0.1 for a, b in held)
        if all(excused(f) for f in contracts['contracts']['no-frozen-frames']['findings']):
            failed = [name for name in failed if name != 'no-frozen-frames']
    duration = seen.get('durationS') or next((n['measurements'].get('durationS') for n in contracts.get('scene', {}).get('nodes', []) if n['kind'] == 'video'), None)
    if duration is None:  # neither stored nor counted from its pictures
        unsure.append('This film does not say how long it is, so its length is not known.')
    elif 'durationS' in brief and abs(duration - brief['durationS']) > brief.get('durationTolerance', 0.1):
        misses.append(f"{duration} s long, not {brief['durationS']} s")
    if 'hasAudio' in brief and bool(seen.get('hasAudio')) != brief['hasAudio']:
        misses.append('the film has a sound track' if seen.get('hasAudio') else 'no audio stream')
    text, facts = brief.get('titleText', brief.get('title')), {}
    timed = bool({'titleWindow', 'cuts', 'dissolves'} & set(brief))
    if not cut and (timed or text is not None):
        unsure.append(why)
    elif timed:
        try:
            facts = film_facts(path, cut)
        except JudgeError as exc:
            unsure.append(f'The cuts and the title window were not checked: {exc}.')
    if facts:
        fps = facts['fps']
        if 'titleWindow' in brief:
            start, end = brief['titleWindow']
            want = [round(start * fps), round(end * fps) - 1]
            runs = facts['overlayFrames']
            hit = [r for r in runs if abs(r[0] - want[0]) <= 2 and abs(r[1] - want[1]) <= 2]
            if not hit:
                misses.append(f"no title over frames {want[0]}-{want[1]} ({start}-{end} s); overlays seen in frames {runs}")
            elif len(runs) > 1:
                misses.append(f"overlays outside the title window too: frames {[r for r in runs if r not in hit]}")
        for at in brief.get('cuts', []):
            if not any(abs(c - at) <= 1.5 / fps for c in facts['cuts']):
                misses.append(f"no cut at {at} s (measured cuts {facts['cuts']})")
        for at in brief.get('dissolves', []):
            if not any(abs(c - at) <= 1.5 / fps for c in facts['dissolves']):
                misses.append(f"no dissolve at {at} s (measured dissolves {facts['dissolves']})")
    if text is not None and cut and not _same((cut.get('title') or {}).get('text'), text):
        misses.append(f"title text is {(cut.get('title') or {}).get('text')!r}, not {text!r}")
    node = _node('film', 'film', {'contractsFailed': failed, 'overlayFrames': facts.get('overlayFrames'), 'cuts': facts.get('cuts'), 'dissolves': facts.get('dissolves')},
                 {'durationS': duration, 'hasAudio': bool(seen.get('hasAudio')), 'contractsFailed': failed or (None if unmeasured else []), 'briefMisses': _off_brief(misses, unsure),
                  'meanSourceDifference': facts.get('meanSourceDifference')})
    return {'surface': 'film:' + path.name, 'nodes': [node], 'metrics': {'durationS': duration},
            'provenance': {'observers': ['ffprobe', 'LAYA video contracts (black, frozen, clipping, render)', 'frame-by-frame match against the cut list sources']},
            '_renders': [], '_misses': misses,
            '_unobserved': unsure + ([f"Not measured on this film: {', '.join(unmeasured)}."] if unmeasured else [])}


TRANSCRIBERS = {'document': _document, 'slides': _slides, 'vector': _vector, 'image': _image, 'audio': _audio, 'sheet': _sheet, 'drawing': _drawing, 'design': _design, 'film': _film}


def transcribe(source, domain=None):
    """source = {path, brief?, render?: true, root?}; returns a raw Scene for the file's domain."""
    path = _file(source)
    found = domain_of(path)
    if domain and domain != found:
        raise JudgeError(f'{path.name} is a {found} file, not {domain}')
    raw = TRANSCRIBERS[found](path, read_brief(found, source.get('brief')), source)
    raw['provenance'] = {**raw.get('provenance', {}), 'file': str(path), 'brief': source.get('brief') or {}}
    left = raw.setdefault('_unobserved', [])
    raw.update(truncated=bool(left), unobserved=left)  # a scene judged elsewhere is not complete either
    return raw


def vocabulary(domain):
    tag = f'-- @predicate:{domain} '
    return [json.loads(line[len(tag):]) for line in MANUAL.read_text(encoding='utf-8').splitlines() if line.startswith(tag)]


def make_adapter(domain):
    from .scene_core import Adapter
    if domain not in DOMAINS:
        raise ValueError('Not a Craft output domain: ' + domain)
    return Adapter(transcribe=lambda source: {k: v for k, v in transcribe(source, domain).items() if not k.startswith('_')},
                   vocabulary=lambda: vocabulary(domain))


_RECENT = {}


def _file_sha(path):
    with open(path, 'rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def _judge_dependency(path, domain, brief, root=None):
    """The content of every other file the answer is read from: the cut list and its sources, the sprite atlas, the
    pictures a goal compares with."""
    others = []
    if domain == 'film':
        cut = path.with_name(path.stem + '.cut.json')
        others = [cut, *(s['source'] for s in _cut_list(cut)[0].get('shots') or [] if s.get('source'))]
    elif domain == 'image':
        others = [path.with_name(path.stem + '.atlas.json'), *(Path(root or REPO) / brief[k] for k in ('brighterThan', 'warmerThan') if brief.get(k))]
    state = []
    for other in others:
        try:
            state.append([str(other), _file_sha(other)])
        except OSError:
            state.append([str(other), None])
    return state


def judge_file(path, brief=None, *, root=None, render=True, record=False):
    """Transcribe one Craft output, judge it with its domain's predicates, and report goals met or missed.
    `goal` is the one answer a procedure checks: True when every goal is met and no error predicate fired,
    False when a goal is missed or an error fired, None when something needed for the answer was not observed.
    `passed` asks more: True only when every predicate was decided. `unobserved` says in words what was not looked at.
    `sha256` names the exact bytes the answer is about. The same content with the same brief is answered from a short cache,
    so a procedure's goal check does not render and read the file twice."""
    from . import scene_core
    source = {'path': str(path), 'brief': brief or {}, 'render': render, 'root': str(root) if root else None}
    output = _file(source)
    sha = _file_sha(output)
    domain = domain_of(output)
    key = json.dumps([str(output), sha, _judge_dependency(output, domain, read_brief(domain, brief), root), brief or {}, bool(render)], sort_keys=True, default=str)
    if key in _RECENT:
        return _RECENT[key]
    raw = transcribe(source)
    renders, misses, unobserved, notes = raw.pop('_renders'), raw.pop('_misses'), raw.pop('_unobserved'), raw.pop('_notes', [])
    rules = vocabulary(domain)
    scene = scene_core.normalize(domain, raw)
    verdict = scene_core.judge(scene, rules, root=root, record=record)
    errors = [f for f in verdict['findings'] if f['severity'] == 'error']
    # What the glance cannot vouch for, and a warning that is undecided, is told in words and does not hold back the brief's own goals.
    undecided = set(verdict['unknown']) & {r['id'] for r in rules if r['severity'] == 'error'} - {'render-defect'}
    met = False if misses else None if unobserved or undecided else True
    goal = False if errors else met
    unobserved = [*unobserved, *notes]
    if not render and domain in {'document', 'slides', 'design'}:
        unobserved = [*unobserved, 'The rendered pages were not looked at (render is off).']
    elif any(n['attributes'].get('image') and n['measurements'].get('renderDefects', '') is None for n in scene['nodes']):
        unobserved = [*unobserved, 'LAYA Glance cannot vouch for the layout of every page (it is not calibrated for what it saw), so look at the renders yourself.']
    passed = False if errors else True if verdict['complete'] and not unobserved else None
    result = {'ok': True, 'domain': domain, 'file': raw['provenance']['file'], 'sha256': sha, 'passed': passed, 'goal': goal, 'unobserved': unobserved,
              'goals': {'met': met, 'misses': misses, 'brief': brief or {}},
              'verdict': {k: verdict[k] for k in ('findings', 'admitted', 'complete', 'unknown', 'confidenceKind', 'sceneSha256')},
              'errors': [f"{f['predicate']} on {f['node']}" for f in errors], 'warnings': [f"{f['predicate']} on {f['node']}" for f in verdict['findings'] if f['severity'] != 'error'],
              'scene': {'surface': scene['surface'], 'metrics': scene.get('metrics', {}), 'nodes': [{k: n[k] for k in ('id', 'kind', 'attributes', 'measurements')} for n in scene['nodes'][:60]]},
              'renders': renders}
    if goal is not None:  # an undecided answer is asked again: the missing program may be there by then
        if len(_RECENT) > 64:
            _RECENT.clear()
        _RECENT[key] = result
    return result
