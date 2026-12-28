"""Render, replay and look: the builder's check before handing over a site.

python scripts/design_look.py [site-folder]

Replays journey.json at phone size exactly as the design benchmark does, renders every page at 390 and 1440 px with
the same headless renderer, and writes .look/LOOK.md, .look/look.json and three pictures to look at:
.look/contact-390.png, .look/contact-1440.png and .look/journey.png. Only measured defects fail (a journey step that
does not work, a page error, a byte-order mark or broken characters, a broken-kind render finding); everything else is
a note the builder weighs. It never changes the site. Exit code 1 while anything fails.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[1]
TEXT = {'.html', '.htm', '.css', '.js', '.mjs', '.json', '.svg', '.txt', '.md'}
MOJIBAKE = re.compile('\ufffd|\u00c3[\u0080-\u00bf]|\u00e2\u20ac')
BOM = bytes([0xEF, 0xBB, 0xBF])
# Landing-page norms from the studied award sites: never a note for a task screen or a quiet page.
QUIET = {'few-pictures', 'no-footage', 'still-page', 'long-pin', 'empty-screens'}


def isolate(folder: Path) -> Path:
    """Disposable state inside the site's own .look folder; never an inherited live Neyvia state root."""
    for name in [n for n in os.environ if n.startswith(('NEYVIA_', 'NX_', 'FLUXIO_'))]:
        os.environ.pop(name)
    state = folder / '.look' / 'state'
    state.mkdir(parents=True, exist_ok=True)
    os.environ['NEYVIA_UI_STATE_ROOT'] = str(state)
    sys.path.insert(0, str(REPO / 'src'))
    from grant_agent.ui_command_bus import state_root
    if Path(state_root(state)).resolve() != state.resolve():
        raise SystemExit('The look state root was redirected; refusing to write outside the site folder')
    return state


def site_files(folder: Path):
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder)
        if path.is_file() and not any(part.startswith('.') for part in relative.parts):
            yield relative, path


def file_faults(folder: Path) -> tuple[list[str], list[str]]:
    faults, marks = [], []
    for relative, path in site_files(folder):
        if path.suffix.lower() not in TEXT:
            continue
        raw = path.read_bytes()
        if raw.startswith(BOM):
            marks.append(relative.as_posix())
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            faults.append(f'{relative.as_posix()} is not UTF-8 text.')
            continue
        broken = MOJIBAKE.findall(text)
        if broken:
            faults.append(f'{relative.as_posix()} contains {len(broken)} broken character sequence(s) such as {broken[0]!r}: '
                          'write the real characters in UTF-8.')
    return faults, marks


def sheet(folder: Path) -> dict:
    """The brief's job from the dealt sheet, when the site has one."""
    path = folder / 'design-directions.json'
    if not path.is_file():
        return {}
    try:
        options = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    for option in options if isinstance(options, list) else [options]:
        if isinstance(option, dict) and option.get('job'):
            return option['job']
    return {}


def flat(text: str) -> str:
    return re.sub(r'[\s\u00a0\u202f\u2009,]+', '', text or '').lower()


