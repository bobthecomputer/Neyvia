"""Before/after proof for three real bugs, from pixels alone: a page that stayed
black, a panel that lets the text behind it show through, and a label cut at its
start. Each must be caught on the 'before' picture and absent on the 'after' one.

The pictures are drawn here, so the proof runs on any computer with a text
reader. It shows that the rules see these faults, not how often they are right
on real screens.

Usage: python scripts/laya_glance_proof.py
"""
from __future__ import annotations

from pathlib import Path
import statistics
import tempfile
import time

THEMES = {'light': {'paper': '#ffffff', 'panel': '#e6e6ee', 'line': '#55555f', 'ink': '#111111'},
          'dark': {'paper': '#14151a', 'panel': '#2b2d38', 'line': '#9a9cab', 'ink': '#f1f1f4'}}


def _black_page(write, pen, colour, broken):
    write((60, 40), 'Lecture notes, page one of four')
    pen.rectangle((440, 100, 840, 666), fill='#000000' if broken else '#fdfdfd')
    if not broken:
        for row in range(12):
            write((480, 150 + row * 38), 'A rendered line of the lecture notes', 16, '#111111')


def _see_through(write, pen, colour, broken):
    write((60, 40), 'Files and folders of this project')
    pen.rectangle((400, 100, 1100, 460), fill=colour['panel'], outline=colour['line'])
    write((300 if broken else 440, 300), 'This line runs over the edge of the panel')


def _cut_label(write, pen, colour, broken):
    write((60, 40), 'Choose what the assistant may use')
    pen.rectangle((60, 120, 200, 160), fill=colour['panel'], outline=colour['line'])
    write((70, 128), 'rminal' if broken else 'Terminal')
    if broken:  # the label lost its first letters and its end: a fragment, a gap, then the dots
        for dot in range(3):
            pen.rectangle((146 + dot * 5, 146, 147 + dot * 5, 147), fill=colour['ink'])


CASES = {'black-page': ('blank-render', _black_page), 'see-through-panel': ('see-through', _see_through),
         'cut-label': ('clipped-text', _cut_label)}


def draw(case, theme, broken, path):
    from PIL import Image, ImageDraw, ImageFont
    colour = THEMES[theme]
    image = Image.new('RGB', (1280, 800), colour['paper'])
    pen = ImageDraw.Draw(image)
    CASES[case][1](lambda at, text, size=20, ink=None: pen.text(at, text, font=ImageFont.load_default(size=size), fill=ink or colour['ink']),
                   pen, colour, broken)
    image.save(path)
    return path


def run():
    from .laya_glance import glance
    report = {'schema': 'neyvia.layag-proof.v2', 'cases': {},
              'boundary': 'Drawn pictures, pixels only (text reader + measured facts); rules only, no lessons or calibration.'}
    times = []
    with tempfile.TemporaryDirectory(prefix='neyvia-glance-proof-') as folder:
        for name, (fault, _) in CASES.items():
            rows = []
            for theme in THEMES:
                row = {'theme': theme}
                for side in ('before', 'after'):
                    picture = draw(name, theme, side == 'before', Path(folder) / f'{name}-{theme}-{side}.png')
                    started = time.perf_counter()
                    seen = glance(screenshot=str(picture), calibration={}, lessons={}, record=False)
                    times.append((time.perf_counter() - started) * 1000)
                    if seen['textReader']['error']:
                        return {**report, 'available': False, 'passed': None,
                                'reason': 'The text in the pictures could not be read: ' + seen['textReader']['error']}
                    fired = {b['type'] for b in seen['bugs']}
                    row.update({side + 'Caught': fault in fired, side + 'OtherTypes': sorted(fired - {fault})})
                row['ok'] = row['beforeCaught'] and not row['afterCaught']
                rows.append(row)
            report['cases'][name] = {'type': fault, 'pairs': rows, 'passed': sum(r['ok'] for r in rows), 'of': len(rows)}
    report['latencyMs'] = {'glances': len(times), 'median': round(statistics.median(times), 1), 'max': round(max(times), 1)}
    return {**report, 'available': True, 'reader': seen['textReader']['name'], 'passed': all(c['passed'] == c['of'] for c in report['cases'].values())}
