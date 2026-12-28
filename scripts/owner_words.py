"""Does anything about to ship repeat what the owner typed or dictated?

The public export removes known private files by name. A file added later is missed by a name list, so this reads the
owner's own messages from this PC's chats, and reports every shipped file that repeats one for WORDS words in a row.
Everything stays on this PC: the messages are hashed in memory and the receipt names files and lines, never the text.

  python scripts/owner_words.py <folder to ship> [--receipt out.json] [--show]

It ends with 0 when nothing repeats, 1 when something does, and 2 when no chats were found to compare with.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

WORDS = 12
SKIP_SUFFIX = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.ico', '.icns', '.mp4', '.mp3', '.wav', '.ogg', '.woff', '.woff2',
               '.ttf', '.otf', '.pdf', '.zip', '.gz', '.exe', '.dll', '.bin', '.pyc', '.wasm', '.glb', '.onnx', '.npy', '.npz'}
WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
# Product text the owner pasted or specified, read by a person: the most words in a row it may repeat, and what it is.
REVIEWED = {
    'manuals/cl/scroll-generator.cl': (12, 'the section titles of the study format'),
    'manuals/scroll-generator.manual.json': (12, 'the section titles of the study format'),
    'src/grant_agent/scroll_study_format.py': (12, 'the section titles of the study format'),
    'src/grant_agent/components.py': (15, 'a message on the setup screen'),
}
# Text a program or a paste put into a message: never the owner's own words.
NOT_WORDS = re.compile(r'^\s*(<|\[Request interrupted|Caveat:|This session is being continued|Base directory for this skill)')


def words(text: str) -> list[tuple[str, int]]:
    """Words of running text. A gap without a space (a path, a dotted name, code) breaks the run, so lists of files or
    tool names never count as something the owner said."""
    out, last = [], 0
    for m in WORD.finditer(text):
        gap = text[last:m.start()]
        if out and (not re.search(r'\s', gap) or re.search(r'[\\/{}=<>|`\[\]_]|"\s*,\s*"', gap)):
            out.append(('\0', m.start()))
        out.append((m[0].lower().replace('’', "'"), m.start()))
        last = m.end()
    return out


def shingles(row: list[str]):
    """(index, hash) of every WORDS words in a row that no break cuts through."""
    start = 0
    for i, word in enumerate(row):
        if word == '\0':
            start = i + 1
        elif i - start + 1 >= WORDS:
            yield i - WORDS + 1, hash(tuple(row[i - WORDS + 1:i + 1]))


def collected(folder: Path):
    """The private message collection, where this checkout has one."""
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, (dict, list)):
            for item in value.values() if isinstance(value, dict) else value:
                yield from strings(item)
    for name in ('cases.json', 'turn_brief_messages.json'):
        if (folder / name).is_file():
            yield from strings(json.loads((folder / name).read_text(encoding='utf-8')))


def owner_messages(root: Path):
    """The owner's messages in this PC's Claude Code chats: only those marked as sent by a person, so prompts that
    programs or agents sent never count."""
    for file in root.glob('*/*.jsonl'):
        try:
            lines = file.open(encoding='utf-8', errors='replace')
        except OSError:
            continue
        with lines:
            for line in lines:
                if '"type":"user"' not in line or '"kind":"human"' not in line or '"tool_result"' in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get('type') != 'user' or (row.get('origin') or {}).get('kind') != 'human' or row.get('isMeta') or row.get('isSidechain'):
                    continue
                content = (row.get('message') or {}).get('content')
                parts = [content] if isinstance(content, str) else [p.get('text', '') for p in content or [] if isinstance(p, dict) and p.get('type') == 'text']
                for part in parts:
                    part = re.sub(r'<(pasted_content|system-reminder)\b.*?</\1[^>]*>', ' ', part, flags=re.S)
                    if part and not NOT_WORDS.match(part) and len(part) < 8000:
                        yield part


def runs(messages) -> set[int]:
    return {value for message in messages for _, value in shingles([word for word, _ in words(message)])}


def repeats(folder: Path, known: set[int], names=None):
    for file in (folder / n for n in names) if names is not None else (p for p in folder.rglob('*') if p.is_file()):
        if file.suffix.lower() in SKIP_SUFFIX or not file.is_file():
            continue
        try:
            text = file.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        row = words(text)
        hits, last = [], -2
        for i, value in shingles([word for word, _ in row]):
            if value not in known:
                continue
            if i == last + 1:
                hits[-1][1] += 1
            elif i > last + WORDS - 1:
                hits.append([text.count('\n', 0, row[i][1]) + 1, WORDS, text[row[i][1]:row[i][1] + 160]])
            else:
                hits[-1][1] += i - last
            last = i
        if hits:
            yield file.relative_to(folder).as_posix(), hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('folder', type=Path)
    parser.add_argument('--chats', type=Path, default=Path.home() / '.claude' / 'projects')
    parser.add_argument('--names', type=Path, help='only these files, one path per line')
    parser.add_argument('--receipt', type=Path)
    parser.add_argument('--show', action='store_true', help='print the start of each repeated passage on this PC')
    args = parser.parse_args()
    count = Counter()

    def counted():
        for source, messages in (('collected', collected(Path(__file__).resolve().parents[1] / 'config' / 'paul_intent')),
                                 ('chats', owner_messages(args.chats))):
            for message in messages:
                count[source] += 1
                yield message
    known = runs(counted())
    names = args.names.read_text(encoding='utf-8').splitlines() if args.names else None
    found = sorted(repeats(args.folder.resolve(), known, names), key=lambda r: -sum(h[1] for h in r[1]))
    passed = [name for name, hits in found if name in REVIEWED and max(h[1] for h in hits) <= REVIEWED[name][0]]
    found = [row for row in found if row[0] not in passed]
    for name in passed:
        print(f'{name}: reviewed, {REVIEWED[name][1]}')
    for name, hits in found:
        print(f'{name}: {len(hits)} passage(s), {sum(h[1] for h in hits)} words, first at line {hits[0][0]}')
        if args.show:
            for line, n, start in hits[:3]:
                print(f'    line {line}, {n} words: {" ".join(start.split())[:140]}')
    total = count['collected'] + count['chats']
    print(f'{total} owner messages ({count["chats"]} from the chats in {args.chats}, {count["collected"]} collected before), '
          f'{len(found)} shipped file(s) repeat one.')
    if args.receipt:
        args.receipt.write_text(json.dumps({'schema': 'neyvia.owner-words.v1', 'messages': total,
            'chatMessages': count['chats'], 'collectedMessages': count['collected'], 'words': WORDS,
            'files': [{'path': n, 'passages': [{'line': h[0], 'words': h[1]} for h in hits]} for n, hits in found]}, indent=1) + '\n', encoding='utf-8')
    if found:
        return 1
    if not count['chats']:
        # The small collection alone passes almost anything, so this is not a clean result.
        print(f'No message sent by a person was found in the chats folder {args.chats}, so this did not check what the owner '
              'wrote there. Run it on the PC with those chats, or name their folder with --chats.')
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