def contact(rows: list[tuple[str, str]], out: Path, width: int, columns: int) -> str | None:
    """A grid of first screens (or journey frames), each labelled, for the builder to look at."""
    from PIL import Image, ImageDraw
    tiles = []
    for label, shot in rows:
        try:
            image = Image.open(shot).convert('RGB')
        except OSError:
            continue
        scale = width / image.width
        tiles.append((label, image.resize((width, max(1, round(image.height * scale))))))
    if not tiles:
        return None
    columns = min(columns, len(tiles))
    cell_h = max(t[1].height for t in tiles) + 26
    canvas = Image.new('RGB', (columns * (width + 12) + 12, ((len(tiles) + columns - 1) // columns) * (cell_h + 12) + 12), (217, 217, 217))
    draw = ImageDraw.Draw(canvas)
    for index, (label, image) in enumerate(tiles):
        x = 12 + (index % columns) * (width + 12)
        y = 12 + (index // columns) * (cell_h + 12)
        draw.text((x, y + 4), label[:60], fill=(17, 17, 17))
        canvas.paste(image, (x, y + 22))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return str(out)


def look(folder: Path) -> dict:
    state = isolate(folder)
    from grant_agent import neyvia_design_taste as design
    from grant_agent.design_journey import replay
    out = folder / '.look'
    fails, notes = [], []
    faults, marks = file_faults(folder)
    fails += faults
    if marks:
        notes.append('These files start with a byte-order mark (browsers accept it; plain UTF-8 is tidier): ' + ', '.join(marks))
    job = sheet(folder)
    pages = [relative.as_posix() for relative, path in site_files(folder) if path.suffix.lower() in ('.html', '.htm')]
    if 'index.html' not in pages:
        fails.append('There is no index.html entry page.')
        return dict(fails=fails, notes=notes, pages=[], journey=None)
    url, server = design._target(str(folder / 'index.html'))
    try:
        flow = replay(folder, url, out / 'journey')
        if flow['journeyError']:
            fails.append('journey.json: ' + flow['journeyError'])
        for number, row in enumerate(flow['actions']):
            if not row['ok']:
                step = flow['steps'][number - 1] if 0 < number <= len(flow['steps']) else {'action': 'open'}
                fails.append(f'Journey step {number} ({json.dumps(step, ensure_ascii=False)}) failed at 390 px: '
                             f'{row.get("error") or "the screen did not settle"}.')
                break
        fails += [f'Page error during the journey: {error[:200]}' for error in flow['errors']]
        if flow.get('ignored'):
            notes.append('Fields outside the journey format were ignored: ' + '; '.join(flow['ignored']))
    finally:
        server.shutdown()
        server.server_close()
    rendered = []
    for relative in pages:
        report = design.check(state, dict(url=str(folder / relative), widths=[390, 1440]))
        record = json.loads(Path(report['recordPath']).read_text(encoding='utf-8'))
        rendered.append(dict(page=relative, report=report, findings=record.get('observedFindings') or report['findings']))
    texts, unusual = {}, {}
    for row in rendered:
        report = row['report']
        for error in report['errors']:
            fails.append(f'{row["page"]} did not render at {error["width"]} px: {error["error"]}')
        for finding in row['findings']:
            line = f'{row["page"]} at {finding.get("width")} px: {finding.get("message")}'
            if finding.get('kind') == 'broken' and not finding.get('silenced'):
                fails.append(line + (f' Fix: {finding["fix"]}' if finding.get('fix') else ''))
            elif (finding.get('id') or finding.get('check')) not in QUIET:
                unusual.setdefault(finding.get('id') or finding.get('check'), [finding.get('message'), set()])[1].add(row['page'])
        for width, measured in (report.get('measured') or {}).items():
            first = (measured or {}).get('firstScreen') or {}
            texts.setdefault(row['page'], []).append(first.get('text') or '')
            control, height = first.get('firstControl'), (first.get('viewport') or [0, 0])[1]
            if first.get('replacementChars'):
                fails.append(f'{row["page"]} at {width} px shows {first["replacementChars"]} broken character(s) on screen.')
            if control and height:
                where = 'inside' if control['top'] < height else 'below'
                notes.append(f'{row["page"]} at {width} px: the first control "{control["name"]}" starts at {control["top"]} px, '
                             f'{where} the first screen ({height} px).')
            elif height:
                notes.append(f'{row["page"]} at {width} px has no control outside its header, navigation and footer.')
    notes += [f'Unusual, your call ({", ".join(sorted(where))}): {message}' for message, where in unusual.values()]
    every = flat(' '.join(t for values in texts.values() for t in values))
    missing = [fact for fact in job.get('mustShow') or [] if flat(fact) not in every]
    if job.get('client') and flat(job['client']) not in every:
        missing.insert(0, job['client'] + ' (the client name)')
    if missing:
        notes.insert(0, 'Brief facts not found on any page (show each where the brief asks, in its own words): ' + '; '.join(missing))
    lines = {}
    for page, values in texts.items():
        for line in set(chr(10).join(values).splitlines()):
            line = line.strip()
            if len(line) >= 60:
                lines.setdefault(line, set()).add(page)
    repeated = [line for line, where in lines.items() if len(where) >= 3 and len(where) * 2 > len(texts)]
    if repeated:
        notes.append(f'{len(repeated)} passage(s) repeat on most pages, for example "{repeated[0][:90]}". '
                     'Each page should carry its own content.')
    shots = {w: [(row['page'], row['report']['screenshots'][w][0]) for row in rendered if row['report']['screenshots'].get(w)]
             for w in ('390', '1440')}
    frames = [(f'{i:02d} {row["action"]} {"ok" if row["ok"] else "FAILED"}', shot)
              for i, (row, shot) in enumerate(zip(flow['actions'], flow['shots']))]
    pictures = dict(phone=contact(shots['390'], out / 'contact-390.png', 260, 6),
                    desktop=contact(shots['1440'], out / 'contact-1440.png', 480, 3),
                    journey=contact(frames, out / 'journey.png', 195, 9))
    return dict(fails=fails, notes=notes, pages=[dict(page=r['page'], screenshots=r['report']['screenshots'],
                                                      measured=r['report'].get('measured')) for r in rendered],
                journey=dict(reached=flow['reached'], expected=flow['expected'], actions=flow['actions'],
                             journeyError=flow['journeyError'], pageErrors=flow['errors'], ignored=flow.get('ignored')),
                job=job, pictures=pictures)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folder', nargs='?', default='.', type=Path)
    folder = parser.parse_args().folder.resolve()
    result = look(folder)
    out = folder / '.look'
    out.mkdir(exist_ok=True)
    (out / 'look.json').write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    journey = result.get('journey') or {}
    reached = journey.get('reached')
    text = ['# Look', '',
            f'Journey reached "{journey.get("expected")}" at 390 px.' if reached else 'The journey did not reach its result.',
            '', f'## Fails ({len(result["fails"])})', *([f'- {line}' for line in result['fails']] or ['- None.']),
            '', '## Look at these pictures before you decide what to change',
            *[f'- {name}: {path}' for name, path in (result.get('pictures') or {}).items() if path],
            '', '## Notes (weigh them; none of them blocks)', *([f'- {line}' for line in result['notes']] or ['- None.'])]
    (out / 'LOOK.md').write_text(chr(10).join(text) + chr(10), encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    print(chr(10).join(text))
    return 1 if result['fails'] else 0


if __name__ == '__main__':
    raise SystemExit(main())